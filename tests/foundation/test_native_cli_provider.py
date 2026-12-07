from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from pathlib import Path

import pytest

import agent_rocko.native_cli_provider as native_cli_provider
from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.harness_event_store import HarnessEventStore, operation_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
)
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.native_cli_provider import (
    CodexCliModelAdapter,
    GrokCliModelAdapter,
)


def _request(*, stream: bool = True, require_json: bool = False) -> ModelRequest:
    return ModelRequest(
        "native-request-1",
        (
            ModelMessage("system", "immutable system"),
            ModelMessage("system", "role and selected skill"),
            ModelMessage("user", "answer the bounded request"),
        ),
        stream=stream,
        require_json_object=require_json,
    )


def _captured(
    stdout: bytes,
    *,
    stderr: bytes = b"",
    returncode: int = 0,
) -> native_cli_provider._CapturedProcess:
    lines = stdout.splitlines(keepends=True)
    return native_cli_provider._CapturedProcess(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        stdout_lines=tuple(
            (line, 2_000_000 + index * 1000) for index, line in enumerate(lines)
        ),
        started_at_ns=1,
        completed_at_ns=2,
        started_monotonic_ns=1_000_000,
        completed_monotonic_ns=3_000_000,
    )


@pytest.mark.parametrize('adapter_type', [CodexCliModelAdapter, GrokCliModelAdapter])
@pytest.mark.parametrize('valid', [False, True])
@pytest.mark.parametrize('portable_route', [False, True])
def test_host_bound_no_tool_workflow_review_uses_exact_schema_and_rejects_fake_tools(tmp_path, monkeypatch, adapter_type, valid, portable_route):
    from agent_rocko.orchestration_review import workflow_review_schema
    value = {'schema_version':2,'plan_sha256':'a'*64,'verdict':'approved','summary':'Verified',
             'evidence_sha256':['b'*64],'blocking_findings':[],'suggested_tasks':[]} if valid else {
             'name':'search_tool','arguments':{'query':'orchestrators.read','limit':10}}
    content = json.dumps(value)
    original = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    if portable_route:
        from agent_rocko.gateway_cli_routes import GatewayCliRoutes
        owner = GatewayCliRoutes(tmp_path, installed=lambda _: True, adapter_factory=lambda *args: original)
        selected = owner.executor('model-route:cli/' + ('codex' if adapter_type is CodexCliModelAdapter else 'grok'))
        runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'events.sqlite3'), original)
        adapter, request, _ = runtime._recursive_model_request(operation_id='portable-review',workload_id='review',
            attempt=1,role='reviewer',routing_phase='operation.repository-analysis.reviewer',
            prompt='Review supplied inline evidence',max_output_tokens=1000,stream=False,
            review_contract='orchestration.v2', executor=selected)
        assert adapter.owner is owner and adapter.adapter is not original
    else:
        adapter = original.bind_review_contract('orchestration.v2')
        request = _request(stream=False,require_json=True)
    observed = []
    def run(command, **kwargs):
        if adapter_type is CodexCliModelAdapter:
            schema = json.loads(Path(command[command.index('--output-schema')+1]).read_text())
            prompt = json.loads(kwargs['stdin_bytes'])
            stdout = json.dumps({'type':'item.completed','item':{'type':'agent_message','text':content}})+'\n'
            stdout += json.dumps({'type':'turn.completed','usage':{'input_tokens':10,'output_tokens':20}})+'\n'
        else:
            schema = json.loads(command[command.index('--json-schema')+1])
            prompt = json.loads(Path(command[command.index('--prompt-file')+1]).read_bytes())
            if prompt.get('type') == 'acp':
                prompt = json.loads(prompt['content'][0]['text'])
            stdout = json.dumps({'result':{'text':content,'model':'grok-4.6','stopReason':'end_turn'}})
        assert schema == workflow_review_schema()
        assert schema['additionalProperties'] is False and len(schema['required']) == 7
        assert prompt['response_contract'] == 'orchestration.v2'
        assert 'No callable AR application tools' in prompt['instructions']
        observed.append(command)
        return _captured(stdout.encode())
    monkeypatch.setattr(native_cli_provider, '_run_bounded_process', run)
    if valid:
        assert adapter.execute(request).content == content
    else:
        with pytest.raises(ModelProviderError) as failure:
            adapter.execute(request)
        assert failure.value.code == 'review_contract_invalid'
    assert len(observed) == 1
    assert getattr(original, '_review_contract', None) is None
    assert not list(tmp_path.glob('agent-rocko-*.json'))


