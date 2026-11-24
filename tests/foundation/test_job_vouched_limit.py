"""Source317a (baby step 5, build 1): no clock ends a job its watch vouches for.

TRIAL17B: a workflow's time limit cut a repair round while the job's watch saw it as model_active. The limit the lead
had sent was fixed, and nothing asked the watch. Here: the watch's one answer (vouched), the new stop for a job that
is busy with nothing new, the lease tried again, the limit moved in the workflow's record, a cancel's reason and
output tail, and the words the lead reads.

The four tests at the end marked SANDBOX run a small stand-in CLI as a real child process in the real job sandbox
(bwrap, proxy, pid namespace) through AR's job runner; two of them inside a step of a real workflow (real journal,
controller, supervisor and lease broker). The stand-in prints Codex-shaped lines; everything else is AR's own.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import JobSettings, make_job_copy, run_cli_job
from agent_rocko.cli_job_sandbox import JobSandbox
from agent_rocko.cli_job_watch import JobLimits, JobStopped, JobWatch, step_key
from agent_rocko.model_cancellation import (CANCEL_CAUSES, CombinedCancellationSignal, HostShutdownSignal,
                                            cancellation_cause)
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.orchestration_workflow import LEASE_CLOSE_SECONDS, _Cancellation, catch_all_of
from agent_rocko.orchestration_workflow_journal import (MAX_JOB_EXTENSIONS, MAX_ROUND_INDEX, MAX_RUN_REQUESTS,
                                                        MAX_SLEEP_CREDITS, MAX_WORKFLOW_EVENTS)
from .test_orchestration_workflow import _Scenario, _payload

S = 1_000_000_000
SANDBOX = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                             reason="the job sandbox needs Linux, bwrap and AR's root service user")


# --- The watch's answer, on a clock the test moves ---------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _watch(clock, *, hard_end=10 ** 30, **limits):
    watch = JobWatch(limits=JobLimits(**limits), clock=clock, proc_root="/nonexistent")
    if hard_end is not None:
        watch.hard_end = lambda: hard_end
    return watch


def _step(watch, name, result):
    key = f"{name}-{watch.events}"
    watch.tool_started(key, name)
    watch.tool_finished(key, step_key(name), step_key(result), name)


def _run(watch, clock, seconds, each_second):
    """Move the clock a second at a time; returns (second, code, reason) of a stop, or None."""
    for tick in range(seconds):
        clock.now += 1.0
        try:
            each_second(tick)
            watch.check()
        except JobStopped as stopped:
            return tick + 1, stopped.code, stopped.watch_reason
    return None


def test_the_watch_vouches_for_a_job_that_is_alive_and_made_a_new_step_within_one_period():
    clock = _Clock()
    watch = _watch(clock)
    assert watch.vouched(), "a job that has just started is vouched for through its first period"
    for _ in range(35):  # 3,500 s of thinking: alive, no finished step yet
        clock.now += 100
        watch.model_event()
    assert watch.vouched()
    clock.now += 100
    watch.model_event()
    assert not watch.vouched(), "alive, and a whole period with no new step: not vouched for"
    _step(watch, "read a.py", "one")
    assert watch.vouched() and watch.new_steps == 1
    clock.now += 3599
    watch.model_event()
    assert watch.vouched()
    _step(watch, "read a.py", "one")  # the same call with the same result is not new ground
    clock.now += 1
    watch.model_event()
    assert not watch.vouched() and watch.new_steps == 1
    _step(watch, "read a.py", "two")  # the same call with another result is
    assert watch.vouched() and watch.new_steps == 2
    clock.now += 300  # nothing at all for the no-progress limit
    assert not watch.vouched(), "new ground a moment ago does not vouch for a job that has gone quiet"
    watch.model_event()
    assert watch.vouched()
    watch.failure("provider_rate_limited", "rate_limited", "x")
    assert not watch.vouched(), "a job that is about to be stopped is not vouched for"
    ended = _watch(clock)
    ended.finished = True
    assert not ended.vouched(), "a job that has ended is not vouched for"
    assert watch.summary()["new_steps"] == 2 and watch.summary()["since_new_step_s"] == 300.0


def test_inside_a_step_a_job_that_only_thinks_stops_at_the_end_of_one_period_as_nothing_new():
    clock = _Clock()
    watch = _watch(clock)
    stopped = _run(watch, clock, 4000, lambda tick: watch.model_event() if tick % 2 == 0 else None)
    assert stopped == (3600, "timeout", "nothing_new") and watch.stopped_by == "nothing_new"
    assert watch.ceiling_extensions == 0


def test_a_job_that_keeps_making_new_steps_is_never_stopped_by_its_ceiling_inside_a_step():
    clock = _Clock()
    watch = _watch(clock)
    assert _run(watch, clock, 3 * 3600 + 100, lambda tick: _step(watch, "edit", tick) if tick % 600 == 0 else
                watch.model_event()) is None
    assert watch.ceiling_extensions == 3


def test_a_circle_of_the_same_steps_stops_one_period_after_its_last_new_step():
    clock = _Clock()
    watch = _watch(clock)

    def circle(tick):  # three different reads round and round, each with the result it always has
        if tick % 5 == 0:
            _step(watch, f"read {(tick // 5) % 3}", (tick // 5) % 3)
    stopped = _run(watch, clock, 3 * 3600, circle)
    # Source320a: the three new pairs came in the first 11 seconds. One period after the last of them the job stops;
    # it no longer runs on to the end of a second period.
    assert stopped == (3611, "timeout", "nothing_new") and watch.new_steps == 3 and watch.ceiling_extensions == 1


def test_outside_a_step_the_ceiling_renews_for_a_working_job_as_it_does_inside_one():
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    # Source327a (item 2): before, (3600, "timeout", "job_ceiling") whatever the job was doing.
    assert _run(watch, clock, 4000, lambda tick: _step(watch, "edit", tick) if tick % 10 == 0 else None) is None
    assert watch.ceiling_extensions == 1
    # One that only thinks is still stopped, by the window, as inside a step.
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    assert _run(watch, clock, 4000, lambda tick: watch.model_event())[1:] == ("timeout", "nothing_new")


def test_a_job_that_went_quiet_at_its_ceiling_is_stopped_for_the_ceiling_not_as_nothing_new():
    clock = _Clock()
    watch = _watch(clock, no_progress_seconds=3600.0, ceiling_seconds=3600.0)
    stopped = _run(watch, clock, 4000, lambda tick: None)  # no event at all: both limits fall on the same second
    assert stopped == (3600, "timeout", "job_ceiling")


# --- The lease: a refusal is tried again while the watch vouches --------------------------------------------------------

class _Lease:
    """A step lease whose broker answers each renewal from a list (True grants it), then refuses."""

    def __init__(self, close_ns, answers):
        self.close_ns, self.answers, self.asked = close_ns, list(answers), 0

    def cover(self, end_ns):
        self.asked += 1
        if self.answers and self.answers.pop(0):
            self.close_ns = end_ns
        return min(end_ns, self.close_ns)


def _leased(answers, reach_seconds=0.3):
    clock = _Clock()
    wall = time.time_ns()
    watch = _watch(clock, hard_end=wall + 1000 * S)
    watch.lease = _Lease(wall + int(reach_seconds * S), answers)
    return clock, watch


def test_a_lease_refused_once_is_asked_again_at_the_next_sample_and_the_job_goes_on():
    clock, watch = _leased([False, True])
    watch.check()
    assert watch.lease.asked == 1, "the first renewal is refused"
    clock.now += 1.0
    watch.model_event()
    watch.check()
    assert watch.lease.asked == 1, "not asked again before a sample has passed"
    clock.now += 1.0
    watch.model_event()
    watch.check()
    assert watch.lease.asked == 2, "asked again one sample later"
    time.sleep(0.35)  # past where the refused lease reached
    watch.check()
    assert watch.stopped_by is None
    # Granted only after the old reach has passed (no check fell in between): the job goes on from that grant.
    clock, watch = _leased([False, True])
    watch.check()
    time.sleep(0.35)
    clock.now += 2.0
    watch.model_event()
    watch.check()
    assert watch.lease.asked == 2 and watch.stopped_by is None and watch._lease_reach is None


def test_a_lease_still_refused_at_its_reach_stops_the_job_there():
    clock, watch = _leased([])
    watch.check()
    for _ in range(3):
        clock.now += 2.0
        watch.model_event()
        watch.check()
    assert watch.lease.asked == 4, "each sample asked again"
    time.sleep(0.35)
    with pytest.raises(JobStopped) as stopped:
        watch.check()
    assert (stopped.value.code, stopped.value.watch_reason) == ("timeout", "lease_end")


def test_a_refused_lease_is_not_asked_again_for_a_job_the_watch_does_not_vouch_for():
    clock, watch = _leased([False, True])
    watch.check()
    clock.now += 299.0  # quiet: one second short of the no-progress stop, which the vouching has already passed
    watch.last_progress_at = clock.now - 300.0
    time.sleep(0.35)
    with pytest.raises(JobStopped) as stopped:
        watch.check()
    assert stopped.value.watch_reason == "lease_end" and watch.lease.asked == 1


def test_a_lease_another_holder_renewed_far_enough_clears_an_earlier_refusal():
    clock, watch = _leased([])
    watch.check()
    assert watch._lease_reach is not None
    watch.lease.close_ns = time.time_ns() + 2000 * S  # renewed elsewhere, past the job's hard end
    time.sleep(0.35)
    watch.check()
    assert watch._lease_reach is None and watch.stopped_by is None


# --- The workflow's record and its limit ---------------------------------------------------------------------------------

def _round(created, extension=0):
    return {"created_at_ns": created, "catch_all": {"version": 1, "allowances": {}, "extension_s": extension,
                                                    "lease_s": 1}}


def test_what_running_jobs_added_moves_the_end_of_a_sent_limit_and_of_the_catch_all():
    sent = {"config": {"policy": {"deadline_seconds": 1800}, "deadline_set": True}, "rounds": [_round(100 * S)]}
    assert catch_all_of(sent) == {"ends_at_ns": 1900 * S, "seconds": 1800, "basis": "set"}
    assert catch_all_of({**sent, "job_extension_s": 3600}) == {"ends_at_ns": 5500 * S, "seconds": 5400, "basis": "set"}
    grown = {"config": {"policy": {"deadline_seconds": 1800}, "deadline_set": False},
             "rounds": [_round(100 * S, 3000)], "job_extension_s": 3600}
    assert catch_all_of(grown) == {"ends_at_ns": 6700 * S, "seconds": 6600, "basis": "start"}
    # Never after the campaign's end; Source327a (item 1): that end moves by what the running jobs added too
    # (before, it stayed at 2000 and cut the moved limit short).
    campaign = {"root": {"deadline_unix_ns": 2000 * S}}
    assert catch_all_of({**sent, "config": {**sent["config"], "campaign": campaign}})["ends_at_ns"] == 1900 * S
    assert catch_all_of({**sent, "config": {**sent["config"], "campaign": campaign},
                         "job_extension_s": 3600})["ends_at_ns"] == 5500 * S
    early = {"root": {"deadline_unix_ns": 1000 * S}}
    assert catch_all_of({**sent, "config": {**sent["config"], "campaign": early}})["ends_at_ns"] == 1000 * S
    assert catch_all_of({**sent, "config": {**sent["config"], "campaign": early},
                         "job_extension_s": 3600})["ends_at_ns"] == 4600 * S


def _end(state):
    return catch_all_of(state)["ends_at_ns"]


def _series(tmp_path, **policy):
    """A repeat series parent that has not run: a real workflow record that has an end (its start plus its limit)."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 2, "deadline_seconds": 1800, **policy}, command_id="create-series",
        repeat={"count": 2, "interval_seconds": 1},
        _continuation={"origin": {"kind": "manual_workflow", "command_id": "series-task"}})
    journal = scenario.controller._journal(scenario.workflow_id)
    return scenario, runtime, journal, _end(journal.snapshot())


