"""imgfix3 (road line 4, after vme-media-53): a ComfyUI start that AR's resource broker refuses has its own code with
the broker's words (A), and the worker's starter asks again while waiting can change the reason, inside its bound (B);
every reply behind the job tools' service hook is plain JSON values (F1), a crash in a job tool is "failed" with its
type's name (F2), and a service refusal's code reaches the row (F3).

Through AR's real application-service registry and its real freeze (build_application_service_registry with the real
comfy bindings), the real GlobalResourceBroker and the real HostResourcePressureGuard; the stand-ins are the host and
GPU readings, the GPU list, ComfyUI's node catalog and a directory whose start runs the supervisor's own admission
(ComfyPrivateSupervisor._admit_resources) instead of a process; and one start through the real directory with the
supervisor tests' stand-in child process."""
from __future__ import annotations

import json
import sys
import threading
import time
from types import MappingProxyType, SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import comfy_private_supervisor
from agent_rocko import host_resource_pressure as pressure
from agent_rocko import job_tool_server as tools
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_private_supervisor import ComfyPrivateSupervisor
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_authority import ResourceBudget

from .test_comfy_start_takes_free_gpu import BIG, _cards, _Directory
from .test_comfy_workflow_runtime import _runtime
from .test_global_resource_broker import _vector
from .test_imgfix2_worker_comfy_start import _server

GIB, MIB = 1024 ** 3, 1024 ** 2
WORKFLOW = "wf-imgfix3"
CATALOG = {
    "SaveImage": {"display_name": "Save Image", "category": "image/output",
                  "input": {"required": {"images": ["IMAGE", {}], "filename_prefix": ["STRING", {"default": "x"}]}},
                  "output": []},
    "EmptyLatentImage": {"display_name": "Empty Latent Image", "category": "latent",
                         "input": {"required": {"width": ["INT", {"default": 512, "min": 16}]}},
                         "output": ["LATENT"], "output_name": ["LATENT"]},
}


class _Catalog:
    """ComfyUI's live node catalog (object_info) only."""

    def object_info(self):
        return json.loads(json.dumps(CATALOG))

    def __getattr__(self, name):
        raise AssertionError(f"nothing but the catalog is read here ({name})")


class _AdmittingDirectory(_Directory):
    """gpufix1's directory stand-in, whose start runs the real supervisor's admission against the real broker."""

    def __init__(self, broker, root):
        super().__init__(broker, root)
        self.tries = 0

    def start(self, configuration):
        self._save_configuration(configuration)
        self.tries += 1
        owner = SimpleNamespace(
            resource_broker=self.resource_broker, _snapshot=SimpleNamespace(generation=self.tries),
            configuration=configuration, operation_id="runtime-comfyui." + configuration.instance_id,
            worker_id="comfyui." + configuration.instance_id, lifecycle=SimpleNamespace(instance_id="launch-imgfix3"),
            _resource_receipt=None)
        ComfyPrivateSupervisor._admit_resources(owner)  # The real admission: a refusal raises the real error.
        self.started.append(configuration)
        return SimpleNamespace(as_dict=lambda: {"instance_id": configuration.instance_id, "port": configuration.port})


def _budget(devices=(BIG,)):
    vram = {device: 24 * GIB for device in devices}
    return ResourceBudget(
        total=_vector(cpu=16_000, ram=64 * GIB, processes=64, read=4 * GIB, write=4 * GIB, vram=vram),
        interactive_reserve=_vector(vram={device: 0 for device in devices}),
        recovery_reserve=_vector(vram={device: 0 for device in devices}))


def _sample():
    return {"cpu_busy_fraction": .1, "ram_headroom_bytes": 32 * GIB, "cpu_limiting_domain": "windows",
            "ram_limiting_domain": "linux", "collection_started_monotonic": time.monotonic()}


class _Host:
    """The host reading: unreadable `fails` times, then healthy (the stand-in for the Windows counters)."""

    def __init__(self, fails):
        self.fails, self.reads = fails, 0

    def __call__(self):
        self.reads += 1
        if self.reads <= self.fails:
            raise RuntimeError("counter not ready")
        return _sample()


