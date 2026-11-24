"""Inherited evidence can spend reply headroom, without changing old calls or data."""
from dataclasses import replace
import pytest

from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from .test_fresh_result_reply_budget import setup, assert_bounded


@pytest.mark.parametrize('enabled,huge', [(True,False),(False,False),(True,True)])
def test_inherited_base_budget_is_bounded_opt_in_and_replayable(tmp_path, enabled, huge):
    env, registry, provider, old_runner, request, effects, _ = setup(tmp_path)
    provider.responses = [('Corrected from saved sources.', ())]
    content = 'Exact saved evidence: ' + 'x'*(52000 if huge else 32000)
    request = replace(request, messages=(ModelMessage('system','Complete the bounded correction.'),
                                         ModelMessage('user',content)))
    def compose():
        return compose_mediated_harness_operation(provider,env.graph,env.broker,env.binding,
            old_runner.workload, workspace_root=env.root, registry=registry,
            base_evidence_reply_budget=enabled).runner
    runner = compose()
    if not enabled or huge:
        with pytest.raises(ModelProviderError, match='context'):
            runner.run(request)
        assert provider.requests == [] and effects == []
    else:
        result = runner.run(request)
        assert result.final_result.content == 'Corrected from saved sources.'
        assert len(provider.requests) == 1 and effects == []
        sent = provider.requests[0]
        assert any(message.content == content for message in sent.messages)
        assert 2048 <= sent.max_output_tokens < request.max_output_tokens
        assert_bounded(provider,request.max_output_tokens)
        assert compose().run(request).replayed and len(provider.requests) == 1
    policy = next(e.payload for e in runner._events(request.request_id) if e.event_type==POLICY_EVENT)
    assert ('base_evidence_reply_budget' in policy) is enabled


@pytest.mark.parametrize('policy', ['saved', 'markerless', 'forged', 'eligibility_changed'])
def test_interrupted_budget_policy_is_reused_or_refused_before_model(tmp_path, monkeypatch, policy):
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
    env, registry, provider, old, request, effects, _ = setup(tmp_path)
    provider.responses = [('Exact saved repair.', ())]
    text = 'Exact saved evidence: ' + 'x'*32000
    request = replace(request, messages=(ModelMessage('system','Correct the saved work.'), ModelMessage('user',text)))
    def compose(enabled=True):
        return compose_mediated_harness_operation(provider,env.graph,env.broker,env.binding,
            old.workload,workspace_root=env.root,registry=registry,base_evidence_reply_budget=enabled).runner
    runner = compose()
    append = runner._append
    class Crash(BaseException): pass
    def commit_then_crash(*args, **kwargs):
        is_policy = kwargs.get('event_type') == POLICY_EVENT
        if is_policy and policy == 'markerless':
            kwargs['payload'].pop('base_evidence_reply_budget')
        if is_policy and policy == 'forged':
            kwargs['payload']['base_evidence_reply_budget'] = True
        result = append(*args, **kwargs)
        if is_policy: raise Crash()
        return result
    monkeypatch.setattr(runner,'_append',commit_then_crash)
    with pytest.raises(Crash): runner.run(request)
    assert not provider.requests and not effects
    restarted = compose(policy != 'eligibility_changed')
    if policy == 'saved':
        assert restarted.run(request).final_result.content == 'Exact saved repair.'
        assert len(provider.requests)==1 and any(m.content==text for m in provider.requests[0].messages)
        assert_bounded(provider,request.max_output_tokens)
    else:
        error = ModelProviderError if policy=='markerless' else MediatedModelToolTurnIndeterminate
        with pytest.raises(error): restarted.run(request)
        assert not provider.requests
    assert not effects


def test_observed_saved_repair_replays_without_second_model_call(tmp_path, monkeypatch):
    env, registry, provider, old, request, effects, _ = setup(tmp_path)
    provider.responses = [('Exact saved repair.', ())]
    request = replace(request,messages=(ModelMessage('system','Correct saved work.'),
        ModelMessage('user','Exact evidence: '+'x'*32000)))
    def compose():
        return compose_mediated_harness_operation(provider,env.graph,env.broker,env.binding,
            old.workload,workspace_root=env.root,registry=registry,base_evidence_reply_budget=True).runner
    runner=compose(); observed=runner._observed_turn
    class Crash(BaseException): pass
    def crash(*args,**kwargs):
        observed(*args,**kwargs)
        raise Crash()
    monkeypatch.setattr(runner,'_observed_turn',crash)
    with pytest.raises(Crash):runner.run(request)
    assert len(provider.requests)==1
    assert compose().run(request).final_result.content=='Exact saved repair.'
    assert len(provider.requests)==1 and not effects
