"""Source234: a context-overflow refusal on any route fits that route's later requests below the refused size."""
import json
import sys

import pytest

import agent_rocko.model_request_context as request_context
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_context_budget import context_limit
from agent_rocko.model_failure_steps import next_step
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.native_cli_provider import CodexCliModelAdapter
from .test_claude_sdk_provider import Assistant, Result, messages, worker


@pytest.fixture(autouse=True)
def fresh_windows(monkeypatch):
    monkeypatch.setattr(request_context, "_LEARNED_WINDOWS", {})


def _big(name, size):
    return ModelRequest(name, (ModelMessage("system", "rules"), ModelMessage("user", "x" * size)), stream=False)


def _script(tmp_path, body):
    path = tmp_path / "fake-cli"
    path.write_text("#!" + sys.executable + "\n" + body)
    path.chmod(0o755)
    return path


_CODEX_OVERFLOW = """import json, os
from pathlib import Path
with Path(os.environ["FAKE_CALLS"]).open("a") as log:
    log.write("call\\n")
print(json.dumps({"type": "turn.failed", "error": {"code": "context_length_exceeded", "status": 400}}))
raise SystemExit(1)
"""


def test_a_codex_overflow_fits_the_next_request_below_the_refused_prompt(tmp_path):
    calls = tmp_path / "calls.txt"
    work, scratch = tmp_path / "work", tmp_path / "scratch"
    work.mkdir()
    scratch.mkdir()
    adapter = CodexCliModelAdapter(executable=_script(tmp_path, _CODEX_OVERFLOW), workspace_root=work,
                                   scratch_root=scratch, environment={"FAKE_CALLS": str(calls)})
    adapter.context_tokens = 262144
    with pytest.raises(ModelProviderError) as refused:
        adapter.execute(_big("too-long", 90_000))
    assert refused.value.code == "context_budget_exhausted" and refused.value.status_code is None
    assert next_step(refused.value.code, refused.value.status_code) == "fallback"  # Not the same route again.
    learned = context_limit(adapter)
    assert 30_000 <= learned < 35_000, learned  # The ~30k tokens sent (90 KB plus framing), at 3 bytes a token.
    assert f"fits requests below {learned} tokens" in str(refused.value)
    with pytest.raises(ModelProviderError) as again:
        adapter.execute(_big("same-size", 90_000))
    assert again.value.code == "context_budget_exhausted" and calls.read_text().count("call") == 1  # Not sent.
    other = CodexCliModelAdapter(executable=_script(tmp_path, _CODEX_OVERFLOW), workspace_root=work,
                                 scratch_root=scratch, model="another-model")
    other.context_tokens = 262144
    assert context_limit(other) == 262144  # Another model keeps its own window.


def test_the_hosts_own_size_check_teaches_nothing(tmp_path):
    adapter = CodexCliModelAdapter(executable=_script(tmp_path, _CODEX_OVERFLOW), workspace_root=tmp_path,
                                   scratch_root=tmp_path, environment={"FAKE_CALLS": str(tmp_path / "c")})
    adapter.context_tokens = 8192
    with pytest.raises(ModelProviderError) as refused:
        adapter.execute(_big("over-setting", 90_000))
    assert refused.value.code == "context_budget_exhausted" and context_limit(adapter) == 8192
    assert not (tmp_path / "c").exists()


def _claude_overflow_rows():
    rows = messages()
    rows[1].error = "invalid_request"
    rows[-1] = Result(subtype="success", is_error=True, num_turns=1, stop_reason=None,
                      terminal_reason="prompt_too_long", permission_denials=[], deferred_tool_use=None,
                      result="Prompt is too long", api_error_status=400, usage=None)
    return rows


def test_the_claude_worker_types_its_overflow_from_the_terminal_reason():
    from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
    with pytest.raises(SdkBoundaryError) as caught:
        worker(_claude_overflow_rows())
    payload = failure_result(caught.value)
    assert payload["state"] == {"assistant_error": "invalid_request", "nested_agent": False,
                                "subtype": "success", "terminal_reason": "prompt_too_long",
                                "api_error_http_status": 400}  # Source247: recorded, under its own name.
    assert "Prompt is too long" not in json.dumps(payload)


