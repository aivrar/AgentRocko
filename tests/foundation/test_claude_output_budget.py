"""Explicit SDK exhaustion stops continuations and keeps failure facts private."""
import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result, run
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_claude_sdk_provider import Assistant, Result, System, Tool, messages
from .test_native_cli_provider import _captured, _request


class Stream(SimpleNamespace):
    pass


def delta(reason, **changes):
    return Stream(event={'type': 'message_delta', 'delta': {'stop_reason': reason}},
                  parent_tool_use_id=None, **changes)


def exercise(rows, *, structured=False, stop_at=None, expected=None):
    consumed, closed, options = [], [], []

    async def query(**kwargs):
        options.append(kwargs['options'])
        try:
            for index, row in enumerate(rows):
                consumed.append(index)
                yield row
        finally:
            closed.append(True)

    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, AssistantMessage=Assistant,
                          SystemMessage=System, ResultMessage=Result, ToolUseBlock=Tool, StreamEvent=Stream)

    async def attempt():
        with pytest.raises(SdkBoundaryError, match=expected) as caught:
            await run('private prompt', model='sonnet', effort='medium', max_output_tokens=800,
                      timeout_seconds=120, response_schema='{"type":"object"}' if structured else None, sdk=sdk)
        # Proves prompt closure, before asyncio.run's fallback generator cleanup.
        assert closed == [True]
        if stop_at is not None:
            assert consumed == list(range(stop_at + 1))
        return failure_result(caught.value)

    return asyncio.run(attempt()), options


@pytest.mark.parametrize('structured', [False, True])
@pytest.mark.parametrize('assistant_seen', [False, True])
def test_max_tokens_closes_before_internal_continuation_even_without_answer(structured, assistant_seen):
    ordinary = messages()
    if structured:
        ordinary[0].data['tools'] = ['StructuredOutput']
    rows = [ordinary[0]] + ([ordinary[1]] if assistant_seen else []) + [delta('max_tokens')]
    stop_at = len(rows) - 1
    rows += [SimpleNamespace(content='private continuation'),
             Assistant(**{**vars(ordinary[1]), 'message_id': 'second_response'}), ordinary[-1]]
    payload, options = exercise(rows, structured=structured, stop_at=stop_at,
                                expected='exhausted the output token budget')
    assert payload['error'] == 'SdkOutputBudgetExhausted'
    assert payload['state'] == {'stop_reason': 'max_tokens', 'observed_model_count': int(assistant_seen),
                                'observed_response_count': int(assistant_seen), 'response_limit': 2 if structured else 1}
    assert options[0].include_partial_messages is True
    assert options[0].max_turns == (2 if structured else 1)
    assert options[0].env['CLAUDE_CODE_MAX_OUTPUT_TOKENS'] == '800'
    assert options[0].tools == [] and options[0].mcp_servers == {}
    assert options[0].env['API_TIMEOUT_MS'] == '120000'
    assert 'private' not in json.dumps(payload)


@pytest.mark.parametrize('location', ['assistant', 'terminal'])
@pytest.mark.parametrize('structured', [False, True])
def test_explicit_complete_message_stop_is_also_failure(location, structured):
    rows = messages()
    if structured:
        rows[0].data['tools'] = ['StructuredOutput']
    index = 1 if location == 'assistant' else 2
    rows[index].stop_reason = 'max_tokens'
    rows[-1].result = None  # Exhaustion never depends on a usable answer.
    payload, _ = exercise(rows, structured=structured, stop_at=index,
                          expected='exhausted the output token budget')
    assert payload['error'] == 'SdkOutputBudgetExhausted'


@pytest.mark.parametrize('case,expected', [
    ('uninitialized', 'validated initialization'), ('nested', 'nested agent'),
    ('after_terminal', 'after terminal result'), ('unauthorized_init', 'native tools'),
])
def test_stream_exhaustion_never_overrides_protocol_boundary(case, expected):
    rows = messages()
    event = delta('max_tokens')
    if case == 'uninitialized':
        rows = [event]
    elif case == 'nested':
        event.parent_tool_use_id = 'private nested id'
        rows = [rows[0], event]
    elif case == 'after_terminal':
        rows.append(event)
    else:
        rows[0].data['tools'] = ['Bash']
        rows = [rows[0], event]
    payload, _ = exercise(rows, expected=expected)
    assert payload['error'] == 'SdkBoundaryError'
    assert 'private' not in json.dumps(payload)


