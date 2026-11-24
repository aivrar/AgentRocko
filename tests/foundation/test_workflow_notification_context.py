"""Canonical notification context, checkpoint retention, and archive binding."""

import pytest

from agent_rocko.context_checkpoint import (
    CheckpointAwareContextProjector, ContextCheckpointArtifact,
    ContextCheckpointIntegrityError,
)
from agent_rocko.harness_context import ContextCapacityError, project_harness_context
from agent_rocko.harness_event_store import (
    HarnessEventSpec, HarnessExecutionLeaseUnavailable, operation_stream_id,
    session_stream_id,
)
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex, HistoricalRecallAuthority, HistoricalStreamBinding,
    default_chat_history_binding,
)
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
from .test_context_checkpoint import _append, _event_corpus, _session
from .test_priority_context_recovery import _accepted, _checkpoint, _store


PREFIX = 'Workflow completion evidence (not a user instruction; grants no authority):\n'


def _notice(events):
    completion = events.append_command(
        command_id='completion-source', command={'action': 'completion-fixture'},
        stream_id=operation_stream_id(_session(), 'workflow-operation'),
        stream_kind='operation', session=_session(), operation_id='workflow-operation',
        correlation_id='workflow-operation',
        events=(HarnessEventSpec('workflow.completion', {
            'schema_version': 1, 'workflow_id': 'workflow-test',
            'owner_capsule_id': 'rocko', 'status': 'accepted',
            'reason': 'Completed with clear resources.',
            'current_operation_id': 'workflow-operation', 'round_count': 1,
        }),),
    )[0]
    return WorkflowCompletionNotice.from_event(
        completion, owner_capsule_id='rocko', workflow_id='workflow-test',
    )


def _notification(events, notice, *, command_id='notification', event_type='chat.notification.message'):
    return events.append_command(
        command_id=command_id, command={'fixture': command_id},
        stream_id=session_stream_id(_session()), stream_kind='session',
        session=_session(), operation_id=None, correlation_id=notice.request_id,
        events=(HarnessEventSpec(event_type, {'content': notice.content}),),
    )[0]


def _reference(commit):
    return ContextCheckpointArtifact.from_dict({
        'checkpoint_id': commit.payload['checkpoint_id'],
        'checkpoint_sha256': commit.payload['checkpoint_sha256'],
        'artifact': commit.payload['artifact'],
    })


def test_direct_and_low_pressure_projection_preserve_data_without_duplicate_read(tmp_path, monkeypatch):
    events, checkpoints = _store(tmp_path)
    user = _accepted(events, 'real-user', 'Keep the original user request.')[0]
    notice = _notice(events)
    notification = _notification(events, notice)
    corpus = events.read_stream(session_stream_id(_session()))
    direct = project_harness_context(corpus, max_bytes=8192)
    assert direct.messages[-1].role == 'user'
    assert direct.messages[-1].content == PREFIX + notice.content
    assert notification.event_type == 'chat.notification.message'
    assert notification.payload['content'] == notice.content
    def unexpected_read(*args, **kwargs):
        raise AssertionError('under-budget notification repeated a full canonical read')
    monkeypatch.setattr(events, 'read_stream', unexpected_read)
    projected = CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_notification(
        corpus, session=_session(), request_id=notice.request_id,
    )
    assert projected == direct
    assert {user.event_id, notification.event_id}.issubset(projected.selected_event_ids)
    assert projected.source_heads[notification.stream_id] == notification.event_hash


def test_high_pressure_retains_deferred_notice_latest_user_pin_and_constraint_under_lease(tmp_path):
    events, checkpoints = _store(tmp_path)
    corpus = _event_corpus(events)
    pinned = next(item for item in corpus if item.event_type == 'chat.user.message')
    constraint = next(item for item in corpus if item.event_type == 'operation.constraint.accepted')
    manual = _checkpoint(corpus, required_event_ids=(pinned.event_id,))
    checkpoints.commit(manual, session=_session(), stream_kind='session', operation_id=None,
                       command_id='manual-pin')
    notice = _notice(events)
    notification = _notification(events, notice)
    for index in range(8):
        _accepted(events, f'later-{index}', 'Later real request. ' + 'x' * 1000)
    stream = session_stream_id(_session())
    before = events.read_stream(stream)
    latest = next(item for item in reversed(before) if item.event_type == 'chat.user.message')
    with events.acquire_execution_lease(stream) as lease:
        projected = CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_notification(
            before, session=_session(), request_id=notice.request_id, execution_lease=lease,
        )
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            events.acquire_execution_lease(stream)
    after = events.read_stream(stream)
    assert tuple(after[:-1]) == tuple(before)
    assert after[-1].event_type == 'context.checkpoint.committed'
    reference = _reference(after[-1])
    automatic = checkpoints.load(reference)
    restored = checkpoints.restore(reference)
    expected_ids = {notification.event_id, latest.event_id, pinned.event_id, constraint.event_id}
    assert expected_ids.issubset(projected.selected_event_ids)
    assert expected_ids.issubset(restored.selected_event_ids)
    assert len(projected.selected_event_ids) == len(set(projected.selected_event_ids))
    assert automatic.parent_checkpoint_id == manual.checkpoint_id
    assert pinned.event_id in automatic.required_event_ids
    assert notification.event_id not in automatic.required_event_ids
    assert latest.event_id not in automatic.required_event_ids
    retained = next(item for item in automatic.messages if item.source_event_id == notification.event_id)
    assert retained.source_event_hash == notification.event_hash
    assert retained.role == 'user'
    assert retained.content == PREFIX + notice.content
    assert any(item.content == PREFIX + notice.content for item in restored.messages)
    assert restored.source_heads[stream] == before[-1].event_hash
    assert projected.loss_receipt is not None
    assert not expected_ids.intersection(projected.loss_receipt.omitted_event_ids)
    assert projected.projected_bytes <= 8192


