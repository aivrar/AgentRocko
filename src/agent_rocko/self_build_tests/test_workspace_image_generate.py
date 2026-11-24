"""application.workspaces.image_generate (discovery 128): a worker's own picture in its project copy.

The tool is the one the real catalog projects at discovery 128, called through its registered handler into the real
workspaces.manage service and the real workspace save path (an owned experiment on disk), with stand-in ComfyUI
services (comfy.manage, comfy.workflows, artifacts.content) behind the real application-service registry. The grant
is a small stand-in for the task grant's write rule (an exact editable path list and a finite write count, one
reservation per call), asked before the handler runs, as a mediated call is.
imgtool1: the submit's Full auto check is the job tools' own (cli_job_fabric.job_tool_hooks through
workspace_image_hooks): the grant sees the step's real routing receipt, role, attempt, lease and fence. The image is
marked in the step's job area before its submit and the mark goes when it settles; a mark an earlier process left is
cancelled by the step's recovery, never one a live call holds."""
import base64
import contextlib
import hashlib
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

from agent_rocko import cli_job_fabric as fab
from agent_rocko import job_tool_server as jobs
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.harness_routing import HarnessPhaseRoute, HarnessRoleProfile, HarnessRoutingPolicy, HarnessSkill
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import _routing_sha256
from agent_rocko.mediated_tool_contracts import (
    MediatedToolContext,
    MediatedToolInvalidArguments,
    MediatedToolInvocation,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority
from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
from agent_rocko.workspace_session_bindings import bind_session

TOOL = "application.workspaces.image_generate"
PNG = b"\x89PNG\r\n\x1a\n" + b"stand-in picture" * 8
PLAN = {"nodes": [{"key": "a", "class": "EmptyLatentImage", "params": {}}], "connections": []}
HASH = hashlib.sha256(b"seed").hexdigest()
EXPERIMENT = "new-project-" + HASH[:40]
OPERATION, WORKLOAD = "operation-1", "workload-1"
_ROLE = HarnessRoleProfile("worker.fixture", "1.0.0", "Work in the copy.", ("repository.read",), ("fixture.inspect",))
_SKILL = HarnessSkill("fixture.inspect", "1.0.0", "Inspect.", "Read only the copy.", ("worker.fixture",),
                      ("repository.read",))
BINDING = HarnessRoutingPolicy("fixture.policy", "1.0.0", (_ROLE,), (_SKILL,), (
    HarnessPhaseRoute("chat", _ROLE.role_id, (_SKILL.skill_id,)),)).bind(
    "chat", ModelRoute("fixture", "http://127.0.0.1:1234", "fixture"), core_system_prompt="Core")


def _status(capability):
    return lambda: ApplicationCapabilityStatus(capability, "available", "ready", "verified", True, reason="stand-in")


class StandInComfy:
    """The ComfyUI services as the job tool's tests stand them in: they answer, and write down what they were asked."""

    def __init__(self):
        self.calls, self.running, self.refuse, self.on_compile, self.on_submit = [], True, {}, None, None
        self.state, self.on_content = "completed", None

    def count(self, action):
        return sum(1 for name in self.calls if name == action)

    def manage(self, context, payload):
        self.calls.append("manage." + payload["action"])
        return {"instances": [{"instance_id": "i-1"}] if self.running else []}

    def workflows(self, context, payload):
        action = payload["action"]
        self.calls.append(action)
        if action == "compile" and self.on_compile is not None:
            self.on_compile()
        if action == "submit" and self.on_submit is not None:
            self.on_submit(payload)
        if action in self.refuse:
            raise ApplicationServiceError(*self.refuse[action])
        operation = {"operation_id": payload.get("operation_id"), "state": self.state,
                     "final_receipt": {"artifact_ids": ["artifact-1"]}}
        return {"operation": operation} if action in {"wait", "status"} else {}

    def content(self, context, payload):
        self.calls.append("content")
        if self.on_content is not None:
            self.on_content()
        return {"artifact_id": "artifact-1", "start": 0, "end_exclusive": len(PNG), "content_encoding": "base64",
                "content": base64.b64encode(PNG).decode(), "size_bytes": len(PNG),
                "sha256": hashlib.sha256(PNG).hexdigest()}

    def bindings(self):
        return (ApplicationServiceBinding("comfy.manage", self.manage, _status("comfy.manage")),
                ApplicationServiceBinding("comfy.workflows", self.workflows, _status("comfy.workflows")),
                ApplicationServiceBinding("artifacts.content", self.content, _status("artifacts.content")))


class Grant:
    """The task grant's two checks as the mediator asks them: the worker's own write (exact editable path, finite
    count, one reservation per call) and Full auto for the comfy.workflows submit."""

    def __init__(self, editable, max_writes=3):
        self.editable, self.max_writes, self.reserved, self.full_auto = editable, max_writes, set(), True
        self.submits, self.asked = 0, []

    def authorize(self, invocation):
        if invocation.tool_id == TOOL:
            arguments = invocation.arguments
            if arguments["experiment_id"] != EXPERIMENT:
                raise MediatedToolInvalidArguments("Different new project.")
            if arguments["path"] not in self.editable:
                raise MediatedToolInvalidArguments("Write outside new project assignment. Allowed paths: "
                                                   + ", ".join(self.editable))
            if invocation.invocation_sha256 not in self.reserved and len(self.reserved) >= self.max_writes:
                raise MediatedToolInvalidArguments("Write limit reached.")
            self.reserved.add(invocation.invocation_sha256)
            return object()
        assert invocation.tool_id == "application.comfy.workflows"
        self.asked.append(invocation)
        self.submits += 1
        return object() if self.full_auto else None


class Fabric:
    def __init__(self, authority, registry, grant, capsule):
        self.workspace_experiments, self.task_execution_authority = authority, grant
        self._application_services = registry
        self.capsule, self.lease = capsule, "lease-1"
        self.event_store = types.SimpleNamespace(acquire_execution_lease=lambda key: contextlib.nullcontext())

    def capsule_workspace_root(self, capsule_id):
        return experiment_root(self.workspace_experiments, EXPERIMENT)

    def require_capsule_permission(self, **_):
        pass

    def _retained_capsule(self, capsule_id):
        return types.SimpleNamespace(status="active")

    def _operation_authority(self, operation_id):
        workloads = (types.SimpleNamespace(workload_id=WORKLOAD, attempt=1, lease_id=self.lease, fencing_token=1),)
        return types.SimpleNamespace(snapshot=lambda: types.SimpleNamespace(workloads=workloads))


class Mediation:
    """A worker's tool call as a mediated one goes: the catalog's own tool, its schema, the grant, the handler."""

    def __init__(self, registry, grant, version=128):
        self.grant, self.tools = grant, MediatedToolRegistry()
        application_service_tool_catalog(registry, principal_id="capsule/worker-1",
                                         allowed_capability_ids=("workspaces.manage",),
                                         discovery_version=version).register_into(self.tools)
        self.tools.seal()

    def has_tool(self):
        return TOOL in self.tools._entries

    def call(self, arguments, cancellation=None, binding=BINDING):
        entry = self.tools._entries[TOOL]
        invocation = MediatedToolInvocation(
            invocation_id="invocation-" + hashlib.sha256(repr(sorted(arguments)).encode()
                                                          + repr(arguments.get("path")).encode()).hexdigest()[:16],
            operation_id=OPERATION, workload_id=WORKLOAD, workload_attempt=1, tool_id=TOOL,
            tool_version=entry.definition.version, arguments=arguments, routing_receipt_sha256="1" * 64,
            role_id="worker", selected_skill_ids=(), lease_id="lease-1", fencing_token=1, created_at_ns=1)
        checked = entry.validate_arguments(invocation.arguments)
        self.grant.authorize(invocation)  # Refused here: nothing below runs.
        return entry.handler(MediatedToolContext(
            workspace_root=Path("."), operation_id=OPERATION, workload_id=WORKLOAD,
            invocation_id=invocation.invocation_id, lease_id="lease-1", fencing_token=1, started_at_ns=1,
            cancellation=cancellation, routing_binding=binding), checked)


class WorkspaceImageGenerateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        (base / "source").mkdir()
        (base / "artifacts").mkdir()
        self.authority = WorkspaceExperimentAuthority(
            base / "db" / "workspace.sqlite3", workspace_root=base / "source",
            artifact_store=ProductArtifactStore(base / "artifacts"))
        checkpoint = self.authority.create_empty_checkpoint(created_by="tester")
        materialize_checkpoint(self.authority, checkpoint["snapshot_id"], experiment_id=EXPERIMENT,
                               created_by="tester")
        bind_session(self.authority, capsule_id="worker-1", experiment_id=EXPERIMENT, request_sha256=HASH,
                     created_by="tester", seeded_project=True)
        self.root = experiment_root(self.authority, EXPERIMENT)
        self.area = base / "cli-jobs" / fab._token(EXPERIMENT) / fab._token("workload-" + WORKLOAD)
        self.comfy = StandInComfy()
        self.grant = Grant(["images/hero.png", "images/other.png"])
        self.fabric = Fabric(self.authority, None, self.grant, "worker-1")
        manage = build_workspace_experiment_application_service_bindings(self.authority, fabric=self.fabric)
        self.registry = build_application_service_registry(manage + self.comfy.bindings())
        self.fabric._application_services = self.registry
        self.mediation = Mediation(self.registry, self.grant)

    def arguments(self, path="images/hero.png"):
        return {"experiment_id": EXPERIMENT, "plan": PLAN, "path": path}

    def refused(self, arguments=None, **kwargs):
        with self.assertRaises(ApplicationServiceError) as caught:
            self.mediation.call(arguments or self.arguments(), **kwargs)
        return str(caught.exception)

    def test_only_from_discovery_128(self):
        self.assertTrue(self.mediation.has_tool())
        self.assertFalse(Mediation(self.registry, self.grant, version=127).has_tool())

    def test_a_call_saves_the_image_and_counts_one_write(self):
        result = self.mediation.call(self.arguments())
        self.assertEqual((self.root / "images" / "hero.png").read_bytes(), PNG)
        self.assertEqual(len(self.grant.reserved), 1)  # One write against the grant: the call itself.
        self.assertEqual((self.comfy.count("compile"), self.comfy.count("submit")), (1, 1))
        self.assertEqual(self.grant.submits, 1)
        self.assertIn("images/hero.png", str(result))

    def marks(self):
        return sorted(path.name for path in self.area.glob(fab.WORKSPACE_IMAGE_MARK + "*")) if self.area.is_dir() else []

    def test_the_submit_is_checked_as_the_step_s_own_call_and_marked_until_it_settles(self):
        seen = []
        self.comfy.on_submit = lambda payload: seen.append(self.marks())
        self.mediation.call(self.arguments())
        asked, = self.grant.asked
        self.assertEqual((asked.routing_receipt_sha256, asked.role_id, asked.selected_skill_ids),
                         (_routing_sha256(BINDING), BINDING.role.role_id,
                          tuple(item.skill_id for item in BINDING.selected_skills)))
        self.assertEqual((asked.operation_id, asked.workload_id, asked.workload_attempt, asked.lease_id,
                          asked.fencing_token), (OPERATION, WORKLOAD, 1, "lease-1", 1))
        self.assertEqual(seen, [[fab.WORKSPACE_IMAGE_MARK + asked.invocation_id + ".json"]])  # Before the submit.
        self.assertEqual(self.marks(), [])  # Gone once it settled.

    def test_no_step_identity_submits_nothing(self):
        self.assertEqual(self.refused(binding=None), jobs.NEEDS_FULL_AUTO)
        self.fabric.lease = "lease-2"  # The step was retried: this call's lease is no longer the workload's.
        self.assertEqual(self.refused(), jobs.NEEDS_FULL_AUTO)
        self.assertEqual((self.comfy.count("submit"), self.grant.submits), (0, 0))

    def test_a_mark_left_by_an_earlier_process_is_cancelled_by_the_step_s_recovery_a_live_one_is_not(self):
        operation = "job-image-" + "d" * 32
        self.area.mkdir(parents=True)
        mark = self.area / (fab.WORKSPACE_IMAGE_MARK + operation + ".json")
        mark.write_text('{"operation_id": "%s", "capsule_id": "worker-1"}' % operation, encoding="utf-8")
        cancelled = []
        with fab._WORKSPACE_IMAGES_LOCK:
            fab._WORKSPACE_IMAGES_LIVE.add(operation)
        try:
            fab._cancel_left_workspace_images(self.area, lambda capsule, op: cancelled.append((capsule, op)) or True)
            self.assertEqual((cancelled, mark.exists()), ([], True))
        finally:
            with fab._WORKSPACE_IMAGES_LOCK:
                fab._WORKSPACE_IMAGES_LIVE.discard(operation)
        for _ in range(fab.IMAGE_CANCEL_TRIES - 1):
            fab._cancel_left_workspace_images(self.area, lambda capsule, op: False)
            self.assertTrue(mark.exists())  # Tried again at the next look.
        fab._cancel_left_workspace_images(self.area, lambda capsule, op: cancelled.append((capsule, op)) or True)
        self.assertEqual((cancelled, mark.exists()), ([("worker-1", operation)], False))
        mark.write_text('{"operation_id": "%s", "capsule_id": "worker-1"}' % operation, encoding="utf-8")
        for _ in range(fab.IMAGE_CANCEL_TRIES):
            fab._cancel_left_workspace_images(self.area, lambda capsule, op: False)
        self.assertFalse(mark.exists())  # Left as failed after IMAGE_CANCEL_TRIES looks, as a job's image is.

    def test_a_failed_cancel_leaves_the_mark_for_the_recovery_and_nothing_live_after_the_call(self):
        self.comfy.state = "active"  # Never finishes; the call's time runs out after the submit.
        self.comfy.refuse = {"cancel": ("comfy.unavailable", "down")}
        original = jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS
        jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS = 2.0, 0.0
        try:
            self.assertEqual(self.refused(), jobs.TIME_UP)
        finally:
            jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS = original
        mark, = self.marks()
        operation = mark[len(fab.WORKSPACE_IMAGE_MARK):-len(".json")]
        self.assertNotIn(operation, fab._WORKSPACE_IMAGES_LIVE)  # Fix round (1): the call is over.
        taken = []
        fab._cancel_left_workspace_images(self.area, lambda capsule, op: taken.append(op) or True)
        self.assertEqual((taken, self.marks()), ([operation], []))
        self.assertFalse((self.root / "images").exists())

    def test_an_image_that_arrives_after_a_stop_or_the_call_s_end_is_not_written(self):
        stopped = threading.Event()
        self.comfy.on_content = stopped.set  # The stop lands while the finished image is being read.
        self.assertEqual(self.refused(cancellation=stopped), jobs.STOPPED)
        self.comfy.on_content = lambda: time.sleep(1.2)  # The read ends past the call's own end.
        original = jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS
        jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS = 1.0, 0.0
        try:
            self.assertEqual(self.refused(), jobs.TIME_UP)
        finally:
            jobs.CALL_LIMIT_SECONDS, jobs.SERVICE_CALL_SECONDS = original
        self.assertEqual(self.comfy.count("submit"), 2)  # Both images were made; neither was written.
        self.assertFalse((self.root / "images").exists())
        self.assertEqual(self.marks(), [])

    def test_a_path_outside_the_grant_is_refused_before_anything_is_submitted(self):
        with self.assertRaises(MediatedToolInvalidArguments):
            self.mediation.call(self.arguments("docs/notes.png"))  # A valid image path the grant does not list.
        self.assertEqual(self.comfy.calls, [])
        self.assertEqual((len(self.grant.reserved), self.grant.submits), (0, 0))
        self.assertFalse((self.root / "docs").exists())

    def test_a_stopped_or_timed_out_call_submits_nothing(self):
        stopped = threading.Event()
        self.comfy.on_compile = stopped.set  # The run is stopped while its plan is being compiled.
        self.assertEqual(self.refused(cancellation=stopped), jobs.STOPPED)
        self.comfy.on_compile = None
        self.assertEqual(self.comfy.count("compile"), 1)
        original, jobs.CALL_LIMIT_SECONDS = jobs.CALL_LIMIT_SECONDS, 0
        try:
            self.assertEqual(self.refused(), jobs.TIME_UP)
        finally:
            jobs.CALL_LIMIT_SECONDS = original
        self.assertEqual(self.comfy.count("submit"), 0)
        self.assertEqual(self.grant.submits, 0)
        self.assertFalse((self.root / "images").exists())

    def test_refusals_are_the_job_tools_plain_words(self):
        self.comfy.running = False
        self.assertEqual(self.refused(), jobs.NOT_RUNNING)
        self.comfy.running = True
        self.comfy.refuse = {"compile": ("comfy.plan_invalid", "no such node")}
        self.assertTrue(self.refused().startswith("The plan did not compile: no such node"))
        self.comfy.refuse = {"submit": ("comfy.conflict", jobs.ADMISSION_REFUSED + ": a local model is loaded")}
        self.assertEqual(self.refused(), jobs.GPU_BUSY)
        self.comfy.refuse = {}
        self.grant.full_auto = False
        before = self.comfy.count("submit")
        self.assertEqual(self.refused(), jobs.NEEDS_FULL_AUTO)
        self.assertEqual(self.comfy.count("submit"), before)
        self.assertFalse((self.root / "images").exists())


def test_workspace_image_generate():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WorkspaceImageGenerateTests)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors


if __name__ == "__main__":
    unittest.main()