def test_the_record_keeps_one_move_per_end_replays_it_and_the_same_move_asked_again_writes_nothing(tmp_path):
    scenario, _runtime, journal, end = _series(tmp_path)
    before = journal.snapshot()
    assert "job_extension_s" not in before and end == before["created_at_ns"] + 1800 * S
    after = journal.extend_for_job(3600, from_end_ns=end, end_of=_end)
    assert (after["job_extension_s"], after["job_extensions"], after["job_moved_from_ns"]) == (3600, 1, end)
    assert after["revision"] == before["revision"] + 1 and _end(after) == end + 3600 * S
    assert journal.cancellation_requested() is False, "the 10 ms control poll reads the new record type at the tail"
    again = scenario.controller._journal(scenario.workflow_id).snapshot()  # a fresh read replays it
    assert (again["job_extension_s"], again["job_moved_from_ns"], _end(again)) == (3600, end, end + 3600 * S)
    # The same move asked again (a try repeated after a read failed): nothing is written, and the record says the
    # move is there.
    repeat = journal.extend_for_job(3600, from_end_ns=end, end_of=_end)
    assert repeat["revision"] == after["revision"] and repeat["job_moved_from_ns"] == end
    assert repeat["job_extension_s"] == 3600
    # An end that is not this workflow's (another workflow's limit is the near one): nothing written.
    other = journal.extend_for_job(3600, from_end_ns=end + 5, end_of=_end)
    assert other["revision"] == after["revision"] and other["job_moved_from_ns"] == end
    for bad in (0, -1, 4 * 3600 + 1, 60.0, True):
        with pytest.raises(ValueError):
            journal.extend_for_job(bad, from_end_ns=end, end_of=_end)
    state = after
    for _ in range(MAX_JOB_EXTENSIONS - 1):
        state = journal.extend_for_job(60, from_end_ns=_end(state), end_of=_end)
    assert state["job_extensions"] == MAX_JOB_EXTENSIONS and _end(state) == end + (3600 + 31 * 60) * S
    full = journal.extend_for_job(60, from_end_ns=_end(state), end_of=_end)
    assert full["revision"] == state["revision"] and full["job_moved_from_ns"] != _end(state), "no more moves"


