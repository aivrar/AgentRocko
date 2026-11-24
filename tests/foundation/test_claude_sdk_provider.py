"""Claude SDK protocol/authority boundaries, without paid model calls."""
import asyncio
import json
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.claude_sdk_worker import run
from agent_rocko.harness_bootstrap import _adapter
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolDefinition
from .test_native_cli_provider import _captured, _request


class Assistant(SimpleNamespace):
    pass


class Result(SimpleNamespace):
    pass


class System(SimpleNamespace):
    pass


class Tool(SimpleNamespace):
    pass


class Stream(SimpleNamespace):
    pass


def messages():
    return [System(subtype="init", data={"tools": [], "mcp_servers": []}),
            Assistant(error=None, parent_tool_use_id=None, content=[], model="claude-sonnet-qualified",
                      stop_reason="end_turn", message_id="msg_test_response"),
            Result(subtype="success", is_error=False, num_turns=1, stop_reason="end_turn",
                   terminal_reason="completed", permission_denials=[], deferred_tool_use=None,
                   result="Exact answer", usage={"input_tokens": 12, "cache_read_input_tokens": 8,
                   "cache_creation_input_tokens": 4, "output_tokens": 6})]


def worker(rows, **kwargs):
    calls = []
    async def query(**kwargs):
        calls.append(kwargs)
        for row in rows:
            yield row
    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, AssistantMessage=Assistant,
                          SystemMessage=System, ResultMessage=Result, ToolUseBlock=Tool, StreamEvent=Stream)
    value = asyncio.run(run("AR request", model="sonnet", effort="high", max_output_tokens=1536,
                           timeout_seconds=60, sdk=sdk, **kwargs))
    return value, calls[0]["options"]


def test_the_worker_says_when_it_starts_thinking_and_writing_and_nothing_else(capsys):
    def block(kind):
        return Stream(event={"type": "content_block_start", "index": 0, "content_block": {"type": kind}},
                      parent_tool_use_id=None)
    rows = messages()
    rows[1:1] = [block("thinking"), block("thinking"), block("text"), block("tool_use_unknown"), block("text")]
    value, _ = worker(rows)
    assert value["content"] == "Exact answer"
    assert capsys.readouterr().out.splitlines() == [
        '{"type":"progress","stage":"thinking"}', '{"type":"progress","stage":"writing"}']


def test_a_long_block_repeats_its_stage_so_the_watch_sees_it_working(capsys, monkeypatch):
    # Source147: one line per change left a long thinking block or tool call silent past the watch's quiet limit.
    import agent_rocko.claude_sdk_worker as module
    now = [0.0]
    monkeypatch.setattr(module, "_clock", lambda: now[0])
    monkeypatch.setattr(module, "_progress", {"stage": None, "lines": 0, "at": None})

    class Timed(Stream):
        @property
        def event(self):
            now[0] = self.at  # The worker reads each event as it arrives.
            return self.body

    def at(seconds, kind, **body):
        return Timed(at=seconds, body={"type": kind, "index": 0, **body}, parent_tool_use_id=None)
    rows = messages()
    rows[1:1] = [at(0, "content_block_start", content_block={"type": "thinking"}),
                 at(4, "content_block_delta", delta={"type": "thinking_delta"}),
                 at(11, "content_block_delta", delta={"type": "thinking_delta"}),
                 at(12, "content_block_start", content_block={"type": "text"}),
                 at(19, "content_block_delta", delta={"type": "text_delta"}),
                 at(23, "content_block_delta", delta={"type": "text_delta"})]
    value, _ = worker(rows)
    assert value["content"] == "Exact answer"
    thinking, writing = '{"type":"progress","stage":"thinking"}', '{"type":"progress","stage":"writing"}'
    assert capsys.readouterr().out.splitlines() == [thinking, thinking, writing, writing]


def test_a_structured_answer_and_the_start_of_a_response_are_seen(capsys):
    started = Stream(event={"type": "message_start", "message": {"id": "msg_test_response"}}, parent_tool_use_id=None)
    tool = Stream(event={"type": "content_block_start", "index": 0, "content_block": {
        "type": "tool_use", "id": "toolu_structured", "name": "StructuredOutput"}}, parent_tool_use_id=None)
    rows = messages()
    rows[1:1] = [started]
    worker(rows)
    assert capsys.readouterr().out.splitlines() == ['{"type":"progress","stage":"thinking"}']
    rows = messages()
    rows[1:1] = [tool]
    from agent_rocko.claude_sdk_worker import SdkBoundaryError
    try:
        worker(rows)
    except SdkBoundaryError:
        pass  # A tool block with no host tools is refused later; its stage was printed when it started.
    assert capsys.readouterr().out.splitlines()[:1] == ['{"type":"progress","stage":"writing"}']


