"""Per-call shape fields let slow CLI turns be compared without recording content."""
from dataclasses import replace
import hashlib
import io
import json
import os
import subprocess
import sys

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_codex_structured_tool_response import adapter, request, response
from .test_grok_response_contract import _adapter as grok_adapter, _request as grok_request
from .test_native_cli_provider import _captured, _request


def test_flag_names_keep_option_names_only():
    command = ['codex', 'exec', '--model', 'secret-model-id', '--config=model_instructions_file="/private/path"',
               '--output-schema', '/private/schema.json', '-s', '--bad flag', '--x/y', '--', '-']
    assert native._flag_names(command) == ['--model', '--config', '--output-schema', '-s']
    assert len(native._flag_names(['--f%d' % n for n in range(100)])) == 40  # bounded count
    assert native._flag_names(['--' + 'a' * 49]) == []  # a name over 48 characters is not a flag name


def test_json_schema_argument_is_the_value_after_the_flag_only():
    assert native._json_schema_argument(['grok', '--json-schema', '{"type":"object"}', '--verbatim']) == '{"type":"object"}'
    assert native._json_schema_argument(['grok', '--verbatim']) is None
    assert native._json_schema_argument(['grok', '--json-schema']) is None  # no value to read


def test_prefix_digests_locate_a_change_between_the_widened_blocks_without_text():
    first = native._prefix_digests(b'a' * 70000)
    assert set(first) == {'4096', '8192', '16384', '32768', '65536'}
    assert first == native._prefix_digests(b'a' * 65536 + b'b' * 4464)  # the first 64 KiB is identical
    changed = native._prefix_digests(b'a' * 40000 + b'b' + b'a' * 29999)
    assert [size for size in first if first[size] == changed[size]] == ['4096', '8192', '16384', '32768']
    assert changed['65536'] != first['65536']  # a change at byte 40,000 is bracketed to 32-64 KiB
    assert set(native._prefix_digests(b'a' * 300000)) == {
        '4096', '8192', '16384', '32768', '65536', '131072', '262144'}
    assert native._prefix_digests(b'short') == {}
    assert b'aaaa' not in json.dumps(first).encode()


def test_unreadable_process_reads_none():
    assert native._zombie_cpu_ms(2 ** 22 + 12345) is None


def _stat(monkeypatch, ticks):
    # pid, a command name containing ')' and spaces, state, fields 4-13, then fields 14-17.
    raw = b'123 (we)ird name) S ' + b' '.join([b'0'] * 10) + b' ' + b' '.join(str(t).encode() for t in ticks) + b' 20 0'
    monkeypatch.setattr(native, 'open', lambda *args, **kwargs: io.BytesIO(raw), raising=False)


def test_clock_ticks_of_exited_child_and_reaped_descendants_are_summed(monkeypatch):
    _stat(monkeypatch, (10, 5, 20, 15))
    monkeypatch.setattr(os, 'sysconf', lambda name: 100, raising=False)
    assert native._zombie_cpu_ms(123) == 500.0


def test_zero_ticks_is_unmeasured_not_zero(monkeypatch):
    _stat(monkeypatch, (0, 0, 0, 0))  # a wrapper whose wait chain never reached the CLI
    assert native._zombie_cpu_ms(123) is None


@pytest.mark.skipif(not os.path.exists('/proc/self/stat'), reason='needs Linux /proc')
def test_zombie_cpu_is_read_before_the_child_is_reaped():
    child = subprocess.Popen([sys.executable, '-c', 'sum(range(30_000_000))'])
    try:
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        cpu = native._zombie_cpu_ms(child.pid)
        assert cpu is not None and cpu > 50
    finally:
        child.wait()
    assert native._zombie_cpu_ms(child.pid) is None  # reaped: nothing left to read


def _events(route, name):
    return route.operation_log.tail(event_type=name)


def _run(route, tmp_path, monkeypatch, captured, call, *, seen=None):
    def run(command, **kwargs):
        if seen is not None:
            seen['command'] = list(command)
        if isinstance(captured, BaseException):
            raise captured
        return captured

    monkeypatch.setattr(native, '_run_bounded_process', run)
    route.operation_log = OperationDebugLog(tmp_path / 'logs')
    return call(route)


