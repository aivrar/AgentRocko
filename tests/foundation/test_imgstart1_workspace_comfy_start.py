"""imgstart1: the workspace image tool starts ComfyUI by the job tool's own shared start.

- The step's workflow reaches a mediated tool's service handler: orchestrator_fabric's step wrapper sets
  cli_job_fabric.STEP_WORKFLOW, and every hop to the handler runs on the step's own thread (a real task workflow,
  read from inside the workspace file service).
- workspace_image_hooks offers comfy_starter for that workflow, and none outside one (NOT_RUNNING as before).
- workspace_image starts a ComfyUI that is not running through the shared ready_instance: one start, the job's own
  Full auto check, the comfy_start rows, and the instance named in the workflow's record (so its end stops it).
- The job tool's _ready_instance is the same shared function.
"""
import time
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import job_tool_server as jobs
from agent_rocko import workspace_file_edits

from .test_imgfix2_worker_comfy_start import WORKFLOW, StartService, _authorize, _owned, fabric  # noqa: F401
from .test_imgtool1_workspace_image import _context
from .test_job_tools_4a import PLAN, PNG


def test_a_real_task_step_s_tool_handler_sees_its_workflow_and_nothing_outside_the_step(tmp_path, monkeypatch):
    from .test_task_workspace_authorization import _clear, run, setup_task
    seen = []
    for name in ("read_file", "write_file"):
        real = getattr(workspace_file_edits, name)

        def recording(*args, _real=real, **kwargs):
            import inspect  # Which reads are a model's mediated tool call, and which the host's own check.
            frames = inspect.stack()
            tool = any(frame.filename.endswith("mediated_tool_execution.py") for frame in frames)
            host = any(frame.function == "_assess" and frame.filename.endswith("orchestration_workflow.py")
                       for frame in frames)
            seen.append((fab.STEP_WORKFLOW.get(), kwargs.get("principal_id"), tool, host))
            return _real(*args, **kwargs)
        monkeypatch.setattr(workspace_file_edits, name, recording)
    env = setup_task(tmp_path, monkeypatch)
    result = run(env)
    assert result["status"] == "accepted", result
    tools = [(flow, who) for flow, who, tool, _ in seen if tool]  # A model's own mediated tool call.
    assert {who for _, who in tools} == {"capsule/worker", "capsule/reviewer"}
    assert {flow for flow, _ in tools} == {"workspace-task"}
    # The host's own check after the round (orchestration_workflow._assess) runs outside every step: no workflow.
    assert {flow for flow, _, _, host in seen if host} == {None}
    assert fab.STEP_WORKFLOW.get() is None, "reset when the step attempt ends"
    _clear(env.broker)


