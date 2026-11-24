"""Source327a (baby step 5), items 3 and 4.

Item 3: the job watch reads each of the job's processes from /proc. A reading it could not take counted as "the
process did not work", so the window's clock ran, and the no-progress limit counted, under a command that was
working. A reading that cannot be taken is "not known": never "idle".
Item 4: the job's rolling output capture let a line go only after it was delivered, so a slow delivery let it grow
without a bound.

The watch runs on its real process-reading code against a folder laid out like /proc (the test writes it); the
capture is the real one, fed from a pipe-like stream.
"""
from __future__ import annotations

import io
import json
import os
import shutil

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_watch import JobLimits, JobStopped, JobWatch
from agent_rocko.native_cli_provider import _PipeCapture
from .test_job_window import _Clock

ROOT, TOOL = 100, 200


class _Proc:
    """A folder laid out like /proc for a job whose root process has one tool process."""

    def __init__(self, folder):
        self.folder, self.ticks = folder, 0
        self._write(ROOT, children=str(TOOL))
        self._write(TOOL, children="")
        self.works()

    def _write(self, pid, children):
        base = self.folder / str(pid)
        (base / "task" / str(pid)).mkdir(parents=True)
        (base / "task" / str(pid) / "children").write_text(children)
        (base / "status").write_text(f"Name:\tx\nNSpid:\t{pid}\t{pid - 50}\n")
        (base / "cmdline").write_bytes(b"sleep\x00600")
        os.symlink("/usr/bin/sleep", base / "exe")
        (base / "io").write_text("rchar: 0\nwchar: 0\n")

    def works(self):
        """The tool process used CPU since the last look."""
        self.ticks += 1
        (self.folder / str(TOOL) / "stat").write_text(
            f"{TOOL} (sleep) S 1 1 1 0 -1 0 0 0 0 0 {self.ticks} 0 0 0 20 0 1 0 1 1 1")

    def unreadable(self):
        """The tool process is there, and its I/O reading cannot be taken (not a file any more)."""
        os.unlink(self.folder / str(TOOL) / "io")
        (self.folder / str(TOOL) / "io").mkdir()

    def readable(self):
        os.rmdir(self.folder / str(TOOL) / "io")
        (self.folder / str(TOOL) / "io").write_text("rchar: 0\nwchar: 0\n")

    def gone(self):
        shutil.rmtree(self.folder / str(TOOL))


def _job(tmp_path, **limits):
    clock = _Clock()
    watch = JobWatch(limits=JobLimits(**limits), clock=clock, proc_root=str(tmp_path), window=600.0,
                     window_basis="learned")
    watch.hard_end = lambda: 10 ** 30
    watch.root_pid = ROOT
    proc = _Proc(tmp_path)
    watch.tool_started("k", "a long build")  # One step is open for the whole test: a command at work.
    return watch, clock, proc


def _run(watch, clock, proc, seconds, works=True):
    for tick in range(seconds):
        clock.now += 1.0
        if works and os.path.isdir(proc.folder / str(TOOL)):
            proc.works()
        try:
            watch.check()
        except JobStopped as stopped:
            return tick + 1, stopped.code, stopped.watch_reason
    return None


def test_the_fake_proc_folder_reads_as_one_working_tool_process(tmp_path):
    watch, clock, proc = _job(tmp_path)
    assert _run(watch, clock, proc, 700) is None, "a working command holds the window's clock and is progress"
    assert watch._tool_pids == {TOOL} and watch.summary().get("unread_samples", 0) == 0


def test_a_working_command_whose_readings_cannot_be_taken_is_not_stopped_as_idle(tmp_path):
    watch, clock, proc = _job(tmp_path)
    assert _run(watch, clock, proc, 10) is None
    proc.unreadable()
    stopped = _run(watch, clock, proc, 700)
    # Before Source327a: (300, "timeout", "no_progress"): the unread process counted as one that did nothing.
    assert stopped is None, stopped
    summary = watch.summary()
    assert summary["unread_samples"] >= 300, "the job's record says its readings were incomplete"
    assert watch.vouched(), "and a clock that asks is told the job is alive"