def test_codex_tool_turn_records_its_shape_but_not_its_content(tmp_path, monkeypatch):
    _, captured = response({'type': 'assistant', 'content': 'OK', 'calls': []})
    route = adapter(tmp_path)
    value = replace(request(), messages=(ModelMessage('system', 'private-host-instruction'),
                                         ModelMessage('user', 'private-user-input')))
    _run(route, tmp_path, monkeypatch, replace(captured, child_cpu_ms=1234.5), lambda r: r.execute(value))
    fingerprint, = _events(route, 'native_cli.request_fingerprint')
    observation, = _events(route, 'native_cli.response_observation')
    shape = fingerprint['details']
    assert shape['tools_present'] is True and shape['tool_count'] == 1
    assert shape['response_schema_present'] is True and shape['response_schema_bytes'] > 0
    assert '--output-schema' in shape['flags'] and all(flag.startswith('-') for flag in shape['flags'])
    assert shape['body_bytes'] > 0 and shape['leading_instruction_bytes'] > 0
    assert set(shape['prefix_sha256']) <= {'4096', '8192', '16384', '32768', '65536', '131072', '262144'}
    result = observation['details']
    assert result['child_cpu_ms'] == 1234.5 and result['stream_event_count'] == 0
    assert isinstance(result['document_keys'], list)
    assert result['native_call_id'] == shape['native_call_id']
    assert {'tools_present', 'tool_count', 'flags', 'prefix_sha256'}.isdisjoint(result)  # shape lives on the fingerprint
    text = json.dumps([fingerprint, observation])
    assert 'Read the selected file.' not in text and 'private-' not in text and str(tmp_path) not in text


def test_grok_tool_turn_reports_the_schema_that_is_on_its_command_line(tmp_path, monkeypatch):
    # Grok builds its schema inside _command; _output_schema is None for it.
    raw = json.dumps({'type': 'assistant', 'content': 'Done.', 'calls': []})
    route, observed = grok_adapter(tmp_path, monkeypatch, raw)
    route.operation_log = OperationDebugLog(tmp_path / 'logs')
    route.execute(grok_request())
    command = observed['command']
    schema = command[command.index('--json-schema') + 1]
    shape, = [row['details'] for row in _events(route, 'native_cli.request_fingerprint')]
    assert shape['response_schema_present'] is True
    assert shape['response_schema_sha256'] == hashlib.sha256(schema.encode()).hexdigest()
    assert shape['response_schema_bytes'] == len(schema.encode())
    assert shape['tools_present'] is True and shape['tool_count'] == 1
    assert '--json-schema' in shape['flags'] and '--prompt-file' in shape['flags']
    assert schema not in json.dumps(shape)  # a digest, never the schema text


def test_grok_schema_digest_tells_tool_turns_from_final_answer_turns_and_schema_free_calls(tmp_path, monkeypatch):
    route = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    answer = _captured(json.dumps({'content': '{"ok": true}', 'usage': {}}).encode())
    tool_turn = _captured(json.dumps({'content': json.dumps({'type': 'assistant', 'content': 'x', 'calls': []}),
                                      'stopReason': 'stop'}).encode())
    _run(route, tmp_path, monkeypatch, tool_turn, lambda r: r.execute(grok_request()))
    _run(route, tmp_path, monkeypatch, answer, lambda r: r.execute(replace(_request(stream=False), require_json_object=True)))
    _run(route, tmp_path, monkeypatch, answer, lambda r: r.execute(_request(stream=False)))
    tools, final, none = [row['details'] for row in _events(route, 'native_cli.request_fingerprint')]
    assert tools['response_schema_present'] and final['response_schema_present']
    assert tools['response_schema_sha256'] != final['response_schema_sha256']
    assert final['response_schema_sha256'] == hashlib.sha256(b'{"type":"object"}').hexdigest()
    assert none['response_schema_present'] is False and none['response_schema_bytes'] == 0
    assert none['response_schema_sha256'] == hashlib.sha256(b'').hexdigest()


