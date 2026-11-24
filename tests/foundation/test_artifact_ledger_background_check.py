"""Source277: the evidence ledger's full check runs in the background after a start. Writes and the storage view wait
for it, bounded, and fail closed. A failed check is reported at once. Busy means retry. A full store is not an
inconsistent one. The optional graph checkpoint skips instead of waiting."""
import hashlib
import sqlite3
import threading
import time

import pytest

import agent_rocko.durable_agent_graph as graph_module
import agent_rocko.harness_artifact_capacity as capacity_module
from agent_rocko.harness_artifact_capacity import (INCONSISTENT_LEDGER, MAX_ARTIFACT_STORE_FILES,
                                                   HarnessArtifactCapacityError, HarnessArtifactLedgerUnverified)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore

CHECK_THREAD = 'artifact-ledger-verify'


def _rows(root):
    db = sqlite3.connect(root / 'capacity.sqlite3')
    try:
        return db.execute('SELECT COUNT(*) FROM allocations').fetchone()[0]
    finally:
        db.close()


def _edit(root, *statements):
    db = sqlite3.connect(root / 'capacity.sqlite3')
    for statement in statements:
        db.execute(statement)
    db.commit()
    db.close()


def _settled(capacity, seconds=10):
    deadline = time.monotonic() + seconds
    while capacity.verification_pending:
        assert time.monotonic() < deadline, 'the ledger check never finished'
        time.sleep(0.01)


def _held_check(monkeypatch):
    """The background check waits until released. The synchronous first-creation check is not held."""
    started, release = threading.Event(), threading.Event()
    real = capacity_module.HarnessArtifactCapacity._check

    def held(db):
        if threading.current_thread().name == CHECK_THREAD:
            started.set()
            assert release.wait(10)
        return real(db)
    monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, '_check', staticmethod(held))
    return started, release


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_start_returns_before_the_check_and_a_write_waits_for_it(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path)  # creates the ledger, checked synchronously as before
    started, release = _held_check(monkeypatch)
    store = ImmutableHarnessArtifactStore(tmp_path)
    assert started.wait(5) and store.capacity.verification_pending
    written = []
    writer = threading.Thread(target=lambda: written.append(store.put_text('after the check')))
    writer.start()
    writer.join(0.3)
    assert writer.is_alive() and written == [] and _rows(tmp_path) == 0
    release.set()
    writer.join(5)
    assert len(written) == 1 and not store.capacity.verification_pending
    status = store.capacity.status()
    assert status['reserved_files'] == 1 and status['ledger'] == 'verified' and status['pressure'] == 'normal'


@pytest.mark.parametrize('damage', ['UPDATE totals SET bytes=bytes+1', 'UPDATE totals SET files=files+1',
                                    'DELETE FROM allocations'])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_inconsistent_ledger_starts_refuses_writes_and_reports_once(tmp_path, monkeypatch, damage):
    store = ImmutableHarnessArtifactStore(tmp_path)
    kept = store.put_text('kept evidence')
    _edit(tmp_path, damage)
    rows = _rows(tmp_path)
    started, release = _held_check(monkeypatch)
    reopened = ImmutableHarnessArtifactStore(tmp_path)  # the start no longer fails
    assert started.wait(5)
    reasons = []
    reopened.capacity.on_verification_failed(reasons.append)  # registered while the check runs
    release.set()
    with pytest.raises(ValueError, match=INCONSISTENT_LEDGER):
        reopened.put_text('new evidence')
    status = reopened.capacity.status()
    assert status['ledger'] == 'failed' and status['pressure'] == 'exhausted'
    _settled(reopened.capacity)
    assert reasons == [INCONSISTENT_LEDGER]
    late = []
    reopened.capacity.on_verification_failed(late.append)  # registered after it failed: told at once
    assert late == [INCONSISTENT_LEDGER] and reasons == [INCONSISTENT_LEDGER]
    assert _rows(tmp_path) == rows
    assert reopened.read(kept) == b'kept evidence'


@pytest.mark.parametrize('where', ['scan', 'connection'])
def test_any_other_check_error_releases_waiters_and_fails_closed(tmp_path, monkeypatch, where):
    ImmutableHarnessArtifactStore(tmp_path)
    if where == 'scan':
        def broken(db):
            raise sqlite3.DatabaseError('database disk image is malformed')
        monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, '_check', staticmethod(broken))
        expected = 'DatabaseError'
    else:
        real = capacity_module.HarnessArtifactCapacity._connection

        def connection(self):
            if threading.current_thread().name == CHECK_THREAD:
                raise RuntimeError('simulated failure before the scan')
            return real(self)
        monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, '_connection', connection)
        expected = 'RuntimeError'
    store = ImmutableHarnessArtifactStore(tmp_path)
    started = time.monotonic()
    with pytest.raises(ValueError, match=rf'could not be verified \({expected}\)'):
        store.put_text('x')
    assert time.monotonic() - started < 5
    assert store.capacity.status()['ledger'] == 'failed' and _rows(tmp_path) == 0


