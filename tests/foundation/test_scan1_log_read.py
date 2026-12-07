"""scan1: the log's scan (OperationDebugLog.tail) reads a file a piece at a time, each piece under the locks, with the
stop check between pieces and a wait for the locks bounded by it. A read with a deadline ends inside it, cut and said,
while a writer holds the locks; a writer's append finishes between two pieces; a rotation or a compression before or
during the read is followed (every row once) or the file is cut and said: never skipped silently, never accepted short,
never read twice, never read on from another file with a reused identity; a .gz is read with no file held open between
pieces; the unhurried scan equals the BASE's own read code (copied verbatim below) row for row. Real files, real
threads, the real emit, rotation and compression code; compression is driven by the tests (_compress_soon stubbed)."""
from __future__ import annotations

import gzip
import heapq
import io
import json
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from agent_rocko import operation_debug_log as odl
from agent_rocko.operation_debug_log import (
    MAX_LOG_QUERY_RECORDS,
    OperationDebugLog,
    OperationDebugLogReadError,
    _identifier,
    _positive_int,
    archive_stamp_ns,
)

STAMP = "20261121T{:06d}000000Z"


def _row(number: int, tag: str = "scan1.row", pad: int = 600) -> bytes:
    return json.dumps({"event_id": f"scan1-{number:06d}", "occurred_at_ns": 1_800_000_000_000_000_000 + number,
                       "event_type": tag, "level": "INFO", "component": "t", "message": f"row {number}",
                       "correlation": {}, "details": {"pad": "p" * pad}}, sort_keys=True).encode() + b"\n"


def _row_of(number: int, size: int, tag: str = "scan1.row") -> bytes:
    """A row of exactly `size` bytes, its newline included."""
    bare = len(_row(number, tag, pad=0))
    line = _row(number, tag, pad=size - bare)
    assert len(line) == size
    return line


