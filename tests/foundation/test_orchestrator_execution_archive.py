from __future__ import annotations

import json
import hashlib
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.chat_tool_server import ChatToolServer
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.execution_archive_sources import canonical_bytes
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_contracts import MediatedToolApproval, MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from tests.foundation.test_execution_archive_sources import _run
from tests.foundation.test_mediated_application_services import _chat_binding
from tests.foundation.test_mediated_tool_execution import _budget, _environment, _ScriptedProvider, _turn_runner
from tests.foundation.test_orchestrator_fabric import (
    _create_route_bound_capsule, _EvidenceReviewerExecutor, _Executor, _fabric,
    _ModelRouteResolver, _route_execution_fabric,
)


def test_published_execution_examples_drive_real_scoped_exact_recall(fixture):
    from agent_rocko.api_contracts import load_api_examples

    _, invoke, _ = fixture
    examples = {row["id"]: row for row in load_api_examples()["examples"]}

    def payload(suffix, **actual):
        fields = {**examples["history-execution-" + suffix]["query"], **actual}
        for key in ("limit", "offset"):
            if key in fields:
                fields[key] = int(fields[key])
        return fields

    caller = "capsule/capsule-tool-worker"
    assert invoke(caller, **payload("refresh", operation_id="operation-tool-1")).status == 200
    found = invoke(caller, **payload("search", operation_id="operation-tool-1", selector="result"))
    assert found.status == 200 and len(found.result["hits"]) == 1
    hit = found.result["hits"][0]
    read = invoke(caller, **payload("recall", record_id=hit["record_id"]))
    assert read.status == 200 and read.result["next_offset"] is None
    assert hashlib.sha256(read.result["content"].encode()).hexdigest() == hit["content_sha256"]
    status = invoke(caller, **payload("status"))
    assert status.status == 200 and status.result["coverage_complete"] is False


@pytest.fixture
def fixture(tmp_path):
    fabric = _fabric(tmp_path)
    _run(_active_tool_environment(fabric, tmp_path))
    invoke = _history_client(fabric)
    schema = json.loads((Path(__file__).resolve().parents[2] / "contracts/product/execution-archive.schema.json").read_text())
    validator = Draft202012Validator(schema)

    for _ in range(5):
        response = invoke("capsule/rocko", action="refresh_execution")
        assert response.status == 200
        # Service results are frozen mappings; JSON round trip restores JSON arrays.
        from agent_rocko.contract_spine.json_value import thaw_json_value
        validator.validate(thaw_json_value(response.result))
    return fabric, invoke, validator


def _active_tool_environment(fabric, tmp_path):
    fabric.create_capsule(capsule_id="capsule-tool-worker", parent_capsule_id="rocko", capsule_kind="worker",
        origin="user", name="Private worker", objective="Archive receipt test", isolation_level="logical",
        project_ids=(), capability_ids=("history.read",), can_create_children=False, max_descendant_depth=0,
        command_id="archive-worker-create")
    scratch = tmp_path / "tool-fixture"
    scratch.mkdir()
    env = _environment(scratch)
    broker = GlobalResourceBroker(tmp_path / "archive-broker.sqlite3", _budget())
    request = env.graph.snapshot().graph.items[0].request
    graph = DurableOperationGraphAuthority(fabric.event_store, fabric.artifact_store, session=env.graph.session,
        operation_id=request.operation_id, resource_broker=broker)
    snap = graph.create(GlobalWorkGraph(1, "archive-service-graph", 1, (GlobalScheduledWork(request),)),
        owner_capsule_id="rocko", created_at_ns=env.now_ns, command_id="archive-service-create").snapshot
    snap = graph.admit_ready(expected_operation_revision=snap.revision, now_ns=env.now_ns + 1,
                            command_id="archive-service-admit").snapshot
    snap = graph.transition_workload(request.workload_id, "running", expected_operation_revision=snap.revision,
        expected_workload_attempt=1, observed_at_ns=env.now_ns + 2, command_id="archive-service-run").snapshot
    workload = snap.workloads[0]
    return replace(env, event_store=fabric.event_store, artifact_store=fabric.artifact_store, broker=broker,
                   graph=graph, lease_id=workload.lease_id, fencing_token=workload.fencing_token)


def _history_client(fabric):
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))

    def invoke(caller, **payload):
        context = ApplicationServiceContext("archive-service-request", ApplicationPrincipal.internal(caller, ("history:read",)))
        return registry.invoke("history.read", context, payload)

    return invoke


