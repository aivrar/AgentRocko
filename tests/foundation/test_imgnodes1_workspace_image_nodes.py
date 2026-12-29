"""imgnodes1: application.workspaces.image_nodes (discovery 129), the job tool image_nodes' read for a mediated worker.

The tool is the one the real catalog projects, called through its registered handler into the real workspaces.read
service, with the stand-in ComfyUI services and the step of the mediated image tool's own test
(self_build_tests/test_workspace_image_generate). Its words and arguments are the job tool's _NODES, its read is the
job tool's own (job_tool_server.read_nodes), and a ComfyUI that is not running is started by the same shared start."""
import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import job_tool_server as jobs
from agent_rocko import mediated_application_services as mas
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.harness_routing import HarnessRoutingPolicy, default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.self_build_tests import test_workspace_image_generate as image
from agent_rocko.workspace_task_tools import (IMAGE_TOOLS, WORKSPACE_TASK_REQUESTS, excluded_workspace_task_tools,
                                              workspace_task_request)

NODES = "application.workspaces.image_nodes"
GENERATE = "application.workspaces.image_generate"
SCHEMA = {"class": "KSampler", "inputs": {"seed": ["INT", {}]}, "outputs": ["LATENT"]}


class NodesComfy(image.StandInComfy):
    """The stand-in ComfyUI also answers node_search, as comfy.manage does, and writes down what it was asked."""

    def __init__(self):
        super().__init__()
        self.searches, self.found = [], [SCHEMA]

    def manage(self, context, payload):
        if payload["action"] != "node_search":
            return super().manage(context, payload)
        self.calls.append("manage.node_search")
        self.searches.append({key: payload[key] for key in ("instance_id", "query", "exact", "include_schema",
                                                             "limit")})
        return {"nodes": list(self.found), "has_more": False}


@pytest.fixture
def step(monkeypatch):
    case = image.WorkspaceImageGenerateTests("test_only_from_discovery_128")
    case.setUp()
    comfy = NodesComfy()
    case.comfy = comfy
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings)
    services = build_workspace_experiment_application_service_bindings(case.authority, fabric=case.fabric)
    case.registry = build_application_service_registry(services + comfy.bindings())
    case.fabric._application_services = case.registry
    rows = []
    monkeypatch.setattr(fab, "_tool_row", lambda kind, row: rows.append((kind, dict(row))))
    case.rows = rows
    yield case
    case.doCleanups()


def _tools(registry, version, capabilities=("workspaces.read", "workspaces.manage")):
    tools = MediatedToolRegistry()
    application_service_tool_catalog(registry, principal_id="capsule/worker-1", allowed_capability_ids=capabilities,
                                     discovery_version=version).register_into(tools)
    tools.seal()
    return tools


def _call(case, arguments, binding=image.BINDING, version=129, tool=NODES, cancellation=None):
    entry = _tools(case.registry, version)._entries[tool]
    checked = entry.validate_arguments(arguments)
    return entry.handler(MediatedToolContext(
        workspace_root=Path("."), operation_id=image.OPERATION, workload_id=image.WORKLOAD,
        invocation_id="invocation-" + hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).hexdigest()[:16],
        lease_id="lease-1", fencing_token=1, started_at_ns=1, routing_binding=binding,
        cancellation=cancellation), checked)["result"]


def _refused(case, arguments):
    with pytest.raises(ApplicationServiceError) as caught:
        _call(case, arguments)
    return str(caught.value)


def test_the_default_policy_is_2_154_0_and_binds_discovery_129():
    policy = default_harness_routing_policy()
    assert policy.version == "2.170.0"  # 2.154.0 still binds 129.
    binding = policy.bind("chat", ModelRoute("fixture", "http://127.0.0.1:1234", "fixture"), core_system_prompt="C")
    from dataclasses import replace
    assert tool_discovery_version_for_binding(binding) == 145
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.154.0")) == 129
    shipped = Path(__file__).resolve().parents[2] / "config/product/harness-library/recursive-phase-dispositions.json"
    assert json.loads(shipped.read_text(encoding="utf-8"))["routing_policy"]["version"] == policy.version


