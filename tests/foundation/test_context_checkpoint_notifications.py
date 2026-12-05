"""Automatic checkpoints do not re-pin notifications whose turn already finished."""
from __future__ import annotations

import pytest

from agent_rocko.context_checkpoint import (
    CheckpointAwareContextProjector, build_verified_context_checkpoint, newest_checkpoint_commit,
)
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES
from .test_context_checkpoint import _session
from .test_priority_context_recovery import _store

STREAM = session_stream_id(_session())


def _turn(store, correlation_id, *specs, command_id=None):
    return store.append_command(
        command_id=command_id or f'cmd-{correlation_id}', command={'id': correlation_id},
        stream_id=STREAM, stream_kind='session', session=_session(),
        operation_id=None, correlation_id=correlation_id, events=specs)


def _notice(text):
    # Old notices are larger than any gap left by the small recent turns, so
    # only an explicit pin (not recency fill) could bring them back.
    return HarnessEventSpec('chat.notification.message', {'content': text + ' ' + 'n' * 600})


def _chatter(store, prefix, turns):
    for index in range(turns):
        _turn(store, f'{prefix}-{index}',
              HarnessEventSpec('chat.user.message', {'content': f'{prefix}-{index} ' + 'x' * 200}),
              HarnessEventSpec('chat.assistant.message', {'content': f'ok-{index} ' + 'y' * 200}))


def _history(store):
    """Unanswered notice and receipts first, then two newer answered notices."""
    pending = _turn(store, 'n-pending', _notice('PENDING-NOTICE'))[0]
    work = _turn(store, 'saved-1', HarnessEventSpec('chat.work.saved', {'content': 'WORK-RECEIPT ' + 'w' * 600}))[0]
    replied = _turn(store, 'n-replied', _notice('REPLIED-NOTICE'),
                    HarnessEventSpec('chat.assistant.message', {'content': 'Reported it.'}))[0]
    completed = _turn(store, 'n-completed', _notice('ROLLBACK-NOTICE'),
                      HarnessEventSpec('model.execution.completed', {'provider_id': 'fake'}))[0]
    _chatter(store, 'pad', 30)
    return pending, work, replied, completed


def _contents(projection):
    return '\n'.join(message.content for message in projection.messages)


def _parent(events, checkpoints, notice, *, required_event_ids=()):
    ordered = events.read_stream(STREAM)
    checkpoint = build_verified_context_checkpoint(
        ordered, checkpoint_id='notice-parent', capsule_id='rocko', operation_id=None,
        parent_checkpoint_id=None, created_at_ns=ordered[-1].occurred_at_ns + 1,
        trigger='manual', summary='', max_projected_bytes=8192,
        required_event_ids=required_event_ids,
        selected_event_ids=(notice.event_id,), retain_recent=False)
    return checkpoints.commit(checkpoint, session=_session(), stream_kind='session',
                              operation_id=None, command_id='commit-notice-parent')


def _current_chat(events):
    return _turn(events, 'current',
                 HarnessEventSpec('chat.user.message', {'content': 'CURRENT unrelated request'}),
                 HarnessEventSpec('model.execution.started', {'provider_id': 'fake'}))[0]


def test_answered_notice_in_parent_is_evicted_below_checkpoint_thresholds(tmp_path):
    events, checkpoints = _store(tmp_path)
    notice = _turn(events, 'notice', _notice('PARENT-NOTICE'))[0]
    parent = _parent(events, checkpoints, notice)
    reply = _turn(events, 'notice', HarnessEventSpec('chat.assistant.message', {'content': 'Reported.'}),
                  command_id='notice-reply')[0]
    current = _current_chat(events)
    window = checkpoints.read_chat_window(STREAM)
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    original = projector(window)
    assert notice.event_id in original.selected_event_ids
    assert original.projected_bytes * 4 < projector.max_bytes * 3
    assert len(original.messages) * 4 < CHAT_HISTORY_MAX_MESSAGES * 3

    projected = projector.project_chat(window, session=_session(), request_id='current')

    assert {reply.event_id, current.event_id} <= set(projected.selected_event_ids)
    assert notice.event_id not in projected.selected_event_ids
    assert 'PARENT-NOTICE' not in _contents(projected)
    assert newest_checkpoint_commit(events.read_stream(STREAM)).sequence > parent.event.sequence
    assert notice.event_id in projected.loss_receipt.omitted_event_ids


def test_replacement_preserves_a_notice_group_required_by_the_parent(tmp_path):
    events, checkpoints = _store(tmp_path)
    grouped, anchor = _turn(
        events, 'required-notice',
        HarnessEventSpec('chat.notification.message', {'content': 'Keep the group.', 'context_group_id': 'required'}),
        HarnessEventSpec('chat.user.message', {'content': 'Required group anchor', 'context_group_id': 'required'}))
    _parent(events, checkpoints, grouped, required_event_ids=(anchor.event_id,))
    _turn(events, 'required-notice', HarnessEventSpec('model.execution.completed', {'provider_id': 'fake'}),
          command_id='required-notice-completed')
    stale = _turn(events, 'optional-notice', _notice('DROP-OPTIONAL'),
                  HarnessEventSpec('model.execution.completed', {'provider_id': 'fake'}))[0]
    _current_chat(events)
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)

    projected = projector.project_chat(checkpoints.read_chat_window(STREAM), session=_session(), request_id='current')

    assert {grouped.event_id, anchor.event_id} <= set(projected.selected_event_ids)
    assert set(projected.loss_receipt.omitted_event_ids) == {stale.event_id}


