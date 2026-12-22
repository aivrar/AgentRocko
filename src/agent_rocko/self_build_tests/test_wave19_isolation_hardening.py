"""Wave 19: storage isolation and purge hardening.

1. A branch owner's operation, workflow and workflow delivery streams (which use the master's session) live in its
   branch file, and retiring a nested sub-orchestrator removes its own private workspaces too.
2. New branch files live in branches/v2/<sha256(branch_id)[:32]>.sqlite3 (never an earlier version's name), are
   created exclusively, recorded in harness_branch_files and record their branch id from their schema transaction on;
   a Wave 18 file is adopted only when its ownership is proven, an ownerless (even empty) file is never claimed, a
   missing or wrong identity is refused on open and on purge, and owner capsules map to branch ids exactly.
3. Store instances on one events.sqlite3 see each other's binds and purges, and a purged stream is tombstoned: no
   late write, bind or new operation of its session reaches the core file.
4. A branch stream's proofs need its own branch revision; a purged stream takes none (its tombstone is checked before
   the branch is resolved and again inside the branch's guarded write transaction).
5. Retirement fences its targets atomically with its busy check: a registered turn (even one told to Stop), a card
   wait or any reserved admission (chat, notice, message, child, workflow, schedule) makes it refuse, and so does a
   child published after it read the subtree. Only retire_capsules' persisted disposal intent ever lets a branch be
   deleted: ordinary archival keeps its file, indexes and workspaces, and maintenance resumes only from intents. A
   purge is a resumable manifest with exact file name and owned operations, read and committed under the branch lock
   and the file's exclusive guard, so no live connection, open or writer races it; every failed stage backs off. A
   draining supervisor and operation creation keep every participant admitted; core-owned work never writes into
   another owner's branch; a purged workflow's new child records never reach core; retiring switches schedules off at
   once, and a fenced schedule uses no dispatch slot.
6. Lessons roll up only when normal recall would use them, a refused copy evicts nothing, an archived copy stays
   archived (also one archived during the roll-up), a replayed copy still has the cap enforced; history refresh and
   execution cleanup honour purge tombstones and explicit operation ownership.
7. Final review: a new owner whose derived branch id a live Wave 18 branch already uses gets a b2- id and never takes
   over or deletes that branch; retirement (and its maintenance resume) also fences archived targets, which can still
   hold a turn or admission; a stale branch writer in another process is refused by the core tombstone even when the
   unlink failed; an invalid workflow create claims no route and reserves nothing; a failed intent withdraws the
   intents its call recorded; recovery switches retired schedules off even when nothing was left to archive, and
   fenced schedules never starve later ones; a proof raced by a disposal is a clean False; read_snapshot() pins only
   the branches a read touches (a damaged branch breaks nothing else); a completed disposal leaves no guard lock file;
   a store one revision from full never leaves a capsule over its lesson cap.
8. Sign-off: owners that already shared a Wave 18 branch keep it until both retire; a refused continuation strands
   no workflow route; a head read creates no branch file; a stale open after a completed purge recreates no lock
   file; warm and cold schedule replay refuse the same duplicate; released leases are cached per workload.

Pure stdlib unittest: real fabrics, real SQLite files.
"""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.auto_lesson_learning import (
    AUTO_LESSON_ACTOR, MAX_AUTO_LESSONS_PER_CAPSULE, _active_auto_lessons, rollup_retired_lessons,
    save_bounded_auto_lesson,
)
from agent_rocko.context_checkpoint import ContextSourceReceipt
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.execution_archive import ExecutionArchiveIndex
from agent_rocko import harness_event_store
from agent_rocko.harness_event_store import (
    HarnessBranchPurgedError, HarnessEventSpec, HarnessEventStore, HarnessEventStoreError,
    HarnessEventStoreIntegrityError, HarnessStreamOwnershipError, HarnessStreamPurgedError, branch_file_name,
    operation_stream_id, safe_branch_id, session_stream_id,
)
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from agent_rocko.historical_archive import default_chat_history_binding
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_journal import WorkflowJournal
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from agent_rocko.session_isolation import private_workspace
from agent_rocko.workflow_delivery_journal import WorkflowDeliveryJournal

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
SYSTEM = 'system'
NOW_MS = time.time_ns() // 1_000_000
FAR_FUTURE_MS = NOW_MS + 10 * 365 * 86_400_000
_HASHED = re.compile(r'\Av2/[0-9a-f]{32}\.sqlite3\Z')
_OMIT = object()


def _check():
    return None


@contextmanager
def _valid_workflow_request(controller):
    """Every create validation passes (this fixture has no model routes), so a create reaches its ownership step,
    which runs after them."""
    from agent_rocko import orchestration_workflow
    specs = ({'workload_id': 'w19-a', 'role': 'worker', 'depends_on': []},
             {'workload_id': 'w19-b', 'role': 'reviewer', 'depends_on': ['w19-a']})
    with mock.patch.object(controller.fabric, '_normalize_workload_specs', return_value=specs), \
            mock.patch.object(orchestration_workflow, 'validate_build_stages'), \
            mock.patch.object(orchestration_workflow, 'plan_sha256'), \
            mock.patch.object(orchestration_workflow, 'bind_task_request', return_value=None), \
            mock.patch.multiple(controller, _validate_task_budgets=mock.DEFAULT, _validate_initial_context=mock.DEFAULT,
                                _refuse_repeated_target=mock.DEFAULT, _refuse_progressless_rereview=mock.DEFAULT,
                                _refuse_repeated_failure=mock.DEFAULT,
                                _config_fingerprint=mock.MagicMock(return_value='f' * 64),
                                _primary_review_independence=mock.MagicMock(
                                    return_value={'conflict_count': 0, 'unavailable_pair_count': 0})):
        yield


class _Fabric:
    """One real fabric (no broker, no model) per test class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='w19-', ignore_cleanup_errors=True)
        tmp = Path(cls._tmp.name)
        cls.fabric = OrchestratorFabric(
            state_root=tmp / 'state', source_root=ROOT, build_id='test', instance_id='test',
            resource_broker=None, harness=None, operation_log=OperationDebugLog(tmp / 'logs'))
        cls.fabric._branch_purge_resume_after = float('inf')  # No background pass races a test.
        cls.store = cls.fabric.event_store
        cls.registry = cls.fabric._active_chat_registry
        cls.others = []

    @classmethod
    def tearDownClass(cls):
        for store in (*cls.others, cls.store):
            try:
                store.close()
            except Exception:
                pass
        cls._tmp.cleanup()

    @classmethod
    def _make(cls, capsule_id, parent, kind, *, depth=0):
        orchestrator = kind == 'sub_orchestrator'
        return cls.fabric.create_capsule(
            capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='delegated',
            name=capsule_id, objective='Wave 19 fixture.', isolation_level='logical', project_ids=(),
            capability_ids=('orchestrators.manage', 'orchestrators.read') if orchestrator else (),
            can_create_children=depth > 0, max_descendant_depth=depth, command_id='create-' + capsule_id)

    @classmethod
    def capsule(cls, capsule_id):
        return {item.capsule_id: item for item in cls.fabric.agent_graph.snapshot().capsules}[capsule_id]

    @classmethod
    def session(cls, capsule_id):
        return cls.capsule(capsule_id).session

    @classmethod
    def status(cls, capsule_id):
        return cls.capsule(capsule_id).status

    @classmethod
    def retire(cls, capsule_id, command_id=None, **options):
        return cls.fabric.retire_capsules(principal_id=SYSTEM, capsule_ids=[capsule_id],
                                          include_descendants=options.get('include_descendants', True),
                                          command_id=command_id or 'w19-retire-' + capsule_id)

    @classmethod
    def append(cls, capsule_id, text, *, tag='m', store=None):
        session = cls.session(capsule_id)
        stream = session_stream_id(session)
        command = f'w19-{capsule_id}-{tag}'
        return (store or cls.store).append_command(
            command_id=command, command={'text': text}, stream_id=stream, stream_kind='session', session=session,
            operation_id=None, correlation_id=command,
            events=(HarnessEventSpec('chat.user.message', {'content': text}),))

    @classmethod
    def append_operation(cls, operation_id, tag, *, store=None, session=None):
        session = session or cls.session('rocko')
        stream = operation_stream_id(session, operation_id)
        command = f'w19-op-{operation_id}-{tag}'
        (store or cls.store).append_command(
            command_id=command, command={'tag': tag}, stream_id=stream, stream_kind='operation', session=session,
            operation_id=operation_id, correlation_id=command,
            events=(HarnessEventSpec('orchestrator.operation.note', {'tag': tag}),))
        return stream

    @classmethod
    def other_store(cls):
        store = HarnessEventStore(cls.store.database_path)
        cls.others.append(store)
        return store

    @classmethod
    def branches(cls):
        return cls.store.database_path.parent / 'branches'

    @classmethod
    def rel(cls, path):
        """A branch file's name relative to branches/ (as harness_branch_files records it)."""
        return Path(path).relative_to(cls.branches()).as_posix()

    def rows_in(self, path, stream_id):
        if not Path(path).exists():
            return 0
        with closing(sqlite3.connect(path)) as db:
            return db.execute('SELECT COUNT(*) FROM harness_events WHERE stream_id=?', (stream_id,)).fetchone()[0]

    def assertBusy(self, capsule_id, command_id):
        with self.assertRaises(ApplicationServiceError) as caught:
            self.retire(capsule_id, command_id)
        self.assertEqual(caught.exception.code, 'orchestrators.retire_busy')
        self.assertEqual(self.fabric._retiring_capsules, set())
        self.assertNotEqual(self.status(capsule_id), 'archived')


