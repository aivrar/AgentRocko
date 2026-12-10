"""Wave 16: archive and compaction dependability.

A tight compaction keeps the highest-priority verified quotes that fit instead of dropping all of them; a parent that
fell back to the plain notice no longer ends quote memory (the nearest verified ancestor within the same New chat is
carried); pre-compact auto-recall runs one any-word bm25 search and keeps up to three excerpts; Policy 84 points at
the saved archives; deferred execution-archive rows drain in small bounded passes on the maintenance tick.

Pure stdlib unittest; real event, artifact, checkpoint and archive stores.
"""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import execution_archive as execution_archive_module
from agent_rocko import task_execution_authorization as authorization
from agent_rocko.context_checkpoint import (
    AUTOMATIC_CHECKPOINT_NOTICE, NEW_CHAT_EVENT, CheckpointAwareContextProjector, ContextCheckpointArtifact,
    ContextCheckpointStore, build_verified_context_checkpoint,
)
from agent_rocko.context_semantic_memory import (
    PREFIX, encoded, memory_payload, memory_rows, memory_variants, trim_carried_memory, verify_rows,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.conversation_auto_recall import _STOP, recall_conversation
from agent_rocko.execution_archive import ExecutionArchiveIndex
from agent_rocko.execution_archive_sources import ExecutionArchiveBudgetExhausted, ExecutionArchiveIntegrityError
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex, HistoricalArchiveStaleCursor, HistoricalRecallAuthority, default_chat_history_binding,
)

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
SESSION = SessionIdentity(1, 'agent_rocko', 'build-1', 'instance-1', 'capsule-rocko')
STREAM = session_stream_id(SESSION)
KINDS = ('fact', None, 'pending', 'constraint', 'decision', 'completed')
TIER = {'pending': 0, 'constraint': 0, 'decision': 0, 'goal': 0, 'completed': 1, 'fact': 1}


def _tempdir():
    # SQLite handles of the real stores close with garbage collection; Windows cannot unlink them before that.
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class _Chat:
    """One real session stream with its checkpoint store."""

    def __init__(self, root):
        self.store = HarnessEventStore(Path(root) / 'events.sqlite3')
        self.checkpoints = ContextCheckpointStore(self.store, ImmutableHarnessArtifactStore(Path(root) / 'artifacts'))
        self.count = 0

    def add(self, event_type, payload, correlation=None):
        self.count += 1
        return self.store.append_command(
            command_id=f'w16-command-{self.count}', command={'index': self.count}, stream_id=STREAM,
            stream_kind='session', session=SESSION, operation_id=None,
            correlation_id=correlation or f'w16-correlation-{self.count}',
            events=(HarnessEventSpec(event_type, payload),))[0]

    def say(self, text, role='user'):
        return self.add('chat.user.message' if role == 'user' else 'chat.assistant.message', {'content': text})

    def commit(self, checkpoint_id, summary, parent_id=None):
        events = self.store.read_stream(STREAM)
        checkpoint = build_verified_context_checkpoint(
            events, checkpoint_id=checkpoint_id, capsule_id='rocko', operation_id=None,
            parent_checkpoint_id=parent_id, created_at_ns=max(item.occurred_at_ns for item in events) + 1,
            trigger='high_watermark', summary=summary, max_projected_bytes=120_000)
        self.checkpoints.commit(checkpoint, session=SESSION, stream_kind='session', operation_id=None,
                                command_id='commit-' + checkpoint_id)
        return checkpoint

    def request(self, request_id):
        self.add('chat.user.message', {'content': 'Please continue with the plan.'}, correlation=request_id)
        self.add('model.execution.started', {'request_id': request_id}, correlation=request_id)
        return self.store.read_stream(STREAM)

    def latest_checkpoint(self):
        commit = self.store.read_stream_events_by_type(STREAM, 'context.checkpoint.committed',
                                                       newest=True, limit=1)[0]
        return self.checkpoints.load(ContextCheckpointArtifact.from_dict(
            {key: commit.payload[key] for key in ('checkpoint_id', 'checkpoint_sha256', 'artifact')}))

    def by_id(self):
        return {item.event_id: item for item in self.store.read_stream(STREAM)}


def _quote_memory(events, kinds, quote_bytes):
    rows = []
    for event, kind in zip(events, kinds):
        row = {'event_id': event.event_id, 'event_hash': event.event_hash, 'role': 'user',
               'quote': event.payload['content'][:quote_bytes]}
        if kind is not None:
            row['kind'] = kind
        rows.append(row)
    return PREFIX + encoded({'entries': rows}), rows


