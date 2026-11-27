"""A repair that fits bare HTTP must still leave room to use its evidence."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_context_rollover import encoded
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_paged_public_repair_evidence import repair_request
from .test_research_complete_surface import setup


def working_request(target_bytes):
    request, texts = repair_request()
    payload = json.JSONDecoder().raw_decode(request.messages[1].content.split('\n', 1)[1])[0]
    evidence = payload['previous_own_output']['public_source_evidence']
    evidence['sources'] = evidence['sources'][:3]
    evidence['source_receipt_count'] = 3
    request = replace(request, max_output_tokens=2800, messages=(request.messages[0],
        ModelMessage('user', 'Assignment and reviewer findings.\n' + encoded(payload).decode())))
    padding = target_bytes - len(encoded([m.as_dict() for m in request.messages]))
    assert padding > 0
    request = replace(request, messages=(replace(request.messages[0], content=request.messages[0].content + 'x' * padding), request.messages[1]))
    return request, texts[:3]


@pytest.mark.parametrize('message_bytes', [35000, 37800])
def test_bare_fitting_repair_can_read_saved_source_and_finish(tmp_path, message_bytes):
    runner, provider, _ = setup(tmp_path)
    runner.base_evidence_reply_budget = True
    request, texts = working_request(message_bytes)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, request), request.max_output_tokens) <= 16384
    provider.responses = [
        ('', (ModelToolCall('saved-page', 'context_read_tool_result',
                          {'result': 1, 'view': 'task_source', 'offset': 0, 'limit': 8192}),)),
        ('The saved page supports this correction: https://docs.example.org/0', ()),
    ]
    outcome = runner.run(request)
    assert outcome.tool_call_count == 1 and len(provider.requests) == 2
    first, second = provider.requests
    assert 'text_archive' in first.messages[1].content
    projected = json.JSONDecoder().raw_decode('{' + first.messages[1].content.split('\n{', 1)[1])[0]
    assert 'text' not in projected['previous_own_output']['public_source_evidence']['sources'][0]['result']
    page = next(json.loads(m.content)['result'] for m in second.messages if m.role == 'tool')
    assert page['text'] == texts[0] and page['complete'] and not page['source_truncated']
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 16384
    assert runner.run(request).replayed and len(provider.requests) == 2


@pytest.mark.parametrize('message_bytes', [35000, 37800])
def test_interrupted_old_paging_policy_keeps_its_original_decision(tmp_path, monkeypatch, message_bytes):
    runner, provider, _ = setup(tmp_path)
    runner.base_evidence_reply_budget = True
    request, texts = working_request(message_bytes)
    append = runner._append
    def historical(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload']['paged_public_repair_evidence'] = 1
        return append(*args, **kwargs)
    def crash(*args, **kwargs):
        raise RuntimeError('Interrupted after saved policy, before preparation')
    with monkeypatch.context() as patch:
        patch.setattr(runner, '_append', historical)
        patch.setattr(runner, '_load_task_budget', crash)
        with pytest.raises(RuntimeError, match='Interrupted after saved policy'):
            runner.run(request)
    assert not provider.requests
    provider.responses = [('No new source was fetched; the prior review remains rejected.', ())]
    if message_bytes == 37800:
        with pytest.raises(ModelProviderError) as error:
            runner.run(request)
        assert error.value.code == 'context_budget_exhausted' and not provider.requests
    else:
        runner.run(request)
        assert provider.requests[0].messages[1] == request.messages[1]
        assert 'text_archive' not in provider.requests[0].messages[1].content
    policies = [e for e in runner._events(request.request_id) if e.event_type == 'mediated_model_turn.context_policy']
    assert len(policies) == 1 and policies[0].payload['paged_public_repair_evidence'] == 1


def test_large_context_retains_inline_sources_under_new_policy(tmp_path):
    runner, provider, _ = setup(tmp_path)
    provider.context_tokens = runner.context_tokens = 131072
    runner.base_evidence_reply_budget = True
    request, texts = working_request(37800)
    provider.responses = [('The saved evidence supports the requested correction.', ())]
    runner.run(request)
    assert provider.requests[0].messages[:2] == request.messages
    assert 'text_archive' not in provider.requests[0].messages[1].content
    assert next(e for e in runner._events(request.request_id) if e.event_type == 'mediated_model_turn.context_policy').payload['paged_public_repair_evidence'] == 2