@pytest.fixture
def rows(monkeypatch):
    seen = []
    monkeypatch.setattr(fab, "_tool_row", lambda kind, row: seen.append((kind, dict(row))))
    monkeypatch.setattr(fab, "_free_port", lambda listed: 18391)  # The pool probe binds 127.0.0.1 (no net here).
    monkeypatch.setattr(comfy_private_supervisor, "observe_nvidia_devices", lambda: _cards())
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)
    # The waits keep their order (first wait past the refusal hold), at a test's scale.
    monkeypatch.setattr(pressure, "_REFUSAL_SECONDS", 0.1)
    monkeypatch.setattr(fab, "ADMISSION_FIRST_WAIT", 0.2)
    monkeypatch.setattr(fab, "ADMISSION_MAX_WAIT", 0.4)
    return seen


def _fabric(tmp_path, *, fails=0, devices=(BIG,), guard=True, directory=None):
    """The real registry over the real comfy bindings, the real broker with the real pressure guard, and the job
    tools' own service hook (cli_job_fabric.job_tool_hooks) over that registry."""
    host = _Host(fails)
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget(devices), pressure_guard=(
        pressure.HostResourcePressureGuard(host_observer=host, gpu_observer=lambda: {BIG: 24 * GIB})
        if guard else None))
    runtime, _ = _runtime(tmp_path, 18391)
    runtime._client = lambda _instance: _Catalog()
    _SCOPES.clear()
    directory = (directory or _AdmittingDirectory)(broker, tmp_path / "launches")
    registry = build_application_service_registry(build_comfy_application_service_bindings(
        runtime, supervisors=directory))
    _SCOPES.update({name: registry.definition(name).required_scopes for name in ("comfy.manage", "comfy.workflows")})
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    fabric = SimpleNamespace(state_root=str(state), task_execution_authority=object(),
                             _application_services=registry)
    context = SimpleNamespace(operation_id="operation-imgfix3", attempt=1,
                              workload=SimpleNamespace(request=SimpleNamespace(workload_id="workload-imgfix3")),
                              receipt=SimpleNamespace(lease_id="lease-imgfix3", fencing_token=1))
    _authorize, service = fab.job_tool_hooks(fabric, (context, object()), "job-capsule-1")
    return SimpleNamespace(fabric=fabric, service=service, directory=directory, host=host, registry=registry,
                           broker=broker)


def _plain_all_the_way(value):
    if isinstance(value, MappingProxyType) or isinstance(value, tuple):
        return False
    if isinstance(value, dict):
        return all(_plain_all_the_way(item) for item in value.values())
    if isinstance(value, list):
        return all(_plain_all_the_way(item) for item in value)
    return True


def _start(world, bound=20.0, stopping=None):
    start, _claim = fab.comfy_starter(world.fabric, "job-capsule-1", WORKFLOW, lambda *asked: True, world.service)
    return start(bound, lambda: None, stopping or threading.Event())


def _starts(rows):
    return [row for kind, row in rows if kind == fab.COMFY_START_ROW]


# F1: plain values through the real freeze ----------------------------------------------------------------------------

def test_a_node_read_through_the_real_registry_comes_back_plain_and_the_worker_gets_the_nodes(tmp_path, rows):
    world = _fabric(tmp_path)
    reply = world.service("capsule/job-capsule-1", "comfy.manage", {
        "action": "node_search", "instance_id": "comfyui.fixture", "query": "image", "exact": False,
        "include_schema": True, "limit": 8}, 10.0)
    assert reply["nodes"] and _plain_all_the_way(reply), reply
    json.dumps(reply)  # What the tool server writes out: no mappingproxy left anywhere.
    raw = world.registry.invoke("comfy.manage", _context("comfy.manage"), {
        "action": "node_search", "instance_id": "comfyui.fixture", "query": "image", "exact": False,
        "include_schema": True, "limit": 8})
    assert isinstance(raw.result["nodes"][0], MappingProxyType)  # The real freeze (the cause in vme-media-53-rev2).

    seen = []
    server = _server(tmp_path, world.service, None, lambda *asked: False, seen)
    answer = server._image_nodes({"query": "image", "exact": False})
    assert answer["isError"] is False, answer
    names = {node["class_type"] for node in json.loads(answer["content"][0]["text"].split("\n")[0])["nodes"]}
    assert names == {"SaveImage", "EmptyLatentImage"}
    assert [row for kind, row in seen if kind == tools.NODES_ROW][0]["outcome"] == "read"


