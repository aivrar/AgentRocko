"""Owner execution guidance must not displace exact recalled pages or old wire requests."""
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT, read_artifact, validate_projection
from agent_rocko.mediated_tool_execution import MediatedToolRegistry
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_context_page_allocation import _setup
from .test_mediated_tool_execution import _turn_runner


@pytest.mark.parametrize('version,owner', [(26, True), (27, True), (27, False)])
def test_owner_cue_and_exact_pages_share_next_request_budget(tmp_path, monkeypatch, version, owner):
    env, provider, registry, runner, request, effects, reads = _setup(
        tmp_path, monkeypatch=monkeypatch, version=version)
    if owner:
        binding = default_harness_routing_policy().bind('chat', env.binding.route, core_system_prompt='Core')
        env = replace(env, binding=binding)
        entry = registry.resolve('fixture.operation', '1.0.0')
        registry = MediatedToolRegistry()
        # This isolated fixture is a role-neutral read, not a production grant.
        registry.register(replace(entry.definition, required_authorities=('tool.invoke',),
                                  required_skill_ids=(),
                                  argument_schema=entry.definition.as_dict()['argument_schema']), entry.handler)
        registry.seal()
        runner, _ = _turn_runner(env, provider, registry)
    runner.recent_tool_ids = lambda: ()
    outcome = runner.run(request)
    final = provider.requests[-1]
    # Current feedback appends a host-status user message after the source and
    # results. Historical context-page versions do not imply old feedback.
    first_note = provider.requests[0].messages[-1]
    assert first_note.role == 'user' and first_note.content.startswith('Host execution limits: ')
    assert ('An execution request that also asks for a task list' in first_note.content) is (owner and version >= 27)
    assert final.messages[-1].role == 'user'
    assert 'Recent tools are optional discovery preferences' in final.messages[-1].content
    pages = {message.tool_call_id: json.loads(message.content)['result']
             for message in final.messages if message.role == 'tool' and message.tool_call_id.startswith('read-')}
    checkpoint = next(event for event in runner._events(request.request_id)
                      if event.event_type == ROLLOVER_EVENT)
    ref, _ = validate_projection(env.artifact_store, checkpoint.payload, version=version)[1]
    exact = json.loads(read_artifact(env.artifact_store, ref, version=version))['content']
    assert set(pages) == {call.call_id for call in reads}
    for call in reads:
        page = pages[call.call_id]
        end = page['offset'] + len(page['text'])
        assert page['text'] == exact[page['offset']:end]
        assert 0 < len(page['text']) <= call.arguments['limit']
        assert page['next_offset'] == end and not page['complete']
    assert all(estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
               sent.max_output_tokens) <= provider.context_tokens for sent in provider.requests)
    assert effects == [1] and outcome.tool_call_count == 5
    assert runner.run(request).replayed and len(provider.requests) == 3