def test_a_reused_supervisor_thread_sees_no_old_workflow_after_a_step(tmp_path, monkeypatch):
    """The supervisor's pool reuses its threads: what a step attempt leaves on its thread is read after it ends."""
    from concurrent.futures import ThreadPoolExecutor

    from agent_rocko import recursive_operation_supervisor as supervisor

    from .test_task_workspace_authorization import _clear, run, setup_task
    left = []

    class Pool(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            def watched(*a, **k):
                try:
                    return fn(*a, **k)
                finally:
                    left.append(fab.STEP_WORKFLOW.get())  # On the pool thread, after the work item.
            return super().submit(watched, *args, **kwargs)
    monkeypatch.setattr(supervisor, "ThreadPoolExecutor", Pool)
    env = setup_task(tmp_path, monkeypatch)
    assert run(env)["status"] == "accepted"
    assert left and set(left) == {None}
    _clear(env.broker)


def _fabric(tmp_path, made):
    workloads = (SimpleNamespace(workload_id="edit", attempt=3, lease_id="lease-1", fencing_token=7),)
    return SimpleNamespace(
        task_execution_authority=SimpleNamespace(authorize=lambda invocation: made.append(invocation) or object()),
        _application_services=SimpleNamespace(), state_root=str(tmp_path / "state"),
        _operation_authority=lambda operation_id: SimpleNamespace(snapshot=lambda: SimpleNamespace(
            workloads=workloads)),
        workspace_experiments=SimpleNamespace(database_path=tmp_path / "db" / "workspace.sqlite3"))


def test_the_hooks_offer_the_job_tool_s_start_only_inside_a_workflow(tmp_path):
    hooks = fab.workspace_image_hooks(_fabric(tmp_path, []), _context(), "exp-1")
    assert hooks[5] is None  # No workflow: no start, so a ComfyUI that is not running is NOT_RUNNING as before.
    token = fab.STEP_WORKFLOW.set(WORKFLOW)
    try:
        start, claim = fab.workspace_image_hooks(_fabric(tmp_path, []), _context(), "exp-1")[5]
    finally:
        fab.STEP_WORKFLOW.reset(token)
    assert callable(start) and callable(claim)


def _make(service, starter, row, cancelled=lambda: False):
    start, claim = starter if starter is not None else (None, None)
    return jobs.workspace_image(jobs.ComfyJobImages(service, "capsule/w1"), PLAN, ".png", time.monotonic() + 120,
                                clock=time.monotonic, cancelled=cancelled, authorize=lambda *args: True,
                                mark=lambda operation: None, unmark=lambda: None, start_comfy=start,
                                claim_comfy=claim, row=row)


def test_a_comfyui_that_is_not_running_is_started_by_the_shared_start_and_owned_by_the_workflow(fabric):
    service, asked, row = StartService(), [], {}
    starter = fab.comfy_starter(fabric, "w1", WORKFLOW, _authorize(asked), service)
    assert _make(service, starter, row) == PNG
    assert len(service.started) == 1 and asked == [("comfy.manage", "start")]  # The job's own Full auto check.
    assert row["comfy_start"] == "started"
    assert [item["instance_id"] for item in _owned(fabric)] == [service.started[0]["configuration"]["instance_id"]]
    starts = [entry for kind, entry in fabric.rows if kind == fab.COMFY_START_ROW]
    assert [entry["outcome"] for entry in starts] == ["ready"]


def test_without_a_start_it_is_not_running_as_before(fabric):
    service = StartService()
    with pytest.raises(jobs.ImageRefused) as refused:
        _make(service, None, {})
    assert refused.value.words == jobs.NOT_RUNNING and service.started == []


def test_without_full_auto_the_start_is_refused_in_the_job_tool_s_words(fabric):
    service, row = StartService(), {}
    starter = fab.comfy_starter(fabric, "w1", WORKFLOW, _authorize([], full_auto=False), service)
    with pytest.raises(jobs.ImageRefused) as refused:
        _make(service, starter, row)
    assert refused.value.words == jobs.NEEDS_FULL_AUTO and service.started == []
    assert row["comfy_start"] == "not_started"


def test_a_stop_while_the_start_waits_is_seen_through_the_call_s_own_stop(fabric):
    stop = []
    service = StartService(during=lambda: stop.append(1),
                           start_error=fab.JobServiceRefused("comfy.conflict", "stopped meanwhile"))
    with pytest.raises(jobs.ImageRefused):
        _make(service, fab.comfy_starter(fabric, "w1", WORKFLOW, _authorize([]), service), {},
              cancelled=lambda: bool(stop))
    event = jobs.CancelledEvent(lambda: bool(stop))
    assert event.is_set() and event.wait(5.0) is True


def test_the_job_tool_s_ready_instance_is_the_shared_one(monkeypatch):
    called = []
    monkeypatch.setattr(jobs, "ready_instance", lambda *args, **kwargs: called.append(kwargs) or "comfy-x")
    server = SimpleNamespace(images="images", start_comfy="start", claim_comfy="claim", _stopping="stop",
                             deadline=9.0, clock=time.monotonic)
    assert jobs.JobToolServer._ready_instance(server, 5.0, {}) == "comfy-x"
    assert {key: called[0][key] for key in ("start_comfy", "claim_comfy", "stopping", "deadline")} == {
        "start_comfy": "start", "claim_comfy": "claim", "stopping": "stop", "deadline": 9.0}


# Codex: the call's end grows only by the time a start took, inside the step's end ----------------------------------
class _Starting:
    """test_imgtool1's fake images, with no instance until a start that takes `start` seconds on the fake clock."""

    def __init__(self, clock, start, done, running=False, lookup=0.0):
        from .test_imgtool1_workspace_image import Images
        self.images = Images(clock, ready=0.0, look=10.0, done=done)
        self.clock, self.start, self.running, self.bounds, self.lookup = clock, start, running, [], lookup

    def __getattr__(self, name):
        return getattr(self.images, name)

    def instance(self, timeout):
        if not self.running:
            self.clock.now += self.lookup  # The first look, before any start.
            raise jobs._Refused(jobs.NOT_RUNNING, "not_running")
        return self.images.instance(timeout)

    def start_comfy(self, bound, find, stopping):
        self.bounds.append(bound)
        self.clock.now += self.start
        self.running = True
        return find(), "started"


def _timed(images, clock, deadline, limit, row):
    return jobs.workspace_image(images, PLAN, ".png", deadline, clock=clock, cancelled=lambda: False,
                                authorize=lambda *args: True, mark=lambda operation: None, unmark=lambda: None,
                                start_comfy=images.start_comfy, claim_comfy=None, row=row, limit=limit)


def test_with_comfyui_already_running_the_call_keeps_its_old_end(monkeypatch):
    from .test_imgtool1_workspace_image import Clock
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    clock, row = Clock(), {}
    images = _Starting(clock, start=200.0, done=350.0, running=True)
    with pytest.raises(jobs.ImageRefused) as refused:  # Made at 350 s: past the old end, inside the long limit.
        _timed(images, clock, 300.0, 10_000.0, row)
    assert refused.value.words == jobs.TIME_UP and "start_added_seconds" not in row
    assert jobs.call_end(300.0, 10_000.0, row) == 300.0


def test_after_a_start_the_call_s_end_grows_by_the_start_s_own_time_only(monkeypatch):
    from .test_imgtool1_workspace_image import Clock
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    monkeypatch.setattr(jobs, "START_SECONDS", 1000.0)  # Longer than the old end (300 s).
    clock, row = Clock(), {}
    # Old end 300 s + the start's own 200 s = 500 s; the 40 s first look is not the start's (fix round (3)).
    images = _Starting(clock, start=200.0, done=450.0, lookup=40.0)
    assert _timed(images, clock, 300.0, 10_000.0, row)[1:4] == b"PNG"
    assert row["start_added_seconds"] == 200.0 and jobs.call_end(300.0, 10_000.0, row) == 500.0
    assert images.bounds == [jobs.START_SECONDS]  # The start's own bound, from the step's end, not the old end.
    clock, row = Clock(), {}
    images = _Starting(clock, start=200.0, done=520.0)  # Past 500 s: the grown end still bounds it.
    with pytest.raises(jobs.ImageRefused):
        _timed(images, clock, 300.0, 10_000.0, row)


def test_the_grown_end_never_passes_the_step_s_own_end(monkeypatch):
    from .test_imgtool1_workspace_image import Clock
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    clock, row = Clock(), {}
    images = _Starting(clock, start=200.0, done=450.0)
    with pytest.raises(jobs.ImageRefused) as refused:
        _timed(images, clock, 300.0, 400.0, row)
    assert refused.value.words == jobs.TIME_UP and jobs.call_end(300.0, 400.0, row) == 400.0


@pytest.mark.parametrize("started", [False, True])
def test_the_save_uses_the_image_s_own_end(monkeypatch, started):
    """image_generate_for: the save's end is call_end's, not the old end plus a whole START_SECONDS."""
    from agent_rocko import workspace_experiment_application_services as wexp
    from .test_imgtool1_workspace_image import Clock
    clock = Clock()
    monkeypatch.setattr(wexp, "time", SimpleNamespace(monotonic=clock, monotonic_ns=lambda: int(clock() * 1e9)))
    monkeypatch.setattr(workspace_file_edits, "read_image", lambda *a, **k: {"sha256": "x"})
    saved = []
    monkeypatch.setattr(workspace_file_edits, "write_image", lambda *a, **k: saved.append(1) or {"path": "p.png"})
    monkeypatch.setattr(jobs, "image_request", lambda plan, path: (plan, path, ".png"))
    start = (lambda *a: None, lambda *a: True)
    monkeypatch.setattr(fab, "workspace_image_hooks", lambda *a: (None, None, None, None, lambda: None, start))
    monkeypatch.setattr(fab, "record_workspace_image", lambda row: None)
    old = jobs.CALL_LIMIT_SECONDS + jobs.SERVICE_CALL_SECONDS

    def image(*args, row, **kwargs):  # Done 10 s past the old end; a start of 60 s, or none.
        assert kwargs["start_comfy"] is start[0] and kwargs["claim_comfy"] is start[1]  # The hooks' start.
        if started:
            row["comfy_start"], row["start_added_seconds"] = "started", 60.0
        clock.now = old + 10.0
        return PNG
    monkeypatch.setattr(jobs, "workspace_image", image)
    context = SimpleNamespace(principal=SimpleNamespace(principal_id="capsule/w1"), cancelled=lambda: False,
                              deadline_monotonic_ns=None)
    payload = {"plan": {}, "path": "p.png", "experiment_id": "exp-1"}
    if started:
        assert wexp.image_generate_for(None, None, context, payload)["kind"]
        assert saved == [1]
    else:
        with pytest.raises(wexp.ApplicationServiceError):
            wexp.image_generate_for(None, None, context, payload)
        assert saved == []