class OwnerWorkRoutesToItsBranch(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('o-sub', 'rocko', 'sub_orchestrator', depth=2)
        cls._make('o-nest', 'o-sub', 'sub_orchestrator', depth=1)
        cls._make('o-nest-w', 'o-nest', 'worker')

    def test_operation_workflow_and_delivery_streams_live_in_the_owner_branch_and_purge_with_it(self):
        master = self.session('rocko')
        op_stream = operation_stream_id(master, 'w19-owned-op')
        self.assertEqual(self.fabric._bind_owner_branch(op_stream, 'o-sub'), 'o-sub')
        self.append_operation('w19-owned-op', 'first')
        worker_op_stream = operation_stream_id(master, 'w19-worker-owned-op')
        self.assertEqual(self.fabric._bind_owner_branch(worker_op_stream, 'o-nest-w'), 'o-nest-w')
        self.append_operation('w19-worker-owned-op', 'worker-first')
        journal = WorkflowJournal(self.store, self.fabric.artifact_store, session=master, workflow_id='w19-owned-wf')
        self.assertEqual(self.fabric._bind_owner_branch(journal.stream_id, 'o-sub'), 'o-sub')
        journal.create({'workflow_id': 'w19-owned-wf', 'policy': {'max_repair_rounds': 1}},
                       command_id='w19-owned-wf-create', created_at_ns=time.time_ns())
        # A second workflow of the branch whose delivery records are never written before the purge.
        quiet = WorkflowJournal(self.store, self.fabric.artifact_store, session=master, workflow_id='w19-quiet-wf')
        self.assertEqual(self.fabric._bind_owner_branch(quiet.stream_id, 'o-sub'), 'o-sub')
        quiet.create({'workflow_id': 'w19-quiet-wf', 'policy': {'max_repair_rounds': 1}},
                     command_id='w19-quiet-wf-create', created_at_ns=time.time_ns())
        # The workflow's delivery records follow its journal into the branch; the shared root budget stays in core.
        delivery = WorkflowDeliveryJournal(self.store, master)
        delivery.update_delivery('w19-owned-wf', 'w19-owned-request', 'pending', deferrals=0)
        delivery_stream = delivery._stream('delivery', 'w19-owned-wf')[1]
        self.assertIsNone(self.store.stream_branch(delivery._stream('root', 'w19-root')[1]))
        branch_file = self.store.branch_database_path('o-sub')
        worker_branch_file = self.store.branch_database_path('o-nest-w')
        self.assertRegex(self.rel(branch_file), _HASHED)
        self.assertRegex(self.rel(worker_branch_file), _HASHED)
        for stream in (op_stream, journal.stream_id, delivery_stream):
            self.assertEqual(self.store.stream_branch(stream), 'o-sub')
            self.assertEqual(self.rows_in(self.store.database_path, stream), 0)
            self.assertEqual(self.rows_in(branch_file, stream), 1)
        self.assertEqual(self.rows_in(self.store.database_path, worker_op_stream), 0)
        self.assertEqual(self.rows_in(worker_branch_file, worker_op_stream), 1)
        self.assertEqual(journal.snapshot()['config']['workflow_id'], 'w19-owned-wf')
        self.assertEqual(delivery.delivery('w19-owned-wf')['state'], 'pending')
        # Master-owned work stays in the core file.
        self.assertIsNone(self.fabric._bind_owner_branch(operation_stream_id(master, 'w19-core-op'), 'rocko'))

        # A nested sub-orchestrator's retirement deletes its own and its worker's DBs and private workspaces;
        # the parent sub-orchestrator's DB stays intact.
        nest_ws, worker_ws = private_workspace(self.fabric, 'o-nest'), private_workspace(self.fabric, 'o-nest-w')
        (worker_ws / 'scratch.txt').write_text('temporary', encoding='utf-8')
        nested = self.retire('o-nest')
        self.assertEqual((nested['retired'], nested['purged_branches'], nested['purged_workspaces']),
                         (['o-nest', 'o-nest-w'], ['o-nest', 'o-nest-w'], 2))
        self.assertFalse(nest_ws.exists())
        self.assertFalse(worker_ws.exists())
        self.assertFalse(worker_branch_file.exists())
        self.assertTrue(branch_file.is_file())

        result = self.retire('o-sub')
        self.assertEqual(result['purged_branches'], ['o-nest', 'o-nest-w', 'o-sub'])
        self.assertFalse(branch_file.exists())
        manifest = self.store.branch_purge_status('o-sub')
        self.assertTrue(manifest['complete'])
        self.assertEqual((manifest['status'], manifest['command_id'], manifest['capsule_ids']),
                         ('purging', 'w19-retire-o-sub', ['o-sub']))
        self.assertEqual(manifest['filename'], self.rel(branch_file))
        self.assertIn('w19-owned-op', manifest['purged_operations'])
        self.assertTrue({op_stream, journal.stream_id, delivery_stream} <= set(manifest['purged_streams']))
        self.assertEqual(self.store.read_stream(op_stream), ())
        self.assertEqual(self.store.read_stream(journal.stream_id), ())

        # A late write (an in-flight workflow create that bound before the purge) never lands in the core file.
        with self.assertRaises(HarnessStreamPurgedError):
            journal.create({'workflow_id': 'w19-owned-wf', 'policy': {'max_repair_rounds': 1}},
                           command_id='w19-owned-wf-late', created_at_ns=time.time_ns())
        with self.assertRaises(HarnessStreamPurgedError):
            delivery.update_delivery('w19-owned-wf', 'w19-owned-request', 'delivering', deferrals=0)
        # A purged workflow's never-written child journal is refused too: its first record never escapes to core.
        quiet_delivery = delivery._stream('delivery', 'w19-quiet-wf')[1]
        self.assertFalse(self.store.is_stream_purged(quiet_delivery))
        with self.assertRaises(ValueError):
            delivery.update_delivery('w19-quiet-wf', 'w19-quiet-request', 'pending', deferrals=0)
        for stream in (journal.stream_id, delivery_stream, quiet_delivery):
            self.assertEqual(self.rows_in(self.store.database_path, stream), 0)
        self.assertIsNone(self.store.stream_branch(quiet_delivery))
        # Rocko never adopts a tombstoned stream for core-owned work.
        with self.assertRaises(HarnessStreamPurgedError):
            self.fabric._bind_owner_branch(op_stream, 'rocko')

    def test_core_owned_work_never_writes_into_another_owners_branch(self):
        master = self.session('rocko')
        self._make('o-two', 'rocko', 'sub_orchestrator')
        # A stream a branch owner bound first: Rocko's creation is refused with an ownership error.
        taken = operation_stream_id(master, 'w19-taken-op')
        self.assertEqual(self.fabric._bind_owner_branch(taken, 'o-two'), 'o-two')
        with self.assertRaises(HarnessStreamOwnershipError):
            self.fabric._bind_owner_branch(taken, 'rocko')
        # A stream Rocko claimed first: no branch can bind it, in this or another store instance.
        claimed = operation_stream_id(master, 'w19-claimed-op')
        self.assertIsNone(self.fabric._bind_owner_branch(claimed, 'rocko'))
        with self.assertRaises(HarnessStreamOwnershipError):
            self.fabric._bind_owner_branch(claimed, 'o-two')
        with self.assertRaises(HarnessStreamOwnershipError):
            self.other_store().bind_stream_branch(claimed, 'o-two')
        self.append_operation('w19-claimed-op', 'core')
        self.assertEqual(self.rows_in(self.store.database_path, claimed), 1)
        self.assertIsNone(self.store.stream_branch(claimed))
        with closing(sqlite3.connect(self.store.database_path)) as db:  # The claim only guarded the first event.
            self.assertIsNone(db.execute('SELECT 1 FROM harness_core_streams WHERE stream_id=?', (claimed,)).fetchone())

        # Workflow creation by Rocko settles ownership (after validation) before continuation capacity is reserved.
        controller = OrchestrationWorkflowController(self.fabric)
        controller.delivery_journal = WorkflowDeliveryJournal(self.store, controller.session)
        stream = controller._journal('w19-wf-taken').stream_id
        self.assertEqual(self.fabric._bind_owner_branch(stream, 'o-two'), 'o-two')
        with mock.patch.object(controller.delivery_journal, 'reserve_workflow') as reserve, \
                _valid_workflow_request(controller):
            with self.assertRaises(HarnessStreamOwnershipError):
                controller.create(workflow_id='w19-wf-taken', owner_capsule_id='rocko', workloads=[], policy={},
                                  command_id='w19-wf-taken', _continuation={
                                      'origin': {'kind': 'user_message', 'message': 'w19'}})
        reserve.assert_not_called()
        self.assertEqual(self.fabric._active_admissions, {})


class BranchFileNamesAndIdentity(_Fabric, unittest.TestCase):
    def test_case_variants_get_distinct_files_and_identity_is_verified(self):
        self.assertNotEqual(branch_file_name('BranchA'), branch_file_name('brancha'))
        self.assertRegex(branch_file_name('BranchA'), _HASHED)
        raw = 'b-' + 'a' * 40
        self.assertEqual(safe_branch_id(raw), raw)  # Logical ids (and their persisted routes) are kept.
        self.assertEqual(safe_branch_id('plain-owner'), 'plain-owner')

        master = self.session('rocko')
        upper, lower = operation_stream_id(master, 'w19-case-upper'), operation_stream_id(master, 'w19-case-lower')
        self.store.bind_stream_branch(upper, 'BranchA')
        self.store.bind_stream_branch(lower, 'brancha')
        self.append_operation('w19-case-upper', 'u')
        self.append_operation('w19-case-lower', 'l')
        upper_file, lower_file = self.store.branch_database_path('BranchA'), self.store.branch_database_path('brancha')
        self.assertNotEqual(upper_file.name.lower(), lower_file.name.lower())
        self.assertEqual((self.rows_in(upper_file, upper), self.rows_in(upper_file, lower)), (1, 0))
        self.assertEqual((self.rows_in(lower_file, lower), self.rows_in(lower_file, upper)), (1, 0))
        with closing(sqlite3.connect(upper_file)) as db:
            self.assertEqual(db.execute('SELECT branch_id FROM harness_branch_identity').fetchone()[0], 'BranchA')
        with closing(sqlite3.connect(self.store.database_path)) as db:
            self.assertEqual(db.execute("SELECT filename FROM harness_branch_files WHERE branch_id='BranchA'")
                             .fetchone()[0], self.rel(upper_file))

        # A file whose recorded branch differs is refused on open and on purge.
        self.store.close()
        with closing(sqlite3.connect(upper_file)) as db, db:
            db.execute("UPDATE harness_branch_identity SET branch_id='Intruder'")
        fresh = self.other_store()
        with self.assertRaises(HarnessEventStoreIntegrityError):
            fresh.read_stream(upper)
        with self.assertRaises(HarnessEventStoreIntegrityError):
            fresh.purge_branch('BranchA')
        self.assertTrue(upper_file.is_file())
        self.assertFalse(fresh.branch_purge_status('BranchA')['db_removed'])
        self.assertEqual(len(fresh.read_stream(lower)), 1)

        # A recorded file that lost its identity while holding streams is an integrity error too.
        with closing(sqlite3.connect(lower_file)) as db, db:
            db.execute('DELETE FROM harness_branch_identity')
        missing = self.other_store()
        with self.assertRaises(HarnessEventStoreIntegrityError):
            missing.read_stream(lower)
        with self.assertRaises(HarnessEventStoreIntegrityError):
            missing.purge_branch('brancha')
        self.assertTrue(lower_file.is_file())

    def test_wave18_files_are_adopted_by_proof_and_never_collide_with_new_names(self):
        master = self.session('rocko')
        victim = 'w19-victim'
        squatter = 'b-' + hashlib.sha256(victim.encode()).hexdigest()[:32]  # A valid Wave 18 raw branch id.
        squat_stream = operation_stream_id(master, 'w19-squat-op')
        victim_stream = operation_stream_id(master, 'w19-victim-op')
        self.store.bind_stream_branch(squat_stream, squatter)
        # Wave 18 wrote the squatter's file under its raw id, with no identity row.
        legacy_path = self.branches() / f'{squatter}.sqlite3'
        legacy = HarnessEventStore(legacy_path, _is_branch=True)
        self.append_operation('w19-squat-op', 'legacy', store=legacy)
        legacy.close()
        with closing(sqlite3.connect(legacy_path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='harness_branch_identity'")
                              .fetchone())

        fresh = self.other_store()
        self.assertEqual(fresh.branch_database_path(squatter), legacy_path)  # Proven by its routed streams.
        self.assertEqual(len(fresh.read_stream(squat_stream)), 1)
        with closing(sqlite3.connect(legacy_path)) as db:
            self.assertEqual(db.execute('SELECT branch_id FROM harness_branch_identity').fetchone()[0], squatter)

        # The victim's new file lives under v2/: the squatter's b-<32 hex> file is never claimed.
        fresh.bind_stream_branch(victim_stream, victim)
        self.append_operation('w19-victim-op', 'new', store=fresh)
        victim_path = fresh.branch_database_path(victim)
        self.assertEqual(self.rel(victim_path), branch_file_name(victim))
        self.assertNotEqual(victim_path, legacy_path)
        self.assertEqual((self.rows_in(victim_path, victim_stream), self.rows_in(legacy_path, squat_stream)), (1, 1))
        self.assertEqual(self.rows_in(legacy_path, victim_stream), 0)

    def test_new_files_live_under_v2_and_no_ownerless_file_is_ever_claimed(self):
        master = self.session('rocko')
        stream = operation_stream_id(master, 'w19-v2-op')
        self.store.bind_stream_branch(stream, 'v2-owner')
        self.append_operation('w19-v2-op', 'x')
        self.assertEqual(self.rel(self.store.branch_database_path('v2-owner')),
                         'v2/' + hashlib.sha256(b'v2-owner').hexdigest()[:32] + '.sqlite3')

        # Wave 18 raw ids shaped like the drafts' names keep their files directly in branches/. Empty ones that
        # record no owner (a schema, no identity, no stream) are never claimed: not by the branch whose digest they
        # carry, and not by the raw id itself, which gets a v2/ file of its own.
        digest = hashlib.sha256(b'w19-raw-victim').hexdigest()[:32]
        empties = [self.branches() / f'{prefix}-{digest}.sqlite3' for prefix in ('b', 'h')]
        for path in empties:
            HarnessEventStore(path, _is_branch=True).close()
        self.store.bind_stream_branch(operation_stream_id(master, 'w19-raw-victim-op'), 'w19-raw-victim')
        self.append_operation('w19-raw-victim-op', 'v')
        self.store.bind_stream_branch(operation_stream_id(master, 'w19-raw-op'), f'h-{digest}')
        self.append_operation('w19-raw-op', 'r')
        for branch_id in ('w19-raw-victim', f'h-{digest}'):
            self.assertEqual(self.rel(self.store.branch_database_path(branch_id)), branch_file_name(branch_id))
        for path in empties:
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM harness_streams').fetchone()[0], 0)
                self.assertIsNone(db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='harness_branch_identity'").fetchone())

        # An unrecorded file already at a new name that records no owner is refused, never claimed or written.
        squat = self.branches() / branch_file_name('w19-squatted')
        squat.parent.mkdir(exist_ok=True)
        HarnessEventStore(squat, _is_branch=True).close()
        squat_stream = operation_stream_id(master, 'w19-squatted-op')
        self.store.bind_stream_branch(squat_stream, 'w19-squatted')
        with self.assertRaises(HarnessEventStoreIntegrityError):
            self.append_operation('w19-squatted-op', 's')
        self.assertEqual(self.rows_in(squat, squat_stream), 0)
        self.assertEqual(self.rows_in(self.store.database_path, squat_stream), 0)

        # A purge never deletes an ownerless empty Wave 18 file: it is not the branch's (proof needs a routed stream).
        empty_raw = self.branches() / 'w19-empty-raw.sqlite3'
        HarnessEventStore(empty_raw, _is_branch=True).close()
        self.store.bind_stream_branch(operation_stream_id(master, 'w19-empty-raw-op'), 'w19-empty-raw')
        receipt = self.store.purge_branch('w19-empty-raw')
        self.assertIsNone(receipt['filename'])
        self.assertTrue(empty_raw.is_file())

    def test_owner_capsules_map_to_branch_ids_exactly(self):
        hashed_owner = 'owner:needs:hashing'
        branch_id = self.store.owner_branch_id(hashed_owner, register=True)
        self.assertEqual(branch_id, safe_branch_id(hashed_owner))
        self.assertTrue(branch_id.startswith('b-'))
        # A literal owner id equal to that digest would share the branch: refused, registering or not.
        with self.assertRaises(HarnessEventStoreIntegrityError):
            self.store.owner_branch_id(branch_id, register=True)
        with self.assertRaises(HarnessEventStoreIntegrityError):
            self.other_store().owner_branch_id(branch_id)
        self.assertEqual(self.other_store().owner_branch_id(hashed_owner), branch_id)  # Persisted exactly.
        # The fabric resolves a top-level owner's branch through that record.
        self._make('m-owner', 'rocko', 'sub_orchestrator')
        self.assertEqual(self.fabric._branch_id_for_capsule(self.fabric.agent_graph.snapshot(), 'm-owner'), 'm-owner')
        with closing(sqlite3.connect(self.store.database_path)) as db:
            self.assertEqual(db.execute("SELECT branch_id FROM harness_branch_owners WHERE owner_capsule_id='m-owner'")
                             .fetchone()[0], 'm-owner')

    def test_a_new_owner_never_takes_over_or_deletes_a_live_wave18_branch_with_its_id(self):
        hashed = 'owner:upgrade:hashing'
        literal = safe_branch_id(hashed)
        self._make(literal, 'rocko', 'sub_orchestrator')
        self.append(literal, 'Legacy owner words.')
        legacy_stream = session_stream_id(self.session(literal))
        legacy_file = self.store.branch_database_path(literal)
        # As Wave 18 left it: the literal owner's branch is live, and no owner row records it.
        with closing(sqlite3.connect(self.store.database_path)) as db, db:
            db.execute('DELETE FROM harness_branch_owners WHERE owner_capsule_id=?', (literal,))
        self.store._owner_branches.clear()
        self._make(hashed, 'rocko', 'sub_orchestrator')
        self.append(hashed, 'New owner words.')
        new_branch = self.store.owner_branch_id(hashed)
        self.assertTrue(new_branch.startswith('b2-'))
        self.assertEqual(self.store.stream_branch(session_stream_id(self.session(hashed))), new_branch)
        self.assertEqual(self.fabric._branch_id_for_capsule(self.fabric.agent_graph.snapshot(), literal), literal)
        result = self.retire(hashed)
        self.assertEqual(result['purged_branches'], [new_branch])
        self.assertTrue(legacy_file.is_file())
        self.assertIsNone(self.store.branch_purge_status(literal))
        self.assertEqual(len(self.store.read_stream(legacy_stream)), 1)
        self.assertEqual(self.status(literal), 'active')
        # An existing hashed owner whose own Wave 18 branch has its derived id (no capsule has that literal id)
        # keeps it when it is first registered.
        keeper = 'owner:upgrade:keeps'
        self._make(keeper, 'rocko', 'sub_orchestrator')
        self.append(keeper, 'Keeper words.')
        with closing(sqlite3.connect(self.store.database_path)) as db, db:
            db.execute('DELETE FROM harness_branch_owners WHERE owner_capsule_id=?', (keeper,))
        self.store._owner_branches.clear()
        self.assertEqual(self.fabric._branch_id_for_capsule(self.fabric.agent_graph.snapshot(), keeper, register=True),
                         safe_branch_id(keeper))

    def test_owners_already_sharing_a_wave18_branch_keep_it_until_both_retire(self):
        hashed = 'owner:dual:hashing'
        literal = safe_branch_id(hashed)
        self._make(literal, 'rocko', 'sub_orchestrator')
        self._make(hashed, 'rocko', 'sub_orchestrator')
        self.append(literal, 'Literal owner words.')
        hashed_stream = session_stream_id(self.session(hashed))
        # As Wave 18 left them: both owners' sessions routed to the one shared branch, and no owner row recorded.
        with closing(sqlite3.connect(self.store.database_path)) as db, db:
            db.execute('UPDATE harness_stream_branches SET branch_id=? WHERE stream_id=?', (literal, hashed_stream))
            db.execute('DELETE FROM harness_branch_owners WHERE owner_capsule_id IN (?, ?)', (literal, hashed))
        self.store._owner_branches.clear()
        self.store._sync_branch_routes(force=True)
        self.append(hashed, 'Hashed owner words.')
        shared = self.store.branch_database_path(literal)
        self.assertEqual(self.rows_in(shared, hashed_stream), 1)
        self.assertTrue(self.store.owner_branch_id(hashed).startswith('b2-'))  # The scan gives it a fresh id.
        result = self.retire(literal)
        self.assertEqual(result['purged_branches'], [])
        self.assertEqual(self.status(literal), 'archived')
        self.assertTrue(shared.is_file())
        self.assertIsNone(self.store.branch_purge_status(literal))
        self.assertEqual(len(self.store.read_stream(hashed_stream)), 1)

    def test_legacy_sidecars_are_removed_by_the_recorded_name_after_a_crash(self):
        stream = operation_stream_id(self.session('rocko'), 'w19-legacy-op')
        self.store.bind_stream_branch(stream, 'legacy-x')
        legacy_path = self.branches() / 'legacy-x.sqlite3'
        legacy = HarnessEventStore(legacy_path, _is_branch=True)
        self.append_operation('w19-legacy-op', 'legacy', store=legacy)
        legacy.close()
        sidecar = Path(str(legacy_path) + '-journal')
        sidecar.write_bytes(b'')
        first = self.other_store()
        real_unlink = Path.unlink

        def crash_after_main(path, *args, **kwargs):
            if path.name == 'legacy-x.sqlite3-wal':
                raise PermissionError('simulated crash between the main file and its sidecars')
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', crash_after_main):
            with self.assertRaises(PermissionError):
                first.purge_branch('legacy-x')
        status = first.branch_purge_status('legacy-x')
        self.assertEqual((status['filename'], status['db_removed'], status['attempts']),
                         ('legacy-x.sqlite3', False, 1))
        self.assertEqual(status['purged_operations'], ['w19-legacy-op'])
        self.assertFalse(legacy_path.exists())
        self.assertTrue(sidecar.exists())
        with self.assertRaises(HarnessBranchPurgedError):
            first.read_stream(stream)  # The tombstone refuses; nothing recreates the file.
        self.assertFalse(legacy_path.exists())

        restarted = self.other_store()
        self.assertTrue(restarted.purge_branch('legacy-x')['db_removed'])
        self.assertFalse(sidecar.exists())
        self.assertTrue(restarted.complete_branch_purge('legacy-x'))
        self.assertTrue(restarted.branch_purge_status('legacy-x')['complete'])


class TombstonesAndDisposal(_Fabric, unittest.TestCase):
    def test_a_second_instance_follows_binds_and_purges_and_late_writes_never_reach_core(self):
        other = self.other_store()  # Loaded before any of the binds below.
        master = self.session('rocko')
        stream = operation_stream_id(master, 'w19-mi-one')
        self.store.bind_stream_branch(stream, 'mi-branch')
        self.append_operation('w19-mi-one', 'from-b', store=other)
        branch_file = self.store.branch_database_path('mi-branch')
        self.assertEqual(self.rows_in(self.store.database_path, stream), 0)
        self.assertEqual(self.rows_in(branch_file, stream), 1)
        self.assertEqual(other.stream_branch(stream), 'mi-branch')

        # Even with a stale route cache, the core append sees the bind inside its write lock and redirects.
        stale = self.other_store()
        second = operation_stream_id(master, 'w19-mi-two')
        self.store.bind_stream_branch(second, 'mi-branch')
        stale._routes_generation = None
        with mock.patch.object(stale, '_route_generation', return_value=None):
            stale._branch_routes.pop(second, None)
            self.append_operation('w19-mi-two', 'stale', store=stale)
        self.assertEqual(self.rows_in(self.store.database_path, second), 0)
        self.assertEqual(self.rows_in(branch_file, second), 1)

        frozen = self.other_store()  # Its routes predate the purge and are kept frozen below.
        receipt = self.store.purge_branch('mi-branch')
        self.assertEqual(set(receipt['purged_streams']), {stream, second})
        self.assertFalse(branch_file.exists())
        with self.assertRaises(HarnessBranchPurgedError):
            other.bind_stream_branch(operation_stream_id(master, 'w19-mi-three'), 'mi-branch')
        with self.assertRaises(HarnessBranchPurgedError):
            other._open_branch('mi-branch')
        self.assertEqual(other.read_stream(stream), ())
        self.assertIsNone(other.stream_branch(stream))
        # Late writes to a purged stream: refused by every instance, the core transaction included.
        with self.assertRaises(HarnessStreamPurgedError):
            self.append_operation('w19-mi-one', 'late')
        with self.assertRaises(HarnessStreamPurgedError):
            other.bind_stream_branch(stream, 'another-branch')
        with mock.patch.object(frozen, '_route_generation', return_value=None):
            frozen._branch_routes.pop(stream, None)
            with self.assertRaises(HarnessStreamPurgedError):
                self.append_operation('w19-mi-one', 'frozen', store=frozen)
        self.assertEqual(self.rows_in(self.store.database_path, stream), 0)
        self.assertFalse(branch_file.exists())

    def test_a_purged_session_routes_no_new_operation_into_core(self):
        self._make('t-sub', 'rocko', 'sub_orchestrator')
        self.append('t-sub', 'Session words.')
        session = self.session('t-sub')
        self.assertTrue(self.store.purge_branch('t-sub')['db_removed'])
        self.assertTrue(self.store.is_stream_purged(session_stream_id(session)))
        new_stream = operation_stream_id(session, 'w19-after-purge')
        for store in (self.store, self.other_store()):
            with self.assertRaises(HarnessStreamPurgedError):
                self.append_operation('w19-after-purge', 'late', store=store, session=session)
        self.assertEqual(self.rows_in(self.store.database_path, new_stream), 0)

    def test_disposal_never_races_an_open_or_recreates_the_file(self):
        master = self.session('rocko')
        stream = operation_stream_id(master, 'w19-dispose-op')
        self.store.bind_stream_branch(stream, 'dispose-b')
        self.append_operation('w19-dispose-op', 'before')
        path = self.store.branch_database_path('dispose-b')
        held = self.store._open_branch('dispose-b')  # A reference a thread obtained before the purge.
        self.assertIsNone(held._wal_holder)  # Branch stores keep no idle connection open.
        foreign = HarnessEventStore(path, _is_branch=True, _create=False)  # Like another process's store.
        self.assertTrue(self.store.purge_branch('dispose-b')['db_removed'])
        self.assertFalse(path.exists())
        with self.assertRaises(HarnessBranchPurgedError):
            held.read_stream(stream)
        # Even where the disposal mark is unknown (another process), a connection opens the existing file only.
        from agent_rocko import harness_event_store
        harness_event_store._DISPOSED_BRANCH_FILES.discard(os.fspath(path))
        try:
            with self.assertRaises(sqlite3.OperationalError):
                foreign.read_stream(stream)
        finally:
            harness_event_store._DISPOSED_BRANCH_FILES.add(os.fspath(path))
        self.assertFalse(path.exists())
        self.assertTrue(self.store.complete_branch_purge('dispose-b'))

        # An open and a disposal of one branch are mutually exclusive (one cross-process branch lock).
        with self.store._branch_io_lock('lock-b'):
            with mock.patch.object(self.store, 'busy_timeout_ms', 50):
                with self.assertRaises(Exception):
                    with self.other_store()._branch_io_lock('lock-b'):
                        pass

    def test_a_stale_writer_in_another_process_is_refused_after_a_failed_unlink(self):
        master = self.session('rocko')
        stream = operation_stream_id(master, 'w19-stale-op')
        self.store.bind_stream_branch(stream, 'stale-b')
        self.append_operation('w19-stale-op', 'before')
        path = self.store.branch_database_path('stale-b')
        writer = self.other_store()._store_for_stream(stream)  # Another process resolved its append before the purge.
        real_unlink = Path.unlink

        def refuse(item, *args, **kwargs):
            if item.name == path.name:
                raise PermissionError('simulated locked file')
            return real_unlink(item, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', refuse):
            with self.assertRaises(PermissionError):
                self.store.purge_branch('stale-b')
        self.assertTrue(path.is_file())
        harness_event_store._DISPOSED_BRANCH_FILES.discard(os.fspath(path))  # That process never saw the disposal.
        try:
            self.assertFalse(writer._disposed)
            with self.assertRaises(HarnessBranchPurgedError):
                writer._append_here(
                    command_id='w19-stale-late', command={'tag': 'late'}, stream_id=stream, stream_kind='operation',
                    session=master, operation_id='w19-stale-op', correlation_id='w19-stale-late',
                    events=(HarnessEventSpec('orchestrator.operation.note', {'tag': 'late'}),))
        finally:
            harness_event_store._DISPOSED_BRANCH_FILES.add(os.fspath(path))
        self.assertEqual(self.rows_in(path, stream), 1)
        self.assertTrue(self.store.purge_branch('stale-b')['db_removed'])  # The retry finishes it.
        self.assertTrue(self.store.complete_branch_purge('stale-b'))

    def test_a_completed_disposal_leaves_no_guard_lock_file(self):
        stream = operation_stream_id(self.session('rocko'), 'w19-guard-op')
        self.store.bind_stream_branch(stream, 'guard-b')
        self.append_operation('w19-guard-op', 'x')
        guard = harness_event_store._branch_guard_file(self.store.branch_database_path('guard-b'))
        self.assertTrue(guard.is_file())
        self.assertTrue(self.store.purge_branch('guard-b')['db_removed'])
        self.assertTrue(self.store.complete_branch_purge('guard-b'))
        self.assertFalse(guard.exists())
        with self.assertRaises(HarnessBranchPurgedError):
            self.store._open_branch('guard-b')
        self.assertFalse(guard.exists())

    def test_a_head_read_of_a_bound_stream_creates_no_branch_file(self):
        stream = operation_stream_id(self.session('rocko'), 'w19-head-op')
        self.store.bind_stream_branch(stream, 'head-b')
        path = self.store.branch_database_path('head-b')
        guard = harness_event_store._branch_guard_file(path)
        self.assertIsNone(self.store.read_stream_head(stream))
        self.assertIsNone(self.other_store().read_stream_head(stream))
        self.assertFalse(path.exists())
        self.assertFalse(guard.exists())
        self.append_operation('w19-head-op', 'x')
        self.assertEqual(self.store.read_stream_head(stream)[0], 1)

    def test_a_stale_open_after_a_completed_disposal_recreates_no_lock_file(self):
        stream = operation_stream_id(self.session('rocko'), 'w19-relock-op')
        self.store.bind_stream_branch(stream, 'relock-b')
        self.append_operation('w19-relock-op', 'x')
        path = self.store.branch_database_path('relock-b')
        guard = harness_event_store._branch_guard_file(path)
        stale = self.other_store()._store_for_stream(stream)  # Another process resolved the branch before the purge.
        self.assertTrue(self.store.purge_branch('relock-b')['db_removed'])
        self.assertTrue(self.store.complete_branch_purge('relock-b'))
        self.assertFalse(guard.exists())
        harness_event_store._DISPOSED_BRANCH_FILES.discard(os.fspath(path))  # That process never saw the disposal.
        try:
            self.assertFalse(stale._disposed)
            with self.assertRaises(HarnessBranchPurgedError):
                stale.read_stream(stream)
        finally:
            harness_event_store._DISPOSED_BRANCH_FILES.add(os.fspath(path))
        self.assertFalse(guard.exists())
        self.assertFalse(path.exists())

    def test_live_connections_hold_off_disposal_and_the_manifest_is_read_under_the_locks(self):
        master = self.session('rocko')
        stream = operation_stream_id(master, 'w19-live-op')
        self.store.bind_stream_branch(stream, 'live-b')
        self.append_operation('w19-live-op', 'x')
        path = self.store.branch_database_path('live-b')
        quick = HarnessEventStore(self.store.database_path, busy_timeout_ms=200)  # Like another process.
        self.others.append(quick)
        with self.store.read_snapshot():
            self.assertEqual(len(self.store.read_stream(stream)), 1)  # A live (pinned) branch connection.
            with self.assertRaises(HarnessEventStoreError):
                quick.purge_branch('live-b')
            # Refused before anything was committed: no manifest, no tombstone, the file untouched.
            self.assertTrue(path.is_file())
            self.assertIsNone(quick.branch_purge_status('live-b'))
            self.assertFalse(quick.is_stream_purged(stream))
            self.assertEqual(len(self.store.read_stream(stream)), 1)

        # The file's operations are read (and the manifest committed) while no open and no connection can start.
        real_read, probes = harness_event_store._read_branch_file, []

        def probing_read(file_path, timeout_s):
            for attempt in (lambda: quick._branch_io_lock('live-b'),
                            lambda: quick._branch_file_guard(file_path, exclusive=False)):
                try:
                    with attempt():
                        probes.append('entered')
                except Exception:
                    probes.append('blocked')
            return real_read(file_path, timeout_s)

        with mock.patch.object(harness_event_store, '_read_branch_file', side_effect=probing_read):
            receipt = self.store.purge_branch('live-b')
        self.assertTrue(probes)
        self.assertEqual(set(probes), {'blocked'})
        self.assertEqual(receipt['purged_operations'], ['w19-live-op'])
        self.assertFalse(path.exists())

    def test_failed_purges_back_off_and_never_starve_newer_ones(self):
        for name in self.store.incomplete_branch_purges(now_ms=FAR_FUTURE_MS, limit=64):
            self.store.complete_branch_purge(name)  # Earlier tests' removed branches: settle them first.
        self.assertEqual(self.store.incomplete_branch_purges(now_ms=FAR_FUTURE_MS), [])
        master = self.session('rocko')
        for name in ('stuck-a', 'stuck-b', 'fresh-c'):
            self.store.bind_stream_branch(operation_stream_id(master, f'w19-{name}'), name)
            self.append_operation(f'w19-{name}', 'x')
        real_unlink = Path.unlink
        stuck_files = {self.store.branch_database_path(name).name for name in ('stuck-a', 'stuck-b')}

        def refuse(path, *args, **kwargs):
            if path.name in stuck_files:
                raise PermissionError('simulated locked file')
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', refuse):
            for name in ('stuck-a', 'stuck-b'):
                with self.assertRaises(PermissionError):
                    self.store.purge_branch(name)
        self.store.purge_branch('fresh-c')  # Removed, not yet marked complete: due now.
        now = time.time_ns() // 1_000_000
        self.assertEqual(self.store.incomplete_branch_purges(now_ms=now, limit=1), ['fresh-c'])
        self.assertEqual(self.store.incomplete_branch_purges(now_ms=now), ['fresh-c'])
        first = self.store.branch_purge_status('stuck-a')
        self.assertEqual(first['attempts'], 1)
        self.assertTrue(now + 25_000 <= first['next_retry_at_ms'] <= now + 35_000)
        self.store.defer_branch_purge('stuck-a', now_ms=now)
        self.assertEqual(self.store.branch_purge_status('stuck-a')['next_retry_at_ms'], now + 60_000)
        for _ in range(10):
            self.store.defer_branch_purge('stuck-a', now_ms=now)
        self.assertEqual(self.store.branch_purge_status('stuck-a')['next_retry_at_ms'], now + 30 * 60 * 1000)
        self.assertEqual(set(self.store.incomplete_branch_purges(now_ms=FAR_FUTURE_MS)),
                         {'stuck-a', 'stuck-b', 'fresh-c'})

        # The maintenance tick only starts one background pass and returns at once.
        release, started = threading.Event(), []

        def slow_pass(**_options):
            started.append(1)
            release.wait(5)
            return 0

        self.fabric._branch_purge_resume_after = 0.0
        with mock.patch.object(self.fabric, '_resume_incomplete_branch_purges', side_effect=slow_pass):
            self.fabric._start_branch_purge_resume()
            self.fabric._branch_purge_resume_after = 0.0
            self.fabric._start_branch_purge_resume()  # Still running: no second thread.
            thread = self.fabric._branch_purge_thread
            release.set()
            thread.join(5)
        self.fabric._branch_purge_resume_after = float('inf')
        self.assertEqual(len(started), 1)


class BranchHistoryRevision(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ('r-sub', 'q-sub', 'q2-sub', 'pv-sub', 'scan-sub'):
            cls._make(name, 'rocko', 'sub_orchestrator')

    def test_a_proof_raced_by_a_disposal_while_its_connection_opens_is_a_clean_false(self):
        self.append('pv-sub', 'Proof words.')
        stream = session_stream_id(self.session('pv-sub'))
        revision, head = self.store.stream_history_revision(stream), self.store.read_stream_head(stream)
        branch = self.store._open_branch('pv-sub')
        real_new, disposed = branch._new_connection, []

        def dispose_first(*args, **kwargs):
            if not disposed:
                disposed.append(self.other_store().purge_branch('pv-sub')['db_removed'])
            return real_new(*args, **kwargs)

        with mock.patch.object(branch, '_new_connection', side_effect=dispose_first):
            self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], revision))
        self.assertEqual(disposed, [True])

    def test_multi_store_scans_skip_branch_purged_mid_scan(self):
        self.append('rocko', 'Core words.', tag='core-scan')
        self.append('scan-sub', 'Branch words.', tag='branch-scan')
        core_stream = session_stream_id(self.session('rocko'))
        branch_stream = session_stream_id(self.session('scan-sub'))
        branch = self.store._open_branch('scan-sub')
        real_all_stores = self.store._all_stores
        # Purge the branch, then simulate a concurrent scan that already held its handle from _all_stores().
        self.assertTrue(self.store.purge_branch('scan-sub')['db_removed'])
        with mock.patch.object(self.store, '_all_stores', return_value=(*real_all_stores(), branch)):
            streams = self.store.enumerate_streams()
            self.assertIn(core_stream, {item.stream_id for item in streams})
            creations = self.store.enumerate_workflow_creations(session=self.session('rocko'))
            self.assertIsInstance(creations, tuple)
            self.assertIsNone(self.store.read_command_range('nonexistent-command-id'))
            from types import SimpleNamespace
            route = SimpleNamespace(provider_id='openai', model='gpt', endpoint_origin='https://api.openai.com')
            self.assertFalse(self.store.has_paused_chat_on(route))
        times = self.store.newest_event_times((core_stream, branch_stream), ('chat.user.message',))
        self.assertIn(core_stream, times)
        self.assertNotIn(branch_stream, times)
        self.assertEqual(
            self.store.routing_scan_records((branch_stream,), self.store.context_history_revision()),
            {},
        )

    def test_proofs_check_the_tombstone_before_the_branch_and_inside_its_write(self):
        # During a failed unlink the routes stay; a fresh instance still gets a clean refusal, not an open error.
        self.append('q-sub', 'Proof words.')
        stream = session_stream_id(self.session('q-sub'))
        revision, head = self.store.stream_history_revision(stream), self.store.read_stream_head(stream)
        branch_name = self.store.branch_database_path('q-sub').name
        real_unlink = Path.unlink

        def refuse(path, *args, **kwargs):
            if path.name == branch_name:
                raise PermissionError('simulated locked file')
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', refuse):
            with self.assertRaises(PermissionError):
                self.store.purge_branch('q-sub')
        fresh = self.other_store()
        self.assertEqual(fresh.stream_branch(stream), 'q-sub')
        self.assertFalse(fresh.save_verified_prefix(stream, head[0], head[1], revision))
        self.assertIsNone(fresh.stream_history_revision(stream))
        self.assertIsNone(fresh.verified_prefix(stream, revision))

        # A tombstone committed after the branch was resolved (another instance) refuses the proof inside the
        # branch's write transaction: nothing is written to the branch file.
        self.append('q2-sub', 'More proof words.')
        stream = session_stream_id(self.session('q2-sub'))
        revision, head = self.store.stream_history_revision(stream), self.store.read_stream_head(stream)
        real_core = self.store.context_history_revision

        def core_then_tombstone():
            value = real_core()
            with closing(sqlite3.connect(self.store.database_path)) as db, db:
                db.execute("INSERT OR IGNORE INTO harness_purged_streams VALUES (?, 'q2-sub', 1)", (stream,))
            return value

        with mock.patch.object(self.store, 'context_history_revision', side_effect=core_then_tombstone):
            self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], revision))
        self.assertIsNone(self.store._open_branch('q2-sub').verified_prefix(stream, tuple(revision)))

    def test_branch_proofs_need_the_branch_revision(self):
        for index in range(3):
            self.append('r-sub', f'message {index}', tag=f'r{index}')
        stream = session_stream_id(self.session('r-sub'))
        core = self.store.context_history_revision()
        revision = self.store.stream_history_revision(stream)
        self.assertNotEqual(revision, core)
        self.assertEqual(tuple(revision[:4]), tuple(core))
        head = self.store.read_stream_head(stream)
        self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], core))  # Core-only: refused.
        self.assertTrue(self.store.save_verified_prefix(stream, head[0], head[1], revision))
        self.assertEqual(self.store.verified_prefix(stream, revision), head)

        windows = self.fabric.context_checkpoints.history_windows
        source = ContextSourceReceipt(stream, 1, head[0], head[0], head[1])
        windows.verify(source)
        self.assertEqual(windows.prefixes[(stream, 1)].revision, revision)

        # A rewrite inside the branch file moves only the branch revision.
        with closing(sqlite3.connect(self.store.branch_database_path('r-sub'))) as db, db:
            db.execute('UPDATE harness_events SET occurred_at_ns=occurred_at_ns WHERE stream_id=?', (stream,))
        self.assertEqual(self.store.context_history_revision(), core)
        moved = self.store.stream_history_revision(stream)
        self.assertNotEqual(moved, revision)
        self.assertEqual(windows._revision(stream), moved)
        self.assertIsNone(self.store.verified_prefix(stream, moved))
        self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], revision))
        self.assertTrue(self.store.save_verified_prefix(stream, head[0], head[1], moved))

        # A purged stream has no revision and takes no proof, not even with the unchanged core revision.
        self.store.purge_branch('r-sub')
        self.assertIsNone(self.store.stream_history_revision(stream))
        self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], core))
        self.assertFalse(self.store.save_verified_prefix(stream, head[0], head[1], moved))


