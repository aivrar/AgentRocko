"""Source268: New chat builds its checkpoint from the session's message events and checkpoint commits inside one
verified prefix, with the existing builder unchanged. It equals the whole-stream build (its parent found
independently), across pins sharing a group, recalled turns, a non-message head and a read of more than one page; it
never reads the whole stream; it reads the whole stream when no history revision can prove the typed rows complete;
and it fails closed when history changes during the read or a row of the prefix is missing."""
import json
import sqlite3

import pytest

from agent_rocko.context_checkpoint import (ContextCheckpointArtifact, ContextCheckpointIntegrityError,
                                            NEW_CHAT_INPUT_EVENT_TYPES, build_verified_context_checkpoint)
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStoreIntegrityError, session_stream_id

from .test_conversation_branches import seed, setup
from .test_new_chat import NOTICE, start

RECALL = json.dumps({'schema_version': 1, 'instruction_authority': False, 'records': []})


def _stream(fabric):
    return session_stream_id(fabric._capsule_session('rocko'))


def _add(fabric, key, specs):
    """Events with whole payloads (seed() writes content only)."""
    session = fabric._capsule_session('rocko')
    fabric.harness.runtime._ensure_session(session)
    fabric.event_store.append_command(command_id=key, command={'key': key}, stream_id=session_stream_id(session),
        stream_kind='session', session=session, operation_id=None, correlation_id=key,
        events=tuple(HarnessEventSpec(kind, payload) for kind, payload in specs))


def _equal(fabric, result):
    """The build from the whole stream up to the committed head, as before Source268, with the parent found
    independently: the newest checkpoint commit in that prefix."""
    committed = fabric.context_checkpoints.load(ContextCheckpointArtifact.from_dict(result['checkpoint']))
    source = committed.sources[0]
    events = [event for event in fabric.event_store.read_stream(source.stream_id)
              if event.sequence <= source.last_sequence]
    commits = [event for event in events if event.event_type == 'context.checkpoint.committed']
    parent = max(commits, key=lambda event: event.sequence).payload['checkpoint_id'] if commits else None
    whole = build_verified_context_checkpoint(
        events, checkpoint_id=committed.checkpoint_id, capsule_id=committed.capsule_id, operation_id=None,
        parent_checkpoint_id=parent, created_at_ns=committed.created_at_ns,
        trigger=committed.trigger, summary=NOTICE, max_projected_bytes=128 * 1024, retain_recent=False)
    assert committed.parent_checkpoint_id == parent
    if committed.omission is None:
        assert committed.as_dict() == whole.as_dict()
    else:  # Source272: the same checkpoint, its omission stated as a counted rule in place of the id list.
        assert [item.as_dict() for item in committed.messages] == [item.as_dict() for item in whole.messages]
        assert committed.sources == whole.sources and committed.required_event_ids == whole.required_event_ids
        assert committed.projected_message_bytes == whole.projected_message_bytes
        assert committed.omitted_count == len(whole.omitted_event_ids) and committed.source_message_bytes is None
    return committed


def _history(fabric):
    seed(fabric, [('chat.user.message', 'Old plan'), ('chat.assistant.message', 'Old answer')], key='one')
    fabric.chat(capsule_id='rocko', request_id='turn-1', prompt='First real turn')
    start(fabric, 1)  # An ordinary checkpoint between New chats.
    _add(fabric, 'two', [
        ('operation.objective.accepted', {'content': 'Pinned objective', 'context_group_id': 'group-1'}),
        ('chat.user.message', {'content': 'Grouped with the pin', 'context_group_id': 'group-1'}),
        ('chat.user.message', {'content': 'Recalled turn', 'memory_context': RECALL}),
        ('chat.notification.message', {'content': 'A notice'})])
    fabric.chat(capsule_id='rocko', request_id='turn-2', prompt='Second real turn')


def _emitted(fabric, monkeypatch):
    rows, emit = [], fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **row: rows.append(row) or emit(**row))
    return lambda: [row['details'] for row in rows
                    if row['event_type'] == 'orchestrator.context.checkpoint.committed'][-1]