def test_the_start_reply_with_gpu_taken_reaches_the_row_and_the_instance(tmp_path, rows):
    world = _fabric(tmp_path)
    instance, how = _start(world)
    assert how == "started" and instance.startswith(fab.JOB_COMFY_PREFIX), (instance, how)
    (row,) = _starts(rows)
    assert row["outcome"] == "ready" and row["tries"] == 1
    assert (row["gpu_uuid"], row["gpu_name"], row["budget_mb"]) == (BIG, "Big card", 20000 - 1024)


def test_a_plan_the_compiler_refuses_gives_the_worker_its_words_and_the_row_its_code(tmp_path, rows):
    world = _fabric(tmp_path)
    seen = []
    server = _server(tmp_path, world.service, None, lambda *asked: True, seen)
    plan = {"nodes": [{"id": "save", "class_type": "NoSuchNode", "inputs": {}}]}
    answer = server._image_generate({"plan": plan, "file": "images/hero.png"}, None, 1)
    words = answer["content"][0]["text"]
    assert answer["isError"] is True and words.startswith("The plan did not compile: ")
    refused = world.registry.invoke("comfy.workflows", _context("comfy.workflows"), {"action": "compile", "plan": plan,
                                                                      "instance_id": "comfyui.fixture"})
    assert not refused.ok and " ".join(refused.error_message.split()) in words  # The compiler's own words.
    (row,) = [row for kind, row in seen if kind == tools.ROW]
    assert row["outcome"] == "plan_invalid" and row["code"] == refused.error_code


def _context(capability):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    return ApplicationServiceContext("imgfix3", ApplicationPrincipal.internal("user", _SCOPES[capability]))


_SCOPES = {}


# A and B: a refused admission, its own code, and the tries --------------------------------------------------------

def test_a_refused_admission_has_its_own_code_and_the_broker_s_words(tmp_path, rows):
    world = _fabric(tmp_path, fails=99)
    refused = world.registry.invoke("comfy.manage", _manage_context(), {
        "action": "start", "dry_run": False, "configuration": {"instance_id": "job-comfy-0123456789abcdef",
                                                               "port": 18391}})
    assert not refused.ok and refused.error_code == "comfy.admission_refused"
    assert refused.error_message.startswith("Comfy resource admission was rejected: host_pressure_unknown: "
                                            "observation=host_unavailable;")
    assert "/" not in refused.error_message and "\\" not in refused.error_message
    assert fab.admission_reason(refused.error_message) == "host_pressure_unknown:host_unavailable"


def _manage_context():
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    return ApplicationServiceContext("imgfix3", ApplicationPrincipal.internal("user", ("comfy:manage",)))


def test_the_real_broker_refusing_twice_then_admitting_is_one_start_after_three_tries(tmp_path, rows):
    world = _fabric(tmp_path, fails=2)
    began = time.monotonic()
    instance, how = _start(world)
    assert how == "started" and instance.startswith(fab.JOB_COMFY_PREFIX)
    assert world.directory.tries == 3 and len(world.directory.started) == 1
    assert time.monotonic() - began >= 0.2 + 0.4  # The waits: past the hold, then doubled.
    (row,) = _starts(rows)
    assert row["outcome"] == "ready" and row["tries"] == 3 and row["gpu_uuid"] == BIG
    owned = fab._read_started(fab._comfy_started_path(world.fabric, WORKFLOW))["instances"]
    assert [item["instance_id"] for item in owned] == [instance]  # One id across the tries: one stop at the end.


def test_a_stop_during_the_wait_ends_the_tries_at_once(tmp_path, rows, monkeypatch):
    monkeypatch.setattr(fab, "ADMISSION_FIRST_WAIT", 5.0)
    world = _fabric(tmp_path, fails=99)
    stopping = threading.Event()
    threading.Timer(0.3, stopping.set).start()
    began = time.monotonic()
    instance, how = _start(world, stopping=stopping)
    assert (instance, how) == (None, "stopped") and time.monotonic() - began < 3.0
    (row,) = _starts(rows)
    assert row["ended_by"] == "stopped" and row["tries"] == 1 and row["code"] == "admission_refused"