def _write(path: Path, rows: list[bytes], *, last_newline: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"".join(rows)
    data = data if last_newline else data[:-1]
    path.write_bytes(gzip.compress(data) if path.name.endswith(".gz") else data)


def _archive(log: OperationDebugLog, part: int, suffix: str) -> Path:
    return log.log_root / f"operations.{STAMP.format(part)}.{part:08x}.jsonl.{suffix}"


def _emit(log: OperationDebugLog, message: str) -> dict:
    return log.emit(level="INFO", event_type="scan1.writer", component="t", message=message)


def _ids(rows) -> list[str]:
    return [row["event_id"] for row in rows]


WORK = ("pieces", "bytes_read", "lock_wait_ms", "read_ms", "decode_ms")  # scan2 (N1): counters the base never had,
SAID = (*WORK, "files_listed", "files_skipped_older", "cut_reason")  # and what the read meant and why it was cut.


def _log(tmp_path: Path, *, piece: str = "scan1", **kwargs) -> OperationDebugLog:
    log = OperationDebugLog(tmp_path / "logs", **kwargs)
    log._compress_soon = lambda: None  # The tests drive compression themselves: no thread races them.
    if piece == "scan1":  # scan2 (N2): scan1's piece (the row bound), so these tests' piece edges stay where they were.
        log.read_piece_bytes = log.max_record_bytes
    return log


def _rotate(log: OperationDebugLog, *, compress: bool = True) -> None:
    """The real rotation (a rename under both locks, as emit makes it), then the real compression to its end."""
    with log._lock, log._process_lock():
        log._rotate_if_needed(log.max_file_bytes)
    if compress:
        log._compress_pending()
        assert not any(log.log_root.glob("operations.*.jsonl.pending"))


def _gzs(log: OperationDebugLog) -> list[Path]:
    return sorted(log.log_root.glob("operations.*.jsonl.gz"), key=log._archive_key)


def _after_first_piece(log: OperationDebugLog, then) -> list:
    """`then` runs once, right after the read's first piece (no lock held then)."""
    read_piece, done = log._read_piece, []

    def piece(*args):
        got = read_piece(*args)
        if not done:
            done.append(1)
            then()
        return got

    log._read_piece = piece
    return done


def _before_first_piece(log: OperationDebugLog, then) -> list:
    """`then` runs once, after the listing and before the read's first piece."""
    read_piece, done = log._read_piece, []

    def piece(*args):
        if not done:
            done.append(1)
            then()
        return read_piece(*args)

    log._read_piece = piece
    return done


# The BASE's read code (live operation_debug_log.py cae3f1d4, OperationDebugLog.tail), copied verbatim, only renamed:
# the reference the unhurried scan must equal.
def base_tail(
    self,
    *,
    limit: int = 100,
    event_type: str | None = None,
    correlation: Mapping[str, Any] | None = None,
    on_invalid_json: Callable[[], None] | None = None,
    include_archives: bool = True,
    cancel_check: Callable[[], None] | None = None,
    match: Callable[[dict[str, Any]], bool] | None = None,
    since_ns: int | None = None,
    coverage: dict[str, Any] | None = None,
    stop_check: Callable[[], bool] | None = None,
    newest_by_time: bool = False,
    file_done: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], ...]:
    """The newest `limit` matching rows, oldest first. Source340a: `match` filters rows further (it may also
    only count them and keep none); a rotated file renamed before `since_ns` holds only older rows and is not
    read; `stop_check` returning True stops the read (the request's time is nearly out): the rows of the files
    read whole are returned and the file being read is left out; `coverage`, when given, is filled with what was
    read: files read whole, the oldest and newest row in them, the files skipped by time, and whether matching
    rows were left out by the limit (cut_by_limit) or by the time (cut_by_time).
    Source346a: within one file the rows kept are the last ones written; with `newest_by_time` they are the
    newest by occurred_at_ns instead (equal times: the last written), oldest first. emit stamps a row's time before
    it takes the lock, so rows can be written out of time order; a reader that pages by time (logs.read) asks
    for this, or a row written before older-stamped rows could fall out of every page.
    Step 1 slice 3: `file_done`, when given, is called once for each file read whole and accepted (never for the
    file a `stop_check` cut), so a caller that counts per file keeps only the counts of files read whole."""
    limit = _positive_int(limit, "limit", maximum=MAX_LOG_QUERY_RECORDS)
    if match is not None and not callable(match):
        raise TypeError("match must be callable")
    if stop_check is not None and not callable(stop_check):
        raise TypeError("stop_check must be callable")
    if file_done is not None and not callable(file_done):
        raise TypeError("file_done must be callable")
    if not isinstance(newest_by_time, bool):
        raise TypeError("newest_by_time must be a boolean")
    if since_ns is not None and (type(since_ns) is not int or since_ns < 0):
        raise ValueError("since_ns must be a non-negative integer")
    seen = {"files_read": 0, "files_skipped_by_time": 0, "oldest_ns": None, "newest_ns": None,
            "cut_by_limit": False, "cut_by_time": False}
    if coverage is not None:
        coverage.update(seen)  # Also when there is no log yet: nothing read, nothing cut.
    if not isinstance(include_archives, bool):
        raise TypeError("include_archives must be a boolean")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable")
    if on_invalid_json is not None and not callable(on_invalid_json):
        raise TypeError("on_invalid_json must be a callable")
    if event_type is not None:
        _identifier(event_type, "event_type")
    if correlation is not None and not isinstance(correlation, Mapping):
        raise TypeError("correlation must be a mapping")
    expected = dict(correlation or {})
    records: list[dict[str, Any]] = []
    with self._lock:
        if not self.log_root.exists():
            return ()
        self._prepare_root()
        with self._process_lock():
            paths = []
            if self.path.exists():
                paths.append(self.path)
            paths.extend(sorted(self._archives(), key=self._archive_key, reverse=True))
            if not include_archives:
                paths = [path for path in paths if path == self.path]
    if since_ns is not None:
        kept = [path for path in paths if path == self.path or (archive_stamp_ns(path) or since_ns) >= since_ns]
        seen["files_skipped_by_time"] = len(paths) - len(kept)
        paths = kept
    for index, path in enumerate(paths):
        if cancel_check is not None:
            cancel_check()
        if stop_check is not None and stop_check():
            seen["cut_by_time"] = True
            break
        remaining = limit - len(records)
        file_records: deque[dict[str, Any]] = deque(maxlen=remaining)
        newest: list[tuple[int, int, dict[str, Any]]] = []  # newest_by_time: (time, line, row), oldest on top.
        file_matches = 0
        file_oldest = file_newest = None
        stopped = False
        try:
            # Snapshot at most one bounded file while the writer is locked.
            # JSON decoding and gzip expansion never block new log appends.
            # Archives may expire between files; a diagnostic query then
            # returns the surviving history rather than stopping writers.
            with self._lock:
                with self._process_lock():
                    if path.name.endswith(".pending") and not path.exists():
                        # Compressed since the list was taken: read its archive instead.
                        path = path.with_name(path.name[: -len(".pending")] + ".gz")
                    try:
                        with path.open("rb") as source:
                            snapshot = source.read(self.max_file_bytes + 1)
                    except FileNotFoundError:
                        continue
            if len(snapshot) > self.max_file_bytes:
                raise OperationDebugLogReadError("operation log exceeds max_file_bytes")
            raw = io.BytesIO(snapshot)
            stream_context = gzip.GzipFile(fileobj=raw, mode="rb") if path.suffix == ".gz" else raw
            with stream_context as stream:
                observed_bytes = 0
                line_number = 0
                while line := stream.readline(self.max_record_bytes + 2):
                    line_number += 1
                    if cancel_check is not None and line_number % 128 == 0:
                        cancel_check()
                    if stop_check is not None and line_number % 128 == 0 and stop_check():
                        stopped = True
                        break
                    if len(line) > self.max_record_bytes + 1:
                        raise OperationDebugLogReadError(
                            "operation log record exceeds max_record_bytes"
                        )
                    observed_bytes += len(line)
                    if observed_bytes > self.max_file_bytes:
                        raise OperationDebugLogReadError(
                            "operation log exceeds max_file_bytes"
                        )
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        if on_invalid_json is not None:
                            on_invalid_json()
                            continue
                        raise OperationDebugLogReadError(
                            "invalid operation log record: "
                            f"{path.name}:{line_number}"
                        ) from error
                    if not isinstance(record, dict):
                        raise OperationDebugLogReadError(
                            "operation log record is not an object"
                        )
                    occurred = record.get("occurred_at_ns")
                    if type(occurred) is int:
                        file_oldest = occurred if file_oldest is None else min(file_oldest, occurred)
                        file_newest = occurred if file_newest is None else max(file_newest, occurred)
                    if (
                        event_type is not None
                        and record.get("event_type") != event_type
                    ):
                        continue
                    actual_correlation = record.get("correlation")
                    if not isinstance(actual_correlation, dict):
                        raise OperationDebugLogReadError(
                            "operation log correlation is invalid"
                        )
                    if any(
                        actual_correlation.get(key) != value
                        for key, value in expected.items()
                    ):
                        continue
                    if match is not None and not match(record):
                        continue
                    file_matches += 1
                    if not newest_by_time:
                        file_records.append(record)
                        continue
                    entry = (occurred if type(occurred) is int else 0, line_number, record)  # Lines differ.
                    if len(newest) < remaining:
                        heapq.heappush(newest, entry)
                    elif entry > newest[0]:
                        heapq.heapreplace(newest, entry)
        except OperationDebugLogReadError:
            raise
        except (OSError, EOFError) as error:
            raise OperationDebugLogReadError(
                f"cannot read operation log: {path}"
            ) from error
        if stopped:  # A file read in part covers no clear span: it is left out, and the cut said.
            seen["cut_by_time"] = True
            break
        seen["files_read"] += 1
        if file_done is not None:
            file_done()
        if newest_by_time:
            file_records = deque(entry[2] for entry in sorted(newest))
        for value in (file_oldest, file_newest):
            if value is not None:
                seen["oldest_ns"] = value if seen["oldest_ns"] is None else min(seen["oldest_ns"], value)
                seen["newest_ns"] = value if seen["newest_ns"] is None else max(seen["newest_ns"], value)
        records = [*file_records, *records]
        if file_matches > remaining:
            seen["cut_by_limit"] = True
        if len(records) == limit:
            if index + 1 < len(paths):
                seen["cut_by_limit"] = True  # Older files were not read: they may hold more.
            break
    if coverage is not None:
        coverage.update(seen)
    return tuple(records)


