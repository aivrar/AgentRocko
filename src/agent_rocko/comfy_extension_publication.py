"""Reviewed custom-node tree replacement, retaining a recoverable prior tree.

The caller reserves stopped Comfy instances and the source preparation. The
shared component execution lock additionally excludes competing filesystem
publishers. A durable pending marker blocks Comfy startup until recovery ends.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time

from .bounded_json import read_bounded_json
from .comfy_extension_catalog import _repository
from .comfy_extension_dependencies import inspect_dependencies
from .comfy_extension_worker import write_record
from .comfy_extensions import ComfyExtensionError, ComfyExtensionInventory, _name, _real
from .component_transaction import component_execution_lock, _fsync_directory

MAX_TRANSACTIONS = 16
MAX_JOURNAL_BYTES = 64 * 1024


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _snapshot(path, check_active):
    if not path.exists() and not path.is_symlink():
        return None
    rows = ComfyExtensionInventory._tree(path, check_active=check_active)
    return {'sha256': _digest(rows), 'entries': len(rows),
            'size_bytes': sum(row[1] for row in rows if isinstance(row[1], int))}


class ComfyExtensionPublication:
    def __init__(self, state_root, source_root):
        self.inventory = ComfyExtensionInventory(state_root, source_root)
        self.root = Path(state_root).absolute()/'extension_publications'
        self.transactions = self.root/'transactions'
        self.receipts = self.root/'installed'
        self.pending = self.root/'pending.json'

    def _roots(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _real(self.root)
        for path in (self.transactions, self.receipts, self.inventory.root):
            path.mkdir(exist_ok=True, mode=0o700)
            _real(path)

    def assert_ready(self):
        if self.pending.exists() or self.pending.is_symlink():
            raise ComfyExtensionError('Recover the interrupted extension publication before starting or changing Comfy')

    def _name(self, value):
        _name(value)
        if value.endswith(('.disabled', '.py')) or value.casefold() in {'omni_bridge', '__pycache__'}:
            raise ComfyExtensionError('Choose a plain custom-node package name, excluding protected nodes')
        if value.split('.')[0].casefold() in {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}:
            raise ComfyExtensionError('Extension name is not portable')
        return value

    def _folder(self, transaction_id):
        if not isinstance(transaction_id, str) or re.fullmatch(r'[0-9a-f]{64}', transaction_id) is None:
            raise ComfyExtensionError('Invalid extension publication identity')
        path = self.transactions/transaction_id
        if path.exists() or path.is_symlink():
            _real(path)
        return path

    def _load(self, transaction_id):
        self._folder(transaction_id)
        path = self.transactions/(transaction_id+'.json')
        _real(path)
        journal = read_bounded_json(path, max_bytes=MAX_JOURNAL_BYTES)
        if journal.get('transaction_id') != transaction_id or journal.get('schema_version') != 1:
            raise ComfyExtensionError('Extension publication receipt identity differs')
        plan = journal['plan']
        self._name(plan['name'])
        for key in ('target_name', 'old_name'):
            if plan[key] not in {None, plan['name'], plan['name']+'.disabled'}:
                raise ComfyExtensionError('Extension publication target identity differs')
        if _digest({key: value for key, value in plan.items() if key != 'review_sha256'}) != transaction_id:
            raise ComfyExtensionError('Extension publication plan changed')
        return journal

    def _save(self, journal, phase):
        journal = {**journal, 'phase': phase, 'updated_at_ns': time.time_ns()}
        encoded = json.dumps(journal, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(encoded) > MAX_JOURNAL_BYTES:
            raise ComfyExtensionError('Extension publication receipt exceeds the 64 KiB journal bound')
        write_record(self.transactions, journal['transaction_id']+'.json', journal)
        return journal

    def _installed(self, name):
        self._name(name)
        path = self.receipts/(name+'.json')
        if not path.exists() and not path.is_symlink():
            return None
        _real(path)
        value = read_bounded_json(path, max_bytes=16384)
        keys = {'repository', 'commit', 'tree_sha256', 'extras', 'component_id'}
        if not isinstance(value, dict) or set(value) != keys:
            raise ComfyExtensionError('Installed extension identity is invalid')
        if (not isinstance(value['repository'], str) or _repository(value['repository']) != value['repository']
                or not isinstance(value['commit'], str) or re.fullmatch(r'[0-9a-f]{40}', value['commit']) is None
                or not isinstance(value['tree_sha256'], str) or re.fullmatch(r'[0-9a-f]{64}', value['tree_sha256']) is None
                or not isinstance(value['extras'], list) or len(value['extras']) > 32
                or any(not isinstance(extra, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', extra) is None for extra in value['extras'])
                or value['component_id'] != 'comfy-extension-'+_digest({key: item for key, item in value.items() if key != 'component_id'})):
            raise ComfyExtensionError('Installed extension identity is invalid')
        return value

    def installed_identity(self, name):
        """Retained provenance survives disposal of preparation and rollback files."""
        name = name.removesuffix('.disabled')
        if name.endswith('.py'):
            return None  # Loose node files have never been published as packages.
        return self._installed(name)

    def _set_installed(self, name, value):
        if value is None:
            (self.receipts/(name+'.json')).unlink(missing_ok=True)
            _fsync_directory(self.receipts)
        else:
            write_record(self.receipts, name+'.json', value)

    def review(self, prepared, source, name, *, enabled=False, check_active=lambda: None):
        name = self._name(name)
        if not isinstance(enabled, bool):
            raise ComfyExtensionError('enabled must be a boolean')
        source = Path(source).absolute()
        if not stat.S_ISDIR(_real(source).st_mode):
            raise ComfyExtensionError('Prepared source must be a directory')
        entries = ComfyExtensionInventory._tree(source, check_active=check_active)
        files = sorted([{'path': row[0], 'size_bytes': row[1], 'sha256': row[2]}
                        for row in entries if isinstance(row[1], int)], key=lambda row: row['path'])
        if files != prepared['files'] or _digest(files) != prepared['tree_sha256']:
            raise ComfyExtensionError('Prepared extension source changed; prepare it again')
        # Recheck the actual publishing environment, not a stale preparation.
        dependencies = inspect_dependencies(source, extras=prepared['dependencies']['selected_extras'], check_active=check_active)
        rows = self.inventory.inventory()
        base = name.casefold()
        for row in rows['extensions']+rows['removed_extensions']:
            if row['name'].removesuffix('.disabled').casefold() != base:
                continue
            if row in rows['removed_extensions'] or row['origin'] != 'state' or not row['can_toggle'] or row['name'].removesuffix('.disabled') != name:
                raise ComfyExtensionError('This extension name conflicts with a protected, removed or differently cased package')
        present = [row['name'] for row in rows['extensions'] if row['origin'] == 'state' and row['name'] in {name, name+'.disabled'}]
        if len(present) > 1:
            raise ComfyExtensionError('Both enabled and disabled copies exist; resolve their names before replacement')
        old_name = present[0] if present else None
        for candidate in (name, name+'.disabled'):
            path = self.inventory.root/candidate
            if (path.exists() or path.is_symlink()) and candidate not in present:
                raise ComfyExtensionError('A non-package path already occupies this extension name')
        old = _snapshot(self.inventory.root/old_name, check_active) if old_name else None
        component = {'repository': prepared['repository'], 'commit': prepared['commit'],
                     'tree_sha256': prepared['tree_sha256'], 'extras': dependencies['selected_extras']}
        component['component_id'] = 'comfy-extension-'+_digest(component)
        plan = {'name': name, 'target_name': name if enabled else name+'.disabled', 'old_name': old_name,
                'old': old, 'new': {'sha256': _digest(entries), 'entries': len(entries),
                    'size_bytes': sum(row['size_bytes'] for row in files)},
                'component': component, 'previous_component': self._installed(name),
                'dependency_sha256': dependencies['review_sha256'],
                'dependencies_satisfied': dependencies['declared_requirements_satisfied']}
        return {**plan, 'review_sha256': _digest(plan), 'dependencies': dependencies,
                'can_apply': dependencies['declared_requirements_satisfied'],
                'requires_stopped_instances': True, 'runs_extension_code': False,
                'next_start_executes_code': enabled}

    @staticmethod
    def _plan(review):
        return {key: value for key, value in review.items() if key not in {
            'dependencies', 'can_apply', 'requires_stopped_instances', 'runs_extension_code', 'next_start_executes_code'}}

    def apply(self, prepared, source, name, *, enabled, expected_sha256, confirmed, check_active=lambda: None):
        if confirmed is not True:
            raise ComfyExtensionError('Confirm the reviewed extension publication')
        self._roots()
        with component_execution_lock(self.root):
            self.assert_ready()
            review = self.review(prepared, source, name, enabled=enabled, check_active=check_active)
            if review['review_sha256'] != expected_sha256:
                raise ComfyExtensionError('Extension source, dependencies or destination changed. Review again')
            if not review['can_apply']:
                raise ComfyExtensionError('Extension dependencies require a qualified environment update before installation')
            folder = self._folder(expected_sha256)
            if folder.exists() or (self.transactions/(expected_sha256+'.json')).exists():
                raise ComfyExtensionError('This publication already has a receipt; inspect it instead of repeating it')
            if len(list(self.transactions.glob('*.json'))) >= MAX_TRANSACTIONS:
                raise ComfyExtensionError('Publication history is full; discard an old rollback snapshot first')
            if shutil.disk_usage(self.root).free < review['new']['size_bytes']+256*1024**2:
                raise ComfyExtensionError('Insufficient staging disk space for extension publication')
            journal = {'schema_version': 1, 'transaction_id': expected_sha256,
                       'plan': self._plan(review), 'phase': 'staging', 'updated_at_ns': time.time_ns()}
            journal = self._save(journal, 'staging')
            write_record(self.root, 'pending.json', {'transaction_id': expected_sha256})
            try:
                folder.mkdir(mode=0o700)
                stage = folder/'new'
                stage.mkdir()
                for entry in ComfyExtensionInventory._tree(Path(source), check_active=check_active):
                    check_active()
                    relative = entry[0]
                    target = stage/relative
                    if entry[1] == 'directory':
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    original = Path(source)/relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with original.open('rb') as incoming, target.open('xb') as outgoing:
                        remaining = entry[1]
                        while data := incoming.read(min(1024**2, remaining+1)):
                            check_active()
                            remaining -= len(data)
                            if remaining < 0:
                                raise ComfyExtensionError('Source changed during publication staging')
                            outgoing.write(data)
                        outgoing.flush()
                        os.fsync(outgoing.fileno())
                    os.chmod(target, 0o755 if original.stat().st_mode & 0o111 else 0o644)
                if _snapshot(stage, check_active) != review['new']:
                    raise ComfyExtensionError('Staged extension differs from its reviewed source')
                if review['old_name'] and _snapshot(self.inventory.root/review['old_name'], check_active) != review['old']:
                    raise ComfyExtensionError('Installed extension changed during staging')
                if review['target_name'] != review['old_name'] and (self.inventory.root/review['target_name']).exists():
                    raise ComfyExtensionError('Publication destination became occupied during staging')
                check_active()
                journal = self._save(journal, 'publishing')
                # Past this point cancellation must not leave a half-published
                # package. Finish the short rename/receipt sequence or recover.
                if review['old_name']:
                    os.rename(self.inventory.root/review['old_name'], folder/'previous')
                    _fsync_directory(self.inventory.root)
                    _fsync_directory(folder)
                os.rename(stage, self.inventory.root/review['target_name'])
                _fsync_directory(self.inventory.root)
                _fsync_directory(folder)
                self._set_installed(name, review['component'])
                journal['published_at_ns'] = time.time_ns()
                journal = self._save(journal, 'completed')
                self.pending.unlink()
                _fsync_directory(self.root)
                return {'transaction_id': expected_sha256, 'phase': 'completed', 'component': review['component'],
                        'target_name': review['target_name'], 'takes_effect': 'next_start', 'runs_extension_code': False}
            except Exception:
                self._recover(journal)
                raise

    def _recover(self, journal):
        """Restore the pre-publication state without deleting either source."""
        plan = journal['plan']
        write_record(self.root, 'pending.json', {'transaction_id': journal['transaction_id']})
        # Staging never changes the live package or its installed receipt.
        if journal['phase'] != 'staging':
            folder = self._folder(journal['transaction_id'])
            target = self.inventory.root/plan['target_name']
            previous = folder/'previous'
            old_target = self.inventory.root/plan['old_name'] if plan['old_name'] else None
            current = _snapshot(target, lambda: None)
            backup = _snapshot(previous, lambda: None)
            # Before any rename, the old package can still occupy the target name.
            unchanged = old_target == target and current == plan['old'] and backup is None
            if current is not None and not unchanged:
                if current != plan['new']:
                    raise ComfyExtensionError('Publication target changed; preserve it for manual recovery')
                if (folder/'rejected').exists():
                    raise ComfyExtensionError('Publication recovery already holds a rejected tree; inspect it')
                os.rename(target, folder/'rejected')
                _fsync_directory(self.inventory.root)
                _fsync_directory(folder)
            if backup is not None:
                if backup != plan['old'] or old_target is None or old_target.exists():
                    raise ComfyExtensionError('Previous extension identity changed; preserve it for manual recovery')
                os.rename(previous, old_target)
                _fsync_directory(self.inventory.root)
                _fsync_directory(folder)
            elif old_target is not None and _snapshot(old_target, lambda: None) != plan['old']:
                raise ComfyExtensionError('Previous extension is unavailable; publication recovery is incomplete')
            self._set_installed(plan['name'], plan['previous_component'])
        journal = self._save(journal, 'recovered')
        self.pending.unlink(missing_ok=True)
        _fsync_directory(self.root)
        return {'transaction_id': journal['transaction_id'], 'phase': journal['phase'], 'previous_state_restored': True}

    def recover(self, *, confirmed, transaction_id=None):
        if confirmed is not True:
            raise ComfyExtensionError('Confirm recovery of the interrupted extension change')
        self._roots()
        with component_execution_lock(self.root):
            has_marker = self.pending.exists() or self.pending.is_symlink()
            if has_marker:
                _real(self.pending)
                marker = read_bounded_json(self.pending, max_bytes=1024)
                if transaction_id is not None and transaction_id != marker['transaction_id']:
                    raise ComfyExtensionError('Recover the currently pending publication first')
                transaction_id = marker['transaction_id']
            journal = self._load(transaction_id)
            if not has_marker and journal['phase'] not in {'staging', 'publishing', 'rolling_back'}:
                raise ComfyExtensionError('This publication does not need interrupted-work recovery')
            write_record(self.root, 'pending.json', {'transaction_id': transaction_id})
            if journal['phase'] in {'rolling_back', 'rolled_back'}:
                return self._finish_rollback(journal)
            return self._recover(journal)

    def history(self):
        rows = []
        pending_id = None
        if self.pending.exists() or self.pending.is_symlink():
            _real(self.pending)
            pending_id = read_bounded_json(self.pending, max_bytes=1024)['transaction_id']
            self._folder(pending_id)
        if self.transactions.exists() or self.transactions.is_symlink():
            _real(self.transactions)
            for index, path in enumerate(self.transactions.glob('*.json')):
                if index >= MAX_TRANSACTIONS:
                    raise ComfyExtensionError('Extension publication history exceeds its limit')
                journal = self._load(path.stem)
                rows.append({'transaction_id': path.stem, 'phase': journal['phase'],
                    'name': journal['plan']['name'], 'target_name': journal['plan']['target_name'],
                    'component': journal['plan']['component'], 'updated_at_ns': journal['updated_at_ns'],
                    'verification': journal.get('verification'),
                    'had_previous': journal['plan']['old'] is not None})
        return {'transactions': sorted(rows, key=lambda row: row['updated_at_ns'], reverse=True),
                'pending_transaction_id': pending_id,
                'recovery_required': self.pending.exists() or self.pending.is_symlink()
                    or any(row['phase'] in {'staging', 'publishing', 'rolling_back'} for row in rows), 'limit': MAX_TRANSACTIONS}

    def rollback_review(self, transaction_id, *, check_active=lambda: None):
        self.assert_ready()
        journal = self._load(transaction_id)
        if journal['phase'] != 'completed':
            raise ComfyExtensionError('Only a completed publication can be rolled back')
        plan = journal['plan']
        if self._installed(plan['name']) != plan['component']:
            raise ComfyExtensionError('A later publication owns this extension; roll it back first')
        rows = self.inventory.inventory()
        if any(row['name'].removesuffix('.disabled').casefold() == plan['name'].casefold() for row in rows['removed_extensions']):
            raise ComfyExtensionError('Resolve the removed extension copy before rollback')
        names = [name for name in (plan['name'], plan['name']+'.disabled')
                 if (self.inventory.root/name).exists() or (self.inventory.root/name).is_symlink()]
        if len(names) != 1:
            raise ComfyExtensionError('The current extension location is missing or ambiguous')
        current = _snapshot(self.inventory.root/names[0], check_active)
        previous = _snapshot(self._folder(transaction_id)/'previous', check_active)
        if previous != plan['old']:
            raise ComfyExtensionError('The retained previous extension changed; preserve it for manual recovery')
        review = {'transaction_id': transaction_id, 'current_name': names[0], 'current': current,
                  'restore_name': plan['old_name'], 'previous': previous, 'component': plan['component']}
        return {**review, 'review_sha256': _digest(review)}

    def rollback(self, transaction_id, *, expected_sha256, confirmed, check_active=lambda: None):
        if confirmed is not True:
            raise ComfyExtensionError('Confirm the reviewed extension rollback')
        self._roots()
        with component_execution_lock(self.root):
            review = self.rollback_review(transaction_id, check_active=check_active)
            if review['review_sha256'] != expected_sha256:
                raise ComfyExtensionError('Extension changed. Review rollback again')
            journal = self._load(transaction_id)
            journal['rollback'] = review
            journal = self._save(journal, 'rolling_back')
            write_record(self.root, 'pending.json', {'transaction_id': transaction_id})
            return self._finish_rollback(journal)

    def _finish_rollback(self, journal):
        plan, review = journal['plan'], journal['rollback']
        folder = self._folder(journal['transaction_id'])
        if (review['current_name'] not in {plan['name'], plan['name']+'.disabled'}
                or _digest({key: value for key, value in review.items() if key != 'review_sha256'}) != review['review_sha256']):
            raise ComfyExtensionError('Rollback review identity differs')
        current = self.inventory.root/review['current_name']
        displaced = folder/'rolled_forward'
        previous = folder/'previous'
        saved = _snapshot(displaced, lambda: None)
        if saved is None:
            if _snapshot(current, lambda: None) != review['current']:
                raise ComfyExtensionError('Extension changed during rollback; recovery requires inspection')
            os.rename(current, displaced)
            _fsync_directory(self.inventory.root)
            _fsync_directory(folder)
        elif saved != review['current']:
            raise ComfyExtensionError('Retained rollback source changed; recovery requires inspection')
        if plan['old_name']:
            old_target = self.inventory.root/plan['old_name']
            backup = _snapshot(previous, lambda: None)
            if backup is not None:
                if backup != plan['old'] or old_target.exists():
                    raise ComfyExtensionError('Previous extension cannot be restored without overwriting a changed path')
                os.rename(previous, old_target)
                _fsync_directory(self.inventory.root)
                _fsync_directory(folder)
            elif _snapshot(old_target, lambda: None) != plan['old']:
                raise ComfyExtensionError('Previous extension is unavailable during rollback recovery')
        self._set_installed(plan['name'], plan['previous_component'])
        journal = self._save(journal, 'rolled_back')
        self.pending.unlink(missing_ok=True)
        _fsync_directory(self.root)
        return {'transaction_id': journal['transaction_id'], 'phase': 'rolled_back', 'previous_state_restored': True}

    def discard_review(self, transaction_id, *, check_active=lambda: None):
        self.assert_ready()
        journal = self._load(transaction_id)
        if journal['phase'] not in {'completed', 'recovered', 'rolled_back'}:
            raise ComfyExtensionError('Recover the incomplete publication before discarding its files')
        folder = self._folder(transaction_id)
        snapshots = {}
        for path in folder.iterdir() if folder.exists() else ():
            _real(path)
            if path.name not in {'new', 'previous', 'rejected', 'rolled_forward'} or not path.is_dir():
                raise ComfyExtensionError('Unrecognized publication file; inspect it before deletion')
            snapshots[path.name] = _snapshot(path, check_active)
        review = {'transaction_id': transaction_id, 'snapshots': snapshots,
                  'journal_sha256': _digest(journal),
                  'size_bytes': sum(row.get('size_bytes', 0) for row in snapshots.values()),
                  'installed_extensions_preserved': True}
        return {**review, 'review_sha256': _digest(review)}

    def discard(self, transaction_id, *, expected_sha256, confirmed, check_active=lambda: None):
        if confirmed is not True:
            raise ComfyExtensionError('Confirm deletion of the retained publication snapshot')
        self._roots()
        with component_execution_lock(self.root):
            review = self.discard_review(transaction_id, check_active=check_active)
            if review['review_sha256'] != expected_sha256:
                raise ComfyExtensionError('Retained publication files changed. Review again')
            folder = self._folder(transaction_id)
            # The current installed tree and durable identity are outside this
            # exact, resolved transaction directory.
            if folder.resolve().parent != self.transactions.resolve():
                raise ComfyExtensionError('Publication cleanup escaped its owned directory')
            if folder.exists():
                _real(folder)
                shutil.rmtree(folder)
            # Keep the journal outside the deletable tree until all payloads
            # are gone, so interrupted cleanup can always be reviewed again.
            (self.transactions/(transaction_id+'.json')).unlink()
            _fsync_directory(self.transactions)
            return {'transaction_id': transaction_id, 'discarded': True, 'installed_extensions_preserved': True}