class RetirementAdmission(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ('f-sub', 's-sub', 'a-sub', 'm-sub', 'n-sub', 'c-sub', 'bad-sub', 'good-sub'):
            cls._make(name, 'rocko', 'sub_orchestrator')
        for name in ('p-sub', 'g-sub', 'i-sub', 'd-sub'):
            cls._make(name, 'rocko', 'sub_orchestrator', depth=2)
        cls._make('i-w', 'i-sub', 'worker')
        cls._make('d-w', 'd-sub', 'worker')

    def _child(self, capsule_id, parent):
        return self._make(capsule_id, parent, 'worker')

    def test_retirement_fences_every_admission_path_until_it_is_done(self):
        attempts = []
        original = self.fabric.transition_capsule

        def transition(**kwargs):
            for attempt in (lambda: self.registry.turn('f-sub', 'w19-sneak',
                                                       retiring_error_factory=self.fabric._retiring_error),
                            lambda: self.fabric._admit_capsules(('f-sub',))):
                try:
                    with attempt():
                        attempts.append('admitted')
                except ApplicationServiceError as error:
                    attempts.append(error.code)
            with self.assertRaises(HarnessNotificationDeferred):
                self.fabric.notify(capsule_id='f-sub', notice=None, validate_notice=None)
            with self.assertRaises(ApplicationServiceError):
                self.fabric.chat(capsule_id='f-sub', request_id='w19-chat', prompt='hi')
            with self.assertRaises(ApplicationServiceError):
                self.fabric.enqueue_message(message_id='w19-msg', sender_capsule_id='user',
                                            recipient_capsule_id='f-sub', message_type='assignment',
                                            visibility='private', payload={'text': 'x'}, deadline_at_ns=None,
                                            command_id='w19-msg')
            return original(**kwargs)

        with mock.patch.object(self.fabric, 'transition_capsule', side_effect=transition):
            self.retire('f-sub')
        self.assertTrue(attempts)
        self.assertEqual(set(attempts), {'orchestrators.capsule_retiring'})
        self.assertEqual((self.fabric._retiring_capsules, self.fabric._active_admissions), (set(), {}))
        with self.assertRaises(ApplicationServiceError):
            with self.fabric._admit_capsules(('f-sub',)):
                pass  # Archived now.
        # A message to an archived recipient is refused by the fabric and, under its lease, by the graph.
        with self.assertRaises(ApplicationServiceError):
            self.fabric.enqueue_message(message_id='w19-msg2', sender_capsule_id='user', recipient_capsule_id='f-sub',
                                        message_type='assignment', visibility='private', payload={'text': 'x'},
                                        deadline_at_ns=None, command_id='w19-msg2')
        snapshot = self.fabric.agent_graph.snapshot()
        mailbox = next(item for item in snapshot.mailboxes if item.owner_agent_id == 'f-sub')
        with self.assertRaises(DurableAgentGraphConflict):
            self.fabric.agent_graph.enqueue_message(
                expected_graph_revision=snapshot.revision, expected_mailbox_revision=mailbox.revision,
                message_id='w19-msg3', sender_agent_id='user', recipient_agent_id='f-sub', message_type='assignment',
                visibility='private', created_at_ns=time.time_ns(), deadline_at_ns=None, payload={'text': 'x'},
                command_id='w19-msg3')

    def test_a_stopped_turn_and_any_reserved_admission_keep_retirement_out(self):
        with self.registry.turn('s-sub', 'w19-stopped') as stop:
            stop.set()  # Stop was signalled, but the handler has not left the turn yet.
            self.assertBusy('s-sub', 'w19-retire-s-sub-1')
        with self.fabric._admit_capsules(('a-sub',)):
            self.assertBusy('a-sub', 'w19-retire-a-sub-1')
        self.assertEqual(self.fabric._active_admissions, {})

        # A message being enqueued and a chat in its pre-registration work both hold their capsule's admission.
        original_enqueue, seen = self.fabric.agent_graph.enqueue_message, []

        def enqueue_while_retiring(**kwargs):
            try:
                self.retire('m-sub', 'w19-retire-m-sub-1')
            except ApplicationServiceError as error:
                seen.append(error.code)
            return original_enqueue(**kwargs)

        with mock.patch.object(self.fabric.agent_graph, 'enqueue_message', side_effect=enqueue_while_retiring):
            self.fabric.enqueue_message(message_id='w19-m', sender_capsule_id='user', recipient_capsule_id='m-sub',
                                        message_type='assignment', visibility='private', payload={'text': 'x'},
                                        deadline_at_ns=None, command_id='w19-m')

        class Stop(Exception):
            pass

        def capsule_while_retiring(capsule_id):
            try:
                self.retire('c-sub', 'w19-retire-c-sub-1')
            except ApplicationServiceError as error:
                seen.append(error.code)
            raise Stop()

        with mock.patch.object(self.fabric, 'harness', object()), \
                mock.patch.object(self.fabric, '_chat_capsule', side_effect=capsule_while_retiring):
            with self.assertRaises(Stop):
                self.fabric.chat(capsule_id='c-sub', request_id='w19-c', prompt='hello')
        self.assertEqual(seen, ['orchestrators.retire_busy', 'orchestrators.retire_busy'])
        self.assertEqual((self.status('m-sub'), self.status('c-sub')), ('active', 'active'))
        for name in ('s-sub', 'a-sub', 'm-sub', 'c-sub'):
            self.assertEqual(self.retire(name)['retired'], [name])

    def test_children_cannot_slip_past_a_retirement(self):
        # While the parent is fenced, no child is created under it.
        original, refused = self.fabric.transition_capsule, []

        def transition(**kwargs):
            if not refused:
                try:
                    self._child('p-late', 'p-sub')
                except ApplicationServiceError as error:
                    refused.append(error.code)
            return original(**kwargs)

        with mock.patch.object(self.fabric, 'transition_capsule', side_effect=transition):
            self.retire('p-sub')
        self.assertEqual(refused, ['orchestrators.capsule_retiring'])
        self.assertNotIn('p-late', {item.capsule_id for item in self.fabric.agent_graph.snapshot().capsules})

        # A child being published makes retirement refuse (its parent's admission is held).
        original_create, seen = self.fabric.agent_graph.create_capsule, []

        def create_while_retiring(*args, **kwargs):
            try:
                self.retire('g-sub', 'w19-retire-g-sub-1')
            except ApplicationServiceError as error:
                seen.append(error.code)
            return original_create(*args, **kwargs)

        with mock.patch.object(self.fabric.agent_graph, 'create_capsule', side_effect=create_while_retiring):
            self._child('g-one', 'g-sub')
        self.assertEqual(seen, ['orchestrators.retire_busy'])

        # A child published after retirement read the subtree, but before its fence: refused, nothing archived.
        real_fence = self.registry.fence_idle

        def fence_after_new_child(capsule_ids):
            self._child('g-two', 'g-sub')
            return real_fence(capsule_ids)

        with mock.patch.object(self.registry, 'fence_idle', side_effect=fence_after_new_child):
            with self.assertRaises(ApplicationServiceError) as caught:
                self.retire('g-sub', 'w19-retire-g-sub-2')
        self.assertEqual(caught.exception.code, 'orchestrators.retire_busy')
        self.assertIn('g-two', str(caught.exception))
        self.assertEqual({self.status(name) for name in ('g-sub', 'g-one', 'g-two')}, {'active'})
        self.assertTrue(self.store.branch_database_path('g-sub').parent.is_dir())
        self.assertIsNone(self.store.branch_purge_status('g-sub'))
        result = self.retire('g-sub')
        self.assertEqual((result['retired'], result['purged_branches']), (['g-one', 'g-sub', 'g-two'], ['g-one', 'g-sub', 'g-two']))

    def test_only_a_retirement_of_the_whole_branch_authorizes_its_disposal(self):
        self._make('v-sub', 'rocko', 'sub_orchestrator', depth=1)
        self._child('v-w', 'v-sub')
        self.append('v-sub', 'Owner words.')
        branch_file = self.store.branch_database_path('v-sub')
        result = self.retire('v-sub', include_descendants=False)
        self.assertEqual((result['retired'], result['purged_branches']), (['v-sub'], []))
        self.retire('v-w', include_descendants=False)
        # Every member is archived now, but no retirement covered the whole branch: nothing authorizes disposal.
        self.assertIsNone(self.store.branch_purge_status('v-sub'))
        self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 0)
        self.assertTrue(branch_file.is_file())
        # Retiring the subtree (all archived already) records the intent and disposes of the branch.
        result = self.retire('v-sub', 'w19-retire-v-sub-all')
        self.assertEqual((result['retired'], result['already_archived'], result['purged_branches']),
                         ([], ['v-sub', 'v-w'], ['v-sub', 'v-w']))
        status = self.store.branch_purge_status('v-sub')
        self.assertEqual((status['complete'], status['command_id']), (True, 'w19-retire-v-sub-all'))
        self.assertFalse(branch_file.exists())

    def test_an_unstarted_intent_is_withdrawn_and_a_started_one_is_finished_by_maintenance(self):
        self.append('i-sub', 'Intent words.')
        stream = session_stream_id(self.session('i-sub'))
        branch_file = self.store.branch_database_path('i-sub')
        original = self.fabric.transition_capsule

        def refuse_all(**_kwargs):
            raise RuntimeError('simulated graph failure before any archive')

        with mock.patch.object(self.fabric, 'transition_capsule', side_effect=refuse_all):
            with self.assertRaises(RuntimeError):
                self.retire('i-sub', 'w19-retire-i-1')
        self.assertIsNone(self.store.branch_purge_status('i-sub'))  # Withdrawn: nothing was archived.
        self.assertEqual((self.status('i-sub'), self.status('i-w')), ('active', 'active'))

        def crash_after_the_worker(**kwargs):
            if kwargs['capsule_id'] == 'i-sub':
                raise RuntimeError('simulated crash after the first archive')
            return original(**kwargs)

        with mock.patch.object(self.fabric, 'transition_capsule', side_effect=crash_after_the_worker):
            with self.assertRaises(RuntimeError):
                self.retire('i-sub', 'w19-retire-i-2')
        status = self.store.branch_purge_status('i-sub')
        self.assertEqual((status['status'], status['command_id'], status['capsule_ids'], status['filename']),
                         ('authorized', 'w19-retire-i-2', ['i-sub'], self.rel(branch_file)))
        self.assertEqual((self.status('i-sub'), self.status('i-w')), ('active', 'archived'))
        # An intent is not a tombstone: the branch is untouched and readable until its disposal starts.
        self.assertFalse(self.store.is_stream_purged(stream))
        self.assertEqual(len(self.store.read_stream(stream)), 1)
        # Maintenance finishes the authorized archival (same step ids) and then the disposal of both branches.
        self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 2)
        self.assertEqual(self.status('i-sub'), 'archived')
        archive_step = self.fabric._retire_step_ids('w19-retire-i-2', 'i-sub')[1]
        self.assertTrue(self.store.read_correlation(self.fabric.agent_graph.stream_id, archive_step))
        self.assertTrue(self.store.branch_purge_status('i-sub')['complete'])
        self.assertTrue(self.store.branch_purge_status('i-w')['complete'])
        self.assertFalse(branch_file.exists())

    def test_a_failure_before_the_manifest_backs_off_and_starves_no_other_branch(self):
        for name in ('bad-sub', 'good-sub'):
            self.append(name, 'Words.')
        bad_file = self.store.branch_database_path('bad-sub')
        # Both retirements stop after archiving (their intents stay, as after a crash before the purge).
        with mock.patch.object(self.fabric, '_reclaim_retired_branches', return_value=([], 0)):
            self.retire('bad-sub')
            self.retire('good-sub')
        self.assertEqual({self.store.branch_purge_status(name)['status'] for name in ('bad-sub', 'good-sub')},
                         {'authorized'})
        real_read = harness_event_store._read_branch_file

        def unreadable(path, *args, **kwargs):
            if Path(path) == bad_file:  # Its operations can't be read before the manifest.
                raise sqlite3.DatabaseError('file is not a database')
            return real_read(path, *args, **kwargs)

        now = time.time_ns() // 1_000_000
        due = self.store.incomplete_branch_purges(now_ms=now, limit=64)
        self.assertLess(due.index('bad-sub'), due.index('good-sub'))
        for name in [item for item in due if item not in ('bad-sub', 'good-sub')]:
            self.store.defer_branch_purge(name)  # Earlier tests' rows: out of the way.
        with mock.patch.object(harness_event_store, '_read_branch_file', side_effect=unreadable):
            self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, limit=1, now_ms=now), 0)
            bad = self.store.branch_purge_status('bad-sub')
            self.assertEqual((bad['status'], bad['attempts']), ('authorized', 1))
            self.assertGreater(bad['next_retry_at_ms'], now)
            self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, limit=1, now_ms=now), 1)
        self.assertTrue(self.store.branch_purge_status('good-sub')['complete'])
        self.assertTrue(bad_file.is_file())
        self.assertNotIn('bad-sub', self.store.incomplete_branch_purges(now_ms=now))
        # Once readable again, the backed-off intent is finished at its retry time.
        self.fabric._resume_incomplete_branch_purges(force=True, now_ms=bad['next_retry_at_ms'])
        self.assertTrue(self.store.branch_purge_status('bad-sub')['complete'])
        self.assertFalse(bad_file.exists())

    def test_archived_targets_with_active_work_keep_retirement_and_its_resume_out(self):
        self._make('z-sub', 'rocko', 'sub_orchestrator', depth=1)
        self._child('z-w', 'z-sub')
        self.append('z-sub', 'Owner words.')
        branch_file = self.store.branch_database_path('z-sub')
        with self.registry.turn('z-w', 'w19-held'):
            for name in ('z-w', 'z-sub'):  # Ordinary transitions archive both while the turn is still running.
                self.fabric.transition_capsule(capsule_id=name, status='cancelled', checkpoint_id=None,
                                               command_id=f'w19-{name}-cancel')
                self.fabric.transition_capsule(capsule_id=name, status='archived', checkpoint_id=None,
                                               command_id=f'w19-{name}-archive')
            with self.assertRaises(ApplicationServiceError) as caught:
                self.retire('z-sub', 'w19-retire-z-1')
            self.assertEqual(caught.exception.code, 'orchestrators.retire_busy')
        with self.fabric._admit_capsules(('z-sub',), refuse_archived=False):  # E.g. a draining supervisor's.
            with self.assertRaises(ApplicationServiceError):
                self.retire('z-sub', 'w19-retire-z-2')
        self.assertIsNone(self.store.branch_purge_status('z-sub'))
        self.assertTrue(branch_file.is_file())
        # An intent left for maintenance waits while an archived member is still busy, then finishes.
        with mock.patch.object(self.fabric, '_reclaim_retired_branches', return_value=([], 0)):
            self.retire('z-sub', 'w19-retire-z-3')
        with self.registry.turn('z-sub', 'w19-held-again'), self.registry.turn('z-w', 'w19-held-w'):
            self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 0)
            self.assertTrue(branch_file.is_file())
        self.assertEqual(self.store.branch_purge_status('z-sub')['attempts'], 1)
        self.assertEqual(self.fabric._retiring_capsules, set())
        self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 2)
        self.assertFalse(branch_file.exists())

    def test_a_failed_intent_withdraws_every_intent_its_call_recorded(self):
        for name in ('ia-sub', 'ib-sub'):
            self._make(name, 'rocko', 'sub_orchestrator')
            self.append(name, 'Words.')
        real = self.store.authorize_branch_disposal

        def fail_second(branch_id, **kwargs):
            if branch_id == 'ib-sub':
                raise HarnessEventStoreIntegrityError('simulated unreadable legacy identity')
            return real(branch_id, **kwargs)

        with mock.patch.object(self.store, 'authorize_branch_disposal', side_effect=fail_second):
            with self.assertRaises(HarnessEventStoreIntegrityError):
                self.fabric.retire_capsules(principal_id=SYSTEM, capsule_ids=['ia-sub', 'ib-sub'],
                                            include_descendants=True, command_id='w19-retire-iab')
        self.assertEqual((self.store.branch_purge_status('ia-sub'), self.store.branch_purge_status('ib-sub')),
                         (None, None))
        self.assertEqual({self.status('ia-sub'), self.status('ib-sub')}, {'active'})
        self.assertEqual(self.fabric._retiring_capsules, set())

    def test_a_draining_supervisor_and_operation_creation_keep_every_participant_admitted(self):
        release, entered = threading.Event(), threading.Event()
        supervisor = object.__new__(RecursiveOperationSupervisor)
        supervisor.debug_log = None
        supervisor.operation_graph = SimpleNamespace(stream_id='w19-drain-op', event_store=self.store)
        paused = SimpleNamespace(status='paused', workloads=())
        supervisor._snapshot = lambda: paused

        def run_owned(**_options):
            entered.set()
            release.wait(10)  # The owner thread's final durable writes and cleanup, still running.
            return 'settled'

        supervisor._run_owned = run_owned
        try:
            result = supervisor.run(run_id='w19-drain',
                                    owner_admission=lambda: self.fabric._admit_capsules(('d-sub', 'd-w')))
            self.assertEqual(result.status, 'draining')
            self.assertTrue(entered.is_set())
            self.assertEqual(self.fabric._active_admissions, {'d-sub': 1, 'd-w': 1})
            self.assertBusy('d-sub', 'w19-retire-d-sub-1')
        finally:
            release.set()
        self.assertTrue(supervisor.wait_for_drain(10))
        self.assertEqual(self.fabric._active_admissions, {})
        # A fenced participant is refused before the run starts anything.
        self.registry.fence_idle({'d-w'})
        try:
            with self.assertRaises(ApplicationServiceError):
                supervisor.run(run_id='w19-drain-2',
                               owner_admission=lambda: self.fabric._admit_capsules(('d-sub', 'd-w')))
        finally:
            self.registry.unfence({'d-w'})
        self.assertEqual(self.fabric._active_admissions, {})

        # Operation creation reserves the owner and every workload capsule, not only the owner.
        seen = []

        class Stop(Exception):
            pass

        @contextmanager
        def record(capsule_ids, **_options):
            seen.append(tuple(capsule_ids))
            raise Stop()
            yield

        spec = {'workload_id': 'w19-wl', 'capsule_id': 'd-w', 'routing_phase': 'execute', 'depends_on': [],
                'role': 'worker'}
        with mock.patch.object(self.fabric, 'harness', mock.MagicMock()), \
                mock.patch.object(self.fabric, 'resource_broker', mock.MagicMock()), \
                mock.patch.object(self.fabric, '_normalize_workload_specs', return_value=(spec,)), \
                mock.patch.object(self.fabric, '_validated_operation_capsules', return_value={}), \
                mock.patch.object(self.fabric, '_validate_operation_session_policies'), \
                mock.patch.object(self.fabric, '_project_operation_graph', return_value=None), \
                mock.patch.object(self.fabric, '_operation_authority',
                                  return_value=SimpleNamespace(snapshot=lambda: None, stream_id='w19-op-stream')), \
                mock.patch.object(self.fabric, '_admit_capsules', side_effect=record):
            with self.assertRaises(Stop):
                self.fabric.create_operation(operation_id='w19-op', owner_capsule_id='d-sub', workloads=[{}],
                                             attached_client_ids=[], command_id='w19-op-create')
        self.assertEqual(seen, [('d-sub', 'd-w')])

    def test_a_failed_purge_resumes_from_its_manifest_and_stays_tombstoned(self):
        self.append('n-sub', 'Branch words to purge.')
        stream = session_stream_id(self.session('n-sub'))
        self.fabric.historical_archive.refresh(default_chat_history_binding(stream, 'n-sub'))
        branch_file = self.store.branch_database_path('n-sub')
        self.assertTrue(branch_file.is_file())
        real_unlink, failures = Path.unlink, []

        def flaky_unlink(path, *args, **kwargs):
            if path.parent.name in ('branches', 'v2') and not failures:
                failures.append(path.name)
                raise PermissionError('simulated unlink failure')
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', flaky_unlink):
            result = self.retire('n-sub')
        self.assertEqual(failures, [branch_file.name])
        self.assertEqual((result['retired'], result['purged_branches']), (['n-sub'], []))
        manifest = self.store.branch_purge_status('n-sub')
        self.assertEqual((manifest['db_removed'], manifest['complete'], manifest['attempts']), (False, False, 1))
        self.assertEqual(manifest['purged_streams'], [stream])
        self.assertTrue(branch_file.is_file())
        self.assertEqual(self.store.stream_branch(stream), 'n-sub')  # Routes outlive a failed unlink.
        with self.assertRaises(HarnessBranchPurgedError):
            self.store.read_stream(stream)  # The tombstone already refuses the half-purged branch.
        self.assertNotIn('n-sub', self.store.incomplete_branch_purges())  # Backing off.
        self.assertIn('n-sub', self.store.incomplete_branch_purges(now_ms=FAR_FUTURE_MS))

        # Second failure: the file goes but the index cleanup fails; the manifest keeps the stream list.
        with mock.patch.object(self.fabric.historical_archive, 'purge_streams',
                               side_effect=RuntimeError('simulated index failure')):
            self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 0)
        manifest = self.store.branch_purge_status('n-sub')
        self.assertEqual((manifest['db_removed'], manifest['complete'], manifest['attempts']), (True, False, 2))
        self.assertFalse(branch_file.exists())
        self.assertIsNone(self.store.stream_branch(stream))

        self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 1)
        manifest = self.store.branch_purge_status('n-sub')
        self.assertEqual((manifest['indexes_cleaned'], manifest['complete'], manifest['purged_streams']),
                         (True, True, [stream]))
        self.assertNotIn('n-sub', self.store.incomplete_branch_purges(now_ms=FAR_FUTURE_MS))
        with closing(sqlite3.connect(self.fabric.historical_archive.database_path)) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM historical_streams WHERE stream_id=?', (stream,)).fetchone())

        # The tombstone stays: no bind, open, other instance, history refresh or create replay brings it back.
        with self.assertRaises(HarnessBranchPurgedError):
            self.store.bind_stream_branch(operation_stream_id(self.session('rocko'), 'w19-late'), 'n-sub')
        with self.assertRaises(HarnessBranchPurgedError):
            self.store._open_branch('n-sub')
        with self.assertRaises(HarnessBranchPurgedError):
            self.other_store().bind_stream_branch(operation_stream_id(self.session('rocko'), 'w19-late2'), 'n-sub')
        refreshed = self.fabric.historical_archive.refresh(default_chat_history_binding(stream, 'n-sub'))
        self.assertEqual((refreshed.indexed_events, refreshed.stream_sequence), (0, 0))
        with closing(sqlite3.connect(self.fabric.historical_archive.database_path)) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM historical_streams WHERE stream_id=?', (stream,)).fetchone())
        replayed = self.fabric.create_capsule(
            capsule_id='n-sub', parent_capsule_id='rocko', capsule_kind='sub_orchestrator', origin='delegated',
            name='n-sub', objective='Wave 19 fixture.', isolation_level='logical', project_ids=(),
            capability_ids=('orchestrators.manage', 'orchestrators.read'), can_create_children=False,
            max_descendant_depth=0, command_id='create-n-sub')
        self.assertEqual(replayed['capsule']['status'], 'archived')
        self.assertFalse(branch_file.exists())
        self.assertEqual(self.store.read_stream(stream), ())
        replay = self.retire('n-sub')
        self.assertEqual(replay['purged_branches'], ['n-sub'])
        self.assertFalse(branch_file.exists())


