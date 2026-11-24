"""One useful workspace schema must not expand the whole optional tool page."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from . import test_task_workspace_authorization as tasks
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from .test_workspace_task_tool_visibility import manifest


REQUIRED = ('application.workspaces.file', 'application.workspaces.replace_text',
            'application.workspaces.run_tests')
PREFERRED = (*REQUIRED[:2], 'application.workspaces.files')


def setup(tmp_path, monkeypatch):
    env = tasks.setup_task(tmp_path, monkeypatch)
    registry, binding, _ = manifest(env)
    probe = _environment(tmp_path/'probe')
    binding = replace(binding, route=probe.binding.route)
    provider = _ScriptedProvider(binding.route, [])
    provider.context_tokens = 16384
    runner, _ = _turn_runner(replace(probe, binding=binding), provider, registry)
    runner.required_tool_ids = REQUIRED
    runner.recent_tool_ids = lambda: PREFERRED
    request = ModelRequest('optional-page', (ModelMessage('user',
        'Read current files and baseline, implement in this copy, run the approved tests.'),),
        max_output_tokens=3072)
    messages = (*request.messages, ModelMessage('assistant', '', tool_calls=(
        ModelToolCall('listing', 'application_workspaces_files', {'experiment_id':'copy'}),
        ModelToolCall('baseline', 'application_workspaces_baseline_file',
                      {'experiment_id':'copy', 'path':'pyproject.toml'}))),
        ModelMessage('tool', '{"files":[]}', tool_call_id='listing'),
        ModelMessage('tool', '{"content":"original"}', tool_call_id='baseline'))
    return runner, provider, request, messages


def page(runner, request, messages, version, promoted=(), **kwargs):
    return runner._turn_catalog(request, messages, set(promoted), context_version=34,
        preferred_tool_ids=PREFERRED, fit_leading_tool_schema=version,
        schema_lookup_choices=True, **kwargs)


def test_used_reads_keep_one_complete_optional_schema_without_bulk_expansion(tmp_path, monkeypatch):
    runner, provider, request, messages = setup(tmp_path, monkeypatch)
    old, _, before = page(runner, request, messages, 2)
    current, _, after = page(runner, request, messages, 3)
    mandatory = {*REQUIRED, 'application.workspaces.files', 'application.workspaces.baseline_file',
                 'tool.catalog_page', 'tool.schema'}
    visible = set(after['advertised_tool_ids'])
    assert mandatory <= visible and len(visible - mandatory) == 1
    assert len(current) < len(old) and after['schema_bytes'] < before['schema_bytes']
    old_definitions = {tool.name: tool for tool in old}
    assert all(tool == old_definitions[tool.name] for tool in current)
    schema = next(tool for tool in current if tool.name == 'tool_schema')
    # Omission from this page does not remove discovery or authorize an effect.
    assert set(schema.parameters['properties']['tool_id']['enum']) == set(after['advertised_tool_ids'] + after['hidden_tool_ids'])
    assert not provider.requests


@pytest.mark.parametrize('padding', [0, 22000])
def test_discovered_tool_and_required_tools_survive_with_real_context_bound(tmp_path, monkeypatch, padding):
    runner, provider, request, messages = setup(tmp_path, monkeypatch)
    if padding:
        messages = (ModelMessage('system', 'x'*padding), *messages)
    selected, _, visibility = page(runner, request, messages, 3,
        promoted=('application.workspaces.write_file',), context_read=True)
    assert {*REQUIRED, 'application.workspaces.write_file', 'context.read_tool_result'} <= set(visibility['advertised_tool_ids'])
    raw = encode_http_model_request(provider.route, replace(request, messages=messages, tools=selected))
    assert estimate_http_context_tokens(raw, request.max_output_tokens) <= provider.context_tokens
    assert request.max_output_tokens == 3072 and not provider.requests


def test_new_workspace_policy_saves_scope_and_legacy_policy_keeps_exact_selection(tmp_path, monkeypatch):
    runner, provider, request, messages = setup(tmp_path, monkeypatch)
    original_append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload']['fit_leading_tool_schema'] = 2
        return original_append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    runner._initialize_context_policy('old-workspace', 'a'*64)
    old_events = runner._events('old-workspace')
    expected = page(runner, request, messages, 2)
    monkeypatch.setattr(runner, '_append', original_append)
    runner._initialize_context_policy('new-workspace', 'b'*64)
    new_events = runner._events('new-workspace')
    assert new_events[0].payload['fit_leading_tool_schema'] == 3
    runner._initialize_context_policy('old-workspace', 'a'*64)
    assert runner._events('old-workspace') == old_events
    assert page(runner, request, messages, old_events[0].payload['fit_leading_tool_schema']) == expected
    assert runner._context_policy_version(new_events, 'b'*64) == new_events[0].payload['context_version']
    # A saved marker cannot silently opt another role into workspace behavior.
    runner.routing_binding = replace(runner.routing_binding, phase='operation.repository-tool.reviewer')
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='invalid saved .*policy'):
        runner._context_policy_version(new_events, 'b'*64)
    assert not provider.requests