def test_readings_that_cannot_be_taken_are_bounded_by_the_limit_for_working_commands(tmp_path):
    """Not known is not "working for ever": the standing clock has the bound every standing clock has."""
    watch, clock, proc = _job(tmp_path, command_seconds=900.0)
    proc.unreadable()
    stopped = _run(watch, clock, proc, 1200)
    assert stopped is not None and stopped[1:] == ("timeout", "long_command") and 890 <= stopped[0] <= 910, stopped


def test_a_process_that_is_gone_is_known_and_counts_as_before(tmp_path):
    watch, clock, proc = _job(tmp_path)
    assert _run(watch, clock, proc, 10) is None
    proc.gone()
    stopped = _run(watch, clock, proc, 700)
    assert stopped is not None and stopped[1:] == ("timeout", "no_progress"), stopped
    assert watch.summary().get("unread_samples", 0) == 0, "gone is a reading, not a missing one"


def test_readings_that_come_back_count_again(tmp_path):
    """Each sample is judged by itself: once the readings can be taken again, an idle process is idle."""
    watch, clock, proc = _job(tmp_path)
    proc.unreadable()
    assert _run(watch, clock, proc, 20) is None
    proc.readable()
    unread = watch.unread_samples
    stopped = _run(watch, clock, proc, 700, works=False)
    assert stopped is not None and stopped[1:] == ("timeout", "no_progress") and stopped[0] <= 305, stopped
    assert watch.unread_samples == unread > 0


def test_with_no_step_open_unread_readings_do_not_hold_the_window_s_clock(tmp_path):
    """The window's clock stands still only under an open step. A job between steps whose readings cannot be taken
    still has to make new ground within its window."""
    watch, clock, proc = _job(tmp_path)
    watch.tool_finished("k", "a", "b", "a long build")
    proc.unreadable()
    stopped = _run(watch, clock, proc, 700)
    assert stopped is not None and stopped[1:] == ("timeout", "nothing_new") and stopped[0] <= 601, stopped


# --- Item 4 ---------------------------------------------------------------------------------------------------------------

def _line(n):
    return json.dumps({"n": n, "pad": "x" * 80}).encode() + b"\n"


def test_undelivered_output_is_bounded_and_what_was_dropped_is_counted():
    capture = _PipeCapture(1000, lines=True, rolling=True)
    capture.read(io.BytesIO(b"".join(_line(n) for n in range(500))))  # Nothing was delivered meanwhile.
    # Before Source327a: all 500 lines (about 48,000 bytes) were held: a line left only after it was delivered.
    assert len(capture.buffer) <= 2 * 1000 and len(capture.lines) < 500
    dropped = 500 - len(capture.lines)
    assert capture.undelivered_dropped == dropped
    pending = capture.take_new()
    first = json.loads(pending[0][0])
    assert first == {"type": "ar.line_dropped", "count": dropped}, "one line to the owner says how many"
    assert [json.loads(raw)["n"] for raw, _ in pending[1:]] == list(range(dropped, 500)), "the newest, in order"
    assert capture.take_new() == []
    assert len(capture.lines) - (capture.delivered - capture.lines_released) == 0, "nothing is left unread"


def test_delivery_that_keeps_up_drops_nothing_and_gets_every_line_once():
    capture, got = _PipeCapture(1000, lines=True, rolling=True), []

    class _Stream:
        def __init__(self):
            self.n = 0

        def readline(self, *limit):
            got.extend(json.loads(raw)["n"] for raw, _ in capture.take_new())  # The owner keeps up.
            self.n += 1
            return _line(self.n - 1) if self.n <= 500 else b""

        def close(self):
            pass
    capture.read(_Stream())
    got.extend(json.loads(raw)["n"] for raw, _ in capture.take_new())
    assert got == list(range(500)) and capture.undelivered_dropped == 0 and len(capture.buffer) <= 1000 + 200


def test_the_line_that_says_lines_were_dropped_is_an_event_for_the_job_s_watch():
    watch = JobWatch(proc_root="/nonexistent")
    before = watch.events
    cli_job_runner.codex_line({"type": "ar.line_dropped", "count": 7}, watch, cli_job_runner._Steps())
    assert watch.events == before + 1 and watch.pending is None
