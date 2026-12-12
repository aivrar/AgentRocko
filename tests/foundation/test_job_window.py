"""Source320a (baby step 5, build 3): the watch judges new ground with a window learned per route.

Before, the period for new ground was the fixed one-hour ceiling, looked at only when a period ended. Here: the
window's own learning rule and bounds, the row a job leaves for it, the watch on a clock the test moves (the stop at
the window, the clock that stands still under a working command, a process left behind, the bound on that standing),
the words of both stops, the two clocks that now ask the watch (a workflow's limit, a step's own deadline), and the
one setting. The real child processes are in test_cli_job_live_checks.py.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric
from agent_rocko import model_call_record as record
from agent_rocko.cli_job_fabric import _job_settings, _window_of, stop_said
from agent_rocko.cli_job_watch import WINDOW_WORDS, JobLimits, JobStopped, JobWatch, _Proc, step_key
from agent_rocko.model_call_record import (EARLY_MARGIN, EARLY_SAMPLES, FLOOR_SECONDS, MIN_SAMPLES,
                                           START_STOP_SECONDS, CallRecord, job_window, learned_stop)
from agent_rocko.model_call_watch import attach_watch
from agent_rocko.orchestration_workflow import LEASE_CLOSE_SECONDS, _Cancellation
from .test_job_stop_keeps_work import POSIX, _fake_job, _review, _runs, _seam, project_area  # noqa: F401
from .test_step_progress_extension import S, _budget

FLOOR, START = 300.0, 3600.0


def _window(values, censored=0):
    samples = [(float(value), False) for value in values] + [(999.0, True)] * censored
    return job_window(samples, floor=FLOOR, start=START)


# --- The learning rule and its bounds -------------------------------------------------------------------------------

def test_a_route_with_under_five_finished_jobs_uses_the_start_value():
    assert _window([]) == (START, "start")
    assert _window([400.0] * (EARLY_SAMPLES - 1)) == (START, "start")


def test_from_five_jobs_the_window_is_the_largest_times_three():
    assert (EARLY_SAMPLES, EARLY_MARGIN) == (5, 3.0)
    assert _window([100, 150, 120, 400, 110]) == (1200.0, "early")
    assert _window([400.0] * (MIN_SAMPLES - 1)) == (1200.0, "early")


def test_from_thirty_jobs_the_ordinary_learning_rule_sets_it():
    # Under 100 samples: the larger of largest x 1.25 and median x 4.
    assert _window([400.0] * MIN_SAMPLES) == (1600.0, "learned")
    assert _window([100.0] * 29 + [800.0]) == (1000.0, "learned")
    # From 100: the 99th percentile x 1.25 (the 199th of 200 values here).
    assert _window([10.0 * n for n in range(1, 201)]) == (1990 * 1.25, "learned")


def test_the_window_keeps_its_own_bounds_and_never_a_stop_s():
    # Never under the alive limit, though a stop's floor is 30 s.
    assert FLOOR_SECONDS < FLOOR and _window([2.0] * 5) == (FLOOR, "early") and _window([2.0] * 30) == (FLOOR, "learned")
    # Never over the hour, and not held to a stop's 200 s.
    assert START_STOP_SECONDS < 500 and _window([125.0] * 30) == (500.0, "learned")
    assert _window([2000.0] * 5) == (START, "early") and _window([2000.0] * 30) == (START, "learned")
    assert job_window([(50.0, False)] * 5, floor=60.0, start=900.0) == (150.0, "early")


def test_a_window_that_stopped_more_than_two_in_a_hundred_jobs_goes_back_to_the_start_value():
    assert _window([400.0] * 49, censored=1) == (max(999.0 * 1.25, 1600.0), "learned")  # 2%: still learned
    assert _window([400.0] * 48, censored=2) == (START, "start")
    assert _window([400.0] * 4, censored=1) == (START, "start")


def test_the_stops_learned_before_are_what_they_were():
    def old(samples):
        values = sorted(seconds for seconds, _ in samples)
        if len(values) < 100:
            value = max(values[-1] * 1.25, values[len(values) // 2] * 4)
        else:
            value = values[min(len(values) - 1, int(0.99 * len(values)))] * 1.25
        return min(START_STOP_SECONDS, max(FLOOR_SECONDS, value))
    for values in ([40.0] * 30, [2.0] * 30, [1000.0] * 30, [float(n) for n in range(1, 151)],
                   [10.0] * 29 + [100.0], [float(n % 7 + 1) for n in range(120)]):
        samples = [(value, False) for value in values]
        assert learned_stop(samples) == old(samples)
    assert learned_stop([(40.0, False)] * 29) is None
    assert learned_stop([(40.0, False)] * 28 + [(40.0, True)] * 2) == START_STOP_SECONDS


# --- The row a job leaves, and the window read back through a real record -----------------------------------------------

@pytest.fixture
def kept(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def _job(no_new, *, ok=True, stopped_by=None, code=None, seconds=90.0):
    return SimpleNamespace(ok=ok, stopped_by=stopped_by, code=code, watch={
        "seconds": seconds, "longest_model_gap_s": 5.0, "longest_tool_run_s": 0.0, "longest_quiet_s": 0.0,
        "longest_no_new_s": no_new})


def _note(outcome, model="configured-default", route="grok"):
    record.note_job(route=route, transport="grok_cli", model=model, effort="", outcome=outcome)


def _learned(route="grok", model=None):
    return record.learned_job_window(route=route, model=model, floor=FLOOR, start=START)


def test_a_job_leaves_its_longest_stretch_without_new_ground_and_a_window_stop_is_censored(kept):
    _note(_job(140.0))
    _note(_job(900.0, ok=False, stopped_by="nothing_new", code="timeout", seconds=1000.0))
    _note(_job(70.0, ok=False, stopped_by="no_progress", code="timeout"))
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT kind, outcome, censored, longest_gap_s FROM call WHERE kind IN "
                          "('job_new_gap', 'job_model_gap') ORDER BY id").fetchall()
    assert rows == [("job_model_gap", "completed", 0, 5.0), ("job_new_gap", "completed", 0, 140.0),
                    # Stopped by the window: its stretch was at least that long. The model gap is not censored by it.
                    ("job_model_gap", "stopped:nothing_new", 0, 5.0), ("job_new_gap", "stopped:nothing_new", 1, 900.0),
                    # Stopped for another reason: the model gap is censored as before, the stretch is not.
                    ("job_model_gap", "stopped:no_progress", 1, 5.0), ("job_new_gap", "stopped:no_progress", 0, 70.0)]


def test_the_window_comes_back_from_the_route_s_own_finished_jobs(kept, monkeypatch):
    assert _learned() == (START, "start")
    for _ in range(EARLY_SAMPLES - 1):
        _note(_job(140.0))
    _note(_job(650.0, ok=False, stopped_by="looping", code="job_looping"))  # A job that failed teaches nothing.
    assert kept.flush() and _learned() == (START, "start")
    _note(_job(200.0))
    assert kept.flush() and _learned() == (600.0, "early")
    # Another model on the route, and another route, learn nothing from these.
    assert _learned(model="grok-other") == (START, "start") and _learned(route="codex") == (START, "start")
    for _ in range(MIN_SAMPLES):
        _note(_job(100.0))
    assert kept.flush() and _learned() == (400.0, "learned")  # median 100 x 4 against largest 200 x 1.25
    # No record handed over, or one that can't be read: the start value, nothing raised.
    monkeypatch.setattr(record, "_record", SimpleNamespace(path=kept.path.parent))
    assert _learned() == (START, "start")
    monkeypatch.setattr(record, "_record", None)
    assert _learned() == (START, "start")


def test_the_runner_reads_the_window_for_its_own_route_between_the_job_s_alive_limit_and_ceiling(kept):
    from agent_rocko.cli_job_runner import learned_job_window
    adapter = SimpleNamespace(route=SimpleNamespace(provider_id="grok", model=None))
    for _ in range(EARLY_SAMPLES):
        _note(_job(30.0))
    assert kept.flush()
    assert learned_job_window(adapter, JobLimits()) == (300.0, "early")
    assert learned_job_window(adapter, JobLimits(no_progress_seconds=60.0)) == (90.0, "early")
    assert learned_job_window(adapter, JobLimits(no_progress_seconds=60.0, ceiling_seconds=80.0)) == (80.0, "early")
    assert learned_job_window(SimpleNamespace(), JobLimits()) == (None, "start")  # can't be read: never fails the job


# --- The watch, on a clock the test moves --------------------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class _Processes:
    """The job's tool processes as the watch's sample sees them: which are alive, and which of them work."""

    def __init__(self, watch):
        self.alive, self.working, self.ticks = set(), set(), {}
        watch.root_pid = 1
        watch._job_pids = lambda: sorted(self.alive)
        watch._is_cli = lambda pid: False
        watch._usage = self.usage

    def usage(self, pid):
        if pid in self.working:
            self.ticks[pid] = self.ticks.get(pid, 0) + 1
        return _Proc(self.ticks.get(pid, 0), 0)


def _watch(clock, *, window=600.0, basis="learned", hard_end=10 ** 30, **limits):
    watch = JobWatch(limits=JobLimits(**limits), clock=clock, proc_root="/nonexistent", window=window,
                     window_basis=basis)
    if hard_end is not None:
        watch.hard_end = lambda: hard_end
    return watch


def _step(watch, name, result):
    key = f"{name}-{watch.events}"
    watch.tool_started(key, name)
    watch.tool_finished(key, step_key(name), step_key(result), name)


def _run(watch, clock, seconds, each_second=lambda tick: None):
    for tick in range(seconds):
        clock.now += 1.0
        try:
            each_second(tick)
            watch.check()
        except JobStopped as stopped:
            return tick + 1, stopped.code, stopped.watch_reason, str(stopped)
    return None


def _thinks(watch):
    return lambda tick: watch.model_event() if tick % 2 == 0 else None


def test_a_job_without_new_ground_for_its_window_stops_then_and_says_how_long_and_whose():
    clock = _Clock()
    watch = _watch(clock)

    def works_then_only_thinks(tick):
        if tick < 100 and tick % 10 == 0:
            _step(watch, "edit", tick)
        else:
            _thinks(watch)(tick)
    stopped = _run(watch, clock, 4000, works_then_only_thinks)
    # The last new step was in second 91: one window later, not at the end of an hour.
    assert stopped[:3] == (691, "timeout", "nothing_new"), stopped
    assert stopped[3] == "The job was busy for 10 minutes without one new step result (this route's learned window)"
    assert watch.stop_said == "it was busy but did nothing new for 10 minutes (this route's learned window)"
    summary = watch.summary()
    assert (summary["window_s"], summary["window_basis"], summary["stop_said"]) == (600.0, "learned", watch.stop_said)
    assert summary["longest_no_new_s"] == 600.0 and watch.ceiling_extensions == 0


def test_the_same_steps_round_and_round_stop_one_window_after_the_last_new_one():
    clock = _Clock()
    watch = _watch(clock, basis="early")

    def circle(tick):  # three different reads round and round, each with the result it always has
        if tick % 5 == 0:
            _step(watch, f"read {(tick // 5) % 3}", (tick // 5) % 3)
    stopped = _run(watch, clock, 4000, circle)
    assert stopped[:3] == (611, "timeout", "nothing_new") and watch.new_steps == 3
    assert watch.stop_said == "it was busy but did nothing new for 10 minutes (this route's window from its first jobs)"


def test_outside_a_step_the_window_stops_a_job_too_and_the_ceiling_renews_for_one_that_makes_new_ground():
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    assert _run(watch, clock, 4000, _thinks(watch))[:3] == (600, "timeout", "nothing_new")
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    # Source327a (item 2): before, this job was stopped at (3600, "timeout", "job_ceiling") while working.
    assert _run(watch, clock, 4000, lambda tick: _step(watch, "edit", tick) if tick % 10 == 0 else None) is None
    assert watch.ceiling_extensions == 1


def test_the_window_in_force_stays_between_the_alive_limit_and_the_ceiling():
    clock = _Clock()
    assert _watch(clock, window=10.0).window_seconds == 300.0
    assert _watch(clock, window=10.0, no_progress_seconds=60.0).window_seconds == 60.0
    assert _watch(clock, window=99999.0).window_seconds == 3600.0
    assert _watch(clock, window=1200.0).window_seconds == 1200.0
    none = _watch(clock, window=None, basis="learned")  # no record to learn from: the ceiling, and it says so
    assert none.window_seconds == 3600.0 and none.summary()["window_basis"] == "start"
    stopped = _run(none, clock, 4000, _thinks(none))
    assert stopped[:3] == (3600, "timeout", "nothing_new")
    assert none.stop_said == ("it was busy but did nothing new for 60 minutes (the start value: this route has no "
                              "learned window yet)")
    assert set(WINDOW_WORDS) == {"start", "early", "learned"}


def test_the_watch_vouches_only_within_its_window():
    clock = _Clock()
    watch = _watch(clock)
    for _ in range(5):
        clock.now += 100
        watch.model_event()
    assert watch.vouched()  # 500 s without a new step, a 600 s window
    clock.now += 99
    watch.model_event()
    assert watch.vouched()
    clock.now += 1
    watch.model_event()
    assert not watch.vouched(), "alive, and a whole window with nothing new"
    _step(watch, "read a.py", "one")
    assert watch.vouched()


def test_the_clock_stands_still_while_a_step_is_open_and_its_process_works():
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    _step(watch, "read a.py", "one")
    watch.tool_started("t", "run the tests")
    processes.alive, processes.working = {40}, {40}
    # A 30-minute test run, three windows long: never stopped, and vouched for the whole time.
    assert _run(watch, clock, 1800, lambda tick: None if watch.vouched() else pytest.fail("not vouched")) is None
    assert watch.summary()["longest_no_new_s"] < 10
    processes.alive = processes.working = set()
    watch.tool_finished("t", step_key("run the tests"), step_key("3 failed"), "run the tests")
    assert watch.new_steps == 2
    # The same run again with the same result is no new ground, and its time did not count either: the window is
    # whole when it ends, and runs from there.
    watch.tool_started("u", "run the tests")
    processes.alive, processes.working = {41}, {41}
    assert _run(watch, clock, 1800) is None
    processes.alive = processes.working = set()
    watch.tool_finished("u", step_key("run the tests"), step_key("3 failed"), "run the tests")
    assert watch.new_steps == 2 and watch.vouched()
    stopped = _run(watch, clock, 700, _thinks(watch))
    # A sample is two seconds, so at most that much of each run counted before its clock stood still.
    assert stopped[1:3] == ("timeout", "nothing_new") and 597 <= stopped[0] <= 600, stopped


def test_an_open_step_whose_process_does_nothing_lets_the_clock_run():
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    watch.tool_started("t", "sleep 6000")
    processes.alive = {40}  # alive, and using neither CPU nor I/O
    stopped = _run(watch, clock, 4000, _thinks(watch))  # the model keeps the job alive
    assert stopped[1:3] == ("timeout", "nothing_new") and 600 <= stopped[0] <= 604, stopped


def test_a_working_process_with_no_step_open_does_not_hold_the_clock():
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    processes.alive, processes.working = {40}, {40}
    stopped = _run(watch, clock, 4000, _thinks(watch))
    assert stopped[:3] == (600, "timeout", "nothing_new"), stopped
    # Nor do processes that come and go while no step is open (each start and each end is a change the sample sees).
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)

    def come_and_go(tick):
        processes.alive = processes.working = {100 + tick // 3}
        _thinks(watch)(tick)
    stopped = _run(watch, clock, 4000, come_and_go)
    assert stopped[:3] == (600, "timeout", "nothing_new"), stopped


def test_a_process_left_behind_by_a_finished_step_does_not_hold_the_clock_under_a_later_step():
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    watch.tool_started("serve", "start the server")
    processes.alive, processes.working = {40}, {40}
    assert _run(watch, clock, 10) is None
    watch.tool_finished("serve", step_key("start the server"), step_key("started"), "start the server")
    finished_at = clock.now
    # The server runs on, and is seen alive with no step open (two samples, two seconds apart).
    assert _run(watch, clock, 5, _thinks(watch)) is None
    # A later step is open with no working process of its own: the clock runs.
    watch.tool_started("wait", "wait for it")
    stopped = _run(watch, clock, 4000, _thinks(watch))
    assert stopped[1:3] == ("timeout", "nothing_new") and 600 <= clock.now - finished_at <= 604, stopped
    # The same, but the later step has a working process of its own: that one holds the clock.
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    watch.tool_started("serve", "start the server")
    processes.alive, processes.working = {40}, {40}
    assert _run(watch, clock, 10) is None
    watch.tool_finished("serve", step_key("start the server"), step_key("started"), "start the server")
    assert _run(watch, clock, 5, _thinks(watch)) is None
    watch.tool_started("build", "build it")
    processes.alive, processes.working = {40, 41}, {40, 41}
    assert _run(watch, clock, 1500, _thinks(watch)) is None and watch.vouched()
    # When that step's process stops working, only the left-behind one is busy: the clock runs again.
    processes.working = {40}
    stopped = _run(watch, clock, 4000, _thinks(watch))
    assert stopped[1:3] == ("timeout", "nothing_new") and 585 <= stopped[0] <= 600, stopped


def test_a_command_seen_a_moment_before_its_step_s_start_line_is_read_is_that_step_s_own():
    """A job's lines are read in batches, so the processes can be looked at just before a step's start line is. One
    look with no step open must not mark that step's command as left behind: its long run would then be stopped."""
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    _step(watch, "read a.py", "one")
    processes.alive, processes.working = {41}, {41}
    assert _run(watch, clock, 1) is None  # one sample sees the command; its step is not open yet
    watch.tool_started("build", "build it")
    assert _run(watch, clock, 1800, lambda tick: None if watch.vouched() else pytest.fail("not vouched")) is None
    # And a step that finishes and the next that starts in one batch: the next step's command is its own.
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    watch.tool_started("a", "cat a.txt")
    processes.alive, processes.working = {41}, {41}  # the next step's command, already running
    watch.tool_finished("a", step_key("cat a.txt"), step_key("one"), "cat a.txt")
    watch.tool_started("t", "run the tests")
    assert _run(watch, clock, 1800, lambda tick: None if watch.vouched() else pytest.fail("not vouched")) is None
    # And a process seen while a step was open, then once more with none open, has had one look, not two.
    clock = _Clock()
    watch = _watch(clock)
    processes = _Processes(watch)
    watch.tool_started("a", "make")
    processes.alive, processes.working = {41}, {41}
    assert _run(watch, clock, 4) is None  # looked at twice while its step was open
    watch.tool_finished("a", step_key("make"), step_key("made"), "make")
    assert _run(watch, clock, 1) is None  # and once with no step open
    watch.tool_started("b", "make check")
    assert _run(watch, clock, 1800, lambda tick: None if watch.vouched() else pytest.fail("not vouched")) is None


