"""A pending owner can yield without another inference or changing the workflow."""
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


def setup(tmp_path, *, action='await_notification', discovery_version=85):
    env = replace(_environment(tmp_path), binding=_chat_binding())
    calls = []
    snapshot = {'workflow': {'workflow_id': 'flow', 'status': 'active', 'rounds': []},
                'completion': None, 'follow_up': {'action': action}}
    services = _specialist_service('orchestrators.read', calls, result=snapshot)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=discovery_version),
        discovery_version=discovery_version)
    provider = _ScriptedProvider(env.binding.route, [])
    runner, _ = _turn_runner(env, provider, registry)
    name = next(b.provider_name for b in runner.catalog.bindings if b.tool_id == 'application.orchestrators.read')
    def read(n, flow='flow'):
        return '', (ModelToolCall(f'read-{n}', name, {'payload': {
            'action': 'workflow', 'workflow_id': flow}}),)
    # Source337a triage: Source313a asks once more after a turn that only looked things up; the lead sends its answer again.
    provider.responses = [read(1), read(2), ('Still working.', ()), ('Still working.', ())]
    request = ModelRequest('wait-owner', (ModelMessage('user', 'Continue the task.'),), max_output_tokens=512)
    return env, registry, provider, runner, request, calls, snapshot


@pytest.mark.parametrize('envelope', ['payload', 'payload_json'])
def test_both_retained_envelopes_report_the_same_fresh_observation(envelope):
    from types import SimpleNamespace
    from agent_rocko.workflow_wait_yield import pending_workflow_read
    payload = {'action':'workflow', 'workflow_id':'flow'}
    call = SimpleNamespace(arguments={envelope:payload if envelope == 'payload' else json.dumps(payload)})
    snapshot = {'workflow':{'workflow_id':'flow'}, 'completion':None,
                'follow_up':{'action':'await_notification'}}
    outcome = SimpleNamespace(receipt=SimpleNamespace(status='succeeded'), result={'ok':True,'result':snapshot})
    assert pending_workflow_read('application.orchestrators.read', call, outcome)[0] == 'flow'


@pytest.mark.parametrize('extra', [{'payload_json': '{}'}, {'unexpected': True}])
def test_observer_does_not_accept_mixed_or_unknown_object_envelopes(extra):
    from types import SimpleNamespace
    from agent_rocko.workflow_wait_yield import pending_workflow_read
    call = SimpleNamespace(arguments={'payload': {'action':'workflow', 'workflow_id':'flow'}, **extra})
    outcome = SimpleNamespace(receipt=SimpleNamespace(status='succeeded'), result={})
    assert pending_workflow_read('application.orchestrators.read', call, outcome) is None


@pytest.mark.parametrize('inline', [False, True], ids=['artifact', 'journal'])
def test_duplicate_pending_read_yields_and_completed_replay_makes_no_calls(tmp_path, monkeypatch, inline):
    env, registry, provider, runner, request, calls, snapshot = setup(tmp_path)
    runner.chat_reply = True
    if inline:
        store = env.graph.artifact_store
        put_bytes = store.put_bytes

        def fail_outcome(content, *, media_type):
            if media_type == 'application/vnd.agent-rocko.model-tool-outcome+json':
                raise OSError('outcome artifact unavailable')
            return put_bytes(content, media_type=media_type)

        monkeypatch.setattr(store, 'put_bytes', fail_outcome)

    result = runner.run(request)
    assert result.final_result.finish_reason == 'workflow_wait'
    assert result.final_result.provider_id == 'agent-rocko'
    assert result.final_result.usage is None
    assert 'not yet confirmed complete' in result.final_result.content
    assert len(provider.requests) == len(calls) == 2
    assert snapshot['workflow']['status'] == 'active'
    completed, = [event for event in runner._events(request.request_id)
                  if event.event_type == 'mediated_model_turn.completed']
    assert ('inline_outcome' if inline else 'outcome_artifact') in completed.payload
    restarted, _ = _turn_runner(env, provider, registry)
    restarted.chat_reply = True
    assert restarted.run(request) == replace(result, replayed=True)
    assert len(provider.requests) == len(calls) == 2


@pytest.mark.parametrize('action', ['inspect_results', 'report_state', 'not_started'])
def test_no_yield_when_notification_is_not_confirmed(tmp_path, action):
    _, _, provider, runner, request, calls, _ = setup(tmp_path, action=action)
    assert runner.run(request).final_result.content == REPLY
    assert len(provider.requests) == 4 and len(calls) == 2  # Two reads, the answer, and the one ask Source313a adds.


def test_old_policy_does_not_gain_automatic_yield(tmp_path, monkeypatch):
    _, _, provider, runner, request, _, _ = setup(tmp_path)
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'].pop('workflow_wait_yield', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    assert runner.run(request).final_result.content == REPLY
    assert len(provider.requests) == 4


def test_changed_progress_and_new_user_turn_get_fresh_model_decisions(tmp_path):
    _, _, provider, runner, request, calls, snapshot = setup(tmp_path)
    execute = provider.execute
    def changed(request, **kwargs):
        if len(provider.requests) == 1:
            snapshot['workflow']['rounds'].append({'worker': 'finished'})
        return execute(request, **kwargs)
    provider.execute = changed
    assert runner.run(request).final_result.content == REPLY
    assert len(calls) == 2 and len(provider.requests) == 4
    provider.responses = [('Fresh status response.', ())]
    assert runner.run(replace(request, request_id='new-user-status')).final_result.content == 'Fresh status response.\n\n' + NOTHING
    assert len(provider.requests) == 5


def test_interrupted_yield_reuses_saved_reads_without_inference(tmp_path, monkeypatch):
    env, registry, provider, runner, request, calls, _ = setup(tmp_path)
    def interrupted(*args, **kwargs):
        raise RuntimeError('simulated interruption before final receipt')
    monkeypatch.setattr(runner, '_persist_outcome', interrupted)
    with pytest.raises(RuntimeError, match='simulated interruption'):
        runner.run(request)
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result.finish_reason == 'workflow_wait'
    assert len(calls) == len(provider.requests) == 2


@pytest.mark.parametrize('mixed_batch', [False, True])
def test_independent_reads_reset_or_prevent_yield(tmp_path, mixed_batch):
    _, _, provider, runner, request, calls, _ = setup(tmp_path)
    first, second, *final = provider.responses
    other = ModelToolCall('independent-read', first[1][0].name,
                          {'payload': {'action': 'workflow_directory'}})
    provider.responses = ([first, ('', (*second[1], other)), *final] if mixed_batch else
                          [first, ('', (other,)), second, *final])
    assert runner.run(request).final_result.content == REPLY
    assert len(calls) == 3
