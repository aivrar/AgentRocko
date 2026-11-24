"""scan2: the log's scan reads a plain file in pieces of READ_PIECE_BYTES (never under the row bound, max_record_bytes),
each piece under the locks only for its own read, a writer's append finishing between two pieces; at that piece the
unhurried scan equals the BASE's own read code row for row (scan1's copy); and tail() counts its own work into its
coverage, integers: pieces, bytes_read, lock_wait_ms, read_ms, decode_ms. Real files, real threads, the real emit."""
from __future__ import annotations

import math
import threading
import time

import pytest

from agent_rocko import operation_debug_log as odl
from agent_rocko.operation_debug_log import DEFAULT_MAX_LOG_RECORD_BYTES, OperationDebugLog, archive_stamp_ns
from tests.foundation.test_scan1_log_read import (SAID, WORK, _after_first_piece, _archive, _emit, _ids, _log, _rotate,
                                                  _row, _write, base_tail)


def test_scan2_the_read_s_piece_is_the_constant_never_under_the_row_bound(tmp_path):
    assert odl.READ_PIECE_BYTES >= DEFAULT_MAX_LOG_RECORD_BYTES
    assert OperationDebugLog(tmp_path / "a").read_piece_bytes == odl.READ_PIECE_BYTES
    larger = 2 * odl.READ_PIECE_BYTES
    bigger = OperationDebugLog(tmp_path / "b", max_record_bytes=larger)
    assert bigger.read_piece_bytes == larger, "the row bound is its floor"


def test_scan2_a_plain_file_is_read_in_pieces_of_the_constant_each_under_the_locks_alone(tmp_path):
    log = _log(tmp_path, piece="scan2")
    rows = [_row(number, pad=2000) for number in range(1200)]  # About 2.6 MB: two whole pieces and a part.
    _write(log.path, rows)
    size = log.path.stat().st_size
    read_piece, sizes, owned, wrote = log._read_piece, [], [], []

    def piece(*args):
        got = read_piece(*args)
        owned.append(log._lock._is_owned())  # The locks are let go when the piece is read.
        if got[0] == "piece":
            sizes.append(len(got[1]))
        if len(sizes) == 1 and not wrote:  # A writer's append finishes between two pieces of one file.
            writer = threading.Thread(target=lambda: wrote.append(_emit(log, "between")))
            writer.start()
            writer.join(10)
        return got

    log._read_piece = piece
    found = log.tail(limit=1000, event_type="scan1.row", stop_check=lambda: False)
    whole, rest = divmod(size, odl.READ_PIECE_BYTES)
    assert sizes == [odl.READ_PIECE_BYTES] * whole + ([rest] if rest else []), sizes
    assert owned and not any(owned)
    assert wrote, "the writer finished between two pieces"
    assert _ids(found) == [f"scan1-{number:06d}" for number in range(200, 1200)]


@pytest.mark.parametrize("newest_by_time", [False, True])
def test_scan2_at_its_piece_an_unhurried_scan_equals_the_base_s_own_read_row_for_row(tmp_path, newest_by_time):
    log = _log(tmp_path, piece="scan2")
    rows = [_row(number, "scan1.keep" if number % 2 else "scan1.other", pad=200 + number * 37 % 3000)
            for number in range(3600)]  # Each plain file over two pieces: rows cross the constant's edges.
    _write(_archive(log, 1, "gz"), rows[:1200], last_newline=False)
    _write(_archive(log, 2, "pending"), rows[1200:2400])
    _write(log.path, rows[2400:])
    assert log.path.stat().st_size > 2 * odl.READ_PIECE_BYTES
    for kwargs in ({"limit": 1000, "event_type": "scan1.keep"}, {"limit": 100}, {"limit": 1000, "since_ns": 0}):
        mine, base = {}, {}
        found = log.tail(coverage=mine, newest_by_time=newest_by_time, stop_check=lambda: False, **kwargs)
        assert list(found) == list(base_tail(log, coverage=base, newest_by_time=newest_by_time, **kwargs)), kwargs
        assert {key: value for key, value in mine.items() if key not in SAID} == base, kwargs


def test_scan2_the_counters_say_the_read_s_own_work_in_integers(tmp_path):
    empty: dict = {}
    assert OperationDebugLog(tmp_path / "none").tail(coverage=empty) == ()
    no_log = {**dict.fromkeys(SAID, 0), "cut_reason": "none"}
    assert {key: empty[key] for key in SAID} == no_log, "said when there is no log yet"
    log = _log(tmp_path, max_record_bytes=4096)  # scan1's piece: 4 KiB.
    plain = [_row(number, pad=600) for number in range(300)]
    packed = [_row(number, pad=600) for number in range(1000, 1100)]
    _write(log.path, plain)
    _write(_archive(log, 1, "gz"), packed)
    held, release = threading.Event(), threading.Event()

    def hold():  # Another thread of this process holds the log's lock for 0.3 s as the read begins.
        with log._lock:
            held.set()
            release.wait(0.3)
    holder = threading.Thread(target=hold)
    holder.start()
    assert held.wait(10)
    coverage: dict = {}
    began = time.monotonic()
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: time.monotonic() - began > 60)
    holder.join(10)
    assert len(found) == 400 and coverage["files_read"] == 2
    assert all(type(coverage[key]) is int and coverage[key] >= 0 for key in WORK), coverage
    plain_bytes, packed_bytes = len(b"".join(plain)), len(b"".join(packed))
    assert coverage["bytes_read"] == plain_bytes + packed_bytes, "the .gz counted by its decompressed bytes"
    assert coverage["pieces"] >= math.ceil(plain_bytes / 4096) + math.ceil(packed_bytes / 4096)
    assert coverage["lock_wait_ms"] >= 250, coverage


