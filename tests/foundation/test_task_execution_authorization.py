"""Automatic permission comes from the exact local user request, never a model."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import (MediatedToolActionLimitReached, MediatedToolGrantRefused,
                                                 MediatedToolPermissionDenied)
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, validate_execution_policy
from agent_rocko.task_workspace_authorization import TaskApprovalRouter, WORKSPACE_EFFECT_TOOLS
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_task_build_authorization import _invocation
from .test_workflow_task_requirements import create_from_user

USER = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
PROMPT = 'Make the requested local media and independently review it.'


@pytest.fixture
def task(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    return scenario, runtime, TaskExecutionAuthorization(runtime)


def grant(task, maximum=2, request='requirements-user', prompt=PROMPT, principal=USER):
    return task[2].grant(principal, capsule_id='rocko', request_id=request, prompt=prompt,
                         options={'mode': 'full_auto', 'max_effects': maximum})


def invocation(scenario, document, action='submit', tool='application.comfy.workflows', nonce=None):
    value = _invocation(scenario, document, {'action': action, **({} if nonce is None else {'nonce': nonce})})
    value.tool_id = tool
    return value


@pytest.mark.parametrize('options', [{}, None, {'mode':'full_auto','max_effects':True},
    {'mode':'full_auto','max_effects':0}, {'mode':'full_auto','max_effects':129},
    {'mode':'approval_guided','max_effects':1}, {'mode':'full_auto','max_effects':2,'paid':True}])
def test_invalid_or_unbounded_execution_modes_are_rejected(options):
    with pytest.raises(ValueError):
        validate_execution_policy(options)


@pytest.mark.parametrize('principal', [ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:chat',)),
    ApplicationPrincipal.internal('system', ('orchestrators:chat',)),
    ApplicationPrincipal('user', 'http', ('orchestrators:chat',), True, True),
    ApplicationPrincipal('user', 'http', ('orchestrators:chat',), False, False)])
def test_model_remote_and_unauthenticated_requests_cannot_enable_auto(task, principal):
    with pytest.raises(MediatedToolPermissionDenied, match='explicit local user'):
        grant(task, principal=principal)
    assert task[2]._records(task[0].fabric._chat_capsule('rocko'), 'requirements-user') == ()


def test_grant_is_exact_durable_and_cannot_retroactively_authorize_old_input(task):
    scenario, runtime, authority = task
    original = grant(task)
    assert grant((scenario, runtime, TaskExecutionAuthorization(runtime))) == original
    for changes in ({'maximum':3}, {'prompt':'Another task'}):
        with pytest.raises(MediatedToolPermissionDenied, match='different'):
            grant(task, **changes)
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.event_store.append_command(command_id='old', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='old', events=(HarnessEventSpec('chat.user.message', {'content':PROMPT}),))
    with pytest.raises(MediatedToolPermissionDenied, match='existing chat'):
        grant(task, request='old')


@pytest.mark.parametrize('failure', ['limit', 'revoked', 'expired', 'wrong_origin'])
def test_shared_workflow_permission_is_finite_and_checked_before_each_effect(task, monkeypatch, failure):
    scenario, runtime, authority = task
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT if failure != 'wrong_origin' else 'Changed input')
    original = scenario.worker.reply
    decisions = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            current = invocation(scenario, document)
            if failure == 'wrong_origin':
                with pytest.raises(MediatedToolPermissionDenied, match='original request') as integrity:
                    authority.authorize(current)
                assert not isinstance(integrity.value, MediatedToolGrantRefused)  # B2: ends the turn.
            else:
                approval = authority.authorize(current)
                assert approval is not None
                assert TaskExecutionAuthorization(runtime).authorize(current, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                if failure == 'limit':
                    # B2: typed for every tool, so the executor refuses the call and the turn goes on.
                    with pytest.raises(MediatedToolActionLimitReached, match='limit reached'):
                        authority.authorize(invocation(scenario, document, nonce='extra'))
                    assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                elif failure == 'revoked':
                    authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                    with pytest.raises(MediatedToolGrantRefused, match='revoked'):  # B2: answered as a refusal.
                        authority.authorize(current, previous=approval)
                else:
                    monkeypatch.setattr('agent_rocko.task_execution_authorization.time', SimpleNamespace(time_ns=lambda:approval.expires_at_ns))
                    with pytest.raises(MediatedToolGrantRefused, match='expired'):  # B2: answered as a refusal.
                        authority.authorize(current, previous=approval)
            decisions.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert decisions == [True]
    _clear(scenario.broker)


@pytest.mark.parametrize('mode', ['approval_guided', 'missing'])
def test_guided_and_legacy_requests_keep_per_action_approval(task, mode):
    scenario, _, authority = task
    if mode != 'missing':
        authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
                        options={'mode':mode,'max_effects':0})
    assert authority.context_suffix(scenario.fabric._chat_capsule('rocko'), 'requirements-user') == ''
    create_from_user(scenario, task[1], PROMPT)
    original = scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document)) is None
        return original(document)
    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_paid_download_delete_and_browser_control_are_not_automatic(task):
    authority = task[2]
    for tool, action in [('application.media.hosted.effects','submit'), ('application.comfy.manage','extension_install'),
        ('application.tts.manage','job_delete'), ('application.models.hub','download'),
        ('application.browser.control.effects','interact')]:
        assert authority.authorize(SimpleNamespace(tool_id=tool, arguments={'payload_json':json.dumps({'action':action})})) is None
    with pytest.raises(MediatedToolPermissionDenied, match='saved artifact'):
        authority.authorize(SimpleNamespace(tool_id='application.browser.control.effects', arguments={
            'payload_json':json.dumps({'action':'vision.describe','session_id':'live-browser'})}))


def test_coding_and_build_denials_never_fall_back_to_broad_auto_permission():
    class Deny:
        def authorize(self, *_a, **_k):
            raise MediatedToolPermissionDenied('exact task denied')
    class Auto:
        def authorize(self, *_a, **_k):
            pytest.fail('coding/build effect reached broader automatic permission')
    router = TaskApprovalRouter(Deny(), Deny(), Auto())
    for tool in [*WORKSPACE_EFFECT_TOOLS, 'application.self_build.manage.effects']:
        with pytest.raises(MediatedToolPermissionDenied, match='exact task denied'):
            router.authorize(SimpleNamespace(tool_id=tool))


def test_oversized_context_is_rejected_before_permission_is_saved(task, monkeypatch):
    scenario, _, authority = task
    monkeypatch.setattr(scenario.fabric, '_capsule_system_context', lambda _capsule:'x'*(32*1024))
    with pytest.raises(ValueError, match='too large'):
        grant(task)
    assert authority._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user') == ()


def test_saved_grants_are_paged_revocable_and_survive_state_reopen(task):
    scenario, runtime, authority = task
    for index in range(19):
        grant(task, request='request-'+str(index))
    page = authority.status(USER, capsule_id='rocko')
    assert len(page['grants']) == 16 and page['next_before_sequence'] is not None
    older = TaskExecutionAuthorization(runtime).status(USER, capsule_id='rocko', before_sequence=page['next_before_sequence'])
    assert len(older['grants']) == 3 and older['next_before_sequence'] is None
    assert len({g['request_id'] for g in page['grants'] + older['grants']}) == 19
    assert authority.revoke(USER, capsule_id='rocko', request_id='request-18')['revoked']
    assert authority.status(USER, capsule_id='rocko')['grants'][0]['state'] == 'revoked'
    assert authority.revoke(USER, capsule_id='rocko', request_id='request-18')['revoked']


@pytest.mark.parametrize('service_id,action', [('vme.audio', 'generate'), ('vme.projects', 'load'), ('vme.render', 'analyze'), ('media.finish', 'analyze')])
@pytest.mark.parametrize('mode', ['full_auto', 'approval_guided', 'revoked'])
def test_real_chat_service_and_executor_preserve_approvals_and_replay(tmp_path, mode, service_id, action):
    from agent_rocko.application_services import (ApplicationServiceBinding, ApplicationServiceContext,
        ApplicationCapabilityStatus, build_application_service_registry)
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    worker = _ToolExecutor([('', (ModelToolCall('schema-one', 'tool_schema', {'tool_id':'application.' + service_id}),)), ('', (ModelToolCall('generate-one', 'application_' + service_id.replace('.', '_'),
        {'payload':{'action':action}}),)), ('Saved local output', ())])
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    effects = []
    service = ApplicationServiceBinding(service_id,
        lambda _context, payload: effects.append(dict(payload)) or {'operation_id':'exact-local-output'},
        lambda: ApplicationCapabilityStatus(service_id, 'available', 'ready', 'verified', True))
    services = build_application_service_registry((*build_orchestrator_application_service_bindings(fabric), service))
    fabric.reconcile_capabilities(services, refresh_source=False)
    if mode == 'revoked':
        original = worker.execute
        def execute(*a, **k):
            fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='local-task')
            return original(*a, **k)
        worker.execute = execute
    payload = dict(action='send', capsule_id='rocko', request_id='local-task', prompt=PROMPT, stream=False,
                   execution_policy={'mode':'approval_guided','max_effects':0} if mode == 'approval_guided'
                   else {'mode':'full_auto','max_effects':2})
    context = ApplicationServiceContext('send', USER)
    result = services.invoke('orchestrators.chat', context, payload)
    if mode == 'full_auto':
        assert result.ok and result.result['status'] == 'completed', result
        assert effects == [{'action':action}]
        assert len(worker.requests) == 3
        rows = fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'local-task')
        assert len(rows) == 2
        assert services.invoke('orchestrators.chat', context, payload).ok
        assert len(worker.requests) == 3 and len(effects) == 1
        assert len(fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'local-task')) == 2
    elif mode == 'approval_guided':
        assert result.ok and result.result['status'] == 'waiting_approval', result
        assert not effects
        fabric.cancel_chat(capsule_id='rocko', request_id='local-task')
    else:
        assert not effects
        assert fabric.task_execution_authority.status(USER, capsule_id='rocko')['grants'][0]['state'] == 'revoked'
    _clear(broker)


def test_saved_policy52_non_test_auto_approval_keeps_exact_effect_and_replay(tmp_path, monkeypatch):
    # New optional provenance plumbing must still execute persisted older grants.
    monkeypatch.setattr("agent_rocko.task_execution_authorization._POLICY_VERSION",52)
    test_real_chat_service_and_executor_preserve_approvals_and_replay(tmp_path,"full_auto","vme.audio","generate")


@pytest.mark.parametrize('mode', ['full_auto', 'approval_guided', 'revoked'])
def test_named_project_read_uses_real_vme_binding_without_mutation(tmp_path, mode):
    from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.vme_project_store import empty_vme_project
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    from .test_vme_application_services import _runtime

    projects, _, authority, bindings, _ = _runtime(tmp_path / 'vme')
    authority.create_named(owner_id='capsule/rocko', payload=dict(action='create',
        project={'kind':'named','name':'Existing story'}, document=empty_vme_project(),
        command_id='seed-project', idempotency_key='seed-project'))
    saved = projects.load_named('Existing story')
    assert 'agent_rocko_authority' in saved['project']
    project_path = projects._named_path('Existing story')
    original_bytes = project_path.read_bytes()
    load = dict(action='load', project={'kind':'named','name':'Existing story'})
    worker = _ToolExecutor([('', (ModelToolCall('schema', 'tool_schema', {'tool_id':'application.vme.projects'}),)),
        ('', (ModelToolCall('load', 'application_vme_projects', {'payload':load}),)),
        ('Read the saved project.', ())])
    fabric, broker, _ = _mediated_chat_fabric(tmp_path / 'harness', worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    services = build_application_service_registry((*build_orchestrator_application_service_bindings(fabric),
        bindings['vme.projects']))
    fabric.reconcile_capabilities(services, refresh_source=False)
    if mode == 'revoked':
        execute = worker.execute

        def revoke(*args, **kwargs):
            fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='named-read')
            return execute(*args, **kwargs)

        worker.execute = revoke
    payload = dict(action='send', capsule_id='rocko', request_id='named-read', prompt='Read the saved Existing story project.',
        stream=False, execution_policy={'mode':'approval_guided','max_effects':0} if mode == 'approval_guided'
        else {'mode':'full_auto','max_effects':1})
    context = ApplicationServiceContext('named-project-read', USER)
    result = services.invoke('orchestrators.chat', context, payload)
    if mode == 'full_auto':
        assert result.ok and result.result['status'] == 'completed', result
        assert len(worker.requests) == 3
        rows = fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'named-read')
        assert len(rows) == 2 and rows[1].event_type == 'task.execution.effect_reserved'
        # The real handler's contents reached the model before its final reply.
        tool_messages = [message for message in worker.requests[-1].messages if message.role == 'tool']
        assert any(saved['change_token'] in message.content and 'Existing story' in message.content for message in tool_messages)
        assert all('agent_rocko_authority' not in message.content for message in tool_messages)
        assert services.invoke('orchestrators.chat', context, payload).ok
        assert len(worker.requests) == 3
        assert len(fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'named-read')) == 2
    elif mode == 'approval_guided':
        assert result.ok and result.result['status'] == 'waiting_approval', result
        fabric.cancel_chat(capsule_id='rocko', request_id='named-read')
    else:
        assert fabric.task_execution_authority.status(USER, capsule_id='rocko')['grants'][0]['state'] == 'revoked'
        assert not any(row.event_type == 'task.execution.effect_reserved' for row in
            fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'named-read'))
    assert project_path.read_bytes() == original_bytes
    loaded = projects.load_named('Existing story')
    assert loaded['revision'] == saved['revision'] and loaded['project'] == saved['project']
    _clear(broker)