def test_new_chat_equals_the_whole_stream_build_with_its_parent_found_independently(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    parents = []
    for number in (2, 3):
        _add(fabric, f'head-{number}', [('tool.invocation.accepted', {'content': 'not a message'})])  # Head.
        committed = _equal(fabric, start(fabric, number, retain_recent=False))
        parents.append(committed.parent_checkpoint_id)
        if number == 2:
            assert any(message.content == 'Grouped with the pin' for message in committed.messages)
        fabric.chat(capsule_id='rocko', request_id=f'after-{number}', prompt='After the new chat')
    assert parents == ['new-chat-1', 'new-chat-2']


def test_a_read_of_more_than_one_page_equals_the_whole_stream_build(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    for batch in range(44):  # A command holds at most 32 events.
        _add(fabric, f'many-{batch}', [('chat.user.message', {'content': f'Message {batch}-{index}'})
                                       for index in range(25)])
    details = _emitted(fabric, monkeypatch)
    _equal(fabric, start(fabric, 2, retain_recent=False))
    assert details()['read_basis'] == 'message_events' and details()['read_event_count'] > 1000


def test_new_chat_never_reads_the_whole_stream_and_records_its_basis(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)

    def whole(*_args, **_kwargs):
        raise AssertionError('New chat read the whole stream')
    monkeypatch.setattr(fabric.event_store, 'read_stream', whole)
    details = _emitted(fabric, monkeypatch)
    assert start(fabric, 2, retain_recent=False)['retained_message_count'] >= 1
    assert details()['read_basis'] == 'message_events' and details()['read_event_count'] > 0


def test_without_a_history_revision_new_chat_reads_the_whole_stream(tmp_path, monkeypatch):
    """Nothing proves a typed read complete without the revision, so the read is the one used before (cx19)."""
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    monkeypatch.setattr(fabric.event_store, 'context_history_revision', lambda: None)
    typed = []
    original = fabric.event_store.read_stream_events_of_types
    monkeypatch.setattr(fabric.event_store, 'read_stream_events_of_types',
                        lambda *a, **k: typed.append(a) or original(*a, **k))
    details = _emitted(fabric, monkeypatch)
    _equal(fabric, start(fabric, 2, retain_recent=False))
    assert details()['read_basis'] == 'whole_stream_no_revision' and not typed


def test_an_ordinary_checkpoint_still_reads_the_whole_stream(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    calls = []
    original = fabric.event_store.read_stream
    monkeypatch.setattr(fabric.event_store, 'read_stream', lambda *a, **k: calls.append(a) or original(*a, **k))
    details = _emitted(fabric, monkeypatch)
    start(fabric, 2)
    assert calls and details()['read_basis'] == 'whole_stream'


def test_an_empty_session_fails_the_same_way_on_both_reads(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    assert not fabric.event_store.read_stream(_stream(fabric))
    for number, retain in ((1, False), (2, True)):
        with pytest.raises(RuntimeError, match='capsule has no canonical context to checkpoint'):
            start(fabric, number, retain_recent=retain)


def test_a_history_change_during_the_read_fails_closed(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    store = fabric.event_store
    original = store.read_stream_events_of_types

    def read_then_edit(*args, **kwargs):
        page = original(*args, **kwargs)
        with sqlite3.connect(store.database_path) as connection:
            connection.execute('UPDATE harness_events SET event_type=event_type WHERE rowid=(SELECT MIN(rowid) '
                               'FROM harness_events)')
        return page
    monkeypatch.setattr(store, 'read_stream_events_of_types', read_then_edit)
    with pytest.raises(ContextCheckpointIntegrityError, match='history changed while the checkpoint input was read'):
        start(fabric, 2, retain_recent=False)


def test_a_missing_row_in_the_prefix_fails_closed(tmp_path):
    """The typed rows and their predecessors can all be intact while the prefix they sit in is not: a row between two
    non-message rows is missing. Only verifying the prefix catches it (the typed read checks each row's predecessor)."""
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    store = fabric.event_store
    rows = store.read_stream(_stream(fabric))
    inner = [event for event, after in zip(rows, rows[1:])
             if event.event_type not in NEW_CHAT_INPUT_EVENT_TYPES and after.event_type not in NEW_CHAT_INPUT_EVENT_TYPES]
    with sqlite3.connect(store.database_path) as connection:
        connection.execute('DELETE FROM harness_events WHERE event_id=?', (inner[len(inner) // 2].event_id,))
    with pytest.raises((ContextCheckpointIntegrityError, HarnessEventStoreIntegrityError)):
        start(fabric, 2, retain_recent=False)


def test_the_read_stops_past_its_bound(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _history(fabric)
    windows = fabric.context_checkpoints.history_windows
    events, source = windows.read_checkpoint_input(_stream(fabric), NEW_CHAT_INPUT_EVENT_TYPES, limit=10_000)
    assert source.first_sequence == 1 and source.event_count == source.last_sequence
    assert {event.event_type for event in events} <= NEW_CHAT_INPUT_EVENT_TYPES and len(events) > 3
    with pytest.raises(ValueError, match='bounded nonempty set'):
        windows.read_checkpoint_input(_stream(fabric), NEW_CHAT_INPUT_EVENT_TYPES, limit=3)