def test_scan2_the_files_meant_and_skipped_are_said_after_the_since_skip(tmp_path):
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(5)])
    older, newer = _archive(log, 1, "gz"), _archive(log, 2, "gz")
    _write(older, [_row(number) for number in range(100, 105)])
    _write(newer, [_row(number) for number in range(200, 205)])
    coverage: dict = {}
    log.tail(limit=1000, coverage=coverage, since_ns=archive_stamp_ns(newer), stop_check=lambda: False)
    assert coverage["files_listed"] == coverage["files_read"] == 2, "a complete read: every file it meant to read"
    assert coverage["files_skipped_older"] == coverage["files_skipped_by_time"] == 1
    assert coverage["cut_reason"] == "none" and coverage["cut_by_time"] is False


@pytest.mark.parametrize("reason", ["time", "lock_at_the_listing", "lock_before_a_piece", "moved"])
def test_scan2_each_cut_says_its_reason_beside_cut_by_time(tmp_path, reason):
    log = _log(tmp_path, max_record_bytes=4096)
    rows = [_row(number, pad=300) for number in range(400)]  # About 40 pieces of 4 KiB.
    _write(log.path, rows)
    held, release = threading.Event(), threading.Event()

    def hold():  # Another thread holds the log's lock until the test lets go.
        with log._lock:
            held.set()
            release.wait(10)
    holder = threading.Thread(target=hold)
    deadline = [None]

    def start_holding():
        holder.start()
        assert held.wait(10)
        deadline[0] = time.monotonic() + 0.3  # Past the check before the next piece; inside the wait for its locks.

    if reason == "time":
        stop_check = lambda: True  # noqa: E731  The request's time is out before the first file.
    elif reason == "lock_at_the_listing":
        start_holding()
        stop_check = lambda: time.monotonic() >= deadline[0]  # noqa: E731
    elif reason == "lock_before_a_piece":
        _after_first_piece(log, start_holding)
        stop_check = lambda: deadline[0] is not None and time.monotonic() >= deadline[0]  # noqa: E731
    else:
        def damage():  # The real rotation, then the rotated file cut to half: shorter than its fixed end.
            _rotate(log, compress=False)
            pending = next(log.log_root.glob("operations.*.jsonl.pending"))
            pending.write_bytes(b"".join(rows)[: len(b"".join(rows)) // 2])
        _after_first_piece(log, damage)
        stop_check = lambda: False  # noqa: E731
    coverage: dict = {}
    try:
        found = log.tail(limit=1000, coverage=coverage, stop_check=stop_check)
    finally:
        release.set()
        if holder.is_alive():
            holder.join(10)
    assert found == () and coverage["cut_by_time"] is True, "cut_by_time keeps its meaning for every cut"
    assert coverage["cut_reason"] == {"time": "time", "moved": "moved"}.get(reason, "lock"), coverage


@pytest.mark.parametrize("where", ["looking_for_it", "following_it_into_its_gz"])
def test_scan2_a_stop_while_a_moved_file_is_followed_is_said_as_time(tmp_path, where):
    """G1: the live file is rotated after the first piece; the stop check says stop while the read looks for where it
    went (_moved_to) or reads on in the .gz it became (_gz_skip): that cut is the time's, not "moved"."""
    log = _log(tmp_path, max_record_bytes=4096)
    _write(log.path, [_row(number, pad=300) for number in range(400)])
    calls = {"armed": False, "after": 0}
    fire_at = 2 if where == "looking_for_it" else 3  # 1: the check before the next piece; 2: _moved_to; 3: _gz_skip.

    def damage():
        _rotate(log, compress=where != "looking_for_it")
        calls["armed"] = True
    _after_first_piece(log, damage)

    def stop_check():
        if not calls["armed"]:
            return False
        calls["after"] += 1
        return calls["after"] >= fire_at
    coverage: dict = {}
    found = log.tail(limit=1000, coverage=coverage, stop_check=stop_check)
    assert found == () and coverage["cut_by_time"] is True and calls["after"] == fire_at, (coverage, calls)
    assert coverage["cut_reason"] == "time", coverage


def test_scan2_a_file_gone_between_the_listing_and_its_read_leaves_files_listed(tmp_path):
    """G4: an archive listed, then expired before its read: not a cut (as before), and not counted as meant to be
    read, so the complete read says files_read == files_listed."""
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(5)])
    archive = _archive(log, 1, "gz")
    _write(archive, [_row(number) for number in range(100, 105)])
    _after_first_piece(log, archive.unlink)
    coverage: dict = {}
    found = log.tail(limit=1000, coverage=coverage, stop_check=lambda: False)
    assert len(found) == 5 and coverage["cut_by_time"] is False and coverage["cut_reason"] == "none", coverage
    assert coverage["files_listed"] == coverage["files_read"] == 1, coverage