@pytest.mark.parametrize("when", ["at_the_listing", "between_pieces"])
def test_scan1_a_read_with_a_short_deadline_ends_inside_it_cut_while_a_writer_holds_the_locks(tmp_path, when):
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(2000)])
    holding, release = threading.Event(), threading.Event()
    rotate = log._rotate_if_needed

    def slow_append(incoming):  # emit calls this under both locks: a slow append and commit.
        holding.set()
        release.wait(30)
        return rotate(incoming)

    log._rotate_if_needed = slow_append
    writer = threading.Thread(target=_emit, args=(log, "slow"))

    def start_writer():  # The writer takes the locks between this piece and the next.
        writer.start()
        assert holding.wait(10)

    if when == "at_the_listing":
        start_writer()
    else:
        _after_first_piece(log, start_writer)
    began = time.monotonic()
    deadline = began + 0.5
    coverage: dict = {}
    try:
        rows = log.tail(limit=10, coverage=coverage, stop_check=lambda: time.monotonic() >= deadline)
        took = time.monotonic() - began
    finally:
        release.set()
        writer.join(30)
    assert rows == () and coverage["cut_by_time"] is True and coverage["files_read"] == 0
    assert took < 0.5 + 10 * odl.READ_LOCK_WAIT_STEP_SECONDS, f"ended {took:.3f} s after the read began"
    assert not writer.is_alive()
    assert log.tail(limit=1, event_type="scan1.writer")[0]["message"] == "slow", "the writer's row was written"