def test_the_bound_ends_the_tries_and_the_worker_is_told_why_plainly(tmp_path, rows):
    world = _fabric(tmp_path, fails=99)
    instance, how = _start(world, bound=2.0)
    assert instance is None and how == "admission_refused:host_pressure_unknown:host_unavailable"
    (row,) = _starts(rows)
    assert row["ended_by"] == "time_up" and row["tries"] >= 2
    assert row["reason"] == "host_pressure_unknown:host_unavailable"  # A fixed token, never free text.

    seen = []
    start = lambda bound, find, stopping: (None, how)  # noqa: E731 - the starter's own answer, as above.
    server = _server(tmp_path, world.service, (start, lambda _id: True), lambda *asked: True, seen)
    server.images.instance = lambda timeout: (_ for _ in ()).throw(tools._Refused(tools.NOT_RUNNING, "not_running"))
    answer = server._image_nodes({"query": "image", "exact": False})
    assert answer["content"][0]["text"] == ("ComfyUI could not be started (AR could not check free memory in time). "
                                            "Finish the work without the image.")
    (row,) = [row for kind, row in seen if kind == tools.NODES_ROW]
    assert row["outcome"] == "not_started" and row["code"] == "admission_refused"


def test_a_reason_waiting_cannot_change_ends_the_tries_at_the_first(tmp_path, rows):
    world = _fabric(tmp_path, devices=("GPU-not-this-machine",), guard=False)  # The card is unknown to the budget.
    instance, how = _start(world)
    assert instance is None and how == "admission_refused:unknown_vram_device"
    (row,) = _starts(rows)
    assert row["tries"] == 1 and row["ended_by"] is None and world.directory.tries == 1


@pytest.mark.parametrize("words,token,waits", [
    ("Comfy resource admission was rejected: host_pressure_unknown: observation=windows_prepare_timeout; fresh "
     "system headroom could not be checked", "host_pressure_unknown:windows_prepare_timeout", True),
    ("Comfy resource admission was rejected: host_pressure_ram: wait for memory headroom; domain=linux",
     "host_pressure_ram", True),
    ("Comfy resource admission was rejected: insufficient_resources: ram_bytes requested=9 available=1",
     "insufficient_resources", True),
    ("Comfy resource admission was rejected: interactive_first: a waiting chat takes this provider's next slot",
     "interactive_first", True),
    ("Comfy resource admission was rejected: provider_cost_quota_exceeded:openai", "provider_cost_quota_exceeded",
     False),
    ("Comfy resource admission was rejected: request_id_is_terminal", "request_id_is_terminal", False),
    ("Comfy resource admission was rejected: host_capacity_exceeded: request exceeds current linux capacity; "
     "requested=9 capacity=1 bytes", "host_capacity_exceeded", False),  # Larger than the machine: no wait helps.
    ("Comfy resource admission was rejected: C:\\Users\\someone said no", "unknown", False),
])
def test_the_reason_token_is_fixed_and_says_whether_waiting_can_change_it(words, token, waits):
    assert fab.admission_reason(words) == token
    assert (token.split(":", 1)[0] in fab.ADMISSION_WAITS) is waits


# F2: a crash in a job tool ------------------------------------------------------------------------------------------

def test_a_crash_in_a_job_tool_is_failed_with_its_type_name_never_refused(tmp_path):
    def service(principal, capability, payload, timeout):
        if payload.get("action") == "instances":
            return {"instances": [{"instance_id": "comfy-a"}]}
        return {"nodes": [{"class_type": "SaveImage", "bad": {1, 2}}]}  # Not JSON: json.dumps raises TypeError.
    seen = []
    server = _server(tmp_path, service, None, lambda *asked: True, seen)
    answer = server._image_nodes({"query": "image", "exact": False})
    assert answer == {"content": [{"type": "text", "text": tools.TOOL_FAILED}], "isError": True}
    (row,) = [row for kind, row in seen if kind == tools.NODES_ROW]
    assert row["outcome"] == "failed" and row["error"] == "TypeError" and "refused" not in json.dumps(row)


# B through the real directory: the same id asked again after a refused admission -----------------------------------

