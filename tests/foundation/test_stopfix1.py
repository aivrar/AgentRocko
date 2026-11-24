"""stopfix1 (road line 4, try 59): a run that has ended never goes on to compile, mark or submit an image (a ComfyUI
start that comes back after the run's stop or time leaves the instance up for the workflow's next run and submits
nothing); a refused image's row names which comfy.conflict it was, by a fixed token.

The image call runs through a real child process (the real bridge on the real socket); the services are 4a's and
imgfix2's stand-ins (no ComfyUI, no GPU)."""
from __future__ import annotations

import time

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import job_tool_server as tools
from agent_rocko.job_tool_server import IMAGE_PENDING, JobToolServer

from .test_imgfix2_worker_comfy_start import WORKFLOW, StartService, _authorize, _owned, fabric  # noqa: F401
from .test_job_tools_4a import PNG, Refusal, Service, _client, _image


def _server(tmp_path, service, authorize, rows, *, starter=None, seconds=120.0):
    copy, run, records = tmp_path / "copy", tmp_path / "run", tmp_path / "records"
    for folder in (copy, run, records):
        folder.mkdir(exist_ok=True)
    start, claim = starter if starter is not None else (None, None)
    return JobToolServer(run / "tools.sock", capsule_id="job-capsule-1", copy=copy,
                         deadline=time.monotonic() + seconds, service=service, authorize=authorize,
                         record=lambda kind, row: rows.append((kind, dict(row))), pending=records / IMAGE_PENDING,
                         start_comfy=start, claim_comfy=claim)


def _call(server):
    client = _client(server)
    try:
        return _image(client)
    finally:
        client.close()


def _image_row(rows):
    row, = [row for kind, row in rows if kind == tools.ROW]
    return row


def _nothing_made(tmp_path, service, asked):
    assert ("comfy.workflows", "submit") not in service.calls and ("comfy.workflows", "submit") not in asked, (
        "nothing submitted or authorized")
    assert not (tmp_path / "records" / IMAGE_PENDING).exists(), "no pending mark"
    assert not (tmp_path / "copy" / "images").exists()


def test_a_start_that_comes_back_after_the_run_was_stopped_submits_nothing_and_leaves_the_instance(tmp_path, fabric):
    asked, rows, holder = [], [], {}
    # The start's reply comes after the run's stop() began (its first step: the flag), as in try 59.
    service = StartService(delay=0.2, during=lambda: holder["server"]._stopping.set())
    authorize = _authorize(asked)
    with _server(tmp_path, service, authorize, rows,
                 starter=fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service)) as server:
        holder["server"] = server
        error, words = _call(server)
    assert error and words == tools.STOPPED
    assert ("comfy.workflows", "compile") not in service.calls, "no compile for an ended run"
    _nothing_made(tmp_path, service, asked)
    row = _image_row(rows)
    assert row["outcome"] == "stopped" and row["comfy_start"] == "started" and row.get("cancel_sent") is None
    assert [item["instance_id"] for item in _owned(fabric)] == [service.started[0]["configuration"]["instance_id"]], (
        "the instance stays the workflow's, for its next run")


def test_a_start_that_comes_back_after_the_runs_time_submits_nothing(tmp_path, fabric):
    asked, rows = [], []
    service = StartService(delay=3.0)  # Longer than the job's whole time: the reply comes after its deadline.
    authorize = _authorize(asked)
    with _server(tmp_path, service, authorize, rows, seconds=2.0,
                 starter=fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service)) as server:
        error, words = _call(server)
    assert error and words == tools.TIME_UP
    assert ("comfy.workflows", "compile") not in service.calls
    _nothing_made(tmp_path, service, asked)
    assert _image_row(rows)["outcome"] == "time_up"


class _StopDuring(Service):
    """4a's service; the run is stopped while its compile is under way."""

    def __init__(self, server_of, **options):
        super().__init__(**options)
        self.server_of = server_of

    def __call__(self, principal, capability, payload, timeout):
        if capability == "comfy.workflows" and payload.get("action") == "compile":
            self.server_of()._stopping.set()
        return super().__call__(principal, capability, payload, timeout)


def test_a_stop_during_the_compile_asks_no_grant_and_submits_nothing(tmp_path):
    asked, rows, holder = [], [], {}
    service = _StopDuring(lambda: holder["server"])
    with _server(tmp_path, service, _authorize(asked), rows) as server:
        holder["server"] = server
        error, words = _call(server)
    assert error and words == tools.STOPPED and asked == []
    _nothing_made(tmp_path, service, asked)


def test_a_stop_during_the_grant_check_marks_and_submits_nothing(tmp_path):
    asked, rows, holder = [], [], {}
    service = Service()

    def authorize(capability, action, operation, payload):
        asked.append((capability, action))
        holder["server"]._stopping.set()  # The check can take seconds (its lease); the run ends meanwhile.
        return True
    with _server(tmp_path, service, authorize, rows) as server:
        holder["server"] = server
        error, words = _call(server)
    assert error and words == tools.STOPPED
    assert ("comfy.workflows", "submit") not in service.calls and not (tmp_path / "records" / IMAGE_PENDING).exists()
    assert _image_row(rows).get("cancel_sent") is None, "nothing submitted, so nothing to cancel"


def test_a_normal_call_is_unchanged(tmp_path):
    asked, rows, service = [], [], Service()
    with _server(tmp_path, service, _authorize(asked), rows) as server:
        error, words = _call(server)
    assert not error and words.startswith("Saved a PNG image")
    assert (tmp_path / "copy" / "images" / "hero.png").read_bytes() == PNG
    assert asked == [("comfy.workflows", "submit")] and len(service.submitted) == 1
    row = _image_row(rows)
    assert row["outcome"] == "made" and "conflict" not in row
    assert not (tmp_path / "records" / IMAGE_PENDING).exists()


@pytest.mark.parametrize(("message", "kind"), [
    ("Comfy is waiting for system resources: model load held by comfy:abc", "model_load_busy"),
    ("unresolved worker-generation reference limit reached. Collect completed Comfy outputs", "generation_limit"),
    ("ComfyUI instance is not ready", "instance_not_ready"),
    ("instance_id is required unless exactly one ComfyUI instance is ready", "instance_not_ready"),
    ("Placement blocked: GPU 0 is reserved", "placement_blocked"),
    ("Comfy placement authority is unavailable", "placement_blocked"),
    ("Comfy workflow has live capability blockers", "placement_blocked"),
    ("Comfy workflow resource admission failed: GPU 0 holds a loaded model", "admission_refused"),
    ("Something new the runtime says", "other"),
])
def test_a_refused_images_row_names_which_conflict_it_was_by_a_fixed_token(tmp_path, message, kind):
    asked, rows = [], []
    service = Service(submit_error=Refusal("comfy.conflict", message))
    with _server(tmp_path, service, _authorize(asked), rows) as server:
        error, _words = _call(server)
    row = _image_row(rows)
    assert error and row["code"] == "comfy.conflict" and row["conflict"] == kind
    assert message not in repr(row), "no text of the service in the row"


def test_another_code_has_no_conflict_token(tmp_path):
    rows = []
    service = Service(submit_error=Refusal("comfy.upstream_failed", "ComfyUI said 500"))
    with _server(tmp_path, service, _authorize([]), rows) as server:
        _call(server)
    assert "conflict" not in _image_row(rows)
