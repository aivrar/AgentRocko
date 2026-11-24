"""Source339a F6: the fresh answer at the door (_Cancellation.is_set_now) asks its caller as is_set does.

A workflow started by another's step has the parent's signal as its caller, and the parent's end can be the limit a
running job's move is written for (Source317a). While that move is written, is_set does not ask a caller whose end
has come (Source323a A4), because the caller would latch the end being moved. is_set_now asks the caller's own fresh
answer, so it must hold back the same way; outside a write it still hears a Stop in the parent's journal that the
parent's paced poll has not read yet.

Real threads and two real _Cancellation signals; the journals are stand-ins that answer whether a Cancel is in them.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from agent_rocko.orchestration_workflow import _Cancellation
from .test_job_vouched_limit import S, _Job, _limit, _moved


def _journal(state):
    return SimpleNamespace(cancellation_requested=lambda: state["cancelled"])


def test_real_threads_a_look_at_the_door_during_a_move_write_does_not_latch_the_parents_passed_end_and_hears_its_stop_outside():
    # 1. During a held move write, with the parent's end (the same limit) passed: nothing is latched.
    writing, release = threading.Event(), threading.Event()

    def slow(end):
        writing.set()
        release.wait(10)
        return _moved(end)
    parent_state = {"cancelled": False}
    child, calls, base = _limit(0.6, [slow])
    parent = _Cancellation(_journal(parent_state), None, base)
    child.caller = parent
    child.attach_watch(_Job())
    writer = threading.Thread(target=child.is_set, daemon=True)
    writer.start()
    try:
        assert writing.wait(5), "the move write began"
        while time.time_ns() < base + int(0.1 * S):
            time.sleep(0.01)
        assert child._moving, "the write is still held"
        assert child.is_set_now() is False, "the parent's passed end is not latched during the write"
        assert (child.reason, parent.reason) == (None, None), (child.reason, parent.reason)
        assert parent.is_set_now() is True and parent.reason == "workflow_deadline", (
            "asked itself, the parent's end has come: the child's guard is what held it back")
    finally:
        release.set()
        writer.join(10)
    assert calls and len(calls) == 1, "written once"

    # 2. No write under way: a Cancel in the parent's journal, inside the parent's pace, is heard at the door.
    parent_state = {"cancelled": False}
    child, _, _ = _limit(3600)
    parent = _Cancellation(_journal(parent_state), None, time.time_ns() + 3600 * S)
    child.caller = parent
    assert parent.is_set() is False  # The parent's poll has just read its journal.
    parent.control_poll.next_read = time.monotonic() + 60  # Its pace, held open.
    parent_state["cancelled"] = True
    assert child.is_set() is False, "the ordinary answer: the parent's poll has not read the Cancel yet"
    assert child.is_set_now() is True
    assert (child.reason, parent.reason) == ("caller_cancelled", "user_cancelled"), (child.reason, parent.reason)
