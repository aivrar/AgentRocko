"""Keep current request targets distinct from global provider defaults."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import POLICY_EVENT, MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelRequest
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


@pytest.mark.parametrize('legacy', [False, True])
def test_target_is_saved_before_work_and_old_marker_remains_unchanged(tmp_path, monkeypatch, legacy):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Ask which connection the user wants.', ())])
    runner, _ = _turn_runner(env, provider)
    if legacy:
        append = runner._append
        def old_marker(*args, **kwargs):
            if kwargs['event_type'] == POLICY_EVENT:
                kwargs['payload'] = {k: v for k, v in kwargs['payload'].items() if k != 'request_target'}
            return append(*args, **kwargs)
        monkeypatch.setattr(runner, '_append', old_marker)
    request = ModelRequest('target-identity', (ModelMessage('user', 'Help choose an AI connection.'),),
                           max_output_tokens=512, stream=False)
    outcome = runner.run(request)
    events = runner._events(request.request_id)
    policy = next(event for event in events if event.event_type == POLICY_EVENT)
    assert ('request_target' in policy.payload) is not legacy
    prompt = '\n'.join(message.content for message in provider.requests[0].messages)
    if legacy:
        assert 'Current request target' not in prompt
    else:
        target = {'provider_id': provider.route.provider_id, 'requested_model': provider.route.model}
        assert dict(policy.payload['request_target']) == target
        assert json.dumps(target, sort_keys=True) in prompt
        assert 'default provider/model settings may differ' in prompt
        assert provider.route.endpoint not in prompt
    resumed, _ = _turn_runner(env, provider)
    assert resumed.run(request) == replace(outcome, replayed=True)
    assert resumed._events(request.request_id) == events and len(provider.requests) == 1


@pytest.mark.parametrize('bad_target', [None, {'provider_id':'fixture', 'requested_model':'other-model'},
    {'provider_id':True, 'requested_model':'other-model'}])
def test_unbound_saved_identity_is_refused_before_provider_work(tmp_path, monkeypatch, bad_target):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Must not run', ())])
    runner, _ = _turn_runner(env, provider)
    append = runner._append
    def corrupt_marker(*args, **kwargs):
        if kwargs['event_type'] == POLICY_EVENT:
            kwargs['payload'] = {**kwargs['payload'], 'request_target': bad_target}
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', corrupt_marker)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='target differs'):
        runner.run(ModelRequest('wrong-identity', (ModelMessage('user', 'Help choose.'),), max_output_tokens=512))
    assert provider.requests == [] and env.broker.snapshot()['active_activity_count'] == 0


def test_frozen_older_policy_does_not_gain_target_feedback(tmp_path, monkeypatch):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 2)
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Done', ())])
    runner, _ = _turn_runner(env, provider)
    runner.run(ModelRequest('old-policy-target', (ModelMessage('user', 'Help choose.'),), max_output_tokens=512))
    marker = next(event for event in runner._events('old-policy-target') if event.event_type == POLICY_EVENT)
    assert marker.payload['context_version'] == 2 and 'request_target' not in marker.payload
    assert 'Current request target' not in '\n'.join(message.content for message in provider.requests[0].messages)
