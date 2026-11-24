"""Task bookkeeping overlaps checkpoints; grant admission owns one chat lease."""
import threading

import pytest

from agent_rocko.application_services import ApplicationServiceContext
from agent_rocko.context_checkpoint import CheckpointAwareContextProjector, ContextCheckpointIntegrityError
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, HarnessExecutionLeaseUnavailable, session_stream_id
from agent_rocko.model_provider import ModelExecutionCancelled
from .test_model_harness_runtime import _runtime, _session
from .test_orchestrator_fabric import _Executor
from .test_task_workspace_authorization import OPTIONS, PROMPT, USER, setup_task


@pytest.mark.parametrize('event_type,payload', [
    ('task.workspace.effect_reserved', {'invocation_sha256':'a'*64, 'effect':'write'}),
    ('task.workspace.revoked', {'revoked_by':'user'}),
    ('task.execution.effect_reserved', {'invocation_sha256':'a'*64}),
    ('task.execution.revoked', {'revoked_by':'user'}),
    ('task.execution.granted', {'content':'A new automatic grant must not be ignored'}),
    ('task.isolated_build.candidate_reserved', {'request_sha256':'b'*64, 'proposer_capsule_id':'worker'}),
    ('chat.user.message', {'content':'New instructions cannot be ignored'}),
    ('task.workspace.granted', {'content':'A new grant is not concurrent effect bookkeeping'}),
    ('unrecognized.event', {'content':'Unknown semantics must fail closed'}),
    ('missing_prefix', {'revoked_by':'user'}),
])
def test_checkpoint_accepts_only_exact_prefix_and_known_concurrent_bookkeeping(tmp_path, event_type, payload):
    runtime, worker, _ = _runtime(tmp_path, [])
    session = _session('capsule-racing-checkpoint')
    store = runtime.store
    stream = session_stream_id(session)
    runtime._ensure_session(session)
    for index in range(12):
        store.append_command(command_id=f'history-{index}', command={}, stream_id=stream,
            stream_kind='session', session=session, operation_id=None, correlation_id=f'history-{index}',
            events=(HarnessEventSpec('chat.user.message', {'content':f'History {index}: '+ 'x'*700}),))
    store.append_command(command_id='current', command={}, stream_id=stream, stream_kind='session',
        session=session, operation_id=None, correlation_id='current', events=(
            HarnessEventSpec('chat.user.message', {'content':'Keep this exact current request.'}),
            HarnessEventSpec('model.execution.started', {})))
    projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=4096)
    with store.acquire_execution_lease(stream) as lease:
        ordered = store.read_stream(stream)
        if event_type == 'missing_prefix':
            ordered = ordered[:1] + ordered[2:]
            appended_type = 'task.workspace.revoked'
        else:
            appended_type = event_type
        appended = store.append_command(command_id='child-effect', command={}, stream_id=stream,
            stream_kind='session', session=session, operation_id=None, correlation_id='child-task',
            events=(HarnessEventSpec(appended_type, payload),))[0]
        kwargs = dict(session=session, request_id='current', execution_lease=lease)
        if event_type not in {'task.workspace.effect_reserved', 'task.workspace.revoked',
                              'task.isolated_build.candidate_reserved', 'task.execution.effect_reserved',
                              'task.execution.revoked'}:
            with pytest.raises(ContextCheckpointIntegrityError, match='canonical history'):
                projector.project_chat(ordered, **kwargs)
        else:
            result = projector.project_chat(ordered, **kwargs)
            assert any(m.content == 'Keep this exact current request.' for m in result.messages)
            assert result.projected_bytes <= 4096
            events = store.read_stream(stream)
            assert appended in events and len([e for e in events if e.event_type == 'context.checkpoint.committed']) == 1
            assert len([e for e in events if e.event_type == 'chat.user.message']) == 13
            assert projector(events).messages == result.messages
        # Neither checkpoint path owns or closes its caller's live lease.
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            store.acquire_execution_lease(stream)
    assert not worker.requests