def test_a_move_that_cannot_be_made_is_refused_without_raising_and_nothing_is_written(tmp_path, monkeypatch):
    import agent_rocko.orchestration_workflow_journal as journal_module
    # A workflow that has finished.
    _scenario, _runtime, journal, end = _series(tmp_path / "finished")
    journal.finish("blocked", "done here", command_id="finish")
    done = journal.snapshot()
    refused = journal.extend_for_job(3600, from_end_ns=end, end_of=_end)
    assert refused["revision"] == done["revision"] and "job_moved_from_ns" not in refused
    # A move that would not move the end (a campaign's end stands in the way).
    _scenario, _runtime, journal, end = _series(tmp_path / "wall")
    events = journal.snapshot()["revision"]
    refused = journal.extend_for_job(3600, from_end_ns=end, end_of=lambda state: min(_end(state), end))
    assert refused["revision"] == events and "job_moved_from_ns" not in refused
    # A record with no slot to spare. Kept free: every round the policy still allows, the finish, and a cancel's.
    kept = (MAX_ROUND_INDEX + 1) + 1 + 1
    monkeypatch.setattr(journal_module, "MAX_WORKFLOW_EVENTS", events + kept)
    refused = journal.extend_for_job(3600, from_end_ns=end, end_of=_end)
    assert refused["revision"] == events and "job_moved_from_ns" not in refused
    monkeypatch.setattr(journal_module, "MAX_WORKFLOW_EVENTS", events + kept + 1)  # one slot more: the move fits
    assert journal.extend_for_job(3600, from_end_ns=end, end_of=_end)["job_moved_from_ns"] == end
    # Every kind that has a count of its own, at its most, fits the real bound with room: 139 slots are left for
    # the two kinds that have none (a pause or resume, an inbox pick).
    counted = 1 + (MAX_ROUND_INDEX + 1) + MAX_RUN_REQUESTS + 1 + MAX_SLEEP_CREDITS + MAX_JOB_EXTENSIONS + 1 + 1
    assert (counted, MAX_WORKFLOW_EVENTS - counted) == (117, 139)


def test_the_controller_writes_the_workflow_whose_limit_it_is_and_says_if_the_move_is_in_a_record(tmp_path):
    scenario, _runtime, journal, end = _series(tmp_path)
    assert scenario.controller._move_for_job(journal, 3600, end + 7) == (False, end), "no workflow ends there"
    assert journal.snapshot()["revision"] == 1
    assert scenario.controller._move_for_job(journal, 3600, end) == (True, end + 3600 * S)
    assert scenario.controller._move_for_job(journal, 3600, end) == (True, end + 3600 * S), "asked again: only read"
    assert journal.snapshot()["job_extensions"] == 1


class _Job:
    """What the limit asks of a job's watch."""

    def __init__(self, *, vouches=True, period=3600.0):
        self.vouches, self.finished = vouches, False
        self.limits = SimpleNamespace(ceiling_seconds=period)

    def vouched(self):
        return self.vouches and not self.finished


def _moved(end_ns):
    return True, end_ns + 3600 * S


def _limit(ends_in_seconds, answers=(), caller=None):
    """A workflow's limit ending `ends_in_seconds` from now. Its writes answer from `answers` in turn: an exception
    to raise, (is the move recorded, the workflow's end), or a function of the end being moved."""
    base = time.time_ns() + int(ends_in_seconds * S)
    left, calls = list(answers), []

    def write(seconds, from_end_ns):
        calls.append((seconds, from_end_ns))
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer(from_end_ns) if callable(answer) else answer
    journal = SimpleNamespace(cancellation_requested=lambda: False)
    return _Cancellation(journal, caller, base, extend=write), calls, base


def test_a_minute_before_the_limit_a_vouched_job_moves_it_by_one_watch_period(tmp_path):
    limit, calls, base = _limit(LEASE_CLOSE_SECONDS + 30, [_moved])
    limit.attach_watch(_Job())
    assert not limit.is_set() and calls == [], "more than a minute to go: nothing is written"
    limit, calls, base = _limit(LEASE_CLOSE_SECONDS - 5, [_moved])
    limit.attach_watch(_Job())
    assert not limit.is_set() and calls == [(3600, base)]
    assert limit.deadline_ns == limit.deadline_unix_ns == base + 3600 * S
    assert not limit.is_set() and calls == [(3600, base)], "moved once; the next look is far from the new end"
    # The move is the watch's own period, whatever the step's allowance is: the watch vouches a period at a time.
    limit, calls, base = _limit(5, [lambda end: (True, end + 7200 * S)])
    limit.attach_watch(_Job(period=7200.0))
    assert not limit.is_set() and calls == [(7200, base)] and limit.deadline_ns == base + 7200 * S