def test_the_tool_is_the_job_tool_s_own_words_and_arguments_from_129_only(step):
    tools = _tools(step.registry, 129)
    entry = tools._entries[NODES]
    assert entry.definition.effect == "read_only" and not entry.definition.approval_required
    assert "workspace.task.effect" not in entry.definition.required_authorities  # A read: no write is spent.
    assert entry.definition.description == jobs._NODES["description"]
    schema = entry.definition.argument_schema
    assert {key: schema["properties"][key] for key in ("query", "exact")} == jobs._NODES["inputSchema"]["properties"]
    assert list(schema["required"]) == ["experiment_id", "query"] and schema["additionalProperties"] is False
    assert NODES not in _tools(step.registry, 128)._entries
    assert GENERATE in _tools(step.registry, 128)._entries


def test_image_generate_carries_the_recipe_words_from_129_and_is_unchanged_before():
    words = WORKSPACE_TASK_REQUESTS[GENERATE]["description"]
    assert workspace_task_request(GENERATE, discovery_version=128)["description"] == words
    assert workspace_task_request(GENERATE, discovery_version=129)["description"] == words + " " + jobs.RECIPE_WORDS
    assert jobs.RECIPE_WORDS in jobs._NODES["description"]  # The node read carries them too, as the job tool's does.


def test_older_catalogs_keep_their_digests():
    assert not IMAGE_TOOLS & set(mas._WORKSPACE_MANAGE_VALIDATION["typed_aliases"].values())
    assert workspace_task_request(NODES, discovery_version=128) == WORKSPACE_TASK_REQUESTS[NODES]


def test_a_call_reads_the_live_schemas_by_the_job_tool_s_read_and_writes_one_row(step):
    answer = _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler", "exact": True})
    assert answer["nodes"] == [SCHEMA] and answer["more_matched"] is False and "message" not in answer
    assert step.comfy.searches == [{"instance_id": "i-1", "query": "KSampler", "exact": True, "include_schema": True,
                                    "limit": jobs.NODES_LIMIT}]
    kind, row = step.rows[-1]
    assert kind == "workspace_tools.image_nodes" and row["outcome"] == "read" and row["nodes"] == 1
    assert step.comfy.count("submit") == 0 and step.grant.submits == 0  # A read: nothing submitted, nothing asked.
    _call(step, {"experiment_id": image.EXPERIMENT, "query": "Loader"})
    assert step.comfy.searches[-1]["exact"] is False


def test_a_long_answer_is_cut_as_the_job_tool_cuts_it(step):
    step.comfy.found = [{"class": f"Node{number}", "text": "x" * 4000} for number in range(10)]
    answer = _call(step, {"experiment_id": image.EXPERIMENT, "query": "Node"})
    assert answer["more_matched"] is True and answer["message"] == jobs.MORE_NODES
    assert len(json.dumps({"nodes": answer["nodes"], "more_matched": True},
                          separators=(",", ":"))) <= jobs.MAX_NODES_ANSWER_CHARS
    assert 0 < len(answer["nodes"]) < 10


def test_a_comfyui_that_is_not_running_is_started_by_the_shared_start(step, monkeypatch):
    step.comfy.running = False
    started = []

    def start(bound, find, stopping):
        started.append(bound)
        step.comfy.running = True
        return find(), "started"
    monkeypatch.setattr(fab, "comfy_starter", lambda *args: (start, lambda instance: True))
    answer = _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler"})
    assert answer["nodes"] == [SCHEMA] and len(started) == 1 and started[0] > jobs.SERVICE_CALL_SECONDS
    assert step.rows[-1][1]["comfy_start"] == "started"