def test_scan1_a_writer_s_append_finishes_between_two_pieces_of_one_file(tmp_path):
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(3000)])  # About 2 MB: many pieces.
    wrote = []

    def write_now():  # No lock is held between pieces: a writer's append finishes now.
        writer = threading.Thread(target=lambda: wrote.append(_emit(log, "between")))
        writer.start()
        writer.join(10)
        assert wrote, "a writer finished between two pieces of one file"

    _after_first_piece(log, write_now)
    rows = log.tail(limit=1000, event_type="scan1.row", stop_check=lambda: False)
    assert wrote and _ids(rows) == [f"scan1-{number:06d}" for number in range(2000, 3000)]


@pytest.mark.parametrize("after", ["renamed", "compressed"])
def test_scan1_a_rotation_mid_read_is_followed_and_every_row_is_read_once(tmp_path, after):
    log = _log(tmp_path)
    _write(log.path, [_row(number, pad=2000) for number in range(900)])
    done = _after_first_piece(log, lambda: _rotate(log, compress=after == "compressed"))
    coverage: dict = {}
    found = log.tail(limit=1000, event_type="scan1.row", coverage=coverage, stop_check=lambda: False)
    assert done and coverage["cut_by_time"] is False and coverage["files_read"] == 1
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(900)], "every row once, none missing"


def test_scan1_rows_written_after_the_listing_stay_out_when_the_file_is_followed_to_its_gz(tmp_path):
    """Codex 1: the file's end fixed at the listing holds after a rotation and a compression mid-read."""
    log = _log(tmp_path)
    _write(log.path, [_row(number, pad=2000) for number in range(900)])

    def append_then_rotate():
        for number in range(3):
            _emit(log, f"after {number}")  # Appended to the same file after its end was fixed.
        _rotate(log)

    done = _after_first_piece(log, append_then_rotate)
    coverage: dict = {}
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: False)
    assert done and coverage["cut_by_time"] is False and coverage["files_read"] == 1
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(900)], "no row written after the listing"