def test_a_busy_ledger_is_retried_and_never_called_inconsistent(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path)
    monkeypatch.setattr(capacity_module, 'LEDGER_LOCK_TIMEOUT_SECONDS', 0.05)
    monkeypatch.setattr(capacity_module, 'LEDGER_BUSY_RETRY_SECONDS', 0.02)
    holder = sqlite3.connect(tmp_path / 'capacity.sqlite3', isolation_level=None, check_same_thread=False)
    real = capacity_module.HarnessArtifactCapacity._check
    attempts = []

    def check(db):
        if threading.current_thread().name == CHECK_THREAD:
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                # A real writer takes the ledger before the scan's first read; it lets go a little later.
                holder.execute('BEGIN EXCLUSIVE')
                threading.Timer(0.3, holder.rollback).start()
        return real(db)
    monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, '_check', staticmethod(check))
    try:
        store = ImmutableHarnessArtifactStore(tmp_path)
        artifact = store.put_text('after a busy check')
        assert len(attempts) >= 2
        assert store.read(artifact) == b'after a busy check'
        assert store.capacity.status()['ledger'] == 'verified'
    finally:
        holder.close()


def test_the_check_holds_only_a_read_lock_so_another_writer_can_start(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path)
    reading, release = threading.Event(), threading.Event()
    real = capacity_module.HarnessArtifactCapacity._check

    def check(db):
        result = real(db)  # its reads have run, so the scan's lock is held until its transaction ends
        if threading.current_thread().name == CHECK_THREAD:
            reading.set()
            assert release.wait(10)
        return result
    monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, '_check', staticmethod(check))
    store = ImmutableHarnessArtifactStore(tmp_path)
    other = sqlite3.connect(tmp_path / 'capacity.sqlite3', isolation_level=None, timeout=0.2)
    try:
        assert reading.wait(5)
        other.execute('BEGIN IMMEDIATE')  # a writer starting elsewhere is not blocked by the scan
        other.execute('ROLLBACK')
    finally:
        release.set()
        other.close()
    _settled(store.capacity)
    assert store.capacity.status()['ledger'] == 'verified'


def test_a_check_that_does_not_finish_in_time_refuses_and_writes_nothing(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path)
    started, release = _held_check(monkeypatch)
    monkeypatch.setattr(capacity_module, 'LEDGER_VERIFY_WAIT_SECONDS', 0.1)
    store = ImmutableHarnessArtifactStore(tmp_path)
    try:
        assert started.wait(5)
        began = time.monotonic()
        with pytest.raises(HarnessArtifactLedgerUnverified):
            store.put_text('too early')
        with pytest.raises(HarnessArtifactLedgerUnverified):
            store.capacity.status()
        assert time.monotonic() - began < 2 and _rows(tmp_path) == 0
    finally:
        release.set()
    _settled(store.capacity)
    assert store.read(store.put_text('after the check')) == b'after the check'


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_totals_over_the_file_cap_are_a_full_store_not_an_inconsistent_one(tmp_path):
    ImmutableHarnessArtifactStore(tmp_path)
    count = MAX_ARTIFACT_STORE_FILES + 1
    db = sqlite3.connect(tmp_path / 'capacity.sqlite3')
    db.executemany('INSERT INTO allocations VALUES (?,1)',
                   ((hashlib.sha256(str(index).encode()).hexdigest(),) for index in range(count)))
    db.execute('UPDATE totals SET bytes=?, files=?', (count, count))
    db.commit()
    db.close()
    store = ImmutableHarnessArtifactStore(tmp_path)
    with pytest.raises(HarnessArtifactCapacityError, match='storage is full'):
        store.put_text('one more')
    status = store.capacity.status()
    assert status['ledger'] == 'verified' and status['pressure'] == 'exhausted' and status['reserved_files'] == count


def test_due_graph_checkpoint_skips_while_the_ledger_is_checked(tmp_path, monkeypatch):
    from tests.foundation.test_agent_graph_checkpoint import authority
    from tests.foundation.test_durable_agent_graph import _root_and_child
    monkeypatch.setattr(graph_module, 'GRAPH_CHECKPOINT_INTERVAL', 2)
    writer = authority(tmp_path, checkpoints=False)
    _root_and_child(writer)
    ImmutableHarnessArtifactStore(tmp_path / 'artifacts')  # an existing ledger, so the next open checks in background
    started, release = _held_check(monkeypatch)
    try:
        reader = authority(tmp_path)
        assert started.wait(5)
        began = time.monotonic()
        assert reader.checkpoint_if_due()['state'] == 'busy'
        assert time.monotonic() - began < 1
    finally:
        release.set()
    _settled(reader._checkpoint_archive.artifacts.capacity)
    assert reader.checkpoint_if_due()['state'] == 'captured'


def test_fabric_reports_a_failed_ledger_check_in_the_operations_log(tmp_path):
    from tests.foundation.test_orchestrator_fabric import _fabric
    root = tmp_path / 'state' / 'harness' / 'artifacts'
    ImmutableHarnessArtifactStore(root).put_text('kept evidence')
    _edit(root, 'UPDATE totals SET files=files+1')
    fabric = _fabric(tmp_path)  # starts
    deadline = time.monotonic() + 10
    while True:
        records = fabric.operation_log.tail(limit=20, event_type='harness.artifacts.ledger_check_failed')
        if records or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    assert len(records) == 1
    assert records[0]['level'] == 'ERROR' and records[0]['details']['reason'] == INCONSISTENT_LEDGER
    assert fabric.artifact_store.capacity.status()['ledger'] == 'failed'
