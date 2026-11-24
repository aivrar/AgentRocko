"""scan3: a scan that may answer in part always stops while it can still answer. On a clock stand-in (each piece read
takes `step` seconds of it): (i) a piece that outlasts the margin ends in a cut with the files read whole, not in the
cancel check's deadline error, and a real Stop still raises; (ii) with time_left, the read stops while the time left is
still more than nothing, as soon as it is under its own slowest step so far. Real files, the real tail()."""
from __future__ import annotations

import pytest

from tests.foundation.test_scan1_log_read import _archive, _log, _row, _write


class _Cancelled(Exception):
    pass


def _three_files(tmp_path, archives: int = 2):
    """The live file and `archives` plain archives, five rows each (one piece each)."""
    log = _log(tmp_path)
    _write(log.path, [_row(number) for number in range(5)])
    for part in range(1, archives + 1):
        _write(_archive(log, part, "pending"), [_row(100 * part + number) for number in range(5)])
    return log


def _slow_pieces(log, monkeypatch, clock: dict, step: float) -> None:
    real = log._read_piece

    def slow(*args, **kwargs):
        got = real(*args, **kwargs)
        clock["t"] += step  # This piece took `step` seconds of the stand-in clock.
        return got
    monkeypatch.setattr(log, "_read_piece", slow)


def _checks(clock: dict, stop_at: float, margin: float, stop_pressed: bool = False):
    """The service's pair, on the stand-in clock: the stop check (the deadline less the margin), and the cancel check
    that raises for a real Stop and for the deadline itself (as log_application_services' check_cancelled)."""
    def stop_check() -> bool:
        return clock["t"] >= stop_at

    def cancel_check() -> None:
        if stop_pressed or clock["t"] >= stop_at + margin:
            raise _Cancelled("stop" if stop_pressed else "deadline")
    return stop_check, cancel_check


def test_scan3_a_piece_longer_than_the_margin_ends_in_a_cut_with_the_files_read_whole(tmp_path, monkeypatch):
    """(i) The live file's one piece takes 3 s of a 2 s time with a 0.5 s margin: past the deadline when it ends. The
    next check is the stop's, so the answer is the live file's rows, cut by the time; never the deadline's error."""
    log = _three_files(tmp_path)
    clock = {"t": 0.0}
    _slow_pieces(log, monkeypatch, clock, 3.0)
    stop_check, cancel_check = _checks(clock, stop_at=2.0, margin=0.5)
    coverage: dict = {}
    found = log.tail(limit=1000, coverage=coverage, stop_check=stop_check, cancel_check=cancel_check)
    assert clock["t"] > 2.5, "the piece outlasted the deadline itself"
    assert [row["event_id"] for row in found] == [f"scan1-{number:06d}" for number in range(5)]
    assert coverage["files_read"] == 1 and coverage["files_listed"] == 3, coverage
    assert coverage["cut_by_time"] is True and coverage["cut_reason"] == "time", coverage
    # A real Stop still raises, at the first check (the time is not out).
    clock["t"] = 0.0
    stop_check, cancel_check = _checks(clock, stop_at=2.0, margin=0.5, stop_pressed=True)
    with pytest.raises(_Cancelled, match="stop"):
        log.tail(limit=1000, stop_check=stop_check, cancel_check=cancel_check)


def test_scan3_with_time_left_the_read_stops_before_a_step_that_cannot_fit(tmp_path, monkeypatch):
    """(ii) Each piece takes 3 s; the stop point is at 8 s. After the live file (3 s) and the newest archive (6 s;
    one piece each, their ends known from it), 2 s are left, less than the slowest step (3 s): the read stops there,
    before the stop point, instead of reading on to 9 s, past the deadline (8.5 s). The two files read whole are the
    answer."""
    log = _three_files(tmp_path, archives=3)
    clock = {"t": 0.0}
    _slow_pieces(log, monkeypatch, clock, 3.0)
    stop_check, cancel_check = _checks(clock, stop_at=8.0, margin=0.5)
    coverage: dict = {}
    found = log.tail(limit=1000, coverage=coverage, stop_check=stop_check, cancel_check=cancel_check,
                     time_left=lambda: 8.0 - clock["t"])
    assert clock["t"] < 8.0, f"stopped while time was left, at {clock['t']} s"
    read_whole = (*range(5), *range(300, 305))  # The live file and archive part 3, the newest.
    assert sorted(row["event_id"] for row in found) == [f"scan1-{number:06d}" for number in read_whole]
    assert coverage["files_read"] == 2 and coverage["files_listed"] == 4, coverage
    assert coverage["cut_by_time"] is True and coverage["cut_reason"] == "time", coverage
    # Without time_left the same read goes on past the stop point (the rule is what stopped it above).
    clock["t"] = 0.0
    log.tail(limit=1000, stop_check=stop_check, cancel_check=cancel_check)
    assert clock["t"] >= 8.0
