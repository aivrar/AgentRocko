"""Persistent saved-artifact budgets, serialized with import ownership.

This is the artifact store's policy, not an independent disk or process broker.
Model packages, private engine caches and audit databases retain their owners.
No data is automatically deleted to satisfy a budget.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from .artifact_staging import _entries, _guard, _locked_owner, _OWNER, _regular
from .bounded_json import read_bounded_json

CATEGORIES = ('image', 'audio', 'video', 'browser', 'exports', 'other')
MAX_BYTES = 2**53 - 1
DEFAULT_FREE_BYTES = 256 * 1024**2


def category_for(media_type, producer):
    if producer == 'artifacts.export_bundle':
        return 'exports'
    if producer == 'browser.control':
        return 'browser'
    family = media_type.split('/', 1)[0].lower()
    return family if family in {'image', 'audio', 'video'} else 'other'


def _policy(value):
    if not isinstance(value, dict) or set(value) != {'total_bytes', 'minimum_free_bytes', 'categories'}:
        raise ValueError('Artifact budget policy fields are invalid')
    categories = value['categories']
    if not isinstance(categories, dict) or set(categories) != set(CATEGORIES):
        raise ValueError('Artifact budget categories are invalid')
    for amount in [value['total_bytes'], *categories.values()]:
        if amount is not None and (type(amount) is not int or not 1 <= amount <= MAX_BYTES):
            raise ValueError('Artifact budgets must be positive whole bytes or null for no limit')
    if type(value['minimum_free_bytes']) is not int or not 0 <= value['minimum_free_bytes'] <= MAX_BYTES:
        raise ValueError('Free-space reserve must be nonnegative whole bytes')
    return value


def _read_policy(store):
    path = store.root / 'storage-budget.json'
    if not path.exists():
        if path.is_symlink():
            raise ValueError('Artifact budget must be an owned regular file')
        return {'total_bytes': None, 'minimum_free_bytes': DEFAULT_FREE_BYTES,
                'categories': dict.fromkeys(CATEGORIES)}
    _regular(path)
    return _policy(read_bounded_json(path, max_bytes=4096))


def _digest(policy):
    return hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _reservations(store):
    reserved = dict.fromkeys((*CATEGORIES, 'legacy'), 0)
    unwritten = 0
    entries = _entries(store.temporary_root)
    owners = [name for name in entries if _OWNER.fullmatch(name)]
    paired = {str(Path(name).with_suffix('.tmp')) for name in owners}
    unknown = [name for name in entries if name.startswith(('.import-', '.artifact-'))
               and name not in paired and name not in owners]
    for name in owners:
        try:
            path = store.temporary_root / name
            metadata = _regular(path)
            if not 2 <= metadata.st_size <= 4096:
                raise ValueError('Import reservation is incomplete')
            with path.open('rb', buffering=0) as source:
                # Version 2 reserves byte zero for its OS lock. Version 1's
                # canonical JSON began with '{'; reconstruct that known prefix
                # without reading the mandatory-locked byte on Windows.
                source.seek(1)
                raw = source.read(4096)
            row = json.loads(raw if raw.startswith(b'{') else b'{' + raw)
            if not isinstance(row, dict):
                raise ValueError('Import reservation is invalid')
            version = row.get('schema_version')
            keys = {'schema_version', 'temporary', 'reserved_bytes'} | ({'category'} if version == 2 else set())
            if (type(version) is not int or version not in {1, 2} or set(row) != keys
                    or row['temporary'] != Path(name).with_suffix('.tmp').name
                    or type(row['reserved_bytes']) is not int or not 0 < row['reserved_bytes'] <= MAX_BYTES):
                raise ValueError('Import reservation is incomplete; inspect interrupted imports')
            category = row.get('category', 'legacy')
            if category not in reserved or (version == 2 and category == 'legacy'):
                raise ValueError('Import reservation category is invalid')
            temporary = path.with_suffix('.tmp')
            try:
                written = _regular(temporary).st_size
            except FileNotFoundError:
                written = 0
            if written > row['reserved_bytes']:
                raise ValueError('Import exceeds its reserved bytes')
        except (ValueError, TypeError, OSError):
            with _locked_owner(store.temporary_root, name) as abandoned:
                if abandoned is None:
                    raise  # A live writer's incomplete reservation is unsafe.
            continue  # Disk usage already includes abandoned written bytes.
        reserved[category] += row['reserved_bytes']
        remaining = row['reserved_bytes'] - written
        if remaining:
            with _locked_owner(store.temporary_root, name) as abandoned:
                if abandoned is None:
                    unwritten += remaining
    return reserved, unwritten, unknown


def _usage(store, cancel_check=None):
    from .product_artifacts import ProductArtifactCancellationError

    if cancel_check and cancel_check():
        raise ProductArtifactCancellationError('Budget inspection cancelled')
    used = dict.fromkeys(CATEGORIES, 0)
    # One existing immutable manifest snapshot; no filesystem/tree walk.
    sql = """SELECT CASE
      WHEN json_extract(manifest_json,'$.producer')='artifacts.export_bundle' THEN 'exports'
      WHEN json_extract(manifest_json,'$.producer')='browser.control' THEN 'browser'
      WHEN json_extract(manifest_json,'$.media_type') LIKE 'image/%' THEN 'image'
      WHEN json_extract(manifest_json,'$.media_type') LIKE 'audio/%' THEN 'audio'
      WHEN json_extract(manifest_json,'$.media_type') LIKE 'video/%' THEN 'video'
      ELSE 'other' END AS category, SUM(size_bytes) AS total
      FROM product_artifacts GROUP BY category"""
    interrupted = False

    def _progress():
        nonlocal interrupted
        if cancel_check and cancel_check():
            interrupted = True
            return 1
        return 0

    with store._connection() as connection:
        if cancel_check:
            connection.set_progress_handler(_progress, 1000)
        try:
            for row in connection.execute(sql):
                used[row['category']] = int(row['total'])
        except sqlite3.OperationalError as error:
            if interrupted or (cancel_check and cancel_check()):
                raise ProductArtifactCancellationError('Budget inspection cancelled') from error
            raise
        finally:
            if cancel_check:
                connection.set_progress_handler(None, 0)
    return used


def _check(policy, used, reserved, unknown, *, category=None, requested=0):
    limited = policy['total_bytes'] is not None or any(amount is not None for amount in policy['categories'].values())
    if limited and unknown:
        raise ValueError('Untracked import files prevent quota accounting; inspect interrupted imports')
    if policy['total_bytes'] is not None and sum(used.values()) + sum(reserved.values()) + requested > policy['total_bytes']:
        raise ValueError('Saved-media total budget exceeded; review storage cleanup or raise the budget')
    for name, limit in policy['categories'].items():
        # Legacy imports lack a category. Charge them conservatively against
        # every enabled category until their owner completes or explicit cleanup.
        need = used[name] + reserved[name] + reserved['legacy'] + (requested if category == name else 0)
        if limit is not None and need > limit:
            raise ValueError(f'Saved-media {name} budget exceeded; review cleanup or raise its budget')


def check_import_budget(store, requested, category):
    """Called inside the manifest creation guard, before opening the new file."""
    if category not in CATEGORIES:
        raise ValueError('Invalid import storage category')
    policy = _read_policy(store)
    reserved, unwritten, unknown = _reservations(store)
    limited = policy['total_bytes'] is not None or any(amount is not None for amount in policy['categories'].values())
    used = _usage(store) if limited else dict.fromkeys(CATEGORIES, 0)
    _check(policy, used, reserved, unknown, category=category, requested=requested)
    if shutil.disk_usage(store.temporary_root).free - unwritten - requested < policy['minimum_free_bytes']:
        raise ValueError('Not enough disk space for this import and its recovery reserve')


def _snapshot(store, cancel_check):
    policy = _read_policy(store)
    reserved, unwritten, unknown = _reservations(store)
    used = _usage(store, cancel_check)
    return {'schema_version': 1, 'scope': 'saved_artifacts_and_imports',
            'policy': policy, 'policy_sha256': _digest(policy), 'used_bytes': used,
            'reserved_bytes': reserved, 'unwritten_reserved_bytes': unwritten,
            'untracked_entries': len(unknown), 'free_bytes': shutil.disk_usage(store.temporary_root).free,
            'automatic_deletion': False}


def budget_status(store, *, cancel_check=None):
    with _guard(store):
        return _snapshot(store, cancel_check)


def budget_update(store, policy, *, expected_policy_sha256, cancel_check=None):
    policy = _policy(policy)
    with _guard(store):
        current = _snapshot(store, cancel_check)
        if expected_policy_sha256 != current['policy_sha256']:
            raise ValueError('Storage budget changed; inspect it again before saving')
        _check(policy, current['used_bytes'], current['reserved_bytes'], current['untracked_entries'])
        if current['free_bytes'] - current['unwritten_reserved_bytes'] < policy['minimum_free_bytes']:
            raise ValueError('The requested recovery reserve exceeds currently available disk space')
        if cancel_check and cancel_check():
            from .product_artifacts import ProductArtifactCancellationError
            raise ProductArtifactCancellationError('Budget update cancelled')
        if policy != current['policy']:
            descriptor, name = tempfile.mkstemp(prefix='.storage-budget-', suffix='.tmp', dir=store.root)
            try:
                with os.fdopen(descriptor, 'wb') as output:
                    output.write(json.dumps(policy, sort_keys=True, separators=(',', ':')).encode())
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(name, store.root / 'storage-budget.json')
                store._fsync_directory(store.root)
            finally:
                Path(name).unlink(missing_ok=True)
        return {**current, 'policy': policy, 'policy_sha256': _digest(policy), 'saved': True}
