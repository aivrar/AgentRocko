"""Source239: Claude gets AR's prompt in one block per message, so a longer later prompt can read the earlier one
from the provider's cache at a block boundary."""
import asyncio
import io
import json
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

import agent_rocko.claude_sdk_worker as worker_module
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.native_cli_provider import (
    CLI_CACHE_SESSIONS_ENV, PROMPT_BLOCK_SEPARATOR, GrokCliModelAdapter, _prompt_payload,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _request

SEP = PROMPT_BLOCK_SEPARATOR.encode()
TOOL = ModelToolDefinition("repository_read", "Read exact file", {"type": "object", "additionalProperties": False,
                           "properties": {"path": {"type": "string"}}, "required": ["path"]})


def _turn(extra):
    request = replace(_request(), tools=(TOOL,))
    rounds = tuple(ModelMessage("user", f"tool round {index}: line one\nline two {PROMPT_BLOCK_SEPARATOR} end")
                   for index in range(extra))
    return replace(request, messages=request.messages + rounds)


def test_an_earlier_request_is_a_prefix_of_the_next_ending_at_a_block_boundary():
    earlier = _prompt_payload(_turn(1), message_blocks=True)
    later = _prompt_payload(_turn(3), message_blocks=True)
    assert later.startswith(earlier + SEP)  # Exactly where the provider's cache can match it.
    assert later.split(SEP)[:len(earlier.split(SEP))] == earlier.split(SEP)
    # The single block never has a boundary there: the old form ends with the tools and the closing brace.
    assert not _prompt_payload(_turn(3)).startswith(_prompt_payload(_turn(1))[:-2])


def test_the_blocks_carry_the_same_request_and_separators_in_text_stay_escaped():
    request = _turn(2)
    blocks = _prompt_payload(request, message_blocks=True).split(SEP)
    assert len(blocks) == 1 + len(request.messages)  # A separator inside a message never splits it.
    header = json.loads(blocks[0])
    single = json.loads(_prompt_payload(request))
    assert [json.loads(block) for block in blocks[1:]] == single.pop("messages")
    assert all(block.startswith(b"\n") for block in blocks[1:])  # One JSON object per line.
    assert header.pop("message_framing") == "one_json_message_per_following_line"
    assert header.pop("instructions") == single.pop("instructions") + (
        " The ordered messages follow this object, one JSON object per line.")
    assert header == single  # Tools, contract and response contract unchanged.


def test_claude_sends_blocks_by_default_and_one_block_when_cache_reuse_is_off(tmp_path, monkeypatch):
    monkeypatch.delenv(CLI_CACHE_SESSIONS_ENV, raising=False)
    request = _turn(1)
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    assert "--prompt-blocks" in adapter._command(request, None)
    assert adapter._encode_prompt(request) == _prompt_payload(request, message_blocks=True)
    monkeypatch.setenv(CLI_CACHE_SESSIONS_ENV, "0")
    off = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    assert "--prompt-blocks" not in off._command(request, None)
    assert off._encode_prompt(request) == _prompt_payload(request)
    monkeypatch.delenv(CLI_CACHE_SESSIONS_ENV)
    assert GrokCliModelAdapter.prompt_blocks is False  # Other CLIs are unchanged.


def test_the_worker_sends_one_user_message_with_one_text_block_per_part():
    seen = []

    async def query(prompt, options):
        seen.extend([item async for item in prompt])
        raise RuntimeError("stop after the prompt")  # This test is about the prompt only.
        yield  # An async generator, as sdk.query is.
    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, StreamEvent=object)
    with pytest.raises(RuntimeError, match="stop after the prompt"):
        asyncio.run(worker_module.run(["header", "\n{\"m\":1}", "\n{\"m\":2}"], model="sonnet", effort="low",
                                      max_output_tokens=64, timeout_seconds=5, sdk=sdk))
    assert seen == [{"type": "user", "session_id": "", "parent_tool_use_id": None, "message": {
        "role": "user", "content": [{"type": "text", "text": "header"},  # Source247: no header mark.
                                    # Source240: everything but the newest message ends in a cache mark.
                                    {"type": "text", "text": "\n{\"m\":1}", "cache_control": {"type": "ephemeral",
                                                                                         "ttl": "1h"}},
                                    {"type": "text", "text": "\n{\"m\":2}"}]}}]
    with pytest.raises(ValueError, match="nonempty"):
        worker_module._block_prompt(["header", ""])


def test_a_header_and_one_message_get_no_extra_mark():
    """Source240: nothing before the newest message is worth a mark; the CLI marks the last block itself."""
    async def first(prompt):
        return [item async for item in prompt][0]["message"]["content"]
    assert asyncio.run(first(worker_module._block_prompt(["header", "\nm1"]))) == [
        {"type": "text", "text": "header"}, {"type": "text", "text": "\nm1"}]
    marked = asyncio.run(first(worker_module._block_prompt(["header", "\nm1", "\nm2", "\nm3"])))
    # Source247: one AR mark, on everything but the newest message; the CLI adds its own last.
    assert [("cache_control" in block) for block in marked] == [False, False, True, False]
    bare = asyncio.run(first(worker_module._block_prompt(["header", "\nm1", "\nm2"], marks=False)))
    assert not any("cache_control" in block for block in bare)


