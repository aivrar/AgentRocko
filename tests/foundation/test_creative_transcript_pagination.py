"""Concurrent creative checkpoints keep bounded transcript pages complete."""
import threading

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id, operation_stream_id
from agent_rocko.production_stage_notice import ProductionStageNotice, STAGE_EVENT
from .test_orchestrator_fabric import _capacity_fabric


def append(fabric, kind, request, payload):
    session = fabric._chat_capsule('rocko').session
    return fabric.event_store.append_command(command_id=kind + ':' + request, command=payload,
        stream_id=session_stream_id(session), stream_kind='session', session=session,
        operation_id=None, correlation_id=request, events=(HarnessEventSpec(kind, payload),))[0]


def in_background(call):
    # A concurrent writer: the store refuses writes on the thread that holds read_snapshot().
    result, errors = [], []
    def run():
        try:
            result.append(call())
        except BaseException as caught:
            errors.append(caught)
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(60)
    assert not worker.is_alive() and not errors, errors
    return result[0]


def test_older_page_forward_cursor_keeps_user_and_production_inputs_inside_late_turn(tmp_path):
    fabric, worker = _capacity_fabric(tmp_path)
    old = append(fabric, 'chat.user.message', 'old', {'content': 'Old creative task'})
    second = append(fabric, 'chat.user.message', 'second', {'content': 'New task'})
    session = fabric._chat_capsule('rocko').session
    payload = dict(schema_version=1, production_id='story', owner_capsule_id='rocko', root_id='bounded-root',
        occurrence_id='a'*64, state='awaiting_review', snapshot={})
    event = fabric.event_store.append_command(command_id='stage-fixture', command=payload,
        stream_id=operation_stream_id(session, 'stage-fixture'), stream_kind='operation', session=session,
        operation_id='stage-fixture', correlation_id='story', events=(HarnessEventSpec(STAGE_EVENT, payload),))[0]
    notice = ProductionStageNotice(event=event)
    append(fabric, 'chat.notification.message', notice.request_id, {'content': notice.content})
    append(fabric, 'chat.user.message', 'third', {'content': 'Another new task'})
    terminal = append(fabric, 'model.execution.cancelled', 'old', {})
    before = fabric.transcript(capsule_id='rocko', before_sequence=second.sequence, limit=1)
    assert before['turns'][0]['first_sequence'] == old.sequence
    assert before['turns'][0]['last_sequence'] == terminal.sequence
    assert before['newer_after_sequence'] == second.sequence - 1
    seen = []
    page = before
    for _ in range(5):
        if not page['has_newer']:
            break
        page = fabric.transcript(capsule_id='rocko', after_sequence=page['newer_after_sequence'], limit=1)
        seen.extend(t['request_id'] for t in page['turns'])
    assert seen[:3] == ['second', notice.request_id, 'third']
    assert not page['has_newer']
    assert worker.requests == []


def test_snapshot_defers_terminal_append_while_correlations_are_projected(tmp_path, monkeypatch):
    fabric, worker = _capacity_fabric(tmp_path)
    initial = append(fabric, 'chat.user.message', 'racing', {'content': 'Finish the saved media'})
    read = fabric.event_store.read_correlations
    appended = []
    def racing(stream, requests, **kwargs):
        if 'racing' in requests and not appended:
            appended.append(in_background(lambda: append(fabric, 'model.execution.cancelled', 'racing', {})))
        return read(stream, requests, **kwargs)
    monkeypatch.setattr(fabric.event_store, 'read_correlations', racing)
    page = fabric.transcript(capsule_id='rocko', limit=1)
    assert page['turns'][0]['last_sequence'] == initial.sequence
    assert (page['stream_sequence'], page['stream_head_sha256']) == (initial.sequence, initial.event_hash)
    refreshed = fabric.transcript(capsule_id='rocko', limit=1)
    assert refreshed['turns'][0]['last_sequence'] == appended[0].sequence
    assert (refreshed['stream_sequence'], refreshed['stream_head_sha256']) == (appended[0].sequence, appended[0].event_hash)
    assert worker.requests == []


@pytest.mark.parametrize('forward', [False, True])
@pytest.mark.parametrize('notification', [False, True])
def test_tail_head_cannot_hide_a_terminal_input_added_at_descriptor_read(tmp_path, monkeypatch, forward, notification):
    fabric, worker = _capacity_fabric(tmp_path)
    append(fabric, 'chat.user.message', 'old', {'content': 'Old creative task'})
    append(fabric, 'model.execution.cancelled', 'old', {})
    read = fabric.event_store.read_stream_head
    late = []
    def add_late():
        request, content = 'late', 'New user task'
        if notification:
            session = fabric._chat_capsule('rocko').session
            payload = dict(schema_version=1, production_id='story', owner_capsule_id='rocko',
                root_id='bounded-root', occurrence_id='b'*64, state='awaiting_review', snapshot={})
            event = fabric.event_store.append_command(command_id='late-stage-fixture', command=payload,
                stream_id=operation_stream_id(session, 'late-stage-fixture'), stream_kind='operation',
                session=session, operation_id='late-stage-fixture', correlation_id='story',
                events=(HarnessEventSpec(STAGE_EVENT, payload),))[0]
            notice = ProductionStageNotice(event=event)
            request, content = notice.request_id, notice.content
        late.append(append(fabric, 'chat.notification.message' if notification else 'chat.user.message', request, {'content': content}))
        append(fabric, 'model.execution.cancelled', request, {})
    def racing(stream, *args, **kwargs):
        if not late:
            in_background(add_late)
        return read(stream, *args, **kwargs)
    monkeypatch.setattr(fabric.event_store, 'read_stream_head', racing)
    page = fabric.transcript(capsule_id='rocko', **({'after_sequence': 0} if forward else {}))
    assert late
    assert any(t['request_id'] == late[0].correlation_id for t in page['turns']) or page['stream_sequence'] < late[0].sequence
    assert all(t['last_sequence'] <= page['stream_sequence'] for t in page['turns'])
    assert worker.requests == []
