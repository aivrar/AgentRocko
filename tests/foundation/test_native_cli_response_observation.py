"""Buffered CLI observations must not masquerade as streaming or alter results."""
from dataclasses import replace
import json
import sys

import pytest

import agent_rocko.native_cli_provider as provider
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _captured, _request


def _response(kind, usage):
    if kind == 'codex':
        # Earlier completed messages are not the final answer's timing.
        events = [
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'earlier'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'answer'}},
            {'type': 'turn.completed', 'usage': usage},
        ]
        return _captured(b'\n'.join(json.dumps(x).encode() for x in events) + b'\n')
    result = _captured(json.dumps({'content': 'answer', 'usage': usage}, indent=2).encode())
    return replace(result, stdout_lines=()) if kind == 'grok-no-lines' else result


def _adapter(kind, tmp_path, log=None):
    cls = provider.CodexCliModelAdapter if kind == 'codex' else provider.GrokCliModelAdapter
    return cls(executable=sys.executable, workspace_root=tmp_path,
               scratch_root=tmp_path, operation_log=log)


@pytest.mark.parametrize('kind,basis', [
    ('codex', 'completed_agent_message'), ('grok', 'final_stdout_line'),
    ('grok-no-lines', 'process_completion'),
])
def test_response_observation_preserves_result_and_labels_actual_timestamp(tmp_path, monkeypatch, kind, basis):
    usage = {'prompt_tokens': 11, 'completion_tokens': 3, 'total_tokens': 20,
             'reasoning_tokens': 6, 'zero_counter': 0,
             'details': {'nested_counter': 9}, 'text': 'private-content'}
    response = _response(kind, usage)
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *a, **kw: response)
    baseline = _adapter(kind, tmp_path).execute(_request(stream=False))
    log = OperationDebugLog(tmp_path / 'logs')
    observed = []
    emit = log.emit
    def record(**kwargs):
        row = emit(**kwargs)
        if row['event_type'] == 'native_cli.response_observation':
            observed.append(row)
        return row
    monkeypatch.setattr(log, 'emit', record)
    result = _adapter(kind, tmp_path, log).execute(_request(stream=False))
    assert result.as_dict() == baseline.as_dict()
    assert result.usage.total_tokens == 20  # excess remains unexplained, never inferred
    assert len(observed) == 1
    event = observed[0]
    assert event['correlation'] == {'request_id': result.request_id, 'provider_id': result.provider_id}
    details = event['details']
    assert details['observed_model'] == result.observed_model
    assert details['output_timing_basis'] == basis
    stamp = (response.stdout_lines[1][1] if kind == 'codex' else
             response.stdout_lines[-1][1] if response.stdout_lines else response.completed_monotonic_ns)
    assert details['output_observed_ms'] == (stamp - response.started_monotonic_ns) / 1e6
    assert details['output_observed_ms'] == result.time_to_first_token_ms
    assert details['process_latency_ms'] == result.latency_ms
    assert details['usage'] == {
        'available': True, 'basis': 'provider_reported_terminal_usage',
        'selection': 'first_16_valid_flat_integer_fields',
        'counters': {k: v for k, v in usage.items() if type(v) is int},
        'ignored_field_count': 2, 'omitted_valid_field_count': 0,
    }
    assert 'private-content' not in json.dumps(observed)


@pytest.mark.parametrize('usage,available,counters', [
    (None, False, {}), ({}, True, {}), ({'reasoning_tokens': 0}, True, {'reasoning_tokens': 0}),
])
def test_absent_usage_and_reported_zero_are_distinct(usage, available, counters):
    result = provider._terminal_usage_observation(usage)
    assert result['available'] is available and result['counters'] == counters
    assert result['ignored_field_count'] == result['omitted_valid_field_count'] == 0


def test_usage_projection_bounds_fields_values_and_coverage():
    usage = {'bool': True, 'negative': -1, 'huge': 2**63, 'float': 1.0,
             'string': '2', 'nested': {'counter': 2}, 'x' * 65: 2, 'bad/name': 2}
    usage.update({f'counter_{i}': i for i in range(20)})
    result = provider._terminal_usage_observation(usage)
    assert result['counters'] == {f'counter_{i}': i for i in range(16)}
    assert result['ignored_field_count'] == 8
    assert result['omitted_valid_field_count'] == 4
    assert all(type(x) is int for x in result['counters'].values())


