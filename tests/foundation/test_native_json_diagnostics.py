"""Rejected JSON gains format metadata without body retention or repair."""
import json
import sys
from dataclasses import replace

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.native_json_diagnostics import document_key_labels, rejected_json_observation
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_grok_response_contract import _adapter, _request


@pytest.mark.parametrize('text,shape', [
    ('```json\n{"verdict":"approved"}\n```', 'fenced'),
    ('Here is the review: {}', 'leading_text'),
    ('{"verdict":true} trailing commentary', 'trailing_text'),
    ('{"type":"tool_calls"}{"type":"assistant"}', 'trailing_text'),
    ('{"approved":true,"approved":false}', 'duplicate_key'),
    (json.dumps('{"verdict":"rejected"}'), 'json_string'),
    ('[1,2]', 'non_object'),
    ('{"incomplete":', 'malformed'),
    ('x'*17000, 'too_large_to_classify'),
    ('\ud800', 'invalid_unicode'),
])
def test_only_bounded_format_labels_leave_classifier(text, shape):
    result = rejected_json_observation(text, json_failure='not_strict', source_field='result.content')
    assert result['content_shape'] == shape and result['source_field'] == 'result.content'
    assert set(result) == {'json_failure','content_shape','source_field','document_keys'} | (
        {'trailing'} if shape == 'trailing_text' else set()) | (
        {'trailing_values', 'trailing_repeat'} if result.get('trailing') == 'json' else set())
    if shape == 'trailing_text':
        assert result['trailing'] == ('json' if text.endswith('}') else 'text')
    assert len(json.dumps(result)) < 512


@pytest.mark.parametrize('text,values,repeat', [
    ('{"type":"assistant","calls":[]}{"type":"assistant","calls":[]}', 2, 'exact'),
    ('{"type":"assistant","calls":[]}\n{"type":"assistant","calls":[1]}', 2, 'same_keys'),
    ('{"type":"tool_calls"}{"other":1} {"x":2}', 3, 'different'),
    ('{"a":1}{"a":1} then words', 2, 'exact'),
])
def test_a_second_json_reply_says_whether_it_repeats_the_first(text, values, repeat):
    result = rejected_json_observation(text, json_failure='not_strict', source_field='text')
    assert result['content_shape'] == 'trailing_text' and result['trailing'] == 'json'
    assert result['trailing_values'] == values and result['trailing_repeat'] == repeat
    assert 'calls' not in json.dumps({key: result[key] for key in ('trailing_values', 'trailing_repeat')})


def test_key_and_path_labels_cannot_smuggle_private_values():
    secret = 'PRIVATE_SYNTHETIC_TEST_TOKEN'
    value = {'text':'review', 'structured_output':{'secret':secret}, secret:'private value'}
    labels = document_key_labels(value)
    assert labels == ('structured_output','text')
    result = rejected_json_observation(secret, json_failure='not_strict', source_field=secret,
        document_keys=tuple(value))
    assert result['source_field'] is None and secret not in json.dumps(result)


def test_parser_selection_and_its_source_are_consistent_and_unchanged():
    values = [({'text':' leading prose ', 'structured_output':{'verdict':'approved'}}, 'leading prose', 'text'),
              ({'response':{'message':{'content':' {"ok":true} '}}}, '{"ok":true}', 'response.message.content'),
              ({'content':[{'text':'one'},{'content':'two'}]}, 'onetwo', 'content[]')]
    for value, text, path in values:
        assert native._mapping_text(value) == text
        assert native._mapping_text_source(value) == (text,path)


def test_real_adapter_rejection_logs_labels_but_not_content(tmp_path, monkeypatch):
    secret = 'DO_NOT_STORE_SYNTHETIC_RESPONSE'
    raw = '```json\n{"secret":"'+secret+'"}\n```'
    adapter, observed = _adapter(tmp_path, monkeypatch, raw)
    adapter.operation_log = OperationDebugLog(tmp_path/'diagnostics')
    request = replace(_request(), tools=(), require_json_object=True)
    with pytest.raises(ModelProviderError) as error:
        adapter.execute(request)
    assert error.value.code == 'invalid_json_output' and error.value.process_returncode == 0
    assert error.value.response_shape['content_shape'] == 'fenced'
    assert error.value.response_shape['source_field'] == 'content'
    assert error.value.response_observation.response_bytes == len(raw.encode())
    log = adapter.operation_log.path.read_text()
    assert secret not in log and 'response_shape' in log and 'fenced' in log


