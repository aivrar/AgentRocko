"""Source323a (the endgame "robust", baby step 5, the bounded pass: fix A4).

A running job its watch vouches for moves its workflow's end (Source317a). The move is written with the lock not
held, because a busy record can take seconds. Before this fix, a second thread that asked the same signal during
that write found the old end passed and the record not yet moved, and ended the workflow under the job.

Every test here uses real threads and a write that is slow while the old end passes. One uses the real workflow
record for the write and the re-reads."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from agent_rocko.orchestration_workflow import _Cancellation
from .test_job_vouched_limit import S, _end, _Job, _limit, _moved, _Request, _series


def _askers(limit, base, stop, count=3):
    """Other threads asking the same signal every 10 ms (a Stop's poll, the job watch, the supervisor) until told to
    stop. Each answer is kept with whether the old end had passed when it was asked."""
    asked = []

    def ask():
        while not stop.is_set():
            past = time.time_ns() >= base
            asked.append((past, limit.is_set()))
            time.sleep(0.01)
    threads = [threading.Thread(target=ask, daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    return asked, threads


def _write_until_past(base, writing, extra=0.5):
    """A slow write: it is under way when the old end passes, and for `extra` seconds after."""
    def slow(end):
        writing.set()
        time.sleep(max(0.0, (base - time.time_ns()) / S) + extra)
        return _moved(end)
    return slow


def test_real_threads_the_old_end_passing_while_the_move_is_written_ends_nothing():
    writing, stop, answers = threading.Event(), threading.Event(), {}
    limit, calls, base = _limit(0.6, [])
    calls_left = [_write_until_past(base, writing)]
    limit.extend = lambda seconds, from_end_ns: calls_left.pop(0)(from_end_ns)
    limit.attach_watch(_Job())
    writer = threading.Thread(target=lambda: answers.__setitem__("writer", limit.is_set()), daemon=True)
    writer.start()
    assert writing.wait(5)
    asked, threads = _askers(limit, base, stop)
    writer.join(10)
    stop.set()
    for thread in threads:
        thread.join(5)
    assert sum(past for past, _ in asked) >= 10, "the other threads did ask after the old end, during the write"
    assert not any(answer for _, answer in asked), "and none of them ended the workflow"
    assert answers == {"writer": False} and limit.reason is None and limit.deadline_ns == base + 3600 * S
    assert not limit.is_set() and calls_left == [], "written once"


def test_real_threads_and_the_real_record_a_slow_write_is_not_beaten_by_the_old_end(tmp_path):
    """The write and every re-read are the real workflow record's. Only the test's clock offset brings its end near."""
    _scenario, _runtime, journal, end = _series(tmp_path)
    shift = end - (time.time_ns() + int(0.8 * S))

    def near(state):
        return _end(state) - shift
    base, writing, stop, answers = near(journal.snapshot()), threading.Event(), threading.Event(), {}

    def slow_write(seconds, from_end_ns):
        writing.set()
        time.sleep(max(0.0, (base - time.time_ns()) / S) + 0.5)  # Waiting its turn at a busy record.
        state = journal.extend_for_job(seconds, from_end_ns=from_end_ns, end_of=near)
        return state.get("job_moved_from_ns") == from_end_ns, near(state)
    limit = _Cancellation(journal, None, base, refresh=lambda: near(journal.snapshot()), extend=slow_write)
    limit.attach_watch(_Job())
    writer = threading.Thread(target=lambda: answers.__setitem__("writer", limit.is_set()), daemon=True)
    writer.start()
    assert writing.wait(5)
    asked, threads = _askers(limit, base, stop)
    writer.join(15)
    stop.set()
    for thread in threads:
        thread.join(5)
    assert sum(past for past, _ in asked) >= 5 and not any(answer for _, answer in asked)
    assert answers == {"writer": False} and limit.reason is None
    state = journal.snapshot()
    assert (state["job_extensions"], state["job_moved_from_ns"]) == (1, base) and limit.deadline_ns == near(state)
    assert not limit.is_set()


def test_real_threads_a_caller_that_ends_at_the_same_limit_is_not_asked_while_its_move_is_written():
    """A workflow started by another's step: the request's own signal carries the near end, from the same record."""
    record = {"end": 0}
    request = _Request(lambda: record["end"])
    writing, stop, answers = threading.Event(), threading.Event(), {}

    def slow(end):
        writing.set()
        time.sleep(max(0.0, (end - time.time_ns()) / S) + 0.5)
        record["end"] = end + 3600 * S  # The record has the move only when the write is done.
        return True, record["end"]
    limit, calls, base = _limit(0.6, [slow], caller=request)
    record["end"] = request.deadline_unix_ns = base
    limit.attach_watch(_Job())
    writer = threading.Thread(target=lambda: answers.__setitem__("writer", limit.is_set()), daemon=True)
    writer.start()
    assert writing.wait(5)
    asked, threads = _askers(limit, base, stop)
    writer.join(10)
    stop.set()
    for thread in threads:
        thread.join(5)
    assert sum(past for past, _ in asked) >= 10 and not any(answer for _, answer in asked)
    assert answers == {"writer": False} and limit.reason is None and request.reason is None
    assert request.deadline_unix_ns == base + 3600 * S and not limit.is_set()


def test_real_threads_a_stop_and_a_cancelled_caller_are_still_heard_while_a_move_is_written():
    for heard in ("the_person_s_stop", "a_cancelled_caller"):
        writing, release = threading.Event(), threading.Event()
        stopped = {"now": False}
        caller = SimpleNamespace(is_set=lambda: stopped["now"], deadline_unix_ns=10 ** 30, reason="host_stopping")

        def slow(end):
            writing.set()
            release.wait(10)
            return _moved(end)
        limit, calls, base = _limit(5, [slow], caller=caller if heard == "a_cancelled_caller" else None)
        limit.journal = SimpleNamespace(cancellation_requested=lambda: heard == "the_person_s_stop" and stopped["now"])
        limit.attach_watch(_Job())
        writer = threading.Thread(target=limit.is_set, daemon=True)
        writer.start()
        try:
            assert writing.wait(5)
            assert limit.is_set() is False
            stopped["now"] = True
            began = time.monotonic()
            while not limit.is_set():
                assert time.monotonic() - began < 2, "heard while the write is still under way"
                time.sleep(0.01)
            assert not release.is_set()
            assert limit.reason == ("user_cancelled" if heard == "the_person_s_stop" else "caller_cancelled")
        finally:
            release.set()
            writer.join(10)


def test_a_move_the_record_refuses_still_lets_the_old_end_stand_once_the_write_is_done():
    """Nothing is held back for good: when the write comes back refused, the end stands and is latched."""
    writing = threading.Event()

    def refused(end):
        writing.set()
        time.sleep(max(0.0, (end - time.time_ns()) / S) + 0.3)
        return False, end
    limit, calls, base = _limit(0.4, [refused])
    limit.attach_watch(_Job())
    writer = threading.Thread(target=limit.is_set, daemon=True)
    writer.start()
    assert writing.wait(5)
    during = []
    while writer.is_alive():
        during.append(limit.is_set() and limit.reason)
        time.sleep(0.01)
    writer.join()
    assert limit.is_set() and limit.reason == "workflow_deadline"
    assert set(during[:-3]) <= {False}, "not while it was being written"


def test_real_threads_a_write_that_never_comes_back_holds_the_end_for_the_close_time_and_no_longer(monkeypatch):
    """The review's F4. The hold has an end of its own: LEASE_CLOSE_SECONDS past the end that was being moved. A
    write that does not return then leaves the workflow its end, as before this build."""
    from agent_rocko import orchestration_workflow as module
    monkeypatch.setattr(module, "LEASE_CLOSE_SECONDS", 1)  # The same constant, short for the test.
    writing, release = threading.Event(), threading.Event()

    def never(end):
        writing.set()
        release.wait(60)
        return _moved(end)
    limit, calls, base = _limit(0.5, [never])
    limit.attach_watch(_Job())
    writer = threading.Thread(target=limit.is_set, daemon=True)
    writer.start()
    try:
        assert writing.wait(5)
        asked = []
        while True:
            before = time.time_ns()
            answer = limit.is_set()
            asked.append((before, time.time_ns(), answer))
            if answer or before > base + 6 * S:
                break
            time.sleep(0.01)
        assert writer.is_alive() and not release.is_set(), "the write has still not come back"
        assert asked[-1][2] is True and limit.reason == "workflow_deadline"
        held = [answer for before, after, answer in asked if before >= base and after < base + S]
        assert len(held) >= 10 and not any(held), "past the old end, inside the close time: held"
        assert base + S <= asked[-1][1] <= base + S + S // 2, "and latched when the close time was over"
    finally:
        release.set()
        writer.join(10)
