"""imgtool1: application.workspaces.image_generate's own parts (the self-build test runs the whole call).

- The image's time is counted from when the instance is ready, inside the call's end (imgfix2 (A)'s rule).
- The mark is written before the submit and goes when the image settles or its cancel is accepted.
- workspace_image_hooks gives job_tool_hooks' own check only for the step that still holds this lease and fence,
  with the step's routing binding; anything less gives no hooks (the service then refuses "Needs Full auto").
- jobs_seen and _run_of_call cancel a mark an earlier process left in the step's area.
"""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import job_tool_server as jobs
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64
PLAN = {"nodes": [{"key": "a", "class": "EmptyLatentImage", "params": {}}], "connections": []}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Images:
    """ComfyJobImages' five calls, on a fake clock: the instance read takes `ready` seconds, each result look `look`
    seconds, and the image is there from `done` on."""

    def __init__(self, clock, ready=50.0, look=30.0, done=610.0, cancel_ok=True):
        self.clock, self.ready, self.look, self.done, self.cancel_ok = clock, ready, look, done, cancel_ok
        self.steps = []

    def instance(self, timeout):
        self.clock.now += self.ready
        self.steps.append("instance")
        return "i-1"

    def compile(self, plan, instance, timeout):
        self.steps.append("compile")

    def submit(self, payload, timeout):
        self.steps.append("submit")

    def result(self, operation, timeout, *, left=None, stopping=None):
        started = self.clock.now
        self.clock.now += self.look
        return PNG if started >= self.done else None

    def cancel(self, operation):
        self.steps.append("cancel")
        if not self.cancel_ok:
            raise RuntimeError("cancel failed")


def _make(images, clock, deadline, marks):
    return jobs.workspace_image(images, PLAN, ".png", deadline, clock=clock, cancelled=lambda: False,
                                authorize=lambda *args: True,
                                mark=lambda operation: (marks.append("mark"), images.steps.append("mark")),
                                unmark=lambda: marks.append("unmark"))


def test_the_image_gets_its_full_time_from_when_the_instance_is_ready(monkeypatch):
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    clock, marks = Clock(), []
    images = Images(clock)  # Ready at 50 s; the image is there at 620 s, past 600 s from the call's start.
    assert _make(images, clock, 10_000.0, marks) == PNG
    assert images.steps == ["instance", "compile", "mark", "submit"] and marks == ["mark", "unmark"]


def test_the_call_s_own_end_still_bounds_the_image(monkeypatch):
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    clock, marks = Clock(), []
    images = Images(clock)
    with pytest.raises(jobs.ImageRefused) as refused:
        _make(images, clock, 300.0, marks)
    assert refused.value.words == jobs.TIME_UP and images.steps[-1] == "cancel" and marks == ["mark", "unmark"]


def test_a_cancel_that_fails_keeps_the_mark_for_the_recovery(monkeypatch):
    monkeypatch.setattr(jobs, "CALL_LIMIT_SECONDS", 600.0)
    clock, marks = Clock(), []
    images = Images(clock, cancel_ok=False)
    with pytest.raises(jobs.ImageRefused):
        _make(images, clock, 300.0, marks)
    assert marks == ["mark"]


def test_a_wrong_kind_is_refused_after_the_image_settled(monkeypatch):
    clock, marks = Clock(), []
    images = Images(clock, ready=1.0, done=0.0)
    with pytest.raises(jobs.ImageRefused) as refused:
        jobs.workspace_image(images, PLAN, ".jpg", 10_000.0, clock=clock, cancelled=lambda: False,
                             authorize=lambda *args: True, mark=lambda op: None, unmark=lambda: marks.append(1))
    assert "PNG image" in refused.value.words and marks == [1]


def test_a_stop_or_the_end_during_the_mark_submits_nothing_and_the_mark_goes(monkeypatch):
    # Fix round (2), in the shared make_image, so the job tool's own calls get it too.
    for why, words in (("stop", jobs.STOPPED), ("end", jobs.TIME_UP)):
        clock, marks, stop = Clock(), [], []
        images = Images(clock, ready=1.0)

        def mark(operation):
            marks.append("mark")
            if why == "stop":
                stop.append(1)
            else:
                clock.now += 10_000.0
        with pytest.raises(jobs.ImageRefused) as refused:
            jobs.workspace_image(images, PLAN, ".png", 5_000.0, clock=clock, cancelled=lambda: bool(stop),
                                 authorize=lambda *args: True, mark=mark, unmark=lambda: marks.append("unmark"))
        assert refused.value.words == words and "submit" not in images.steps and marks == ["mark", "unmark"]