def test_a_grok_stream_of_two_turns_records_both_usage_lines_but_no_words(tmp_path, monkeypatch):
    from .test_native_cli_provider import _captured
    lines = [{"type": "text", "data": json.dumps({"type": "assistant", "content": "done", "calls": []})},
             {"type": "usage", "usage": {"input_tokens": 30000, "output_tokens": 10}},
             {"type": "text", "data": " PRIVATE_SECOND_TURN_WORDS"},
             {"type": "usage", "usage": {"input_tokens": 61000, "output_tokens": 20}},
             {"type": "end", "stopReason": "end_turn"}]
    stdout = "\n".join(json.dumps(line) for line in lines).encode()
    monkeypatch.setattr(native, "_run_bounded_process", lambda command, **kwargs: _captured(stdout))
    adapter = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    adapter.operation_log = OperationDebugLog(tmp_path/'diagnostics')
    with pytest.raises(ModelProviderError) as error:
        adapter.execute(_request())
    assert error.value.code == 'invalid_tool_protocol'
    assert error.value.response_shape['content_shape'] == 'trailing_text' and error.value.response_shape['trailing'] == 'text'
    text = adapter.operation_log.path.read_text()
    failure = next(row for row in map(json.loads, text.splitlines()) if row['event_type'] == 'native_cli.response_error')
    assert failure['details']['usage_lines'] == {'count': 2, 'input_tokens': [30000, 61000]}
    assert 'PRIVATE_SECOND_TURN_WORDS' not in text


def test_every_good_grok_call_records_how_many_turns_the_cli_ran(tmp_path, monkeypatch):
    from .test_native_cli_provider import _captured
    lines = [{"type": "text", "data": json.dumps({"type": "assistant", "content": "done", "calls": []})},
             {"type": "usage", "usage": {"input_tokens": 30000, "output_tokens": 10}},
             {"type": "end", "stopReason": "end_turn"}]
    stdout = "\n".join(json.dumps(line) for line in lines).encode()
    monkeypatch.setattr(native, "_run_bounded_process", lambda command, **kwargs: _captured(stdout))
    adapter = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    adapter.operation_log = OperationDebugLog(tmp_path/'diagnostics')
    assert adapter.execute(_request()).content
    rows = [json.loads(line) for line in adapter.operation_log.path.read_text().splitlines()]
    observation = next(row for row in rows if row['event_type'] == 'native_cli.response_observation')
    assert observation['details']['usage_lines'] == {'count': 1, 'input_tokens': [30000]}


def test_a_host_mediated_grok_exchange_runs_one_cli_turn_unless_set(tmp_path):
    request = _request()
    prompt = tmp_path / 'prompt.json'
    plain = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    assert '--max-turns' not in plain._command(request, prompt)
    command = plain.bind_mediated()._command(request, prompt)
    assert command[command.index('--max-turns') + 1] == '1'
    chosen = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                        max_turns=3).bind_mediated()
    command = chosen._command(request, prompt)
    assert command[command.index('--max-turns') + 1] == '3'


@pytest.mark.parametrize('template,shape', [
    ('```json\n{"type":"assistant","content":"%s"}\n```', 'fenced'),
    ('Reply: {"type":"assistant","content":"%s"}', 'leading_text'),
    ('{"type":"assistant","content":"%s"} trailing', 'trailing_text'),
])
def test_tool_wire_rejection_logs_shape_without_accepting_or_retaining_body(
        tmp_path, monkeypatch, template, shape):
    from hashlib import sha256
    secret = 'PRIVATE_SYNTHETIC_TOOL_WIRE_BODY'
    raw = template % secret
    adapter, observed = _adapter(tmp_path, monkeypatch, raw)
    adapter.operation_log = OperationDebugLog(tmp_path/'diagnostics')
    with pytest.raises(ModelProviderError) as error:
        adapter.execute(_request())
    assert error.value.code == 'invalid_tool_protocol'
    assert error.value.process_returncode == 0
    assert error.value.response_shape['content_shape'] == shape
    assert error.value.response_shape['source_field'] == 'content'
    observation = error.value.response_observation
    assert observation.response_bytes == len(raw.encode())
    assert observation.response_sha256 == sha256(raw.encode()).hexdigest()
    log = adapter.operation_log.path.read_text()
    assert secret not in log and raw not in log
    assert 'response_shape' in log and shape in log
