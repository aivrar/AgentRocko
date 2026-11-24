"""Recalled pages must fit the complete next turn, including discovery guidance."""
import json

import pytest

from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, ROLLOVER_EVENT, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_context_page_allocation import _setup


@pytest.mark.parametrize('discovery', [False, True])
def test_exact_pages_fit_complete_next_turn_with_optional_discovery(tmp_path, monkeypatch, discovery):
    env, provider, _, runner, request, effects, reads = _setup(
        tmp_path, monkeypatch=monkeypatch, version=CURRENT_CONTEXT_VERSION)
    if discovery:
        runner.recent_tool_ids = lambda: ()
    outcome = runner.run(request)
    final = provider.requests[-1]
    pages = {message.tool_call_id: json.loads(message.content)['result']
             for message in final.messages if message.role == 'tool' and message.tool_call_id.startswith('read-')}
    assert set(pages) == {call.call_id for call in reads}
    checkpoint = next(event for event in runner._events(request.request_id)
                      if event.event_type == ROLLOVER_EVENT)
    ref, _ = validate_projection(env.artifact_store, checkpoint.payload, version=CURRENT_CONTEXT_VERSION)[1]
    exact = json.loads(read_artifact(env.artifact_store, ref, version=CURRENT_CONTEXT_VERSION))['content']
    for call in reads:
        page = pages[call.call_id]
        end = page['offset'] + len(page['text'])
        assert page['text'] == exact[page['offset']:end]
        assert 0 < len(page['text']) <= call.arguments['limit']
        assert page['next_offset'] == end and not page['complete']
    assert any('Recent tools are optional discovery preferences' in message.content
               for message in final.messages if message.content.startswith('Host execution limits:')) is discovery
    assert request.messages[0].content in final.messages[0].content
    assert all(estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
               sent.max_output_tokens) <= provider.context_tokens for sent in provider.requests)
    assert effects == [1] and outcome.tool_call_count == 5
    assert runner.run(request).replayed and len(provider.requests) == 3


def test_saved_v25_discovery_run_keeps_its_original_page_failure(tmp_path, monkeypatch):
    _, provider, _, runner, request, effects, _ = _setup(tmp_path, monkeypatch=monkeypatch, version=25)
    runner.recent_tool_ids = lambda: ()
    # A historical marker lacks this newer independent policy. Merely setting
    # CURRENT_CONTEXT_VERSION=25 still enrolls it on a freshly created marker.
    append = runner._append
    def legacy(*args, **kwargs):
        if kwargs.get('event_type') == 'mediated_model_turn.context_policy':
            kwargs['payload'].pop('reader_reply_floor_commit', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', legacy)
    with pytest.raises(ModelProviderError) as error:
        runner.run(request)
    assert error.value.code == 'context_budget_exhausted'
    assert len(provider.requests) == 2 and effects == [1]
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', CURRENT_CONTEXT_VERSION)
    with pytest.raises(ModelProviderError) as resumed:
        runner.run(request)
    assert resumed.value.code == 'context_budget_exhausted' and len(provider.requests) == 2