class WorkflowAndScheduleAdmission(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ('w-sub', 'x-sub', 'live-sub', 'sched-sub', 'later-sub', 'slot-sub', 'run-sub', 'iv-sub',
                     'cr-sub', 'many-sub', 'tail-sub', 'ex-sub'):
            cls._make(name, 'rocko', 'sub_orchestrator')

    def test_an_invalid_workflow_create_claims_no_route_and_reserves_nothing(self):
        controller = OrchestrationWorkflowController(self.fabric)
        controller.delivery_journal = WorkflowDeliveryJournal(self.store, controller.session)
        stream = controller._journal('w19-wf-invalid').stream_id
        options = dict(workloads=[], policy={}, command_id='w19-wf-invalid',
                       _continuation={'origin': {'kind': 'user_message', 'message': 'w19'}})
        with mock.patch.object(controller.delivery_journal, 'reserve_workflow') as reserve:
            for owner in ('iv-sub', 'rocko'):
                with self.assertRaises(ValueError):
                    controller.create(workflow_id='w19-wf-invalid', owner_capsule_id=owner, **options)
        reserve.assert_not_called()
        self.assertIsNone(self.store.stream_branch(stream))
        with closing(sqlite3.connect(self.store.database_path)) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM harness_core_streams WHERE stream_id=?', (stream,)).fetchone())
        self.assertIsNone(self.fabric._bind_owner_branch(stream, 'rocko'))  # The id is still free to claim.
        self.assertEqual(self.fabric._active_admissions, {})

    def test_an_exhausted_continuation_strands_no_workflow_route(self):
        from agent_rocko.workflow_delivery_journal import WorkflowContinuationExhausted
        controller = OrchestrationWorkflowController(self.fabric)
        controller.delivery_journal = WorkflowDeliveryJournal(self.store, controller.session)
        for owner in ('ex-sub', 'rocko'):
            workflow_id = 'w19-wf-exhausted-' + owner
            stream = controller._journal(workflow_id).stream_id
            with mock.patch.object(controller.delivery_journal, 'reserve_workflow',
                                   side_effect=WorkflowContinuationExhausted('descendant_workflow_limit')) as reserve, \
                    _valid_workflow_request(controller):
                with self.assertRaises(WorkflowContinuationExhausted):
                    controller.create(workflow_id=workflow_id, owner_capsule_id=owner, workloads=[], policy={},
                                      command_id=workflow_id,
                                      _continuation={'origin': {'kind': 'user_message', 'message': 'w19'}})
            reserve.assert_called_once()
            self.assertIsNone(self.store.stream_branch(stream))
            with closing(sqlite3.connect(self.store.database_path)) as db:
                self.assertIsNone(db.execute('SELECT 1 FROM harness_core_streams WHERE stream_id=?',
                                             (stream,)).fetchone())
        self.assertEqual(self.fabric._active_admissions, {})

    def test_concurrent_creates_of_one_workflow_id_reserve_one_slot(self):
        controller = OrchestrationWorkflowController(self.fabric)
        controller.delivery_journal = WorkflowDeliveryJournal(self.store, controller.session)
        entered, release, reserved, results = threading.Event(), threading.Event(), [], {}

        def reserve(config, **continuation):
            reserved.append(continuation['root_id'])
            entered.set()
            release.wait(5)
            return {'schema_version': 1, 'root_id': continuation['root_id']}

        def create(root):
            try:
                results[root] = controller.create(workflow_id='w19-wf-race', owner_capsule_id='rocko', workloads=[],
                                                  policy={}, command_id='w19-wf-race-' + root,
                                                  _continuation={'root_id': root})
            except Exception as exc:  # noqa: BLE001 - the refusal is the result under test.
                results[root] = exc

        with mock.patch.object(controller.delivery_journal, 'reserve_workflow', side_effect=reserve), \
                mock.patch.object(controller, 'read', side_effect=lambda wid: controller._journal(wid)._read()), \
                _valid_workflow_request(controller):
            first, second = (threading.Thread(target=create, args=(root,)) for root in ('root-a', 'root-b'))
            first.start()
            self.assertTrue(entered.wait(5))
            second.start()
            second.join(0.3)  # Unserialized, the second create would reach reserve_workflow here.
            release.set()
            first.join(5)
            second.join(5)
        self.assertEqual(reserved, ['root-a'])  # One continuation slot: the second never reached reserve_workflow.
        self.assertEqual(results['root-a']['config']['completion_delivery']['root_id'], 'root-a')
        self.assertIsInstance(results['root-b'], ValueError)
        self.assertIn('belongs to earlier work', str(results['root-b']))
        self.assertEqual(controller._create_locks, {})  # The per-id lock leaves with its last holder.
        self.assertEqual(self.fabric._active_admissions, {})

    def test_recovery_switches_schedules_off_and_fenced_schedules_starve_none(self):
        # A crash after the last archive and before the schedules: the resume switches them off.
        later = self._schedule('cr-sub', 'cr-later', due_at_ns=time.time_ns() + 3_600 * 10**9)
        with mock.patch.object(self.fabric, '_disable_retired_schedules', side_effect=RuntimeError('crash')):
            with self.assertRaises(RuntimeError):
                self.retire('cr-sub')
        self.assertEqual((self.status('cr-sub'), self._schedule_state(later)[0]), ('archived', True))
        self.assertEqual(self.store.branch_purge_status('cr-sub')['status'], 'authorized')
        self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS)
        self.assertFalse(self._schedule_state(later)[0])
        self.assertTrue(self.store.branch_purge_status('cr-sub')['complete'])

        # 32 due schedules of a fenced owner never keep the 33rd (another owner's, due last) out of the scan.
        oldest = time.time_ns() - 10**10
        fenced = [self._schedule('many-sub', f'many-{index:02d}', due_at_ns=oldest + index) for index in range(32)]
        tail = self._schedule('tail-sub', 'tail', due_at_ns=oldest + 100)
        self.registry.fence_idle({'many-sub'})
        try:
            result = self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=1)
        finally:
            self.registry.unfence({'many-sub'})
        self.assertEqual([item['schedule']['schedule_id'] for item in result['receipts']], [tail])
        self.assertTrue(all(self._schedule_state(item)[0] for item in fenced))
        # Completed occurrences are not kept as work: the dispatcher holds no incomplete one.
        self.assertEqual(self.fabric._schedule_dispatcher._incomplete_dispatches, {})
        self.retire('many-sub')

    def test_workflow_create_is_fenced_before_continuation_capacity_is_reserved(self):
        controller = OrchestrationWorkflowController(self.fabric)
        controller.delivery_journal = WorkflowDeliveryJournal(self.store, controller.session)
        options = dict(workloads=[], policy={}, command_id='w19-wf-create',
                       _continuation={'origin': {'kind': 'user_message', 'message': 'w19'}})
        self.registry.fence_idle({'w-sub'})
        try:
            with mock.patch.object(controller, '_create') as body:
                with self.assertRaises(ApplicationServiceError):
                    controller.create(workflow_id='w19-wf-fenced', owner_capsule_id='w-sub', **options)
            body.assert_not_called()
        finally:
            self.registry.unfence({'w-sub'})
        self.retire('x-sub')
        with mock.patch.object(controller.delivery_journal, 'reserve_workflow') as reserve:
            with self.assertRaises(ApplicationServiceError):
                controller.create(workflow_id='w19-wf-archived', owner_capsule_id='x-sub', **options)
        reserve.assert_not_called()
        self.assertEqual(self.fabric._active_admissions, {})

    def _schedule(self, owner, name, *, due_at_ns=None):
        self.fabric.create_goal(goal_id=f'goal-{name}', owner_capsule_id=owner, parent_goal_id=None,
                                objective='Wave 19 goal.', acceptance_check_ids=('w19-check',), deadline_at_ns=None,
                                command_id=f'goal-{name}')
        self.fabric.create_schedule(schedule_id=f'sched-{name}', owner_capsule_id=owner, goal_id=f'goal-{name}',
                                    schedule_kind='once', interval_ns=None,
                                    next_due_at_ns=time.time_ns() - 1 if due_at_ns is None else due_at_ns,
                                    enabled=True, command_id=f'sched-{name}')
        return f'sched-{name}'

    def test_retiring_switches_schedules_off_at_once_and_a_fenced_one_uses_no_slot(self):
        # A retired owner's future schedule is switched off by the retirement itself, not at its due time.
        later = self._schedule('later-sub', 'later', due_at_ns=time.time_ns() + 3_600 * 10**9)
        self.retire('later-sub')
        self.assertFalse(self._schedule_state(later)[0])

        # The oldest due schedule's owner is fenced: it is passed over and the next runnable one takes the slot.
        blocked = self._schedule('slot-sub', 'blocked', due_at_ns=time.time_ns() - 10**9)
        runnable = self._schedule('run-sub', 'runnable')
        before = self._schedule_state(blocked)
        self.registry.fence_idle({'slot-sub'})
        try:
            result = self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=1)
        finally:
            self.registry.unfence({'slot-sub'})
        self.assertEqual({item['schedule']['schedule_id']: item['status'] for item in result['receipts']},
                         {runnable: 'succeeded'})
        self.assertEqual(self._schedule_state(blocked), before)  # Still due, not consumed.
        self.retire('slot-sub')
        self.assertFalse(self._schedule_state(blocked)[0])
        self.assertEqual(self.fabric._active_admissions, {})

    def _schedule_state(self, schedule_id):
        schedule = next(item for item in self.fabric.agent_graph.snapshot().schedules
                        if item.schedule_id == schedule_id)
        return schedule.enabled, schedule.revision

    def test_schedules_wait_while_fenced_and_switch_off_once_archived(self):
        live = self._schedule('live-sub', 'live')
        fenced = self._schedule('sched-sub', 'fenced')
        before = self._schedule_state(fenced)
        self.registry.fence_idle({'sched-sub'})
        try:
            result = self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=8)
        finally:
            self.registry.unfence({'sched-sub'})
        statuses = {item['schedule']['schedule_id']: item['status'] for item in result['receipts']}
        self.assertEqual(statuses.get(live), 'succeeded')
        self.assertNotIn(fenced, statuses)
        self.assertEqual(self._schedule_state(fenced), before)  # Still due: the one-shot was not consumed.

        self.retire('sched-sub')
        result = self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=8)
        self.assertNotIn(fenced, {item['schedule']['schedule_id'] for item in result['receipts']})
        self.assertFalse(self._schedule_state(fenced)[0])
        mailbox = next(item for item in self.fabric.agent_graph.snapshot().mailboxes
                       if item.owner_agent_id == 'sched-sub')
        self.assertEqual(mailbox.messages, ())
        self.assertEqual(self.fabric._active_admissions, {})