def test_production_plan_outputs_are_searchable_and_recallable(tmp_path):
    worker_text = "Published worker evidence"
    worker = _Executor("resolved.worker", "worker-model", worker_text, 18111)
    reviewer = _EvidenceReviewerExecutor()
    fabric, _, _, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({
        "model-route:worker": worker, "model-route:reviewer": reviewer,
    }))
    workloads = []
    for role in ("worker", "reviewer"):
        _create_route_bound_capsule(fabric, capsule_id=f"archive-{role}", capsule_kind=role,
                                    model_route_ref=f"model-route:{role}")
        workloads.append({"workload_id": role, "capsule_id": f"archive-{role}", "role": role,
                          "routing_phase": f"operation.repository-analysis.{role}",
                          "prompt": "Produce or independently verify evidence.", "max_output_tokens": 256,
                          "depends_on": ["worker"] if role == "reviewer" else []})
    operation_id = "publish-archive-test"
    fabric.create_operation(operation_id=operation_id, owner_capsule_id="rocko", workloads=workloads,
                            attached_client_ids=(), command_id="create-publish-archive-test")
    plan = fabric._operation_plan(operation_id)
    assert plan["schema_version"] == 3
    assert plan["routing_policy_version"] == fabric.harness.runtime.routing_policy.version
    published = fabric.run_operation(operation_id=operation_id, run_id="run-publish-archive-test", max_workers=2)
    assert published["supervisor_status"] == "completed"
    assert set(published["outputs"]) == {"worker", "reviewer"}

    invoke = _history_client(fabric)
    caller = "capsule/rocko"
    assert invoke(caller, action="refresh_execution", operation_id=operation_id).status == 200
    found = invoke(caller, action="search_execution", operation_id=operation_id, selector="output")
    assert found.status == 200
    hits = {hit["workload_id"]: hit for hit in found.result["hits"]}
    assert hits.keys() == published["outputs"].keys()
    for role, hit in hits.items():
        read = invoke(caller, action="recall_execution", record_id=hit["record_id"],
                      stream_id=hit["stream_id"], sequence=hit["sequence"])
        assert read.status == 200 and read.result["next_offset"] is None
        expected = published["outputs"][role]["artifact"]["sha256"]
        assert hit["capsule_id"] == "rocko" and hit["role_id"] == role
        assert hashlib.sha256(read.result["content"].encode()).hexdigest() == expected


def test_host_test_publication_is_searchable_and_recallable(tmp_path, monkeypatch):
    from agent_rocko import workflow_test_stage as stage
    from agent_rocko.workspace_commands import _row_result

    fabric, _, _, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({
        "model-route:reviewer": _EvidenceReviewerExecutor(),
    }))
    command = {"runtime": "python", "arguments": ["-c", "print('fixture')"], "timeout_seconds": 5}
    spec = {"workload_id": "test", "capsule_id": "archive-worker", "role": "worker",
            "routing_phase": "operation.workspace-edit.worker", "prompt": "Run the granted test.",
            "max_output_tokens": 256, "depends_on": [], "test_command": command}
    for role in ("worker", "reviewer"):
        _create_route_bound_capsule(fabric, capsule_id=f"archive-{role}", capsule_kind=role,
                                    model_route_ref=f"model-route:{role}")
    operation_id = "publish-host-test"
    reviewer = {"workload_id": "review", "capsule_id": "archive-reviewer", "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer", "prompt": "Review the test.",
                "max_output_tokens": 256, "depends_on": ["test"]}
    # Exercise the plan and output writers without running a workspace sandbox on Windows.
    monkeypatch.setattr(stage, "preflight", lambda *_: None)
    fabric.create_operation(operation_id=operation_id, owner_capsule_id="rocko", workloads=(spec, reviewer),
                            attached_client_ids=(), command_id="create-publish-host-test")
    actor = "capsule/archive-worker"
    run_id = stage.run_identity(operation_id, "test")
    origin = {"schema_version": 1, "operation_id": operation_id, "workload_id": "test"}
    request = stage.canonical_run_request("copy", run_id, command, actor, origin)
    recorded = {"schema_version": 1, "run_id": run_id, "experiment_id": "copy", "state": "completed", "returncode": 0}
    saved = _row_result(fabric, {"experiment_id": "copy", "run_id": run_id,
                                "request_json": canonical_bytes(request), "result_json": canonical_bytes(recorded)})
    stage._publish(fabric, spec, SimpleNamespace(operation_id=operation_id, attempt=1),
                   {"actor": actor, "arguments": request, "steering": []}, saved)
    receipt = fabric._operation_outputs(operation_id)["test"]
    assert receipt["execution_kind"] == stage.KIND and receipt["host_test_record_sha256"] == saved["record_sha256"]

    invoke = _history_client(fabric)
    caller = "capsule/rocko"
    assert invoke(caller, action="refresh_execution", operation_id=operation_id).status == 200
    found = invoke(caller, action="search_execution", operation_id=operation_id, workload_id="test", selector="output")
    assert found.status == 200 and len(found.result["hits"]) == 1
    hit, = found.result["hits"]
    read = invoke(caller, action="recall_execution", record_id=hit["record_id"],
                  stream_id=hit["stream_id"], sequence=hit["sequence"], limit=16000)
    assert read.status == 200 and read.result["next_offset"] is None
    assert hit["capsule_id"] == "rocko" and hit["role_id"] == "worker"
    assert hashlib.sha256(read.result["content"].encode()).hexdigest() == receipt["artifact"]["sha256"]
    assert json.loads(read.result["content"])["test_result"] == saved