def _real_directory(tmp_path):
    """The real ComfySupervisorDirectory with test_comfy_private_supervisor.py's stand-in child (FAKE_COMFY, a small
    HTTP server answering /system_stats) and its _authorities (real containment and lifecycle), and the optional
    runtime's real holds over test_optional_comfy_runtime.py's selection stand-in (no release selected)."""
    from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory

    from .test_comfy_private_supervisor import FAKE_COMFY, _authorities

    def make(broker, _root):
        source = tmp_path / "comfy-source"
        source.mkdir(exist_ok=True)
        (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
        containment, lifecycle = _authorities(tmp_path)
        directory = ComfySupervisorDirectory(
            source_root=source, state_root=tmp_path / "comfy-state", cache_root=tmp_path / "cache",
            log_root=tmp_path / "logs", containment=containment, lifecycle=lifecycle,
            python_executable=sys.executable, resource_broker=broker, require_linux=False)
        directory.configure_optional_releases(SimpleNamespace(
            root=tmp_path / "selection", component_root=tmp_path / "base", selected=lambda component: None,
            pack_manager_factory=None))
        return directory
    return make


def _held(tmp_path):
    from agent_rocko.native_component_usage import NativeComponentInUse, native_component_mutation_guard
    try:
        with native_component_mutation_guard(tmp_path / "selection", "omni.comfyui"):
            return False
    except NativeComponentInUse:
        return True


def test_a_refused_then_admitted_start_through_the_real_directory_is_one_ready_instance_and_one_clean_stop(
        tmp_path, rows, monkeypatch):
    from .test_comfy_private_supervisor import _managed_port
    port = _managed_port()
    monkeypatch.setattr(fab, "_free_port", lambda listed: port)
    world = _fabric(tmp_path, fails=1, directory=_real_directory(tmp_path))  # Refuses the first look only.
    instance, how = _start(world, bound=60.0)
    assert how == "started", (instance, how)
    (row,) = _starts(rows)
    assert row["outcome"] == "ready" and row["tries"] == 2, row
    assert row["gpu_uuid"] == BIG and row["budget_mb"] == 20000 - 1024  # The saved launch's card and budget.
    (owned,) = fab._read_started(fab._comfy_started_path(world.fabric, WORKFLOW))["instances"]
    worker = "comfyui." + owned["instance_id"]
    directory = world.directory
    assert directory.lifecycle.get(worker).state == "ready"
    assert world.broker.snapshot()["active_count"] == 1 and world.broker.snapshot()["active_process_count"] == 1
    assert len(directory.containment.active(component_id=worker)) == 1
    assert _held(tmp_path)  # The optional runtime's hold, taken by each try's acquire.

    assert fab.stop_workflow_comfy(world.fabric, WORKFLOW, "accepted") >= 0  # The workflow's end: the one stop.
    assert world.broker.snapshot()["active_count"] == 0 and world.broker.snapshot()["active_process_count"] == 0
    assert directory.containment.active() == ()
    assert not _held(tmp_path)  # No hold left, though two tries acquired it.
    assert [r["stopped_by"] for kind, r in rows if kind == fab.COMFY_STOP_ROW] == ["workflow_end:accepted"]


# Fix round 1 -----------------------------------------------------------------------------------------------------

def _end_during_wait(world, after=0.3):
    """The workflow's end, as _end_record marks it (under the owners' lock), while the starter waits."""
    def end():
        record = fab._comfy_started_path(world.fabric, WORKFLOW)
        with fab._Flock(world.fabric, fab.COMFY_OWNERS_LOCK):
            owned = fab._read_started(record)
            owned.update(ended="blocked", ended_at_ns=time.time_ns(), instances=[])
            fab._write_started(record, owned)
    timer = threading.Timer(after, end)
    timer.start()
    return timer


def test_the_workflow_ending_during_the_wait_ends_the_tries_and_no_start_is_asked_again(tmp_path, rows, monkeypatch):
    monkeypatch.setattr(fab, "ADMISSION_FIRST_WAIT", 1.0)
    world = _fabric(tmp_path, fails=99)
    timer = _end_during_wait(world)  # At 0.3 s: inside the first wait (1 s).
    instance, how = _start(world)
    timer.join()
    assert (instance, how) == (None, "stopped")
    assert world.directory.tries == 1  # No second service call: nothing would own what it started.
    (row,) = _starts(rows)
    assert row["ended_by"] == "workflow_ended" and row["tries"] == 1


def test_a_row_lost_during_the_wait_of_a_live_workflow_is_named_before_the_next_try(tmp_path, rows, monkeypatch):
    monkeypatch.setattr(fab, "ADMISSION_FIRST_WAIT", 1.0)
    world = _fabric(tmp_path, fails=1)
    record = fab._comfy_started_path(world.fabric, WORKFLOW)

    def lose():  # The row goes during the wait; the workflow stays live (no "ended").
        with fab._Flock(world.fabric, fab.COMFY_OWNERS_LOCK):
            owned = fab._read_started(record)
            owned["instances"] = []
            fab._write_started(record, owned)
    named_at_second_try = []
    real = world.service

    def service(principal, capability, payload, timeout):
        if payload.get("action") == "start" and world.directory.tries == 1:
            named_at_second_try.append([item["instance_id"] for item in fab._read_started(record)["instances"]])
        return real(principal, capability, payload, timeout)
    world.service = service
    timer = threading.Timer(0.3, lose)
    timer.start()
    instance, how = _start(world)
    timer.join()
    assert how == "started" and world.directory.tries == 2
    ours = world.directory.started[0].instance_id
    assert named_at_second_try == [[ours]]  # Named again BEFORE the second start was asked.


class _Connection:
    def __init__(self, error):
        self.error = error

    def poll(self, identity):
        if self.error is not None:
            raise self.error
        return None


def test_a_crash_after_the_submit_cancels_the_image_then_says_failed_with_its_type(tmp_path):
    from .test_job_tools_4a import PLAN, Service
    service, seen = Service(forever=True), []
    server = _server(tmp_path, service, None, lambda *asked: True, seen)
    answer = server._image_generate({"plan": PLAN, "file": "images/hero.png"}, _Connection(OSError("gone")), 1)
    assert answer["content"][0]["text"] == tools.TOOL_FAILED
    assert service.submitted and service.cancelled == service.submitted  # Never left running.
    (row,) = [row for kind, row in seen if kind == tools.ROW]
    assert row["outcome"] == "failed" and row["error"] == "OSError" and row["cancel_sent"] is True


def test_a_crash_inside_a_service_call_keeps_failed_and_gives_the_row_its_type(tmp_path):
    from .test_job_tools_4a import PLAN, Service

    class Crashing(Service):
        def __call__(self, principal, capability, payload, timeout):
            if payload.get("action") in ("node_search", "wait"):
                raise ZeroDivisionError("a message never shown")
            return super().__call__(principal, capability, payload, timeout)
    service, seen = Crashing(), []
    server = _server(tmp_path, service, None, lambda *asked: True, seen)
    server._image_nodes({"query": "image", "exact": False})
    answer = server._image_generate({"plan": PLAN, "file": "images/hero.png"}, _Connection(None), 1)
    assert answer["content"][0]["text"] == tools.FAILED and service.cancelled == service.submitted
    nodes, image = [row for kind, row in seen if kind == tools.NODES_ROW], [row for kind, row in seen if kind == tools.ROW]
    assert nodes[0]["outcome"] == "failed" and nodes[0]["error"] == "ZeroDivisionError"
    assert image[0]["outcome"] == "failed" and image[0]["error"] == "ZeroDivisionError"
    assert "never shown" not in json.dumps(seen)


# STEP1-E part 4: one counted row per refused start ------------------------------------------------------------------

def _logged_world(tmp_path, *, fails):
    """The real registry (with the real application-service audit sink, cli._application_service_audit_sink) over the
    real comfy bindings and the real directory and supervisor (_real_directory), the real broker and pressure guard;
    the sink and the supervisor write into one real OperationDebugLog."""
    from agent_rocko.cli import _application_service_audit_sink
    from agent_rocko.operation_debug_log import OperationDebugLog
    log = OperationDebugLog(tmp_path / "oplog")
    world = _fabric(tmp_path, fails=fails, directory=_real_directory(tmp_path))
    world.directory.operation_log = log
    (tmp_path / "rt2").mkdir()
    runtime, _ = _runtime(tmp_path / "rt2", 18391)
    registry = build_application_service_registry(build_comfy_application_service_bindings(
        runtime, supervisors=world.directory), audit_sink=_application_service_audit_sink(log))
    return world, registry, log


def _ask_start(registry, port):
    return registry.invoke("comfy.manage", _manage_context(), {
        "action": "start", "dry_run": False, "configuration": {"instance_id": "job-comfy-0123456789abcdef",
                                                               "port": port}})


def _counted(log):
    from agent_rocko.log_failure import failure_of
    rows = log.tail(limit=1000)
    return rows, [(row["event_type"], failure_of(row)) for row in rows if failure_of(row) is not None]


def test_a_refused_start_through_the_service_counts_once_on_the_service_s_row_and_the_supervisor_says_not_now(
        tmp_path, rows):
    from .test_comfy_private_supervisor import _managed_port
    world, registry, log = _logged_world(tmp_path, fails=99)
    refused = _ask_start(registry, _managed_port())
    assert not refused.ok and refused.error_code == "comfy.admission_refused"
    logged, counted = _counted(log)
    assert [(event, block["kind"], block["code"]) for event, block in counted] == [
        ("capability.invoke.rejected", "resource", "comfy.admission_refused")], counted
    (row,) = [row for row in logged if row["event_type"].startswith("comfy.worker.")]
    assert row["event_type"] == "comfy.worker.start_not_now" and row["outcome"] == "not_now"
    assert row["level"] == "INFO"
    assert row["details"] == {"reason": "host_pressure_unknown", "waits_can_change": True}  # No message text.
    assert "admission was rejected" not in json.dumps(row) and "observation=" not in json.dumps(row)


def test_a_start_that_fails_otherwise_counts_on_the_supervisor_s_row_with_its_class_and_fixed_words(
        tmp_path, rows, monkeypatch):
    from .test_comfy_private_supervisor import _managed_port
    world, registry, log = _logged_world(tmp_path, fails=0)
    monkeypatch.setattr(ComfyPrivateSupervisor, "_port_available", lambda self: False)  # The real "port occupied".
    failed = _ask_start(registry, _managed_port())
    assert not failed.ok and failed.error_code == "comfy.lifecycle_failed"
    logged, counted = _counted(log)
    supervisor = [block for event, block in counted if event == "comfy.worker.start_failed"]
    assert supervisor == [{"kind": supervisor[0]["kind"], "code": "comfy.worker_start_failed",
                           "words": "A private ComfyUI process could not be started.", "facts": {}}], counted
    (row,) = [row for row in logged if row["event_type"] == "comfy.worker.start_failed"]
    assert row["details"]["failure"]["error_class"] == "ComfySupervisorError"
    assert [event for event, block in counted if event != "comfy.worker.start_failed"] == [
        "capability.invoke.rejected"], counted  # Found: the service's row counts it too (told to the auditor).
    assert world.broker.snapshot()["active_count"] == 0  # The admitted lease went back with the failed start.


@pytest.mark.parametrize("reason, word, waits", [
    ("host_pressure_cpu: wait for CPU headroom; domain=windows busy=93%", "host_pressure_cpu", True),
    ("exclusive_workspace_conflict:self-build-candidate-x", "exclusive_workspace_conflict", True),
    ("unknown_vram_device: GPU-1", "unknown_vram_device", False),
    ("request_id_is_terminal", "request_id_is_terminal", False),
    ("something new: words", comfy_private_supervisor.ADMISSION_FALLBACK, False),
    ("", comfy_private_supervisor.ADMISSION_FALLBACK, False)])
def test_the_not_now_row_names_only_a_known_reason_word(reason, word, waits):
    error = comfy_private_supervisor.ComfyAdmissionRefused(reason)
    assert comfy_private_supervisor.admission_details(error) == {"reason": word, "waits_can_change": waits}


@pytest.mark.parametrize("fault", ["details", "write"])
def test_a_row_that_cannot_be_built_or_written_never_masks_the_refusal_or_skips_the_cleanup(
        tmp_path, rows, monkeypatch, fault):
    """STEP1-E fix round (E1): the failed start's row is guarded. Its details builder raising, or the log's write
    raising (OperationDebugLog.emit raises to its caller), still gives the caller the start's own refusal, and the
    cleanup after the row runs: the worker's lifecycle record is stopped and nothing is held."""
    from agent_rocko.operation_debug_log import OperationDebugLogError
    from .test_comfy_private_supervisor import _managed_port
    world, registry, log = _logged_world(tmp_path, fails=99)
    if fault == "details":
        def broken(error):
            raise RuntimeError("details builder broke")
        monkeypatch.setattr(comfy_private_supervisor, "admission_details", broken)
    else:
        real_emit = log.emit

        def emit(**row):
            if str(row.get("event_type", "")).startswith("comfy.worker."):
                raise OperationDebugLogError("disk full")
            return real_emit(**row)
        monkeypatch.setattr(log, "emit", emit)
    refused = _ask_start(registry, _managed_port())
    assert not refused.ok and refused.error_code == "comfy.admission_refused"  # The start's own error, unmasked.
    worker = "comfyui.job-comfy-0123456789abcdef"
    assert world.directory.lifecycle.get(worker).state == "stopped"  # The cleanup after the row ran.
    assert world.directory.containment.active() == () and world.broker.snapshot()["active_count"] == 0
    logged = [row for row in log.tail(limit=1000) if row["event_type"].startswith("comfy.worker.")]
    if fault == "details":
        (row,) = logged
        assert row["event_type"] == "comfy.worker.start_not_now"
        assert row["details"] == {"reason": "admission_refused", "waits_can_change": False}  # The fixed fallback.
    else:
        assert logged == []


class _ExitError(RuntimeError):
    """A start error that carries a typed integer exit code as a field."""

    def __init__(self, message, returncode):
        super().__init__(message)
        self.returncode = returncode


@pytest.mark.parametrize("error, facts", [
    (FileNotFoundError(2, "No such file or directory", "/opt/agent-rocko/private/bin/python3"), {}),
    (_ExitError("launcher /opt/agent-rocko/private/run.sh ended", 3), {"returncode": 3})])
def test_a_failed_start_s_row_holds_its_class_never_its_message(tmp_path, rows, monkeypatch, error, facts):
    """STEP1-E fix round (E2): the start_failed row's details are the declared block only (kind, code, the error's
    class, fixed words, and an integer exit code when the error carries one as a field): nothing of the message."""
    from .test_comfy_private_supervisor import _managed_port
    world, registry, log = _logged_world(tmp_path, fails=0)

    def broken(self):
        raise error
    monkeypatch.setattr(ComfyPrivateSupervisor, "_port_available", broken)
    assert not _ask_start(registry, _managed_port()).ok
    (row,) = [row for row in log.tail(limit=1000) if row["event_type"].startswith("comfy.worker.")]
    assert row["event_type"] == "comfy.worker.start_failed"
    assert row["details"] == {"failure": {"kind": row["details"]["failure"]["kind"],
                                          "code": "comfy.worker_start_failed",
                                          "error_class": type(error).__name__, "facts": facts,
                                          "words": "A private ComfyUI process could not be started."}}, row["details"]
    assert "/opt/agent-rocko" not in json.dumps(row["details"]) and "No such file" not in json.dumps(row["details"])


class _FailingBridge:
    """A bridge whose credential revoke fails (the store unreachable), so _revoke_bridge writes its own failure row."""

    def environment(self, instance_id, generation, root):
        return {}

    def revoke(self, instance_id, generation):
        raise OSError("credential store unreachable")


def test_no_log_write_of_the_supervisor_can_mask_a_start_s_error_or_skip_its_cleanup(tmp_path, rows, monkeypatch):
    """STEP1-E fix round (E3): every row this supervisor writes is written through _log, which never raises on a
    write failure. Here the bridge's revoke fails (its own failure row) and every comfy row's write fails: the caller
    still gets the start's own refusal and the cleanup runs to its end."""
    from agent_rocko.operation_debug_log import OperationDebugLogError
    from .test_comfy_private_supervisor import _managed_port
    world, registry, log = _logged_world(tmp_path, fails=99)
    world.directory.bridge = _FailingBridge()
    real_emit, refused_writes = log.emit, []

    def emit(**row):
        if str(row.get("event_type", "")).startswith("comfy."):
            refused_writes.append(row["event_type"])
            raise OperationDebugLogError("disk full")
        return real_emit(**row)
    monkeypatch.setattr(log, "emit", emit)
    refused = _ask_start(registry, _managed_port())
    assert not refused.ok and refused.error_code == "comfy.admission_refused"
    assert refused_writes[:2] == ["comfy.bridge.credential_revoke_failed", "comfy.worker.start_not_now"], refused_writes
    assert world.directory.lifecycle.get("comfyui.job-comfy-0123456789abcdef").state == "stopped"
    assert world.directory.containment.active() == () and world.broker.snapshot()["active_count"] == 0
