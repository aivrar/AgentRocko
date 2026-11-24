"""A small-context worker can keep the last file and check result together."""
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from .test_fresh_result_reply_budget import setup, assert_bounded
from .test_mediated_context_rollover import _call
from .test_mediated_tool_execution import _turn_runner


def sequential(tmp_path, *, legacy=False, oversized_previous=False):
    env, registry, provider, runner, request, effects, bodies = setup(tmp_path)
    if oversized_previous:
        bodies[1] = 'large previous evidence\n' * 2000
    provider.responses = [('', (_call(1),)), ('', (_call(2),)), ('Done from both sources.', ())]
    if legacy:
        append = runner._append
        def old_policy(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload']['fresh_result_reply_budget'] = 1
            return append(*args, **kwargs)
        runner._append = old_policy
    return env, registry, provider, runner, request, effects, bodies


def contents(request):
    return [json.loads(m.content)['result']['content'] for m in request.messages
            if m.role == 'tool' and 'content' in (json.loads(m.content).get('result') or {})]


def test_two_sequential_results_reach_next_turn_exactly_without_rereading(tmp_path):
    env, _registry, provider, runner, request, effects, bodies = sequential(tmp_path)
    runner.run(request)
    assert effects == [1, 2]
    assert contents(provider.requests[-1]) == [bodies[1], bodies[2]]
    assert 2048 <= provider.requests[-1].max_output_tokens < request.max_output_tokens
    assert_bounded(provider, request.max_output_tokens)
    assert runner.run(request).replayed and len(provider.requests) == 3


def test_saved_latest_only_budget_still_archives_previous_result(tmp_path):
    _env, _registry, provider, runner, request, effects, bodies = sequential(tmp_path, legacy=True)
    runner.run(request)
    assert effects == [1, 2]
    assert contents(provider.requests[-1]) == [bodies[2]]
    assert_bounded(provider, request.max_output_tokens)


def test_oversized_previous_exchange_does_not_displace_complete_latest_result(tmp_path):
    _env, _registry, provider, runner, request, effects, bodies = sequential(tmp_path, oversized_previous=True)
    runner.run(request)
    assert contents(provider.requests[-1]) == [bodies[2]]
    assert provider.requests[-1].max_output_tokens >= 2048
    assert effects == [1, 2]
    assert_bounded(provider, request.max_output_tokens)


def test_restart_after_second_result_reconstructs_saved_allocation(tmp_path):
    env, registry, provider, runner, request, effects, bodies = sequential(tmp_path)
    observed = runner._observed_turn
    class Crash(BaseException):
        pass
    def crash(*args, **kwargs):
        result = observed(*args, **kwargs)
        if kwargs['turn'] == 3:
            raise Crash()
        return result
    runner._observed_turn = crash
    with pytest.raises(Crash):
        runner.run(request)
    sent = provider.requests[-1]
    assert contents(sent) == [bodies[1], bodies[2]]
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result.content == 'Done from both sources.'
    assert len(provider.requests) == 3 and effects == [1, 2]
    assert provider.requests[-1] == sent


def test_older_completion_metadata_cannot_crowd_recent_file_and_test_back_out(tmp_path):
    from dataclasses import replace
    from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
    from agent_rocko.mediated_context_rollover import (
        CURRENT_CONTEXT_VERSION, create_projection, encoded, fresh_projection_rows, validate_projection,
    )
    from .test_context_completion_observations import _source
    messages, _ = _source()
    old = json.loads(messages[3].content)
    old['result']['result']['long_saved_metadata'] = 'old ' * 5000
    messages[3] = replace(messages[3], content=encoded(old).decode())
    test = json.loads(messages[5].content)
    test['result']['result'].pop('native_diagnostics')
    test['result']['result']['command']['arguments'] = ['small test command']
    messages[5] = replace(messages[5], content=encoded(test).decode())
    budget = len(encoded(fresh_projection_rows(messages, 2, version=CURRENT_CONTEXT_VERSION, complete_groups=2)))
    store = ImmutableHarnessArtifactStore(tmp_path)
    saved = create_projection(store, messages, 2, budget, version=CURRENT_CONTEXT_VERSION)
    projected = validate_projection(store, saved, messages=messages, base_count=2, version=CURRENT_CONTEXT_VERSION)
    assert projected[-4:] == messages[-4:]
    assert len(encoded([m.as_dict() for m in projected])) <= budget


@pytest.mark.parametrize('value', [0, 8, True, '2'])
def test_invalid_saved_budget_version_refuses_before_inference(tmp_path, value):
    _env, _registry, provider, runner, request, _effects, _bodies = sequential(tmp_path)
    append = runner._append
    def invalid(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload']['fresh_result_reply_budget'] = value
        return append(*args, **kwargs)
    runner._append = invalid
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='fresh-result'):
        runner.run(request)
    assert not provider.requests
