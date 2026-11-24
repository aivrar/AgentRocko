"""Task permission refusal has durable evidence without a fictitious provider exchange."""
import pytest

from .test_mediated_task_budget import _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider


def test_preflight_refusal_and_replay_never_report_a_provider_exchange(tmp_path):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = _compose(env, provider).runner
    emissions, progress = [], []
    runner._emit = lambda **event: emissions.append(event)

    def revoked(_turn):
        raise PermissionError('The original research grant was revoked')

    runner.provider_preflight = revoked
    with pytest.raises(PermissionError):
        runner.run(_request(), on_stream_event=progress.append)
    assert not provider.requests
    assert not [e for e in emissions if e['event_type'].startswith('harness.model_tools.provider.')]
    refused = [e for e in emissions if e['event_type'] == 'harness.model_tools.preflight.refused']
    assert len(refused) == 1
    assert refused[0]['details']['error_code'] == 'task_preflight_refused'
    before = _events(env)
    failed = _one(before, 'mediated_model_turn.model_failed')
    assert failed.payload['error_code'] == 'task_preflight_refused'
    assert failed.payload['provider_failure'] is None
    assert progress[-1].activity['status'] == 'failed'
    assert 'task_preflight_refused' in progress[-1].activity['detail']

    resumed = _compose(env, provider).runner
    resumed._emit = lambda **event: emissions.append(event)

    def no_reauthorization(_turn):
        pytest.fail('A saved terminal refusal must not call current permission or a provider')

    resumed.provider_preflight = no_reauthorization
    progress.clear()
    with pytest.raises(PermissionError):
        resumed.run(_request(), on_stream_event=progress.append)
    assert not provider.requests and _events(env) == before
    assert not [e for e in emissions if e['event_type'].startswith('harness.model_tools.provider.')]
    assert progress[-1].activity['status'] == 'failed'
    assert 'task_preflight_refused' in progress[-1].activity['detail']
    assert env.broker.snapshot()['active_activity_count'] == 0