class _Service:
    """The service behind ComfyJobImages: answers each call and writes down its timeout."""

    def __init__(self, clock, on_call=None):
        self.clock, self.on_call, self.asked = clock, on_call, []

    def __call__(self, principal, capability, payload, timeout):
        self.asked.append((payload.get("action", "content"), timeout))
        self.clock.now += 20.0
        if self.on_call is not None:
            self.on_call(payload)
        operation = {"operation_id": "op", "state": "completed", "final_receipt": {"artifact_ids": ["a-1"]}}
        if capability == "comfy.workflows":
            return {"operation": operation}
        import base64
        import hashlib
        return {"artifact_id": "a-1", "start": 0, "end_exclusive": len(PNG), "content_encoding": "base64",
                "content": base64.b64encode(PNG).decode(), "size_bytes": len(PNG),
                "sha256": hashlib.sha256(PNG).hexdigest()}


def test_each_service_call_of_one_result_look_gets_the_time_left_then():
    # Fix round (4): wait, status and content each get what is left of the call (each call here takes 20 s).
    clock = Clock()
    service = _Service(clock)
    images = jobs.ComfyJobImages(service, "capsule/w1")
    assert images.result("op", 60.0, left=lambda: 60.0 - clock(), stopping=lambda: False) == PNG
    assert service.asked == [("wait", 30.0), ("status", 30.0), ("content", 20.0)]  # 30 s is one call's own cap.


def test_the_end_or_a_stop_between_the_calls_of_one_look_refuses_unsettled():
    clock = Clock()
    service = _Service(clock)
    images = jobs.ComfyJobImages(service, "capsule/w1")
    with pytest.raises(jobs.ImageRefused) as refused:
        images.result("op", 25.0, left=lambda: 25.0 - clock(), stopping=lambda: False)
    assert refused.value.words == jobs.TIME_UP and refused.value.settled is False  # The caller cancels it.
    assert [action for action, _ in service.asked] == ["wait", "status"]
    stop = []
    service = _Service(clock, on_call=lambda payload: stop.append(1))
    images = jobs.ComfyJobImages(service, "capsule/w1")
    with pytest.raises(jobs.ImageRefused) as refused:
        images.result("op", 1000.0, left=lambda: 1000.0, stopping=lambda: bool(stop))
    assert refused.value.words == jobs.STOPPED and refused.value.settled is False
    assert [action for action, _ in service.asked] == ["wait"]


def _context(binding="binding", lease="lease-1", principal="capsule/w1"):
    return ApplicationServiceContext(
        request_id="tool/x", principal=ApplicationPrincipal.internal(principal, ("tool:invoke",)), operation_id="op-1",
        mediated_workload_id="edit", mediated_lease_id=lease, mediated_fencing_token=7, routing_binding=binding)


def _fabric(tmp_path, made):
    workloads = (SimpleNamespace(workload_id="edit", attempt=3, lease_id="lease-1", fencing_token=7),)
    return SimpleNamespace(
        task_execution_authority=SimpleNamespace(authorize=lambda invocation: made.append(invocation) or object()),
        _application_services=SimpleNamespace(),
        _operation_authority=lambda operation_id: SimpleNamespace(snapshot=lambda: SimpleNamespace(
            workloads=workloads)),
        workspace_experiments=SimpleNamespace(database_path=tmp_path / "db" / "workspace.sqlite3"))