def test_a_claude_stream_that_fails_before_its_result_keeps_the_assistant_error():
    from agent_rocko.claude_sdk_worker import SdkBoundaryError
    import agent_rocko.claude_sdk_worker as module

    class Ended(RuntimeError):
        terminal_reason = "blocking_limit"

    rows = messages()[:2]
    rows[1].error = "rate_limit"

    async def query(**kwargs):
        for row in rows:
            yield row
        raise Ended("private prose")
    from types import SimpleNamespace
    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, AssistantMessage=Assistant,
                          SystemMessage=type(rows[0]), ResultMessage=Result, ToolUseBlock=object, StreamEvent=type(None))
    import asyncio
    with pytest.raises(SdkBoundaryError) as caught:
        asyncio.run(module.run("AR request", model="sonnet", effort="high", max_output_tokens=1536,
                               timeout_seconds=60, sdk=sdk))
    assert caught.value.state == {"assistant_error": "rate_limit", "nested_agent": False,
                                  "terminal_reason": "blocking_limit"}


def test_a_claude_overflow_is_typed_and_its_route_learns_through_a_real_child(tmp_path):
    from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
    with pytest.raises(SdkBoundaryError) as caught:
        worker(_claude_overflow_rows())
    payload = json.dumps(failure_result(caught.value))
    child = _script(tmp_path, "import sys\nprint(" + repr(payload) + ")\n")
    adapter = ClaudeSdkModelAdapter(executable=child, workspace_root=tmp_path, scratch_root=tmp_path)
    adapter.context_tokens = 262144
    with pytest.raises(ModelProviderError) as refused:
        adapter.execute(_big("claude-too-long", 90_000))
    assert refused.value.code == "context_budget_exhausted" and refused.value.status_code is None
    assert 30_000 <= context_limit(adapter) < 35_000


def test_other_claude_assistant_errors_keep_their_recovery():
    from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
    rows = _claude_overflow_rows()
    rows[1].error = "rate_limit"
    rows[-1].terminal_reason = "api_error"
    rows[-1].api_error_status = 429
    with pytest.raises(SdkBoundaryError) as caught:
        worker(rows)
    state = failure_result(caught.value)["state"]
    assert "api_error_status" not in state and state["assistant_error"] == "rate_limit"
    # Source247: the status is kept for the record, under its own name, and reaches the log's diagnostics.
    from agent_rocko.native_cli_diagnostics import claude_failure_diagnostics
    assert state["api_error_http_status"] == 429
    assert claude_failure_diagnostics(failure_result(caught.value))["state"]["api_error_http_status"] == 429
    adapter = object.__new__(ClaudeSdkModelAdapter)
    from .test_native_cli_provider import _captured
    with pytest.raises(ModelProviderError) as parsed:
        adapter._parse(_captured(json.dumps(failure_result(caught.value)).encode()))
    assert parsed.value.code == "provider_rate_limited"


def test_an_unnamed_hosted_refusal_bounds_the_window_without_a_same_route_retry():
    from .test_model_provider import OpenAICompatibleModelAdapter, RunningServer, _refusing_server, _route
    seen = []
    with RunningServer(_refusing_server(400, "prompt is too long", seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.bound"), context_tokens=65536)
        with pytest.raises(ModelProviderError) as refused:
            adapter.execute(_big("hosted-too-long", 60_000))
        assert (refused.value.code, refused.value.status_code, len(seen)) == ("context_budget_exhausted", None, 1)
        learned = context_limit(adapter)
        assert 20_000 <= learned < 21_000 and "fits requests below" in str(refused.value)
        with pytest.raises(ModelProviderError):
            adapter.execute(_big("hosted-same", 60_000))
        assert len(seen) == 1  # Fitted below the refused size, so not sent.