@pytest.mark.parametrize('event', [delta('end_turn'), delta('unknown'), delta(None),
    Stream(event={'type': 'content_block_delta', 'delta': {'text': 'max_tokens'}}, parent_tool_use_id=None),
    Stream(event={'type': 'message_delta', 'delta': 'max_tokens'}, parent_tool_use_id=None),
    Stream(event={'type': 'message_delta', 'delta': {'stop_reason': ['max_tokens']}}, parent_tool_use_id=None),
    SimpleNamespace(event={'type': 'message_delta', 'delta': {'stop_reason': 'max_tokens'}}),
])
def test_no_terminal_or_unknown_signal_does_not_invent_exhaustion(event):
    payload, _ = exercise([*messages()[:2], event], expected='successful model turn')
    assert payload['error'] == 'SdkBoundaryError'


def test_non_max_tokens_internal_continuation_still_hits_response_bound():
    rows = messages()
    rows[2:2] = [delta('end_turn'), SimpleNamespace(content='private user continuation'),
                 Assistant(**{**vars(rows[1]), 'message_id': 'second_response'})]
    payload, _ = exercise(rows, stop_at=4, expected='assistant response limit')
    assert payload['error'] == 'SdkBoundaryError'


def test_canonical_budget_error_and_safe_facts_cross_normal_adapter_failure_log(tmp_path, monkeypatch):
    payload, _ = exercise([messages()[0], delta('max_tokens')], stop_at=1,
                          expected='exhausted the output token budget')
    payload.update(content='private partial answer', thinking='private reasoning')
    payload['state']['message_id'] = 'private id'
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path,
                                   scratch_root=tmp_path, operation_log=log)
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **k: _captured(json.dumps(payload).encode()))
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    assert caught.value.code == 'output_budget_exhausted'
    assert caught.value.status_code is None
    record = next(row for row in map(json.loads, log.path.read_text().splitlines())
                  if row['event_type'] == 'native_cli.response_error')
    summary = record['details']['summaries'][0]
    assert summary['sdk_state']['stop_reason'] == 'max_tokens'
    assert record['details']['provider_reported_only'] is True
    assert 'private' not in log.path.read_text() + str(caught.value)


@pytest.mark.parametrize('change', ['other_error', 'prose_reason', 'unknown_stop', 'missing_state', 'nonerror', 'typed_event'])
def test_parent_does_not_infer_budget_exhaustion_from_unverified_envelope(tmp_path, change):
    payload = {'schema_version': 1, 'error': 'SdkOutputBudgetExhausted',
               'reason': 'SDK exhausted the output token budget', 'state': {'stop_reason': 'max_tokens'}}
    if change == 'other_error':
        payload['error'] = 'ValueError'
    elif change == 'prose_reason':
        payload['reason'] = 'private provider prose says max_tokens'
    elif change == 'unknown_stop':
        payload['state']['stop_reason'] = 'private reason'
    elif change == 'missing_state':
        payload.pop('state')
    elif change == 'nonerror':
        payload['error'] = None
    else:
        payload['type'] = 'assistant'
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as caught:
        adapter._parse(_captured(json.dumps(payload).encode()))
    assert caught.value.code != 'output_budget_exhausted'
    assert 'private' not in str(caught.value)


def test_parent_preserves_older_length_envelopes_without_claiming_success(tmp_path):
    payload = {'schema_version': 1, 'error': None, 'content': 'older partial answer',
               'model': 'claude-qualified', 'finish_reason': 'length', 'usage': None}
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    parsed = adapter._parse(_captured(json.dumps(payload).encode()))
    assert parsed.finish_reason == 'length'
    assert parsed.content == 'older partial answer'
