"""Source279: small evidence is written as one row in inline.sqlite3. Each database counts its own and every
admission adds both; a row's admission never opens the ledger; the table's start check gates every write; rows stop
before a process file size limit; readers never hold the WAL; reference_for and read agree."""
import hashlib
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

import agent_rocko.harness_artifact_capacity as capacity_module
import agent_rocko.harness_artifacts as artifacts_module
import agent_rocko.harness_inline_artifacts as inline_module
from agent_rocko.harness_artifact_capacity import HarnessArtifactCapacityError
from agent_rocko.harness_artifacts import INLINE_MAX_BYTES, ImmutableHarnessArtifactStore
from agent_rocko.harness_inline_artifacts import AUDIT_QUERY, INCONSISTENT_INLINE, INLINE_CHECK_THREAD, INLINE_DATABASE


def _db(root):
    return sqlite3.connect(root / INLINE_DATABASE)


def _one(root, query, *args):
    db = _db(root)
    try:
        return db.execute(query, args).fetchone()
    finally:
        db.close()


def _allocations(root):
    db = sqlite3.connect(root / "capacity.sqlite3")
    try:
        return db.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM allocations").fetchone()
    finally:
        db.close()


def _settled(store, seconds=10):
    deadline = time.monotonic() + seconds
    while store.capacity.verification_pending:
        assert time.monotonic() < deadline, "the start checks never finished"
        time.sleep(0.01)