def _fake_runs(monkeypatch, outcomes):
    calls = []

    async def fake_run(prompt, **options):
        calls.append(options.get("cache_marks", True))
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, dict) and "assistant_error" in outcome:
            error = worker_module.SdkBoundaryError("SDK assistant failed or entered a nested agent")
            error.state = dict(outcome)
            raise error
        return dict(outcome)
    monkeypatch.setattr(worker_module, "run", fake_run)
    return calls


def test_an_invalid_request_with_marks_runs_once_more_without_them(monkeypatch):
    calls = _fake_runs(monkeypatch, [{"assistant_error": "invalid_request", "terminal_reason": "completed"},
                                     {"schema_version": 1, "content": "ok"}])
    result = worker_module._run_once_more_without_marks(["h", "\na", "\nb"], {})
    assert calls == [True, False] and result == {"schema_version": 1, "content": "ok", "cache_marks_dropped": True}
    calls = _fake_runs(monkeypatch, [{"assistant_error": "invalid_request"}, {"assistant_error": "invalid_request"}])
    with pytest.raises(worker_module.SdkBoundaryError) as raised:
        worker_module._run_once_more_without_marks(["h", "\na", "\nb"], {})
    assert calls == [True, False] and raised.value.state["cache_marks_dropped"] is True  # Once, then it stands.


@pytest.mark.parametrize("prompt, state", [
    (["h", "\na", "\nb"], {"assistant_error": "rate_limit"}),
    (["h", "\na", "\nb"], {"assistant_error": "invalid_request", "terminal_reason": "prompt_too_long"}),
    (["h", "\na"], {"assistant_error": "invalid_request"}),  # No AR marks were sent.
    ("one block", {"assistant_error": "invalid_request"}),
])
def test_other_failures_are_not_run_again(monkeypatch, prompt, state):
    calls = _fake_runs(monkeypatch, [state])
    with pytest.raises(worker_module.SdkBoundaryError):
        worker_module._run_once_more_without_marks(prompt, {})
    assert calls == [True]


def test_cache_reads_and_writes_are_recorded_per_call(tmp_path, monkeypatch):
    from .test_claude_sdk_provider import messages, worker
    from .test_native_cli_provider import _captured
    value, _ = worker(messages())
    assert value["cached_prompt_tokens"] == 8 and value["cache_written_prompt_tokens"] == 4
    rows = []
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(log, "emit", lambda **row: rows.append(row))
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                    operation_log=log)
    adapter._parse(_captured(json.dumps(value).encode()))
    adapter._parse(_captured(json.dumps({**value, "cache_marks_dropped": True}).encode()))
    assert [(row["event_type"], row["level"], row["details"]) for row in rows] == [
        ("claude_sdk.cache_use", "INFO", {"cached_prompt_tokens": 8, "cache_written_prompt_tokens": 4,
                                          "cache_marks_dropped": False}),
        ("claude_sdk.cache_use", "WARNING", {"cached_prompt_tokens": 8, "cache_written_prompt_tokens": 4,
                                             "cache_marks_dropped": True})]


@pytest.mark.parametrize("flag", [True, False])
def test_the_worker_splits_stdin_only_with_the_flag(monkeypatch, capsys, flag):
    assert worker_module.PROMPT_BLOCK_SEPARATOR == PROMPT_BLOCK_SEPARATOR
    got = []

    async def fake_run(prompt, **options):
        got.append(prompt)
        return {"schema_version": 1}
    monkeypatch.setattr(worker_module, "run", fake_run)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"head\x1e\nm1\x1e\nm2")))
    monkeypatch.setattr(sys, "argv", ["worker", "--model", "sonnet", "--effort", "low", "--max-output-tokens", "64",
                                      "--timeout-seconds", "5"] + (["--prompt-blocks"] if flag else []))
    worker_module.main()
    assert got == ([["head", "\nm1", "\nm2"]] if flag else ["head\x1e\nm1\x1e\nm2"])


def test_the_shape_record_counts_the_tool_catalog_and_the_blocks(tmp_path, monkeypatch):
    monkeypatch.delenv(CLI_CACHE_SESSIONS_ENV, raising=False)
    rows = []
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(log, "emit", lambda **row: rows.append(row))
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                    operation_log=log)
    request = _turn(2)
    adapter._record_prompt_shape(request, adapter._encode_prompt(request), None)
    details = rows[-1]["details"]
    catalog = json.dumps([TOOL.as_dict()], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert details["tool_bytes"] == len(catalog) > 0
    assert details["blocks"] == 1 + len(request.messages)