def test_recursive_workflow_review_binds_native_schema_without_a_public_request_schema(tmp_path):
    reviewer = GrokCliModelAdapter(executable=sys.executable,workspace_root=tmp_path,scratch_root=tmp_path)
    worker = CodexCliModelAdapter(executable=sys.executable,workspace_root=tmp_path,scratch_root=tmp_path)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'events.sqlite3'),worker,reviewer=reviewer)
    bound,request,_ = runtime._recursive_model_request(operation_id='review-operation',workload_id='review',
        attempt=1,role='reviewer',routing_phase='operation.repository-analysis.reviewer',
        prompt='Review supplied inline evidence',max_output_tokens=1000,stream=False,review_contract='orchestration.v2')
    assert bound is not reviewer and bound._review_schema(request)
    assert not request.tools and request.require_json_object
    assert 'response_schema' not in request.as_dict()


@pytest.mark.parametrize("adapter_type", [CodexCliModelAdapter, GrokCliModelAdapter])
def test_sibling_cli_dispatches_keep_exact_private_mcp_callers(
    monkeypatch, tmp_path, adapter_type
):
    from concurrent.futures import ThreadPoolExecutor

    adapter = adapter_type(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
        mcp_executable=sys.executable, environment={"AR_MCP_CALLER_ID": "user"},
    )
    barrier = threading.Barrier(2)
    calls = {}

    def run(command, **kwargs):
        barrier.wait(timeout=5)
        caller = kwargs["environment"]["AR_MCP_CALLER_ID"]
        calls[caller] = command
        raise ModelProviderError("qualification_probe", "process boundary observed")

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    def execute(caller):
        bound = adapter.bind_caller(caller)
        with pytest.raises(ModelProviderError, match="process boundary observed"):
            bound.execute(_request())

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(execute, ["child-one", "child-two"]))
    assert set(calls) == {"child-one", "child-two"}
    assert adapter.environment["AR_MCP_CALLER_ID"] == "user"
    if adapter_type is CodexCliModelAdapter:
        for caller, command in calls.items():
            assert f'mcp_servers.agent_rocko.env.AR_MCP_CALLER_ID="{caller}"' in command
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize("caller", ["", "user", "../other\nuser", "x" * 97])
def test_native_cli_caller_binding_rejects_ambiguous_identity(tmp_path, caller):
    adapter = CodexCliModelAdapter(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path
    )
    with pytest.raises(ValueError, match="exact capsule identity"):
        adapter.bind_caller(caller)


def test_codex_cli_uses_ephemeral_read_only_jsonl_and_normalizes_result(
    monkeypatch, tmp_path: Path
):
    monkeypatch.setenv("UNRELATED_SECRET_FOR_TEST", "must-not-reach-cli")
    calls = []
    stdout = b"\n".join(
        (
            b'{"type":"thread.started","thread_id":"thread-secret-free"}',
            b'{"type":"item.completed","item":{"type":"agent_message","text":"codex answer"}}',
            b'{"type":"turn.completed","usage":{"input_tokens":11,"cached_input_tokens":2,"output_tokens":3}}',
        )
    ) + b"\n"

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return _captured(stdout)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )
    streamed = []

    result = adapter.execute(
        _request(),
        on_stream_event=lambda event: streamed.append(event),
    )

    command, call = calls[0]
    assert command[1:3] == ["exec", "--json"]
    assert "--ephemeral" in command
    assert "--ignore-user-config" in command
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert command[-1] == "-"
    payload = json.loads(call["stdin_bytes"])
    assert "UNRELATED_SECRET_FOR_TEST" not in call["environment"]
    assert [message["role"] for message in payload["messages"]] == [
        "system",
        "system",
        "user",
    ]
    assert result.content == "codex answer"
    assert result.usage is not None
    assert result.usage.as_dict() == {
        "prompt_tokens": 11,
        "completion_tokens": 3,
        "total_tokens": 14,
    }
    assert result.response_sha256 == hashlib.sha256(b"codex answer").hexdigest()
    assert result.time_to_first_token_ms > 0
    assert [event.delta for event in streamed] == ["codex answer"]


