"""Wave 18: per-branch SQLite event files, one-file branch purge on retirement, lesson roll-up, and archived capsules
leaving the active capsule limit.

A top-level sub-orchestrator and its descendants write their session (and their sessions' operation) streams to
harness/branches/v2/<digest>.sqlite3, never to the core events.sqlite3, while every store read stays transparent. Retiring
that sub-orchestrator with its subtree rolls its auto-lessons up into Rocko (inside Rocko's 30-lesson cap), archives
the capsules, deletes the branch file, its history/execution index rows and private workspaces, and leaves Rocko's
history and other branches untouched. Archived capsules no longer use active capsule slots.

Pure stdlib unittest: real fabrics, real SQLite files.
"""
import sqlite3
import tempfile
from contextlib import closing
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import durable_agent_graph
from agent_rocko.auto_lesson_learning import (
    AUTO_LESSON_ACTOR, MAX_AUTO_LESSONS_PER_CAPSULE, _active_auto_lessons, save_bounded_auto_lesson,
)
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id, session_stream_id
from agent_rocko.historical_archive import default_chat_history_binding
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.session_isolation import private_workspace

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
SYSTEM = 'system'
NOW_MS = time.time_ns() // 1_000_000


def _check():
    return None


class _Fabric:
    """One real fabric (no broker, no model) per test class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='w18-', ignore_cleanup_errors=True)
        tmp = Path(cls._tmp.name)
        cls.fabric = OrchestratorFabric(
            state_root=tmp / 'state', source_root=ROOT, build_id='test', instance_id='test',
            resource_broker=None, harness=None, operation_log=OperationDebugLog(tmp / 'logs'))
        cls.store = cls.fabric.event_store

    @classmethod
    def tearDownClass(cls):
        try:
            cls.store.close()
        except Exception:
            pass
        cls._tmp.cleanup()

    @classmethod
    def _make(cls, capsule_id, parent, kind, *, depth=0):
        orchestrator = kind == 'sub_orchestrator'
        cls.fabric.create_capsule(
            capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='delegated',
            name=capsule_id, objective='Wave 18 fixture.', isolation_level='logical', project_ids=(),
            capability_ids=('orchestrators.manage', 'orchestrators.read') if orchestrator else (),
            can_create_children=depth > 0, max_descendant_depth=depth, command_id='create-' + capsule_id)

    @classmethod
    def session(cls, capsule_id):
        return {item.capsule_id: item for item in cls.fabric.agent_graph.snapshot().capsules}[capsule_id].session

    @classmethod
    def append(cls, capsule_id, text, *, tag='m'):
        session = cls.session(capsule_id)
        stream = session_stream_id(session)
        command = f'w18-{capsule_id}-{tag}'
        return cls.store.append_command(
            command_id=command, command={'text': text}, stream_id=stream, stream_kind='session', session=session,
            operation_id=None, correlation_id=command,
            events=(HarnessEventSpec('chat.user.message', {'content': text}),))

    def branch_path(self, branch_id):
        # Wave 19: branch files are named from a digest of the branch id; the store resolves the name.
        return self.store.branch_database_path(branch_id)

    def rows_in(self, path, stream_id):
        with closing(sqlite3.connect(path)) as db:
            return db.execute('SELECT COUNT(*) FROM harness_events WHERE stream_id=?', (stream_id,)).fetchone()[0]


class BranchWriteIsolation(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('i-sub', 'rocko', 'sub_orchestrator', depth=1)
        cls._make('i-sub-w', 'i-sub', 'worker')
        cls._make('i-direct-w', 'rocko', 'worker')

    def test_branch_streams_are_bound_and_written_only_to_the_branch_file(self):
        sub_stream = session_stream_id(self.session('i-sub'))
        worker_stream = session_stream_id(self.session('i-sub-w'))
        direct_stream = session_stream_id(self.session('i-direct-w'))
        self.assertEqual(self.store.stream_branch(sub_stream), 'i-sub')
        self.assertEqual(self.store.stream_branch(worker_stream), 'i-sub-w')
        self.assertEqual(self.store.stream_branch(direct_stream), 'i-direct-w')
        self.assertIsNone(self.store.stream_branch(session_stream_id(self.session('rocko'))))
        self.assertIsNone(self.fabric._branch_id_for_capsule(self.fabric.agent_graph.snapshot(), 'rocko'))

        (event,) = self.append('i-sub', 'hello from the branch')
        self.append('i-sub-w', 'worker note')
        self.append('i-direct-w', 'direct worker note')
        self.append('rocko', 'hello from the core', tag='core')
        core_path = self.store.database_path
        self.assertTrue(self.branch_path('i-sub').is_file())
        self.assertTrue(self.branch_path('i-sub-w').is_file())
        self.assertTrue(self.branch_path('i-direct-w').is_file())
        self.assertEqual(self.rows_in(core_path, sub_stream), 0)
        self.assertEqual(self.rows_in(core_path, worker_stream), 0)
        self.assertEqual(self.rows_in(core_path, direct_stream), 0)
        self.assertEqual(self.rows_in(self.branch_path('i-sub'), sub_stream), 1)
        self.assertEqual(self.rows_in(self.branch_path('i-sub-w'), worker_stream), 1)
        self.assertEqual(self.rows_in(self.branch_path('i-direct-w'), direct_stream), 1)
        self.assertEqual(self.rows_in(core_path, session_stream_id(self.session('rocko'))), 1)

        self.assertEqual([item.event_hash for item in self.store.read_stream(sub_stream)], [event.event_hash])
        self.assertEqual(self.store.read_stream_head(sub_stream), (1, event.event_hash))
        self.assertEqual(self.store.read_correlation(sub_stream, event.correlation_id), (event,))
        self.assertEqual(self.store.read_event(sub_stream, event.event_id), event)
        self.assertEqual(self.store.read_command_range('w18-i-sub-m'), (sub_stream, 1, 1))
        self.assertEqual(self.store.verify_stream(sub_stream), (1, event.event_hash))
        by_session = self.store.enumerate_streams(session=self.session('i-sub'))
        self.assertEqual([item.stream_id for item in by_session], [sub_stream])
        everything, cursor = [], None
        while True:
            page = self.store.enumerate_streams(after_stream_id=cursor, limit=2)
            if not page:
                break
            everything.extend(item.stream_id for item in page)
            cursor = page[-1].stream_id
        self.assertEqual(everything, sorted(set(everything)))
        self.assertTrue({sub_stream, worker_stream, session_stream_id(self.session('rocko'))} <= set(everything))
        with self.store.read_snapshot():
            self.assertEqual(len(self.store.read_stream(sub_stream)), 1)
            self.assertEqual(len(self.store.read_stream(session_stream_id(self.session('rocko')))), 1)

    def test_an_operation_of_a_branch_session_joins_the_branch(self):
        session = self.session('i-sub-w')
        stream = operation_stream_id(session, 'w18-op')
        self.store.append_command(
            command_id='w18-op-1', command={'op': 1}, stream_id=stream, stream_kind='operation', session=session,
            operation_id='w18-op', correlation_id='w18-op-1',
            events=(HarnessEventSpec('workflow.created', {'workflow_id': 'w18-op'}),))
        self.assertEqual(self.store.stream_branch(stream), 'i-sub-w')
        self.assertEqual(self.rows_in(self.store.database_path, stream), 0)
        self.assertEqual(self.rows_in(self.branch_path('i-sub-w'), stream), 1)
        self.assertEqual(len(self.store.read_stream(stream)), 1)
        creations = self.store.enumerate_workflow_creations(session=session)
        self.assertEqual([descriptor.stream_id for descriptor, _ in creations], [stream])

    def test_a_legacy_core_stream_is_never_moved(self):
        session = self.session('rocko')
        legacy = operation_stream_id(session, 'w18-legacy-core-op')
        self.store.append_command(
            command_id='w18-legacy-core-1', command={'text': 'already in core'}, stream_id=legacy,
            stream_kind='operation', session=session, operation_id='w18-legacy-core-op',
            correlation_id='w18-legacy-core-1',
            events=(HarnessEventSpec('orchestrator.operation.note', {'text': 'legacy'}),))
        self.store.bind_stream_branch(legacy, 'i-sub')
        self.assertIsNone(self.store.stream_branch(legacy))
        self.assertEqual(len(self.store.read_stream(legacy)), 1)


class ConcurrentBranchWrites(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('c-one', 'rocko', 'sub_orchestrator')
        cls._make('c-two', 'rocko', 'sub_orchestrator')

    def test_two_branches_and_the_core_append_in_parallel(self):
        owners, rounds = ('c-one', 'c-two', 'rocko'), 20
        barrier, failures = threading.Barrier(len(owners)), []

        def writer(owner):
            try:
                barrier.wait(timeout=30)
                for index in range(rounds):
                    self.append(owner, f'{owner} message {index}', tag=f'par-{index}')
            except BaseException as error:  # Any SQLITE_BUSY or integrity failure fails the test.
                failures.append((owner, repr(error)))

        threads = [threading.Thread(target=writer, args=(owner,)) for owner in owners]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        self.assertEqual(failures, [])
        for owner in owners:
            events = self.store.read_stream(session_stream_id(self.session(owner)))
            self.assertEqual(len(events), rounds)
            self.assertEqual([event.sequence for event in events], list(range(1, rounds + 1)))
        self.assertTrue(self.branch_path('c-one').is_file())
        self.assertTrue(self.branch_path('c-two').is_file())


class RetirePurgesTheBranch(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('p-sub', 'rocko', 'sub_orchestrator', depth=1)
        cls._make('p-sub-w', 'p-sub', 'worker')
        cls._make('p-keep', 'rocko', 'sub_orchestrator')

    def test_retiring_a_top_level_sub_orchestrator_rolls_up_lessons_and_deletes_its_branch(self):
        memory = self.fabric.memory
        for index in range(MAX_AUTO_LESSONS_PER_CAPSULE):
            save_bounded_auto_lesson(
                memory, capsule_id='rocko', memory_id=f'auto-lesson-old-{index:02d}', title=f'Old {index}',
                content='An older lesson.', learnings='Older.', tags=('auto-lesson',), session_id='',
                now_ms=NOW_MS - 1000 + index, actor=AUTO_LESSON_ACTOR, check=_check)
        save_bounded_auto_lesson(
            memory, capsule_id='p-sub-w', memory_id='auto-lesson-branch', title='Branch lesson',
            content='Run the linter before the reviewer.', learnings='Lint first.', tags=('auto-lesson',),
            session_id='', now_ms=NOW_MS, actor=AUTO_LESSON_ACTOR, check=_check)

        rocko_stream = session_stream_id(self.session('rocko'))
        sub_stream = session_stream_id(self.session('p-sub'))
        worker_stream = session_stream_id(self.session('p-sub-w'))
        keep_stream = session_stream_id(self.session('p-keep'))
        self.append('rocko', 'Rocko keeps this.', tag='keep')
        # The branch store first opens on another thread, as a chat turn would; purge closes it from this one.
        opener = threading.Thread(target=self.append, args=('p-sub', 'Searchable branch words.'))
        opener.start()
        opener.join(timeout=60)
        self.append('p-sub-w', 'Worker branch words.')
        self.append('p-keep', 'Other branch stays.')
        rocko_before = self.store.read_stream(rocko_stream)
        for capsule_id, stream in (('rocko', rocko_stream), ('p-sub', sub_stream), ('p-sub-w', worker_stream)):
            self.fabric.historical_archive.refresh(default_chat_history_binding(stream, capsule_id))
        history_db = self.fabric.historical_archive.database_path
        with closing(sqlite3.connect(self.fabric.execution_archive.database_path)) as db, db:
            for capsule_id, stream in (('p-sub-w', worker_stream), ('rocko', rocko_stream)):
                db.execute("INSERT INTO execution_archive_records VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (f'rec-{capsule_id}', capsule_id, stream, 1, 'op', 'wl', None, 'result', 'succeeded', '{}'))
        workspace = private_workspace(self.fabric, 'p-sub-w')
        (workspace / 'scratch.txt').write_text('temporary', encoding='utf-8')
        branch_file = self.branch_path('p-sub')
        self.assertTrue(branch_file.is_file())

        result = self.fabric.retire_capsules(principal_id=SYSTEM, capsule_ids=['p-sub'], include_descendants=True,
                                             command_id='w18-retire-p-sub')

        self.assertEqual(result['retired'], ['p-sub', 'p-sub-w'])
        self.assertEqual(result['rolled_up_lessons'], 1)
        self.assertEqual(result['purged_branches'], ['p-sub', 'p-sub-w'])
        self.assertEqual(result['purged_workspaces'], 2)  # Neither subtree capsule has a private workspace left.
        statuses = {item.capsule_id: item.status for item in self.fabric.agent_graph.snapshot().capsules}
        self.assertEqual((statuses['p-sub'], statuses['p-sub-w'], statuses['p-keep']),
                         ('archived', 'archived', 'active'))
        # One file gone; its routes gone; its streams read as empty.
        self.assertFalse(branch_file.exists())
        for suffix in ('-wal', '-shm', '-journal'):
            self.assertFalse(Path(str(branch_file) + suffix).exists())
        self.assertIsNone(self.store.stream_branch(sub_stream))
        self.assertEqual(self.store.read_stream(sub_stream), ())
        # Rolled up into Rocko inside the 30-lesson cap; the branch's own record is untouched.
        lessons = _active_auto_lessons(memory, 'rocko', _check)
        self.assertEqual(len(lessons), MAX_AUTO_LESSONS_PER_CAPSULE)
        rolled = [item for item in lessons if item['memory_id'].startswith('auto-lesson-rollup-')]
        self.assertEqual(len(rolled), 1)
        copy = memory.get(capsule_id='rocko', memory_id=rolled[0]['memory_id'], check=_check)
        self.assertEqual((copy['title'], copy['content']), ('Branch lesson', 'Run the linter before the reviewer.'))
        self.assertIn('auto-lesson', copy['tags'])
        # Index rows of the purged streams and capsules are gone; Rocko's stay.
        with closing(sqlite3.connect(history_db)) as db:
            indexed = {row[0] for row in db.execute('SELECT stream_id FROM historical_streams')}
            records = {row[0] for row in db.execute('SELECT capsule_id FROM execution_archive_records')}
        self.assertNotIn(sub_stream, indexed)
        self.assertNotIn(worker_stream, indexed)
        self.assertIn(rocko_stream, indexed)
        self.assertNotIn('p-sub-w', records)
        self.assertIn('rocko', records)
        self.assertFalse(workspace.exists())
        # Rocko's history, the core file and the other branch are intact.
        self.assertTrue(self.store.database_path.is_file())
        self.assertEqual(self.store.read_stream(rocko_stream), rocko_before)
        self.assertTrue(self.branch_path('p-keep').is_file())
        self.assertEqual(len(self.store.read_stream(keep_stream)), 1)

        replay = self.fabric.retire_capsules(principal_id=SYSTEM, capsule_ids=['p-sub'], include_descendants=True,
                                             command_id='w18-retire-p-sub')
        self.assertEqual(replay, result)  # Wave 17's exact-replay contract holds for the Wave 18 keys too.
        self.assertEqual(len(_active_auto_lessons(memory, 'rocko', _check)), MAX_AUTO_LESSONS_PER_CAPSULE)


class ArchivedCapsulesFreeActiveSlots(_Fabric, unittest.TestCase):
    def test_archiving_a_sub_orchestrator_frees_its_active_slot(self):
        capsules = self.fabric.agent_graph.snapshot().capsules
        active = sum(item.status != 'archived' for item in capsules)
        with mock.patch.object(durable_agent_graph, 'MAX_AGENT_GRAPH_CAPSULES', active + 1):
            self._make('cap-one', 'rocko', 'sub_orchestrator')
            with self.assertRaisesRegex(DurableAgentGraphConflict, 'capsule capacity'):
                self._make('cap-two', 'rocko', 'sub_orchestrator')
            status = self.fabric.agent_graph.retention_status()
            self.assertEqual((status['active_capsules'], status['pressure']), (active + 1, 'exhausted'))
            self.fabric.retire_capsules(principal_id=SYSTEM, capsule_ids=['cap-one'], include_descendants=True,
                                        command_id='w18-retire-cap-one')
            self._make('cap-two', 'rocko', 'sub_orchestrator')
            status = self.fabric.agent_graph.retention_status()
        self.assertEqual(status['capsules'], len(capsules) + 2)
        self.assertEqual((status['active_capsules'], status['archived_capsules']), (active + 1, 1))
        self.assertIs(status['archived_capsules_count_toward_limit'], False)


if __name__ == '__main__':
    unittest.main()