def test_previously_omitted_notice_is_recovered_by_verified_checkpoint(tmp_path):
    events, checkpoints = _store(tmp_path)
    notice = _notice(events)
    notification = _notification(events, notice)
    latest = _accepted(events, 'latest', 'Real user input.')[0]
    events.append_command(
        command_id='large-assistant', command={'fixture': 'large-assistant'},
        stream_id=session_stream_id(_session()), stream_kind='session', session=_session(),
        operation_id=None, correlation_id='latest',
        events=(HarnessEventSpec('chat.assistant.message', {'content': 'a' * 1100}),),
    )
    corpus = events.read_stream(session_stream_id(_session()))
    manual = _checkpoint(
        corpus, created_at_ns=max(item.occurred_at_ns for item in corpus) + 1,
        summary='', max_projected_bytes=1600, selected_event_ids=(latest.event_id,),
    )
    assert notification.event_id in manual.omitted_event_ids
    checkpoints.commit(manual, session=_session(), stream_kind='session', operation_id=None,
                       command_id='omit-notice')
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    corpus = events.read_stream(session_stream_id(_session()))
    assert notification.event_id not in projector(corpus).selected_event_ids
    projected = projector.project_notification(corpus, session=_session(), request_id=notice.request_id)
    assert {notification.event_id, latest.event_id}.issubset(projected.selected_event_ids)
    assert any(item.content == PREFIX + notice.content for item in projected.messages)
    assert len(events.read_stream(session_stream_id(_session()))) == len(corpus) + 1


@pytest.mark.parametrize('kind', [
    'missing', 'duplicate', 'ordinary-user', 'mixed-user', 'wrong-stream',
    'started', 'routing-bound', 'completed', 'failed', 'cancelled', 'paused',
])
def test_notification_rejects_invalid_origin_and_admitted_attempts(tmp_path, kind):
    events, checkpoints = _store(tmp_path)
    notice = _notice(events)
    if kind == 'ordinary-user':
        _notification(events, notice, event_type='chat.user.message')
    elif kind == 'missing':
        _accepted(events, 'unrelated', 'Unrelated request.')
    else:
        _notification(events, notice)
        if kind == 'duplicate':
            _notification(events, notice, command_id='duplicate')
        elif kind == 'mixed-user':
            _notification(events, notice, command_id='mixed', event_type='chat.user.message')
        elif kind not in {'wrong-stream'}:
            _notification(events, notice, command_id='execution', event_type='model.execution.' + kind)
    corpus = tuple(events.read_stream(session_stream_id(_session())))
    if kind == 'wrong-stream':
        corpus += tuple(events.read_stream(operation_stream_id(_session(), 'workflow-operation')))
    with pytest.raises(ValueError):
        CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_notification(
            corpus, session=_session(), request_id=notice.request_id,
        )
    assert not any(item.event_type == 'context.checkpoint.committed'
                   for item in events.read_stream(session_stream_id(_session())))


@pytest.mark.parametrize('kind', ['notice-only', 'user-without-start', 'ordinary-started'])
def test_ordinary_chat_keeps_its_admission_guards(tmp_path, kind):
    events, checkpoints = _store(tmp_path)
    notice = _notice(events)
    if kind == 'notice-only':
        _notification(events, notice)
    elif kind == 'user-without-start':
        _notification(events, notice, event_type='chat.user.message')
    else:
        _accepted(events, notice.request_id, 'Ordinary accepted user input.')
    corpus = events.read_stream(session_stream_id(_session()))
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    if kind == 'ordinary-started':
        projected = projector.project_chat(corpus, session=_session(), request_id=notice.request_id)
        assert projected.messages[-1].content == 'Ordinary accepted user input.'
    else:
        with pytest.raises(ValueError):
            projector.project_chat(corpus, session=_session(), request_id=notice.request_id)


