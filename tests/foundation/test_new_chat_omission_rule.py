"""Source272: a New chat checkpoint states its omission as a counted, versioned rule (schema 2) instead of listing
every omitted id. It keeps what the old build kept and counts what it left out. Without a message group it reads only
the required rows. The rule's meaning, count and digest are frozen in the checkpoint, and an empty id list still
reports its loss. Mixed parents work both ways, and a history change during the count fails closed. Auditor (a):
within one stream the newest commit is decided by sequence, and the New chat floor is the highest through_sequence."""
import hashlib
import json
import re
import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

import agent_rocko.context_checkpoint as checkpoints
from agent_rocko.context_checkpoint import (ContextCheckpointArtifact, ContextCheckpointIntegrityError,
                                            ContextSourceReceipt, NEW_CHAT_EVENT, NEW_CHAT_KEPT_EVENT_TYPES,
                                            VerifiedContextCheckpoint, build_verified_context_checkpoint,
                                            loss_recorded_by, merge_loss_receipts, newest_checkpoint_commit)
from agent_rocko.context_history_window import NewChatInput, new_chat_floor_mark
from agent_rocko.harness_context import ContextLossReceipt
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id

from .test_conversation_branches import seed, setup
from .test_new_chat import NOTICE, start


def _stream(fabric):
    return session_stream_id(fabric._capsule_session('rocko'))


def _add(fabric, key, specs):
    session = fabric._capsule_session('rocko')
    fabric.harness.runtime._ensure_session(session)
    fabric.event_store.append_command(command_id=key, command={'key': key}, stream_id=session_stream_id(session),
        stream_kind='session', session=session, operation_id=None, correlation_id=key,
        events=tuple(HarnessEventSpec(kind, payload) for kind, payload in specs))


def _plain(fabric):
    """A history with no message groups: the required rows alone are what a New chat keeps."""
    seed(fabric, [('chat.user.message', f'Plan {index}') for index in range(30)], key='plain')
    fabric.chat(capsule_id='rocko', request_id='turn-1', prompt='A real turn')
    _add(fabric, 'pin', [('operation.objective.accepted', {'content': 'Pinned objective'})])


def _load(fabric, result):
    return fabric.context_checkpoints.load(ContextCheckpointArtifact.from_dict(result['checkpoint']))


def _whole(fabric, committed):
    source = committed.sources[0]
    events = [event for event in fabric.event_store.read_stream(source.stream_id) if event.sequence <= source.last_sequence]
    return build_verified_context_checkpoint(
        events, checkpoint_id=committed.checkpoint_id, capsule_id=committed.capsule_id, operation_id=None,
        parent_checkpoint_id=committed.parent_checkpoint_id, created_at_ns=committed.created_at_ns,
        trigger=committed.trigger, summary=NOTICE, max_projected_bytes=128 * 1024, retain_recent=False)


def _emitted(fabric, monkeypatch):
    rows, emit = [], fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **row: rows.append(row) or emit(**row))
    return lambda: [row['details'] for row in rows
                    if row['event_type'] == 'orchestrator.context.checkpoint.committed'][-1]


