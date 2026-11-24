"""rowfix1: the run rows AR writes say whether the job had AR's tools. gpufix1 set "ar_tools" on the run's record but
the rows never carried it, and its test read the record, not the row. These read what _run_row hands AR's operation
log (model_call_watch.record_step), for the start and the end row, through the real state changes."""
import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import model_call_watch


@pytest.fixture
def rows(monkeypatch):
    written = []
    monkeypatch.setattr(model_call_watch, "record_step",
                        lambda event_type, message, _a, details, outcome, **more: written.append(
                            (event_type, dict(details))))
    return written


def _start_and_end(run, rows):
    fab._run_row("cli_job.run.started", "started", dict(run), "started")
    run.update({**fab._tools_end(run), "ok": True})
    fab._run_row("cli_job.run.ended", "ended", dict(run), "completed")
    (started, first), (ended, last) = rows
    assert (started, ended) == ("cli_job.run.started", "cli_job.run.ended")
    return first["ar_tools"], last["ar_tools"]


class _Server:
    def __init__(self, fails=False):
        self.fails = fails

    def start(self):
        if self.fails:
            raise OSError("socket refused")

    def stop(self, *args, **kwargs):
        pass


def test_given_is_on_the_end_row_and_offered_on_the_start_row(rows):
    run = {"run": 1, "provider": "codex", "ar_tools": "offered"}
    fab._tools_watched(lambda *args: _Server(), run)("/s", "/c", 1.0).start()
    assert run["ar_tools"] == "given"
    rows.clear()
    fab._run_row("cli_job.run.started", "started", {**run, "ar_tools": "offered"}, "started")
    fab._run_row("cli_job.run.ended", "ended", {**run, **fab._tools_end(run)}, "completed")
    assert [details["ar_tools"] for _, details in rows] == ["offered", "given"]


def test_start_failed_is_on_the_end_row(rows):
    run = {"run": 1, "provider": "codex", "ar_tools": "offered"}
    with pytest.raises(OSError):
        fab._tools_watched(lambda *args: _Server(fails=True), run)("/s", "/c", 1.0).start()
    fab._run_row("cli_job.run.ended", "ended", dict(run), "failed")
    assert rows[-1][1]["ar_tools"] == "start_failed"


def test_not_started_is_on_the_end_row_when_no_server_was_made(rows):
    assert _start_and_end({"run": 1, "provider": "codex", "ar_tools": "offered"}, rows) == ("offered", "not_started")


@pytest.mark.parametrize("failed", ["no_step_context", "provider", "no_python", "no_hooks:application_services"])
def test_a_failed_check_is_on_both_rows(rows, failed):
    assert _start_and_end({"run": 1, "provider": "grok", "ar_tools": failed}, rows) == (failed, failed)