def test_the_limit_ends_a_job_the_watch_does_not_vouch_for_or_that_has_ended():
    for job in (_Job(vouches=False), _Job()):
        limit, calls, base = _limit(-1, [_moved])
        job.finished = job.vouches
        limit.attach_watch(job)
        assert limit.is_set() and limit.reason == "workflow_deadline" and calls == []
    limit, calls, base = _limit(-1, [_moved])  # no job at all
    assert limit.is_set() and limit.reason == "workflow_deadline" and calls == []


def test_one_vouched_job_among_several_moves_the_limit_and_an_ended_one_is_forgotten():
    limit, calls, base = _limit(5, [_moved])
    ended, busy, working = _Job(), _Job(vouches=False), _Job()
    ended.finished = True
    for job in (ended, busy, working, working):
        limit.attach_watch(job)
    assert limit.jobs == [busy, working], "handed over twice is held once; an ended job is dropped"
    assert not limit.is_set() and calls == [(3600, base)]


def test_a_write_or_read_that_fails_is_tried_again_a_quarter_second_later_and_never_switches_moves_off():
    limit, calls, base = _limit(1, [RuntimeError("the record is busy"), KeyError("unreadable"), _moved])
    limit.attach_watch(_Job())
    assert not limit.is_set() and len(calls) == 1
    assert not limit.is_set() and len(calls) == 1, "not hammered from the 10 ms loop"
    time.sleep(0.3)
    assert not limit.is_set() and len(calls) == 2
    time.sleep(0.3)
    assert not limit.is_set() and calls == [(3600, base)] * 3 and limit.deadline_ns == base + 3600 * S
    time.sleep(0.6)  # past the old end
    assert not limit.is_set()
    # Never written at all: the limit stands (fails closed), and it was tried to the end.
    limit, calls, base = _limit(1, [RuntimeError("the record is busy")] * 40)
    limit.attach_watch(_Job())
    for _ in range(14):
        assert not limit.is_set() or time.time_ns() >= base
        time.sleep(0.1)
    assert limit.is_set() and limit.reason == "workflow_deadline" and 3 <= len(calls) <= 6


def test_a_move_the_record_refused_is_not_asked_again_and_the_limit_stands_there():
    limit, calls, base = _limit(1, [lambda end: (False, end)])  # a full record, a finished workflow, a wall
    limit.attach_watch(_Job())
    assert not limit.is_set() and calls == [(3600, base)]
    time.sleep(0.6)
    assert not limit.is_set() and len(calls) == 1, "no retry loop"
    time.sleep(0.6)
    assert limit.is_set() and limit.reason == "workflow_deadline" and len(calls) == 1
    # With no way to write at all, nothing is tried.
    limit = _Cancellation(SimpleNamespace(cancellation_requested=lambda: False), None, time.time_ns() - S)
    limit.attach_watch(_Job())
    assert limit.is_set() and limit.reason == "workflow_deadline"


def test_the_record_is_written_with_the_lock_not_held_and_one_writer_at_a_time():
    seen = {}

    def slow(end):
        seen["lock_free"] = limit.lock.acquire(blocking=False)
        if seen["lock_free"]:
            limit.lock.release()
        started = time.monotonic()
        seen["other"] = limit.is_set()  # another look while this write is under way (a Stop's, the watch's)
        seen["other_took"] = time.monotonic() - started
        time.sleep(0.2)
        return _moved(end)
    limit, calls, base = _limit(30, [slow])
    limit.attach_watch(_Job())
    assert not limit.is_set()
    assert seen == {"lock_free": True, "other": False, "other_took": seen["other_took"]} and seen["other_took"] < 0.1
    assert len(calls) == 1, "the look that came during the write did not start a second one"


class _Request:
    """The request's own signal: its end follows the same records, re-read when it is told to or reached."""

    def __init__(self, read, failing_reads=0):
        self.read, self.failing, self.deadline_unix_ns, self.reason, self.refreshed = read, failing_reads, read(), None, 0

    def refresh_now(self):
        self.refreshed += 1
        if self.refreshed <= self.failing:
            return  # the read failed and was swallowed, as nested_workflow's does: the old end is kept
        self.deadline_unix_ns = self.read()

    def is_set(self):
        if self.reason is None and time.time_ns() >= self.deadline_unix_ns:
            self.deadline_unix_ns = self.read()
            if time.time_ns() >= self.deadline_unix_ns:
                self.reason = "workflow_deadline"
        return self.reason is not None


def test_the_limit_is_moved_before_the_request_s_own_signal_is_asked_and_that_signal_is_told():
    """The request's signal (nested_workflow.cancellation) ends at this same limit and is asked first. Moved only
    at the limit, the job would be cut by that signal before its watch was ever asked."""
    record = {"end": 0}
    request = _Request(lambda: record["end"])

    def write(end):
        record["end"] = end + 3600 * S
        return True, record["end"]
    limit, calls, base = _limit(2, [write], caller=request)
    record["end"] = request.deadline_unix_ns = base
    limit.attach_watch(_Job())
    assert not limit.is_set() and calls == [(3600, base)]
    assert request.refreshed == 1 and request.deadline_unix_ns == base + 3600 * S, "the request's signal re-read at once"
    assert limit.deadline_unix_ns == base + 3600 * S, "so the job's hard end, and its lease, follow at once"
    time.sleep(2.1)  # past the old end
    assert not limit.is_set() and request.reason is None


def test_a_parent_s_nearer_limit_is_the_end_that_is_moved_and_a_failed_re_read_of_it_is_tried_again():
    """A job in a child workflow: the near end is its parent's, which the request's signal carries. The move is
    in the parent's record; the child's own end is far and stays. The signal's first re-read fails."""
    record = {"end": time.time_ns() + 1 * S}
    near = record["end"]
    request = _Request(lambda: record["end"], failing_reads=1)

    def write(end):
        if record["end"] == end:
            record["end"] = end + 3600 * S  # written once; asked again, the record already has it
        return True, base
    limit, calls, base = _limit(5000, [write, write], caller=request)
    limit.attach_watch(_Job())
    assert not limit.is_set() and calls == [(3600, near)], "the end to move is the nearer one, not this workflow's"
    assert request.deadline_unix_ns == near, "the signal could not re-read"
    time.sleep(0.3)
    assert not limit.is_set() and calls == [(3600, near)] * 2 and request.deadline_unix_ns == near + 3600 * S
    assert limit.deadline_ns == base
    time.sleep(0.8)  # past the old end
    assert not limit.is_set() and request.reason is None and len(calls) == 2