def test_new_chat_reads_only_the_kept_rows_and_counts_the_rest(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    store, kinds = fabric.event_store, []
    original = store.read_stream_events_of_types
    monkeypatch.setattr(store, 'read_stream_events_of_types', lambda stream, types, **k: kinds.append(set(types))
                        or original(stream, types, **k))
    details = _emitted(fabric, monkeypatch)
    result = start(fabric, 1, retain_recent=False)
    committed = _load(fabric, result)
    whole = _whole(fabric, committed)
    assert committed.schema_version == 2 and committed.omitted_event_ids == () and committed.source_message_bytes is None
    assert [item.as_dict() for item in committed.messages] == [item.as_dict() for item in whole.messages]
    assert committed.omitted_count == len(whole.omitted_event_ids) >= 30
    assert result['omitted_message_count'] == committed.omitted_count
    assert kinds and all(item <= set(NEW_CHAT_KEPT_EVENT_TYPES) for item in kinds)
    assert details()['read_basis'] == 'required_events' and details()['read_event_count'] <= 3


def test_the_rule_is_frozen_in_the_checkpoint(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    result = start(fabric, 1, retain_recent=False)
    committed = _load(fabric, result)
    value = committed.as_dict()
    assert 'omitted_event_ids' not in value and value['omission']['rule_version'] == 1
    assert VerifiedContextCheckpoint.from_json(committed.to_json()) == committed
    monkeypatch.setattr(checkpoints, 'OMISSION_MESSAGE_TYPES', ('chat.user.message',))  # A later type change...
    assert _load(fabric, result) == committed  # ...leaves the stored meaning as it was.
    for key in ('count', 'message_types'):
        forged = json.loads(json.dumps(value))
        forged['omission'][key] = forged['omission'][key] + 1 if key == 'count' else ['chat.user.message']
        with pytest.raises(ValueError, match='omission rule'):
            VerifiedContextCheckpoint.from_dict(forged)
    listed = {**json.loads(json.dumps(value)), 'schema_version': 1}
    with pytest.raises(ValueError):
        VerifiedContextCheckpoint.from_dict(listed)


def test_an_empty_id_list_still_reports_the_loss(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    result = start(fabric, 1, retain_recent=False)
    committed = _load(fabric, result)
    loss = committed.loss_receipt
    assert loss is not None and loss.omitted_event_ids == () and loss.omitted_count == committed.omitted_count
    assert loss.rule_checkpoint_id == committed.checkpoint_id and 'omitted_event_ids' not in loss.compact()
    restored = fabric.context_checkpoints.restore(ContextCheckpointArtifact.from_dict(result['checkpoint']))
    assert restored.loss_receipt.omitted_count == committed.omitted_count
    fabric.chat(capsule_id='rocko', request_id='after', prompt='After the new chat')
    receipt = [event for event in fabric.event_store.read_stream(_stream(fabric))
               if event.event_type == 'model.execution.routing-bound'][-1].payload['context_receipt']['loss_receipt']
    assert receipt['omitted_count'] >= committed.omitted_count and 'omitted_event_ids' not in receipt


def test_mixed_parents_build_and_restore_both_ways(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    first = _load(fabric, start(fabric, 1))  # An ordinary (schema 1) checkpoint as the parent...
    assert first.schema_version == 1
    second = _load(fabric, start(fabric, 2, retain_recent=False))  # ...of a New chat (schema 2)...
    assert second.schema_version == 2 and second.parent_checkpoint_id == 'new-chat-1'
    fabric.chat(capsule_id='rocko', request_id='after', prompt='After the new chat')
    third = _load(fabric, start(fabric, 3))  # ...and the New chat as the parent of an ordinary one.
    assert third.schema_version == 1 and third.parent_checkpoint_id == 'new-chat-2'
    fabric.chat(capsule_id='rocko', request_id='later', prompt='Later')


def test_a_listed_loss_is_checked_against_a_rule_by_where_it_lies(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    prior = _load(fabric, start(fabric, 1, retain_recent=False))
    events = fabric.event_store.read_stream(_stream(fabric))
    kept = {item.source_event_id for item in prior.messages}
    inside = next(event for event in events if event.event_type == 'chat.user.message' and event.event_id not in kept)
    other = next(event for event in events if event.event_type == 'context.checkpoint.committed')

    def loss(*ids, rule=None):
        return ContextLossReceipt(omitted_event_ids=ids, omitted_sha256='0' * 64, reason='r',
                                  omitted_count=len(ids) + (5 if rule else 0), rule_checkpoint_id=rule)
    assert loss_recorded_by(loss(inside.event_id), prior, events)
    assert loss_recorded_by(loss(inside.event_id, rule=prior.checkpoint_id), prior, events)
    assert not loss_recorded_by(loss(inside.event_id, rule='another-checkpoint'), prior, events)
    assert not loss_recorded_by(loss(other.event_id), prior, events)  # Not a message type.
    assert not loss_recorded_by(loss(next(iter(kept))), prior, events)  # Kept, so not omitted.
    assert not loss_recorded_by(loss('unknown-event'), prior, events)  # Unresolved counts as new loss.


def test_merged_losses_keep_the_listed_hash_and_add_rule_counts():
    a = ContextLossReceipt(omitted_event_ids=('a', 'b'), omitted_sha256=hashlib.sha256(b'["a","b"]').hexdigest(),
                           reason='x')
    b = ContextLossReceipt(omitted_event_ids=('c',), omitted_sha256='1' * 64, reason='y')
    after = {'source_last': {'s': 3}, 'tail_events': [SimpleNamespace(event_id='c', stream_id='s', sequence=5)]}
    with pytest.raises(TypeError):
        merge_loss_receipts(a, b)  # Disjointness is checked, so the base's receipt end is required.
    with pytest.raises(ContextCheckpointIntegrityError, match='overlaps its base'):
        merge_loss_receipts(a, b, source_last={'s': 5}, tail_events=after['tail_events'])
    listed = merge_loss_receipts(a, b, **after)
    assert listed.omitted_event_ids == ('a', 'b', 'c') and listed.omitted_count == 3 and listed.rule_checkpoint_id is None
    assert listed.omitted_sha256 == hashlib.sha256(b'["a","b","c"]').hexdigest()
    rule = ContextLossReceipt(omitted_event_ids=(), omitted_sha256='2' * 64, reason='z', omitted_count=40,
                              rule_checkpoint_id='new-chat-1')
    merged = merge_loss_receipts(rule, b, **after)
    assert merged.omitted_count == 41 and merged.omitted_event_ids == ('c',) and merged.rule_checkpoint_id == 'new-chat-1'
    assert merged.omitted_sha256 not in {rule.omitted_sha256, b.omitted_sha256}
    assert merge_loss_receipts(None, None) is None
    with pytest.raises(ValueError):
        ContextLossReceipt(omitted_event_ids=('a',), omitted_sha256='0' * 64, reason='x', omitted_count=2)


def test_a_history_change_during_the_count_fails_closed(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    store = fabric.event_store
    original = store.count_stream_events_of_types

    def count_then_edit(*args, **kwargs):
        value = original(*args, **kwargs)
        with sqlite3.connect(store.database_path) as connection:
            connection.execute('UPDATE harness_events SET event_type=event_type WHERE rowid=(SELECT MIN(rowid) '
                               'FROM harness_events)')
        return value
    monkeypatch.setattr(store, 'count_stream_events_of_types', count_then_edit)
    with pytest.raises(ContextCheckpointIntegrityError, match='history changed while the checkpoint input was read'):
        start(fabric, 1, retain_recent=False)


def test_a_group_reads_every_message_and_must_match_the_count(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    _add(fabric, 'group', [('operation.constraint.accepted', {'content': 'Grouped pin', 'context_group_id': 'g-1'}),
                           ('chat.user.message', {'content': 'Grouped turn', 'context_group_id': 'g-1'})])
    details = _emitted(fabric, monkeypatch)
    committed = _load(fabric, start(fabric, 1, retain_recent=False))
    assert details()['read_basis'] == 'message_events'
    assert any(item.content == 'Grouped turn' for item in committed.messages)
    assert committed.omitted_count == len(_whole(fabric, committed).omitted_event_ids)
    store = fabric.event_store
    original = store.count_stream_events_of_types
    monkeypatch.setattr(store, 'count_stream_events_of_types', lambda *a, **k: original(*a, **k) + 1)
    with pytest.raises(ContextCheckpointIntegrityError, match='differ from their counted index'):
        start(fabric, 2, retain_recent=False)


def test_newest_commit_and_floor_follow_the_stream_not_the_clock(tmp_path):
    def commit(sequence, at, stream='s'):
        return SimpleNamespace(event_type='context.checkpoint.committed', stream_id=stream, sequence=sequence,
                               occurred_at_ns=at)
    late = commit(9, 100)  # Committed last, stamped with an early time.
    assert newest_checkpoint_commit([commit(5, 900), late]) is late
    across = [commit(5, 900, 'a'), commit(9, 100, 'b')]
    assert newest_checkpoint_commit(across) is across[0]  # No shared sequence: the times decide.
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    _add(fabric, 'marks', [(NEW_CHAT_EVENT, {'schema_version': 1, 'capsule_id': 'rocko', 'through_sequence': 20}),
                           (NEW_CHAT_EVENT, {'schema_version': 1, 'capsule_id': 'rocko', 'through_sequence': 12})])
    assert new_chat_floor_mark(fabric.event_store, _stream(fabric)).payload['through_sequence'] == 20


def test_typed_reads_use_one_index_range_per_type(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    store, stream = fabric.event_store, _stream(fabric)
    head = store.read_stream_page(stream, limit=1).stream_sequence
    every = store.read_stream(stream)
    types = {'chat.user.message', 'operation.objective.accepted', 'context.system'}
    page = store.read_stream_events_of_types(stream, types, after_sequence=3, before_sequence=head + 1, limit=7)
    expected = [event for event in every if event.event_type in types and event.sequence > 3][:7]
    assert [event.event_id for event in page] == [event.event_id for event in expected]
    assert store.count_stream_events_of_types(stream, types, through_sequence=head) == sum(
        event.event_type in types for event in every)
    with sqlite3.connect(store.database_path) as connection:
        plan = connection.execute('EXPLAIN QUERY PLAN SELECT COUNT(*) FROM harness_events WHERE stream_id=? AND '
                                  'event_type=? AND sequence<=?', (stream, 'chat.user.message', head)).fetchall()
    assert 'harness_events_stream_type_sequence' in str(plan)


def test_mixed_versions_give_the_model_what_an_all_listed_build_gives(tmp_path):
    """A v1 parent under a v2 New chat, and a v2 New chat under a v1 ordinary child: the model gets the same context
    as from the same history built with listed (v1) checkpoints only."""
    runs = []
    for listed in (False, True):
        fabric, executor, _, _ = setup(tmp_path / ('listed' if listed else 'rule'))
        if listed:  # The read that proves a rule is unavailable, so New chat lists its ids as before.
            fabric.context_checkpoints.history_windows.read_new_chat_input = lambda *a, **k: None
        _plain(fabric)
        contexts, versions = [], []
        start(fabric, 1)
        for number, retain, prompt in ((2, False, 'After the new chat'), (3, True, 'After the child')):
            versions.append(_load(fabric, start(fabric, number, retain_recent=retain)).schema_version)
            fabric.chat(capsule_id='rocko', request_id=f'after-{number}', prompt=prompt)
            contexts.append([
                (item.role, re.sub(
                    r'Installation birth: [0-9T:.+-]+Z',
                    'Installation birth: T',
                    re.sub(r'[0-9a-f]{64}', 'H', item.content),
                ))
                for item in executor.requests[-1].messages
            ])
        runs.append((versions, contexts))
    assert runs[0][0] == [2, 1] and runs[1][0] == [1, 1]
    assert runs[0][1] == runs[1][1]


def test_the_digest_preimage_is_fixed():
    receipt = ContextSourceReceipt('session/s', 1, 9, 9, 'a' * 64)
    omission = {'rule': 'unselected_messages_in_sources', 'rule_version': 1,
                'message_types': ['chat.user.message', 'context.system'], 'count': 7}
    preimage = ('{"domain":"ar.checkpoint.omission.rule.v1","omission":{"count":7,"message_types":'
                '["chat.user.message","context.system"],"rule":"unselected_messages_in_sources","rule_version":1},'
                '"selected_event_ids":["e1","e2"],"sources":[{"event_count":9,"first_sequence":1,"head_event_hash":"'
                + 'a' * 64 + '","last_sequence":9,"stream_id":"session/s"}]}')
    assert checkpoints.omission_digest(omission, (receipt,), ['e2', 'e1']) == hashlib.sha256(
        preimage.encode('utf-8')).hexdigest()


def test_a_bad_old_message_no_longer_blocks_a_new_chat(tmp_path):
    """Stated change: v1 validated every omitted message, so one empty old row failed New chat for good. A rule
    checkpoint never reads omitted rows, and an omitted message never reaches the model."""
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    _add(fabric, 'bad', [('chat.user.message', {'content': ''})])
    committed = _load(fabric, start(fabric, 1, retain_recent=False))
    assert committed.schema_version == 2
    with pytest.raises(ContextCheckpointIntegrityError, match="nonempty payload.content"):
        _whole(fabric, committed)


def test_the_builder_refuses_a_rule_it_cannot_prove(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    proved = fabric.context_checkpoints.history_windows.read_new_chat_input(_stream(fabric), limit=10_000)
    later = seed(fabric, [('chat.user.message', 'After the read')], key='later')[0]

    def build(new_chat, events=None, **options):
        return build_verified_context_checkpoint(
            proved.rows if events is None else events, checkpoint_id='c', capsule_id='rocko', operation_id=None,
            parent_checkpoint_id=None, created_at_ns=1, trigger='manual', summary=NOTICE,
            max_projected_bytes=128 * 1024, retain_recent=False, source_receipts=(proved.receipt,),
            new_chat=new_chat, **options)
    assert build(proved).schema_version == 2
    with pytest.raises(TypeError):
        NewChatInput(proved.rows, proved.receipt, proved.count, proved.basis)  # Only the read makes one.
    with pytest.raises(TypeError):
        build(SimpleNamespace(rows=proved.rows, receipt=proved.receipt, count=99, basis='hand-made'))
    wider = replace(proved, rows=(*proved.rows, later))
    with pytest.raises(ValueError, match='inside the receipt'):
        build(wider, events=wider.rows)  # A message past the receipt's last sequence.
    with pytest.raises(ValueError, match="exactly its read"):
        build(proved, events=(*proved.rows, later))
    with pytest.raises(ValueError, match='include every message'):
        build(replace(proved, count=0))
    with pytest.raises(ValueError, match='selects nothing explicitly'):
        build(proved, selected_event_ids=(proved.rows[0].event_id,))
    with pytest.raises(ValueError, match='reserved event/ prefix'):
        _add(fabric, 'claim', [('chat.user.message', {'content': 'x', 'context_group_id': 'event/' + later.event_id})])
        start(fabric, 9)


def test_without_a_revision_new_chat_stays_listed_end_to_end(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    _plain(fabric)
    monkeypatch.setattr(fabric.event_store, 'context_history_revision', lambda: None)
    result = start(fabric, 1, retain_recent=False)
    committed = _load(fabric, result)
    assert committed.schema_version == 1 and committed.omission is None and committed.omitted_event_ids
    assert result['omitted_message_count'] == len(committed.omitted_event_ids)
    monkeypatch.undo()
    fabric.chat(capsule_id='rocko', request_id='after', prompt='After the listed new chat')
