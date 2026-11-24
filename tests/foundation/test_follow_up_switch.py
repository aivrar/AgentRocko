"""Source309a (auditor item 1 part A): "Rocko may start follow-up work by itself". A follow-up is a new workflow started
from a chat turn the host began for a finished workflow's result. It needs the person's switch (read live, on by
default) and a reason the chat shows, whichever tool starts it: start_change or create_workflow. A workflow's own
rounds are the asked work, and a reason on the person's own request is ignored."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import task_execution_authorization as tea
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                               ApplicationServiceError, ApplicationServiceRegistry,
                                               build_application_service_registry)
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.harness_settings import (FULL_AUTO_FOLLOW_UPS_ENV, PERSON_ONLY_SETTINGS, STATUS_ENV,
                                          HarnessSettingsStore, defaults, normalize_settings, startup_environment)
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolWorkload
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.mediated_tool_registry import provider_tool_name
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.start_change import (START_CHANGE_TOOL_ID, START_CHANGE_V7_DISCOVERY, clean_reason,
                                      follow_up_label)
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, follow_ups_allowed
from .test_model_settings_path_guard import manager, save
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_nested_workflow import _NestedScenario
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_orchestrator_fabric import _ToolExecutor
from .test_start_change import ARGS, _Authority, _chat_binding, _registry, _run
from .test_task_execution_authorization import PROMPT, grant, invocation
from .test_workflow_completion_delivery import _done
from .test_workflow_task_requirements import create_from_user

REASON = 'The review asked for a test of the empty-input case.'
MESSY = '  The review asked' + chr(10) + chr(9) + 'for a' + chr(7) + ' test of the' + chr(0x200b) + ' empty-input case.  '
CREATE = 'application.orchestrators.create_workflow'
AGAIN = 'Asking again after the switch went off.'


@pytest.fixture(autouse=True)
def _nothing_read_yet(monkeypatch):
    monkeypatch.delenv(FULL_AUTO_FOLLOW_UPS_ENV, raising=False)
    monkeypatch.delenv(STATUS_ENV, raising=False)
    monkeypatch.setattr(tea, '_follow_ups_last_read', None)


def _saved(root, value, revision):
    settings = {**defaults(), **({} if value is None else {'full_auto_follow_ups': value})}
    return HarnessSettingsStore(root).save(settings, expected_revision=revision, command_id=f'person-{revision}',
                                           actor_id='person')['revision']


def test_a_follow_up_needs_the_switch_read_live_and_a_reason_and_the_asked_work_needs_neither(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path / 'work', mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = scenario.fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    grant((scenario, runtime, authority), maximum=4)
    scenario.fabric.workspace_experiments = SimpleNamespace(database_path=tmp_path / 'state' / 'workspaces' / 'db')
    root = tmp_path / 'state'
    create_from_user(scenario, runtime, PROMPT)
    seen = []
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    unowned = {'action': 'create_workflow', 'owner_capsule_id': 'rocko', 'workloads': scenario.workloads,
               'policy': {'max_workers': 2}, 'command_id': 'unowned-create', 'notify_owner': False}
    # A person or operator may still create a workflow that reports to no chat.
    by_hand = registry.invoke('orchestrators.manage', ApplicationServiceContext('by-hand', ApplicationPrincipal.internal(
        'user', ('orchestrators:manage', 'orchestrators:read'))), {**unowned, 'workflow_id': 'by-hand'})
    assert by_hand.status == 200, by_hand.error_message

    # The asked work: a worker round of the workflow the person's Full auto message started. It shares the root, but
    # it needs no reason, and one given is ignored, not refused.
    original_reply = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa' and 'worker' not in seen:
            call = invocation(scenario, document, 'start_change', START_CHANGE_TOOL_ID)
            call.arguments = {'command_id': 'c'}
            assert authority.preflight_start_change(call) == {'max_effects': 4, 'effects_used': 0, 'follow_up': False}
            call.arguments = {'command_id': 'c', 'reason': REASON}
            assert authority.preflight_start_change(call)['follow_up'] is False
            seen.append('worker')
        return original_reply(document)

    scenario.worker.reply = worker

    # The follow-up: Rocko's chat turn the host started for the finished workflow's result.
    provider = scenario.bootstrap_worker
    original_execute = provider.execute

    def rocko(request, **kwargs):
        try:
            return checked(request, **kwargs)
        except BaseException as error:
            seen.append(repr(error)[:1500])
            raise

    def checked(request, **kwargs):
        operation_id, workload_id, _ = scenario.fabric._chat_tool_operation_ids('rocko', request.request_id)
        workload, = scenario.fabric._operation_authority(operation_id).snapshot().workloads
        call = SimpleNamespace(invocation_id='follow-up-check', operation_id=operation_id, workload_id=workload_id,
                               workload_attempt=workload.attempt, lease_id=workload.lease_id,
                               fencing_token=workload.fencing_token, tool_id=START_CHANGE_TOOL_ID,
                               tool_version='1.6.0', arguments={'command_id': 'c'})
        def sneak(switch_on):
            # The generic manage tool has no typed request, and its free-form payload may say notify_owner=false:
            # no continuation, so no rule, no caps. A model caller keeps its lineage on either tool shape.
            assert follow_ups_allowed(scenario.fabric) is switch_on
            context = ApplicationServiceContext(
                'tool/generic-manage', ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:manage',)),
                operation_id=operation_id, mediated_workload_id=workload_id, mediated_lease_id=workload.lease_id,
                mediated_fencing_token=workload.fencing_token)
            refused = registry.invoke('orchestrators.manage', context, {**unowned, 'workflow_id': 'sneaky'})
            assert refused.status == 403 and 'retain their task continuation lineage' in refused.error_message
            assert scenario.controller._journal('sneaky')._read() is None

        # The turn's own instructions say the rule up front, so the lead needn't learn it from a refusal.
        how = 'To start follow-up work on this result, call application.orchestrators.create_workflow under '
        assert sum(how in message.content for message in request.messages) == 1, [
            (message.role, len(message.content), message.content[-300:]) for message in request.messages]
        with pytest.raises(PermissionError, match='Give reason'):
            authority.preflight_start_change(call)
        call.arguments = {'command_id': 'c', 'reason': MESSY}  # Saved and shown cleaned.
        assert authority.preflight_start_change(call) == {'max_effects': 4, 'effects_used': 0, 'follow_up': True,
                                                          'follow_up_reason': REASON}
        # A chat still on the older start_change was never offered the field: its follow-up needs no reason.
        older = SimpleNamespace(**{**vars(call), 'tool_version': '1.5.0', 'arguments': {'command_id': 'c'}})
        assert authority.preflight_start_change(older) == {'max_effects': 4, 'effects_used': 0, 'follow_up': True}
        revision = _saved(root, False, 0)  # The person turns it off: the next call reads it, no restart.
        for refused in (call, older):
            with pytest.raises(PermissionError, match='switched off in Settings'):
                authority.preflight_start_change(refused)
        capsule = scenario.fabric._chat_capsule('rocko')
        card = authority.workflow_continuation_context(capsule, request.request_id, scenario.workflow_id)
        assert 'Follow-up work by itself is switched off; tell the person' in card and how not in card
        assert 'switched off; tell the person' in authority.compact_workflow_continuation_context(
            capsule, request.request_id, scenario.workflow_id)
        sneak(False)  # Off: the same refusal, before the switch is even asked.
        _saved(root, None, revision)  # And on again.
        assert authority.preflight_start_change(call)['follow_up'] is True
        sneak(True)
        seen.append('follow-up')
        return original_execute(request, **kwargs)

    monkeypatch.setattr(provider, 'execute', rocko)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'run-one')
        state = _done(runtime, scenario.workflow_id)
        assert state['state'] == 'delivered', (state, seen)
    finally:
        _stop(runtime)
    _clear(scenario.broker)
    assert seen == ['worker', 'follow-up']


def test_the_card_for_a_task_too_large_to_carry_still_says_the_rule(tmp_path, monkeypatch):
    from .test_workflow_full_auto_context import completed
    scenario, _, authority, notice = completed(tmp_path, monkeypatch, prompt='Fix the parser. ' * 320)  # 5 KB
    capsule = scenario.fabric._chat_capsule('rocko')
    for card in (authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id),
                 authority.compact_workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id)):
        assert 'too large for this bounded continuation card' in card
        assert card.endswith('give reason (why, in plain words); the person sees it.')  # merge1
    monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
    assert authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id).endswith(
        'switched off; tell the person what you would start next and why.')


def _successor(scenario, **extra):
    return ModelToolCall('create-successor-' + str(len(extra)), 'application_orchestrators_create_workflow', {
        'workflow_id': 'successor', 'workloads': scenario.workloads, 'policy': {'max_workers': 2},
        'command_id': 'successor-create', **extra})


@pytest.mark.parametrize('case', ['on', 'off', 'older_tools'])
def test_create_workflow_from_a_result_turn_is_under_the_same_rule(tmp_path, monkeypatch, case):
    """The lead's other way to start work, through the real chat, tools and delivery: the person's turn creates and
    runs a workflow (no reason asked), and the result turn then tries a new one."""
    if case == 'off':
        monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
    if case == 'older_tools':
        # What an older catalog's create_workflow sends: the same call, from a schema with no reason field.
        invoke = ApplicationServiceRegistry.invoke

        def older(self, capability_id, context, payload):
            if context.tool_argument_names is not None:
                assert 'reason' in context.tool_argument_names or payload.get('action') != 'create_workflow'
                context = replace(context, tool_argument_names=context.tool_argument_names - {'reason'})
            return invoke(self, capability_id, context, payload)
        monkeypatch.setattr(ApplicationServiceRegistry, 'invoke', older)
    scenario = _Scenario(tmp_path, mode='approved')
    schema = ModelToolCall('workflow-schema', 'tool_schema', {'tool_id': CREATE})
    result_turn = {
        'on': [('Next piece, no reason.', (_successor(scenario),)),
               ('Next piece, with the reason.', (_successor(scenario, reason=MESSY),)),
               (AGAIN, (_successor(scenario, reason=MESSY, policy={'max_workers': 2}),)),
               ('Started the next piece.', ())],
        'off': [('Next piece, with the reason.', (_successor(scenario, reason=REASON),)),
                ('I would add the empty-input test next; say the word.', ())],
        'older_tools': [('Next piece.', (_successor(scenario),)), ('Started the next piece.', ())]}[case]
    worker = _ToolExecutor((
        ('Load the workflow creation schema.', (schema,)),
        # The person's own request: a reason given here is ignored, and the workflow is made.
        ('Preparing the team work.', (ModelToolCall('create-workflow', 'application_orchestrators_create_workflow', {
            'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads, 'policy': {'max_workers': 2},
            'command_id': 'main-create', 'reason': 'Not a follow-up.'}),)),
        ('Load the dispatch schema.', (ModelToolCall('run-schema', 'tool_schema',
                                                     {'tool_id': 'application.orchestrators.run_workflow'}),)),
        ('Starting the team.', (ModelToolCall('run-workflow', 'application_orchestrators_run_workflow', {
            'workflow_id': scenario.workflow_id, 'run_id': 'main-run'}),)),
        ('The team is working.', ()),
        ('Load the workflow creation schema again.', (schema,)),
        *result_turn))
    answer = worker.execute

    def execute(request, **kwargs):
        if worker.responses[0][0] == AGAIN:  # The person switches it off; the same create is then sent again.
            monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
        return answer(request, **kwargs)
    worker.execute = execute
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(worker)
    scenario.fabric.harness.runtime.worker = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)

    def told(request, text):
        return any(text in message.content for message in request.messages)
    try:
        runtime.start()
        outcome = scenario.fabric.chat(capsule_id='rocko', request_id='main-user-task',
                                       prompt='Have the team do the bounded assignments and review them.')
        assert outcome['status'] == 'completed', outcome
        state = _done(runtime, scenario.workflow_id)
        failed = [event.payload for event in scenario.fabric.event_store.read_stream(session_stream_id(
            scenario.fabric._chat_capsule('rocko').session)) if event.event_type == 'model.execution.failed']
        assert state['state'] == 'delivered', (state, len(worker.responses), failed)
        assert worker.responses == [], 'the result turn made every scripted call'
        first = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        assert 'follow_up' not in first and told(worker.requests[2], 'reason ignored: this call answers the person')
        made = scenario.controller._journal('successor')._read()
        if case == 'on':
            assert told(worker.requests[-3], 'Give reason') and told(worker.requests[-3], 'Nothing was started')
            assert made['config']['follow_up'] == {'reason': REASON}
            assert told(worker.requests[-2], '"follow_up"') and not told(worker.requests[-2], 'reason ignored')
            # The exact create again, after the switch went off: the workflow exists, so nothing new is started
            # and nothing is refused.
            assert not told(worker.requests[-1], 'switched off in Settings')
            assert not follow_ups_allowed(scenario.fabric)
        elif case == 'off':
            assert told(worker.requests[-1], 'Suggested; the person decides') and made is None
        else:
            assert 'follow_up' not in made['config'] and not told(worker.requests[-1], 'Give reason')
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_a_workflows_own_round_starts_its_child_with_the_switch_off(tmp_path, monkeypatch):
    monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
    scenario = _NestedScenario(tmp_path)
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        assert 'follow_up' not in scenario.controller._journal('child-workflow').snapshot()['config']
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_an_unreadable_store_keeps_the_last_value_read_and_only_then_the_start_up_value(tmp_path, monkeypatch):
    unreadable = SimpleNamespace()  # No settings store.
    assert follow_ups_allowed(unreadable) is True  # Nothing read yet: the value AR started with.
    monkeypatch.setenv(FULL_AUTO_FOLLOW_UPS_ENV, '0')
    assert follow_ups_allowed(unreadable) is False
    monkeypatch.delenv(FULL_AUTO_FOLLOW_UPS_ENV)
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(database_path=tmp_path / 'workspaces' / 'db'))
    revision = _saved(tmp_path, False, 0)
    assert follow_ups_allowed(fabric) is False
    assert follow_ups_allowed(unreadable) is False  # A saved off stays off through a read error.
    _saved(tmp_path, None, revision)
    assert follow_ups_allowed(fabric) is True and follow_ups_allowed(unreadable) is True
    # A start-up override of the setting wins over the saved value.
    _saved(tmp_path, False, revision + 1)
    monkeypatch.setenv(STATUS_ENV, json.dumps({'overridden': ['full_auto_follow_ups']}))
    assert follow_ups_allowed(fabric) is True


def test_the_setting_is_ordinary_and_exported_only_when_off(tmp_path):
    snapshot = lambda settings: {'settings': settings, 'revision': 1, 'sha256': '0' * 64}
    assert FULL_AUTO_FOLLOW_UPS_ENV not in startup_environment(snapshot(defaults()), {})
    off = normalize_settings({**defaults(), 'full_auto_follow_ups': False})
    assert startup_environment(snapshot(off), {})[FULL_AUTO_FOLLOW_UPS_ENV] == '0'
    with pytest.raises(ValueError, match='Follow-up work'):
        normalize_settings({**defaults(), 'full_auto_follow_ups': 'off'})
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    # setparity1: an ordinary setting; a model's save changes it, under a Full auto grant too.
    assert 'full_auto_follow_ups' not in PERSON_ONLY_SETTINGS
    saved = save(m, off, before['revision'], 'model-off', model=True, grant=True)
    assert saved['saved']['settings']['full_auto_follow_ups'] is False


def test_reason_is_offered_from_discovery_115_and_a_blank_one_is_refused_before_any_step(tmp_path):
    assert tool_discovery_version_for_binding(replace(_chat_binding(), policy_version='2.140.0')) == 115
    assert START_CHANGE_V7_DISCOVERY == 115
    for tool_id, versions in ((START_CHANGE_TOOL_ID, ('1.6.0', '1.5.0')), (CREATE, None)):
        new = _registry([], discovery=115)._entries[tool_id].definition.as_dict()
        old = _registry([], discovery=114)._entries[tool_id].definition.as_dict()
        assert versions is None or (new['version'], old['version']) == versions
        field = new['argument_schema']['properties']['reason']
        assert field['maxLength'] == 200 and 'Follow-up: <reason>' in field['description']
        assert 'reason' not in old['argument_schema']['properties']
    calls = []
    with pytest.raises(MediatedToolExecutionError) as error:
        _run(tmp_path, calls, arguments={**ARGS, 'reason': '   '}, discovery=115)
    assert 'reason must say why' in error.value.failure_detail and calls == []


class _FollowUpTurn(_Authority):
    """The Full auto stand-in, answering as the real check does in a result turn."""
    def preflight_start_change(self, invocation):
        return {**super().preflight_start_change(invocation), 'follow_up': True,
                'follow_up_reason': clean_reason(invocation.arguments['reason'])}


def _rows(tmp_path, arguments, authority):
    """The chat's tool rows of one model turn that calls start_change, through the real turn runner and executor."""
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    calls = []
    registry = _registry(calls, discovery=115)
    provider = _ScriptedProvider(environment.binding.route, [
        ('', (ModelToolCall('call-1', provider_tool_name(START_CHANGE_TOOL_ID, catalog_sha256=registry.catalog_sha256),
                            arguments),)),
        ('Done.', ())])
    runner = compose_mediated_harness_operation(
        provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, environment.lease_id,
                                  environment.fencing_token),
        workspace_root=environment.root, registry=registry, task_approval_authority=authority,
        required_tool_ids=(START_CHANGE_TOOL_ID,)).runner
    events = []
    runner.run(ModelRequest('follow-up-row', (ModelMessage('user', 'Go on.'),), max_output_tokens=512, stream=True),
               on_stream_event=events.append)
    return [event.activity for event in events if event.activity and event.activity['kind'] == 'tool'], calls