def _expected_survivors(rows, count):
    drop = sorted(range(len(rows)), key=lambda index: (-TIER.get(rows[index].get('kind'), 2), index))
    return [rows[index] for index in sorted(set(range(len(rows))) - set(drop[:len(rows) - count]))]


# 1. Quote trimming ---------------------------------------------------------------------------------------------------

class QuoteTrimming(unittest.TestCase):
    def test_variants_keep_provenance_and_drop_narrative_then_lowest_priority_oldest(self):
        rows = [{'event_id': f'e{index}', 'event_hash': 'a' * 64, 'role': 'user', 'quote': f'quote {index}',
                 **({'kind': kind} if kind else {})} for index, kind in enumerate(KINDS)]
        summary = PREFIX + encoded({'entries': rows, 'prior_narrative': 'n' * 400, 'archive_scope': 'scope'})
        variants = list(memory_variants(summary))
        self.assertEqual(variants[0], summary)
        self.assertNotIn('prior_narrative', memory_payload(variants[1]))
        self.assertEqual(memory_rows(variants[1]), rows)
        self.assertEqual(memory_payload(variants[-1])['archive_scope'], 'scope')
        counts = [len(memory_rows(item)) for item in variants[1:]]
        self.assertEqual(counts, [6, 5, 4, 3, 2, 1])
        for item in variants[2:]:
            kept = memory_rows(item)
            self.assertEqual(kept, _expected_survivors(rows, len(kept)))
            self.assertTrue(all(row in rows for row in kept))
        self.assertEqual(memory_rows(variants[-1])[0]['kind'], 'decision')  # Newest of the top tier stays last.
        self.assertEqual(trim_carried_memory(summary, len(summary.encode())), summary)
        smallest = len(variants[-1].encode())
        self.assertEqual(trim_carried_memory(summary, smallest), variants[-1])
        self.assertIsNone(trim_carried_memory(summary, smallest - 1))
        self.assertEqual(list(memory_variants(AUTOMATIC_CHECKPOINT_NOTICE)), [AUTOMATIC_CHECKPOINT_NOTICE])

    def test_tight_compaction_keeps_the_highest_priority_quotes_that_fit(self):
        with _tempdir() as root:
            chat = _Chat(root)
            quoted = [chat.say(f'Fact {index}: ' + 'rule ' * 90) for index in range(6)]
            summary, rows = _quote_memory(quoted, KINDS, 360)
            parent = chat.commit('w16-parent', summary)
            for index in range(6):
                chat.say(f'Later discussion {index} ' + 'x' * 1500, role='assistant' if index % 2 else 'user')
            events = chat.request('w16-request')
            calls = []
            projector = CheckpointAwareContextProjector(chat.checkpoints, max_bytes=4096,
                summarize=lambda items, quote_parent, budget: calls.append(quote_parent) or None)
            projector.project_chat(events, session=SESSION, request_id='w16-request')
            checkpoint = chat.latest_checkpoint()
            kept = memory_rows(checkpoint.summary)
            self.assertIsNotNone(kept, 'a tight compaction fell back to the zero-quote notice')
            self.assertTrue(1 <= len(kept) < 6, len(kept))
            self.assertEqual(kept, _expected_survivors(rows, len(kept)))
            verify_rows(kept, chat.by_id())
            self.assertEqual(checkpoint.parent_checkpoint_id, parent.checkpoint_id)
            self.assertEqual([item.checkpoint_id for item in calls], [parent.checkpoint_id])


# 2. Ancestor recovery ------------------------------------------------------------------------------------------------

