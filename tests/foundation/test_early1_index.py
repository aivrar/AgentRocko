"""early1: before caught_up, a CARRIED index (opened as it stood, having said caught_up on an earlier start: the meta
marker caught_up_once) answers at once through LogIndex.early(), counting only the rows of files present on disk now
(by identity, a plain file no shorter than its held offset; an identity two files share is left out): a lower bound,
never more than the logs hold. One EarlyRead is one request: one read connection, one moment of the index. A new,
rebuilt, never-caught-up or not yet opened index gives no early answer (None: the caller scans). Real files, the
real index; the index thread is held (hold()) so no pass runs while the early answer is read. Every fifth row is a
failure (level ERROR), so failures() counts rows of files gone unless it is filtered too."""
import gzip
import json
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from agent_rocko.log_index import IndexTimeout, LogIndex

DAY_NS = 86400 * 10**9


def _at(n: int, now: int) -> int:
    return now - (100_000 - n) * 10**6


def _rows(first: int, count: int, now: int) -> bytes:
    return "".join(json.dumps({"event_id": f"e{n:06d}", "occurred_at_ns": _at(n, now),
                               "level": "ERROR" if n % 5 == 0 else "INFO", "component": "c",
                               "event_type": "row.early", "outcome": "observed", "message": "m",
                               "correlation": {}}) + "\n" for n in range(first, first + count)).encode()


def _three_files(root: Path, now: int) -> dict[str, Path]:
    """Two archives (a .gz, the oldest, and a plain .pending) and the live file, 100 rows each (20 failures each)."""
    root.mkdir(parents=True, exist_ok=True)
    files = {"gz": root / "operations.20261120T000000000000Z.00000001.jsonl.gz",
             "pending": root / "operations.20261121T000000000000Z.00000002.jsonl.pending",
             "live": root / "operations.jsonl"}
    files["gz"].write_bytes(gzip.compress(_rows(0, 100, now)))
    files["pending"].write_bytes(_rows(100, 100, now))
    files["live"].write_bytes(_rows(200, 100, now))
    return files


def _index(root: Path) -> LogIndex:
    index = LogIndex(root)
    index.history_ns = 7 * DAY_NS
    return index


def _caught_up_once(root: Path) -> None:
    """A first start reads every file and says caught_up (the marker is written then)."""
    index = _index(root)
    for _ in range(20):
        index.run_pass()
        if index._caught_up_said:
            break
    assert index._caught_up_said
    index._close()


def _held(root: Path) -> LogIndex:
    """A later start: the thread runs but is held (no pass); the index file is opened as _connect does."""
    index = _index(root)
    index.hold(fallback_seconds=600)
    index.start()
    assert index.status()["carried"] is None, "not opened yet: not known"
    assert index.early(["main"]) is None, "before the index file was opened: no early answer"
    index._connect()
    return index


def _count(view) -> int:
    rows, _more = view.event_types(stores=["main"], since_ns=None, until_ns=None, prefix=None, limit=10)
    return sum(row["count"] for row in rows)


def _failed(view) -> int:
    counts, _rows_found = view.failures(stores=["main"], since_ns=None, until_ns=None, limit=10)
    return counts["total"]


def test_early1_only_a_carried_index_that_said_caught_up_before_answers_early(tmp_path):
    """E1: a new index, one whose first reading never finished, one built again (unreadable) and one of another
    format are not carried; one that said caught_up on an earlier start is."""
    now = time.time_ns()
    _three_files(tmp_path, now)
    new = _index(tmp_path)
    new._connect()
    assert new.status()["carried"] is False, "a new file has no marker"
    new.run_pass()  # One pass only: if not caught up, the marker is not there yet.
    said = new._caught_up_said
    new._close()
    again = _index(tmp_path)
    again._connect()
    assert again.status()["carried"] is said, "carried only once caught_up was said"
    again._close()
    _caught_up_once(tmp_path)
    index = _held(tmp_path)
    try:
        assert index.status()["carried"] is True
        with index.early(["main"]) as view:
            assert view.facts["early"] and view.facts["lower_bound"] and view.facts["carried"]
            assert _count(view) == 300 and _failed(view) == 60, view.facts
            assert view.facts["files_left_out"] == {"main": 0}, view.facts
            assert view.facts["high_water_ns"]["main"] == _at(299, now)
    finally:
        index.stop()
    index._close()
    for suffix in ("", "-wal", "-shm"):
        Path(str(index.path) + suffix).unlink(missing_ok=True)
    index.path.write_bytes(b"not a database " * 100)
    rebuilt = _index(tmp_path)
    rebuilt._connect()
    assert rebuilt.status()["carried"] is False, "built again: not carried"
    rebuilt._close()
    _caught_up_once(tmp_path)
    db = sqlite3.connect(index.path)
    db.execute("UPDATE meta SET value='other-format' WHERE key='schema'")
    db.commit()
    db.close()
    other = _index(tmp_path)
    other._connect()
    assert other.status()["carried"] is False, "another format is built again: not carried"
    other._close()


