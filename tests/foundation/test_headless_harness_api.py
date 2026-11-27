from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    AgentCapsule,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.headless_harness_api import (
    HEADLESS_HARNESS_SCHEMA_VERSION,
    HEADLESS_METHODS,
    MAX_HEADLESS_REQUEST_BYTES,
    AgentRockoHeadlessApi,
    AgentRockoHeadlessClient,
    HeadlessCallerAuthority,
    HeadlessHarnessRequest,
)
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex,
    default_chat_history_binding,
)
from agent_rocko.implementation_graph import ImplementationGraphIndex
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from agent_rocko.mediated_tool_execution import (
    MediatedToolExecutor,
    default_mediated_tool_registry,
)
from agent_rocko.mcp_server import (
    MAX_MCP_REQUEST_BYTES,
    MCP_JSONRPC_ERRORS,
    MCP_PROTOCOL_VERSIONS,
    AgentRockoMcpServer,
)
from agent_rocko.model_provider import ModelRoute
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _session(name: str) -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", name)


def _capsule(capsule_id: str, parent: str | None, kind: str) -> AgentCapsule:
    return AgentCapsule(
        schema_version=AGENT_GRAPH_SCHEMA_VERSION,
        graph_id="graph-1",
        capsule_id=capsule_id,
        session=_session(f"session-{capsule_id}"),
        capsule_kind=kind,
        origin="system" if parent is None else "delegated",
        parent_capsule_id=parent,
        name=capsule_id,
        objective=f"Objective for {capsule_id}",
        status="active",
        isolation_level="logical",
        revision=0,
        created_at_ns=1 if parent is None else 2,
        updated_at_ns=1 if parent is None else 2,
        checkpoint_id=None,
        project_ids=("project-1",),
        capability_ids=("repository.inspect",),
        can_create_children=parent is None,
        max_descendant_depth=8 if parent is None else 0,
    )


def _operation_graph() -> GlobalWorkGraph:
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-inspect",
        operation_id="operation-1",
        workload_id="inspect",
        workload_kind="model",
        owner_instance_id="rocko",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(100, 100_000, 1, 0, 0, {}),
        submitted_at_ns=1,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    return GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="work-graph-1",
        revision=1,
        items=(GlobalScheduledWork(request, (), 10, ("inspection",)),),
    )


def _system(tmp_path: Path):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    agent_graph = DurableAgentGraphAuthority(
        event_store,
        session=_session("root-session"),
        graph_id="graph-1",
    )
    snapshot = agent_graph.create_capsule(
        _capsule("rocko", None, "master_orchestrator"),
        expected_graph_revision=0,
        command_id="create-rocko",
    ).snapshot
    agent_graph.create_capsule(
        _capsule("private-child", "rocko", "worker"),
        expected_graph_revision=snapshot.revision,
        command_id="create-private-child",
    )

    operation = DurableOperationGraphAuthority(
        event_store,
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=_session("operation-session"),
        operation_id="operation-1",
    )
    operation.create(
        _operation_graph(),
        owner_capsule_id="rocko",
        created_at_ns=10,
        attached_client_ids=("client-1",),
        command_id="create-operation",
    )

    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src/router.py").write_text(
        "def route_request(payload):\n    return payload\n",
        encoding="utf-8",
    )
    implementation = ImplementationGraphIndex(
        workspace, tmp_path / "implementation.sqlite3"
    )
    implementation.refresh()
    root_session = _session("root-session")
    event_store.append_command(
        command_id="root-history-command",
        command={"action": "remember"},
        stream_id=session_stream_id(root_session),
        stream_kind="session",
        session=root_session,
        operation_id=None,
        correlation_id="root-history-correlation",
        events=(
            HarnessEventSpec(
                "chat.user.message",
                {"content": "remember the explicit bounded harness boundary"},
                occurred_at_ns=30,
            ),
        ),
    )
    history = HistoricalArchiveIndex(event_store, tmp_path / "history.sqlite3")
    history.refresh(
        default_chat_history_binding(session_stream_id(root_session), "rocko")
    )
    return event_store, agent_graph, operation, implementation, history