def test_sdk_preserves_boundaries_usage_and_exact_observed_model():
    value, options = worker(messages())
    assert value["model"] == "claude-sonnet-qualified"
    assert value["usage"] == {"prompt_tokens": 24, "completion_tokens": 6, "total_tokens": 30}
    assert options.tools == options.allowed_tools == options.skills == options.setting_sources == []
    assert options.mcp_servers == {} and options.strict_mcp_config
    assert options.permission_mode == "dontAsk" and options.max_turns == 1
    assert options.continue_conversation is False
    assert options.env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "1536"
    assert options.env["CLAUDE_CODE_MAX_RETRIES"] == "0"
    assert options.env["DISABLE_COMPACT"] == options.env["CLAUDE_CODE_DISABLE_ATTACHMENTS"] == "1"
    assert "no-session-persistence" in options.extra_args


def test_the_cache_read_count_reaches_the_result_so_every_cli_call_is_measured(tmp_path, monkeypatch):
    from agent_rocko.model_context_budget import usage_observation  # Source230
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    value, _ = worker(messages())
    assert value["cached_prompt_tokens"] == 8 and value["usage"]["prompt_tokens"] == 24
    monkeypatch.setattr("agent_rocko.native_cli_provider._run_bounded_process",
                        lambda command, **kwargs: _captured(json.dumps(value).encode()))
    result = adapter.bind_caller("worker").execute(_request())
    assert result.cached_prompt_tokens == 8
    observed = usage_observation(result)
    assert observed["provider_id"] == "anthropic.claude-sdk" and observed["prompt_tokens"] == 24
    for bad in (-1, 25, "8", None):
        assert adapter._parse(_captured(json.dumps({**value, "cached_prompt_tokens": bad}).encode())).cache_usage is None


@pytest.mark.parametrize("change", ["api_error", "turn_limit", "denial", "native_tool", "native_catalog",
                                   "nested_agent", "unknown_stop", "missing_terminal", "duplicate_terminal",
                                   "model_switch", "no_text", "bad_usage"])
def test_sdk_never_converts_failed_or_unauthorized_execution_to_success(change):
    rows = messages()
    if change == "api_error":
        rows[-1].is_error = True
    elif change == "turn_limit":
        rows[-1].terminal_reason = "max_turns"
    elif change == "denial":
        rows[-1].permission_denials = [{"tool": "Read"}]
    elif change == "native_tool":
        rows[1].content = [Tool(name="Bash")]
    elif change == "native_catalog":
        rows[0].data["tools"] = ["Read"]
    elif change == "nested_agent":
        rows[1].parent_tool_use_id = "worker"
    elif change == "unknown_stop":
        rows[-1].stop_reason = "tool_use"
    elif change == "missing_terminal":
        rows.pop()
    elif change == "duplicate_terminal":
        rows.append(rows[-1])
    elif change == "model_switch":
        rows.insert(2, Assistant(**{**vars(rows[1]), "model": "another-model"}))
    elif change == "no_text":
        rows[-1].result = None
    elif change == "bad_usage":
        rows[-1].usage["output_tokens"] = -1
    with pytest.raises(ValueError):
        worker(rows)


def test_output_exhaustion_is_failure_not_partial_success():
    rows = messages()
    rows[-1].stop_reason = "max_tokens"
    with pytest.raises(ValueError, match="exhausted the output token budget"):
        worker(rows)


@pytest.mark.parametrize("native_name", ["Bash", "application_workspaces_file"])
def test_structured_output_allows_only_bounded_formatter_and_preserves_host_envelope(native_name):
    rows = messages()
    rows[0].data['tools'] = ['StructuredOutput']
    rows[1].content = [Tool(name='StructuredOutput')]
    rows[-1].num_turns = 3
    rows[-1].stop_reason = 'tool_use'
    rows[-1].structured_output = {'response': {'type': 'assistant', 'content': 'Complete answer'}}
    value, options = worker(rows, response_schema='{"type":"object"}')
    assert json.loads(value['content']) == rows[-1].structured_output['response']
    assert options.output_format['schema']['required'] == ['response']
    assert options.output_format['schema']['additionalProperties'] is False
    assert options.max_turns == 2 and options.output_format['type'] == 'json_schema'
    assert options.allowed_tools == ['StructuredOutput']
    rows[1].content.append(Tool(name=native_name))
    with pytest.raises(ValueError, match='native tool'):
        worker(rows, response_schema='{"type":"object"}')


