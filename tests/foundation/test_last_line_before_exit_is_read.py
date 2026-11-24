"""Source326a (baby step 5): the lines a CLI printed as it exited with an error are read before its job gets a code.

AR's process loop stops at once when the CLI exits with an error; its pipe readers may hand over the last lines
after the loop's last look. Before, those lines were kept in the job's output but never read: a CLI that printed
"rate limit" and exited ended as cli_exit_error, a process that just died (and, since Source325a, got a retry on
the same route it did not need).

The "real_child" tests run AR's real worker step and job runner with a stand-in CLI as a real child in the real
sandbox. The order is forced, not left to chance: AR's own stdout reader is held for half a second on the one line
under test (a wait in the reader's own thread, the very thing the race is), so the process loop has seen the exit
and taken its last look before the reader hands the line over. Login files are stand-in files only.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import native_cli_provider
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, _fresh_lock_proof, _real, _runs, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX

EXITING = CLI + r'''
if scenario == "limit_then_exit":   # Names its failure in its last line and exits with an error at once.
    out(type="error", code="rate_limit_exceeded", message="slow down")
    sys.exit(1)
if scenario == "words_then_exit":   # One step, a pause, then says something, exits with an error, names nothing.
    step(0)
    time.sleep(1.0)
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "last words"}})
    sys.exit(3)
if scenario == "marker_limit_marker":  # F1: an over-long line, then (late) its failure line and another over-long one.
    print("x" * (1024 * 1024 + 10), flush=True)
    time.sleep(1.0)
    out(type="error", code="rate_limit_exceeded", message="slow down")
    print("y" * (1024 * 1024 + 10), flush=True)
    sys.exit(1)
if scenario in ("bad_event_then_done", "bad_event_then_exit"):  # F2: an event its parser cannot take.
    step(0)
    time.sleep(1.0)
    print('{{"type":"usage","usage":{{"input_tokens":1e309}}}}', flush=True)
    if scenario == "bad_event_then_exit":
        sys.exit(3)
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done after the bad event"}})
    sys.exit(0)
if scenario == "limit_then_done":   # The same last line, but the process ends well.
    out(type="error", code="rate_limit_exceeded", message="slow down")
    sys.exit(0)
'''


@pytest.fixture
def exiting(stand_in):
    stand_in.fake.write_text(EXITING.format(python=sys.executable))
    return stand_in


class _SlowPipe:
    """AR's reader's pipe, with one line handed to the reader late. While that line is held, everything the CLI
    prints after it is taken off the pipe (so the CLI is never blocked writing, and can exit) and handed on, in
    order, after the wait."""

    def __init__(self, pipe, word, seconds, held):
        self.pipe, self.word, self.seconds, self.held, self.later = pipe, word, seconds, held, []

    def readline(self, *limit):
        if self.later:
            return self.later.pop(0)
        chunk = self.pipe.readline(*limit)
        if self.word in chunk and not self.held:
            self.held.append(chunk)
            while True:
                more = self.pipe.readline(*limit)
                self.later.append(more)
                if not more:
                    break
            time.sleep(self.seconds)
        return chunk

    def __getattr__(self, name):
        return getattr(self.pipe, name)


def _hold_reader(monkeypatch, word, seconds=0.5):
    """AR's stdout reader gets a line holding `word` late (the wait is in the reader's own thread, outside the
    capture's lock, so the process loop is not held). Returns the lines that were held."""
    held, read = [], native_cli_provider._PipeCapture.read
    monkeypatch.setattr(native_cli_provider._PipeCapture, "read",
                        lambda self, pipe: read(self, _SlowPipe(pipe, word, seconds, held)))
    return held


@SANDBOX
@pytest.mark.parametrize("late", [True, False], ids=["read_after_the_loop_s_last_look", "read_in_time"])
def test_real_child_a_failure_named_in_the_last_line_before_an_error_exit_keeps_its_name(exiting, monkeypatch, late):
    held = _hold_reader(monkeypatch, b"rate_limit_exceeded") if late else None
    run, _ = _real(exiting, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="limit_then_exit")
    row, = _runs(exiting.root)
    seen = (stopped.value.code, row["code"], row["stopped_by"])
    # Before Source326a, with the line read late: ("cli_exit_error", "cli_exit_error", None).
    assert seen == ("provider_rate_limited", "provider_rate_limited", "rate_limited"), seen
    assert stopped.value.watch_reason == "rate_limited" and (held is None or len(held) == 1)
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert job["ok"] is False
    if late:  # (Read in time, the watch ends the process itself before its own exit is seen.)
        assert job["returncode"] == 1, "the process's own end stays in the record"
    assert row["patch_files"] == 1 and row["ended"] is True, "its work is kept as before"


