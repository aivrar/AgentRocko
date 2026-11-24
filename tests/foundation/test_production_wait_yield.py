"""Fresh unchanged production reads yield only with an owned live return path."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from .test_owner_turn_record import NOTHING

# An owner reply carries the host's record line (P93, owner_turn_record); the model's own text comes first.
REPLY = 'Still working.\n\n' + NOTHING


def setup(tmp_path):
    env = replace(_environment(tmp_path), binding=_chat_binding())
    calls = []
    snapshot = dict(production_id='story', state='running', stage='speech', active=True,
        automatic_continuation=dict(enrolled=True, stop_requested=False),
        follow_up=dict(action='await_notification', production_id='story', root_id='root-one'))
    services = _specialist_service('vme.production', calls, result=snapshot)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=60))
    provider = _ScriptedProvider(env.binding.route, [])
    runner, _ = _turn_runner(env, provider, registry)
    # Scripted calls do not discover tools; advertise this already authorized one.
    runner.recent_tool_ids = lambda: ('application.vme.production.observe',)
    name = next(b.provider_name for b in runner.catalog.bindings
                if b.tool_id == 'application.vme.production.observe')
    def read(n, **extra):
        return '', (ModelToolCall(f'read-{n}', name, {'payload_json': json.dumps(
            dict(action='status', production_id='story', summary=True, wait_seconds=0, **extra))}),)
    # Source337a triage: Source313a asks once more after a turn that only looked things up; the lead sends its answer again.
    provider.responses = [read(1), read(2), ('Still working.', ()), ('Still working.', ())]
    request = ModelRequest('production-owner', (ModelMessage('user', 'Finish my story.'),), max_output_tokens=512)
    return env, registry, provider, runner, request, calls, snapshot


def test_unchanged_owned_background_production_yields_and_replays_without_calls(tmp_path):
    env, registry, provider, runner, request, calls, _ = setup(tmp_path)
    result = runner.run(request)
    assert result.final_result.finish_reason == 'production_wait'
    assert result.final_result.provider_id == 'agent-rocko'
    assert 'not yet confirmed complete' in result.final_result.content
    assert len(provider.requests) == len(calls) == 2
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result == result.final_result
    assert len(provider.requests) == len(calls) == 2


@pytest.mark.parametrize('condition', ['missing_promise', 'stopped', 'not_enrolled', 'checkpoint', 'inactive'])
def test_no_pause_without_current_background_notification_evidence(tmp_path, condition):
    _, _, provider, runner, request, calls, snapshot = setup(tmp_path)
    if condition == 'missing_promise':
        snapshot.pop('follow_up')
    elif condition == 'stopped':
        snapshot['automatic_continuation']['stop_requested'] = True
    elif condition == 'not_enrolled':
        snapshot['automatic_continuation']['enrolled'] = False
    elif condition == 'checkpoint':
        snapshot['state'] = 'awaiting_review'
    else:
        snapshot['active'] = False
    assert runner.run(request).final_result.content == REPLY
    assert len(provider.requests) == 4 and len(calls) == 2  # Two reads, the answer, and the one ask Source313a adds.


@pytest.mark.parametrize('changed', ['progress', 'root', 'intervening', 'mixed'])
def test_real_changes_and_other_work_keep_model_control(tmp_path, changed):
    _, _, provider, runner, request, calls, snapshot = setup(tmp_path)
    if changed in {'progress', 'root'}:
        execute = provider.execute
        def update(request, **kwargs):
            if len(provider.requests) == 1:
                if changed == 'progress':
                    snapshot['stage'] = 'render'
                else:
                    snapshot['follow_up']['root_id'] = 'root-two'
            return execute(request, **kwargs)
        provider.execute = update
    else:
        first, second, *final = provider.responses
        other = ModelToolCall('other-read', first[1][0].name,
            {'payload_json': json.dumps(dict(action='list'))})
        provider.responses = ([first, ('', (*second[1], other)), *final] if changed == 'mixed'
                              else [first, ('', (other,)), second, *final])
    assert runner.run(request).final_result.content == REPLY
    assert len(calls) == (3 if changed in {'intervening', 'mixed'} else 2)


def test_saved_older_policy_keeps_previous_behavior(tmp_path, monkeypatch):
    _, _, provider, runner, request, _, _ = setup(tmp_path)
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'].pop('production_wait_yield', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    assert runner.run(request).final_result.content == REPLY
    assert len(provider.requests) == 4


def test_interrupted_pause_reconstructs_saved_reads_without_inference(tmp_path, monkeypatch):
    env, registry, provider, runner, request, calls, _ = setup(tmp_path)
    def interrupted(*args, **kwargs):
        raise RuntimeError('interrupted before pause receipt')
    monkeypatch.setattr(runner, '_persist_outcome', interrupted)
    with pytest.raises(RuntimeError, match='before pause receipt'):
        runner.run(request)
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result.finish_reason == 'production_wait'
    assert len(provider.requests) == len(calls) == 2
