"""Only omit discovery when the exact provider page contains every other tool."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, POLICY_EVENT
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_workflow_public_source_evidence import research, permissions
from .test_leading_tool_schema_page import setup


@pytest.mark.parametrize('legacy', [False, True])
def test_real_research_request_keeps_exact_reader_and_replays_saved_policy(tmp_path, monkeypatch, legacy):
    scenario, browser, calls = research(tmp_path, monkeypatch)
    append = MediatedModelToolTurnRunner._append
    def historical(self, *args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('public_research_complete_tools', None)
            kwargs['payload'].pop('promoted_schema_ceiling', None)
            kwargs['payload']['context_version'] = 33  # Historical selector too.
        return append(self, *args, **kwargs)
    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", 33)
            patch.setattr(MediatedModelToolTurnRunner, '_append', historical)
        result = scenario.run()
    assert result['status'] == 'accepted', result
    assert len(calls) == 2 and len(browser.urls) == 1
    for request in calls:
        names = {tool.name for tool in request.tools}
        assert 'web_read_page' in names
        assert ('tool_catalog_page' in names) is legacy
        assert ('tool_schema' in names) is legacy
        reader = next(tool for tool in request.tools if tool.name == 'web_read_page')
        assert reader.parameters['properties']['url']['type'] == 'string'
    assert scenario.run()['status'] == 'accepted' and len(calls) == 2
    permissions._clear(scenario.broker)


def test_partial_catalog_keeps_discovery_and_exact_selected_tools(tmp_path):
    runner, provider, request = setup(tmp_path, context=8192)
    request = replace(request, max_output_tokens=512,
        messages=(ModelMessage('system', 'x' * 15000), ModelMessage('user', 'Inspect history.')))
    args = dict(context_version=29, schema_lookup_choices=True)
    before = runner._turn_catalog(request, request.messages, set(), **args)
    after = runner._turn_catalog(request, request.messages, set(), complete_research_tools=True, **args)
    assert before[2]['hidden_tool_ids'] and before == after
    assert 'tool_schema' in {t.name for t in after[0]}


def test_unadvertised_discovery_call_does_not_execute_or_expand_authority(tmp_path, monkeypatch):
    scenario, browser, calls = research(tmp_path, monkeypatch)
    original = scenario.worker.execute
    def execute(request, **kwargs):
        result = original(request, **kwargs)
        return replace(result, content='', finish_reason='tool_calls', tool_calls=(
            ModelToolCall('not-offered', 'tool_schema', {'tool_id': 'web.read_page'}),))
    scenario.worker.execute = execute
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert len(calls) == 1 and not browser.urls and not scenario.reviewer.payloads
    permissions._clear(scenario.broker)


def test_interrupted_markerless_research_keeps_discovery_when_resumed(tmp_path, monkeypatch):
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_research_final_answer import research_fixture, request
    from .test_mediated_tool_execution import _turn_runner
    env, provider, _, _ = research_fixture(tmp_path, [('No source was read.', ())])
    registry = default_mediated_tool_registry(include_model_discovery=True)
    runner, _ = _turn_runner(env, provider, registry)
    append = runner._append
    def historical(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('public_research_complete_tools', None)
            kwargs['payload'].pop('promoted_schema_ceiling', None)
            kwargs['payload']['context_version'] = 33  # Historical selector too.
            kwargs['payload']['read_tool_definition_sha256'] = runner._context_read_definitions[33].definition_sha256
            kwargs['payload']['fresh_result_reply_budget'] = 6  # The value version 33 saved.
        return append(*args, **kwargs)
    def interrupted(*args, **kwargs):
        raise RuntimeError('interrupted before first provider call')
    with monkeypatch.context() as patch:
        patch.setattr(runner, '_append', historical)
        patch.setattr(runner, '_load_task_budget', interrupted)
        with pytest.raises(RuntimeError, match='interrupted before'):
            runner.run(request())
    assert not provider.requests
    resumed, _ = _turn_runner(env, provider, registry)
    resumed.run(request())
    assert {'tool_catalog_page', 'tool_schema'} <= {d.name for d in provider.requests[0].tools}
    assert resumed.run(request()).replayed and len(provider.requests) == 1