def _authority(*, control: bool = True) -> HeadlessCallerAuthority:
    return HeadlessCallerAuthority(
        caller_id="headless-client",
        allowed_methods=HEADLESS_METHODS,
        visible_capsule_ids=("rocko",),
        readable_operation_ids=("operation-1",),
        controllable_operation_ids=("operation-1",) if control else (),
        readable_stream_ids=(
            operation_stream_id(_session("operation-session"), "operation-1"),
            session_stream_id(_session("root-session")),
        ),
        historical_query_allowed=True,
        implementation_query_allowed=True,
    )


def _api(tmp_path: Path, *, control: bool = True, authority_resolver=None):
    event_store, agent_graph, operation, implementation, history = _system(tmp_path)
    tool_budget = ResourceBudget(
        ResourceVector(1_000, 1_000_000, 8, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
    )
    tool_broker = GlobalResourceBroker(tmp_path / "tool-broker.sqlite3", tool_budget)
    tool_binding = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt="Immutable core",
    )
    tool_executor = MediatedToolExecutor(
        default_mediated_tool_registry(),
        operation,
        tool_broker,
        workspace_root=tmp_path / "workspace",
    )
    return AgentRockoHeadlessApi(
        authority=_authority(control=control),
        authority_resolver=authority_resolver,
        event_store=event_store,
        agent_graph=agent_graph,
        operations={"operation-1": operation},
        tool_controls={
            "operation-1": MediatedToolControlAuthority(
                tool_executor,
                tool_binding,
            )
        },
        implementation_graph=implementation,
        historical_archive=history,
    )


def _call(
    api: AgentRockoHeadlessApi,
    method: str,
    params: dict,
    request_id: str,
):
    return api.handle(
        HeadlessHarnessRequest(
            schema_version=HEADLESS_HARNESS_SCHEMA_VERSION,
            request_id=request_id,
            caller_id="headless-client",
            method=method,
            params=params,
        )
    )


def test_visibility_and_control_scopes_fail_closed(tmp_path: Path):
    api = _api(tmp_path, control=False)
    listed = _call(api, "agent_graph.list", {}, "list-1")
    assert listed.ok
    assert [item["capsule_id"] for item in listed.result["capsules"]] == ["rocko"]

    hidden = _call(
        api,
        "agent_graph.get",
        {"capsule_id": "private-child"},
        "get-hidden",
    )
    assert not hidden.ok
    assert hidden.error_code == "unauthorized"

    denied = _call(
        api,
        "operation.pause",
        {
            "operation_id": "operation-1",
            "expected_operation_revision": 1,
            "observed_at_ns": 20,
            "command_id": "pause-denied",
        },
        "pause-denied-request",
    )
    assert not denied.ok
    assert denied.error_code == "unauthorized"

    unreadable = _call(
        api,
        "events.page",
        {"stream_id": "session:root-session", "after_sequence": 0, "limit": 10},
        "events-denied",
    )
    assert not unreadable.ok
    assert unreadable.error_code == "unauthorized"


@pytest.mark.parametrize("failure", ["unavailable", "invalid", "other_caller", "method_revoked"])
def test_live_authority_failure_never_reuses_initial_read_permission(tmp_path: Path, failure):
    def resolve():
        if failure == "unavailable":
            raise RuntimeError("authority store unavailable")
        if failure == "invalid":
            return None
        if failure == "other_caller":
            return replace(_authority(), caller_id="other-reader")
        return replace(_authority(), allowed_methods=())

    api = _api(tmp_path, authority_resolver=resolve)
    response = _call(api, "agent_graph.get", {"capsule_id": "rocko"}, "live-denied")
    assert response.ok is False
    assert response.result is None
    assert response.error_code == (
        "operation_failed" if failure in {"unavailable", "invalid"} else "unauthorized"
    )


