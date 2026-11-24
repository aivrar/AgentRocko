"""Planning preferences use spare declared capacity without flooding other tools."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate, mediated_tool_schema_reservation_bytes
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_ordered_chat_tool_preferences import PLANNING, setup


def test_large_chat_offers_complete_current_planning_set(tmp_path):
    runner, provider, request = setup(tmp_path)
    runner.run(request)
    assert {x.replace('.', '_') for x in PLANNING} <= {t.name for t in provider.requests[0].tools}
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert marker.payload['context_sized_tool_preferences'] == 1
    assert runner.last_tool_visibility['optional_schema_target_bytes'] == 32768
    assert runner.last_tool_visibility['preferred_schema_target_bytes'] <= mediated_tool_schema_reservation_bytes(
        provider, max_output_tokens=request.max_output_tokens)


def test_workflow_schema_does_not_hide_remaining_planning_tools(tmp_path):
    runner, provider, request = setup(tmp_path)
    provider.responses = [('', (ModelToolCall('lookup', 'tool_schema',
                           {'tool_id': 'application.orchestrators.create_workflow'}),)), ('Ready.', ()),
                          ('Ready.', ())]  # Source337a triage: Source313a asks once more after a turn that only looked things up.
    runner.run(request)
    assert len(provider.requests) == 3
    assert {x.replace('.', '_') for x in PLANNING} <= {t.name for t in provider.requests[1].tools}


@pytest.mark.parametrize('context', [8192, 16384, 65536])
def test_small_and_medium_context_selection_does_not_grow(tmp_path, context):
    runner, provider, request = setup(tmp_path, context=context)
    args=dict(context_version=32, preferred_tool_ids=PLANNING, ordered_tool_preferences=True,
              recent_schema_page_bytes=32768, schema_lookup_choices=True)
    before, _, _ = runner._turn_catalog(request, request.messages, set(), **args)
    after, _, _ = runner._turn_catalog(request, request.messages, set(),
                                      context_sized_tool_preferences=True, **args)
    assert [d.as_dict() for d in before] == [d.as_dict() for d in after]
    sent=replace(request, tools=after)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context


@pytest.mark.parametrize(('chars_per_message', 'reply'), [(180000, 4096), (140000, 32768)])
def test_crowded_large_context_keeps_real_reply_and_http_bounds(tmp_path, chars_per_message, reply):
    runner, provider, request = setup(tmp_path)
    request=replace(request, messages=(ModelMessage('user', 'x' * chars_per_message),
                                      ModelMessage('assistant', 'y' * chars_per_message)),
                    max_output_tokens=reply)
    definitions, _, visibility = runner._turn_catalog(request, request.messages, set(), context_version=32,
        preferred_tool_ids=PLANNING, ordered_tool_preferences=True, context_sized_tool_preferences=True,
        recent_schema_page_bytes=32768, schema_lookup_choices=True)
    sent=replace(request, tools=definitions)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 131072
    assert visibility['preferred_schema_target_bytes'] <= visibility['schema_budget_bytes']
    assert len(definitions) <= runner._context_tool_limit(131072)
    assert sent.max_output_tokens == reply
    assert not {x.replace('.', '_') for x in PLANNING} <= {d.name for d in definitions}


def test_only_current_preferred_tools_can_use_larger_target(tmp_path):
    runner, provider, request = setup(tmp_path)
    args=dict(context_version=32, preferred_tool_ids=PLANNING, ordered_tool_preferences=True,
              recent_schema_page_bytes=32768, schema_lookup_choices=True)
    old, _, _=runner._turn_catalog(request, request.messages, set(), **args)
    new, _, _=runner._turn_catalog(request, request.messages, set(), context_sized_tool_preferences=True, **args)
    added={d.name for d in new}-{d.name for d in old}
    assert added and added <= {x.replace('.', '_') for x in PLANNING}


@pytest.mark.parametrize('bad', [True, 2])
def test_saved_context_sized_flag_is_strict(tmp_path, bad):
    runner, _, request=setup(tmp_path)
    runner.run(request)
    marker=next(e for e in runner._events(request.request_id) if e.event_type==POLICY_EVENT)
    altered=SimpleNamespace(event_type=marker.event_type,
        payload={**marker.payload,'context_sized_tool_preferences':bad})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='context-sized'):
        runner._context_policy_version([altered], marker.payload['base_request_sha256'])


def test_non_chat_cannot_acquire_context_sized_flag(tmp_path):
    runner, _, request=setup(tmp_path, phase='operation.repository-tool.reviewer')
    runner.run(request)
    marker=next(e for e in runner._events(request.request_id) if e.event_type==POLICY_EVENT)
    assert 'context_sized_tool_preferences' not in marker.payload
    altered=SimpleNamespace(event_type=marker.event_type,
        payload={**marker.payload,'context_sized_tool_preferences':1})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='context-sized'):
        runner._context_policy_version([altered], marker.payload['base_request_sha256'])