def test_cli_inherits_only_safe_environment_and_explicit_overrides(
    monkeypatch, tmp_path: Path
):
    monkeypatch.setenv("UNRELATED_SECRET_FOR_TEST", "must-not-reach-cli")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
        environment={"EXPLICIT_CLI_CREDENTIAL": "credential-value"},
    )

    assert adapter.environment["CODEX_HOME"] == str(tmp_path / "codex-home")
    assert adapter.environment["EXPLICIT_CLI_CREDENTIAL"] == "credential-value"
    assert "UNRELATED_SECRET_FOR_TEST" not in adapter.environment


@pytest.mark.parametrize("require_json", [False, True])
def test_codex_cli_registers_required_ar_mcp_without_user_config(
    monkeypatch, tmp_path: Path, require_json: bool
):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return _captured(
            (json.dumps({"type": "item.completed", "item": {
                "type": "agent_message",
                "text": '{"answer":"ok"}' if require_json else "ok",
            }}) + '\n{"type":"turn.completed"}\n').encode()
        )

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
        mcp_executable=sys.executable,
    )

    adapter.execute(_request(stream=False, require_json=require_json))

    command = calls[0][0]
    overrides = [
        command[index + 1]
        for index, value in enumerate(command)
        if value == "--config"
    ]
    assert "--ignore-user-config" in command
    assert any(value.startswith("mcp_servers.agent_rocko.command=") for value in overrides)
    assert "mcp_servers.agent_rocko.required=true" in overrides
    for feature in ("shell_tool", "apps", "plugins", "goals"):
        assert f"features.{feature}=false" not in overrides


def test_grok_cli_uses_bounded_prompt_file_and_removes_it(
    monkeypatch, tmp_path: Path
):
    calls = []
    stdout = json.dumps(
        {
            "result": {
                "text": '{"answer":"grok answer"}',
                "model": "grok-4.5",
                "stopReason": "end_turn",
                "usage": {"inputTokens": 7, "outputTokens": 2},
            }
        },
        separators=(",", ":"),
    ).encode()

    def run(command, **kwargs):
        prompt_path = Path(command[command.index("--prompt-file") + 1])
        calls.append((command, kwargs, prompt_path, prompt_path.read_bytes()))
        return _captured(stdout)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    adapter = GrokCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )

    result = adapter.execute(_request(stream=False, require_json=True))

    command, call, prompt_path, prompt = calls[0]
    assert call["stdin_bytes"] == b""
    assert command[command.index("--output-format") + 1] == "streaming-json"
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert command[command.index("--permission-mode") + 1] == "plan"
    assert "--tools=" not in command
    assert "--disable-web-search" in command
    removed = command[command.index("--disallowed-tools") + 1].split(",")
    assert "run_terminal_command" in removed and len(removed) == 40
    # The installed CLI's other names for a shell or file tool are removed too, so plan mode never has to gate one.
    assert {"bash", "hashline_read", "LS", "TodoWrite"} <= set(removed)
    # Names Grok CLI 1.0.97+ no longer knows are left out: each would print a warning on every call.
    assert not set(removed) & {"Bash", "PowerShell", "MultiEdit", "ToolSearch", "CronCreate"}
    assert "--max-turns" not in command
    assert "--no-subagents" in command
    assert "--verbatim" in command
    assert "--no-plan" not in command
    prompt_document = json.loads(prompt)
    assert prompt_document["type"] == "acp"
    assert prompt_document["content"][0]["type"] == "text"
    assert (
        json.loads(prompt_document["content"][0]["text"])["response_contract"]
        == "json_object"
    )
    assert not prompt_path.exists()
    assert result.content == '{"answer":"grok answer"}' 
    assert result.observed_model == "grok-4.5"
    assert result.finish_reason == "end_turn"
    assert result.usage is not None
    assert result.usage.total_tokens == 9


