from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator

from agent_rocko.acp_server import (
    ACP_JSONRPC_ERRORS,
    ACP_PROTOCOL_VERSION,
    MAX_ACP_REQUEST_BYTES,
    AcpSessionRegistry,
    AgentRockoAcpServer,
)
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelRoute,
    ModelStreamEvent,
)


ROOT = Path(__file__).resolve().parents[2]


class _Executor:
    def __init__(self, provider: str, model: str, outputs: list[str], port: int) -> None:
        self.route = ModelRoute(
            provider_id=provider,
            endpoint=f"http://127.0.0.1:{port}/v1",
            model=model,
        )
        self.outputs = outputs
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        output = self.outputs.pop(0)
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta=output))
        return _result(request.request_id, self.route, output)


class _BlockingExecutor(_Executor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", [], 18001)
        self.started = threading.Event()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        self.started.set()
        deadline = time.monotonic() + 5
        while cancellation is not None and not cancellation.is_set():
            if time.monotonic() >= deadline:
                raise AssertionError("ACP cancellation did not reach the model executor")
            time.sleep(0.005)
        raise ModelExecutionCancelled()


def _result(request_id: str, route: ModelRoute, content: str) -> ModelExecutionResult:
    return ModelExecutionResult(
        request_id=request_id,
        provider_id=route.provider_id,
        endpoint_origin=route.endpoint_origin,
        requested_model=route.model,
        observed_model=route.model,
        privacy=route.privacy,
        content=content,
        finish_reason="stop",
        usage=None,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=1,
        time_to_first_token_ms=0.5,
        stream_event_count=1,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def _server(
    root: Path,
    *,
    outputs: list[str] | None = None,
    worker: _Executor | None = None,
    notifications: list[bytes] | None = None,
) -> tuple[AgentRockoAcpServer, AcpSessionRegistry, ModelHarnessRuntime, _Executor, list[bytes]]:
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    actual_worker = worker or _Executor(
        "worker.test", "worker-model", outputs or ["ACP response"], 18001
    )
    reviewer = _Executor(
        "reviewer.test",
        "reviewer-model",
        ['{"verdict":"approved","summary":"verified"}'],
        18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(root / "harness.sqlite3"),
        actual_worker,
        reviewer=reviewer,
        artifact_root=root / "artifacts",
    )
    registry = AcpSessionRegistry(root / "acp-sessions.sqlite3")
    emitted = [] if notifications is None else notifications
    server = AgentRockoAcpServer(
        runtime=runtime,
        registry=registry,
        connection_id="test-client-1",
        build_id="build-1",
        instance_id="instance-1",
        workspace_roots=(workspace,),
        send_notification=emitted.append,
        clock_ns=lambda: 100,
    )
    return server, registry, runtime, actual_worker, emitted


def _call(server: AgentRockoAcpServer, method: str, params: dict, rpc_id=1) -> dict:
    response = server.handle_json(
        json.dumps(
            {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}
        ).encode()
    )
    assert response is not None
    return json.loads(response)


def _initialize(server: AgentRockoAcpServer) -> dict:
    return _call(
        server,
        "initialize",
        {
            "protocolVersion": ACP_PROTOCOL_VERSION,
            "clientCapabilities": {},
            "clientInfo": {"name": "test-client", "version": "1"},
        },
        "initialize-1",
    )


def _new(server: AgentRockoAcpServer, workspace: Path, rpc_id="new-1") -> dict:
    return _call(
        server,
        "session/new",
        {"cwd": str(workspace), "mcpServers": []},
        rpc_id,
    )


def test_acp_v1_session_prompt_stream_and_durable_load_use_canonical_runtime(
    tmp_path: Path,
):
    server, registry, runtime, worker, emitted = _server(
        tmp_path, outputs=["ACP canonical response"]
    )
    initialized = _initialize(server)
    assert initialized["result"] == {
        "agentCapabilities": {
            "auth": {},
            "loadSession": True,
            "mcpCapabilities": {"http": False, "sse": False},
            "promptCapabilities": {
                "audio": False,
                "embeddedContext": False,
                "image": False,
            },
            "sessionCapabilities": {},
        },
        "agentInfo": {
            "name": "agent-rocko",
            "title": "Agent Rocko",
            "version": "0.1.0",
        },
        "authMethods": [],
        "protocolVersion": 1,
    }
    workspace = tmp_path / "workspace"
    created = _new(server, workspace)
    session_id = created["result"]["sessionId"]
    binding = registry.resolve(session_id)

    prompted = _call(
        server,
        "session/prompt",
        {
            "sessionId": session_id,
            "prompt": [
                {"type": "text", "text": "Inspect this context."},
                {
                    "type": "resource_link",
                    "name": "plan",
                    "uri": "file:///workspace/PLAN.md",
                },
            ],
        },
        "prompt-1",
    )
    assert prompted["result"] == {"stopReason": "end_turn"}
    assert "Resource link: plan <file:///workspace/PLAN.md>" in worker.requests[0].messages[-1].content
    updates = [json.loads(value) for value in emitted]
    assert updates[-1]["method"] == "session/update"
    assert updates[-1]["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
    assert updates[-1]["params"]["update"]["content"]["text"] == "ACP canonical response"
    events = runtime.store.read_stream(session_stream_id(binding.session))
    assert [event.event_type for event in events].count("chat.user.message") == 1
    assert [event.event_type for event in events].count("chat.assistant.message") == 1

    reloaded_notifications: list[bytes] = []
    restarted = AgentRockoAcpServer(
        runtime=runtime,
        registry=AcpSessionRegistry(tmp_path / "acp-sessions.sqlite3"),
        connection_id="test-client-2",
        build_id="build-1",
        instance_id="instance-1",
        workspace_roots=(workspace,),
        send_notification=reloaded_notifications.append,
        clock_ns=lambda: 200,
    )
    _initialize(restarted)
    loaded = _call(
        restarted,
        "session/load",
        {"sessionId": session_id, "cwd": str(workspace), "mcpServers": []},
        "load-1",
    )
    assert loaded["result"] == {}
    history = [json.loads(value)["params"]["update"] for value in reloaded_notifications]
    assert [item["sessionUpdate"] for item in history] == [
        "user_message_chunk",
        "agent_message_chunk",
    ]


def test_acp_session_new_is_idempotent_and_conflicting_reuse_fails(tmp_path: Path):
    server, registry, _, _, _ = _server(tmp_path)
    _initialize(server)
    workspace = tmp_path / "workspace"
    first = _new(server, workspace, "same-new")
    second = _new(server, workspace, "same-new")
    assert second == first
    nested = workspace / "nested"
    nested.mkdir()
    conflict = _new(server, nested, "same-new")
    assert conflict["error"]["code"] == ACP_JSONRPC_ERRORS["invalid_params"]
    assert registry.resolve(first["result"]["sessionId"]).cwd == str(workspace)


def test_acp_scope_optional_features_and_registry_tamper_fail_closed(tmp_path: Path):
    server, registry, _, _, _ = _server(tmp_path)
    _initialize(server)
    outside = tmp_path / "outside"
    outside.mkdir()
    denied = _new(server, outside, "outside")
    assert denied["error"]["code"] == ACP_JSONRPC_ERRORS["invalid_params"]
    workspace = tmp_path / "workspace"
    mcp = _call(
        server,
        "session/new",
        {"cwd": str(workspace), "mcpServers": [{"name": "not-enabled"}]},
        "mcp-not-enabled",
    )
    assert mcp["error"]["code"] == ACP_JSONRPC_ERRORS["invalid_params"]
    created = _new(server, workspace, "tamper")
    session_id = created["result"]["sessionId"]
    with closing(sqlite3.connect(registry.database_path)) as connection:
        connection.execute(
            "UPDATE acp_sessions SET record_json=? WHERE session_id=?",
            (b"{}", session_id),
        )
        connection.commit()
    try:
        registry.resolve(session_id)
    except Exception as error:
        assert "hash mismatch" in str(error)
    else:
        raise AssertionError("tampered ACP registry record was accepted")


def test_acp_notification_cancels_active_canonical_prompt(tmp_path: Path):
    blocking = _BlockingExecutor()
    server, _, runtime, _, _ = _server(tmp_path, worker=blocking)
    _initialize(server)
    workspace = tmp_path / "workspace"
    session_id = _new(server, workspace)["result"]["sessionId"]
    result: list[bytes | None] = []

    def prompt() -> None:
        result.append(
            server.handle_json(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": "blocking-prompt",
                        "method": "session/prompt",
                        "params": {
                            "sessionId": session_id,
                            "prompt": [{"type": "text", "text": "Wait"}],
                        },
                    }
                ).encode()
            )
        )

    thread = threading.Thread(target=prompt)
    thread.start()
    assert blocking.started.wait(timeout=5)
    cancellation = server.handle_json(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "method": "session/cancel",
                "params": {"sessionId": session_id},
            }
        ).encode()
    )
    assert cancellation is None
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert json.loads(result[0])["result"] == {"stopReason": "cancelled"}
    binding = server.registry.resolve(session_id)
    events = runtime.store.read_stream(session_stream_id(binding.session))
    assert "model.execution.cancelled" in [event.event_type for event in events]