def test_a_call_s_watch_still_goes_to_the_end_of_limit_grace_and_a_job_s_watch_never_does():
    limit, calls, base = _limit(100)
    job, call = _Job(), SimpleNamespace(ended=False)
    limit.attach_watch(call)
    assert limit.grace.watch is call and limit.jobs == []
    limit.attach_watch(job)
    assert limit.grace.watch is call and limit.jobs == [job]


def test_a_cancel_s_record_names_the_real_cause_in_a_known_word():
    class _Signal:
        def __init__(self, reason=None, on=True, caller=None):
            self.reason, self.on, self.caller = reason, on, caller

        def is_set(self):
            return self.on
    assert cancellation_cause(None) is None and cancellation_cause(_Signal("user_cancelled", on=False)) is None
    for word in CANCEL_CAUSES:
        assert cancellation_cause(_Signal(word)) == word
    assert cancellation_cause(_Signal()) == "cancelled", "a set signal that names nothing"
    assert cancellation_cause(_Signal("some_new_word")) == "cancelled", "only the known words are stored"
    both = CombinedCancellationSignal(_Signal("user_cancelled", on=False),
                                      CombinedCancellationSignal(_Signal("host_stopping"), threading.Event()))
    assert cancellation_cause(both) == "host_stopping", "the first signal that is set, at any depth"
    person = CombinedCancellationSignal(threading.Event(), CombinedCancellationSignal(_Signal("user_cancelled")))
    assert person.reason == "cancelled", "the combined signal's own word for it loses who stopped it"
    assert cancellation_cause(person) == "user_cancelled"
    stopped = threading.Event()
    stopped.set()
    assert cancellation_cause(CombinedCancellationSignal(threading.Event(), stopped)) == "cancelled"
    # A signal that only says its caller stopped it is looked through to the caller's own cause.
    assert cancellation_cause(_Signal("caller_cancelled", caller=_Signal("host_stopping"))) == "host_stopping"
    assert cancellation_cause(_Signal("caller_cancelled", caller=_Signal())) == "caller_cancelled"
    assert cancellation_cause(_Signal("caller_cancelled", caller=_Signal("some_new_word"))) == "caller_cancelled"
    assert cancellation_cause(_Signal("caller_cancelled")) == "caller_cancelled"
    # The real thing: a host shutdown reaches a workflow's step through the workflow's own signal.
    shutdown = HostShutdownSignal()
    shutdown.set()
    step = _Cancellation(SimpleNamespace(cancellation_requested=lambda: False), shutdown, time.time_ns() + 3600 * S)
    assert step.is_set() and step.reason == "caller_cancelled" and cancellation_cause(step) == "host_stopping"

    class _Broken:
        def is_set(self):
            raise RuntimeError("unreadable")
    assert cancellation_cause(_Broken()) is None


# --- The words the lead reads ----------------------------------------------------------------------------------------------

def test_generation_120_says_what_the_two_time_fields_do_and_119_keeps_its_words():
    from agent_rocko import start_change as sc
    old, new = sc.START_CHANGE_SCHEMA_V10["properties"], sc.START_CHANGE_SCHEMA_V11["properties"]
    assert old["deadline_seconds"]["description"] == "Optional; the workflow default applies when left out."
    assert "not a hard stop" in new["deadline_seconds"]["description"]
    assert "grows while the work is getting somewhere" in new["deadline_seconds"]["description"]
    assert "best left out" in new["deadline_seconds"]["description"]
    assert "does not use it" in new["task_budget_seconds"]["description"]
    assert "does not use it" not in old["task_budget_seconds"]["description"]
    # Only the two descriptions differ: the field stays, with its type and range.
    for name in ("deadline_seconds", "task_budget_seconds"):
        assert {k: v for k, v in new[name].items() if k != "description"} == {
            k: v for k, v in old[name].items() if k != "description"}
    rest = lambda schema: {k: v for k, v in schema.items() if k not in ("deadline_seconds", "task_budget_seconds")}  # noqa: E731
    assert rest(new) == rest(old)
    assert (sc.START_CHANGE_V11_DISCOVERY, sc.START_CHANGE_V11_VERSION) == (120, "1.10.0")


def test_the_lead_is_given_the_new_words_from_generation_120_only():
    from agent_rocko import start_change as sc
    from .test_start_change import _registry
    seen = {}
    for generation in (119, 120):
        tool = _registry([], discovery=generation)._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()
        seen[generation] = (tool["version"], tool["argument_schema"]["properties"]["deadline_seconds"]["description"])
    assert seen[119] == ("1.9.0", "Optional; the workflow default applies when left out.")
    assert seen[120] == ("1.10.0", sc.DEADLINE_TRUTH)
    # create_workflow's limit grows the same way, and from 120 says the same.
    from agent_rocko.mediated_application_services import _typed_request
    from agent_rocko.orchestration_workflow_plan import DEADLINE_DESCRIPTION
    shown = {generation: _typed_request("application.orchestrators.create_workflow", discovery_version=generation)[
        "schema"]["properties"]["policy"]["properties"]["deadline_seconds"] for generation in (119, 120)}
    assert shown[119]["description"] == DEADLINE_DESCRIPTION and "Hard limit" in DEADLINE_DESCRIPTION
    assert shown[120]["description"] == sc.DEADLINE_TRUTH
    assert {k: v for k, v in shown[120].items() if k != "description"} == {
        k: v for k, v in shown[119].items() if k != "description"}


def test_full_auto_guidance_80_tells_the_lead_to_leave_the_limit_out_and_79_keeps_its_text():
    from agent_rocko import task_execution_authorization as auth
    assert auth._POLICY_VERSION >= 80  # Source349a made 81 current; its text is 80's.
    old, new = auth._context_text(4, 79), auth._context_text(4, 80)
    assert "Allow a repair in deadline_seconds" in old and "Leave deadline_seconds out" not in old
    assert "Allow a repair in deadline_seconds" not in new
    assert ("Leave deadline_seconds out too: the workflow's time grows while the work is getting somewhere."
            in new)
    cut = lambda text: text.replace(" Allow a repair in deadline_seconds.", "").replace(  # noqa: E731
        " Leave deadline_seconds out too: the workflow's time grows while the work is getting somewhere.", "")
    assert cut(old) == cut(new), "nothing else in the guidance changed"