def test_grok_cli_translates_paths_at_the_windows_interop_boundary(
    monkeypatch, tmp_path: Path
):
    translated = []

    def translate(executable, path):
        translated.append((executable, path))
        return "windows/prompt.json" if path.name == "prompt.json" else "windows/workspace"

    monkeypatch.setattr(native_cli_provider, "_native_cli_path_argument", translate)
    adapter = GrokCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )
    prompt_path = tmp_path / "prompt.json"

    command = adapter._command(_request(stream=False), prompt_path)

    assert command[command.index("--cwd") + 1] == "windows/workspace"
    assert command[command.index("--prompt-file") + 1] == "windows/prompt.json"
    assert translated == [
        (adapter.executable, adapter.workspace_root),
        (adapter.executable, prompt_path),
    ]


def test_grok_cli_constrains_the_existing_mediated_tool_protocol(tmp_path: Path):
    definition = ModelToolDefinition(
        "repository_file_hash",
        "Hash one bounded file.",
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )
    request = ModelRequest(
        "grok-tool-schema-1",
        (ModelMessage("user", "Hash README.md."),),
        tools=(definition,),
    )
    adapter = GrokCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )

    command = adapter._command(request, tmp_path / "prompt.json")
    assert command[command.index("--permission-mode") + 1] == "plan"
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert "--no-plan" not in command
    assert "--no-subagents" in command and "--disable-web-search" in command
    schema = json.loads(command[command.index("--json-schema") + 1])

    assert schema["properties"]["type"]["enum"] == ["assistant", "tool_calls"]
    assert schema["properties"]["calls"]["items"]["properties"]["name"][
        "enum"
    ] == ["repository_file_hash"]


def test_wsl_windows_path_is_bounded_and_uses_interop_safe_separators(
    monkeypatch, tmp_path: Path
):
    completed = native_cli_provider.subprocess.CompletedProcess(
        ["wslpath"],
        0,
        stdout=b"\\\\wsl.localhost\\AgentRocko\\var\\prompt.json\n",
        stderr=b"",
    )
    monkeypatch.setattr(
        native_cli_provider.subprocess,
        "run",
        lambda *args, **kwargs: completed,
    )

    translated = native_cli_provider._wsl_windows_path(tmp_path / "prompt.json")

    assert translated == "//wsl.localhost/AgentRocko/var/prompt.json"


def test_cli_failure_records_only_a_bounded_diagnostic_receipt(
    monkeypatch, tmp_path: Path
):
    secret_diagnostic = b"provider failure with credential secret-value"
    monkeypatch.setattr(
        native_cli_provider,
        "_run_bounded_process",
        lambda *args, **kwargs: _captured(
            b"", stderr=secret_diagnostic, returncode=17
        ),
    )
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )

    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())

    message = str(caught.value)
    assert "secret-value" not in message
    assert hashlib.sha256(secret_diagnostic).hexdigest() in message
    assert caught.value.status_code is None
    assert caught.value.process_returncode == 17


def test_cli_rejects_malformed_machine_output(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        native_cli_provider,
        "_run_bounded_process",
        lambda *args, **kwargs: _captured(b"not-json\n"),
    )
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )

    with pytest.raises(ModelProviderError, match="invalid JSONL"):
        adapter.execute(_request())