def test_a_call_that_fails_before_any_answer_still_has_its_shape(tmp_path, monkeypatch):
    route = adapter(tmp_path)
    failure = ModelProviderError('cli_start_failed', 'Model CLI could not be started')
    with pytest.raises(ModelProviderError):
        _run(route, tmp_path, monkeypatch, failure, lambda r: r.execute(request()))
    shape, = [row['details'] for row in _events(route, 'native_cli.request_fingerprint')]
    assert shape['tools_present'] is True and '--output-schema' in shape['flags']
    assert not _events(route, 'native_cli.response_observation')


def test_shape_flags_are_taken_before_the_cpu_wrapper_adds_its_own(tmp_path, monkeypatch):
    _, captured = response({'type': 'assistant', 'content': 'OK', 'calls': []})
    route = adapter(tmp_path)
    monkeypatch.setattr(native, 'bounded_native_cpu_launch',
                        lambda command, environment, **kwargs: ([*command, '--ar-cpu-wrapper-flag'], environment))
    seen = {}
    _run(route, tmp_path, monkeypatch, captured, lambda r: r._execute_pinned(
        request(), cancellation=None, on_stream_event=None, process_observer=None,
        cpu_millicores=500, operation_id='operation-1'), seen=seen)
    assert '--ar-cpu-wrapper-flag' in seen['command']  # the wrapper really ran
    shape, = [row['details'] for row in _events(route, 'native_cli.request_fingerprint')]
    assert '--ar-cpu-wrapper-flag' not in shape['flags'] and '--output-schema' in shape['flags']


def test_each_execution_has_its_own_pairing_id_even_for_one_request_id(tmp_path, monkeypatch):
    _, captured = response({'type': 'assistant', 'content': 'OK', 'calls': []})
    route = adapter(tmp_path)
    _run(route, tmp_path, monkeypatch, captured, lambda r: (r.execute(request()), r.execute(request())))
    first, second = [row['details']['native_call_id'] for row in _events(route, 'native_cli.request_fingerprint')]
    paired = [row['details']['native_call_id'] for row in _events(route, 'native_cli.response_observation')]
    assert first != second and sorted(paired) == sorted([first, second])


def test_grok_answer_turn_reports_no_cpu_when_unmeasured(tmp_path, monkeypatch):
    captured = _captured(json.dumps({'content': 'answer', 'usage': {'prompt_tokens': 3, 'completion_tokens': 1}}).encode())
    route = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    _run(route, tmp_path, monkeypatch, captured, lambda r: r.execute(_request(stream=False)))
    observation, = _events(route, 'native_cli.response_observation')
    details = observation['details']
    assert details['child_cpu_ms'] is None  # an unmeasured value stays null, never zero
    assert details['document_keys'] == list(native.document_key_labels({'content': 'answer', 'usage': {}}))
    assert details['document_keys']  # the Grok parser's bounded protocol labels are reported
    shape, = [row['details'] for row in _events(route, 'native_cli.request_fingerprint')]
    assert shape['tools_present'] is False and shape['tool_count'] == 0


def test_a_cancelled_call_leaves_one_row_with_its_call_id(tmp_path, monkeypatch):
    route = adapter(tmp_path)
    with pytest.raises(ModelExecutionCancelled):
        _run(route, tmp_path, monkeypatch, ModelExecutionCancelled(), lambda r: r.execute(request()))
    fingerprint, = _events(route, 'native_cli.request_fingerprint')
    cancelled, = _events(route, 'native_cli.cancelled')
    assert cancelled['details']['native_call_id'] == fingerprint['details']['native_call_id']
    assert cancelled['outcome'] == 'cancelled' and cancelled['details']['elapsed_ms'] >= 0
    assert not _events(route, 'native_cli.response_observation')


def test_a_call_cancelled_as_it_finished_also_leaves_one_row(tmp_path, monkeypatch):
    import threading

    _, captured = response({'type': 'assistant', 'content': 'OK', 'calls': []})
    route = adapter(tmp_path)
    route.operation_log = OperationDebugLog(tmp_path / 'logs')
    signal = threading.Event()

    def run(command, **kwargs):
        signal.set()
        return captured

    monkeypatch.setattr(native, '_run_bounded_process', run)
    with pytest.raises(ModelExecutionCancelled):
        route.execute(request(), cancellation=signal)
    assert len(_events(route, 'native_cli.cancelled')) == 1