class ScheduleReplayParity(_Fabric, unittest.TestCase):
    def test_warm_and_cold_replay_refuse_a_pruned_completed_dispatch_alike(self):
        from agent_rocko import durable_schedule_dispatcher
        from agent_rocko.durable_schedule_dispatcher import DurableScheduleDispatchIntegrityError
        self._make('dup-sub', 'rocko', 'sub_orchestrator')
        for name in ('dup-a', 'dup-b'):
            WorkflowAndScheduleAdmission._schedule(self, 'dup-sub', name)
        self.assertEqual(len(self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(),
                                                                max_dispatches=2)['receipts']), 2)
        dispatcher = self.fabric._schedule_dispatcher
        with mock.patch.object(durable_schedule_dispatcher, '_RECENT_COMPLETED_DISPATCHES', 1):
            dispatcher._dispatch_events()
        pruned = sorted(dispatcher._completed_dispatch_ids - set(dispatcher._replayed_dispatches))
        self.assertEqual(len(pruned), 1)
        graph = dispatcher.agent_graph
        prepared = next(event for event in self.store.read_stream(graph.stream_id)
                        if event.event_type == 'schedule_dispatch.prepared' and event.correlation_id == pruned[0])
        self.store.append_command(
            command_id='w19-dup-prepared', command={'tag': 'dup'}, stream_id=graph.stream_id, stream_kind='session',
            session=graph.session, operation_id=None, correlation_id=pruned[0],
            events=(HarnessEventSpec('schedule_dispatch.prepared', dict(prepared.payload)),))
        with self.assertRaises(DurableScheduleDispatchIntegrityError) as warm:
            dispatcher._dispatch_events()
        dispatcher._replay_sequence, dispatcher._replay_head_hash = 0, None  # Cold, as after a restart.
        with self.assertRaises(DurableScheduleDispatchIntegrityError) as cold:
            dispatcher._dispatch_events()
        self.assertEqual(str(warm.exception), str(cold.exception))