def test_the_chat_row_of_a_started_follow_up_says_why(tmp_path):
    rows, calls = _rows(tmp_path / 'started', {**ARGS, 'reason': MESSY}, _FollowUpTurn())
    assert [(row['status'], row['label']) for row in rows] == [
        ('running', START_CHANGE_TOOL_ID), ('completed', 'Follow-up: ' + REASON)]
    # start_change hands the reason to its workflow step, which is where the workflow joins its root.
    workflow, = [call for call in calls if call.get('action') == 'create_workflow']
    assert workflow['reason'] == MESSY  # The workflow step cleans it itself, under the same rule.
    # The person's own request with a reason: the row keeps the tool's name, and the call runs.
    rows, calls = _rows(tmp_path / 'asked', {**ARGS, 'reason': REASON}, _Authority())
    assert [(row['status'], row['label']) for row in rows] == [
        ('running', START_CHANGE_TOOL_ID), ('completed', START_CHANGE_TOOL_ID)]
    assert any(call.get('action') == 'create_workflow' for call in calls)
    # Without a reason the workflow step is exactly as before, so replays of older calls stay exact.
    rows, calls = _rows(tmp_path / 'plain', ARGS, _Authority())
    assert all('reason' not in call for call in calls)
    # create_workflow's own result, and a tool that isn't a starter.
    made = {'result': {'workflow': {}, 'follow_up': {'reason': REASON}}}
    assert follow_up_label(CREATE, made) == 'Follow-up: ' + REASON
    assert follow_up_label('application.orchestrators.read', made) is None
    assert follow_up_label(CREATE, {'result': {'workflow': {}}}) is None
    # The label is built only from a cleaned reason, and nothing left means no label.
    assert follow_up_label(CREATE, {'follow_up': {'reason': MESSY + 'x' * 400}}) == 'Follow-up: ' + (
        REASON + ' ' + 'x' * 400)[:200]
    assert follow_up_label(CREATE, {'follow_up': {'reason': chr(7) + ' ' + chr(0x200b)}}) is None
    assert clean_reason(MESSY) == REASON and clean_reason(chr(10)) is None and clean_reason(7) is None
    # Printable characters that render blank are no reason: it needs a letter or a digit.
    assert clean_reason(chr(0x2800) + ' ' + chr(0x3164) + chr(0x34f) + chr(0xffa0) + ' ...') is None
    assert clean_reason(chr(0x2800) + ' v2') == chr(0x2800) + ' v2'