@SANDBOX
def test_real_child_late_lines_count_for_the_job_s_record_and_an_unnamed_exit_stays_unnamed(exiting, monkeypatch):
    held = _hold_reader(monkeypatch, b"last words")
    run, _ = _real(exiting, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="words_then_exit")
    row, = _runs(exiting.root)
    assert (stopped.value.code, row["code"], row["stopped_by"]) == ("cli_exit_error", "cli_exit_error", None)
    assert len(held) == 1 and "last words" in row["handoff"], "the late line reached the job's final text"
    steps = json.loads((Path(row["records"]) / "job.json").read_text())["steps"]
    assert [step["label"] for step in steps] == ["probe 0"], "a line read in time is not read a second time"


@SANDBOX
def test_real_child_a_process_that_ends_well_is_read_as_before(exiting, monkeypatch):
    """A zero exit was always waited for: its last line was read by the loop, and the watch stopped the job."""
    _hold_reader(monkeypatch, b"rate_limit_exceeded")
    run, _ = _real(exiting, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="limit_then_done")
    row, = _runs(exiting.root)
    assert (stopped.value.code, row["stopped_by"]) == ("provider_rate_limited", "rate_limited")


@SANDBOX
def test_real_child_f1_a_failure_named_between_two_dropped_long_lines_is_read(exiting, monkeypatch):
    """Every over-long line leaves the same marker object in the capture. The last line handed over in time is the
    first marker; the failure line and the second marker come late. Told apart by identity, the second marker was
    taken for the last line read and the failure line between them was skipped."""
    held = _hold_reader(monkeypatch, b"rate_limit_exceeded")
    run, _ = _real(exiting, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="marker_limit_marker")
    row, = _runs(exiting.root)
    seen = (stopped.value.code, row["code"], row["stopped_by"])
    assert len(held) == 1 and seen == ("provider_rate_limited", "provider_rate_limited", "rate_limited"), seen
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert job["returncode"] == 1 and job["watch"]["events"] == 3, "the start line and both markers (a failure line is no event)"


def _usage_lines_to_grok_s_parser(monkeypatch):
    """The stand-in CLI speaks Codex's lines. Its "usage" line goes to Grok's real parser, where one model call's
    usage is counted (a number too large to count raises there); every other line to Codex's, as always."""
    codex = cli_job_runner.PARSERS["codex"]
    monkeypatch.setitem(cli_job_runner.PARSERS, "codex", lambda document, watch, steps: (
        cli_job_runner.grok_line if document.get("type") == "usage" else codex)(document, watch, steps))


def test_f2_the_event_under_test_is_one_its_parser_raises_on():
    from agent_rocko.cli_job_watch import JobWatch
    with pytest.raises(OverflowError):
        cli_job_runner.grok_line(json.loads('{"type":"usage","usage":{"input_tokens":1e309}}'), JobWatch(),
                                 cli_job_runner._Steps())


@SANDBOX
def test_real_child_f2_an_event_its_parser_cannot_take_is_counted_and_the_job_goes_on(exiting, monkeypatch):
    _usage_lines_to_grok_s_parser(monkeypatch)
    run, _ = _real(exiting, monkeypatch)
    result = run(prompt="bad_event_then_done")  # Before: the parser's OverflowError ended the job.
    row, = _runs(exiting.root)
    assert row["ok"] is True and row["code"] is None and "done after the bad event" in result.content
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert [step["label"] for step in job["steps"]] == ["probe 0"] and job["watch"]["events"] == 5


@SANDBOX
def test_real_child_f2_the_same_event_read_late_at_an_error_exit_does_not_change_the_job_s_end(exiting, monkeypatch):
    _usage_lines_to_grok_s_parser(monkeypatch)
    held = _hold_reader(monkeypatch, b"1e309")
    run, _ = _real(exiting, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="bad_event_then_exit")
    row, = _runs(exiting.root)
    assert len(held) == 1
    assert (stopped.value.code, row["code"], row["stopped_by"]) == ("cli_exit_error", "cli_exit_error", None)
    assert row["patch_files"] == 1 and row["ended"] is True