@pytest.mark.parametrize("with_mcp", [False, True])
def test_codex_cli_projects_exact_tool_protocol_and_normalizes_requested_call(
    monkeypatch,
    tmp_path: Path,
    with_mcp: bool,
):
    tool_response = json.dumps(
        {
            "type": "tool_calls",
            "calls": [
                {
                    "call_id": "call-native-hash-1",
                    "name": "repository_file_hash",
                    "arguments": {"path": "README.md"},
                }
            ],
        },
        separators=(",", ":"),
    )
    stdout = (
        json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": tool_response},
            },
            separators=(",", ":"),
        ).encode()
        + b'\n{"type":"turn.completed"}\n'
    )
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return _captured(stdout)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    definition = ModelToolDefinition(
        "repository_file_hash",
        "Hash one bounded file.",
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )
    request = ModelRequest(
        "native-tool-request-1",
        (ModelMessage("user", "Hash README.md."),),
        stream=True,
        tools=(definition,),
    )
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
        mcp_executable=sys.executable if with_mcp else None,
    )
    events = []

    result = adapter.execute(request, on_stream_event=events.append)

    prompt = json.loads(calls[0][1]["stdin_bytes"])
    command = calls[0][0]
    assert ('mcp_servers.agent_rocko.enabled=false' in command) is with_mcp
    assert ('mcp_servers.agent_rocko.required=false' in command) is with_mcp
    assert 'mcp_servers.agent_rocko.enabled=true' not in command
    assert '--ignore-user-config' in command
    assert command[command.index('--sandbox') + 1] == 'read-only'
    for feature in ("shell_tool", "apps", "plugins", "goals"):
        assert f"features.{feature}=false" in command
    assert prompt["response_contract"] == "assistant_or_tool_calls_json_arguments_v1"
    assert prompt["tools"] == [definition.as_dict()]
    assert result.content == ""
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls[0].name == "repository_file_hash"
    assert result.tool_calls[0].arguments == {"path": "README.md"}
    assert events[0].event_type == "tool.delta"


def test_native_cli_tool_protocol_rejects_undisclosed_name(monkeypatch, tmp_path: Path):
    tool_response = json.dumps(
        {
            "type": "tool_calls",
            "calls": [
                {
                    "call_id": "call-native-unknown-1",
                    "name": "unknown_tool",
                    "arguments": {},
                }
            ],
        },
        separators=(",", ":"),
    )
    stdout = (
        json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": tool_response},
            },
            separators=(",", ":"),
        ).encode()
        + b'\n{"type":"turn.completed"}\n'
    )
    monkeypatch.setattr(
        native_cli_provider,
        "_run_bounded_process",
        lambda *args, **kwargs: _captured(stdout),
    )
    request = ModelRequest(
        "native-tool-request-unknown",
        (ModelMessage("user", "Request an unknown tool."),),
        stream=False,
        tools=(
            ModelToolDefinition(
                "known_tool",
                "One known tool.",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": [],
                },
            ),
        ),
    )
    adapter = CodexCliModelAdapter(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )

    with pytest.raises(ModelProviderError) as error:
        adapter.execute(request)
    assert error.value.code == "unauthorized_tool_call"


def test_process_runner_observes_cancellation_before_start(tmp_path: Path):
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(ModelExecutionCancelled):
        native_cli_provider._run_bounded_process(
            [sys.executable, "--version"],
            stdin_bytes=b"",
            cwd=tmp_path,
            environment={},
            timeout_seconds=5,
            cancellation=cancellation,
        )


def test_process_runner_reports_one_exact_started_and_stopped_incarnation(
    tmp_path: Path,
):
    events = []

    class Observer:
        def process_started(self, **event):
            events.append(("started", event))

        def process_stopped(self, **event):
            events.append(("stopped", event))

    captured = native_cli_provider._run_bounded_process(
        [sys.executable, "-c", "print('ok')"],
        stdin_bytes=b"",
        cwd=tmp_path,
        environment=dict(os.environ),
        timeout_seconds=5,
        cancellation=None,
        process_observer=Observer(),
    )

    assert captured.returncode == 0
    assert captured.stdout.strip() == b"ok"
    assert [kind for kind, _event in events] == ["started", "stopped"]
    assert events[0][1]["pid"] == events[1][1]["pid"]
    assert events[0][1]["process_start_token"] == events[1][1][
        "process_start_token"
    ]
    assert events[1][1]["reason"] == "native_cli_exited"


def test_process_runner_delivers_progress_before_the_child_can_finish(tmp_path: Path):
    release = tmp_path / "progress-observed"
    program = (
        "import pathlib,time; print('tool started',flush=True); "
        f"p=pathlib.Path({str(release)!r}); "
        "deadline=time.monotonic()+4\n"
        "while not p.exists() and time.monotonic()<deadline: time.sleep(.01)\n"
        "assert p.exists(), 'progress was buffered until process exit'\n"
        "print('tool completed',flush=True)"
    )
    observed = []

    def progress(line):
        observed.append(line.strip())
        release.write_text("observed", encoding="ascii")

    captured = native_cli_provider._run_bounded_process(
        [sys.executable, "-c", program], stdin_bytes=b"", cwd=tmp_path,
        environment=dict(os.environ), timeout_seconds=5, cancellation=None,
        on_stdout_line=progress,
    )
    assert captured.returncode == 0
    assert observed == [b"tool started", b"tool completed"]