@pytest.mark.parametrize("case", ["read", "effect", "envelope", "limited", "no-history", "archive-failure"])
def test_own_tools_overflow_recalls_exact_result(tmp_path, monkeypatch, case):
    fabric = _fabric(tmp_path)
    env = replace(_active_tool_environment(fabric, tmp_path), binding=_chat_binding())
    caller = "capsule-tool-worker"
    body_size = (32 if case == "envelope" else 100) * 1024
    wrapper_size = len(canonical_bytes({"text": ""}))
    body = {"text": "\N{SNOWMAN}" * ((body_size - wrapper_size) // 3)
                    + "x" * ((body_size - wrapper_size) % 3)}
    expected = canonical_bytes(body)
    assert len(expected) == body_size
    if case == "envelope":
        monkeypatch.setattr("agent_rocko.mediated_model_tools.MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES", body_size)
    if case == "archive-failure":
        put = env.artifact_store.put_bytes

        def fail_large_archive(content, *, media_type):
            if media_type.startswith("application/vnd.agent-rocko.context-rollover"):
                raise OSError("overflow archive unavailable")
            return put(content, media_type=media_type)

        monkeypatch.setattr(env.artifact_store, "put_bytes", fail_large_archive)

    effect = case == "effect"
    calls = []

    def handler(_context, _arguments):
        calls.append("ran")
        if effect:
            with (env.root / "effect.txt").open("a", encoding="utf-8") as file:
                file.write("ran")
        return body

    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id="fixture.large", version="1.0.0", description="Return a large result.", category="fixture",
        effect="workspace_write" if effect else "read_only", required_authorities=("tool.invoke",),
        required_skill_ids=(), approval_required=effect,
        argument_schema={"type": "object", "additionalProperties": False, "properties": {}, "required": []},
    ), handler)
    if case != "no-history":
        services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
        application_service_tool_catalog(services, principal_id=f"capsule/{caller}",
            allowed_capability_ids=("history.read",), discovery_version=85).register_into(registry)
    registry.seal()
    runner, executor = _turn_runner(env, _ScriptedProvider(env.binding.route, []), registry)

    def approve(invocation, *, previous=None):
        now = time.time_ns()
        return MediatedToolApproval(f"approval-{invocation.invocation_id}", invocation.invocation_sha256,
                                    "grant-test", now - 1_000_000, now + 10_000_000_000)

    if effect:
        executor.task_approval_authority = SimpleNamespace(authorize=approve)
    catalog = runner.catalog

    def server(*, later=False):
        return ChatToolServer(tmp_path / "s.sock", capsule_id=caller,
            request_id="later-own-tool" if later else "large-own-tool",
            executor=executor, routing_binding=runner.routing_binding, workload=runner.workload,
            page=(catalog.definitions, catalog.binding_by_provider_name), catalog=catalog,
            max_calls=2 if case == "limited" and not later else None)

    def mcp_call(bridge, name, arguments, rpc_id=1):
        response, = bridge._handle(canonical_bytes({"jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}))
        reply = response["result"]
        assert reply["isError"] is False, reply["content"][0]["text"]
        return json.loads(reply["content"][0]["text"])

    bridge = server()
    answer = mcp_call(bridge, "fixture_large", {})
    assert answer["status"] == "succeeded"
    overflow = answer["result_overflow"]
    assert overflow["text_bytes"] == body_size
    assert overflow["body_sha256"] == hashlib.sha256(expected).hexdigest()
    head = answer["result_head"].encode()
    assert 0 < len(head) == overflow["head_bytes"] <= 8192 and expected.startswith(head)
    terminal = env.event_store.read_event_by_hash(env.graph.stream_id, answer["receipt"]["terminal_event_hash"])
    assert terminal.event_type == "mediated_tool.succeeded"
    assert mcp_call(bridge, "fixture_large", {}) == answer
    assert calls == ["ran"]
    if effect:
        assert (env.root / "effect.txt").read_text(encoding="utf-8") == "ran"

    if case == "no-history":
        assert "cannot be read in this turn" in overflow["notice"] and "history tool" in overflow["notice"]
        assert "read" not in overflow and terminal.payload["result_overflow"]["archive"] is not None
        return
    if case == "archive-failure":
        assert "could not be kept" in overflow["notice"] and "read" not in overflow
        assert terminal.payload["result_overflow"]["archive"] is None
        read = _history_client(fabric)(f"capsule/{caller}", action="recall_execution", stream_id=terminal.stream_id,
            sequence=terminal.sequence, record_id=hashlib.sha256(canonical_bytes(
                [terminal.stream_id, terminal.sequence, "result"])).hexdigest(), limit=16000)
        assert read.status == 200 and json.loads(read.result["content"]) == answer
        return

    reader = overflow["read"]
    assert reader["name"] == "mcp__ar__application_history_read" and reader["name"] in overflow["notice"]
    if case == "limited":
        assert "1 tool call left" in overflow["notice"] and "later turn" in overflow["notice"]
        assert "until it is null" not in overflow["notice"]
    assert answer["archived_result"]["size_bytes"] == body_size
    arguments = reader["arguments"]
    assert arguments["payload"]["sequence"] == terminal.sequence
    parts = []
    rpc_seq = 1
    while True:
        rpc_seq += 1
        page = mcp_call(bridge, reader["name"].removeprefix("mcp__ar__"), arguments, rpc_id=rpc_seq)["result"]["result"]
        assert page["size_bytes"] == answer["archived_result"]["size_bytes"]
        parts.append(page["content"])
        if page["next_offset"] is None:
            break
        arguments = {"payload": {**arguments["payload"], "offset": page["next_offset"]}}
        if case == "limited" and len(parts) == 1:
            assert bridge.counts["calls"] == bridge.max_calls == 2
            bridge = server(later=True)
    assert "".join(parts).encode() == expected


def test_v2_mediated_history_reads_actual_scoped_content(fixture, tmp_path, monkeypatch):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from .test_mediated_application_services import _chat_binding

    fabric, _, _ = fixture
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id="capsule/capsule-tool-worker",
            allowed_capability_ids=("history.read",), discovery_version=2,
        ), include_model_discovery=True, discovery_version=2,
    )
    tool = registry.resolve("application.history.read", "1.1.0")
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="query-operation", workload_id="query-work",
        invocation_id="read-saved", lease_id="query-lease", fencing_token=1,
        started_at_ns=time.time_ns(), routing_binding=_chat_binding(),
    )

    def read(**payload):
        arguments = tool.definition.validate_arguments({"payload_json": json.dumps(payload)})
        return tool.handler(context, arguments)["result"]

    read(action="refresh_execution", operation_id="operation-tool-1")
    found = read(action="search_execution", operation_id="operation-tool-1", selector="result", limit=16)
    assert len(found["hits"]) == 1
    hit = found["hits"][0]
    content = read(action="recall_execution", record_id=hit["record_id"], offset=0, limit=4096)
    assert content["next_offset"] is None
    assert hashlib.sha256(content["content"].encode()).hexdigest() == hit["content_sha256"]

    # Fabric enrollment follows the bound policy, not a silent global catalog swap.
    # This checks archive tool enrollment, not source indexing. Use the same
    # deferred refresh as application startup, independent of repository size.
    def unexpected_refresh():
        pytest.fail('Archive tool enrollment must not scan the source tree')
    monkeypatch.setattr(fabric.implementation_graph, 'refresh', unexpected_refresh)
    reconciliation = fabric.reconcile_capabilities(services, refresh_source=False)
    assert reconciliation['refresh']['reason'] == 'source_refresh_deferred_until_explicit_request'
    capsule = fabric.agent_graph.snapshot().capsules
    capsule = next(c for c in capsule if c.capsule_id == "capsule-tool-worker")
    from agent_rocko.harness_routing import default_harness_routing_policy
    binding = default_harness_routing_policy().bind(
        "operation.application-service.worker", _chat_binding().route, core_system_prompt="Core",
    )
    current, _ = fabric._recursive_tool_manifest(capsule, binding)
    old, _ = fabric._recursive_tool_manifest(capsule, replace(binding, policy_version="2.4.0"))
    assert current.schema("application.history.read", binding)["version"] == "1.2.0"
    assert old.schema("application.history.read", binding)["version"] == "1.0.0"
    assert current.catalog_sha256 != old.catalog_sha256


