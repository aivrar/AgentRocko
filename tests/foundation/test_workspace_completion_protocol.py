"""An edit worker's unexecuted call template is not its completion report."""
from dataclasses import replace
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import CORE_SYSTEM_PROMPT, _environment, _ScriptedProvider, _turn_runner

TOOL = 'application_workspaces_run_tests'
MARKUP = '<tool_call><function=application_workspaces_run_tests><parameter=runtime>python</parameter></function></tool_call>'
RECALL = '<tool_call><function=context_read_tool_result><parameter=result>16</parameter></function></tool_call>'


def scenario(tmp_path, responses):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        'operation.workspace-edit.worker', env.binding.route, core_system_prompt=CORE_SYSTEM_PROMPT))
    calls = []
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id='application.workspaces.run_tests', version='1.0.0', description='In-process receipt fixture, no command execution.',
        category='fixture', effect='read_only', required_authorities=('tool.invoke',), required_skill_ids=(),
        approval_required=False, max_result_bytes=4096,
        argument_schema={'type':'object','properties':{},'required':[],'additionalProperties':False}),
        lambda _ctx, args: calls.append(args) or {'run_id':'saved-check','returncode':0})
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, responses)
    request = ModelRequest('workspace-completion', (ModelMessage('user','Finish the approved edit and report the actual check.'),), max_output_tokens=512)
    return env, provider, registry, calls, request


@pytest.mark.parametrize('content', [MARKUP, RECALL])
@pytest.mark.parametrize('max_turns', [1, 3])
def test_unexecuted_workspace_or_archive_call_is_refused_without_retry(tmp_path, content, max_turns):
    env, provider, registry, calls, request = scenario(tmp_path, [(content, ())])
    previous = None
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, registry, max_turns=max_turns)
        with pytest.raises(ModelProviderError) as error:
            runner.run(request)
        assert error.value.code == 'invalid_tool_protocol'
        assert 'not a completion report' in str(error.value)
        events = runner._events(request.request_id)
        assert not any(e.event_type == 'mediated_model_turn.completed' for e in events)
        observed = next(e for e in events if e.event_type == 'mediated_model_turn.model_observed')
        saved = json.loads(env.artifact_store.read(ImmutableHarnessArtifact(**dict(observed.payload['result_artifact']))))
        assert saved['content'] == content and saved['tool_calls'] == []
        if previous is not None:
            assert events == previous
        previous = events
    assert len(provider.requests) == 1 and not calls
    assert env.broker.snapshot()['active_activity_count'] == 0


def test_completed_check_is_preserved_and_never_rerun_for_bad_completion(tmp_path):
    env, provider, registry, calls, request = scenario(tmp_path, [
        ('', (ModelToolCall('real-check', TOOL, {}),)), (MARKUP, ()),
    ])
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, registry, max_turns=2)
        with pytest.raises(ModelProviderError) as error:
            runner.run(request)
        assert error.value.code == 'invalid_tool_protocol'
    assert calls == [{}] and len(provider.requests) == 2
    events = env.graph.snapshot_with_events()[1]
    assert len([e for e in events if e.event_type == 'mediated_tool.succeeded']) == 1


def test_old_saved_workspace_output_keeps_its_original_result(tmp_path):
    env, provider, registry, calls, request = scenario(tmp_path, [(MARKUP, ())])
    runner, _ = _turn_runner(env, provider, registry, max_turns=1)
    append = runner._append
    def legacy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('workspace_edit_final_format', None)
        return append(*args, **kwargs)
    runner._append = legacy
    first = runner.run(request)
    assert first.final_result.content == MARKUP
    restarted, _ = _turn_runner(env, provider, registry, max_turns=1)
    assert restarted.run(request).final_result == first.final_result
    assert not calls and len(provider.requests) == 1


@pytest.mark.parametrize('content', [
    'The edit is complete; saved check passed.',
    'I cannot finish within the allowed tools. The existing file is unchanged.',
    'Example from the file:\n```xml\n'+MARKUP+'\n```',
    MARKUP+'\nThis is a quoted example, not an action.',
])
def test_useful_reports_limitations_and_quoted_examples_remain_valid(tmp_path, content):
    env, provider, registry, calls, request = scenario(tmp_path, [(content, ())])
    runner, _ = _turn_runner(env, provider, registry, max_turns=1)
    assert runner.run(request).final_result.content == content
    assert not calls