def test_sdk_channel_guidance_changes_only_host_tool_protocol():
    original = ("Process the Agent Rocko request envelope exactly. "
                "All tools are host-mediated. Return only the requested next response.")
    _, plain = worker(messages())
    assert plain.system_prompt == original
    for host_tools in (False, True):
        rows = messages()
        rows[0].data['tools'] = ['StructuredOutput']
        rows[-1].structured_output = {'response': {'type': 'assistant', 'content': 'Exact answer'}}
        schema = {'type': 'object'}
        if host_tools:
            schema['anyOf'] = [{'properties': {'type': {'const': 'tool_calls'}, 'calls': {'type': 'array'}}}]
        _, options = worker(rows, response_schema=json.dumps(schema))
        assert options.tools == [] and options.mcp_servers == {} and options.skills == options.plugins == []
        assert options.allowed_tools == ['StructuredOutput']
        if host_tools:
            assert 'inside that response object' in options.system_prompt
            assert 'Never invoke a host tool through an SDK-native tool_use block' in options.system_prompt
        else:
            assert options.system_prompt == original


def test_structured_mode_requires_structured_result_and_obeys_turn_cap():
    rows = messages()
    rows[-1].structured_output = None
    with pytest.raises(ValueError, match='no response'):
        worker(rows, response_schema='{"type":"object"}')
    rows[-1].structured_output = {'response': {'type': 'assistant', 'content': 'ok'}}
    rows.insert(2, Assistant(**{**vars(rows[1]), "message_id": "msg_second_response"}))
    rows.insert(3, Assistant(**{**vars(rows[1]), "message_id": "msg_third_response"}))
    with pytest.raises(ValueError, match='response limit'):
        worker(rows, response_schema='{"type":"object"}')


@pytest.mark.parametrize('output', [{}, {'response': 'text'},
    {'response': {'type': 'assistant', 'content': 'Answer'}, 'extra': 'ambiguous'}])
def test_sdk_wrapper_does_not_silently_drop_other_results(output):
    rows = messages()
    rows[-1].structured_output = output
    with pytest.raises(ValueError, match='no response'):
        worker(rows, response_schema='{"type":"object"}')


def test_assistant_failure_preserves_only_safe_diagnostics():
    from agent_rocko.claude_sdk_worker import SdkBoundaryError
    rows = messages()
    rows[1].error = 'invalid_request'
    with pytest.raises(SdkBoundaryError) as caught:
        worker(rows)
    # Source234: the terminal result's typed facts ride along; its text never does.
    assert caught.value.state == {'assistant_error': 'invalid_request', 'nested_agent': False,
                                  'subtype': 'success', 'terminal_reason': 'completed'}
    rows[1].error = 'private provider message'
    with pytest.raises(SdkBoundaryError) as caught:
        worker(rows)
    assert caught.value.state['assistant_error'] == 'unknown'


def test_sdk_raised_terminal_error_keeps_codes_without_provider_prose(tmp_path):
    from agent_rocko.claude_sdk_worker import failure_result
    error = RuntimeError('private transcript and provider prose')
    error.subtype = 'error_max_turns'
    error.terminal_reason = 'max_turns'
    error.api_error_status = 429
    error.data = {'secret': 'never export raw SDK data'}
    value = failure_result(error)
    assert value['reason'] is None
    assert value['state'] == {'subtype': 'error_max_turns', 'terminal_reason': 'max_turns',
                              'api_error_status': 429}
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError, match='error_max_turns') as caught:
        adapter._parse(_captured(json.dumps(value).encode()))
    assert 'private' not in str(caught.value) and 'secret' not in str(caught.value)


@pytest.mark.parametrize('status', [100, 429, 599, None, True, '429', 99, 600, 429.0])
def test_typed_terminal_status_crosses_failure_envelope_without_provider_prose(tmp_path, status):
    from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
    rows = messages()
    rows[-1].is_error = True
    rows[-1].terminal_reason = 'api_error'
    rows[-1].api_error_status = status
    rows[-1].result = 'private-provider-result'
    rows[-1].errors = ['private-provider-errors']
    with pytest.raises(SdkBoundaryError, match='successful model turn') as caught:
        worker(rows)
    payload = failure_result(caught.value)
    valid = type(status) is int and 100 <= status <= 599
    assert ('api_error_status' in payload['state']) is valid
    if valid:
        assert payload['state']['api_error_status'] == status
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as parent:
        adapter._parse(_captured(json.dumps(payload).encode()))
    assert parent.value.code == ('upstream_status' if valid else 'provider_failed')
    assert parent.value.status_code == (status if valid else None)
    assert 'api_error' in str(parent.value)
    assert ('"api_error_status": ' in str(parent.value)) is valid
    if valid:
        assert f'"api_error_status": {status}' in str(parent.value)
    assert 'private-provider' not in json.dumps(payload) + str(parent.value)