def test_without_a_workflow_a_stopped_comfyui_gets_the_job_tool_s_words(step):
    step.comfy.running = False
    assert jobs.NOT_RUNNING in _refused(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler"})
    assert step.comfy.searches == [] and step.rows[-1][1]["outcome"] == "not_running"


def test_no_step_identity_reads_nothing(step):
    with pytest.raises(ApplicationServiceError) as caught:
        _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler"}, binding=None)
    assert jobs.NEEDS_FULL_AUTO in str(caught.value) and step.comfy.calls == []


def test_a_bad_query_gets_the_job_tool_s_own_words(step):
    words = _refused(step, {"experiment_id": image.EXPERIMENT, "query": "bad\x07query"})
    assert "query must be printable text" in words and step.comfy.searches == []
    with pytest.raises(ValueError, match="unexpected fields"):
        _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler", "plan": {}})


def test_offered_with_the_picture_tool_only():
    grant = {"options": {"experiment_id": image.EXPERIMENT, "editable_paths": ["images/hero.png"], "commands": [],
                         "max_writes": 2, "max_runs": 0}}
    assert NODES not in excluded_workspace_task_tools(grant, discovery_version=129)
    grant["options"].update(editable_paths=[], max_writes=0, max_runs=1,  # A test-only grant: no picture to make.
                            commands=[{"runtime": "python", "arguments": ["-m", "pytest"], "timeout_seconds": 60}])
    assert {NODES, GENERATE} <= excluded_workspace_task_tools(grant, discovery_version=129)
    assert NODES in excluded_workspace_task_tools(None, discovery_version=129)  # A reviewer or a step with no task.
    assert excluded_workspace_task_tools(None, discovery_version=128) == frozenset()  # Older catalogs as before.


# Fix round (Codex) ---------------------------------------------------------------------------------------------------
def test_the_generic_workspaces_read_tool_cannot_reach_the_node_read(step):
    """(1) The action answers only through its typed tool, which a step is offered only with the picture tool."""
    payload = {"action": "experiment_image_nodes", "experiment_id": image.EXPERIMENT, "query": "KSampler"}
    with pytest.raises(Exception) as caught:
        _call(step, {"payload": payload}, tool="application.workspaces.read")
    assert "it is not a workspaces.read action" in str(caught.value)
    assert step.comfy.calls == [] and step.rows == []  # Nothing asked of ComfyUI, nothing started.


def test_a_stop_before_the_lookup_reads_nothing(step):
    """(2) A step already stopped is refused by the tool host before the service; the read itself checks again
    before its instance lookup (read_nodes, shared with the job tool)."""
    import threading
    stop = threading.Event()
    stop.set()
    with pytest.raises(RuntimeError, match="cancelled"):
        _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler"}, cancellation=stop)
    assert step.comfy.calls == []
    asked, row = [], {}

    class Images:
        def nodes(self, *args):
            asked.append("nodes")
    with pytest.raises(jobs.ImageRefused) as caught:
        jobs.read_nodes(Images(), {"query": "KSampler"}, row, ready=lambda timeout: asked.append("ready") or "i-1",
                        clock=lambda: 0.0, deadline=60.0, stopped=lambda: True)
    assert caught.value.words == jobs.STOPPED and asked == []


def test_a_stop_after_the_lookup_makes_no_node_search(step):
    """(2) ... and again before the node search."""
    import threading
    stop = threading.Event()
    real = step.comfy.manage

    def manage(context, payload):
        answer = real(context, payload)
        if payload["action"] == "instances":
            stop.set()  # The step ends while the lookup is answered.
        return answer
    step.comfy.manage = manage
    step.registry = image.build_application_service_registry(
        image.build_workspace_experiment_application_service_bindings(step.authority, fabric=step.fabric)
        + (image.ApplicationServiceBinding("comfy.manage", manage, image._status("comfy.manage")),)
        + step.comfy.bindings()[1:])
    step.fabric._application_services = step.registry
    with pytest.raises(ApplicationServiceError) as caught:
        _call(step, {"experiment_id": image.EXPERIMENT, "query": "KSampler"}, cancellation=stop)
    assert jobs.STOPPED in str(caught.value)
    assert step.comfy.calls == ["manage.instances"] and step.comfy.searches == []


LEAKY = {"class_type": "LeakyLoader", "display_name": "Loader at C:\\Users\\me\\ComfyUI",
         "description": "Reads /home/me/models/x.ckpt from http://192.168.1.5:8188/view, or localhost:8188.",
         "search_aliases": ["\\\\nas\\share\\models"], "category": "loaders",
         "input_schema": {"/opt/comfy/extra": ["STRING", {"default": "checkpoints/sd15.safetensors",
                                                         "tooltip": "see file:///etc/comfy.yaml or [::1]:8188"}]}}


def _no_host(text):
    for leak in ("C:\\", "/home/", "192.168", "localhost", "\\\\nas", "/opt/", "file:", "[::1]", "Users"):
        assert leak not in text, leak


def test_host_paths_and_addresses_are_cleaned_from_the_mediated_answer(step):
    """(3) Every returned string and mapping key; a relative model name stays as it is."""
    step.comfy.found = [LEAKY]
    answer = _call(step, {"experiment_id": image.EXPERIMENT, "query": "Leaky"})
    text = json.dumps(answer)
    _no_host(text)
    node, = answer["nodes"]
    assert node["class_type"] == "LeakyLoader" and node["category"] == "loaders"
    assert node["description"] == "Reads [path] from [address], or [address]."
    assert node["input_schema"] == {"[path]": ["STRING", {"default": "checkpoints/sd15.safetensors",
                                                          "tooltip": "see [address] or [address]"}]}


def test_the_cli_job_tool_s_image_nodes_is_cleaned_by_the_same_read(tmp_path):
    """(3) The CLI job tool returned these strings as they were before; it shares read_nodes, so it is cleaned too
    (a real bridge child, as test_job_tools_4a's own node test)."""
    from . import test_job_tools_4a as job
    with job._server(tmp_path, job.Service(nodes=[LEAKY])) as server:
        client = job._client(server)
        try:
            error, words = job._tool(client, "image_nodes", {"query": "Leaky"})
        finally:
            client.close()
    assert not error and json.loads(words)["nodes"][0]["description"] == "Reads [path] from [address], or [address]."
    _no_host(words)


def test_rocko_s_chat_catalog_leaves_the_node_read_out(tmp_path):
    """Trace: Rocko's chat catalog (built without a workspace task) holds workspaces.read at 129. The node read can
    only answer that it needs Full auto there, so the chat leaves it out by the same exclusion; a frozen 128 chat's
    catalog is unchanged (the exclusion leaves out nothing before 129)."""
    from agent_rocko.application_services import ApplicationCapabilityStatus, ApplicationServiceDefinition
    from agent_rocko.application_services import ApplicationServiceRegistry
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    import time
    from agent_rocko.model_tool_contracts import ModelToolCall
    worker = _ToolExecutor((("", (ModelToolCall("a", "tool_schema", {"tool_id": "application.workspaces.image_nodes"}),
                                  ModelToolCall("b", "tool_schema", {"tool_id": "application.workspaces.file"}))),
                            ("Done.", ()), ("Done.", ()), ("Done.", ())))
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    services = ApplicationServiceRegistry()
    for capability, scope in (("system.health", "system:read"), ("workspaces.read", "workspaces:read")):
        services.declare(ApplicationServiceDefinition(capability, f"Test {capability}.", required_scopes=(scope,)))
        services.bind(capability, lambda context, payload: {}, lambda capability=capability: ApplicationCapabilityStatus(
            capability, "available", "ready", "verified", True, observed_at_unix_ns=time.time_ns()))
    services.freeze()
    fabric.reconcile_capabilities(services)
    assert fabric.chat(capsule_id="rocko", request_id="nodes-trace", prompt="Hello.")["status"] == "completed"
    answers = {message.tool_call_id: message.content for request in worker.requests for message in request.messages
               if message.role == "tool"}
    assert set(answers) >= {"a", "b"}, [[(m.role, m.content[:200]) for m in r.messages[1:]] for r in worker.requests]
    assert '"experiment_id"' in answers["b"]  # The chat holds workspaces.read: its file tool's schema is there.
    assert '"query"' not in answers["a"] and "Read the live ComfyUI node schemas" not in answers["a"]