class AncestorQuoteRecovery(unittest.TestCase):
    def _chain(self, root, *, new_chat):
        chat = _Chat(root)
        quoted = [chat.say(f'Decision {index}: keep the original WAV files.') for index in range(3)]
        summary, rows = _quote_memory(quoted, ('decision', 'pending', 'constraint'), 200)
        grandparent = chat.commit('w16-grandparent', summary)
        if new_chat:
            through = max(item.last_sequence for item in grandparent.sources if item.stream_id == STREAM)
            chat.add(NEW_CHAT_EVENT, {'schema_version': 1, 'capsule_id': 'rocko', 'through_sequence': through})
        for index in range(3):
            chat.say(f'Middle {index} ' + 'y' * 1200)
        parent = chat.commit('w16-notice-parent', AUTOMATIC_CHECKPOINT_NOTICE, grandparent.checkpoint_id)
        for index in range(6):
            chat.say(f'Tail {index} ' + 'z' * 1500, role='assistant' if index % 2 else 'user')
        events = chat.request('w16-request')
        calls = []
        projector = CheckpointAwareContextProjector(chat.checkpoints, max_bytes=8192,
            summarize=lambda items, quote_parent, budget: calls.append((items, quote_parent)) or None)
        projector.project_chat(events, session=SESSION, request_id='w16-request')
        return chat, rows, grandparent, parent, calls

    def test_notice_parent_carries_the_verified_grandparent_quotes(self):
        with _tempdir() as root:
            chat, rows, grandparent, parent, calls = self._chain(root, new_chat=False)
            checkpoint = chat.latest_checkpoint()
            self.assertEqual(checkpoint.parent_checkpoint_id, parent.checkpoint_id)  # The chain is unchanged.
            self.assertEqual(memory_rows(checkpoint.summary), rows)
            verify_rows(memory_rows(checkpoint.summary), chat.by_id())
            (items, quote_parent), = calls
            self.assertEqual(quote_parent.checkpoint_id, grandparent.checkpoint_id)
            self.assertTrue({row['event_id'] for row in rows} <= {item.event_id for item in items})

    def test_the_walk_never_crosses_a_new_chat(self):
        with _tempdir() as root:
            chat, _, _, parent, calls = self._chain(root, new_chat=True)
            checkpoint = chat.latest_checkpoint()
            self.assertEqual(checkpoint.parent_checkpoint_id, parent.checkpoint_id)
            self.assertIsNone(memory_rows(checkpoint.summary))
            self.assertEqual(calls[0][1].checkpoint_id, parent.checkpoint_id)


# 3. Auto-recall ------------------------------------------------------------------------------------------------------

class AnyWordAutoRecall(unittest.TestCase):
    def _recall(self, root, *, new_chat_after_first):
        chat = _Chat(root)
        both = chat.say('The approval card layout needs a larger confirm button.')
        if new_chat_after_first:
            chat.add(NEW_CHAT_EVENT, {'schema_version': 1, 'capsule_id': 'rocko', 'through_sequence': both.sequence})
        single = [chat.say('The approval for the budget arrived from finance.'),
                  chat.say('A birthday card should go out on Friday morning.', role='assistant')]
        filler = chat.say('Something happened yesterday with the weather outside.')
        recent = [chat.say(f'Recent short note {index}') for index in range(7)]
        recent.append(chat.say('approval card recent duplicate'))
        fabric = SimpleNamespace(event_store=chat.store, context_checkpoints=chat.checkpoints, emitted=[],
                                 historical_archive=HistoricalArchiveIndex(chat.store, Path(root) / 'history.sqlite3'))
        fabric._emit = lambda **kwargs: fabric.emitted.append(kwargs)
        capsule = SimpleNamespace(capsule_id='rocko', session=SESSION)
        value = recall_conversation(fabric, capsule, 'What happened yesterday? Something about the approval card?',
                                    None, lambda: None)
        return value, both, single, filler, recent, fabric

    def test_filler_words_are_stopped_but_real_keywords_are_not(self):
        for word in ('yesterday', 'happened', 'something', 'about', 'today', 'things'):
            self.assertIn(word, _STOP)
        for word in ('approval', 'card', 'nebulacoral', 'lanterns'):
            self.assertNotIn(word, _STOP)

    def test_one_any_word_search_ranks_the_multi_keyword_message_first(self):
        with _tempdir() as root:
            value, both, single, filler, recent, fabric = self._recall(root, new_chat_after_first=False)
            self.assertEqual(fabric.emitted, [])
            self.assertLessEqual(len(value.encode()), 4096)
            history = json.loads(value)['history']
            self.assertEqual(len(history), 3)
            self.assertEqual(history[0]['event_hash'], both.event_hash)
            self.assertEqual({row['event_hash'] for row in history[1:]}, {item.event_hash for item in single})
            cutoff = min(item.sequence for item in recent)
            self.assertTrue(all(row['sequence'] < cutoff for row in history))
            self.assertNotIn(filler.event_hash, {row['event_hash'] for row in history})

    def test_new_chat_floor_still_hides_older_messages(self):
        with _tempdir() as root:
            value, both, single, _, _, _ = self._recall(root, new_chat_after_first=True)
            history = json.loads(value)['history']
            self.assertNotIn(both.event_hash, {row['event_hash'] for row in history})
            self.assertEqual({row['event_hash'] for row in history}, {item.event_hash for item in single})

    def test_three_excerpts_stay_within_four_kib(self):
        with _tempdir() as root:
            chat = _Chat(root)
            for index in range(4):
                chat.say(f'approval card long note {index} ' + 'w' * 2000)
            for index in range(8):
                chat.say(f'Recent short note {index}')
            fabric = SimpleNamespace(event_store=chat.store, context_checkpoints=chat.checkpoints,
                                     historical_archive=HistoricalArchiveIndex(chat.store, Path(root) / 'h.sqlite3'),
                                     _emit=lambda **kwargs: None)
            value = recall_conversation(fabric, SimpleNamespace(capsule_id='rocko', session=SESSION),
                                        'approval card', None, lambda: None)
            history = json.loads(value)['history']
            self.assertEqual(len(history), 3)
            self.assertTrue(all(row['truncated'] and len(row['excerpt'].encode()) <= 768 for row in history))
            self.assertLessEqual(len(value.encode()), 4096)