@pytest.mark.parametrize('kind', ['codex', 'grok'])
def test_broken_diagnostics_preserve_success_and_primary_failure(tmp_path, monkeypatch, kind):
    response = _response(kind, {'prompt_tokens': 3, 'completion_tokens': 1})
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *a, **kw: response)
    baseline = _adapter(kind, tmp_path).execute(_request(stream=False))
    log = OperationDebugLog(tmp_path / 'logs')
    def fail(**kwargs):
        raise OSError('optional sink unavailable')
    monkeypatch.setattr(log, 'emit', fail)
    assert _adapter(kind, tmp_path, log).execute(_request(stream=False)).as_dict() == baseline.as_dict()
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *a, **kw: _captured(b'not JSON'))
    with pytest.raises(ModelProviderError) as error:
        _adapter(kind, tmp_path, log).execute(_request(stream=False))
    assert error.value.code == 'invalid_response'


def test_codex_observation_never_borrows_nonterminal_usage():
    response = _captured(b'{"type":"item.completed","item":{"type":"agent_message","text":"answer"},"usage":{"reasoning_tokens":8}}\n{"type":"turn.completed"}\n')
    parsed = provider._codex_result(response, 'test-model')
    assert parsed.terminal_usage is None
    assert provider._terminal_usage_observation(parsed.terminal_usage)['available'] is False


def test_grok_additive_cache_is_counted_when_terminal_totals_reconcile(tmp_path, monkeypatch):
    usage = {'input_tokens': 18542, 'cache_read_input_tokens': 8832,
             'cache_creation_input_tokens': 0, 'output_tokens': 256,
             'reasoning_tokens': 242, 'total_tokens': 27630}
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *a, **kw: _response('grok', usage))
    log = OperationDebugLog(tmp_path / 'logs')
    events = []
    emit = log.emit
    def record(**kwargs):
        row = emit(**kwargs)
        events.append(row)
        return row
    monkeypatch.setattr(log, 'emit', record)
    result = _adapter('grok', tmp_path, log).execute(_request(stream=False))
    assert result.usage.as_dict() == {'prompt_tokens': 27374, 'completion_tokens': 256, 'total_tokens': 27630}
    assert result.cached_prompt_tokens == 8832
    cache = next(row for row in events if row['event_type'] == 'native_cli.cache_usage')
    assert cache['details'] == {'basis': 'normalized_grok_terminal_usage',
                                'input_tokens': 27374, 'cached_input_tokens': 8832}


@pytest.mark.parametrize('changes', [
    {'total_tokens': 27631}, {'cache_read_input_tokens': -1},
    {'cache_read_input_tokens': True}, {'cache_read_input_tokens': '8832'},
    {'reasoning_tokens': 257}, {'reasoning_tokens': None},
    {'cache_creation_input_tokens': 2**63}, {'prompt_tokens': 18542},
    {'total_tokens': None},
])
def test_grok_ambiguous_or_invalid_cache_usage_keeps_existing_parser(changes):
    value = {'input_tokens': 18542, 'cache_read_input_tokens': 8832,
             'cache_creation_input_tokens': 0, 'output_tokens': 256,
             'reasoning_tokens': 242, 'total_tokens': 27630, **changes}
    usage, cache = provider._grok_usage(value)
    assert usage == provider._usage_from_mapping(value)
    assert cache is None


def test_grok_usage_without_cache_field_keeps_existing_parser():
    value = {'input_tokens': 10, 'output_tokens': 3, 'total_tokens': 13}
    assert provider._grok_usage(value) == (provider._usage_from_mapping(value), None)


def test_grok_cache_creation_is_input_but_not_a_cache_read():
    value = {'input_tokens': 10, 'cache_read_input_tokens': 5,
             'cache_creation_input_tokens': 2, 'output_tokens': 3, 'total_tokens': 20}
    usage, cache = provider._grok_usage(value)
    assert usage.as_dict() == {'prompt_tokens': 17, 'completion_tokens': 3, 'total_tokens': 20}
    assert cache == {'input_tokens': 17, 'cached_input_tokens': 5}