def test_service_records_obey_current_grants_and_revoke_immediately(fixture):
    fabric, invoke, validator = fixture
    parent = invoke("capsule/rocko", action="search_execution")
    child = invoke("capsule/capsule-tool-worker", action="search_execution", selector="result")
    assert parent.status == 200 and parent.result["hits"] == ()
    assert child.status == 200 and len(child.result["hits"]) == 1
    from agent_rocko.contract_spine.json_value import thaw_json_value
    validator.validate(thaw_json_value(child.result))
    hit = child.result["hits"][0]
    assert invoke("capsule/rocko", action="recall_execution", record_id=hit["record_id"]).status == 403
    fabric.grant_visibility(grant_id="archive-service-share", subject_capsule_id="capsule-tool-worker",
        grantee_kind="capsule", grantee_id="rocko", scope_kind="capsule", scope_id="capsule-tool-worker",
        permissions=("read_content",), expires_at_ns=None, command_id="archive-service-share")
    response = invoke("capsule/rocko", action="recall_execution", record_id=hit["record_id"], limit="4096", offset="0")
    assert response.status == 200 and "sentinel" in response.result["content"]
    validator.validate(thaw_json_value(response.result))
    fabric.revoke_visibility(grant_id="archive-service-share", command_id="archive-service-revoke")
    assert invoke("capsule/rocko", action="recall_execution", record_id=hit["record_id"]).status == 403
    assert invoke("capsule/rocko", action="search_execution").result["hits"] == ()