def test_codex_projects_tool_lifecycle_without_exposing_reasoning(monkeypatch, tmp_path: Path):
    events = [
        {"type": "item.started", "item": {"id": "reason", "type": "reasoning", "text": "private reasoning"}},
        {"type": "item.started", "item": {"id": "cmd", "type": "command_execution", "command": "pwd"}},
        {"type": "item.completed", "item": {"id": "cmd", "type": "command_execution", "command": "pwd", "exit_code": 1}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Command failed"}},
        {"type": "turn.completed"},
    ]
    lines = [json.dumps(event).encode() for event in events]

    def run(_command, **kwargs):
        for line in lines:
            kwargs["on_stdout_line"](line)
        return _captured(b"\n".join(lines) + b"\n")

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    streamed = []
    result = adapter.execute(_request(), on_stream_event=streamed.append)
    assert [event.sequence for event in streamed] == [1, 2, 3]
    assert [event.activity["status"] for event in streamed if event.activity] == ["running", "failed"]
    assert streamed[-1].delta == result.content == "Command failed"
    assert "private reasoning" not in str(streamed)


def test_codex_worker_and_grok_reviewer_use_one_canonical_routed_operation(
    monkeypatch, tmp_path: Path
):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if "exec" in command:
            return _captured(
                b'{"type":"item.completed","item":{"type":"agent_message","text":"evidence-bound analysis"}}\n'
                b'{"type":"turn.completed","usage":{"input_tokens":13,"output_tokens":4}}\n'
            )
        return _captured(
            json.dumps(
                {
                    "text": json.dumps({
                        "verdict": "approved", "summary": "verified",
                        "evidence_sha256": [hashlib.sha256(b"evidence-bound analysis").hexdigest()],
                        "blocking_findings": [],
                    }),
                    "model": "grok-reviewer",
                    "usage": {"inputTokens": 9, "outputTokens": 4},
                },
                separators=(",", ":"),
            ).encode()
        )

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    worker = CodexCliModelAdapter(
        model="codex-worker",
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )
    reviewer = GrokCliModelAdapter(
        model="grok-reviewer",
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts",
    )
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build-native-cli-test",
        "instance-native-cli-test",
        "session-native-cli-test",
    )

    outcome = runtime.analyze_repository(
        session,
        operation_id="operation-native-cli-test",
        request_id="request-native-cli-test",
        objective="Analyze the sample evidence",
        repository_root=repository,
        inspection_paths=("sample.txt",),
        start=True,
    )

    assert outcome.status == "completed"
    assert outcome.result.content == "evidence-bound analysis"
    assert outcome.review.verdict == "approved"
    assert len(calls) == 2
    events = runtime.store.read_stream(
        operation_stream_id(session, "operation-native-cli-test")
    )
    worker_start = next(
        event for event in events if event.event_type == "model.worker.started"
    )
    reviewer_start = next(
        event for event in events if event.event_type == "model.reviewer.started"
    )
    assert worker_start.payload["routing_receipt"]["route"]["provider_id"] == (
        "openai.codex-cli"
    )
    assert reviewer_start.payload["routing_receipt"]["route"]["provider_id"] == (
        "xai.grok-cli"
    )
    assert runtime.store.verify_stream(
        operation_stream_id(session, "operation-native-cli-test")
    )