def test_a_clock_that_has_stood_still_for_the_command_limit_stops_the_job_as_a_long_command():
    clock = _Clock()
    watch = _watch(clock, command_seconds=1200.0)
    processes = _Processes(watch)
    _step(watch, "read a.py", "one")
    watch.tool_started("t", "while true")
    processes.alive, processes.working = {40}, {40}
    stopped = _run(watch, clock, 4000)
    # The first sample saw the command working; from there the clock stood still for the whole limit.
    assert stopped == (1201, "timeout", "long_command",
                       "The job's commands worked for 20 minutes without one new step result")
    assert watch.stop_said == "its commands kept working for 20 minutes without one new result"
    assert JobLimits().command_seconds == 3600.0
    for wrong in (599.0, 4 * 3600 + 1.0):
        with pytest.raises(ValueError):
            JobLimits(command_seconds=wrong)
    # A job whose clock runs (it only thinks) is never stopped under this name, however long.
    clock = _Clock()
    thinker = _watch(clock, window=None, command_seconds=1200.0)
    assert _run(thinker, clock, 4000, _thinks(thinker))[:3] == (3600, "timeout", "nothing_new")


def test_a_step_whose_finish_line_never_came_ends_nothing_while_later_steps_make_new_ground():
    """The limit is measured on the clock, not on the oldest open step's age."""
    clock = _Clock()
    watch = _watch(clock, command_seconds=1200.0)
    _Processes(watch)  # the lost step's process is long gone: nothing works under it
    watch.tool_started("old", "a command whose finish line was lost")

    def healthy(tick):  # the job goes on: a quick step with a new result every minute
        if tick % 60 == 59:
            _step(watch, "read", f"page {tick}")
    assert _run(watch, clock, 3 * 1200 + 100, healthy) is None
    assert "old" in watch.open_tools and watch.vouched() and watch.new_steps == 61


