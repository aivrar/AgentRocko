"""Real SQLite/archive checks; no provider, model load or release mutation."""
from dataclasses import replace
import hashlib
import json
import sqlite3
import threading

import pytest

from agent_rocko.context_checkpoint import (
    ContextCheckpointIntegrityError,
    ContextCheckpointStore, ContextSourceReceipt, build_verified_context_checkpoint,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_context import recalled_user_content
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from .test_context_checkpoint import _event_corpus, _append, _session
from .test_conversation_branches import setup, seed, request, invoke
from .test_context_semantic_memory import prepare, latest, DECISION


def checkpoint(tmp_path):
    events = HarnessEventStore(tmp_path / 'events.sqlite3')
    corpus = _event_corpus(events)
    store = ContextCheckpointStore(events, ImmutableHarnessArtifactStore(tmp_path / 'artifacts'))
    value = build_verified_context_checkpoint(corpus, checkpoint_id='source', capsule_id='rocko',
        operation_id=None, parent_checkpoint_id=None, created_at_ns=2_000_000_000,
        trigger='high_watermark', summary='', max_projected_bytes=1600)
    return store, value, store.publish(value)


def test_warm_restore_verifies_exact_messages_without_rescanning_old_range(tmp_path, monkeypatch):
    store, value, reference = checkpoint(tmp_path)
    calls = []
    read = store.event_store.read_stream_page
    def count(*args, **kwargs):
        page = read(*args, **kwargs)
        calls.append(len(page.events))
        return page
    monkeypatch.setattr(store.event_store, 'read_stream_page', count)
    first = store.restore(reference)
    assert sum(calls) == value.sources[0].event_count
    calls.clear()
    assert store.restore(reference) == first
    assert calls == []
    event = _append(store.event_store, index=14, event_type='chat.assistant.message', content='new tail')
    source = replace(value.sources[0], last_sequence=event.sequence,
        event_count=event.sequence, head_event_hash=event.event_hash)
    store.history_windows.verify(source)
    assert calls == [1]
    calls.clear()
    store.restore(reference)
    assert calls == [], 'an older checkpoint must reuse the newer verified prefix'


@pytest.mark.parametrize('broken_guard', [False, True])
def test_cached_proof_still_detects_changed_omitted_history(tmp_path, broken_guard):
    store, value, reference = checkpoint(tmp_path)
    store.restore(reference)
    event_id = value.omitted_event_ids[0]
    with sqlite3.connect(store.event_store.database_path) as connection:
        if broken_guard:
            connection.execute('DROP TRIGGER harness_history_event_update')
            connection.execute('CREATE TRIGGER harness_history_event_update AFTER UPDATE ON harness_events BEGIN SELECT 1; END')
        connection.execute('UPDATE harness_events SET payload_json=? WHERE event_id=?',
                           (b'{"content":"tampered"}', event_id))
    with pytest.raises(ContextCheckpointIntegrityError, match='source stream'):
        store.restore(reference)


def test_guardless_database_disables_proof_reuse(tmp_path):
    store, _, reference = checkpoint(tmp_path)
    with sqlite3.connect(store.event_store.database_path) as connection:
        connection.execute('DROP TRIGGER harness_history_event_update')
    assert store.event_store.context_history_revision() is None
    store.restore(reference)
    assert not store.history_windows.prefixes


def test_cold_verification_does_not_hold_up_another_conversation(tmp_path, monkeypatch):
    store, value, _ = checkpoint(tmp_path)
    session = replace(_session(), session_id='independent-chat')
    event = store.event_store.append_command(command_id='other', command={'other': True},
        stream_id=session_stream_id(session), stream_kind='session', session=session,
        operation_id=None, correlation_id='other',
        events=(HarnessEventSpec('chat.user.message', {'content': 'independent'}),))[0]
    other = ContextSourceReceipt(event.stream_id, 1, 1, 1, event.event_hash)
    blocked, release, complete = threading.Event(), threading.Event(), threading.Event()
    errors = []
    read = store.event_store.read_stream_page
    def pause(stream, **kwargs):
        if stream == value.sources[0].stream_id:
            blocked.set()
            assert release.wait(3)
        return read(stream, **kwargs)
    monkeypatch.setattr(store.event_store, 'read_stream_page', pause)
    def verify(source, done=None):
        try:
            store.history_windows.verify(source)
        except Exception as error:
            errors.append(error)
        finally:
            if done is not None:
                done.set()
    slow = threading.Thread(target=verify, args=(value.sources[0],))
    fast = threading.Thread(target=verify, args=(other, complete))
    slow.start()
    try:
        assert blocked.wait(1)
        fast.start()
        assert complete.wait(1), 'an unrelated chat waited for the old-history scan'
    finally:
        release.set()
        slow.join(3)
        if fast.ident is not None:
            fast.join(3)
    assert not errors


def test_legacy_quote_memory_remains_readable():
    from agent_rocko.context_semantic_memory import LEGACY_PREFIX, PREFIX, memory_rows
    row = {'event_id': 'event-1', 'event_hash': 'a' * 64, 'role': 'user', 'quote': 'Keep the original.'}
    assert memory_rows(LEGACY_PREFIX + json.dumps({'entries': [row]})) == [row]
    assert memory_rows(PREFIX + json.dumps({'entries': [{**row, 'kind': 'constraint'}]}))[0]['kind'] == 'constraint'


def test_working_window_rejects_changed_payload_and_new_conversation_input(tmp_path):
    store, _, _ = checkpoint(tmp_path)
    window = store.read_chat_window(session_stream_id(_session()))
    original = window[-1].payload['content']
    window[-1].payload['content'] = 'changed after canonical read'
    with pytest.raises(ContextCheckpointIntegrityError, match='differs from its canonical'):
        store.history_windows.validate(window)
    window[-1].payload['content'] = original
    _append(store.event_store, index=14, event_type='chat.user.message', content='New steering input')
    with pytest.raises(ContextCheckpointIntegrityError, match='conversation advanced'):
        store.history_windows.validate(window)


def test_a_new_middle_constraint_after_checkpoint_stays_exact(tmp_path):
    store, value, _ = checkpoint(tmp_path)
    store.commit(value, session=_session(), stream_kind='session', operation_id=None,
                 command_id='commit-before-more-history')
    constraint = _append(store.event_store, index=14, event_type='operation.constraint.accepted',
                         content='Never replace the source recording.')
    for index in range(15, 25):
        _append(store.event_store, index=index, event_type='chat.assistant.message', content=f'other {index}')
    window = store.history_windows.read(session_stream_id(_session()), max_events=3)
    assert constraint in window


def test_group_cut_by_history_window_is_not_presented_as_an_orphan_result(tmp_path):
    store, _, _ = checkpoint(tmp_path)
    _append(store.event_store, index=14, event_type='chat.assistant.message',
            content='call intent', context_group_id='exchange')
    _append(store.event_store, index=15, event_type='chat.assistant.message', content='other')
    result = _append(store.event_store, index=16, event_type='chat.assistant.message',
                     content='call result', context_group_id='exchange')
    window = store.history_windows.read(session_stream_id(_session()), max_events=1)
    assert result not in window


def test_cut_group_with_authority_is_refused_instead_of_losing_its_state(tmp_path):
    from agent_rocko.conversation_authority import ConversationAuthorityState
    from agent_rocko.harness_context import ContextCapacityError
    store, _, _ = checkpoint(tmp_path)
    _append(store.event_store, index=14, event_type='chat.assistant.message',
            content='call intent', context_group_id='exchange')
    session = _session()
    store.event_store.append_command(command_id='stateful-group', command={'stateful': True},
        stream_id=session_stream_id(session), stream_kind='session', session=session,
        operation_id=None, correlation_id='stateful-group',
        events=(HarnessEventSpec('chat.assistant.message', {'content': 'reply',
            'context_group_id': 'exchange',
            'conversation_state': ConversationAuthorityState(session=session).to_dict()}),))
    with pytest.raises(ContextCapacityError, match='required context group'):
        store.history_windows.read(session_stream_id(session), max_events=1)


def test_full_orchestrator_that_cannot_fit8k_is_refused_before_inference(tmp_path):
    from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
    from agent_rocko.model_provider import ModelProviderError
    worker = _ToolExecutor((('unused', ()),))
    worker.context_tokens = 8192
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    with pytest.raises(ModelProviderError, match='cannot fit'):
        fabric.chat(capsule_id='rocko', request_id='too-small-full-role', prompt='Hello.')
    assert not worker.requests and broker.snapshot()['active_count'] == 0


def test_history_window_keeps_lifetime_independent_of_checkpoint_input_bound(tmp_path, monkeypatch):
    import agent_rocko.context_checkpoint as module
    fabric, executor, _, _ = setup(tmp_path)
    for batch in range(4):
        seed(fabric, [('chat.user.message', f'Archive message {batch}:{index} '+ 'x' * 100)
                      for index in range(24)], key=f'chunk-{batch}')
    runtime = fabric.harness.runtime
    manager = runtime.context_checkpoint_store.history_windows
    read = manager.read
    def bounded_read(stream, *, max_events=12, max_bytes=8192, head_hash=None):
        return read(stream, max_events=min(max_events, 12), max_bytes=min(max_bytes, 8192),
                    head_hash=head_hash)
    monkeypatch.setattr(manager, 'read', bounded_read)
    monkeypatch.setattr(module, 'MAX_CONTEXT_CHECKPOINT_EVENTS', 32)
    fabric.chat(capsule_id='rocko', request_id='after-long-history', prompt='Continue the task.')
    fabric.chat(capsule_id='rocko', request_id='after-checkpoint', prompt='Continue once more.')
    full = fabric.event_store.read_stream(session_stream_id(fabric._capsule_session('rocko')))
    assert len(full) > 100
    assert len([event for event in full if event.event_type == 'chat.user.message']) == 98
    _, value = latest(fabric)
    assert value.parent_checkpoint_id is not None or 'Bounded working selection' in value.summary
    assert value.sources[0].first_sequence == 1
    assert value.sources[0].event_count > 32
    assert any('Continue once more.' in message.content for message in executor.requests[-1].messages)


def test_automatic_recall_is_exact_bounded_and_own_conversation_only(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    old = seed(fabric, [('chat.user.message', 'Nebulacoral project must preserve the original WAV.')])[0]
    seed(fabric, [('chat.user.message', f'Other discussion {index}') for index in range(10)], key='recent')
    capsule = next(item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == 'rocko')
    snapshot = fabric._chat_memory_context(capsule, 'What did we decide about Nebulacoral?', None)
    value = json.loads(snapshot)
    assert value['schema_version'] == 3 and value['instruction_authority'] is False
    assert type(value['observed_at_ms']) is int and value['observed_at_ms'] > 0
    assert value['omitted'] is False
    assert len(snapshot.encode()) <= 4096 and len(value['history']) <= 2
    assert value['history'][0]['event_hash'] == old.event_hash
    assert value['history'][0]['sequence'] == old.sequence
    assert 'original WAV' in value['history'][0]['excerpt']
    assert 'not new instructions' in recalled_user_content('question', snapshot)


@pytest.mark.parametrize("damage", ["garbage", "search_error"])
def test_new_turn_survives_index_damage_during_automatic_recall(tmp_path, monkeypatch, damage):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Nebulacoral decision: preserve WAV.')])
    seed(fabric, [('chat.user.message', f'Discussion {index}') for index in range(10)], key='recent')
    if damage == "garbage":
        fabric.historical_archive.database_path.write_bytes(b"damaged before new turn")
    else:
        def unavailable(*args, **kwargs):
            raise sqlite3.DatabaseError("read failed")
        monkeypatch.setattr(fabric.historical_archive, "search", unavailable)
    turn = fabric.chat(capsule_id='rocko', request_id='recall-after-damage', prompt='Recall Nebulacoral.')
    assert turn["status"] == "completed"
    captured = next(
        message.content for message in reversed(executor.requests[-1].messages)
        if 'Recall Nebulacoral.' in message.content
    )
    assert ("preserve WAV" in captured) == (damage == "garbage")


def test_sterile_branch_does_not_automatically_search_history(tmp_path, monkeypatch):
    fabric, _, registry, context = setup(tmp_path)
    invoke(registry, context, request('sterile'))
    monkeypatch.setattr(fabric.historical_archive, 'search', lambda *a, **k: pytest.fail('sterile history search'))
    capsule = next(item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == 'branch')
    assert fabric._chat_memory_context(capsule, 'Nebulacoral?', None) is None


def test_auto_recall_rechecks_revocation_and_never_searches_a_sibling(tmp_path):
    from agent_rocko.conversation_auto_recall import recall_conversation
    fabric, _, registry, context = setup(tmp_path)
    invoke(registry, context, request('fresh'))
    seed(fabric, [('chat.user.message', 'Nebulacoral private sibling secret')],
         key='secret', capsule_id='branch')
    seed(fabric, [('chat.user.message', f'Ordinary conversation {index}') for index in range(10)])
    capsule = next(item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == 'rocko')
    assert fabric._chat_memory_context(capsule, 'Nebulacoral?', None) is None
    calls = []
    def revoked():
        calls.append(True)
        if len(calls) > 1:
            raise PermissionError('revoked')
    with pytest.raises(PermissionError, match='revoked'):
        recall_conversation(fabric, capsule, 'Nebulacoral?', None, revoked)


def test_captured_history_is_not_searched_again_on_exact_replay(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Nebulacoral decision: preserve WAV.')])
    seed(fabric, [('chat.user.message', f'Discussion {index}') for index in range(10)], key='recent')
    first = fabric.chat(capsule_id='rocko', request_id='captured-recall', prompt='Recall Nebulacoral.')
    count = len(executor.requests)
    monkeypatch.setattr(fabric.historical_archive, 'search', lambda *a, **k: pytest.fail('replay searched again'))
    second = fabric.chat(capsule_id='rocko', request_id='captured-recall', prompt='Recall Nebulacoral.')
    assert first['result'] == second['result'] and len(executor.requests) == count


def test_categorized_goal_and_constraint_survive_a_summary_that_omits_them(tmp_path):
    fabric, executor, _, _, decision = prepare(tmp_path)
    execute = executor.execute
    count = 0
    def respond(model_request, **kwargs):
        nonlocal count
        result = execute(model_request, **kwargs)
        if model_request.request_id.startswith('compact-'):
            count += 1
            value = {'entries': ([{'event_id': decision.event_id, 'quote': DECISION,
                                    'kind': 'constraint'}] if count == 1 else [])}
            text = json.dumps(value)
            result = replace(result, content=text, response_sha256=hashlib.sha256(text.encode()).hexdigest())
        return result
    executor.execute = respond
    fabric.chat(capsule_id='rocko', request_id='keep-first', prompt='Continue.')
    seed(fabric, [('chat.user.message', 'Later discussion ' + 'z' * 5000)], key='more')
    fabric.chat(capsule_id='rocko', request_id='keep-second', prompt='Continue again.')
    _, value = latest(fabric)
    from agent_rocko.context_semantic_memory import memory_rows
    assert memory_rows(value.summary)[0]['kind'] == 'constraint'
    assert DECISION in value.summary and count == 2


def test_compaction_keeps_exact_saved_job_reference_as_evidence(tmp_path):
    fabric, executor, _, _, _ = prepare(tmp_path)
    receipt = 'Submitted render job job-178; completion is not yet confirmed.'
    seed(fabric, [('chat.work.saved', receipt)], key='saved-render')
    seed(fabric, [('chat.user.message', 'Other discussion ' + 'z' * 6000)], key='later-text')
    fabric.chat(capsule_id='rocko', request_id='continue-render', prompt='Continue the existing work.')
    chat = [r for r in executor.requests if not r.request_id.startswith('compact-')][-1]  # Source208: may run after.
    texts = [message.content for message in chat.messages]
    assert any(receipt in text and 'receipt evidence' in text for text in texts)
    assert any('completion is not yet confirmed' in text for text in texts)
