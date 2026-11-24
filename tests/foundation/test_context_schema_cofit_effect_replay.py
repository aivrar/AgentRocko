"""A capacity fallback cannot re-execute an approved completed effect."""
import pytest

from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT, encoded
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message
from .test_mediated_context_rollover import _approve
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def test_saved_capacity_fallback_survives_approval_wait_and_completed_effect_replay(tmp_path):
    env = _environment(tmp_path)
    effects = []
    calls = [ModelToolCall('write', 'fixture_write', {}), ModelToolCall('read', 'fixture_read', {})]
    request = ModelRequest('effect-schema-cofit', (ModelMessage('system', 'Exact authority ' + 's' * 18000),
        ModelMessage('user', 'Run the approved action once, read its evidence and finish.')), max_output_tokens=2048, stream=False)
    provider = _ScriptedProvider(env.binding.route, [('', (calls[0],)), ('', (calls[1],)), ('Finished.', ())])
    provider.context_tokens = 16384
    registry = MediatedToolRegistry()
    runners = []

    def read(_context, _args):
        effects.append('read')
        previous = provider.requests[-1]
        # Follow the saved placement policy: current runs use a trailing user
        # status cue; older runs retain their merged system prefix.
        policy=next(e for e in runners[-1]._events(request.request_id)
                    if e.event_type=='mediated_model_turn.context_policy')
        if policy.payload.get('host_note_placement')=='tail_status':
            host_note=previous.messages[-1]
            assert host_note.role=='user' and host_note.content.startswith('Host execution limits:')
            prior=previous.messages[len(request.messages):-1]
        else:
            prefix = request.messages[0].content + '\n\n'
            assert previous.messages[0].content.startswith(prefix)
            host_note = ModelMessage('system', previous.messages[0].content[len(prefix):])
            prior=previous.messages[len(request.messages):]
        source = [*request.messages, *prior,
                  ModelMessage('assistant', '', (calls[1],)), _message(calls[1], {'text':'x'})]
        budget = runners[-1]._context_message_budget(request, source, set(), context_version=21, host_note=host_note)
        room = budget - len(encoded([m.as_dict() for m in source])) - 1300
        assert 1000 < room < 60000
        return {'text':'w' * (room+1)}

    for name, effect, handler in [
        ('write', 'external_effect', lambda _ctx, _args: effects.append('write') or {'saved':'x' * 200}),
        ('read', 'read_only', read),
    ]:
        registry.register(MediatedToolDefinition(tool_id='fixture.'+name, version='1.0.0',
            description='Exact fixture evidence', category='fixture', effect=effect,
            required_authorities=('repository.read','tool.invoke'), required_skill_ids=('repository.tool-inspect',),
            approval_required=effect!='read_only', max_result_bytes=65536,
            argument_schema={'type':'object','additionalProperties':False,'required':[],
                'properties':{f'help{i}':{'type':'string','description':'x'*1000} for i in range(3)} if name=='write' else {}}),handler)
    registry.seal()
    runner, executor = _turn_runner(env, provider, registry)
    runners.append(runner)
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    assert effects == [] and len(provider.requests)==1
    _approve(executor, env, pending.value, 1)
    runner, _executor = _turn_runner(env, provider, registry)
    runners.append(runner)
    result = runner.run(request)
    assert result.final_result.content == 'Finished.'
    assert [receipt.status for receipt in result.tool_receipts] == ['succeeded','succeeded']
    assert effects == ['write','read'] and len(provider.requests)==3
    rollovers = [e for e in runner._events(request.request_id) if e.event_type==ROLLOVER_EVENT]
    assert any(e.payload['restore_original_exchanges'] is False for e in rollovers)
    hashes = [e.event_hash for e in runner._events(request.request_id)]
    restarted, _executor = _turn_runner(env, provider, registry)
    replay = restarted.run(request)
    assert replay.replayed and replay.final_result==result.final_result
    assert effects == ['write','read'] and len(provider.requests)==3
    assert hashes == [e.event_hash for e in restarted._events(request.request_id)]