# --- The worker step keeps the cancel's reason ---------------------------------------------------------------------------

def _worker_seam(area, monkeypatch, job):
    """run_worker itself (AR's real area, state, copies and checks); `job` stands in for the CLI job."""
    from agent_rocko import cli_job_fabric as fab
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.adapter, cli.row = SimpleNamespace(root=area / "state"), SimpleNamespace(provider_name="codex"), {
        "id": "codex"}
    cli.run_job = lambda job, *, cancellation=None: job(cli.adapter, cancellation)
    monkeypatch.setattr(cli_job_runner, "run_cli_job", job)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (area / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: JobSettings())

    def run(**more):
        # Source339a (b): the task's grant, read again before the copy and before the capture, is active.
        fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
            assignment_context=lambda capsule_id, original: {"state": "active", "options": {
                "experiment_id": "exp-1", "editable_paths": ["app.py"]}}))
        return fab.run_worker(fabric, executor=cli, capsule_id="w1",
                              spec={"workload_id": "edit"}, request=SimpleNamespace(request_id="r"), prompt="Do it.",
                              workspace_task={"options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}},
                              workflow_context={"original_request": {"origin": "stand-in"}}, **more)
    return fab, run


@pytest.fixture
def project_area():
    root = Path("/var/tmp/ar-p317a-tests") / uuid.uuid4().hex[:12]
    project = root / "project"
    project.mkdir(parents=True)
    (project / "app.py").write_text("print('one')\n")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(os.name != "posix" or shutil.which("git") is None, reason="AR's job copies are made on Linux")
def test_the_worker_step_keeps_why_a_cancelled_job_was_cancelled(project_area, monkeypatch):
    def cancelled_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, tmp_files):
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        return SimpleNamespace(ok=False, code="cancelled", stopped_by=None, cancel_reason="workflow_deadline",
                               message="model execution was cancelled", provider="codex", final_text="so far",
                               steps=[], watch={"seconds": 1.0}, copy_seconds=0.01, context={},
                               records=str(records), diff={"patch_bytes": 0})
    fab, run = _worker_seam(project_area, monkeypatch, cancelled_job)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cancelled" and "(workflow_deadline)" in str(stopped.value)
    assert getattr(stopped.value, "watch_reason", None) is None, "a cancel is not a watch stop"
    area_dir, = (project_area / "state" / "cli-jobs").glob("*/*")
    last = json.loads((area_dir / "state.json").read_text())["runs"][-1]
    assert last["stopped_by"] == "workflow_deadline" and last["code"] == "cancelled"
    # The next session's note names the reason.
    assert b"stopped: workflow_deadline" in fab._handoff_file(last)["ar-handoff.txt"]


# --- A real child process through the job runner ---------------------------------------------------------------------------

FAKE_CLI = r'''#!{python} -I
import json, sys, time
scenario, _, count = sys.stdin.read().strip().partition(":")
def out(**doc):
    print(json.dumps(doc), flush=True)
def step(n):
    out(type="item.started", item={{"id": f"c{{n}}", "type": "command_execution", "command": f"probe {{n}}"}})
    out(type="item.completed", item={{"id": f"c{{n}}", "type": "command_execution", "command": f"probe {{n}}",
                                     "aggregated_output": f"result {{n}}", "exit_code": 0}})
def think():
    out(type="item.completed", item={{"id": "r", "type": "reasoning", "text": "x"}})
out(type="thread.started")
open("app.py", "w").write("print('two')\n")  # The job's work: a real edit in its copy.
if scenario == "new_steps":       # A new step result every second, then a final message.
    for n in range(int(count)):
        step(n)
        time.sleep(1)
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done after new steps"}})
    sys.exit(0)
if scenario == "thinks":          # Alive for ever, and never one finished step.
    while True:
        think()
        time.sleep(1)
'''


