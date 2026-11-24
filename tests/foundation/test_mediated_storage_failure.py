"""Host persistence errors are distinct from provider errors and never replayed."""
import sqlite3
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolStorageFailure, MediatedModelToolTurnIndeterminate
from .test_mediated_task_budget import _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider


@pytest.mark.parametrize('committed', [False, True])
def test_busy_observation_retries_only_its_exact_receipt_without_provider_replay(tmp_path, monkeypatch, committed):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Saved answer', ())])
    runner = _compose(env, provider).runner
    append = runner._append
    attempts = []
    def busy_once(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.model_observed':
            attempts.append(kwargs['payload'])
            if len(attempts) == 1:
                if committed:
                    append(*args, **kwargs)
                error = sqlite3.OperationalError('database is locked')
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', busy_once)
    outcome = runner.run(_request())
    assert outcome.final_result.content == 'Saved answer'
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert len(provider.requests) == 1
    saved = _one(_events(env), 'mediated_model_turn.model_observed')
    assert not any(e.event_type == 'mediated_model_turn.model_failed' for e in _events(env))
    assert _compose(env, provider).runner.run(_request()).replayed
    assert _one(_events(env), 'mediated_model_turn.model_observed') == saved
    assert len(provider.requests) == 1


@pytest.mark.parametrize('phase,sqlite_code,code', [
    ('result_record', sqlite3.SQLITE_BUSY, 'harness_storage_busy'),
    ('provider_activity', sqlite3.SQLITE_NOTADB, 'harness_storage_failed'),
])
def test_storage_failure_keeps_domain_and_does_not_repeat_completed_provider(tmp_path, monkeypatch, phase, sqlite_code, code):
    env = _environment(tmp_path)
    failure = sqlite3.OperationalError('private storage diagnostic')
    failure.sqlite_errorcode = sqlite_code
    provider = _ScriptedProvider(env.binding.route, [failure if phase == 'provider_activity' else ('Saved answer', ())])
    runner = _compose(env, provider).runner
    append = runner._append
    if phase == 'result_record':
        def interrupted(*args, **kwargs):
            if kwargs['event_type'] == 'mediated_model_turn.model_observed':
                raise failure
            return append(*args, **kwargs)
        monkeypatch.setattr(runner, '_append', interrupted)
    with pytest.raises(sqlite3.OperationalError) as original:
        runner.run(_request())
    assert original.value is failure
    before = _events(env)
    saved = _one(before, 'mediated_model_turn.model_failed')
    assert saved.payload['provider_failure'] is None
    assert saved.payload['error_code'] == code
    assert saved.payload['host_failure'] == dict(version=2, kind='sqlite', sqlite_code=sqlite_code, phase=phase, site='unknown')
    activity = []
    with pytest.raises(MediatedModelToolStorageFailure) as recorded:
        _compose(env, provider).runner.run(_request(), on_stream_event=activity.append)
    assert recorded.value.code == code
    assert 'private' not in str(recorded.value)
    assert len(provider.requests) == 1 and _events(env) == before
    assert activity[-1].activity['status'] == 'failed'
    assert env.broker.snapshot()['active_activity_count'] == 0


@pytest.mark.parametrize('change', [
    {'sqlite_code': True}, {'phase': 'retry_provider'}, {'version': True}, {'unexpected': 'ignore'},
    {'site': 'private-path'}, {'site': True}, {'version': 3},
])
def test_storage_failure_receipt_rejects_invalid_facts_without_provider_replay(tmp_path, monkeypatch, change):
    env = _environment(tmp_path)
    failure = sqlite3.OperationalError('storage unavailable')
    failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
    provider = _ScriptedProvider(env.binding.route, [failure])
    with pytest.raises(sqlite3.OperationalError):
        _compose(env, provider).runner.run(_request())
    before = _events(env)
    runner = _compose(env, provider).runner
    monkeypatch.setattr(runner, '_events', lambda _id: tuple(
        SimpleNamespace(**{**vars(event), 'payload': {**event.payload,
            'host_failure': {**event.payload['host_failure'], **change}}})
        if event.event_type == 'mediated_model_turn.model_failed' else event for event in before))
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        runner.run(_request())
    assert len(provider.requests) == 1 and _events(env) == before


@pytest.mark.parametrize('legacy', [False, True])
def test_control_poll_storage_failure_has_safe_location_and_preserves_legacy_replay(tmp_path, monkeypatch, legacy):
    from agent_rocko.orchestration_workflow import _Cancellation
    env = _environment(tmp_path)
    failure = sqlite3.OperationalError('private path /account/key and SQL')
    failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
    journal = SimpleNamespace(cancellation_requested=lambda: (_ for _ in ()).throw(failure))
    provider = _ScriptedProvider(env.binding.route, [('Should not complete', ())])
    def execute(request, **kwargs):
        provider.requests.append(request)
        _Cancellation(journal, None, 2**63-1).is_set()
    monkeypatch.setattr(provider, 'execute', execute)
    runner = _compose(env, provider).runner
    with pytest.raises(sqlite3.OperationalError):
        runner.run(_request())
    before = _events(env)
    host = _one(before, 'mediated_model_turn.model_failed').payload['host_failure']
    assert host == dict(version=2, kind='sqlite', sqlite_code=sqlite3.SQLITE_BUSY,
                        phase='provider_activity', site='workflow_control_poll')
    assert 'private' not in repr(host) and 'SQL' not in repr(host)
    if legacy:
        monkeypatch.setattr(runner, '_events', lambda _id: tuple(
            SimpleNamespace(**{**vars(event), 'payload': {**event.payload,
                'host_failure': {key: 1 if key == 'version' else value
                    for key, value in event.payload['host_failure'].items() if key != 'site'}}})
            if event.event_type == 'mediated_model_turn.model_failed' else event for event in before))
    with pytest.raises(MediatedModelToolStorageFailure) as recorded:
        runner.run(_request())
    assert recorded.value.code == 'harness_storage_busy'
    assert len(provider.requests) == 1 and _events(env) == before


@pytest.mark.parametrize('failure', [None, 'cancelled', 'storage'])
def test_provider_cleanup_uses_observed_cause_without_polling_control_again(tmp_path, monkeypatch, failure):
    from agent_rocko.model_provider import ModelExecutionCancelled
    env = _environment(tmp_path)
    error = (ModelExecutionCancelled() if failure == 'cancelled' else
             sqlite3.OperationalError('private locked control') if failure == 'storage' else None)
    provider = _ScriptedProvider(env.binding.route, [error or ('Saved answer', ())])
    runner = _compose(env, provider).runner
    reads = []
    original = env.broker.lease_view
    def initial_only(lease_id):
        reads.append(lease_id)
        assert len(reads) == 1, 'unnecessary post-provider lease read'
        return original(lease_id)
    monkeypatch.setattr(env.broker, 'lease_view', initial_only)
    def forbidden_poll():
        raise AssertionError('cleanup must not poll cancellation storage')
    signal = SimpleNamespace(is_set=forbidden_poll)
    if error is not None:
        with pytest.raises(type(error)) as raised:
            runner._execute_provider_activity(_request(), cancellation=signal, on_stream_event=None)
        assert raised.value is error
    else:
        result = runner._execute_provider_activity(_request(), cancellation=signal, on_stream_event=None)
        assert result.content == 'Saved answer'
    assert len(provider.requests) == len(reads) == 1
    assert env.broker.snapshot()['active_activity_count'] == 0


def test_provider_completion_still_refuses_expired_lease_after_confirmed_cleanup(tmp_path, monkeypatch):
    from agent_rocko.model_provider import ModelProviderError
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Finished after lease expiry', ())])
    runner = _compose(env, provider).runner
    now = [env.now_ns]
    monkeypatch.setattr(runner.tool_executor, 'clock_ns', lambda: now[0])
    execute = provider.execute
    def finish(*args, **kwargs):
        result = execute(*args, **kwargs)
        now[0] += 61 * 1_000_000_000
        return result
    monkeypatch.setattr(provider, 'execute', finish)
    with pytest.raises(ModelProviderError) as raised:
        runner._execute_provider_activity(_request(), cancellation=None, on_stream_event=None)
    assert raised.value.code == 'stale_resource_lease'
    assert len(provider.requests) == 1
    assert env.broker.snapshot()['active_activity_count'] == 0