class ReleasedLeaseCache(unittest.TestCase):
    def test_a_released_lease_is_cached_per_workload(self):
        from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisorError
        supervisor = RecursiveOperationSupervisor.__new__(RecursiveOperationSupervisor)
        receipt = SimpleNamespace(fencing_token=7, request=SimpleNamespace(
            operation_id='op', workload_id='w-a', owner_instance_id='cap'))
        supervisor.resource_broker = mock.MagicMock()
        supervisor.resource_broker.lease_view.return_value = SimpleNamespace(status='released', receipt=receipt)

        def workload(workload_id):
            return SimpleNamespace(state='completed', lease_id='lease-1', fencing_token=7, workload_id=workload_id,
                                   owner_capsule_id='cap')

        settled = set()
        supervisor._reconcile_terminal_leases(SimpleNamespace(operation_id='op', workloads=(workload('w-a'),)), settled)
        self.assertEqual(settled, {('lease-1', 'w-a', 7)})
        supervisor._reconcile_terminal_leases(SimpleNamespace(operation_id='op', workloads=(workload('w-a'),)), settled)
        self.assertEqual(supervisor.resource_broker.lease_view.call_count, 1)  # Settled: no broker call again.
        # A second terminal workload naming the same lease and token still has its broker identity checked.
        with self.assertRaises(RecursiveOperationSupervisorError):
            supervisor._reconcile_terminal_leases(
                SimpleNamespace(operation_id='op', workloads=(workload('w-a'), workload('w-b'))), settled)