# 4. Historical archive match_any -------------------------------------------------------------------------------------

class HistoricalMatchAny(unittest.TestCase):
    def test_default_stays_strict_and_any_word_binds_its_own_cursor(self):
        with _tempdir() as root:
            chat = _Chat(root)
            both = chat.say('approval card for the release')
            only = [chat.say('approval granted for the release'), chat.say('card printed for the release')]
            archive = HistoricalArchiveIndex(chat.store, Path(root) / 'history.sqlite3')
            archive.refresh(default_chat_history_binding(STREAM, 'rocko'))
            authority = HistoricalRecallAuthority('capsule/rocko', ('rocko',), (STREAM,))
            strict = archive.search('approval card', authority=authority, limit=10)
            self.assertEqual([hit.event_hash for hit in strict.hits], [both.event_hash])
            material = {'query': 'approval card', 'capsule_ids': ['rocko'], 'stream_ids': [STREAM], 'event_types': []}
            self.assertEqual(strict.query_sha256, hashlib.sha256(json.dumps(
                material, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest())
            self.assertEqual(archive.search('approval card', authority=authority, limit=10, match_any=False),
                             strict)
            loose = archive.search('approval card', authority=authority, limit=10, match_any=True)
            self.assertEqual(loose.hits[0].event_hash, both.event_hash)
            self.assertEqual({hit.event_hash for hit in loose.hits[1:]}, {item.event_hash for item in only})
            self.assertLess(loose.hits[0].score_microunits, min(hit.score_microunits for hit in loose.hits[1:]))
            self.assertEqual(loose.query_sha256, hashlib.sha256(json.dumps(
                {**material, 'match_any': True}, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False).encode()).hexdigest())
            page = archive.search('approval card', authority=authority, limit=1, match_any=True)
            self.assertIsNotNone(page.next_cursor)
            self.assertEqual(len(archive.search('approval card', authority=authority, limit=1, match_any=True,
                                                cursor=page.next_cursor).hits), 1)
            with self.assertRaises(HistoricalArchiveStaleCursor):
                archive.search('approval card', authority=authority, limit=1, cursor=page.next_cursor)
            with self.assertRaises(TypeError):
                archive.search('approval card', authority=authority, match_any=1)


# 5. Policy 84 text ---------------------------------------------------------------------------------------------------

class Policy84ArchiveGuidance(unittest.TestCase):
    def test_archive_search_guidance_is_new_in_84(self):
        phrase = 'search your saved archives with application.history.read'
        for maximum in (1, 4, 128):
            text = authorization._context_text(maximum, 84)
            self.assertIn(phrase, text)
            self.assertIn('search_execution', text)
            self.assertIn('at most one lesson to your own capsule per message', text)
            for version in (80, 81, 82, 83):
                self.assertNotIn(phrase, authorization._context_text(maximum, version))
            self.assertEqual(authorization._context_text(maximum, 83), authorization._context_text(maximum, 80))


# 6. Deferred execution archive drain ---------------------------------------------------------------------------------

class _Reader:
    """Stands in for ExecutionSourceReader: listed sequences fail verification, one may exhaust the budget."""
    failing, exhausted = set(), None

    def __init__(self, events, artifacts):
        pass

    def event(self, stream_id, sequence):
        return SimpleNamespace(event_hash=f'hash-{sequence}', operation_id='op-1')

    def resolve(self, stream_id, sequence):
        if sequence == self.exhausted:
            raise ExecutionArchiveBudgetExhausted('budget')
        if sequence in self.failing:
            raise ExecutionArchiveIntegrityError('still unavailable')
        return SimpleNamespace(metadata={
            'record_id': f'record-{sequence}', 'capsule_id': 'rocko', 'stream_id': stream_id, 'sequence': sequence,
            'operation_id': 'op-1', 'workload_id': 'w-1', 'tool_id': 'tool', 'selector': 'result',
            'status': 'succeeded'})


class DeferredDrain(unittest.TestCase):
    def _index(self, root, count):
        index = ExecutionArchiveIndex(HarnessEventStore(Path(root) / 'events.sqlite3'),
                                      ImmutableHarnessArtifactStore(Path(root) / 'artifacts'),
                                      Path(root) / 'history.sqlite3')
        with sqlite3.connect(index.database_path) as db:
            db.executemany('INSERT INTO execution_archive_deferred VALUES(?,?,?,?)',
                           [('operation/s', number, 'op-1', f'hash-{number}') for number in range(1, count + 1)])
        return index

    @staticmethod
    def _state(index):
        with sqlite3.connect(index.database_path) as db:
            return (db.execute('SELECT COUNT(*) FROM execution_archive_deferred').fetchone()[0],
                    db.execute('SELECT COUNT(*) FROM execution_archive_records').fetchone()[0],
                    db.execute('SELECT generation FROM execution_archive_meta').fetchone()[0])

    def test_drain_is_bounded_keeps_failures_and_counts_published_rows(self):
        with _tempdir() as root, \
                mock.patch.object(execution_archive_module, 'ExecutionSourceReader', _Reader), \
                mock.patch.object(_Reader, 'failing', {2}):
            index = self._index(root, 10)
            self.assertEqual(index.drain_deferred(max_records=4), 3)
            self.assertEqual(self._state(index), (7, 3, 1))
            self.assertEqual(index.drain_deferred(max_records=4), 4)  # The rotating page moves on.
            self.assertEqual(index.drain_deferred(max_records=4), 2)
            self.assertEqual(self._state(index), (1, 9, 3))
            self.assertEqual(index.drain_deferred(max_records=4), 0)  # Row 2 stays deferred, never dropped.
            self.assertEqual(self._state(index), (1, 9, 3))
            self.assertEqual(index.drain_deferred(operation_id='op-other'), 0)
            with self.assertRaises(ValueError):
                index.drain_deferred(max_records=0)

    def test_budget_exhaustion_stops_the_pass_and_empty_reads_only(self):
        with _tempdir() as root, \
                mock.patch.object(execution_archive_module, 'ExecutionSourceReader', _Reader), \
                mock.patch.object(_Reader, 'exhausted', 3):
            index = self._index(root, 5)
            self.assertEqual(index.drain_deferred(max_records=8), 2)
            self.assertEqual(self._state(index), (3, 2, 1))
        with _tempdir() as root, \
                mock.patch.object(execution_archive_module, 'ExecutionSourceReader',
                                  side_effect=AssertionError('no reader for an empty table')):
            index = self._index(root, 0)
            self.assertEqual(index.drain_deferred(), 0)
            self.assertEqual(self._state(index), (0, 0, 0))

    def test_maintenance_tick_drains_four_at_most_once_a_minute_and_never_raises(self):
        from agent_rocko.orchestrator_fabric import OrchestratorFabric
        archive = mock.Mock()
        archive.drain_deferred.return_value = 3
        emitted = []
        fabric = SimpleNamespace(execution_archive=archive, _EXECUTION_ARCHIVE_DRAIN_SECONDS=60,
                                 _emit=lambda **kwargs: emitted.append(kwargs['event_type']))
        drain = OrchestratorFabric._drain_deferred_execution_archive
        self.assertEqual(drain(fabric), 3)
        self.assertEqual(drain(fabric), 0)
        archive.drain_deferred.assert_called_once_with(max_records=4)
        fabric._execution_archive_drain_after = 0.0
        archive.drain_deferred.side_effect = sqlite3.OperationalError('database is locked')
        self.assertEqual(drain(fabric), 0)
        self.assertEqual(emitted, ['orchestrator.execution_archive.drain_skipped'])


if __name__ == '__main__':
    unittest.main()