def test_a_wrapper_step_open_around_working_inner_steps_ends_nothing_while_they_make_new_ground():
    """A nested agent's step stays open while its inner steps run commands. The clock stands still under them most
    of the time; each new result starts the standing time again, so it never adds up to the limit."""
    clock = _Clock()
    watch = _watch(clock, command_seconds=1200.0)
    processes = _Processes(watch)
    watch.tool_started("wrapper", "Agent")

    def inner(tick):  # each minute: a command that works for 50 seconds and returns something new
        if tick % 60 == 5:
            watch.tool_started(f"inner-{tick}", "pytest")
            processes.alive = processes.working = {100 + tick}
        if tick % 60 == 55:
            processes.alive = processes.working = set()
            watch.tool_finished(f"inner-{tick - 50}", step_key("pytest"), step_key(f"run {tick}"), "pytest")
    assert _run(watch, clock, 3 * 1200 + 100, inner) is None
    assert "wrapper" in watch.open_tools and watch.vouched() and watch.new_steps == 61
    # The clock did stand still: in all far longer than the limit, but never that long since the last new result.
    assert watch.longest_tool_run == 50 and watch.longest_no_new <= 14


def test_commands_that_take_turns_with_results_seen_before_are_stopped_though_none_is_open_for_the_limit():
    clock = _Clock()
    watch = _watch(clock, command_seconds=1200.0)
    processes = _Processes(watch)
    _step(watch, "make", "same")
    _step(watch, "make check", "same")  # both results are known from here on: nothing below is new ground
    state = {"open": None}

    def turns(tick):  # each command works for five minutes, then the other one starts
        name = ("make", "make check")[(tick // 300) % 2]
        if state["open"] != name:
            if state["open"] is not None:
                watch.tool_finished(state["open"], step_key(state["open"]), step_key("same"), state["open"])
            watch.tool_started(name, name)
            state["open"] = name
            processes.alive = processes.working = {100 + tick // 300}
    stopped = _run(watch, clock, 4000, turns)
    # The window's clock ran only for the moments between a start and the next sample: the window never stopped
    # this job. The standing clock did, at the limit.
    assert stopped[1:3] == ("timeout", "long_command") and 1200 <= stopped[0] <= 1212, stopped
    assert watch.new_steps == 2 and watch.longest_tool_run <= 300


def test_a_job_s_stretch_ends_when_its_process_ends_not_when_its_summary_is_read():
    clock = _Clock()
    watch = _watch(clock)
    clock.now += 200
    watch.model_event()
    _step(watch, "read a.py", "one")
    clock.now += 40
    assert watch.summary()["longest_no_new_s"] == 200.0, "the longest stretch, not only the one since the last new step"
    watch.job_ended()
    clock.now += 500  # taking its diff, writing its row
    assert watch.finished and not watch.vouched() and watch.summary()["longest_no_new_s"] == 200.0
    late = _watch(clock)
    _step(late, "read a.py", "one")
    clock.now += 40
    late.job_ended()
    clock.now += 500
    assert late.summary()["longest_no_new_s"] == 40.0


# --- The two clocks that ask the watch -----------------------------------------------------------------------------------

def test_a_vouched_job_with_a_short_window_still_moves_its_workflow_s_limit_by_the_hour():
    """A workflow's record takes 32 such moves at most. By a five-minute window they would cover 160 minutes; by
    the ceiling they cover 32 hours. The watch itself stops a job at its window, so the move need not shrink."""
    calls = []

    def write(seconds, from_end_ns):
        calls.append((seconds, from_end_ns))
        return True, from_end_ns + seconds * S
    base = time.time_ns() + (LEASE_CLOSE_SECONDS - 5) * S
    limit = _Cancellation(SimpleNamespace(cancellation_requested=lambda: False), None, base, extend=write)
    watch = _watch(_Clock())
    watch.model_event()
    limit.attach_watch(watch)
    assert watch.window_seconds == 600.0
    assert not limit.is_set() and calls == [(3600, base)] and limit.deadline_ns == base + 3600 * S


def test_a_step_s_own_deadline_does_not_end_a_job_its_watch_vouches_for_and_ends_one_it_does_not():
    clock, now, saved = _Clock(), [300 * S], []
    budget = _budget(now, 300 * S, persist=lambda count, at, deadline: saved.append((count, at, deadline)))
    watch = _watch(clock)
    watch.model_event()
    attach_watch(budget, watch)
    assert watch.vouched()
    assert not budget.is_set() and saved == [(1, 300 * S, 900 * S)] and budget.deadline_ns == 900 * S
    # At the next deadline the job has gone its whole window without new ground: the step ends as before.
    now[0] = 900 * S
    for _ in range(6):
        clock.now += 100
        watch.model_event()
    assert not watch.vouched()
    assert budget.is_set() and budget.reason == "deadline_exhausted"
    # A job that has ended is not vouched for either.
    now = [300 * S]
    budget = _budget(now, 300 * S, persist=lambda *row: None)
    watch = _watch(clock)
    watch.model_event()
    attach_watch(budget, watch)
    watch.job_ended()
    assert budget.is_set() and budget.reason == "deadline_exhausted"


# --- The words the lead reads, the run's row, the setting ----------------------------------------------------------------

def test_the_row_keeps_the_window_that_applied_and_the_lead_reads_the_stop_s_own_words(tmp_path):
    (tmp_path / "p").write_bytes(b"0123456789")
    said = "it was busy but did nothing new for 14 minutes (this route's learned window)"
    outcome = SimpleNamespace(watch={"window_s": 815.0, "window_basis": "learned", "stop_said": said})
    assert _window_of(outcome) == {"window_s": 815.0, "window_basis": "learned", "stop_said": said,
                                   "failure_kind": None, "http_status": None, "attempts": None, "attempt_seconds": None}  # failfact1: no connection failure
    quiet = SimpleNamespace(watch={"window_s": 3600.0, "window_basis": "start", "stop_said": None})
    assert _window_of(quiet) == {"window_s": 3600.0, "window_basis": "start", "failure_kind": None, "http_status": None, "attempts": None, "attempt_seconds": None}
    run = {"role": "worker", "provider": "grok", "operation": "edit", "code": "timeout", "stopped_by": "nothing_new",
           "patch": str(tmp_path / "p"), "patch_bytes": 10, "patch_files": 2, **_window_of(outcome)}
    line = stop_said(run)
    assert line["reason"] == said
    assert line["line"] == ("The worker job on grok for step edit stopped: " + said
                            + ". Kept: its changes so far are kept as a patch (2 files changed).")
    # A row from before this build, and reasons with fixed words, read as they did.
    assert stop_said({**run, "stop_said": None})["reason"] == "it was busy but did nothing new for a whole watch period"
    command = stop_said({**run, "stopped_by": "long_command",
                         "stop_said": "its commands kept working for 60 minutes without one new result"})
    assert command["reason"] == "its commands kept working for 60 minutes without one new result"
    assert stop_said({**run, "stopped_by": "long_command", "stop_said": None})["reason"] == (
        "its commands kept working, with no new result, for as long as commands may")
    assert stop_said({**run, "stopped_by": "learned_quiet", "stop_said": None})["reason"] == (
        "its model went quiet for longer than this route's learned limit")
    assert stop_said({**run, "stopped_by": "made_up_word", "stop_said": "anything"})["reason"] == "made_up_word"


WATCH = {"seconds": 700.0, "window_s": 600.0, "window_basis": "early",
         "stop_said": "it was busy but did nothing new for 10 minutes (this route's window from its first jobs)"}


@POSIX
def test_a_stopped_worker_s_row_carries_its_window_and_its_stop_is_said_in_the_watch_s_words(project_area, monkeypatch):
    inner = _fake_job(ok=False, code="timeout", stopped_by="nothing_new", edit="print('two')\n")

    def job(adapter, **values):
        outcome = inner(adapter, **values)
        outcome.watch = dict(WATCH)
        return outcome
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    with pytest.raises(cli_job_fabric.OwnToolsError):
        run()
    row, = _runs(project_area)
    assert (row["window_s"], row["window_basis"], row["stop_said"]) == (600.0, "early", WATCH["stop_said"])
    assert stop_said(row)["line"] == ("The worker job on codex for step edit stopped: " + WATCH["stop_said"]
                                      + ". Kept: its changes so far are kept as a patch (1 file changed).")


@POSIX
def test_a_finished_review_s_row_carries_the_window_that_applied(project_area, monkeypatch):
    def job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, reviewer, tmp_files, job_tools=None):
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        return SimpleNamespace(ok=False, code="job_looping", stopped_by="looping", cancel_reason=None, message=None,
                               provider="codex", final_text="", steps=[], copy_seconds=0.01, context={},
                               watch={"seconds": 9.0, "window_s": 3600.0, "window_basis": "start", "stop_said": None},
                               records=str(records), diff={"skipped": "reviewer: the copy was read-only"})
    with pytest.raises(cli_job_fabric.OwnToolsError):
        _review(project_area, monkeypatch, job)
    row, = _runs(project_area, "review1")
    assert (row["window_s"], row["window_basis"]) == (3600.0, "start") and "stop_said" not in row
    assert stop_said(row)["reason"] == "it repeated the same step with the same result"


def test_how_long_commands_may_work_without_new_ground_is_a_setting_with_an_hour_as_its_start_value(monkeypatch):
    from agent_rocko.harness_settings import defaults, normalize_settings
    cli = SimpleNamespace(adapter=SimpleNamespace(provider_name="grok"))
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda cli: {})
    assert _job_settings(cli).limits == JobLimits() and JobLimits().command_seconds == 3600.0
    saved = normalize_settings({**defaults(), "cli_job_command_minutes": 90})
    assert saved["cli_job_command_minutes"] == 90
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda cli: saved)
    limits = _job_settings(cli).limits
    assert limits.command_seconds == 5400.0 and limits.ceiling_seconds == 3600.0 and limits.no_progress_seconds == 300.0
    assert "cli_job_command_minutes" not in normalize_settings(defaults())
    for wrong in (9, 241, 60.0, "60", True):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), "cli_job_command_minutes": wrong})
