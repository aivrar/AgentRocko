"""Actual task provenance and graph grants govern internal exchanges."""
import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.task_message_permissions import permits
from .test_conversation_branches import setup
from .test_session_isolation import child


def test_task_membership_does_not_replace_exact_live_send_permission(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    for ident in ('one', 'two', 'older'):
        child(fabric, ident)
    origin = {'kind':'user_message', 'capsule_id':'rocko'}
    root = {'origin':origin, 'capsules':{'one':'a'*64, 'two':'b'*64}}
    caller = ApplicationServiceContext('send', ApplicationPrincipal.internal('capsule/one', ('tool:invoke',)))
    payload = {'action':'message', 'sender_capsule_id':'one', 'recipient_capsule_id':'two', 'message_type':'evidence'}
    assert not permits(fabric, caller, payload, origin, None)
    with pytest.raises(PermissionError):
        permits(fabric, caller, payload, origin, root)
    fabric.grant_visibility(grant_id='send-one-two', subject_capsule_id='two', grantee_kind='capsule',
        grantee_id='one', scope_kind='capsule', scope_id='two', permissions=('send_messages',),
        expires_at_ns=None, command_id='send-one-two')
    assert permits(fabric, caller, payload, origin, root)
    for changed in ({'sender_capsule_id':'rocko'}, {'recipient_capsule_id':'older'},
                    {'recipient_capsule_id':[]}, {'message_type':[]}, {'message_type':'control'}):
        assert not permits(fabric, caller, {**payload, **changed}, origin, root)
    assert not fabric.capsule_permission_allowed(principal_id='capsule/one', capsule_id='two', permission='read_content')
    fabric.revoke_visibility(grant_id='send-one-two', command_id='revoke-send-one-two')
    with pytest.raises(PermissionError):
        permits(fabric, caller, payload, origin, root)


@pytest.mark.parametrize('policy', [55, 56])
def test_real_chat_message_approval_is_prospective_exact_and_finite(tmp_path, monkeypatch, policy):
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry
    from .test_orchestrator_fabric import _ToolExecutor
    from .test_orchestration_workflow_runtime import _clear
    scenario = _Scenario(tmp_path, mode='approved')
    fabric = scenario.fabric
    fabric.grant_visibility(grant_id='root-to-assigned', subject_capsule_id='workflow-wa',
        grantee_kind='capsule', grantee_id='rocko', scope_kind='capsule', scope_id='workflow-wa',
        permissions=('send_messages',), expires_at_ns=None, command_id='root-to-assigned')
    payload = dict(action='message', message_id='task-evidence', sender_capsule_id='rocko',
        recipient_capsule_id='workflow-wa', message_type='evidence', visibility='private',
        payload={'text':'An observation; no extra permissions.'}, deadline_at_ns=None, command_id='task-evidence')
    worker = _ToolExecutor([('', (ModelToolCall('schema','tool_schema',{'tool_id':'application.orchestrators.manage'}),)),
        ('', (ModelToolCall('message','application_orchestrators_manage',{'payload':payload}),)),
        ('Evidence delivered.', ())])
    fabric.harness.runtime.worker = worker
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    scenario.resolver.executors['model-route:worker'] = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = _registry(scenario, runtime)
    fabric.reconcile_capabilities(services, refresh_source=False)
    original = worker.execute
    def execute(request, **kwargs):
        if not worker.requests:
            capsule = fabric._chat_capsule('rocko')
            event = next(e for e in fabric.event_store.read_correlation(session_stream_id(capsule.session), 'message-chat')
                         if e.event_type == 'chat.user.message')
            origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
                event_hash=event.event_hash, capsule_id='rocko')
            # Trusted fixture reserves this assigned identity in the same host
            # journal used by real task-owned capsule creation.
            runtime.delivery.journal.reserve_capsule({'capsule_id':'workflow-wa'}, origin=origin)
        return original(request, **kwargs)
    worker.execute = execute
    errors = []
    chat = fabric.chat
    def traced_chat(**kwargs):
        try:
            return chat(**kwargs)
        except Exception as error:
            while error is not None:
                errors.append(str(error))
                error = error.__cause__
            raise
    monkeypatch.setattr(fabric, 'chat', traced_chat)
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', policy)
    user = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
    request = dict(action='send', capsule_id='rocko', request_id='message-chat', prompt='Send assigned evidence to my task agent.',
        stream=False, execution_policy={'mode':'full_auto','max_effects':1})
    result = services.invoke('orchestrators.chat', ApplicationServiceContext('message-chat', user), request)
    assert result.ok, errors
    if policy == 55:
        assert result.result['status'] == 'waiting_approval', result.result
        fabric.cancel_chat(capsule_id='rocko', request_id='message-chat')
    else:
        assert result.result['status'] == 'completed', result.result
        rows = fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'message-chat')
        assert len(rows) == 2 and rows[1].event_type == 'task.execution.effect_reserved'
        assert services.invoke('orchestrators.chat', ApplicationServiceContext('replay', user), request).ok
        assert len(worker.requests) == 3
        mailbox = next(m for m in fabric.agent_graph.snapshot().mailboxes if m.owner_agent_id == 'workflow-wa')
        assert len([m for m in mailbox.messages if m.message_id == 'task-evidence']) == 1
    _clear(scenario.broker)