def test_live_authority_is_request_local_and_cannot_widen_transport_methods(tmp_path: Path):
    snapshots = [replace(_authority(), visible_capsule_ids=()), _authority()]
    resolved = []

    def resolve():
        authority = snapshots[len(resolved)]
        resolved.append(authority)
        return authority

    api = _api(tmp_path, authority_resolver=resolve)
    original = replace(api.authority, allowed_methods=("agent_graph.list",))
    api.authority = original
    first = _call(api, "agent_graph.list", {}, "first-list")
    assert first.ok and first.result["capsules"] == []
    second = _call(api, "agent_graph.list", {}, "second-list")
    assert second.ok and [row["capsule_id"] for row in second.result["capsules"]] == ["rocko"]
    assert api.authority is original
    assert len(resolved) == 2
    denied = _call(api, "agent_graph.get", {"capsule_id": "rocko"}, "outside-transport-policy")
    assert not denied.ok and denied.error_code == "unauthorized"
    assert len(resolved) == 2


def test_sdk_controls_exact_operation_and_detach_is_not_misrouted(tmp_path: Path):
    api = _api(tmp_path)
    client = AgentRockoHeadlessClient(api.handle_json, caller_id="headless-client")

    detached = client.call(
        "operation.detach",
        {
            "operation_id": "operation-1",
            "client_id": "client-1",
            "expected_operation_revision": 1,
            "observed_at_ns": 20,
            "command_id": "detach-client",
        },
        request_id="detach-request",
    )
    assert detached.ok
    assert detached.result["attached_client_ids"] == []

    paused = client.call(
        "operation.pause",
        {
            "operation_id": "operation-1",
            "expected_operation_revision": 2,
            "observed_at_ns": 21,
            "command_id": "pause-operation",
        },
        request_id="pause-request",
    )
    assert paused.ok
    assert paused.result["status"] == "paused"

    replay = client.call(
        "operation.pause",
        {
            "operation_id": "operation-1",
            "expected_operation_revision": 2,
            "observed_at_ns": 21,
            "command_id": "pause-operation",
        },
        request_id="pause-replay-request",
    )
    assert replay.ok
    assert replay.result == paused.result

    resumed = client.call(
        "operation.resume",
        {
            "operation_id": "operation-1",
            "expected_operation_revision": 3,
            "observed_at_ns": 22,
            "command_id": "resume-operation",
        },
        request_id="resume-request",
    )
    assert resumed.ok
    steered = client.call(
        "operation.steer",
        {
            "operation_id": "operation-1",
            "steering_id": "steer-1",
            "instruction": "Keep the public API explicit and bounded.",
            "expected_operation_revision": 4,
            "observed_at_ns": 23,
            "command_id": "steer-operation",
        },
        request_id="steer-request",
    )
    assert steered.ok
    assert len(steered.result["steering"]) == 1


def test_events_and_implementation_are_bounded_headless_queries(tmp_path: Path):
    api = _api(tmp_path)
    events = _call(
        api,
        "events.page",
        {
            "stream_id": operation_stream_id(
                _session("operation-session"), "operation-1"
            ),
            "after_sequence": 0,
            "limit": 1,
        },
        "events-1",
    )
    assert events.ok
    assert len(events.result["events"]) == 1
    assert events.result["events"][0]["event_type"] == "operation_graph.created"

    searched = _call(
        api,
        "implementation.search",
        {
            "query": "route_request",
            "limit": 10,
            "cursor": None,
            "role": None,
            "language": "python",
        },
        "search-1",
    )
    assert searched.ok
    assert searched.result["hits"][0]["path"] == "src/router.py"

    history = _call(
        api,
        "history.search",
        {
            "query": "bounded harness",
            "limit": 10,
            "cursor": None,
            "event_types": [],
        },
        "history-search-1",
    )
    assert history.ok
    assert history.result["hits"][0]["capsule_id"] == "rocko"
    recalled = _call(
        api,
        "history.recall",
        {
            "stream_id": history.result["hits"][0]["stream_id"],
            "sequence": history.result["hits"][0]["sequence"],
        },
        "history-recall-1",
    )
    assert recalled.ok
    assert "explicit bounded" in recalled.result["content"]