def test_small_content_is_one_row_and_large_content_is_a_file(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    before = time.time_ns()
    small = store.put_text("a tool result")
    created = _one(tmp_path, "SELECT created_ns FROM inline_blobs WHERE digest=?", small.sha256)[0]
    assert before <= created <= time.time_ns()  # each row has its age, for retention
    assert _one(tmp_path, "PRAGMA auto_vacuum") == (2,)  # deleted rows can return their space
    assert not (tmp_path / small.relative_path).exists() and not (tmp_path / small.relative_path).parent.exists()
    assert _one(tmp_path, "SELECT size FROM inline_blobs WHERE digest=?", small.sha256) == (len("a tool result"),)
    assert store.put_text("a tool result") == small  # equal content: the same reference, still one row
    assert _one(tmp_path, "SELECT bytes, rows FROM inline_totals") == (len("a tool result"), 1)
    assert _allocations(tmp_path) == (0, 0)  # no ledger reservation for a row
    large = store.put_bytes(b"L" * (INLINE_MAX_BYTES + 1), media_type="application/octet-stream")
    assert (tmp_path / large.relative_path).is_file()
    assert _one(tmp_path, "SELECT COUNT(*) FROM inline_blobs WHERE digest=?", large.sha256) == (0,)
    assert store.read(small) == b"a tool result" and store.read(large) == b"L" * (INLINE_MAX_BYTES + 1)
    assert set(small.as_dict()) == {"artifact_id", "sha256", "size_bytes", "media_type", "relative_path"}
    assert small.relative_path == f"blobs/sha256/{small.sha256[:2]}/{small.sha256}"


DAMAGE = {
    # name: (change to a row, change to the same content as a file, expected error type, message)
    "changed byte": ("UPDATE inline_blobs SET data=? WHERE digest=?", b"Damaged evidence!", ValueError, "hash failed"),
    "short data": ("UPDATE inline_blobs SET data=? WHERE digest=?", b"Damaged", ValueError, "size failed"),
    "wrong size": ("UPDATE inline_blobs SET size=size+1 WHERE digest=?", None, ValueError, "size failed"),
    "missing": ("DELETE FROM inline_blobs WHERE digest=?", None, FileNotFoundError, ""),
}


@pytest.mark.parametrize("damage", sorted(DAMAGE))
def test_a_damaged_row_fails_on_read_exactly_like_a_damaged_file(tmp_path, monkeypatch, damage):
    statement, replacement, error, message = DAMAGE[damage]
    content = b"original evidence"
    rows = ImmutableHarnessArtifactStore(tmp_path / "rows")
    ref = rows.put_bytes(content, media_type="application/octet-stream")
    db = _db(tmp_path / "rows")
    db.execute(statement, (replacement, ref.sha256) if replacement is not None else (ref.sha256,))
    db.commit()
    db.close()
    with pytest.raises(error, match=message) as from_row:
        rows.read(ref)
    monkeypatch.setattr(artifacts_module, "INLINE_MAX_BYTES", 0)
    files = ImmutableHarnessArtifactStore(tmp_path / "files")
    held = files.put_bytes(content, media_type="application/octet-stream")
    path = tmp_path / "files" / held.relative_path
    if damage == "missing":
        path.unlink()
    elif damage == "wrong size":
        path.write_bytes(content + b"!")
    else:
        path.write_bytes(replacement)
    with pytest.raises(error, match=message) as from_file:
        files.read(held)
    assert type(from_row.value) is type(from_file.value)
    if error is ValueError:
        assert str(from_row.value) == str(from_file.value)


def test_a_row_with_other_bytes_under_the_digest_is_refused_and_nothing_changes(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    ref = store.put_text("held evidence")
    db = _db(tmp_path)
    db.execute("UPDATE inline_blobs SET data=? WHERE digest=?", (b"HELD evidence", ref.sha256))
    db.commit()
    db.close()
    with pytest.raises(ValueError, match="existing artifact content failed integrity verification"):
        store.put_text("held evidence")
    assert _one(tmp_path, "SELECT COUNT(*) FROM inline_blobs") == (1,)
    assert _one(tmp_path, "SELECT bytes, rows FROM inline_totals") == (len("held evidence"), 1)


def test_an_existing_reservation_for_the_digest_is_reused_not_charged_twice(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=4)
    content = b"abcd"
    store.capacity.reserve(hashlib.sha256(content).hexdigest(), 4)  # an interrupted file publication
    reopened = ImmutableHarnessArtifactStore(tmp_path, max_bytes=4)
    artifact = reopened.put_bytes(content, media_type="text/plain")  # does not fit as a row: the file path reuses it
    assert reopened.read(artifact) == content and (tmp_path / artifact.relative_path).is_file()
    assert reopened.capacity.status()["reserved_bytes"] == 4


def test_the_budget_counts_files_and_rows_in_both_directions(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=30_000)
    store.put_bytes(b"a" * 10_000, media_type="application/octet-stream")  # a row
    store.put_bytes(b"b" * 13_000, media_type="application/octet-stream")  # a file: 23,000 of 30,000
    with pytest.raises(HarnessArtifactCapacityError):
        store.put_bytes(b"c" * 8_000, media_type="application/octet-stream")  # a row that counts the file
    assert _one(tmp_path, "SELECT bytes, rows FROM inline_totals") == (10_000, 1)
    with pytest.raises(HarnessArtifactCapacityError):
        store.put_bytes(b"d" * 12_500, media_type="application/octet-stream")  # a file that counts the row
    assert _allocations(tmp_path) == (1, 13_000)
    status = store.capacity.status()
    assert (status["reserved_bytes"], status["inline_bytes"], status["inline_rows"], status["reserved_files"]) == (
        23_000, 10_000, 1, 1)


def test_a_rows_admission_reads_the_ledger_from_memory_until_the_ledger_changes(tmp_path, monkeypatch):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=25_000)
    _settled(store)
    store.put_text("warm")  # the first row reads the ledger once
    opened = []
    real = capacity_module.HarnessArtifactCapacity._connection

    def counted(self):
        opened.append(1)
        return real(self)
    monkeypatch.setattr(capacity_module.HarnessArtifactCapacity, "_connection", counted)
    for index in range(5):
        store.put_text(f"row {index}")
    assert opened == []  # rows never opened the ledger
    store.put_bytes(b"f" * 13_000, media_type="application/octet-stream")  # this process's file updates the total
    opened.clear()
    store.put_text("a row after the file")
    assert opened == []  # the held total was updated by this process's own reservation
    rows = _one(tmp_path, "SELECT rows FROM inline_totals")[0]
    # Another writer changes the ledger: the held total is re-read, so a row that would only fit against the old
    # total is refused (it goes to the file path, which refuses too).
    db = sqlite3.connect(tmp_path / "capacity.sqlite3")
    db.execute("UPDATE totals SET bytes=bytes+9000")
    db.commit()
    db.close()
    with pytest.raises(HarnessArtifactCapacityError):
        store.put_bytes(b"h" * 5_000, media_type="application/octet-stream")  # 22,000 + rows + 5,000 > 25,000
    assert _one(tmp_path, "SELECT rows FROM inline_totals")[0] == rows


def test_inconsistent_row_totals_start_refuse_every_write_and_report_once(tmp_path):
    first = ImmutableHarnessArtifactStore(tmp_path)
    held = first.put_text("kept evidence")
    db = _db(tmp_path)
    db.execute("UPDATE inline_totals SET bytes=bytes+1")
    db.commit()
    db.close()
    store = ImmutableHarnessArtifactStore(tmp_path)  # starts; the check runs in the background
    reasons = []
    store.capacity.on_verification_failed(reasons.append)
    _settled(store)
    with pytest.raises(ValueError, match=INCONSISTENT_INLINE):
        store.put_text("a new row")
    with pytest.raises(ValueError, match=INCONSISTENT_INLINE):
        store.put_bytes(b"F" * (INLINE_MAX_BYTES + 1), media_type="application/octet-stream")
    assert reasons == [INCONSISTENT_INLINE]
    status = store.capacity.status()
    assert status["ledger"] == "failed" and status["pressure"] == "exhausted"
    assert store.read(held) == b"kept evidence"  # existing history stays readable
    assert _allocations(tmp_path) == (0, 0)


def test_a_database_that_cannot_return_deleted_space_is_refused(tmp_path):
    db = _db(tmp_path)
    db.execute("PRAGMA journal_mode=WAL")
    for statement in inline_module._SCHEMA:
        db.execute(statement)
    db.execute("PRAGMA user_version=1")
    db.commit()
    db.close()
    store = ImmutableHarnessArtifactStore(tmp_path)
    reasons = []
    store.capacity.on_verification_failed(reasons.append)
    _settled(store)
    with pytest.raises(ValueError):
        store.put_text("a row")
    assert reasons == ["inline evidence could not be verified (ValueError)"]


def test_a_row_waits_for_the_tables_start_check(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path).put_text("first")
    db = _db(tmp_path)
    db.execute("UPDATE inline_totals SET rows=rows+1")
    db.commit()
    db.close()
    started, release = threading.Event(), threading.Event()
    real = inline_module.InlineArtifactTable._check

    def held(db):
        if threading.current_thread().name == INLINE_CHECK_THREAD:
            started.set()
            assert release.wait(10)
        return real(db)
    monkeypatch.setattr(inline_module.InlineArtifactTable, "_check", staticmethod(held))
    store = ImmutableHarnessArtifactStore(tmp_path)
    assert started.wait(10)
    outcome = []

    def write():
        try:
            store.put_text("second")
            outcome.append("written")
        except ValueError as error:
            outcome.append(str(error))
    writer = threading.Thread(target=write)
    writer.start()
    time.sleep(0.3)
    assert writer.is_alive() and outcome == []  # waiting, not written against unchecked totals
    release.set()
    writer.join(10)
    assert outcome == [INCONSISTENT_INLINE]


CHILD = r"""
import os, resource, sys
from pathlib import Path
limit = 1024 * 1024
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
root = Path(sys.argv[1])
store = ImmutableHarnessArtifactStore(root)
refs = [store.put_bytes(os.urandom(8 * 1024), media_type="application/octet-stream") for _ in range(300)]
assert all(store.read(ref) for ref in refs)
files = sum(1 for ref in refs if (root / ref.relative_path).is_file())
sizes = [(root / name).stat().st_size for name in ("inline.sqlite3", "inline.sqlite3-wal") if (root / name).exists()]
print(files, len(refs) - files, max(sizes))
"""


@pytest.mark.skipif(not hasattr(os, "setrlimit") and sys.platform == "win32", reason="no per-process file limit")
def test_rows_stop_before_the_process_file_size_limit(tmp_path):
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    result = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path)], capture_output=True, text=True,
                            env=environment, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    files, rows, largest = map(int, result.stdout.split())
    assert files > 0 and rows > 0  # rows first, then files once the side database neared half the limit
    assert largest < 1024 * 1024


