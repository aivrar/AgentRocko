"""Keep useful members of oversized read batches without squeezing every reply."""
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from .test_fresh_result_reply_budget import setup, assert_bounded
from .test_mediated_tool_execution import _turn_runner
from .test_recent_result_reply_budget import contents


def oversized_batch(tmp_path, *, version=None, all_huge=False):
    env, registry, provider, runner, request, effects, bodies = setup(tmp_path)
    # Each result is individually bounded, but their complete batch cannot fit.
    # One useful result fits only after lowering the oversized reply reserve.
    bodies[1] = 'first source line\n' * (1800 if all_huge else 550)
    bodies[2] = 'second source line\n' * 2400
    if version is not None:
        append = runner._append
        def old_policy(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload']['fresh_result_reply_budget'] = version
            return append(*args, **kwargs)
        runner._append = old_policy
    return env, registry, provider, runner, request, effects, bodies


@pytest.mark.parametrize('large_first', [False, True])
def test_oversized_batch_keeps_fitting_source_and_exact_archive_for_other(tmp_path, large_first):
    env, _, provider, runner, request, effects, bodies = oversized_batch(tmp_path)
    wanted = bodies[1]
    if large_first:
        bodies[1], bodies[2] = bodies[2], bodies[1]
    runner.run(request)
    final = provider.requests[-1]
    assert contents(final) == [wanted]
    archived = [json.loads(m.content) for m in final.messages if m.role == 'tool'
                and 'archived_result' in json.loads(m.content)]
    assert len(archived) == 1
    assert 2048 < final.max_output_tokens < request.max_output_tokens
    assert effects == [1, 2]
    assert_bounded(provider, request.max_output_tokens)
    assert runner.run(request).replayed and len(provider.requests) == 2


@pytest.mark.parametrize('version', [1, 2])
def test_older_saved_allocations_keep_original_oversized_batch_behavior(tmp_path, version):
    _, _, provider, runner, request, effects, _ = oversized_batch(tmp_path, version=version)
    runner.run(request)
    assert contents(provider.requests[-1]) == []
    assert provider.requests[-1].max_output_tokens == request.max_output_tokens
    assert effects == [1, 2]
    assert_bounded(provider, request.max_output_tokens)


def test_reply_ceiling_is_preserved_when_no_result_fits(tmp_path):
    _, _, provider, runner, request, _, _ = oversized_batch(tmp_path, all_huge=True)
    runner.run(request)
    assert contents(provider.requests[-1]) == []
    assert provider.requests[-1].max_output_tokens == request.max_output_tokens
    assert_bounded(provider, request.max_output_tokens)


def test_partial_batch_resume_reuses_exact_saved_request_without_reexecution(tmp_path):
    env, registry, provider, runner, request, effects, bodies = oversized_batch(tmp_path)
    observed = runner._observed_turn
    class Crash(BaseException):
        pass
    def crash(*args, **kwargs):
        result = observed(*args, **kwargs)
        if kwargs['turn'] == 2:
            raise Crash()
        return result
    runner._observed_turn = crash
    with pytest.raises(Crash):
        runner.run(request)
    sent = provider.requests[-1]
    assert contents(sent) == [bodies[1]]
    resumed, _ = _turn_runner(env, provider, registry)
    assert resumed.run(request).final_result.content == 'Exact evidence received.'
    assert len(provider.requests) == 2 and effects == [1, 2]
    assert provider.requests[-1] == sent
