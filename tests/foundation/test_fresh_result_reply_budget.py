"""Fresh evidence reaches small-context models without exceeding reply ceilings."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT, ROLLOVER_EVENT, READ_TOOL_NAME
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def setup(tmp_path, *, legacy=False, huge=False, reply=8192):
    env = _environment(tmp_path)
    bodies = {1: ('def read_source():\n    return "exact"\n' * 180),
              2: ('# Escaped and UTF-8 evidence: "\\\t café\n' * 140)}
    if huge:
        bodies = {1: 'source line\n' * 4000}
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args['value']) or
                         {'content': bodies[args['value']], 'complete': True})
    provider = _ScriptedProvider(env.binding.route, [
        ('', tuple(_call(i) for i in bodies)), ('Exact evidence received.', ())])
    provider.context_tokens = 16384
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request('fresh-result-budget'), messages=(
        ModelMessage('system', 'Exact original task and evidence: ' + 'x' * 13000),
        ModelMessage('user', 'Read the evidence once, then answer.')),
        max_output_tokens=reply)
    if legacy:
        append = runner._append
        def old_marker(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload'].pop('fresh_result_reply_budget', None)
            return append(*args, **kwargs)
        runner._append = old_marker
    return env, registry, provider, runner, request, effects, bodies


def assert_bounded(provider, ceiling):
    for sent in provider.requests:
        assert sent.max_output_tokens <= ceiling
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                            sent.max_output_tokens) <= provider.context_tokens


def test_complete_fresh_sources_reach_16k_model_once_and_reply_stays_within_cap(tmp_path):
    _env, _registry, provider, runner, request, effects, bodies = setup(tmp_path)
    events = []
    outcome = runner.run(request, on_stream_event=events.append)
    assert outcome.turn_count == 2 and effects == [1, 2]
    final = provider.requests[-1]
    observed = [json.loads(m.content)['result'] for m in final.messages if m.role == 'tool']
    assert observed == [{'content': bodies[i], 'complete': True} for i in (1, 2)]
    assert 2048 <= final.max_output_tokens < request.max_output_tokens
    assert provider.requests[0].max_output_tokens == request.max_output_tokens
    assert runner.last_tool_visibility['fresh_result_reply_budget_applied']
    assert_bounded(provider, request.max_output_tokens)
    assert runner.run(request).replayed and len(provider.requests) == 2 and effects == [1, 2]


def test_saved_policy_without_new_flag_keeps_original_reply_and_archival(tmp_path):
    _env, _registry, provider, runner, request, effects, bodies = setup(tmp_path, legacy=True)
    runner.run(request)
    final = provider.requests[-1]
    assert final.max_output_tokens == 8192 and effects == [1, 2]
    assert any('archived' in m.content for m in final.messages)
    retained = [(json.loads(m.content).get('result') or {}).get('content') for m in final.messages if m.role == 'tool']
    assert retained != list(bodies.values())
    assert any(e.event_type == ROLLOVER_EVENT for e in runner._events(request.request_id))
    assert_bounded(provider, request.max_output_tokens)


def test_smaller_requested_reply_is_never_increased(tmp_path):
    _env, _registry, provider, runner, request, _effects, bodies = setup(tmp_path, reply=1024)
    runner.run(request)
    assert [r.max_output_tokens for r in provider.requests] == [1024, 1024]
    retained = [json.loads(m.content)['result']['content'] for m in provider.requests[-1].messages if m.role == 'tool']
    assert retained == list(bodies.values())
    assert_bounded(provider, 1024)


def test_oversized_fresh_source_uses_exact_archive_instead_of_starving_reply(tmp_path):
    _env, _registry, provider, runner, request, effects, _bodies = setup(tmp_path, huge=True)
    runner.run(request)
    assert provider.requests[-1].max_output_tokens == 8192 and effects == [1]
    assert any(e.event_type == ROLLOVER_EVENT for e in runner._events(request.request_id))
    assert_bounded(provider, request.max_output_tokens)


def test_resume_after_observed_adjusted_reply_preserves_request_without_reexecution(tmp_path):
    env, registry, provider, runner, request, effects, _bodies = setup(tmp_path)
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
    assert provider.requests[-1].max_output_tokens < request.max_output_tokens
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result.content == 'Exact evidence received.'
    assert len(provider.requests) == 2 and effects == [1, 2]
    assert_bounded(provider, request.max_output_tokens)


def test_archived_pages_share_headroom_with_reply_and_arrive_exactly(tmp_path):
    env, _registry, provider, runner, request, effects, _bodies = setup(tmp_path, huge=True)
    reads = tuple(ModelToolCall('page-' + str(offset), READ_TOOL_NAME,
                                {'result': 1, 'offset': offset, 'limit': 2048}) for offset in (0, 2048))
    provider.responses = [('', (_call(1),)), ('', reads), ('Read exact pages.', ())]
    runner.run(request)
    pages = [json.loads(m.content)['result'] for m in provider.requests[-1].messages
             if m.role == 'tool' and m.tool_call_id.startswith('page-')]
    assert len(pages) == 2 and all(len(p['text']) == 2048 for p in pages)
    from agent_rocko.mediated_context_rollover import read_artifact, validate_projection
    checkpoint = next(e for e in runner._events(request.request_id) if e.event_type == ROLLOVER_EVENT)
    version = checkpoint.payload['context_version']
    refs = validate_projection(env.artifact_store, checkpoint.payload, version=version)
    source = json.loads(read_artifact(env.artifact_store, refs[1][0], version=version))['content']
    assert all(p['text'] == source[p['offset']:p['offset'] + 2048] for p in pages)
    assert effects == [1]
    assert_bounded(provider, request.max_output_tokens)
