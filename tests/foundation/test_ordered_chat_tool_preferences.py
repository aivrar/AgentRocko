"""The complete tool inventory must not scramble saved chat planning priorities."""
from dataclasses import replace
from types import SimpleNamespace
import hashlib
import json

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_chat_tool_preferences import compose
from .test_compact_tool_discovery import catalog
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _large_visible_registry


PROMPT = ('Build the saved-call concurrency report described in this workspace so I can '
          'distinguish elapsed time, busy time and overlapping model calls. Use local Qwen '
          'for implementation, run the supplied checks and get independent Grok review. '
          'Preserve the tests and README, and give me an accurate completion report.')
PLANNING = ('application.workspaces.files', 'application.workspaces.file',
            'application.models.fleet', 'application.orchestrators.create',
            'application.orchestrators.read', 'application.orchestrators.create_workflow',
            'application.orchestrators.run_workflow')
OLD_PLANNING = ('application.orchestrators.create', 'application.orchestrators.create_workflow',
                'application.orchestrators.run_workflow', 'application.orchestrators.read',
                'application.models.fleet', 'application.workspaces.file')


def setup(tmp_path, *, preferences=PLANNING, context=131072, phase='chat', registry=None, prompt=PROMPT, policy=None):
    env = _environment(tmp_path)
    policy = default_harness_routing_policy() if policy is None else policy
    env = replace(env, binding=policy.bind(
        phase, env.binding.route, core_system_prompt='Core'))
    provider = _ScriptedProvider(env.binding.route, [('Ready.', ())])
    provider.context_tokens = context
    if registry is None:
        registry = catalog(tool_discovery_version_for_binding(env.binding))
    runner = compose(env, provider, registry, lambda: preferences).runner
    request = ModelRequest('ordered-chat', (ModelMessage('user', prompt),), max_output_tokens=4096, stream=False)
    return runner, provider, request


def test_full_catalog_offers_workspace_bootstrap_without_discovery(tmp_path):
    runner, provider, request = setup(tmp_path)
    runner.run(request)
    visible = {t.name for t in provider.requests[0].tools}
    assert {t.replace('.', '_') for t in PLANNING[:5]} <= visible
    assert runner.last_tool_visibility['optional_schema_target_bytes'] == 32768
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert marker.payload['ordered_tool_preferences'] == 1
    assert len(provider.requests) == 1


@pytest.mark.parametrize('context', [8192, 16384])
def test_small_chat_remains_bounded_without_forcing_planning_bundle(tmp_path, context):
    runner, provider, request = setup(tmp_path, context=context)
    runner.run(request)
    sent = provider.requests[0]
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context
    assert len(sent.tools) <= runner._context_tool_limit(context)
    assert runner.last_tool_visibility['optional_schema_target_bytes'] <= 24576
    assert len(provider.requests) == 1


def test_explicit_steering_overrides_unrelated_chat_preferences(tmp_path):
    runner, provider, request = setup(tmp_path, context=8192, registry=_large_visible_registry(),
        preferences=tuple(f'fixture.tool_{i:03d}' for i in range(20, 32)), prompt='Use fixture.tool_009.')
    runner.run(request)
    assert 'fixture_tool_009' in {t.name for t in provider.requests[0].tools}


def test_older_chat_policy_keeps_exact_catalog_and_completed_replay(tmp_path, monkeypatch):
    # This fingerprint belongs to discovery 67, not the evolving current catalog.
    runner, provider, request = setup(tmp_path, preferences=OLD_PLANNING, registry=catalog(67))
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('ordered_tool_preferences', None)
            kwargs['payload'].pop('context_sized_tool_preferences', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    runner.run(request)
    # Same pre-change selector, definitions and recorded preference snapshot.
    old, _, _ = runner._turn_catalog(request, request.messages, set(), context_version=32,
        preferred_tool_ids=OLD_PLANNING, recent_schema_page_bytes=32768, schema_lookup_choices=True)
    digest = hashlib.sha256(json.dumps([d.as_dict() for d in old], ensure_ascii=False,
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    # Source191: re-captured 2026-11-04 from the installed code; the earlier capture no longer matched before the takeover.
    assert digest == '95015bd9b3e89c861da710c9bec8821713bf7e6c01d61f2a0f7442535ee8e75f'
    assert 'application_orchestrators_create' not in {t.name for t in provider.requests[0].tools}
    monkeypatch.setattr(runner, 'recent_tool_ids', lambda: pytest.fail('must use saved preferences'))
    assert runner.run(request).replayed
    assert len(provider.requests) == 1


@pytest.mark.parametrize('bad', [True, 2])
def test_saved_order_marker_is_strict(tmp_path, bad):
    runner, _, request = setup(tmp_path)
    runner.run(request)
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    altered = SimpleNamespace(event_type=marker.event_type,
        payload={**marker.payload, 'ordered_tool_preferences': bad})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='ordered'):
        runner._context_policy_version([altered], marker.payload['base_request_sha256'])


def test_worker_preferences_keep_existing_ranking_policy(tmp_path):
    runner, provider, request = setup(tmp_path, phase='operation.repository-tool.worker',
        preferences=('fixture.tool_047',), registry=_large_visible_registry())
    runner.run(request)
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert 'ordered_tool_preferences' not in marker.payload
    assert 'fixture_tool_047' in {t.name for t in provider.requests[0].tools}