class OrdinaryArchiveKeepsStorage(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('k-sub', 'rocko', 'sub_orchestrator', depth=1)
        cls._make('k-w', 'k-sub', 'worker')

    def test_archiving_every_capsule_by_transition_keeps_the_branch_until_a_retirement_authorizes_it(self):
        self.append('k-sub', 'Owner words kept.')
        self.append('k-w', 'Worker words kept.')
        stream = session_stream_id(self.session('k-sub'))
        self.fabric.historical_archive.refresh(default_chat_history_binding(stream, 'k-sub'))
        branch_file = self.store.branch_database_path('k-sub')
        workspaces = [private_workspace(self.fabric, name) for name in ('k-sub', 'k-w')]
        for workspace in workspaces:
            (workspace / 'notes.txt').write_text('kept', encoding='utf-8')
        # A caller allowed to use transition (no local retirement card) archives the whole branch.
        for name in ('k-w', 'k-sub'):
            self.fabric.transition_capsule(capsule_id=name, status='cancelled', checkpoint_id=None,
                                           command_id=f'w19-{name}-cancel')
            self.fabric.transition_capsule(capsule_id=name, status='archived', checkpoint_id=None,
                                           command_id=f'w19-{name}-archive')
        self.assertEqual({self.status('k-sub'), self.status('k-w')}, {'archived'})

        # Maintenance ticks (the forced pass and the real schedule tick's background pass) dispose of nothing.
        for _ in range(2):
            self.assertEqual(self.fabric._resume_incomplete_branch_purges(force=True, now_ms=FAR_FUTURE_MS), 0)
        self.fabric._branch_purge_resume_after = 0.0
        try:
            self.fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=1)
            self.fabric._branch_purge_thread.join(10)
        finally:
            self.fabric._branch_purge_resume_after = float('inf')
        self.assertIsNone(self.store.branch_purge_status('k-sub'))
        self.assertTrue(branch_file.is_file())
        self.assertFalse(self.store.is_stream_purged(stream))
        self.assertEqual(len(self.store.read_stream(stream)), 1)
        self.assertEqual(self.rows_in(self.store.branch_database_path('k-w'), session_stream_id(self.session('k-w'))), 1)
        with closing(sqlite3.connect(self.fabric.historical_archive.database_path)) as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM historical_streams WHERE stream_id=?', (stream,)).fetchone())
        for workspace in workspaces:
            self.assertTrue((workspace / 'notes.txt').is_file())

        # Only retire_capsules (its authorized intent) disposes of the branch.
        result = self.retire('k-sub')
        self.assertEqual((result['already_archived'], result['purged_branches']), (['k-sub', 'k-w'], ['k-sub', 'k-w']))
        self.assertFalse(branch_file.exists())
        self.assertTrue(all(not workspace.exists() for workspace in workspaces))
        status = self.store.branch_purge_status('k-sub')
        self.assertEqual((status['complete'], status['command_id'], status['capsule_ids']),
                         (True, 'w19-retire-k-sub', ['k-sub']))