def test_acp_malformed_lifecycle_and_contract_are_bounded(tmp_path: Path):
    server, _, _, _, emitted = _server(tmp_path)
    before = _call(
        server,
        "session/new",
        {"cwd": str(tmp_path / "workspace"), "mcpServers": []},
        "before-init",
    )
    assert before["error"]["code"] == ACP_JSONRPC_ERRORS["not_initialized"]
    for payload in (
        b"{broken",
        b'{"jsonrpc":"2.0","jsonrpc":"2.0","id":1,"method":"initialize"}',
        b'"' + b"x" * MAX_ACP_REQUEST_BYTES + b'"',
    ):
        response = server.handle_json(payload)
        assert response is not None
        assert json.loads(response)["error"]["code"] == ACP_JSONRPC_ERRORS["parse_error"]

    initialize_request = {
        "jsonrpc": "2.0",
        "id": "schema-init",
        "method": "initialize",
        "params": {"protocolVersion": 9, "clientCapabilities": {}},
    }
    initialize_response = json.loads(
        server.handle_json(json.dumps(initialize_request).encode())
    )
    assert initialize_response["result"]["protocolVersion"] == 1
    session_id = _new(server, tmp_path / "workspace", "schema-new")["result"]["sessionId"]
    _call(
        server,
        "session/prompt",
        {"sessionId": session_id, "prompt": [{"type": "text", "text": "Schema"}]},
        "schema-prompt",
    )
    schema = json.loads(
        (ROOT / "contracts/product/acp-server-message.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(initialize_request)
    validator.validate(initialize_response)
    validator.validate(json.loads(emitted[-1]))
