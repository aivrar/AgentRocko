from __future__ import annotations

import json
import hashlib
import time
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from tests.foundation.test_execution_archive_sources import _run
from tests.foundation.test_mediated_tool_execution import _budget, _environment
from tests.foundation.test_orchestrator_fabric import _fabric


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
    env = replace(env, event_store=fabric.event_store, artifact_store=fabric.artifact_store, broker=broker,
                  graph=graph, lease_id=workload.lease_id, fencing_token=workload.fencing_token)
    _run(env)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    schema = json.loads((Path(__file__).resolve().parents[2] / "contracts/product/execution-archive.schema.json").read_text())
    validator = Draft202012Validator(schema)

    def invoke(caller, **payload):
        context = ApplicationServiceContext("archive-service-request", ApplicationPrincipal.internal(caller, ("history:read",)))
        return registry.invoke("history.read", context, payload)

    for _ in range(5):
        response = invoke("capsule/rocko", action="refresh_execution")
        assert response.status == 200
        # Service results are frozen mappings; JSON round trip restores JSON arrays.
        from agent_rocko.contract_spine.json_value import thaw_json_value
        validator.validate(thaw_json_value(response.result))
    return fabric, invoke, validator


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
    assert current.schema("application.history.read", binding)["version"] == "1.1.0"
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
