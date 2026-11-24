"""A one-off old read must not prevent a fitting recent pair surviving receipts."""
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_fresh_result_reply_budget import assert_bounded
from .test_mediated_tool_execution import _turn_runner
from .test_workspace_read_window_budget import setup as read_setup, visible


def setup(tmp_path, *, legacy=False):
    env, old, provider, _, request, effects, texts = read_setup(tmp_path, oversized=True)
    registry = MediatedToolRegistry()
    entry = old.resolve('application.workspaces.file', '1.0.0')
    registry.register(entry.definition, entry.handler)
    observations = []
    for number in (1, 2):
        def observe(_context, _args, n=number):
            observations.append(n)
            return {'record': n, 'state': 'completed', 'source_sha256': str(n) * 64,
                    'notice': 'This is an exact saved observation, not permission.'}
        registry.register(MediatedToolDefinition(tool_id=f'fixture.receipt{number}', version='1.0.0',
            description='Read a saved check receipt.', category='workspace', effect='read_only',
            required_authorities=('tool.invoke',), required_skill_ids=(), approval_required=False,
            max_result_bytes=4096, argument_schema={'type':'object','properties':{},
                'required':[], 'additionalProperties':False}), observe)
    registry.seal()
    provider.responses = [('', (ModelToolCall('read-'+str(i), 'application_workspaces_file',
                          {'path':f'src/{i}.py'}),)) for i in (0, 1, 2)] + [
        ('', (ModelToolCall('receipt-'+str(i), 'fixture_receipt'+str(i), {}),)) for i in (1, 2)
    ] + [('Finished from the current pair and saved receipts.', ())]
    runner, _ = _turn_runner(env, provider, registry)
    runner.required_tool_ids = ('application.workspaces.file', 'fixture.receipt1', 'fixture.receipt2')
    if legacy:
        append = runner._append
        def old_policy(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload']['fresh_result_reply_budget'] = 4
            return append(*args, **kwargs)
        runner._append = old_policy
    return env, registry, provider, runner, request, effects, observations, texts


def test_recent_exact_files_and_intervening_receipts_fit_real_16k_envelope(tmp_path):
    _, _, provider, runner, request, effects, observations, texts = setup(tmp_path)
    runner.run(request)
    sent = provider.requests[-1]
    assert visible(sent) == {name:texts[name] for name in ('src/1.py','src/2.py')}
    saved = [json.loads(m.content)['result']['record'] for m in sent.messages
             if m.role == 'tool' and m.tool_call_id.startswith('receipt-')]
    assert saved == [1, 2]
    assert effects == ['src/0.py','src/1.py','src/2.py'] and observations == [1, 2]
    assert 2048 <= sent.max_output_tokens <= request.max_output_tokens
    assert_bounded(provider, request.max_output_tokens)


def test_saved_policy_four_keeps_its_previous_result_allocation(tmp_path):
    _, _, provider, runner, request, effects, observations, _ = setup(tmp_path, legacy=True)
    runner.run(request)
    assert set(visible(provider.requests[-1])) != {'src/1.py','src/2.py'}
    assert len(effects) == 3 and observations == [1, 2]
    assert_bounded(provider, request.max_output_tokens)


def test_restart_keeps_saved_pair_decision_without_repeating_calls_or_receipts(tmp_path):
    env, registry, provider, runner, request, effects, observations, texts = setup(tmp_path)
    observe = runner._observed_turn
    class Crash(BaseException): pass
    def crash(*args, **kwargs):
        result = observe(*args, **kwargs)
        if kwargs['turn'] == 6: raise Crash()
        return result
    runner._observed_turn = crash
    with pytest.raises(Crash):
        runner.run(request)
    sent = provider.requests[-1]
    assert visible(sent) == {name:texts[name] for name in ('src/1.py','src/2.py')}
    resumed, _ = _turn_runner(env, provider, registry)
    resumed.required_tool_ids = runner.required_tool_ids
    assert resumed.run(request).final_result.content == 'Finished from the current pair and saved receipts.'
    assert len(provider.requests) == 6 and len(effects) == 3 and observations == [1, 2]
    assert provider.requests[-1] == sent
