"""A closed research turn cannot finish with only an unexecuted call template."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.research_final_answer import is_textual_tool_call
from .test_mediated_tool_execution import CORE_SYSTEM_PROMPT, _environment, _ScriptedProvider, _turn_runner


MARKUP = '<tool_call>\n<function=web_search>\n<parameter=query>\ncopy.replace Python 3.13 official documentation\n</parameter>\n</function>\n</tool_call>'
JSON_CALL = '<tool_call>{"name":"web_search","arguments":{"query":"reference"}}</tool_call>'


def research_fixture(tmp_path, responses, *, phase='operation.public-research.worker'):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        phase, env.binding.route, core_system_prompt=CORE_SYSTEM_PROMPT))
    calls = []
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id='web.search', version='1.0.0', description='In-process saved-source fixture; no network.',
        category='fixture', effect='read_only', required_authorities=('tool.invoke',),
        required_skill_ids=(), approval_required=False, max_result_bytes=4096,
        argument_schema={'type':'object', 'properties':{'query':{'type':'string'}},
                         'required':['query'], 'additionalProperties':False}),
        lambda _ctx, args: calls.append(args) or {'saved_source':'No network in this fixture.'})
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, responses)
    return env, provider, registry, calls


def request(**kwargs):
    return ModelRequest('research-final-answer', (ModelMessage('user', 'Give a sourced answer or report the limitation.'),),
                        max_output_tokens=512, stream=False, **kwargs)


def test_saved_r3_nonanswer_is_rejected_without_extra_turn_and_keeps_raw_receipt(tmp_path):
    assert hashlib.sha256(MARKUP.encode()).hexdigest() == '21f99fdf01149c3955c236d9a93eec88c35efead2c068bf57699fa2d73ce088d'
    env, provider, registry, calls = research_fixture(tmp_path, [(MARKUP, ())])
    saved = None
    for _ in range(2):
        runner, _executor = _turn_runner(env, provider, registry, max_turns=1)
        with pytest.raises(ModelProviderError, match='not a sourced answer') as error:
            runner.run(request())
        assert error.value.code == 'invalid_tool_protocol'
        events = runner._events(request().request_id)
        assert not any(event.event_type == 'mediated_model_turn.completed' for event in events)
        observed = [event for event in events if event.event_type == 'mediated_model_turn.model_observed']
        assert len(observed) == 1
        result = json.loads(env.artifact_store.read(ImmutableHarnessArtifact(**dict(observed[0].payload['result_artifact']))))
        assert result['content'] == MARKUP and result['finish_reason'] == 'stop' and result['tool_calls'] == []
        if saved is not None:
            assert events == saved
        saved = events
    assert len(provider.requests) == 1 and provider.requests[0].tools == () and not calls
    assert env.broker.snapshot()['active_activity_count'] == 0


def test_prior_real_call_is_not_executed_again_when_final_markup_fails(tmp_path):
    env, provider, registry, calls = research_fixture(tmp_path, [
        ('', (ModelToolCall('actual-search', 'web_search', {'query':'reference'}),)),
        (JSON_CALL, ()),
    ])
    for _ in range(2):
        runner, _executor = _turn_runner(env, provider, registry, max_turns=2)
        with pytest.raises(ModelProviderError) as error:
            runner.run(request())
        assert error.value.code == 'invalid_tool_protocol'
    assert len(provider.requests) == 2 and calls == [{'query':'reference'}]


def test_legacy_completed_result_without_marker_replays_unchanged(tmp_path, monkeypatch):
    env, provider, registry, _calls = research_fixture(tmp_path, [(MARKUP, ())])
    legacy, _executor = _turn_runner(env, provider, registry, max_turns=1)
    append = legacy._append

    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'] = {k:v for k,v in kwargs['payload'].items() if k != 'public_research_final_format'}
        return append(*args, **kwargs)

    monkeypatch.setattr(legacy, '_append', old_policy)
    result = legacy.run(request())
    assert result.final_result.content == MARKUP
    events = legacy._events(request().request_id)
    replay, _executor = _turn_runner(env, provider, registry, max_turns=1)
    replayed = replay.run(request())
    assert replayed.replayed and replayed.final_result == result.final_result
    assert replay._events(request().request_id) == events and len(provider.requests) == 1


@pytest.mark.parametrize('content', [
    'I could not obtain a source within the remaining allowance.',
    'Quoted example requested in the question:\n' + MARKUP,
    '```xml\n' + MARKUP + '\n```',
    '> ' + MARKUP.replace('\n', '\n> '),
    json.dumps({'example': MARKUP}),
    '<tool_call><function=unknown_external_example></function></tool_call>',
    MARKUP + '\nThis is syntax quoted from the source, not an executed action.',
])
def test_explanation_quotation_and_noncall_formats_stay_valid(tmp_path, content):
    env, provider, registry, calls = research_fixture(tmp_path, [(content, ())])
    runner, _executor = _turn_runner(env, provider, registry, max_turns=1)
    assert runner.run(request()).final_result.content == content and not calls


def test_other_phase_can_return_requested_raw_syntax(tmp_path):
    env, provider, registry, _calls = research_fixture(tmp_path, [(MARKUP, ())], phase='operation.repository-tool.worker')
    runner, _executor = _turn_runner(env, provider, registry, max_turns=1)
    assert runner.run(replace(request(), messages=(ModelMessage('user', 'Return the literal tool-call syntax for documentation.'),))).final_result.content == MARKUP
    assert 'public_research_final_format' not in next(e.payload for e in runner._events(request().request_id)
                                                    if e.event_type == 'mediated_model_turn.context_policy')


def test_version_one_open_tool_result_replays_unchanged(tmp_path, monkeypatch):
    env, provider, registry, calls = research_fixture(tmp_path, [(MARKUP, ())])
    runner, _executor = _turn_runner(env, provider, registry, max_turns=2)
    append = runner._append

    def old_policy(*args, **kwargs):
        if kwargs['event_type'] == 'mediated_model_turn.context_policy':
            kwargs['payload'] = {**kwargs['payload'], 'public_research_final_format': 1}
        return append(*args, **kwargs)

    monkeypatch.setattr(runner, '_append', old_policy)
    result = runner.run(request())
    assert result.final_result.content == MARKUP
    assert provider.requests[0].tools and not calls
    events = runner._events(request().request_id)
    replay, _ = _turn_runner(env, provider, registry, max_turns=2)
    assert replay.run(request()).final_result == result.final_result
    assert replay._events(request().request_id) == events and len(provider.requests) == 1


def test_fresh_open_tool_nonanswer_is_rejected_without_execution_or_retry(tmp_path):
    env, provider, registry, calls = research_fixture(tmp_path, [(MARKUP, ())])
    for _ in range(2):
        runner, _ = _turn_runner(env, provider, registry, max_turns=2)
        with pytest.raises(ModelProviderError, match='not a sourced answer') as error:
            runner.run(request())
        assert error.value.code == 'invalid_tool_protocol'
    assert len(provider.requests) == 1 and provider.requests[0].tools and not calls
    events = runner._events(request().request_id)
    assert not any(e.event_type == 'mediated_model_turn.completed' for e in events)
    observed = [e for e in events if e.event_type == 'mediated_model_turn.model_observed']
    assert len(observed) == 1
    saved = json.loads(env.artifact_store.read(ImmutableHarnessArtifact(**dict(observed[0].payload['result_artifact']))))
    assert saved['content'] == MARKUP and saved['tool_calls'] == []


def test_template_detector_requires_entire_closed_known_call():
    names = {'web_search'}
    assert is_textual_tool_call(MARKUP, names)
    assert is_textual_tool_call(MARKUP + '\n' + JSON_CALL, names)
    assert not is_textual_tool_call(MARKUP[:-12], names)
    assert not is_textual_tool_call(JSON_CALL.replace('"web_search"', '["web_search"]'), names)
    assert not is_textual_tool_call('<tool_call>' + '[' * 1500 + '</tool_call>', names)


@pytest.mark.parametrize('working_turns', [1, 2])
def test_workflow_blocks_before_spending_an_independent_review(tmp_path, monkeypatch, working_turns):
    from agent_rocko import mediated_model_tools
    from .test_public_research_workflow import setup
    from . import test_task_execution_authorization as permissions
    from .test_workflow_task_requirements import create_from_user

    # A one-turn fixture reaches the real final-answer path without seven
    # redundant provider calls. No production reservation or deadline changes.
    monkeypatch.setattr(mediated_model_tools, 'MAX_MEDIATED_MODEL_TURNS', working_turns)
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    scenario.fabric.task_execution_authority.grant(permissions.USER, capsule_id='rocko',
        request_id='requirements-user', prompt=permissions.PROMPT,
        options={'mode':'full_auto', 'max_effects':1, 'allow_public_research':True})
    create_from_user(scenario, runtime, permissions.PROMPT)
    original = scenario.worker.execute

    def reply(request, **kwargs):
        assert bool(request.tools) == (working_turns > 1)
        return replace(original(request, **kwargs), content=MARKUP, finish_reason='stop', tool_calls=())

    scenario.worker.execute = reply
    try:
        result = scenario.run()
        assert result['status'] == 'blocked'
        assert len(scenario.worker.requests) == 1
        assert not scenario.reviewer.requests and not transport.calls
    finally:
        permissions._clear(scenario.broker)