def test_adapter_uses_exact_ar_tools_isolated_login_and_no_ambient_api_billing(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ambient-secret")
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path,
        scratch_root=tmp_path, environment={"ANTHROPIC_API_KEY": "explicit-api-secret",
        "CLAUDE_CODE_USE_BEDROCK": "1"})
    assert not any(k.startswith("ANTHROPIC_") for k in adapter.environment)
    assert "CLAUDE_CODE_USE_BEDROCK" not in adapter.environment
    assert adapter.environment["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude-home" / ".claude")
    tool = ModelToolDefinition("repository_read", "Read exact file", {"type": "object",
        "additionalProperties": False, "properties": {"path": {"type": "string"}}, "required": ["path"]})
    request = replace(_request(), tools=(tool,), max_output_tokens=1024)
    calls = []
    def invoke(command, **kwargs):
        calls.append((command, kwargs))
        payload = json.loads(kwargs["stdin_bytes"].split(b"\x1e")[0])  # Source239: the header block
        assert payload["tools"][0]["name"] == "repository_read"
        value, _ = worker(messages())
        value["content"] = json.dumps({"type": "tool_calls", "calls": [
            {"call_id": "read", "name": "repository_read", "arguments": {"path": "a.py"}}]})
        return _captured(json.dumps(value).encode())
    monkeypatch.setattr("agent_rocko.native_cli_provider._run_bounded_process", invoke)
    result = adapter.bind_caller("worker").execute(request)
    assert result.finish_reason == "tool_calls" and len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "repository_read"
    assert result.observed_model == "claude-sonnet-qualified"
    command = calls[0][0]
    assert command[1] == "-I" and "claude_sdk_worker.py" in command[2]
    assert command[command.index("--max-output-tokens") + 1] == "1024"
    assert "--prompt-blocks" in command  # Source239: on by default
    from jsonschema import Draft7Validator
    schema = json.loads(command[command.index('--response-schema') + 1])
    validator = Draft7Validator(schema)
    assert validator.is_valid({'type': 'assistant', 'content': 'Complete answer'})
    assert not validator.is_valid({'type': 'assistant', 'content': 'Complete answer', 'calls': []})
    assert not validator.is_valid({'type': 'tool_calls', 'calls': []})
    assert validator.is_valid({'type': 'tool_calls', 'calls': [
        {'call_id': 'read', 'name': 'repository_read', 'arguments': {'path': 'a.py'}}]})


@pytest.mark.parametrize("value", [{"schema_version": 1, "error": "SDKError"}, {},
                                  {"schema_version": 1, "error": None, "content": "partial"}])
def test_adapter_rejects_failed_and_incomplete_wire_results(tmp_path, value):
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError):
        adapter._parse(_captured(json.dumps(value).encode()))


def test_bootstrap_uses_managed_sdk_or_explicit_python_without_initializing_mcp(tmp_path, monkeypatch):
    prefix = "AR_HARNESS_WORKER"
    monkeypatch.setenv(prefix + "_TRANSPORT", "claude_agent_sdk")
    monkeypatch.delenv(prefix + "_EXECUTABLE", raising=False)
    monkeypatch.setattr("agent_rocko.harness_bootstrap._native_mcp_executable",
                        lambda: pytest.fail("SDK route must not inspect MCP"))
    monkeypatch.setenv(prefix + "_REASONING_EFFORT", "")
    managed = _adapter(prefix, timeout_seconds=60, state_root=tmp_path)
    assert managed.managed_sdk_state_root == tmp_path and managed.reasoning_effort == "medium"
    monkeypatch.setenv(prefix + "_EXECUTABLE", sys.executable)
    adapter = _adapter(prefix, timeout_seconds=60, state_root=tmp_path)
    assert isinstance(adapter, ClaudeSdkModelAdapter)
    assert adapter.context_tokens == 32768 and adapter.route.model == "sonnet"
    assert adapter.mcp_executable is None and adapter.managed_cli_state_root is None
    monkeypatch.setenv(prefix + "_CREDENTIAL_ENV", "CLAUDE_TEST_KEY")
    monkeypatch.setenv("CLAUDE_TEST_KEY", "key")
    with pytest.raises(ValueError, match="isolated Claude plan login"):
        _adapter(prefix, timeout_seconds=60, state_root=tmp_path)