def test_content_search_is_available_through_scoped_history_service(fixture):
    _, invoke, validator = fixture
    from agent_rocko.contract_spine.json_value import thaw_json_value
    found = invoke('capsule/capsule-tool-worker', action='search_execution', query='SECRET-ARCHIVE-SENTINEL')
    assert found.status == 200 and len(found.result['hits']) == 1
    assert found.result['hits'][0]['selector'] == 'result'
    validator.validate(thaw_json_value(found.result))
    hidden = invoke('capsule/rocko', action='search_execution', query='SECRET-ARCHIVE-SENTINEL')
    assert hidden.status == 200 and hidden.result['hits'] == ()


def test_expired_grant_and_unrelated_caller_cannot_access_metadata_or_status(fixture, monkeypatch):
    fabric, invoke, _ = fixture
    expires = time.time_ns() + 60_000_000_000
    fabric.grant_visibility(grant_id="archive-expiring", subject_capsule_id="capsule-tool-worker",
        grantee_kind="capsule", grantee_id="rocko", scope_kind="capsule", scope_id="capsule-tool-worker",
        permissions=("read_content",), expires_at_ns=expires, command_id="archive-expiring")
    assert len(invoke("capsule/rocko", action="search_execution").result["hits"]) == 2
    monkeypatch.setattr("agent_rocko.orchestrator_fabric.time.time_ns", lambda: expires + 1)
    assert invoke("capsule/rocko", action="search_execution").result["hits"] == ()
    for action in ("search_execution", "execution_status", "refresh_execution"):
        assert invoke("stranger", action=action).status == 403


@pytest.mark.parametrize("payload", [
    {"action": "search_execution", "capsule_id": "capsule-tool-worker"},
    {"action": "search_execution", "query": 3},
    {"action": "search_execution", "limit": 33},
    {"action": "recall_execution", "artifact": {"relative_path": "secret"}},
    {"action": "refresh_execution", "selector": "output"},  # tfix1: a stray limit is now ignored (_fields)
])
def test_execution_actions_reject_unsupported_or_unreadable_inputs(fixture, payload):
    _, invoke, _ = fixture
    assert invoke("capsule/rocko", **payload).status in {400, 403}


def test_targeted_refresh_is_strict_and_does_not_disclose_scope_metadata(fixture):
    _, invoke, _ = fixture
    present = invoke("capsule/rocko", action="refresh_execution", operation_id="operation-tool-1")
    absent = invoke("capsule/rocko", action="refresh_execution", operation_id="missing-operation")
    assert present.status == absent.status == 200 and present.result == absent.result
    assert invoke("capsule/rocko", action="execution_status", operation_id="operation-tool-1").status == 400
    assert invoke("capsule/rocko", action="refresh_execution", operation_id=True).status == 400