def test_headless_tool_catalog_pending_status_and_control_scope(tmp_path: Path):
    readable = _api(tmp_path / "readable", control=False)
    catalog = _call(
        readable,
        "tool.catalog",
        {"operation_id": "operation-1"},
        "tool-catalog-1",
    )
    assert catalog.ok
    assert [item["tool_id"] for item in catalog.result["definitions"]] == [
        "repository.file_hash",
        "repository.local_ref_audit",
        "repository.manifest",
        "repository.read_range",
        "repository.search",
    ]
    pending = _call(
        readable,
        "tool.pending",
        {"operation_id": "operation-1"},
        "tool-pending-1",
    )
    assert pending.ok
    assert pending.result == {"pending": []}
    missing = _call(
        readable,
        "tool.status",
        {"operation_id": "operation-1", "invocation_id": "missing-call"},
        "tool-status-missing",
    )
    assert not missing.ok
    assert missing.error_code == "not_found"
    denied = _call(
        readable,
        "tool.approve",
        {
            "operation_id": "operation-1",
            "invocation_id": "missing-call",
            "expected_invocation_sha256": "0" * 64,
            "approval_id": "approval-denied",
            "approved_by": "headless-client",
            "expires_at_ns": 100,
        },
        "tool-approve-denied",
    )
    assert not denied.ok
    assert denied.error_code == "unauthorized"


def test_malformed_duplicate_and_oversize_json_fail_as_structured_errors(
    tmp_path: Path,
):
    api = _api(tmp_path)
    for payload in (
        b"{broken",
        b'{"schema_version":1,"schema_version":1}',
        b'"' + (b"x" * MAX_HEADLESS_REQUEST_BYTES) + b'"',
    ):
        response = json.loads(api.handle_json(payload))
        assert response["ok"] is False
        assert response["request_id"] == "invalid-request"
        assert response["error_code"] == "invalid_request"
        assert "request validation failed" in response["error_message"]
        assert "broken" not in response["error_message"]


def test_request_and_response_match_published_headless_contract(tmp_path: Path):
    api = _api(tmp_path)
    schema = json.loads(
        (ROOT / "contracts/product/headless-harness.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    request = HeadlessHarnessRequest(
        1,
        "schema-request",
        "headless-client",
        "agent_graph.list",
        {},
    )
    response = api.handle(request)
    validator.validate(request.as_dict())
    validator.validate(response.as_dict())


def _mcp_call(server: AgentRockoMcpServer, value: dict) -> dict:
    return json.loads(server.handle_json(json.dumps(value).encode()))


def _initialize_mcp(server: AgentRockoMcpServer) -> dict:
    return _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "initialize-1",
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0.0"},
            },
        },
    )


def test_mcp_lifecycle_and_tool_list_are_deterministic_and_scope_filtered(
    tmp_path: Path,
):
    server = AgentRockoMcpServer(_api(tmp_path, control=False))
    before = _mcp_call(
        server,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert before["error"]["code"] == MCP_JSONRPC_ERRORS["not_initialized"]

    initialized = _initialize_mcp(server)
    assert initialized["result"]["protocolVersion"] == MCP_PROTOCOL_VERSIONS[0]
    assert initialized["result"]["capabilities"] == {
        "tools": {"listChanged": False}
    }
    assert server.handle_json(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }
        ).encode()
    ) == b""

    first = _mcp_call(
        server,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    second = _mcp_call(
        server,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
    )
    first_tools = first["result"]["tools"]
    second_tools = second["result"]["tools"]
    assert first_tools == second_tools
    names = [item["name"] for item in first_tools]
    assert names == sorted(names)
    assert "ar.agent_graph.list" in names
    assert "ar.operation.get" in names
    assert "ar.operation.pause" not in names
    assert "ar.tool.catalog" in names
    assert "ar.tool.approve" not in names
    for tool in first_tools:
        Draft202012Validator.check_schema(tool["inputSchema"])


def test_mcp_reserved_request_metadata_is_accepted_but_not_interpreted(tmp_path: Path):
    server = AgentRockoMcpServer(_api(tmp_path))
    initialized = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "initialize-meta",
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0.0"},
                "_meta": {"progressToken": "initializing"},
            },
        },
    )
    assert initialized["result"]["protocolVersion"] == MCP_PROTOCOL_VERSIONS[0]
    listed = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "list-meta",
            "method": "tools/list",
            "params": {"_meta": {"progressToken": 7}},
        },
    )
    assert listed["result"]["tools"]
    pinged = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "ping-meta",
            "method": "ping",
            "params": {"_meta": {}},
        },
    )
    assert pinged["result"] == {}
    malformed = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "bad-meta",
            "method": "tools/list",
            "params": {"_meta": "not-an-object"},
        },
    )
    assert malformed["error"]["code"] == MCP_JSONRPC_ERRORS["invalid_params"]