@pytest.mark.parametrize(
    "status,nested,content,expected_exc,expected_code,expected_msg",
    [
        # A provider self-cancellation is not an explicit caller stop.
        ("cancelled", False, True, ModelProviderError, "provider_cancelled", None),
        ("cancelled", False, False, ModelProviderError, "provider_cancelled", None),
        ("cancelled", True, True, ModelProviderError, "provider_cancelled", None),
        ("cancelled", True, False, ModelProviderError, "provider_cancelled", None),
        ("canceled", False, True, ModelProviderError, "provider_cancelled", None),
        ("canceled", False, False, ModelProviderError, "provider_cancelled", None),
        ("canceled", True, True, ModelProviderError, "provider_cancelled", None),
        ("canceled", True, False, ModelProviderError, "provider_cancelled", None),
        # Failed/error
        ("failed", False, True, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("failed", False, False, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("failed", True, True, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("failed", True, False, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("error", False, True, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("error", False, False, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("error", True, True, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
        ("error", True, False, ModelProviderError, "provider_failed", "Grok CLI reported a failed execution"),
    ]
)
def test_grok_result_cancel_fail(tmp_path, monkeypatch, status, nested, content, expected_exc, expected_code, expected_msg):
    doc = { "stopReason": status }
    if content:
        doc["content"] = "foo"
    if nested:
        doc = { "result": doc }
    def fake_run_bounded_process(*a, **k):
        return _captured(json.dumps(doc).encode())
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", fake_run_bounded_process)
    adapter = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    req = _request(stream=False)
    with pytest.raises(expected_exc) as excinfo:
        adapter.execute(req)
    if expected_exc is ModelProviderError:
        assert not isinstance(excinfo.value, ModelExecutionCancelled)
        assert excinfo.value.code == expected_code
        if expected_msg is not None:
            raw = json.dumps(doc).encode()
            assert str(excinfo.value) == (expected_msg + '; diagnostic receipt '
                f'sha256={hashlib.sha256(raw).hexdigest()} bytes={len(raw)}')
            assert excinfo.value.process_returncode == 0
    elif expected_exc is ModelExecutionCancelled:
        assert excinfo.value.code == "cancelled"

@pytest.mark.parametrize(
    "document,expected_content",
    [
        ({"stopReason": "stop", "content": "foo"}, "foo"),
        ({"stopReason": "end_turn", "content": "bar"}, "bar"),
        ({"stopReason": "length", "content": "baz"}, "baz"),
        ({"result": {"stopReason": "stop", "content": "foo"}}, "foo"),
        ({"content": "plain"}, "plain"),
    ]
)
def test_grok_result_success(tmp_path, monkeypatch, document, expected_content):
    def fake_run_bounded_process(*a, **k):
        return _captured(json.dumps(document).encode())
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", fake_run_bounded_process)
    adapter = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    req = _request(stream=False)
    result = adapter.execute(req)
    assert expected_content in result.content

@pytest.mark.parametrize(
    "bad_json",
    [
        b"{not valid json}",
        b"42",
        b'"just a string"',
        b"[]",
        b"",
    ]
)
def test_grok_result_malformed_json(tmp_path, monkeypatch, bad_json):
    def fake_run_bounded_process(*a, **k):
        return _captured(bad_json)
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", fake_run_bounded_process)
    adapter = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    req = _request(stream=False)
    with pytest.raises(ModelProviderError) as excinfo:
        adapter.execute(req)
    assert excinfo.value.code == "invalid_response"

def test_grok_result_tempfile_cleanup(tmp_path, monkeypatch):
    document = {"stopReason": "cancelled", "content": "foo"}
    def fake_run_bounded_process(*a, **k):
        return _captured(json.dumps(document).encode())
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", fake_run_bounded_process)
    adapter = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    req = _request(stream=False)
    with pytest.raises(ModelProviderError) as excinfo:
        adapter.execute(req)
    assert excinfo.value.code == "provider_cancelled"
    # Check no temp Grok prompt files remain
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize("adapter_type", [GrokCliModelAdapter, CodexCliModelAdapter])
@pytest.mark.parametrize("returncode,stdout", [
    (0, b'{"stopReason":"cancelled"}'),
    (0, b'invalid machine output'),
    (1, b'failed provider output'),
])
def test_actual_caller_stop_at_process_exit_precedes_provider_parsing(
    tmp_path, monkeypatch, adapter_type, returncode, stdout,
):
    cancellation = threading.Event()
    events = []

    def finish_with_caller_stop(*args, **kwargs):
        cancellation.set()
        return _captured(stdout, returncode=returncode)

    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process", finish_with_caller_stop,
    )
    adapter = adapter_type(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
    )
    with pytest.raises(ModelExecutionCancelled):
        adapter.execute(
            _request(), cancellation=cancellation, on_stream_event=events.append,
        )
    assert not events
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))