def test_early1_a_marker_write_that_failed_is_written_by_a_later_pass(tmp_path):
    """V7: the marker's write fails when caught_up is said (a trigger refuses it); a later pass writes it."""
    now = time.time_ns()
    _three_files(tmp_path, now)
    index = _index(tmp_path)
    db = index._connect()
    db.execute("CREATE TRIGGER no_marker BEFORE INSERT ON meta WHEN NEW.key='caught_up_once' "
               "BEGIN SELECT RAISE(ABORT, 'refused'); END")
    for _ in range(20):
        index.run_pass()
        if index._caught_up_said:
            break
    assert index._caught_up_said
    assert db.execute("SELECT 1 FROM meta WHERE key='caught_up_once'").fetchone() is None
    db.execute("DROP TRIGGER no_marker")
    index.run_pass()
    assert db.execute("SELECT 1 FROM meta WHERE key='caught_up_once'").fetchone() is not None
    index._close()
    later = _index(tmp_path)
    later._connect()
    assert later.status()["carried"] is True
    later._close()


def test_early1_a_file_gone_shorter_or_replaced_lowers_the_count_never_raises_it(tmp_path):
    """E3: after the first start, while AR is down: the .gz is deleted, the live file is cut shorter than its held
    offset, and the .pending is replaced by a file of the same name and other rows. The early answer counts none of
    the three files' held rows (300 held, 60 failures; the files on disk hold other rows): 0."""
    now = time.time_ns()
    files = _three_files(tmp_path, now)
    _caught_up_once(tmp_path)
    files["gz"].unlink()
    files["live"].write_bytes(_rows(200, 40, now))  # Shorter than the offset held: a restore or a hand edit.
    files["pending"].write_bytes(_rows(500, 100, now))  # Same name, another first line: another file.
    index = _held(tmp_path)
    try:
        with index.early(["main"]) as view:
            assert _count(view) == 0 and view.facts["files_left_out"] == {"main": 3}, view.facts
            assert view.facts["high_water_ns"] == {"main": None}
            assert _failed(view) == 0
            span = view.span(["main"])["main"]
            assert span["from_ns"] is None and span["to_ns"] is None and span["logs_from_ns"] is None, span
            found, more, _late = view.search(stores=["main"], since_ns=None, until_ns=None, limit=10)
            assert found == [] and not more
    finally:
        index.stop()


def test_early1_the_oldest_file_gone_one_moment_one_request_and_first_lines_read_once(tmp_path, monkeypatch):
    """E3/V4/V5 with the oldest file (.gz) gone: 200 rows and 40 failures counted; span from_ns and logs_from_ns are
    the oldest present file's. V1: while the EarlyRead is open another connection removes the live file's rows and
    its files row and commits: the answer does not change (one moment); a query after close() raises. V3: a second
    early() reads no first line of an unchanged file."""
    now = time.time_ns()
    files = _three_files(tmp_path, now)
    _caught_up_once(tmp_path)
    files["gz"].unlink()
    index = _held(tmp_path)
    read_first_lines = []
    real = LogIndex._identity
    monkeypatch.setattr(LogIndex, "_identity", staticmethod(lambda path: read_first_lines.append(path) or real(path)))
    writer = sqlite3.connect(index.path, isolation_level=None)
    try:
        view = index.early(["main"])
        assert len(read_first_lines) == 2
        assert _count(view) == 200 and _failed(view) == 40, view.facts
        assert view.facts["files_left_out"] == {"main": 1}, view.facts
        span = view.span(["main"])["main"]
        assert span["from_ns"] == _at(100, now) and span["logs_from_ns"] == _at(100, now), span
        assert span["to_ns"] == _at(299, now), span
        live_id = writer.execute("SELECT file_id FROM files WHERE name='operations.jsonl'").fetchone()[0]
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM rows WHERE file_id=?", (live_id,))
        writer.execute("DELETE FROM files WHERE file_id=?", (live_id,))
        writer.execute("COMMIT")
        assert _count(view) == 200 and _failed(view) == 40, "one moment of the index"
        view.close()
        with pytest.raises(RuntimeError):
            _count(view)
        with index.early(["main"]) as again:
            assert len(read_first_lines) == 2, "unchanged files: no first line read again"
            assert _count(again) == 100
    finally:
        writer.close()
        index.stop()


def test_early1_an_identity_two_files_share_is_left_out_and_the_listing_has_the_reads_time(tmp_path):
    """V2: a copy of the .pending under another archive name: two files on disk with one first line: unsure, so
    the held .pending counts none (the .gz and the live file: 200). V3: the listing counts against the read's time:
    no time left: IndexTimeout."""
    now = time.time_ns()
    files = _three_files(tmp_path, now)
    _caught_up_once(tmp_path)
    shutil.copyfile(files["pending"], tmp_path / "operations.20261121T120000000000Z.00000003.jsonl.pending")
    index = _held(tmp_path)
    try:
        with index.early(["main"]) as view:
            assert _count(view) == 200 and view.facts["files_left_out"] == {"main": 1}, view.facts
        with pytest.raises(IndexTimeout):
            index.early(["main"], budget=0.0)
    finally:
        index.stop()