@pytest.mark.parametrize("then", ["rotated_once", "rotated_twice", "rotated_and_expired"])
def test_scan1_a_live_file_rotated_and_compressed_before_its_first_piece_is_followed_or_cut(tmp_path, then):
    """Codex 2: following at offset 0. Once: found by its first line, every row once. Twice (the newest .gz is another
    file) or expired (its .gz deleted, as an expiry would): cut and said, never skipped silently."""
    log = _log(tmp_path)
    _write(log.path, [_row(number, pad=2000) for number in range(900)])

    def rotate():
        _rotate(log)
        if then == "rotated_twice":
            _write(log.path, [_row(number, pad=2000) for number in range(5000, 6000)])  # Larger than the first.
            _rotate(log)
        if then == "rotated_and_expired":
            _gzs(log)[-1].unlink()

    done = _before_first_piece(log, rotate)
    coverage: dict = {}
    invalid: list = []
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: False, on_invalid_json=lambda: invalid.append(1))
    assert done and invalid == []
    if then == "rotated_once":
        assert coverage["cut_by_time"] is False and coverage["files_read"] == 1
        assert _ids(found) == [f"scan1-{number:06d}" for number in range(900)]
    else:
        assert found == () and coverage["cut_by_time"] is True and coverage["files_read"] == 0


class _PausedLock:
    """The log's _lock, the compressor's second take of it (to remove the .pending) held back until `go`: the real
    _compress_one stops between publishing the .gz and removing the .pending, with no lock held."""

    def __init__(self, real, published: threading.Event, go: threading.Event) -> None:
        self.real, self.published, self.go, self.takes = real, published, go, 0

    def acquire(self, *args, **kwargs):
        return self.real.acquire(*args, **kwargs)

    def release(self):
        self.real.release()

    def __enter__(self):
        if threading.current_thread().name == "scan1-compress":
            self.takes += 1
            if self.takes == 2:
                self.published.set()
                assert self.go.wait(30)
        self.real.acquire()
        return self

    def __exit__(self, *error):
        self.real.release()


def test_scan1_a_pending_listed_with_its_gz_mid_compression_is_read_once(tmp_path):
    """Codex 3 / Opus 5 (and P3): the listing catches a file mid-compression (its .gz published, its .pending not yet
    removed); the .pending is removed before its turn. Its rows are read once."""
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(300)])
    _rotate(log, compress=False)
    published, go = threading.Event(), threading.Event()
    log._lock = _PausedLock(log._lock, published, go)
    compressor = threading.Thread(target=log._compress_pending, name="scan1-compress")
    compressor.start()
    assert published.wait(30)
    assert len(list(log.log_root.glob("operations.*.jsonl.pending"))) == 1 and len(_gzs(log)) == 1

    def finish_compression():
        if not go.is_set():
            go.set()
            compressor.join(30)
            assert not any(log.log_root.glob("operations.*.jsonl.pending"))

    coverage: dict = {}
    try:
        found = log.tail(limit=1000, event_type="scan1.row", coverage=coverage, stop_check=lambda: False,
                         file_done=finish_compression)
    finally:
        go.set()
        compressor.join(30)
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(300)], "every row once"
    assert coverage["cut_by_time"] is False and coverage["files_read"] == 1