def test_the_hooks_are_job_tool_hooks_for_the_step_that_still_holds_this_lease(tmp_path, monkeypatch):
    built = []
    from agent_rocko import mediated_tool_builtin
    monkeypatch.setattr(mediated_tool_builtin, "mediated_tool_invocation_for_binding",
                        lambda **values: built.append(values) or SimpleNamespace(**values))
    made = []
    authorize, _service, mark, unmark, end, _start = fab.workspace_image_hooks(
        _fabric(tmp_path, made), _context(), "exp-1")
    operation = "job-image-" + "a" * 32
    assert authorize("comfy.workflows", "submit", operation, jobs.submit_payload(operation, PLAN, "i-1")) is True
    call, = built
    assert (call["binding"], call["workload_attempt"], call["lease_id"], call["fencing_token"], call["workload_id"],
            call["operation_id"], call["tool_id"]) == ("binding", 3, "lease-1", 7, "edit", "op-1",
                                                        "application.comfy.workflows")
    assert len(made) == 1
    area = tmp_path / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    mark(operation)
    assert json.loads((area / f"workspace-image-{operation}.json").read_text()) == {
        "operation_id": operation, "capsule_id": "w1"} and operation in fab._WORKSPACE_IMAGES_LIVE
    unmark()
    assert list(area.iterdir()) == [] and operation not in fab._WORKSPACE_IMAGES_LIVE
    other = "job-image-" + "f" * 32
    mark(other)  # Fix round (1): a cancel that failed leaves it marked; the call's end takes it off the live set.
    end()
    assert other not in fab._WORKSPACE_IMAGES_LIVE and (area / f"workspace-image-{other}.json").exists()
    unmark()
    assert (area / f"workspace-image-{other}.json").exists(), "end() leaves the mark for the recovery"


@pytest.mark.parametrize("change", [{"binding": None}, {"lease": "lease-2"}, {"principal": "user"}])
def test_no_hooks_without_the_step_s_binding_and_its_current_lease(tmp_path, change):
    assert fab.workspace_image_hooks(_fabric(tmp_path, []), _context(**change), "exp-1") is None


def _left(tmp_path, operation):
    area = tmp_path / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    area.mkdir(parents=True)
    (area / f"workspace-image-{operation}.json").write_text(
        json.dumps({"operation_id": operation, "capsule_id": "w1"}), encoding="utf-8")
    return area


class _Registry:
    def __init__(self):
        self.calls = []

    def definition(self, capability):
        return SimpleNamespace(required_scopes=("tool:invoke",))

    def invoke(self, capability, context, payload):
        self.calls.append((capability, context.principal.principal_id, dict(payload)))
        return SimpleNamespace(ok=True)


@pytest.mark.parametrize("look", ["jobs_seen", "run_of_call"])
def test_the_step_s_recovery_cancels_a_mark_an_earlier_process_left(tmp_path, look):
    operation = "job-image-" + "b" * 32
    area = _left(tmp_path, operation)
    registry = _Registry()
    fabric = SimpleNamespace(_application_services=registry,
                             workspace_experiments=SimpleNamespace(database_path=tmp_path / "db" / "w.sqlite3"))
    if look == "jobs_seen":
        fab.jobs_seen(fabric, [("edit", "exp-1")], 0)
    else:
        fab._run_of_call(fabric, experiment_id="exp-1", workload_id="edit", request_id="r-1")
    assert registry.calls == [("comfy.workflows", "capsule/w1", {"action": "cancel", "operation_id": operation})]
    assert not (area / f"workspace-image-{operation}.json").exists()


def test_a_mark_that_names_another_operation_is_not_cancelled_and_goes_after_its_looks(tmp_path):
    operation = "job-image-" + "c" * 32
    area = _left(tmp_path, operation)
    path = area / f"workspace-image-{operation}.json"
    path.write_text(json.dumps({"operation_id": "job-image-" + "e" * 32, "capsule_id": "w1"}), encoding="utf-8")
    asked = []
    for _ in range(fab.IMAGE_CANCEL_TRIES):
        fab._cancel_left_workspace_images(area, lambda capsule, op: asked.append(op) or True)
    assert asked == [] and not path.exists()


def test_settle_image_gives_each_call_of_a_look_the_time_left_and_cancels_at_the_end():
    # Fix round (4) through the shared wait (the job tool's _settle uses it too): a look that would read the image
    # after the call's end is cancelled instead (each call here takes 20 s; the call has 25 s).
    clock, cancelled, unmarked = Clock(), [], []
    service = _Service(clock)
    images = jobs.ComfyJobImages(service, "capsule/w1")
    with pytest.raises(jobs.ImageRefused) as refused:
        jobs.settle_image(images, "op", 25.0, clock=clock, stopping=lambda: False, heard=lambda: None,
                          unmark=lambda: unmarked.append(1), cancel=lambda: cancelled.append(1))
    assert refused.value.words == jobs.TIME_UP and cancelled == [1] and unmarked == []
    assert [action for action, _ in service.asked] == ["wait", "status"]
