"""Saved replies do not depend on fresh context or already-pruned candidates."""
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.harness_context import ContextCapacityError
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.self_build_workspace import SelfBuildCandidateNotFound
from .test_model_harness_runtime import _runtime, _session
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_workflow_notification_runtime import NotificationHost


@pytest.mark.parametrize('notification', [False, True])
def test_completed_reply_survives_oversized_history_without_new_inference(tmp_path, notification):
    runtime, worker, _ = _runtime(tmp_path, ['Saved answer'])
    host = NotificationHost(runtime, worker) if notification else None
    call = host.call if host else lambda **kw: runtime.chat(
        _session(), request_id='saved-reply', prompt='Original request', **kw)
    first = call(system_context='Original authority')
    # A large later tail is valid canonical history but exceeds the ordinary
    # projector's budget. No checkpoint or model call is needed to replay.
    for index in range(6):
        runtime.store.append_command(command_id=f'long-tail-{index}', command={},
            stream_id=session_stream_id(_session()), stream_kind='session',
            session=_session(), operation_id=None, correlation_id=f'long-tail-{index}',
            events=(HarnessEventSpec('chat.user.message', {'content': 'x' * 50_000}),))
    before = runtime.store.read_stream(session_stream_id(_session()))
    with pytest.raises(ContextCapacityError):
        runtime.context_projector(before)
    replay = call(system_context='Original authority')
    assert replay.replayed and replay.result == first.result
    assert replay.context.messages == () and replay.context.projected_bytes == 0
    assert runtime.store.read_stream(session_stream_id(_session())) == before
    assert len(worker.requests) == 1
    if host:
        assert len(host.dispatches) == len(host.entries) == 1
        assert len(host.validations) == 2  # Provenance is checked even on replay.
        host.assert_released()
    with pytest.raises(ModelHarnessRuntimeError, match='authority context'):
        call(system_context='Changed authority')


@pytest.mark.parametrize('field', ['review_candidate_ids', 'qualify_candidate_ids'])
def test_completed_build_reply_survives_candidate_removal_but_new_work_does_not(
        tmp_path, monkeypatch, field):
    worker = _ToolExecutor([('Saved candidate report', ())])
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(services, refresh_source=False)
    present = True

    def candidate(candidate_id):
        if not present:
            raise SelfBuildCandidateNotFound(candidate_id)
        return {'candidate_id': candidate_id}

    monkeypatch.setattr(fabric.self_build, 'candidate', candidate)
    context = ApplicationServiceContext('api', ApplicationPrincipal.internal('user', ('orchestrators:chat',)))
    body = dict(action='send', capsule_id='rocko', request_id='saved-build-report',
        prompt='Report on this saved candidate.', stream=False,
        isolated_builds={'max_candidates': 0, field: ['saved-candidate']})
    first = services.invoke('orchestrators.chat', context, body)
    assert first.ok, first
    capsule = fabric._chat_capsule('rocko')
    auth = fabric.task_build_authority
    # A grant whose message has not completed must still check the candidate.
    unfinished = {**body, 'request_id': 'unfinished-report'}
    auth.grant(context.principal, capsule_id='rocko', request_id=unfinished['request_id'],
        prompt=body['prompt'], options=body['isolated_builds'])
    grant = auth._records(capsule, body['request_id'])[0]
    before = fabric.event_store.read_stream(session_stream_id(capsule.session))
    present = False
    replay = services.invoke('orchestrators.chat', context, body)
    assert replay.ok, replay
    assert replay.result['replayed'] and replay.result['result'] == first.result['result']
    assert fabric.event_store.read_stream(session_stream_id(capsule.session)) == before
    assert auth._records(capsule, body['request_id'])[0] == grant
    for changed in (unfinished, {**body, 'request_id': 'new-report'},
                    {**body, 'prompt': 'Do something else'},
                    {**body, 'isolated_builds': {'max_candidates': 1, field: ['saved-candidate']}}):
        assert not services.invoke('orchestrators.chat', context, changed).ok
    assert len(worker.requests) == 1
    assert not auth._records(capsule, 'new-report')
    assert broker.snapshot()['active_count'] == 0
