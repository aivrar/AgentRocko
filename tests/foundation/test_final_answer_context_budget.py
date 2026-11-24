"""Final answers do not reserve schemas which are never sent to the model."""
import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from .test_workspace_read_window_budget import setup, visible
from .test_fresh_result_reply_budget import assert_bounded
from .test_mediated_tool_execution import _turn_runner


def scenario(tmp_path, *, legacy=False):
    env, registry, provider, _, request, effects, texts = setup(tmp_path)
    runner, _ = _turn_runner(env, provider, registry, max_turns=5)
    if legacy:
        append = runner._append
        def old(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload'].pop('final_answer_context', None)
            return append(*args, **kwargs)
        runner._append = old
    return env, registry, provider, runner, request, effects, texts


def test_final_answer_recovers_schema_headroom_but_old_saved_policy_is_unchanged(tmp_path):
    samples = []
    for label, legacy in [('old', True), ('new', False)]:
        _, _, provider, runner, request, effects, texts = scenario(tmp_path / label, legacy=legacy)
        runner.run(request)
        final = provider.requests[-1]
        assert not final.tools and all(r.tools for r in provider.requests[:-1])
        assert visible(final) == texts and effects == list(texts)
        assert_bounded(provider, request.max_output_tokens)
        samples.append((final.max_output_tokens, runner.last_tool_visibility))
    assert samples[1][0] > samples[0][0]
    assert samples[0][1]['schema_budget_bytes'] > 0
    assert samples[1][1]['schema_budget_bytes'] == 0
    assert samples[1][1]['advertised_tool_count'] == 0


def test_restart_reconstructs_final_answer_only_envelope_without_new_execution(tmp_path):
    env, registry, provider, runner, request, effects, texts = scenario(tmp_path)
    observed = runner._observed_turn
    class Crash(BaseException): pass
    def crash(*args, **kwargs):
        value = observed(*args, **kwargs)
        if kwargs['turn'] == 5: raise Crash()
        return value
    runner._observed_turn = crash
    with pytest.raises(Crash): runner.run(request)
    sent = provider.requests[-1]
    assert not sent.tools and visible(sent) == texts
    assert runner.last_tool_visibility['schema_budget_bytes'] == 0
    resumed, _ = _turn_runner(env, provider, registry, max_turns=8)
    assert resumed.run(request).final_result.content == 'Finished from the four exact files.'
    assert len(provider.requests) == 5 and effects == list(texts)
    assert provider.requests[-1] == sent


@pytest.mark.parametrize('flag', [True, 2])
def test_invalid_saved_final_answer_policy_is_refused_before_model(tmp_path, flag):
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
    _, _, provider, runner, request, _, _ = scenario(tmp_path)
    append = runner._append
    def invalid(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload']['final_answer_context'] = flag
        return append(*args, **kwargs)
    runner._append = invalid
    with pytest.raises(MediatedModelToolTurnIndeterminate): runner.run(request)
    assert not provider.requests