class LazyBranchSnapshots(_Fabric, unittest.TestCase):
    def test_a_snapshot_pins_only_the_branches_it_reads_and_a_damaged_one_breaks_nothing_else(self):
        for name in ('la-sub', 'lb-sub'):
            self._make(name, 'rocko', 'sub_orchestrator')
            self.append(name, f'{name} words.')
        a_stream, b_stream = (session_stream_id(self.session(name)) for name in ('la-sub', 'lb-sub'))
        self.assertEqual(len(self.store.read_stream(b_stream)), 1)  # Both branch stores are open here now.
        a_path, b_path = (self.store.branch_database_path(name) for name in ('la-sub', 'lb-sub'))
        quick = HarnessEventStore(self.store.database_path, busy_timeout_ms=200)  # Like another process.
        self.others.append(quick)
        b_store, opened = self.store._branch_stores['lb-sub'], []
        real_new = b_store._new_connection

        def count(*args, **kwargs):
            opened.append(1)
            return real_new(*args, **kwargs)

        with mock.patch.object(b_store, '_new_connection', side_effect=count):
            with self.store.read_snapshot():
                self.fabric.agent_graph.snapshot()
                self.assertEqual(len(self.store.read_stream(a_stream)), 1)
                with self.assertRaises(HarnessEventStoreError):  # A is pinned (its shared guard is held) ...
                    with quick._branch_file_guard(a_path, exclusive=True):
                        pass
                with quick._branch_file_guard(b_path, exclusive=True):  # ... and B is not even opened.
                    pass
                self.assertEqual(len(self.store.read_stream(a_stream)), 1)
        self.assertEqual(opened, [])
        with quick._branch_file_guard(a_path, exclusive=True):  # Released when the snapshot ends.
            pass

        # A damaged branch file breaks only reads of that branch.
        for suffix in ('', '-wal', '-shm'):
            Path(str(b_path) + suffix).unlink(missing_ok=True)
        b_path.write_bytes(b'not a database ' * 512)
        self.fabric.agent_graph.snapshot()
        self._make('lc-sub', 'rocko', 'sub_orchestrator')
        with self.store.read_snapshot():
            self.assertEqual(len(self.store.read_stream(a_stream)), 1)
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.read_stream(b_stream)


class ArchiveTombstonesAndLessonRollup(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('h-sub', 'rocko', 'sub_orchestrator')

    def _lesson(self, capsule_id, memory_id, *, content=None, revision=0, **attributes):
        values = {'category': 'pattern', 'confidence': None, 'valid_from_ms': None,
                  'valid_to_ms': NOW_MS + 86_400_000, 'invalidated': False, 'read_only': False,
                  'recall_mode': 'relevant', **attributes}
        values = {key: value for key, value in values.items() if value is not _OMIT}
        self.fabric.memory.save(
            capsule_id=capsule_id, memory_id=memory_id, expected_revision=revision, kind='episode',
            title=f'Lesson {memory_id}', content=content or f'Content of {memory_id}.', tags=['auto-lesson'],
            source='test', outcome='succeeded', archived=False,
            command_id='w19-save-' + memory_id + ('' if not revision else f'-{revision}'),
            actor=AUTO_LESSON_ACTOR, check=_check, attributes=values,
            episode={'score': 0.9, 'learnings': 'Learned.', 'session_id': ''})

    def _rollup(self, source, target, actor=AUTO_LESSON_ACTOR):
        return rollup_retired_lessons(self.fabric.memory, source_capsule_ids=[source], target_capsule_id=target,
                                      now_ms=NOW_MS, actor=actor, check=_check)

    def _keep_full(self, target):
        for index in range(MAX_AUTO_LESSONS_PER_CAPSULE):
            save_bounded_auto_lesson(
                self.fabric.memory, capsule_id=target, memory_id=f'auto-lesson-keep-{index:02d}',
                title=f'Keep {index}', content='Kept.', learnings='Kept.', tags=('auto-lesson',), session_id='',
                now_ms=NOW_MS - 1000 + index, actor=AUTO_LESSON_ACTOR, check=_check)

    def _active(self, target):
        return {item['memory_id'] for item in _active_auto_lessons(self.fabric.memory, target, _check)}

    def test_only_lessons_normal_recall_uses_roll_up(self):
        self._lesson('l-src', 'auto-lesson-active')
        self._lesson('l-src', 'auto-lesson-invalidated', invalidated=True)
        self._lesson('l-src', 'auto-lesson-off', recall_mode='off')
        self._lesson('l-src', 'auto-lesson-no-mode', recall_mode=_OMIT)
        self._lesson('l-src', 'auto-lesson-future', valid_from_ms=NOW_MS + 3_600_000)
        self.assertEqual(self._rollup('l-src', 'l-dst'), 1)
        copies = [self.fabric.memory.get(capsule_id='l-dst', memory_id=memory_id, check=_check)
                  for memory_id in self._active('l-dst')]
        self.assertEqual([item['title'] for item in copies], ['Lesson auto-lesson-active'])
        self.assertEqual(copies[0]['source'], 'auto-lesson-rollup:l-src')

        # A copy archived since (by a person or the cap) stays archived when the retirement is replayed.
        copy = copies[0]
        self.fabric.memory.archive(capsule_id='l-dst', memory_id=copy['memory_id'], expected_revision=copy['revision'],
                                   command_id='w19-person-archive', actor='user', check=_check)
        self.assertEqual(self._rollup('l-src', 'l-dst'), 1)
        again = self.fabric.memory.get(capsule_id='l-dst', memory_id=copy['memory_id'], check=_check)
        self.assertTrue(again['archived'])
        self.assertEqual(again['revision'], copy['revision'] + 1)

    def test_a_refused_copy_evicts_no_target_lesson(self):
        self._keep_full('c-dst')
        everything = {f'auto-lesson-keep-{index:02d}' for index in range(MAX_AUTO_LESSONS_PER_CAPSULE)}
        self._lesson('c-src', 'auto-lesson-candidate')
        self.assertEqual(self._rollup('c-src', 'c-dst', actor=''), 0)  # An actor save() would refuse.
        self.assertEqual(self._active('c-dst'), everything)
        # Valid at the source, whitespace-only once clipped to 4096 bytes: refused before the cap runs.
        self._lesson('w-src', 'auto-lesson-padded', content=' ' * 4096 + 'Real text after the clip.')
        self.assertEqual(self._rollup('w-src', 'c-dst'), 0)
        self.assertEqual(self._active('c-dst'), everything)
        # A save refused by the store (a revision conflict here) evicts nothing either.
        self._lesson('k-src', 'auto-lesson-conflict')
        with mock.patch.object(self.fabric.memory, 'save', side_effect=ValueError('simulated refusal')):
            self.assertEqual(self._rollup('k-src', 'c-dst'), 0)
        self.assertEqual(self._active('c-dst'), everything)
        # A copy that is saved takes its place within the cap.
        self.assertEqual(self._rollup('k-src', 'c-dst'), 1)
        active = self._active('c-dst')
        self.assertEqual(len(active), MAX_AUTO_LESSONS_PER_CAPSULE)
        self.assertEqual(len(everything - active), 1)

    def test_a_replayed_copy_keeps_the_cap_and_an_archived_copy_is_never_revived(self):
        self._keep_full('e-dst')
        self._lesson('e-src', 'auto-lesson-extra')
        # The copy commits but its eviction fails: the target is left one over its cap.
        with mock.patch('agent_rocko.auto_lesson_learning.enforce_auto_lesson_cap', return_value=0):
            self.assertEqual(self._rollup('e-src', 'e-dst'), 1)
        self.assertEqual(len(self._active('e-dst')), MAX_AUTO_LESSONS_PER_CAPSULE + 1)
        copy_id = next(item for item in self._active('e-dst') if item.startswith('auto-lesson-rollup-'))
        # The replay finds the identical active copy and still enforces the cap around it.
        self.assertEqual(self._rollup('e-src', 'e-dst'), 1)
        active = self._active('e-dst')
        self.assertEqual(len(active), MAX_AUTO_LESSONS_PER_CAPSULE)
        self.assertIn(copy_id, active)

        # A person archives the copy between the roll-up's read and its save: it stays archived.
        self._lesson('z-src', 'auto-lesson-z')
        self.assertEqual(self._rollup('z-src', 'z-dst'), 1)
        copy_id = next(iter(self._active('z-dst')))
        self._lesson('z-src', 'auto-lesson-z', content='Changed source content.', revision=1)
        real_get, archived = self.fabric.memory.get, []

        def get_then_archive(*args, **kwargs):
            record = real_get(*args, **kwargs)
            if (kwargs.get('capsule_id'), kwargs.get('memory_id')) == ('z-dst', copy_id) and not archived:
                archived.append(copy_id)
                self.fabric.memory.archive(capsule_id='z-dst', memory_id=copy_id, expected_revision=record['revision'],
                                           command_id='w19-person-archive-z', actor='user', check=_check)
            return record

        with mock.patch.object(self.fabric.memory, 'get', side_effect=get_then_archive):
            self.assertEqual(self._rollup('z-src', 'z-dst'), 0)
        self.assertEqual(archived, [copy_id])
        again = real_get(capsule_id='z-dst', memory_id=copy_id, check=_check)
        self.assertTrue(again['archived'])
        self.assertEqual(again['content'], 'Content of auto-lesson-z.')

    def test_a_store_one_revision_from_full_never_leaves_a_capsule_over_its_cap(self):
        from agent_rocko import capsule_memory
        self._keep_full('f-dst')
        self._lesson('f-src', 'auto-lesson-f')
        with closing(sqlite3.connect(self.fabric.memory.capsule_db_path('f-dst'))) as db:
            used = db.execute('SELECT revisions FROM capacity WHERE singleton=1').fetchone()[0]
        with mock.patch.object(capsule_memory, 'MAX_REVISIONS', used + 1), \
                mock.patch('agent_rocko.auto_lesson_learning.MAX_REVISIONS', used + 1), \
                mock.patch('agent_rocko.memory_maintenance.MAX_REVISIONS', used + 1):
            self.assertEqual(self._rollup('f-src', 'f-dst'), 0)  # Refused before anything was written.
        self.assertEqual(len(self._active('f-dst')), MAX_AUTO_LESSONS_PER_CAPSULE)
        self.assertEqual(self._rollup('f-src', 'f-dst'), 1)  # With room for the eviction too, it fits the cap.
        self.assertEqual(len(self._active('f-dst')), MAX_AUTO_LESSONS_PER_CAPSULE)

    def test_purged_history_and_executions_stay_gone_and_shared_cursors_survive(self):
        self.append('h-sub', 'Indexed then purged.')
        stream = session_stream_id(self.session('h-sub'))
        self.fabric.historical_archive.refresh(default_chat_history_binding(stream, 'h-sub'))
        self.retire('h-sub')
        refreshed = self.fabric.refresh_history()
        self.assertNotIn(stream, json.dumps(refreshed['streams']))
        self.fabric.refresh_history(capsule_id='h-sub')
        self.fabric.historical_archive.refresh(default_chat_history_binding(stream, 'h-sub'))
        with closing(sqlite3.connect(self.fabric.historical_archive.database_path)) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM historical_streams WHERE stream_id=?', (stream,)).fetchone())
            self.assertIsNotNone(db.execute('SELECT 1 FROM historical_purged_streams WHERE stream_id=?',
                                            (stream,)).fetchone())
        # The index tombstone alone (written with the row deletion) also keeps a refresh from re-binding a stream.
        self.fabric.historical_archive.purge_streams(['w19-index-only'])
        self.fabric.historical_archive.refresh(default_chat_history_binding('w19-index-only', 'rocko'))
        with closing(sqlite3.connect(self.fabric.historical_archive.database_path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM historical_streams WHERE stream_id='w19-index-only'")
                              .fetchone())

        archive = self.fabric.execution_archive
        with closing(sqlite3.connect(archive.database_path)) as db, db:
            # owned-op belonged to the purged branch (its stream was in the file); shared-op is a master operation
            # whose only indexed record happens to be the retiring worker's tool receipt.
            for record_id, capsule_id, stream_id, operation_id in (
                    ('rec-o1', 'w-cap', 'stream-owned', 'owned-op'), ('rec-s1', 'w-cap', 'stream-shared', 'shared-op')):
                db.execute("INSERT INTO execution_archive_records VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (record_id, capsule_id, stream_id, 1, operation_id, 'wl', None, 'result', 'succeeded',
                            '{}'))
            db.execute("INSERT INTO execution_archive_targets VALUES('owned-op','after'),('shared-op','after'),"
                       "('cursor-only-op','after')")
            db.execute("INSERT INTO execution_archive_retry_cursors VALUES('owned-op','s',1),('shared-op','s',1),"
                       "('cursor-only-op','s',1)")
        archive.purge_capsules(['w-cap'], stream_ids=['stream-owned'], operation_ids=['owned-op', 'cursor-only-op'])
        with closing(sqlite3.connect(archive.database_path)) as db:
            records = {row[0] for row in db.execute('SELECT record_id FROM execution_archive_records')}
            targets = {row[0] for row in db.execute('SELECT operation_id FROM execution_archive_targets')}
            cursors = {row[0] for row in db.execute('SELECT scope FROM execution_archive_retry_cursors')}
        self.assertTrue({'rec-o1', 'rec-s1'}.isdisjoint(records))
        self.assertEqual((targets & {'owned-op', 'shared-op', 'cursor-only-op'},
                          cursors & {'owned-op', 'shared-op', 'cursor-only-op'}), ({'shared-op'}, {'shared-op'}))
        record = {'record_id': 'rec-o2', 'capsule_id': 'w-cap', 'stream_id': 's', 'sequence': 2,
                  'operation_id': 'owned-op', 'workload_id': 'wl', 'tool_id': None, 'selector': 'result',
                  'status': 'succeeded'}
        with archive._connect() as db:
            self.assertFalse(ExecutionArchiveIndex._save_record(db, record))
            self.assertIsNone(db.execute("SELECT 1 FROM execution_archive_records WHERE record_id='rec-o2'")
                              .fetchone())


if __name__ == '__main__':
    unittest.main()
