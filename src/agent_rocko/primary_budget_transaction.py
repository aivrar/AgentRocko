"""Recover a primary budget publication before the normal launcher compares the file and SQLite."""
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .bounded_json import read_bounded_json
from .native_cli_runtime import sync_directory


def _marker(path):
    return path.with_name(path.name + ".primary-pending")


def _database_reference(path, database):
    try:
        return os.path.relpath(database.resolve(), path.parent.resolve())
    except ValueError:  # A separate volume on Windows.
        return str(database.resolve())


def _connect(path, entry):
    database = path.parent / entry["database"]
    if database.is_symlink() or not database.is_file():
        raise ValueError("Primary budget recovery requires the original resource database")
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA synchronous=FULL")
    return db


def _budget(configuration):
    return json.dumps(configuration.budget.as_dict(), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode()


def write_document(path, value):
    # Use the same compact encoding and byte bound as the launcher's configuration reader.
    from .global_resource_configuration import MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    limit = MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES * (2 if path.name.endswith(".primary-pending") else 1)
    if len(data) > limit or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Invalid primary budget document")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".primary-budget-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def prepare(path, database, before, after):
    write_document(_marker(path), {"database": _database_reference(path, database), "broker": before.broker_id,
        "previous": hashlib.sha256(before.to_json()).hexdigest(), "previous_budget": hashlib.sha256(_budget(before)).hexdigest(),
        "next": after.as_dict()})


def finish(path, db, before, after):
    marker = _marker(path)
    entry = read_bounded_json(marker, max_bytes=131072)
    new = _budget(after)
    digest = hashlib.sha256(new).hexdigest()
    broker, raw, old = db.execute("SELECT broker_id,budget_json,budget_sha256 FROM global_resource_meta WHERE singleton=1").fetchone()
    if (broker != before.broker_id or broker != after.broker_id or broker != entry["broker"]
            or hashlib.sha256(raw).hexdigest() != old or old not in (entry["previous_budget"], digest)
            or (before != after and hashlib.sha256(before.to_json()).hexdigest() != entry["previous"])):
        raise ValueError("Primary budget recovery found a different broker or configuration")
    if old != digest:
        receipt = json.dumps({"schema_version": 1, "event_type": "resources.primary_provider.changed",
            "broker_id": broker, "prior_budget_sha256": old, "next_budget_sha256": digest},
            sort_keys=True, separators=(",", ":")).encode()
        db.execute("CREATE TABLE IF NOT EXISTS global_resource_reconfigurations (sequence INTEGER PRIMARY KEY "
                   "AUTOINCREMENT,receipt_json BLOB NOT NULL,receipt_sha256 TEXT NOT NULL)")
        db.execute("INSERT INTO global_resource_reconfigurations(receipt_json,receipt_sha256) VALUES(?,?)",
                   (receipt, hashlib.sha256(receipt).hexdigest()))
        db.execute("UPDATE global_resource_meta SET budget_json=?,budget_sha256=? WHERE singleton=1", (new, digest))
    # The redo record survives either boundary. No acquisition or lease is replayed.
    write_document(path, after.as_dict())
    db.commit()
    marker.unlink(missing_ok=True)
    sync_directory(path.parent)


def _selection(path):
    return path.with_name(path.name + ".primary-selection")


def stage_selection(path, broker, revision, provider):
    """A queued selection can outlive its server before the live budget transaction starts."""
    path = Path(path)
    record = _selection(path)
    candidates = []
    if record.exists():
        previous = read_bounded_json(record, max_bytes=8192)
        candidates = [item for item in previous["candidates"] if item["revision"] < revision][-1:]
    write_document(record, {"broker": broker.broker_id, "database": _database_reference(path, broker.database_path),
                            "candidates": [*candidates, {"revision": revision, "provider": provider}]})


def clear_selection(path):
    _selection(Path(path)).unlink(missing_ok=True)


def recover_selection(path, configuration):
    from .harness_settings import STATUS_ENV, resource_inputs
    record = _selection(path)
    launch = os.environ.get(STATUS_ENV)
    if not launch or not record.is_file():
        return configuration
    try:
        entry = read_bounded_json(record, max_bytes=8192)
    except FileNotFoundError:
        return configuration
    # Only a launcher that read the committed revision can apply it. The running server's
    # exported revision predates the save, including while work is still using the old model.
    revision = json.loads(launch)["revision"]
    committed = [item for item in entry["candidates"] if item["revision"] <= revision]
    inputs = resource_inputs(os.environ)
    if not committed or committed[-1]["provider"] != inputs["phase_provider_ids"]["worker"]:
        return configuration
    if entry["broker"] != configuration.broker_id:
        raise ValueError("The saved primary belongs to another broker")
    desired = configuration.with_phase_provider_routes(**inputs, upgrade_generated_defaults=False)
    if desired.provider_quota_limits != configuration.provider_quota_limits:
        raise ValueError("The primary cannot change provider quota accounting")
    if desired != configuration:
        with closing(_connect(path, entry)) as db:
            db.execute("BEGIN IMMEDIATE")
            prepare(path, path.parent / entry["database"], configuration, desired)
            finish(path, db, configuration, desired)
    clear_selection(path)
    return desired


def recover(path, configuration):
    marker = _marker(path)
    if not marker.is_file():
        return configuration
    from .global_resource_configuration import GlobalResourceConfiguration
    try:
        entry = read_bounded_json(marker, max_bytes=131072)
    except FileNotFoundError:
        return GlobalResourceConfiguration.from_file(path)
    with closing(_connect(path, entry)) as db:
        db.execute("BEGIN IMMEDIATE")
        # A concurrent writer may already have finished while this reader waited for the database.
        current = GlobalResourceConfiguration.from_dict(read_bounded_json(path, max_bytes=131072))
        if not marker.exists():
            return current
        next_config = GlobalResourceConfiguration.from_dict(read_bounded_json(marker, max_bytes=131072)["next"])
        finish(path, db, current, next_config)
        return next_config
