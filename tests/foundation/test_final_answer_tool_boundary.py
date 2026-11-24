"""Disclose the existing final-turn limit without adding calls or effects."""
import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnLimit
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_run_limits import compose
from .test_mediated_task_budget import _request
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider


class ChoosesAdvertisedTool(_ScriptedProvider):
    def execute(self, request, **kwargs):
        number=len(self.requests)+1
        self.responses.append(('', (ModelToolCall('read-'+str(number), 'fixture_operation', {'value':number}),))
            if request.tools else ('Saved result: 1. No further tool was run.', ()))
        return super().execute(request, **kwargs)


def test_final_turn_finishes_from_saved_result_without_more_tools_and_replays(tmp_path):
    env=_environment(tmp_path)
    effects=[]
    registry=_fixture_registry(lambda ctx,args: effects.append(args['value']) or {'accepted':args['value']})
    provider=ChoosesAdvertisedTool(env.binding.route,[])
    original=compose(env,provider,registry,turns=2)
    result=original.runner.run(_request('final-answer-boundary'))
    assert result.final_result.content=='Saved result: 1. No further tool was run.'
    assert len(provider.requests)==2 and effects==[1]
    assert provider.requests[0].tools and not provider.requests[1].tools
    assert any('final answer without tool calls' in m.content for m in provider.requests[1].messages)
    assert original.runner.last_tool_visibility['final_answer_only']
    assert original.runner.last_tool_visibility['advertised_tool_count']==0
    assert compose(env,provider,registry,turns=8).runner.run(_request('final-answer-boundary')).replayed
    assert len(provider.requests)==2 and effects==[1]


def test_saved_context16_keeps_exact_old_final_turn_and_limit(tmp_path,monkeypatch):
    import agent_rocko.mediated_model_tools as turns
    env=_environment(tmp_path)
    effects=[]
    registry=_fixture_registry(lambda ctx,args: effects.append(args['value']) or {'accepted':args['value']})
    provider=ChoosesAdvertisedTool(env.binding.route,[])
    with monkeypatch.context() as old:
        old.setattr(turns,'CURRENT_CONTEXT_VERSION',16)
        original=compose(env,provider,registry,turns=2)
        # Interrupt after the first completed tool so reconstruction crosses versions.
        context=original.runner._context_messages
        def interrupt(base,messages,sha,turn,promoted,**kwargs):
            if turn==2:
                raise RuntimeError('fixture interruption')
            return context(base,messages,sha,turn,promoted,**kwargs)
        original.runner._context_messages=interrupt
        with pytest.raises(RuntimeError,match='fixture interruption'):
            original.runner.run(_request('old-final-boundary'))
    with pytest.raises(MediatedModelToolTurnLimit):
        compose(env,provider,registry,turns=8).runner.run(_request('old-final-boundary'))
    assert len(provider.requests)==2 and provider.requests[-1].tools and effects==[1]


def test_ignoring_no_tool_final_turn_cannot_execute_an_effect(tmp_path):
    env=_environment(tmp_path)
    effects=[]
    registry=_fixture_registry(lambda ctx,args: effects.append(args['value']) or {'accepted':args['value']})
    provider=_ScriptedProvider(env.binding.route,[
        ('', (ModelToolCall('read-one','fixture_operation',{'value':1}),)),
        ('', (ModelToolCall('read-two','fixture_operation',{'value':2}),))])
    with pytest.raises(MediatedModelToolTurnLimit):
        compose(env,provider,registry,turns=2).runner.run(_request('ignores-final-boundary'))
    assert not provider.requests[-1].tools and effects==[1]