@pytest.mark.parametrize("data", [None, [], {}, {"tools": []}, {"mcp_servers": []},
    {"tools": None, "mcp_servers": []}, {"tools": "", "mcp_servers": []},
    {"tools": {}, "mcp_servers": []}, {"tools": [7], "mcp_servers": []},
    {"tools": [], "mcp_servers": None}, {"tools": [], "mcp_servers": ""},
    {"tools": [], "mcp_servers": {}}])
def test_sdk_requires_explicit_typed_initialization_boundary(data):
    rows = messages()
    rows[0].data = data
    with pytest.raises(ValueError, match="initialization"):
        worker(rows)


@pytest.mark.parametrize("change", ["absent", "late", "success_only"])
def test_sdk_requires_initialization_before_successful_execution(change):
    rows = messages()
    if change == "absent":
        rows.pop(0)
    elif change == "late":
        rows.insert(1, rows.pop(0))
    else:
        rows = [rows[-1]]
    with pytest.raises(ValueError, match="initialization"):
        worker(rows)


@pytest.mark.parametrize("kind", ["initialization", "assistant"])
def test_sdk_rejects_execution_after_terminal_result(kind):
    rows = messages()
    rows.append(rows[0] if kind == "initialization" else rows[1])
    with pytest.raises(ValueError, match="after terminal"):
        worker(rows)


def test_sdk_accepts_refreshed_initialization_and_ignores_unrelated_metadata():
    rows = messages()
    rows.insert(0, System(subtype="status", data={"status": "starting"}))
    rows.insert(3, System(subtype="init", data={"tools": [], "mcp_servers": [],
                                               "future_metadata": {"value": 1}}))
    rows.append(System(subtype="status", data={"status": "complete"}))
    value, _ = worker(rows)
    assert value["content"] == "Exact answer"


@pytest.mark.parametrize("data,diagnostic", [
    ({"tools": ["Read"], "mcp_servers": []}, "native tools"),
    ({"tools": [], "mcp_servers": [{"name": "external", "status": "connected"}]}, "native tools"),
    ({"tools": [], "mcp_servers": {}}, "initialization"),
    ({"tools": ["StructuredOutput"], "mcp_servers": []}, "native tools"),
])
def test_sdk_revalidates_refreshed_initialization(data, diagnostic):
    rows = messages()
    rows.insert(2, System(subtype="init", data=data))
    with pytest.raises(ValueError, match=diagnostic):
        worker(rows)


def test_sdk_preserves_failure_diagnostics_before_initialization():
    from agent_rocko.claude_sdk_worker import SdkBoundaryError
    rows = messages()[1:]
    rows[0].error = "authentication_failed"
    with pytest.raises(SdkBoundaryError, match="assistant failed") as caught:
        worker(rows)
    assert caught.value.state["assistant_error"] == "authentication_failed"
    rows = [messages()[-1]]
    rows[0].is_error = True
    with pytest.raises(SdkBoundaryError, match="successful model turn") as caught:
        worker(rows)
    assert caught.value.state["is_error"] is True


def test_sdk_closes_query_before_returning_boundary_failure():
    closed = []
    async def query(**kwargs):
        try:
            yield System(subtype="init", data={})
            pytest.fail("invalid initialization must stop consuming provider output")
        finally:
            closed.append(True)
    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, AssistantMessage=Assistant,
                          SystemMessage=System, ResultMessage=Result, ToolUseBlock=Tool, StreamEvent=Stream)
    async def exercise():
        with pytest.raises(ValueError, match="initialization"):
            await run("AR request", model="sonnet", effort="high", max_output_tokens=1536,
                      timeout_seconds=60, sdk=sdk)
        # Check before asyncio.run closes unfinished async generators.
        assert closed == [True]
    asyncio.run(exercise())


@pytest.mark.parametrize("change", ["malformed", "absent", "after_terminal"])
def test_sdk_initialization_diagnostics_cross_parent_boundary_without_raw_data(tmp_path, change):
    from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
    rows = messages()
    if change == "malformed":
        rows[0].data = {"tools": "private-secret", "mcp_servers": []}
    elif change == "absent":
        rows.pop(0)
    else:
        rows.append(rows[0])
    with pytest.raises(SdkBoundaryError) as caught:
        worker(rows)
    payload = failure_result(caught.value)
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as parent:
        adapter._parse(_captured(json.dumps(payload).encode()))
    assert str(caught.value) in str(parent.value)
    assert "private-secret" not in json.dumps(payload) + str(parent.value)