@pytest.mark.parametrize("shape", ["plain_truncated", "gz_shorter_than_the_offset", "gz_shorter_than_the_end"])
def test_scan1_a_file_shorter_than_its_fixed_end_is_cut_never_accepted_short(tmp_path, shape):
    """Codex 4 / Opus 8: the real rotation (and compression); then the file is damaged by the test: the .pending cut
    to half, or its .gz replaced by one of fewer bytes (the same first line). Cut, said, no half line parsed."""
    log = _log(tmp_path, max_record_bytes=4096)
    rows = [_row(number, pad=300) for number in range(400)]
    _write(log.path, rows)
    whole = b"".join(rows)

    def damage():
        _rotate(log, compress=shape != "plain_truncated")
        if shape == "plain_truncated":
            pending = next(log.log_root.glob("operations.*.jsonl.pending"))
            pending.write_bytes(whole[: len(whole) // 2])
        else:
            keep = 1000 if shape == "gz_shorter_than_the_offset" else len(whole) - 5000
            _gzs(log)[-1].write_bytes(gzip.compress(whole[:keep]))

    done = _after_first_piece(log, damage)
    coverage: dict = {}
    invalid, accepted = [], []
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: False, on_invalid_json=lambda: invalid.append(1),
                     file_done=lambda: accepted.append(1))
    assert done and found == () and coverage["cut_by_time"] is True and coverage["files_read"] == 0
    assert invalid == [] and accepted == [], "no half line parsed, the file not accepted"


def test_scan1_the_search_for_a_moved_file_holds_no_lock(tmp_path):
    """Codex 5: while the read looks for where its file went, a writer's append finishes."""
    log = _log(tmp_path)
    _write(log.path, [_row(number, pad=2000) for number in range(900)])
    _after_first_piece(log, lambda: _rotate(log))
    moved_to, finished = log._moved_to, []

    def search(*args):
        writer = threading.Thread(target=_emit, args=(log, "during the search"))
        writer.start()
        writer.join(5)
        finished.append(not writer.is_alive())  # Read here, inside the search: not after the read let the locks go.
        return moved_to(*args)

    log._moved_to = search
    found = log.tail(limit=1000, event_type="scan1.row", stop_check=lambda: False)
    assert finished and all(finished), "a writer's append finished during each search"
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(900)]


def test_scan1_a_reused_identity_is_never_read_on_from_another_file(tmp_path, monkeypatch):
    """Opus 4 (P2): the file read is rotated and compressed mid-read and a new live file gets its identity (st_dev,
    st_ino: here reported so, as an inode freed and reused would be). Its first line differs: cut and said."""
    log = _log(tmp_path)
    _write(log.path, [_row(number, pad=2000) for number in range(900)])
    old = log.path.stat()
    reuse = {}

    def rotate_and_reuse():
        _rotate(log)
        _write(log.path, [_row(number, "scan1.other", pad=2000) for number in range(5000, 6000)])
        reuse["ino"] = log.path.stat().st_ino

    real_fstat = os.fstat

    def fstat(descriptor):
        status = real_fstat(descriptor)
        if status.st_ino == reuse.get("ino"):
            fields = list(status[:10])
            fields[1], fields[2] = old.st_ino, old.st_dev
            return os.stat_result(fields)
        return status

    done = _after_first_piece(log, rotate_and_reuse)
    monkeypatch.setattr(odl.os, "fstat", fstat)
    coverage: dict = {}
    invalid: list = []
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: False, on_invalid_json=lambda: invalid.append(1))
    monkeypatch.undo()
    assert done and found == () and coverage["cut_by_time"] is True and coverage["files_read"] == 0
    assert invalid == [], "no bytes of the other file were read"


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="open files listed by /proc")
def test_scan1_a_gz_is_read_with_no_file_held_open_and_a_whole_one_is_not_cut_at_its_end(tmp_path, monkeypatch):
    """Opus 1 (P1): between pieces no handle is held on the .gz. Opus 7 (P5): its bytes are an exact multiple of the
    piece; the stop check says stop once every row of it was read: the file was read whole and is not cut."""
    log = _log(tmp_path, max_record_bytes=4096)
    rows = [_row_of(number, 4096) for number in range(6)]  # 6 pieces' worth of exactly 4 KiB.
    _write(_archive(log, 1, "gz"), rows)
    given, held, matched = [], [], []
    read = odl._GzPieces.read

    def counted(self):
        data = read(self)
        given.append(len(data or b""))
        return data

    monkeypatch.setattr(odl._GzPieces, "read", counted)

    def stop_check():
        links = [os.readlink(f"/proc/self/fd/{fd}") for fd in os.listdir("/proc/self/fd")
                 if os.path.exists(f"/proc/self/fd/{fd}")]
        held.extend(link for link in links if link.endswith(".gz"))
        return len(matched) == 6  # Every row read: only the read that finds the end is left.

    coverage: dict = {}
    found = log.tail(limit=100, coverage=coverage, stop_check=stop_check,
                     match=lambda row: matched.append(row["event_id"]) or True)
    assert len(given) >= 6 and held == [], held
    assert coverage["cut_by_time"] is False and coverage["files_read"] == 1
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(6)]