def test_mcp_tool_call_uses_exact_headless_authority_and_structured_result(
    tmp_path: Path,
):
    server = AgentRockoMcpServer(_api(tmp_path))
    _initialize_mcp(server)
    response = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "list-capsules",
            "method": "tools/call",
            "params": {"name": "ar.agent_graph.list", "arguments": {}},
        },
    )
    result = response["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["capsules"][0]["capsule_id"] == "rocko"
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]

    hidden = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "hidden-capsule",
            "method": "tools/call",
            "params": {
                "name": "ar.agent_graph.get",
                "arguments": {"capsule_id": "private-child"},
            },
        },
    )
    assert hidden["result"]["isError"] is True
    assert hidden["result"]["structuredContent"]["error_code"] == "unauthorized"


def test_mcp_malformed_unsupported_version_and_oversize_fail_closed(tmp_path: Path):
    for index, (payload, code) in enumerate((
        (b"{broken", MCP_JSONRPC_ERRORS["parse_error"]),
        (
            b'{"jsonrpc":"2.0","jsonrpc":"2.0","id":1,"method":"ping"}',
            MCP_JSONRPC_ERRORS["parse_error"],
        ),
        (
            b'"' + b"x" * MAX_MCP_REQUEST_BYTES + b'"',
            MCP_JSONRPC_ERRORS["parse_error"],
        ),
    )):
        response = json.loads(
            AgentRockoMcpServer(_api(tmp_path / f"malformed-{index}")).handle_json(
                payload
            )
        )
        assert response["error"]["code"] == code

    server = AgentRockoMcpServer(_api(tmp_path / "version"))
    response = _mcp_call(
        server,
        {
            "jsonrpc": "2.0",
            "id": "bad-version",
            "method": "initialize",
            "params": {
                "protocolVersion": "draft-unknown",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
    )
    assert response["error"]["code"] == MCP_JSONRPC_ERRORS["invalid_params"]


def test_mcp_envelopes_match_published_contract(tmp_path: Path):
    server = AgentRockoMcpServer(_api(tmp_path))
    request = {
        "jsonrpc": "2.0",
        "id": "initialize-schema",
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": "schema-client", "version": "1"},
        },
    }
    response = _mcp_call(server, request)
    schema = json.loads(
        (ROOT / "contracts/product/mcp-server-message.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(request)
    validator.validate(response)



def test_mcp_describe_tail_and_implementation_state(tmp_path):
    api = _api(tmp_path)
    path = api.implementation_graph.workspace_root / "src/router.py"
    path.write_text("def one(): pass\ndef two(): pass\n", encoding="utf-8")
    api.implementation_graph.refresh()
    server = AgentRockoMcpServer(api)
    _initialize_mcp(server)
    server.handle_json(b'{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}')
    def request(method, **fields):
        result = _mcp_call(server, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "ar.implementation." + method, "arguments": fields}})["result"]
        assert not result["isError"], result
        return result["structuredContent"]
    params = dict(path="src/router.py", relation_limit=1)
    first = request("describe", **params)
    second = request("describe", **params, cursor=first["next_cursor"])
    assert first["symbols"][0]["qualified_name"] == "one"
    assert second["symbols"][0]["qualified_name"] == "two"
    for page in (first, second, request("status"),
                 request("search", query="one", limit=1, cursor=None, role=None, language=None)):
        assert page["index_state"].startswith("behind")  # Standalone index has no installed-revision authority.