@pytest.fixture
def stand_in(project_area):
    (project_area / "prog" / "bin").mkdir(parents=True)
    fake = project_area / "prog" / "bin" / "fakecli"
    fake.write_text(FAKE_CLI.format(python=sys.executable))
    fake.chmod(0o755)
    return SimpleNamespace(root=project_area, project=project_area / "project", adapter=SimpleNamespace(
        provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
        reasoning_effort=None, service_tier=None, executable=str(fake), environment={},
        route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli")))


def _real_job(stand_in, scenario, *, cancellation, name=None, **limits):
    """AR's job runner with the stand-in CLI. Returns the outcome and the job's own watch."""
    name = name or scenario.replace(":", "-")
    copy = make_job_copy(stand_in.project, stand_in.root / name / "copy")
    made, make = [], cli_job_runner.JobWatch

    def keep(*args, **kwargs):
        made.append(make(*args, **kwargs))
        return made[-1]
    cli_job_runner.JobWatch = keep
    try:
        outcome = run_cli_job(stand_in.adapter, copy=copy, prompt=scenario, job_root=stand_in.root / name / "job",
                              settings=JobSettings(limits=JobLimits(**limits)), cancellation=cancellation,
                              on_state=lambda state: None)
    finally:
        cli_job_runner.JobWatch = make
    return outcome, made[0]


class _FarEnd:
    """A step's signal that is never set and ends far away: the job is inside a step."""
    deadline_unix_ns = 10 ** 30

    def is_set(self):
        return False


@SANDBOX
def test_real_child_alive_with_nothing_new_for_one_period_is_stopped_as_nothing_new_and_its_patch_is_kept(stand_in):
    started = time.monotonic()
    outcome, watch = _real_job(stand_in, "thinks", cancellation=_FarEnd(), no_progress_seconds=60.0,
                               ceiling_seconds=60.0)
    took = time.monotonic() - started
    assert (outcome.ok, outcome.code, outcome.stopped_by) == (False, "timeout", "nothing_new")
    assert 55 <= took <= 100, took
    assert outcome.watch["state"] == "model_active" and outcome.watch["steps"] == 0
    assert outcome.watch["events"] >= 40 and outcome.watch["new_steps"] == 0, "it was alive the whole time"
    patch = Path(outcome.records) / "diff.patch"
    assert outcome.diff["patch_bytes"] > 0 and b"print('two')" in patch.read_bytes(), "the work so far is kept"
    record = json.loads((Path(outcome.records) / "job.json").read_text())
    assert record["stopped_by"] == "nothing_new" and record["cancel_reason"] is None
    assert (Path(outcome.records) / "stdout-tail.jsonl").stat().st_size > 0


class _RefusingBroker:
    """A lease broker that refuses the first `refusals` renewals, then grants."""

    def __init__(self, refusals):
        self.refusals, self.asked = refusals, 0

    def renew(self, *, lease_id, fencing_token, owner_instance_id, now_ns, lease_duration_ns):
        self.asked += 1
        if self.asked <= self.refusals:
            raise RuntimeError("renewal refused")
        return SimpleNamespace(expires_at_ns=now_ns + lease_duration_ns)

    def lease_view(self, lease_id):
        raise RuntimeError("no view")


def _leased_real_job(stand_in, refusals, name):
    from agent_rocko.step_lease import StepLease, bound
    broker = _RefusingBroker(refusals)
    now = time.time_ns()
    lease = StepLease(broker, lease_id="lease-1", fencing_token=1, owner_instance_id="w1",
                      expires_at_ns=now + (60 + 8) * S)  # it reaches 8 s from now; the step ends far later
    with bound(lease):
        outcome, watch = _real_job(stand_in, "new_steps:14", cancellation=_FarEnd(), name=name,
                                   no_progress_seconds=60.0)
    assert watch.finished and not watch.vouched(), "the runner marked the job ended: it is never vouched for again"
    return outcome, broker, lease


@SANDBOX
def test_real_child_a_lease_refused_once_then_granted_and_the_job_goes_on_past_the_old_reach(stand_in):
    outcome, broker, lease = _leased_real_job(stand_in, 1, "granted")
    assert outcome.ok and outcome.final_text == "done after new steps" and outcome.watch["seconds"] > 12
    # One refusal, then granted. (A later renewal by a few microseconds is the watch's two clocks, as before.)
    assert lease.renewals >= 1 and broker.asked == lease.renewals + 1
    # The same job when every renewal is refused: it stops where the lease reached, with its patch.
    outcome, broker, lease = _leased_real_job(stand_in, 10 ** 6, "refused")
    assert (outcome.ok, outcome.code, outcome.stopped_by) == (False, "timeout", "lease_end")
    assert 6 <= outcome.watch["seconds"] <= 11 and broker.asked >= 3, (outcome.watch, broker.asked)
    assert outcome.diff["patch_bytes"] > 0


# --- A real child process inside a step of a real workflow -------------------------------------------------------------

def _workflow_with_a_real_job(tmp_path, stand_in, scenario_text, *, on_start=None, **limits):
    """A real workflow whose worker `wa` runs the stand-in CLI as a real job before it answers. The job gets the
    step's own cancellation signal and lease, as AR's worker step gives them."""
    workflow = _Scenario(tmp_path, mode="approved")
    seen = {}
    plain = workflow.worker.execute

    def execute(request, *, cancellation=None, on_stream_event=None):
        from agent_rocko.step_lease import current
        if _payload(request)["assignment"]["workload_id"] == "wa" and "outcome" not in seen:
            seen["lease"], seen["signal"] = current(), cancellation
            if on_start is not None:
                threading.Thread(target=on_start, daemon=True).start()
            seen["outcome"], seen["watch"] = _real_job(stand_in, scenario_text, cancellation=cancellation, **limits)
            if isinstance(seen["outcome"].code, str) and seen["outcome"].code == "cancelled":
                raise ModelExecutionCancelled()
        return plain(request, cancellation=cancellation, on_stream_event=on_stream_event)
    workflow.worker.execute = execute
    return workflow, seen


@SANDBOX
def test_real_child_in_a_workflow_step_a_working_job_moves_a_sent_limit_and_finishes_past_the_old_end(
        tmp_path, stand_in):
    """TRIAL17B's case: the lead sent a limit, and the job was still working when it came."""
    workflow, seen = _workflow_with_a_real_job(tmp_path, stand_in, "new_steps:36", no_progress_seconds=60.0)
    workflow.create(deadline_seconds=30)  # the limit the lead sent ends while the job is still making new steps
    journal = workflow.controller._journal(workflow.workflow_id)
    result = workflow.run()
    saved = journal.snapshot()
    outcome = seen["outcome"]
    assert outcome.ok and outcome.final_text == "done after new steps", (outcome.code, outcome.stopped_by)
    assert outcome.watch["seconds"] > 30, "the job ran past where the sent limit ended"
    assert outcome.watch["new_steps"] == 36 and outcome.watch["stopped_by"] is None
    assert result["status"] == "accepted", (result["status"], result.get("reason"))
    # The limit moved once, by the watch's period, in the workflow's record; the page's end moved with it.
    first_round = saved["rounds"][0]["created_at_ns"]
    assert (saved["job_extensions"], saved["job_extension_s"]) == (1, 3600)
    assert saved["job_moved_from_ns"] == first_round + 30 * S, "the record names the move by the end it moved"
    assert result["catch_all"] == {"basis": "set", "seconds": 30 + 3600,
                                   "ends_at_ns": saved["rounds"][0]["created_at_ns"] + (30 + 3600) * S}
    # The step's lease was renewed to reach the new end (the real broker).
    assert seen["lease"] is not None and seen["lease"].renewals >= 1
    assert seen["lease"].expires_at_ns >= saved["rounds"][0]["created_at_ns"] + 3600 * S
    assert cancellation_cause(seen["signal"]) is None


@SANDBOX
def test_real_child_in_a_workflow_step_a_job_with_nothing_new_is_ended_by_the_sent_limit_with_its_reason_and_tail(
        tmp_path, stand_in):
    """The other side: a job the watch does not vouch for at the limit is still ended by it."""
    workflow, seen = _workflow_with_a_real_job(tmp_path, stand_in, "thinks", no_progress_seconds=60.0,
                                               ceiling_seconds=3600.0)
    workflow.create(deadline_seconds=30)
    journal = workflow.controller._journal(workflow.workflow_id)
    # In its first period a job is vouched for from its start, and (Source320a) a job that goes its whole window
    # without new ground is stopped by its own watch at that moment. This test is about the limit's side, so the
    # watch is made to answer no: the limit must then end the job itself, with its reason and the output's tail.
    real_watch = cli_job_runner.JobWatch

    def old_watch(*args, **kwargs):
        watch = real_watch(*args, **kwargs)
        watch.vouched = lambda: False
        return watch
    cli_job_runner.JobWatch = old_watch
    try:
        result = workflow.run()
    finally:
        cli_job_runner.JobWatch = real_watch
    outcome = seen["outcome"]
    assert (outcome.ok, outcome.code, outcome.stopped_by) == (False, "cancelled", None)
    assert outcome.cancel_reason == "workflow_deadline"
    assert 25 <= outcome.watch["seconds"] <= 45, outcome.watch
    assert "job_extension_s" not in journal.snapshot(), "nothing was written for a job the watch did not vouch for"
    assert result["reason"] == "workflow_deadline" and result["status"] in ("blocked", "cleanup_required"), result
    record = json.loads((Path(outcome.records) / "job.json").read_text())
    assert record["cancel_reason"] == "workflow_deadline" and record["code"] == "cancelled"
    tail = (Path(outcome.records) / "stdout-tail.jsonl").read_bytes()
    assert b'"reasoning"' in tail, "a cancelled job's record keeps its output tail"
    assert outcome.diff["patch_bytes"] > 0, "and its work so far"


@SANDBOX
def test_real_child_in_a_workflow_step_the_person_s_stop_is_recorded_with_its_reason_and_the_tail_kept(
        tmp_path, stand_in):
    holder = {}

    def stop_soon():
        time.sleep(4)
        holder["workflow"].control("cancel")
    workflow, seen = _workflow_with_a_real_job(tmp_path, stand_in, "new_steps:60", on_start=stop_soon,
                                               no_progress_seconds=60.0)
    holder["workflow"] = workflow
    workflow.create()
    result = workflow.run()
    for _ in range(300):  # the run answers "stopping" at once; the job's process ends a moment later
        if "outcome" in seen:
            break
        time.sleep(0.1)
    outcome = seen["outcome"]
    assert (outcome.ok, outcome.code, outcome.stopped_by) == (False, "cancelled", None)
    assert outcome.cancel_reason == "user_cancelled"
    assert 1 <= outcome.watch["seconds"] <= 15, outcome.watch  # the Stop came 4 s after the step began
    assert result["reason"] == "user_cancelled" and result["status"] in ("stopping", "cancelled"), result
    record = json.loads((Path(outcome.records) / "job.json").read_text())
    assert record["cancel_reason"] == "user_cancelled"
    tail = (Path(outcome.records) / "stdout-tail.jsonl").read_bytes()
    assert b"probe 1" in tail, "the steps before the Stop are in the record"
    assert outcome.diff["patch_bytes"] > 0


@SANDBOX
def test_real_job_that_fails_before_its_process_starts_is_never_handed_to_the_limit(stand_in, monkeypatch):
    """The watch is handed over inside the try that marks it ended, after everything that can fail before the start."""
    handed = []

    class _Signal(_FarEnd):
        def attach_watch(self, watch):
            handed.append(watch)

    def broken(*args, **kwargs):
        raise RuntimeError("the command could not be built")
    monkeypatch.setattr(cli_job_runner, "job_command", broken)
    with pytest.raises(RuntimeError, match="could not be built"):
        _real_job(stand_in, "new_steps:1", cancellation=_Signal(), name="unstarted")
    assert handed == [], "a job that never started has no watch vouching for it"
    monkeypatch.undo()
    outcome, watch = _real_job(stand_in, "new_steps:1", cancellation=_Signal(), name="started")
    assert outcome.ok and handed == [watch] and watch.finished


@SANDBOX
def test_real_child_in_a_child_workflow_a_working_job_moves_its_parent_s_nearer_limit_and_is_not_cut(
        tmp_path, stand_in, monkeypatch):
    """A run of a repeat series is a child workflow; the series' own limit (30 s here, counted from its start) ends
    before the child's. The job in the child is still making new steps when it comes."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow_runtime import _until
    workflow, seen = _workflow_with_a_real_job(tmp_path, stand_in, "new_steps:36", no_progress_seconds=60.0)
    runtime = BoundedWorkflowRuntime(workflow.controller, max_active=1)
    workflow.controller.create(
        workflow_id=workflow.workflow_id, owner_capsule_id="rocko", workloads=workflow.workloads,
        policy={"max_workers": 2, "deadline_seconds": 30}, command_id="create-series",
        repeat={"count": 2, "interval_seconds": 1},
        _continuation={"origin": {"kind": "manual_workflow", "command_id": "series-task"}})
    parent = workflow.controller._journal(workflow.workflow_id)
    parent_end = _end(parent.snapshot())
    monkeypatch.setattr(runtime.delivery, "start", lambda: None)
    try:
        runtime.start()
        runtime.submit(workflow.workflow_id, "series-run")
        first = runtime.repetitions.child_id(workflow.workflow_id, 1)
        _until(lambda: runtime.completion(first), timeout=120)
        child = workflow.controller._journal(first).snapshot()
        moved = parent.snapshot()
        outcome = seen["outcome"]
        assert outcome.ok and outcome.final_text == "done after new steps", (outcome.code, outcome.cancel_reason)
        assert outcome.watch["seconds"] > 30 and outcome.watch["new_steps"] == 36
        assert child["status"] == "accepted", (child["status"], child.get("reason"))
        # The parent's limit was the near one: one move, in the parent's record, named by the end it moved.
        assert (moved["job_extensions"], moved["job_moved_from_ns"]) == (1, parent_end)
        assert _end(moved) == parent_end + 3600 * S
        # Then the child's own limit (the same 30 s, counted from its first round) came near and was moved too.
        child_end = child["rounds"][0]["created_at_ns"] + 30 * S
        assert child_end > parent_end and (child["job_extensions"], child["job_moved_from_ns"]) == (1, child_end)
        assert time.time_ns() > child_end, "the job ran past where both limits ended"
    finally:
        runtime.stop(timeout_seconds=10)