def test_readers_on_eight_threads_verify_every_read_and_never_hold_the_wal(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    refs = [store.put_text(f"evidence {index}") for index in range(40)]
    failures, stop = [], threading.Event()

    def reader():
        try:
            while not stop.is_set():
                for ref in refs:
                    assert store.read(ref) == f"evidence {refs.index(ref)}".encode()
                    assert store.reference_for(ref.sha256, media_type=ref.media_type) == ref
        except Exception as error:  # noqa: BLE001 - reported below
            failures.append(repr(error))
    readers = [threading.Thread(target=reader) for _ in range(8)]
    for thread in readers:
        thread.start()
    for index in range(60):
        store.put_text(f"more {index}")
    stop.set()
    for thread in readers:
        thread.join(30)
    assert failures == []
    db = _db(tmp_path)
    try:
        busy, _, _ = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        db.close()
    assert busy == 0  # no reader thread left a read transaction open


def test_a_rebuilt_ledger_counts_files_only_and_status_still_sums_both(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=40_000)
    store.put_bytes(b"r" * 10_000, media_type="application/octet-stream")
    store.put_bytes(b"F" * 13_000, media_type="application/octet-stream")
    del store
    (tmp_path / "capacity.sqlite3").unlink()
    rebuilt = ImmutableHarnessArtifactStore(tmp_path, max_bytes=40_000)  # adopts the blob files again
    _settled(rebuilt)
    status = rebuilt.capacity.status()
    assert (status["reserved_bytes"], status["reserved_files"], status["inline_rows"]) == (23_000, 1, 1)
    with pytest.raises(HarnessArtifactCapacityError):
        rebuilt.put_bytes(b"x" * 17_001, media_type="application/octet-stream")  # a file: 23,000 + 17,001


def test_the_start_check_reads_the_size_index_not_every_row(tmp_path):
    ImmutableHarnessArtifactStore(tmp_path).put_text("one row")
    db = _db(tmp_path)
    try:
        plan = " ".join(str(row[-1]) for row in db.execute("EXPLAIN QUERY PLAN " + AUDIT_QUERY))
    finally:
        db.close()
    assert "COVERING INDEX inline_size" in plan, plan


def test_reference_for_answers_from_the_row_first_like_read(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    ref = store.put_text("row evidence")
    stale = tmp_path / ref.relative_path
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"a different, longer file under the same name")
    assert store.reference_for(ref.sha256, media_type=ref.media_type) == ref
    assert store.read(ref) == b"row evidence"


def test_a_read_only_store_reads_rows_the_writer_holds(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    ref = store.put_text("archived row")
    reader = ImmutableHarnessArtifactStore(tmp_path, read_only=True)
    assert reader.read(ref) == b"archived row"
    assert reader.reference_for(ref.sha256, media_type=ref.media_type) == ref
    assert hashlib.sha256(reader.read(ref)).hexdigest() == ref.sha256
