"""Regression: C1153 returned archive-recall XML as completed research."""
import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_research_final_answer import research_fixture, request
from .test_mediated_tool_execution import _turn_runner


def recall(result, offset=0):
    return (f'<tool_call>\n<function=context_read_tool_result>\n<parameter=limit>\n8192\n'
            f'</parameter>\n<parameter=offset>\n{offset}\n</parameter>\n<parameter=result>\n'
            f'{result}\n</parameter>\n<parameter=view>\nauto\n</parameter>\n</function>\n</tool_call>')


HERMES = recall(4) + '\n' + recall(5)
PI = recall(6, 8192) + '\n' + recall(7, 8192)


@pytest.mark.parametrize('content,digest', [
    (HERMES, '363817206adcc5095cfd2ca94f328422e72d46d0c6533bd7feb26a91b9857c57'),
    (PI, '7aee5326a2c75e47f6213c52c6f16131f6fb9d736dc43c7afeabb1f6276e24bc'),
])
@pytest.mark.parametrize('max_turns', [1, 2])
def test_observed_recall_template_is_not_research(tmp_path, content, digest, max_turns):
    assert hashlib.sha256(content.encode()).hexdigest() == digest
    env, provider, registry, calls = research_fixture(tmp_path, [(content, ())])
    previous = None
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, registry, max_turns=max_turns)
        with pytest.raises(ModelProviderError, match='not a sourced answer') as error:
            runner.run(request())
        assert error.value.code == 'invalid_tool_protocol'
        events = runner._events(request().request_id)
        policy = next(e.payload for e in events if e.event_type == 'mediated_model_turn.context_policy')
        assert policy['public_research_final_format'] == 3
        assert not any(e.event_type == 'mediated_model_turn.completed' for e in events)
        observed = [e for e in events if e.event_type == 'mediated_model_turn.model_observed']
        assert len(observed) == 1
        saved = json.loads(env.artifact_store.read(ImmutableHarnessArtifact(**dict(observed[0].payload['result_artifact']))))
        assert saved['content'] == content and not saved['tool_calls']
        if previous is not None:
            assert events == previous
        previous = events
    assert len(provider.requests) == 1 and not calls
    assert bool(provider.requests[0].tools) == (max_turns > 1)
    assert env.broker.snapshot()['active_activity_count'] == 0


@pytest.mark.parametrize('version', [None, 1, 2])
def test_prior_recall_result_and_replay_stay_exact(tmp_path, monkeypatch, version):
    env, provider, registry, calls = research_fixture(tmp_path, [(HERMES, ())])
    runner, _ = _turn_runner(env, provider, registry, max_turns=1)
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            payload = dict(kwargs['payload'])
            if version is None:
                payload.pop('public_research_final_format')
            else:
                payload['public_research_final_format'] = version
            kwargs['payload'] = payload
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    original = runner.run(request())
    events = runner._events(request().request_id)
    again, _ = _turn_runner(env, provider, registry, max_turns=1)
    replay = again.run(request())
    assert replay.replayed and replay.final_result == original.final_result
    assert original.final_result.content == HERMES
    assert again._events(request().request_id) == events
    assert len(provider.requests) == 1 and not calls


def test_recall_nonanswer_never_repeats_preceding_search(tmp_path):
    env, provider, registry, calls = research_fixture(tmp_path, [
        ('', (ModelToolCall('actual-search', 'web_search', {'query': 'reference'}),)),
        (PI, ()),
    ])
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, registry, max_turns=2)
        with pytest.raises(ModelProviderError) as error:
            runner.run(request())
        assert error.value.code == 'invalid_tool_protocol'
    assert len(provider.requests) == 2 and calls == [{'query': 'reference'}]


@pytest.mark.parametrize('value', [True, 4])
def test_new_saved_format_still_rejects_invalid_values(tmp_path, monkeypatch, value):
    env, provider, registry, calls = research_fixture(tmp_path, [('No source available.', ())])
    runner, _ = _turn_runner(env, provider, registry, max_turns=1)
    append = runner._append
    def invalid_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'] = {**kwargs['payload'], 'public_research_final_format': value}
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', invalid_policy)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='research final-format'):
        runner.run(request())
    assert not provider.requests and not calls


@pytest.mark.parametrize('working_turns', [1, 2])
def test_workflow_rejects_recall_before_spending_review(tmp_path, monkeypatch, working_turns):
    from agent_rocko import mediated_model_tools
    from .test_public_research_workflow import setup
    from . import test_task_execution_authorization as permissions
    from .test_workflow_task_requirements import create_from_user
    monkeypatch.setattr(mediated_model_tools, 'MAX_MEDIATED_MODEL_TURNS', working_turns)
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    scenario.fabric.task_execution_authority.grant(permissions.USER, capsule_id='rocko',
        request_id='requirements-user', prompt=permissions.PROMPT,
        options={'mode': 'full_auto', 'max_effects': 1, 'allow_public_research': True})
    create_from_user(scenario, runtime, permissions.PROMPT)
    original = scenario.worker.execute
    def reply(request, **kwargs):
        return replace(original(request, **kwargs), content=HERMES, finish_reason='stop', tool_calls=())
    scenario.worker.execute = reply
    try:
        result = scenario.run()
        assert result['status'] == 'blocked'
        assert len(scenario.worker.requests) == 1
        assert not scenario.reviewer.requests and not transport.calls
    finally:
        permissions._clear(scenario.broker)
