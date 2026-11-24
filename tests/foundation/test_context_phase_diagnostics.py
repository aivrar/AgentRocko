"""Context timing cannot disclose source text or change execution/replay authority."""
import json

import pytest

from agent_rocko import mediated_model_tools as model_tools
from agent_rocko.operation_debug_log import OperationDebugLog, OperationDebugLogError
from . import test_mediated_context_rollover as fixtures


PRIVATE_TEXT = 'PRIVATE_TOOL_TEXT_DO_NOT_LOG'


def _probe(tmp_path, monkeypatch=None):
    environment = fixtures._environment(tmp_path)
    provider = fixtures._ScriptedProvider(environment.binding.route, [
        ('', (fixtures._call(1),)), ('', (fixtures._call(2),)), ('done', ()),
    ])
    provider.context_tokens = 8192
    registry = fixtures._registry(lambda _context, _args: {'text': PRIVATE_TEXT * 1500})
    runner, _ = fixtures._turn_runner(environment, provider, registry)
    log = OperationDebugLog(tmp_path / 'logs')
    runner.debug_log = log
    if monkeypatch is not None:
        def unavailable(**_kwargs):
            raise OperationDebugLogError('log unavailable')
        monkeypatch.setattr(log, 'emit', unavailable)
    request = fixtures._request('phase-diagnostics')
    outcome = runner.run(request)
    return environment, runner, provider, request, outcome, log


def test_real_rollover_timing_is_content_free_and_completed_replay_runs_nothing(tmp_path):
    _, runner, provider, request, outcome, log = _probe(tmp_path)
    records = log.tail(limit=1000)
    phases = [row for row in records if row['event_type'] == 'harness.model_tools.context.phase']
    assert phases
    assert PRIVATE_TEXT not in json.dumps(records)
    observed = {row['details']['phase'] for row in phases}
    assert {'lease_acquire', 'history_read', 'message_budget', 'projection_build',
            'projection_validate', 'projected_catalog_fit', 'rollover_persist'} <= observed
    for row in phases:
        details = row['details']
        assert set(details) <= {'phase', 'turn', 'elapsed_ns'}
        assert type(details['turn']) is int
        if row['outcome'] == 'started':
            assert 'elapsed_ns' not in details
        else:
            assert row['outcome'] == 'completed'
            assert type(details['elapsed_ns']) is int and details['elapsed_ns'] >= 0
    for turn in {row['details']['turn'] for row in phases}:
        rows = [row for row in phases if row['details']['turn'] == turn]
        assert [row['details']['phase'] for row in rows if row['outcome'] == 'started'] == [
            row['details']['phase'] for row in rows if row['outcome'] == 'completed']
    calls = len(provider.requests)
    assert outcome.final_result.content == 'done'
    assert runner.run(request).replayed
    assert len(provider.requests) == calls == 3


def test_context_failure_keeps_original_exception_and_releases_lease(tmp_path, monkeypatch):
    environment, runner, _, request, _, log = _probe(tmp_path)
    failure = OSError(PRIVATE_TEXT)
    def fail_read(_run_id):
        raise failure
    monkeypatch.setattr(runner, '_events', fail_read)
    with pytest.raises(OSError) as caught:
        runner._context_messages(request, request.messages, '0' * 64, 4, (), context_version=1)
    assert caught.value is failure
    key = model_tools._hash_id('model-context', environment.graph.stream_id, request.request_id, '4')
    with environment.event_store.acquire_execution_lease(key):
        pass
    phases = [row for row in log.tail(limit=1000)
              if row['event_type'] == 'harness.model_tools.context.phase' and row['details']['turn'] == 4]
    assert [(row['details']['phase'], row['outcome']) for row in phases] == [
        ('lease_acquire', 'started'), ('lease_acquire', 'completed'),
        ('history_read', 'started'), ('history_read', 'failed'),
    ]
    assert PRIVATE_TEXT not in json.dumps(log.tail(limit=1000))


def test_unavailable_diagnostic_log_cannot_block_real_rollover(tmp_path, monkeypatch):
    _, runner, provider, request, outcome, _ = _probe(tmp_path, monkeypatch)
    assert outcome.final_result.content == 'done'
    assert len(fixtures._checkpoints(runner, request)) == 2
    assert len(provider.requests) == 3
