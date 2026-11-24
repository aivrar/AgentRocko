"""Recall filters precede LIMIT and follow the actual checkpoint boundary."""
import hashlib
import json
import time

import pytest

from agent_rocko.context_checkpoint import build_verified_context_checkpoint
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.historical_archive import HistoricalRecallAuthority, HistoricalArchiveStaleCursor
from .test_conversation_branches import setup, seed


def recall(fabric):
    capsule = fabric._chat_capsule('rocko')
    value = fabric._chat_memory_context(capsule, 'What about Nebulacoral?', None)
    return [] if value is None else json.loads(value).get('history', [])


def test_recent_matches_cannot_hide_older_match_before_limit(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    old = seed(fabric, [('chat.user.message', 'Nebulacoral decision: preserve the original WAV. ' + 'details '*300)])[0]
    seed(fabric, [('chat.user.message', 'Nebulacoral recent') for _ in range(8)], key='recent')
    rows = recall(fabric)
    assert rows and rows[0]['event_hash'] == old.event_hash


def test_short_compacted_chat_recalls_omitted_middle_and_excludes_retained_and_tail(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    originals = seed(fabric, [('chat.user.message', ('Nebulacoral ' if i in (1,4) else 'Ordinary ')+('saved amber rule. ' if i == 1 else 'discussion ')+ 'x'*1100)
                              for i in range(5)])
    session = fabric._capsule_session('rocko')
    stream = session_stream_id(session)
    corpus = fabric.event_store.read_stream(stream)
    checkpoint = build_verified_context_checkpoint(corpus, checkpoint_id='recall-cutoff', capsule_id='rocko',
        operation_id=None, parent_checkpoint_id=None, created_at_ns=time.time_ns()+1,
        trigger='high_watermark', summary='', max_projected_bytes=1800,
        selected_event_ids=(originals[-1].event_id,))
    assert originals[1].event_id in checkpoint.omitted_event_ids
    gap = seed(fabric, [('chat.user.message', 'Nebulacoral complete tail before commit')], key='gap')
    fabric.context_checkpoints.commit(checkpoint, session=session, stream_kind='session',
        operation_id=None, command_id='recall-checkpoint')
    tail = seed(fabric, [('chat.user.message', 'Nebulacoral recent') for _ in range(5)], key='tail')
    rows = recall(fabric)
    assert rows and any('saved amber rule' in row['excerpt'] for row in rows)
    excluded = {message.source_event_hash for message in checkpoint.messages} | {e.event_hash for e in (*gap, *tail)}
    assert all(row['event_hash'] not in excluded for row in rows)


def test_unfiltered_archive_cursor_identity_remains_unchanged_and_filters_are_bound(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Nebulacoral '+str(i)) for i in range(6)])
    recall(fabric)  # No checkpoint and fewer than8: old eligibility remains.
    assert recall(fabric) == []
    session = fabric._capsule_session('rocko')
    stream = session_stream_id(session)
    from agent_rocko.historical_archive import default_chat_history_binding
    fabric.historical_archive.refresh(default_chat_history_binding(stream, 'rocko'))
    authority = HistoricalRecallAuthority('capsule/rocko', ('rocko',), (stream,))
    page = fabric.historical_archive.search('Nebulacoral', authority=authority, limit=1)
    old_material = {'query': 'Nebulacoral', 'capsule_ids': ['rocko'], 'stream_ids': [stream], 'event_types': []}
    expected = hashlib.sha256(json.dumps(old_material, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    assert page.query_sha256 == expected and page.next_cursor is not None
    assert fabric.historical_archive.search('Nebulacoral', authority=authority, limit=1,
        cursor=page.next_cursor).hits
    with pytest.raises(HistoricalArchiveStaleCursor):
        fabric.historical_archive.search('Nebulacoral', authority=authority, limit=1,
            before_sequence=9999, cursor=page.next_cursor)
