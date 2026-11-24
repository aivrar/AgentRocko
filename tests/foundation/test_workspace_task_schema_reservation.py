"""Canonical edit prerequisites survive real constrained workflow turns."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko import mediated_harness_composition as composition
from agent_rocko import orchestrator_fabric as fabric_module
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import workspace_task_tool_prerequisites
from . import test_task_workspace_authorization as tasks
from .test_workspace_task_tool_visibility import manifest

PAIR = ('application.workspaces.file', 'application.workspaces.replace_text')


def runner_for(env, *, required=PAIR):
    registry, binding, _ids = manifest(env, version='2.77.0')
    # Use the existing mediated execution environment for a real broker/registry;
    # the task manifest above remains authoritative for tool scope and schemas.
    from .test_mediated_tool_execution import _environment, _ScriptedProvider
    probe = _environment(env.root.parent/'schema-probe')
    binding = replace(binding, route=probe.binding.route)
    provider = _ScriptedProvider(binding.route, [])
    provider.context_tokens = 16384
    from agent_rocko.mediated_model_tools import MediatedModelToolWorkload
    value = composition.compose_mediated_harness_operation(provider, probe.graph, probe.broker, binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, probe.lease_id, probe.fencing_token),
        workspace_root=probe.root, registry=registry, required_tool_ids=required,
        recent_tool_ids=lambda: PAIR)
    return value.runner, provider


def test_read_and_replace_stay_available_beside_archive_at_actual_16k_limit(tmp_path, monkeypatch):
    env = tasks.setup_task(tmp_path, monkeypatch, options={**tasks.OPTIONS, 'commands':[], 'max_runs':0})
    runner, provider = runner_for(env)
    base = ModelRequest('pressure', (ModelMessage('system', 'Exact task '+ 'x'*11000),
        ModelMessage('user', 'Read this source and make the authorized localized edit.')), max_output_tokens=6500)
    messages = [*base.messages, ModelMessage('assistant', '', tool_calls=(
        ModelToolCall('read-1','application_workspaces_file', {'experiment_id':'copy', 'path':'game.js'}),)),
        ModelMessage('tool', json.dumps({'content':'source evidence '+ 'y'*15000}), tool_call_id='read-1')]
    adjusted = runner._fresh_result_request(base, messages, set(), context_version=20, host_note=None)
    tools, _bindings, visibility = runner._turn_catalog(adjusted, messages, set(), context_read=True,
        context_version=20, preferred_tool_ids=PAIR)
    assert set(PAIR).issubset(visibility['advertised_tool_ids'])
    assert 'context.read_tool_result' in visibility['advertised_tool_ids']
    assert adjusted.max_output_tokens >= 2048 and adjusted.max_output_tokens < 6500
    sent = replace(adjusted, messages=tuple(messages), tools=tools)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 16384
    # A saved older context remains on its original optional-tool selection.
    old_adjusted = runner._fresh_result_request(base, messages, set(), context_version=19, host_note=None)
    _tools, _bindings, old = runner._turn_catalog(old_adjusted, messages, set(), context_read=True,
        context_version=19, preferred_tool_ids=PAIR)
    assert PAIR[1] not in old['advertised_tool_ids']


def test_ungranted_reviewer_test_only_and_older_task_do_not_reserve_edit_tools(tmp_path, monkeypatch):
    env = tasks.setup_task(tmp_path, monkeypatch)
    task = {'options':tasks.OPTIONS}
    for kwargs in ({'workspace_task':None, 'discovery_version':57, 'visible_tool_ids':PAIR},
                   {'workspace_task':task, 'discovery_version':56, 'visible_tool_ids':PAIR},
                   {'workspace_task':task, 'discovery_version':57, 'visible_tool_ids':(PAIR[0],)}):
        assert workspace_task_tool_prerequisites(**kwargs) == ()
    _, _, ids = manifest(env, version='2.77.0', role='reviewer')
    assert workspace_task_tool_prerequisites(task, discovery_version=57, visible_tool_ids=ids) == ()
    assert workspace_task_tool_prerequisites(task, discovery_version=57, visible_tool_ids=PAIR) == PAIR


def test_impossible_required_schema_capacity_fails_before_provider_execution(tmp_path, monkeypatch):
    env = tasks.setup_task(tmp_path, monkeypatch)
    runner, provider = runner_for(env)
    request = ModelRequest('impossible', (ModelMessage('user', 'x'*45000),), max_output_tokens=2048)
    with pytest.raises(ModelProviderError, match='context'):
        runner._turn_catalog(request, request.messages, set(), context_version=20)
    assert not provider.requests


def test_saved_required_tools_are_exact_and_older_policy_does_not_enroll(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", 20)
    env = tasks.setup_task(tmp_path, monkeypatch)
    runner, _provider = runner_for(env)
    base_hash = 'a'*64
    assert runner._initialize_context_policy('saved-tools', base_hash) == 20
    events = runner._events('saved-tools')
    assert events[0].event_type == POLICY_EVENT and events[0].payload['required_tool_ids'] == list(PAIR)
    assert runner._context_policy_version(events, base_hash) == 20
    runner.required_tool_ids = ()
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='policy differs'):
        runner._context_policy_version(events, base_hash)
    payload = {k:v for k,v in dict(events[0].payload, context_version=19).items()
               if k != 'required_tool_ids'}
    runner._append('older-tools', suffix='context-policy', event_type=POLICY_EVENT, payload=payload)
    assert runner._context_policy_version(runner._events('older-tools'), base_hash) == 19


def test_normal_workflow_passes_prerequisites_through_real_composition_and_keeps_effect_checks(tmp_path, monkeypatch):
    captured = []
    original = composition.compose_mediated_harness_operation
    def compose(*args, **kwargs):
        result = original(*args, **kwargs)
        captured.append(result.runner)
        return result
    monkeypatch.setattr(fabric_module, 'compose_mediated_harness_operation', compose)
    env = tasks.setup_task(tmp_path, monkeypatch)
    assert tasks.run(env)['status'] == 'accepted'
    worker, reviewer = captured
    assert worker.required_tool_ids == (*PAIR, 'application.workspaces.run_tests') and reviewer.required_tool_ids == ()
    assert (env.root/'pyproject.toml').read_text() == tasks.CONTENT
    assert len(env.native.calls) == 1 and len(env.auth._records(env.owner,'task')) == 3
    assert all(estimate_http_context_tokens(encode_http_model_request(env.worker.route, request),
        request.max_output_tokens) <= worker.context_tokens for request in env.worker.requests)
    assert len(env.reviewer.requests) == 4
    assert hashlib.sha256((env.fabric.source_root/'pyproject.toml').read_bytes()).hexdigest() != hashlib.sha256(tasks.CONTENT.encode()).hexdigest()