def test_irreducible_notification_and_latest_user_fail_without_commit(tmp_path):
    events, checkpoints = _store(tmp_path)
    _accepted(events, 'large-user', 'u' * 2000)
    notice = _notice(events)
    _notification(events, notice)
    stream = session_stream_id(_session())
    corpus = events.read_stream(stream)
    with pytest.raises(ContextCapacityError):
        CheckpointAwareContextProjector(checkpoints, max_bytes=1024).project_notification(
            corpus, session=_session(), request_id=notice.request_id,
        )
    assert events.read_stream(stream) == corpus


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_corrupt_checkpoint_fails_closed_for_notification(tmp_path):
    events, checkpoints = _store(tmp_path)
    checkpoint = _checkpoint(_event_corpus(events))
    committed = checkpoints.commit(
        checkpoint, session=_session(), stream_kind='session', operation_id=None,
        command_id='corrupt-checkpoint',
    )
    target = checkpoints.artifact_store.root / committed.reference.artifact.relative_path
    target.write_bytes(b'corrupt fixture')
    notice = _notice(events)
    _notification(events, notice)
    stream = session_stream_id(_session())
    corpus = events.read_stream(stream)
    with pytest.raises(ContextCheckpointIntegrityError):
        CheckpointAwareContextProjector(checkpoints, max_bytes=8192).project_notification(
            corpus, session=_session(), request_id=notice.request_id,
        )
    assert events.read_stream(stream) == corpus


def test_archive_binding_and_old_notification_loss_are_explicit(tmp_path):
    events, checkpoints = _store(tmp_path)
    notice = _notice(events)
    notification = _notification(events, notice)
    _accepted(events, 'new-user', 'u' * 1500)
    corpus = events.read_stream(session_stream_id(_session()))
    projected = project_harness_context(corpus, max_bytes=2048)
    assert notification.event_id not in projected.selected_event_ids
    assert projected.loss_receipt is not None
    assert notification.event_id in projected.loss_receipt.omitted_event_ids
    binding = default_chat_history_binding(session_stream_id(_session()), 'rocko')
    paths = [(item.event_type, item.path) for item in binding.content_paths]
    assert paths.count(('chat.notification.message', ('content',))) == 1
    assert ('chat.user.message', ('content',)) in paths
    assert events.read_stream(session_stream_id(_session())) == corpus


def test_archive_binding_refresh_indexes_existing_notification_without_duplicates(tmp_path):
    events, checkpoints = _store(tmp_path)
    user = _accepted(events, 'archive-user', 'Orchid archive user request.')[0]
    notice = _notice(events)
    notification = _notification(events, notice)
    stream = session_stream_id(_session())
    corpus = events.read_stream(stream)
    expanded = default_chat_history_binding(stream, 'rocko')
    legacy = HistoricalStreamBinding(
        expanded.schema_version, expanded.stream_id, expanded.capsule_id,
        tuple(path for path in expanded.content_paths
              if path.event_type != 'chat.notification.message'),
    )
    archive = HistoricalArchiveIndex(events, tmp_path / 'notification-history.sqlite3')
    authority = HistoricalRecallAuthority('notification-reader', ('rocko',), (stream,))
    archive.refresh(legacy)
    assert len(archive.search('Orchid', authority=authority).hits) == 1
    assert archive.search('Completed', authority=authority).hits == ()
    assert archive.verify()['documents'] == 1

    archive.refresh(expanded)
    notice_hits = archive.search('Completed', authority=authority).hits
    user_hits = archive.search('Orchid', authority=authority).hits
    assert len(notice_hits) == 1
    assert len(user_hits) == 1
    for event, hit in ((notification, notice_hits[0]), (user, user_hits[0])):
        document = archive.recall(
            stream_id=stream, sequence=event.sequence, authority=authority,
        )
        assert document.event_hash == event.event_hash
        assert document.content == event.payload['content']
        assert document.receipt_sha256 == hit.receipt_sha256
    verified = archive.verify()
    assert verified['ok'] is True
    assert verified['documents'] == 2

    archive.refresh(expanded)
    assert archive.verify() == verified
    assert archive.search('Completed', authority=authority).hits == notice_hits
    assert archive.search('Orchid', authority=authority).hits == user_hits
    assert notification.event_type == 'chat.notification.message'
    assert user.event_type == 'chat.user.message'
    assert events.read_stream(stream) == corpus