@pytest.mark.parametrize('terminal_type', ['chat.assistant.message', 'model.execution.completed'])
def test_bounded_window_looks_up_notice_answer_outside_selection(tmp_path, terminal_type):
    events, checkpoints = _store(tmp_path)
    notice, answer = _turn(events, 'notice', _notice('ARCHIVED-ANSWER-NOTICE'),
                           HarnessEventSpec(terminal_type, {'content': 'Reported.', 'provider_id': 'fake'}))
    _parent(events, checkpoints, notice)
    _chatter(events, 'later', 1)
    _current_chat(events)
    window = checkpoints.history_windows.read(STREAM, max_events=2)
    assert window.truncated and notice in window and answer not in window
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)

    projected = projector.project_chat(window, session=_session(), request_id='current')

    assert notice.event_id not in projected.selected_event_ids
    assert 'ARCHIVED-ANSWER-NOTICE' not in _contents(projected)


def test_recency_fill_omits_answered_notice_even_with_room(tmp_path):
    events, checkpoints = _store(tmp_path)
    long_message = _turn(events, 'long', HarnessEventSpec('chat.user.message', {'content': 'x' * 6400}))[0]
    notice, reply = _turn(events, 'notice',
                          HarnessEventSpec('chat.notification.message', {'content': 'SMALL-NOTICE'}),
                          HarnessEventSpec('chat.assistant.message', {'content': 'Reported.'}))
    current = _current_chat(events)
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    ordered = events.read_stream(STREAM)
    assert projector(ordered).projected_bytes * 4 >= projector.max_bytes * 3

    projected = projector.project_chat(ordered, session=_session(), request_id='current')

    assert {reply.event_id, current.event_id} <= set(projected.selected_event_ids)
    assert notice.event_id not in projected.selected_event_ids
    assert projected.projected_bytes < 4096
    assert set(projected.loss_receipt.omitted_event_ids) == {long_message.event_id, notice.event_id}


def test_answer_lookup_cannot_use_evidence_after_the_window_head(tmp_path):
    events, checkpoints = _store(tmp_path)
    notice = _turn(events, 'notice', _notice('UNANSWERED-AT-HEAD'))[0]
    _current_chat(events)
    window = checkpoints.read_chat_window(STREAM)
    answer = _turn(events, 'notice', HarnessEventSpec('model.execution.completed', {'provider_id': 'fake'}),
                   command_id='later-completion')[0]
    assert answer.sequence > window.sources[0].last_sequence and notice in window
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)

    assert projector._answered_notice_ids(
        window, None, stream_id=STREAM, request_id='current', window=window) == set()


def test_answered_notices_are_not_repinned_on_later_unrelated_turns(tmp_path):
    events, checkpoints = _store(tmp_path)
    pending, work, replied, completed = _history(events)
    _turn(events, 'current',
          HarnessEventSpec('chat.user.message', {'content': 'CURRENT unrelated request'}),
          HarnessEventSpec('model.execution.started', {'provider_id': 'fake'}))
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    projected = projector.project_chat(events.read_stream(STREAM), session=_session(),
                                       request_id='current')
    selected = set(projected.selected_event_ids)
    text = _contents(projected)
    assert {pending.event_id, work.event_id} <= selected
    assert 'PENDING-NOTICE' in text and 'WORK-RECEIPT' in text
    assert replied.event_id not in selected and completed.event_id not in selected
    assert 'REPLIED-NOTICE' not in text and 'ROLLBACK-NOTICE' not in text
    assert 'CURRENT unrelated request' in text


def test_active_notification_turn_is_retained_beside_unanswered_receipts(tmp_path):
    events, checkpoints = _store(tmp_path)
    pending, work, replied, completed = _history(events)
    active = _turn(events, 'n-active', _notice('ACTIVE-NOTICE'))[0]
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    projected = projector.project_notification(events.read_stream(STREAM), session=_session(),
                                               request_id='n-active')
    selected = set(projected.selected_event_ids)
    text = _contents(projected)
    assert active.event_id in selected and 'ACTIVE-NOTICE' in text
    assert replied.event_id not in selected and completed.event_id not in selected
    assert 'ROLLBACK-NOTICE' not in text


def test_recent_result_receipts_are_still_pinned(tmp_path):
    events, checkpoints = _store(tmp_path)
    _history(events)
    receipts = _turn(events, 'receipts',
                     HarnessEventSpec('chat.runtime.result', {'content': 'RUNTIME-RECEIPT ' + 'r' * 600}),
                     HarnessEventSpec('chat.media.result', {'content': 'MEDIA-RECEIPT ' + 'm' * 600}))
    _chatter(events, 'later', 30)
    _turn(events, 'current',
          HarnessEventSpec('chat.user.message', {'content': 'CURRENT request'}),
          HarnessEventSpec('model.execution.started', {'provider_id': 'fake'}))
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=8192)
    projected = projector.project_chat(events.read_stream(STREAM), session=_session(),
                                       request_id='current')
    assert {item.event_id for item in receipts} <= set(projected.selected_event_ids)
    text = _contents(projected)
    assert 'RUNTIME-RECEIPT' in text and 'MEDIA-RECEIPT' in text
