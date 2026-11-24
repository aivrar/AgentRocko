"""Failure telemetry explains observed time without interpreting private prose."""
import json
from dataclasses import replace

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.native_cli_diagnostics import exit_diagnostics
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_diagnostics import _adapter, _read
from .test_native_cli_provider import _captured, _request


CANARY = 'private-session-prompt-token-do-not-retain'


def diagnostics(events, *, start=100_000_000, end=800_000_000):
    lines = tuple((json.dumps(event).encode() + b'\n', stamp) for event, stamp in events)
    return exit_diagnostics(b''.join(line for line, _ in lines), b'', 17,
        stdout_lines=lines, started_monotonic_ns=start, completed_monotonic_ns=end)


def test_observed_interval_and_generic_errors_do_not_infer_reconnects():
    d = diagnostics([
        ({'type': 'thread.started', 'thread_id': CANARY}, 150_000_000),
        ({'type': 'turn.started'}, 200_000_000),
        ({'type': 'error', 'message': CANARY}, 300_000_000),
        ({'type': 'error', 'message': CANARY}, 350_000_000),
        ({'type': 'turn.failed', 'error': {'message': CANARY}}, 600_000_000),
    ])
    t = d['timing']
    assert t['execution_elapsed_ms'] == 700
    assert t['first_stdout_ms'] == 50
    assert t['turn_started_to_terminal_ms'] == 400
    assert t['observed_protocol_counts'] == {'thread.started': 1, 'turn.started': 1, 'error': 2, 'turn.failed': 1}
    assert t['inspection_truncated'] is False and t['timestamps_valid']
    assert CANARY not in json.dumps(d)
    assert 'reconnect' not in json.dumps(d)


@pytest.mark.parametrize('events', [[], [({'type': 'turn.failed'}, 600_000_000)],
    [({'type': 'turn.started'}, 200_000_000)],
    [({'type': 'turn.started'}, 200_000_000), ({'type': 'turn.started'}, 300_000_000), ({'type': 'turn.failed'}, 600_000_000)],
    [({'type': 'turn.failed'}, 200_000_000), ({'type': 'turn.started'}, 600_000_000)]])
def test_missing_or_ambiguous_interval_stays_unknown(events):
    t = diagnostics(events)['timing']
    assert t['turn_started_to_terminal_ms'] is None
    assert t['execution_elapsed_ms'] == 700


@pytest.mark.parametrize('stamp', [True, -1, 900_000_000, 150_000_000])
def test_invalid_or_reversed_line_timestamps_never_fabricate_duration(stamp):
    t = diagnostics([({'type': 'turn.started'}, 200_000_000), ({'type': 'turn.failed'}, stamp)])['timing']
    assert not t['timestamps_valid'] and t['turn_started_to_terminal_ms'] is None


def test_large_capture_counts_are_selected_only_and_interval_is_unknown():
    events = [({'type': 'turn.started'}, 200_000_000)]
    events += [({'type': 'error', 'message': CANARY}, 300_000_000)] * 100
    events += [({'type': 'turn.failed'}, 600_000_000)]
    d = diagnostics(events)
    t = d['timing']
    assert t['captured_stdout_lines'] == 102 and t['inspected_stdout_lines'] <= 32
    assert t['observed_protocol_counts']['error'] < 100
    assert t['inspection_truncated'] and t['turn_started_to_terminal_ms'] is None
    assert len(json.dumps(d, separators=(',', ':')).encode()) <= 4096
    assert CANARY not in json.dumps(d)


def test_oversized_line_does_not_hide_latest_terminal_or_claim_complete_trace():
    d = diagnostics([({'type': 'turn.started'}, 200_000_000),
        ({'type': 'error', 'message': CANARY * 2000}, 300_000_000),
        ({'type': 'turn.failed'}, 600_000_000)])
    t = d['timing']
    assert t['inspection_truncated']
    assert t['observed_protocol_counts']['turn.failed'] == 1
    assert t['turn_started_to_terminal_ms'] is None
    assert t['inspected_stdout_bytes'] <= 16384
    assert CANARY not in json.dumps(d)


@pytest.mark.parametrize('kind', [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
@pytest.mark.parametrize('boundary', ['exit', 'parse', 'terminal'])
def test_every_response_failure_boundary_persists_timing_without_changing_error(
    tmp_path, monkeypatch, kind, boundary,
):
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = _adapter(kind, tmp_path, log)
    raw = (b'{"type":"turn.started"}\n'
           b'{"type":"turn.failed","error":{"message":"' + CANARY.encode() + b'"}}\n')
    process = _captured(raw, returncode=17 if boundary == 'exit' else 0)
    process = replace(process, stdout_lines=((raw.splitlines(True)[0], 2_000_000),
                                            (raw.splitlines(True)[1], 2_500_000)))
    def run(*args, **kwargs):
        if boundary == 'terminal':
            error = native._NativeCliTerminalFailure('provider_failed', 'terminal failure')
            error.captured_process = process
            raise error
        return process
    monkeypatch.setattr(native, '_run_bounded_process', run)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    expected = 'cli_exit_error' if boundary == 'exit' else (
        'provider_failed' if boundary == 'terminal' or kind is native.CodexCliModelAdapter else 'invalid_response')
    assert caught.value.code == expected
    records = _read(log, {'request_id': 'native-request-1'})
    assert len(records) == 1
    timing = records[0]['details']['timing']
    assert timing['turn_started_to_terminal_ms'] == .5
    assert timing['execution_elapsed_ms'] == 2
    assert CANARY not in json.dumps(records) + str(caught.value)


def test_timing_and_maximum_summary_payload_share_the_log_byte_ceiling():
    event = {'type': 'turn.failed', 'finish_reason': 'error', 'stop_reason': 'failed',
        'stopReason': 'cancelled', 'status': 'canceled',
        'error': {'code': 'internal_server_error', 'status': 500, 'message': CANARY}}
    d = diagnostics([(event, 600_000_000)] * 40)
    assert d['timing']['inspection_truncated']
    assert len(json.dumps(d, separators=(',', ':')).encode()) <= 4096
    assert CANARY not in json.dumps(d)