@pytest.mark.parametrize('kind', ['workspace', 'build', 'execution', 'continuation'])
def test_busy_permission_chat_saves_nothing_then_grants_and_dispatches_under_one_lease(tmp_path, monkeypatch, kind):
    env = setup_task(tmp_path, monkeypatch)
    fabric = env.fabric
    stream = session_stream_id(env.owner.session)
    monkeypatch.setattr('agent_rocko.model_harness_runtime.CHAT_LEASE_WAIT_SECONDS', 0.0)  # Refuse at once here.
    executor = _Executor('owner.fixture', 'owner-model', 'Task accepted.', 18003)
    monkeypatch.setattr(fabric, '_capsule_model_executor', lambda *a, **k: executor)
    if kind == 'execution':
        # Full auto owns an 1800-second task allowance; use the matching real lease.
        fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    authority = (env.auth if kind in {'workspace', 'continuation'} else fabric.task_execution_authority
                 if kind == 'execution' else fabric.task_build_authority)
    options = ({'workspace_task':OPTIONS} if kind == 'workspace' else
               {'execution_policy':{'mode':'full_auto','max_effects':2}} if kind == 'execution' else
               {'isolated_builds':{'max_candidates':1}})
    if kind == 'continuation':
        options = {'workspace_task': {'continue_request_id': 'task'}}
    records = lambda: (authority._continuation_rows(env.owner, 'atomic-task') if kind == 'continuation'
                       else authority._records(env.owner, 'atomic-task'))
    body = dict(action='send', capsule_id='owner', request_id='atomic-task', prompt=PROMPT, stream=False, **options)
    context = ApplicationServiceContext('api', USER)
    with fabric.event_store.acquire_execution_lease(stream):
        busy = env.services.invoke('orchestrators.chat', context, body)
        assert not busy.ok and busy.status == 409 and 'active model executor' in busy.error_message
        assert not records()
        assert not executor.requests
    grant = authority.grant
    seen = []
    def grant_under_lease(*args, **kwargs):
        borrowed = kwargs['execution_lease']
        assert fabric.event_store.validate_execution_lease(borrowed, stream) is borrowed
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            fabric.event_store.acquire_execution_lease(stream)
        result = grant(*args, **kwargs)
        seen.append(result)
        return result
    monkeypatch.setattr(authority, 'grant', grant_under_lease)
    sent = env.services.invoke('orchestrators.chat', context, body)
    assert sent.ok, sent
    assert len(executor.requests) == 1 and len(seen) == 1
    grant_event = records()[0]
    user_event = next(e for e in fabric.event_store.read_correlation(stream, 'atomic-task') if e.event_type == 'chat.user.message')
    assert grant_event.sequence < user_event.sequence
    replay = env.services.invoke('orchestrators.chat', context, body)
    assert replay.ok and len(executor.requests) == 1
    assert records()[0] == grant_event
    with fabric.event_store.acquire_execution_lease(stream):
        pass
    assert env.broker.snapshot()['active_activity_count'] == env.broker.snapshot()['active_count'] == 0


def test_borrowed_lease_rejects_other_stream_store_and_closed_handle(tmp_path):
    store = HarnessEventStore(tmp_path/'one.sqlite3')
    other = HarnessEventStore(tmp_path/'other'/'two.sqlite3')
    with store.acquire_execution_lease('session/test') as lease:
        assert store.validate_execution_lease(lease, 'session/test') is lease
        with pytest.raises(ValueError, match='different stream'):
            store.validate_execution_lease(lease, 'session/other')
        with pytest.raises(ValueError, match='different event store'):
            other.validate_execution_lease(lease, 'session/test')
    with pytest.raises(ValueError, match='closed'):
        store.validate_execution_lease(lease, 'session/test')


def test_cancelled_admission_does_not_prepare_task_and_callback_failure_releases_lease(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, [])
    session = _session('cancelled-admission')
    called = []
    stop = threading.Event(); stop.set()
    with pytest.raises(ModelExecutionCancelled):
        runtime.chat(session, request_id='cancelled', prompt='Do work', cancellation=stop,
                     prepare_context=lambda lease: called.append(lease))
    assert not called and not worker.requests
    def fail(lease):
        called.append(lease)
        raise ValueError('invalid task permission')
    with pytest.raises(ValueError, match='invalid task permission'):
        runtime.chat(session, request_id='invalid', prompt='Do work', prepare_context=fail)
    with runtime.store.acquire_execution_lease(session_stream_id(session)):
        pass
    assert len(called) == 1 and not worker.requests
