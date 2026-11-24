"""Source274: New chat reads only the newest checkpoint commit inside its receipt, never every commit. The parent is
the same as a listed (whole-stream) build's across several commits, including an automatic commit after the newest
New chat, and the group fallback reads the messages plus that one commit."""
import time

from agent_rocko.context_checkpoint import OMISSION_MESSAGE_TYPES, build_verified_context_checkpoint
from agent_rocko.harness_event_store import session_stream_id

from .test_new_chat import NOTICE, start
from .test_new_chat_omission_rule import _add, _emitted, _load, _plain, _whole
from .test_conversation_branches import setup

COMMIT = "context.checkpoint.committed"


def _automatic(fabric, name):
    return fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id=name, trigger='high_watermark',
        summary=NOTICE, max_projected_bytes=128 * 1024, observed_at_ns=time.time_ns(), command_id=name,
        retain_recent=True)


def _history(fabric):
    """Several commits: two New chats, a chat after each, then an automatic commit after the newest New chat."""
    _plain(fabric)
    parents = []
    for number in (1, 2):
        parents.append(_load(fabric, start(fabric, number, retain_recent=False)).parent_checkpoint_id)
        fabric.chat(capsule_id='rocko', request_id=f'after-{number}', prompt=f'Turn after New chat {number}')
    parents.append(_load(fabric, _automatic(fabric, 'auto-1')).parent_checkpoint_id)
    fabric.chat(capsule_id='rocko', request_id='after-auto', prompt='Turn after the automatic commit')
    return parents


def test_the_parent_matches_a_listed_build_and_only_the_newest_commit_is_read(tmp_path, monkeypatch):
    runs = []
    for listed in (False, True):
        fabric, _, _, _ = setup(tmp_path / ('listed' if listed else 'rule'))
        if listed:  # The whole-stream read: every commit is read, as before Source272.
            fabric.context_checkpoints.history_windows.read_new_chat_input = lambda *a, **k: None
        parents = _history(fabric)
        store, typed, by_type = fabric.event_store, [], []
        of_types, by_type_read = store.read_stream_events_of_types, store.read_stream_events_by_type
        monkeypatch.setattr(store, 'read_stream_events_of_types',
                            lambda stream, types, **k: typed.append(set(types)) or of_types(stream, types, **k))
        monkeypatch.setattr(store, 'read_stream_events_by_type',
                            lambda stream, kind, **k: by_type.append((kind, k)) or by_type_read(stream, kind, **k))
        committed = _load(fabric, start(fabric, 3, retain_recent=False))
        parents.append(committed.parent_checkpoint_id)
        monkeypatch.undo()
        runs.append(parents)
        if not listed:
            assert committed.schema_version == 2
            assert typed and all(COMMIT not in kinds for kinds in typed)  # No commit is read by type range.
            reads = [(k.get('newest'), k.get('limit'), k.get('before_sequence')) for kind, k in by_type if kind == COMMIT]
            assert {(newest, limit) for newest, limit, _ in reads} == {(True, 1)}  # Only ever the newest one.
            # The New chat read takes the newest commit inside its receipt, never one appended past the head.
            assert (True, 1, committed.sources[0].last_sequence + 1) in reads
    assert runs[0] == runs[1]
    assert runs[0][-1] == 'auto-1'  # The newest commit, the automatic one after the newest New chat.


def test_the_group_fallback_reads_the_messages_and_one_commit_among_many(tmp_path, monkeypatch):
    fabric, _, _, _ = setup(tmp_path)
    _history(fabric)
    _add(fabric, 'group', [('operation.constraint.accepted', {'content': 'Grouped pin', 'context_group_id': 'g-1'}),
                           ('chat.user.message', {'content': 'Grouped turn', 'context_group_id': 'g-1'})])
    details = _emitted(fabric, monkeypatch)
    committed = _load(fabric, start(fabric, 3, retain_recent=False))
    stream = session_stream_id(fabric._capsule_session('rocko'))
    commits = [event for event in fabric.event_store.read_stream(stream) if event.event_type == COMMIT]
    assert len(commits) >= 3 and committed.parent_checkpoint_id == 'auto-1'
    assert details()['read_basis'] == 'message_events'
    assert any(item.content == 'Grouped turn' for item in committed.messages)
    whole = _whole(fabric, committed)
    assert committed.omitted_count == len(whole.omitted_event_ids)
    messages = fabric.event_store.count_stream_events_of_types(stream, OMISSION_MESSAGE_TYPES,
                                                             through_sequence=committed.sources[0].last_sequence)
    assert details()['read_event_count'] == messages + 1  # Every message, and one commit of the several.


def test_the_rule_artifact_equals_the_one_built_from_every_commit(tmp_path, monkeypatch):
    """On one history, the schema 2 artifact (kept ids, omission and its digest, receipt) is the same whether the read
    took the newest commit or every commit (Source272's read)."""
    fabric, _, _, _ = setup(tmp_path)
    _history(fabric)
    windows = fabric.context_checkpoints.history_windows
    stream = session_stream_id(fabric._capsule_session('rocko'))
    newest = windows.read_new_chat_input(stream, limit=1000)
    rows_of_types = windows._rows_of_types
    monkeypatch.setattr(fabric.event_store, 'read_stream_events_by_type', lambda *a, **k: ())
    monkeypatch.setattr(windows, '_rows_of_types', lambda s, types, source, limit: rows_of_types(
        s, tuple(sorted({*types, COMMIT})), source, limit))
    every = windows.read_new_chat_input(stream, limit=1000)
    monkeypatch.undo()
    assert sum(row.event_type == COMMIT for row in every.rows) >= 3
    assert sum(row.event_type == COMMIT for row in newest.rows) == 1
    assert (newest.receipt, newest.count, newest.basis) == (every.receipt, every.count, every.basis)

    def built(read):
        commit = max((row for row in read.rows if row.event_type == COMMIT), key=lambda row: row.sequence)
        return build_verified_context_checkpoint(read.rows, checkpoint_id='new-chat-x', capsule_id='rocko',
            operation_id=None, parent_checkpoint_id=commit.payload['checkpoint_id'], created_at_ns=1,
            trigger='manual', summary=NOTICE, max_projected_bytes=128 * 1024, retain_recent=False,
            source_receipts=(read.receipt,), new_chat=read).as_dict()
    first, second = built(newest), built(every)
    assert first['schema_version'] == 2 and first['parent_checkpoint_id'] == 'auto-1'
    assert first == second