@pytest.mark.parametrize("second", ["exactly_max_record_bytes", "one_byte_longer"])
def test_scan1_a_row_at_a_piece_edge_reads_as_the_base_reads_it(tmp_path, second):
    """Opus 9: a first row filling one piece exactly, then at the piece edge a row of exactly max_record_bytes (and
    its newline): accepted; one byte longer: refused, by the base and by the pieces alike."""
    log = _log(tmp_path, max_record_bytes=4096)
    size = 4096 + 1 + (second == "one_byte_longer")
    _write(log.path, [_row_of(1, 4096), _row_of(2, size), _row_of(3, 500)])
    if second == "exactly_max_record_bytes":
        assert list(log.tail(limit=10, stop_check=lambda: False)) == list(base_tail(log, limit=10))
        assert _ids(log.tail(limit=10, stop_check=lambda: False)) == ["scan1-000001", "scan1-000002", "scan1-000003"]
    else:
        for read in (lambda: base_tail(log, limit=10), lambda: log.tail(limit=10, stop_check=lambda: False)):
            with pytest.raises(OperationDebugLogReadError, match="max_record_bytes"):
                read()


def test_scan1_a_deadline_in_a_large_file_s_middle_cuts_it_with_no_row_from_a_half_line(tmp_path):
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(10)])
    _write(_archive(log, 1, "pending"), [_row(number, pad=30000) for number in range(100, 500)])  # 2 rows a piece.
    read_piece, count, invalid, seen = log._read_piece, {"pieces": 0, "after": 0, "late": False}, [], []

    def piece(*args):
        count["after"] += count["late"]
        got = read_piece(*args)
        count["pieces"] += 1
        count["late"] = count["late"] or count["pieces"] >= 6  # The time runs out inside the archive.
        return got

    log._read_piece = piece
    coverage: dict = {}
    rows = log.tail(limit=1000, coverage=coverage, on_invalid_json=lambda: invalid.append(1),
                    match=lambda row: seen.append(row["event_id"]) or True, stop_check=lambda: count["late"])
    assert _ids(rows) == [f"scan1-{number:06d}" for number in range(10)], "the live file's rows, read whole"
    assert coverage["cut_by_time"] is True and coverage["files_read"] == 1
    assert invalid == [], "no half line was parsed"
    assert count["after"] == 0, "no piece read after the stop check said stop"
    assert seen[10:] == [f"scan1-{number:06d}" for number in range(100, 100 + len(seen) - 10)]


@pytest.mark.parametrize("newest_by_time", [False, True])
def test_scan1_an_unhurried_scan_equals_the_base_s_own_read_row_for_row(tmp_path, newest_by_time):
    log = _log(tmp_path, max_record_bytes=4096)  # 4 KiB pieces: rows cross their edges.
    rows = [_row(number, "scan1.keep" if number % 2 else "scan1.other", pad=200 + number * 37 % 3000)
            for number in range(450)]
    _write(_archive(log, 1, "gz"), rows[:150], last_newline=False)  # A last line with no newline.
    _write(_archive(log, 2, "pending"), rows[150:300])
    _write(log.path, rows[300:])
    for kwargs in ({"limit": 1000, "event_type": "scan1.keep"}, {"limit": 100}, {"limit": 1000, "since_ns": 0}):
        mine, base = {}, {}
        found = log.tail(coverage=mine, newest_by_time=newest_by_time, stop_check=lambda: False, **kwargs)
        assert list(found) == list(base_tail(log, coverage=base, newest_by_time=newest_by_time, **kwargs)), kwargs
        assert {key: value for key, value in mine.items() if key not in SAID} == base, kwargs
    assert len(log.tail(limit=1000, event_type="scan1.keep", stop_check=lambda: False)) == 225
