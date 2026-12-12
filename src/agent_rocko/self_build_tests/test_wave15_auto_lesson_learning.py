"""Wave 15: two-tier anti-bloat autonomous learning.

Policy 84 lets Full auto save one own-capsule memory per message; a voluntary "auto-lesson" always expires after
30 days and at most 30 stay active per agent. A host backup saves one compact lesson only after a struggle that
ended well (an accepted workflow that needed repair, a chat turn whose tools failed twice before one succeeded).
Write-only production trajectories keep their newest 500 rows; benchmark splits are never pruned.

Pure stdlib unittest; real stores, the real grant()/authorize() inside a real workflow worker, and the real
orchestrators.manage handler.
"""
import hashlib
import json
from contextlib import closing
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import auto_lesson_learning as lessons
from agent_rocko import task_execution_authorization as authorization
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.learning_trajectory import LearningTrajectory, _canonical_json
from agent_rocko.mediated_tool_contracts import MediatedToolActionLimitReached
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.production_learning import MAX_PRODUCTION_TRAJECTORIES, ProductionLearningTrajectoryRecorder
from agent_rocko.self_build_tests import test_wave9_recover_workflow_policy as wave9

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
MANAGE = 'application.orchestrators.manage'
TYPED_SAVE = 'application.orchestrators.memory_save'
DAY_MS = 24 * 60 * 60 * 1000
NOW_MS = 1_800_000_000_000


def _none():
    return None


def _store(test):
    folder = tempfile.TemporaryDirectory(prefix='w15-', ignore_cleanup_errors=True)
    test.addCleanup(folder.cleanup)
    return CapsuleMemoryStore(Path(folder.name) / 'memory.sqlite3')


def _note(store, memory_id, *, tags=(), recall_mode='relevant', read_only=False, valid_to_ms=None,
          capsule_id='rocko'):
    attributes = {'category': 'fact', 'confidence': None, 'valid_from_ms': None, 'valid_to_ms': valid_to_ms,
                  'invalidated': False, 'read_only': read_only, 'recall_mode': recall_mode}
    return store.save(capsule_id=capsule_id, memory_id=memory_id, expected_revision=0, kind='note',
                      title='Note ' + memory_id, content='Body of ' + memory_id, tags=list(tags), source='',
                      outcome='unknown', archived=False, command_id='w15-note-' + memory_id, actor='user',
                      check=_none, attributes=attributes)['record']


def _active(store, capsule_id='rocko'):
    """Every unarchived record of one capsule, by memory_id."""
    hits, after = {}, ''
    while True:
        page = store.search(capsule_id=capsule_id, after_id=after, limit=50, check=_none)
        hits.update({hit['memory_id']: hit for hit in page['hits']})
        if page['next_after_id'] is None:
            return hits
        after = page['next_after_id']


def _capped(store, capsule_id='rocko'):
    """Active auto-lessons the cap manages: tagged, not locked, not pinned."""
    return {key: hit for key, hit in _active(store, capsule_id).items()
            if lessons.AUTO_LESSON_TAG in hit['tags'] and not hit['attributes'].get('read_only')
            and hit['attributes'].get('recall_mode') != 'pinned'}


def _bounded(store, index, now_ms, **overrides):
    arguments = dict(capsule_id='rocko', memory_id=f'auto-lesson-test-{index:02d}', title=f'Lesson {index}',
                     content=f'Lesson body {index}', learnings=f'Learned {index}', tags=('auto-lesson',),
                     session_id='', now_ms=now_ms, actor='system:test', check=_none)
    return lessons.save_bounded_auto_lesson(store, **{**arguments, **overrides})


# 1. Policy 84 -------------------------------------------------------------------------------------------------------

class Policy84Table(unittest.TestCase):
    def test_policy_84_adds_only_memory_save_and_83_stays_frozen(self):
        v83, v84 = authorization._ACTIONS_V83, authorization._ACTIONS_V84
        self.assertGreaterEqual(authorization._POLICY_VERSION, 84)
        self.assertNotIn('memory_save', v83[MANAGE])
        self.assertNotIn(TYPED_SAVE, v83)
        self.assertEqual({tool: set(v84[tool] - v83.get(tool, frozenset())) for tool in v84
                          if v84[tool] - v83.get(tool, frozenset())},
                         {MANAGE: {'memory_save'}, TYPED_SAVE: {'memory_save'}})
        self.assertIs(authorization.policy_actions_for_version(83), v83)
        self.assertIs(authorization.policy_actions_for_version(84), v84)

    def test_policy_84_text_adds_one_lesson_sentence_and_83_keeps_80s(self):
        for maximum in (1, 4, 128):
            self.assertEqual(authorization._context_text(maximum, 83), authorization._context_text(maximum, 80))
            text = authorization._context_text(maximum, 84)
            self.assertIn('at most one lesson to your own capsule per message', text)
            self.assertIn('"auto-lesson"', text)
            self.assertNotIn('"auto-lesson"', authorization._context_text(maximum, 83))


def _call(stack, document, payload, tool_id=MANAGE):
    """One invocation from inside worker wa's live lease; the typed tool sends its fields without the action."""
    operation_id = stack.controller.read('wave9-workflow')['current_operation_id']
    snapshot = stack.fabric._operation_authority(operation_id).snapshot()
    workload = next(w for w in snapshot.workloads if w.workload_id == document['assignment']['workload_id'])
    if tool_id == MANAGE:
        arguments = {'payload_json': json.dumps(payload, sort_keys=True)}
    else:
        arguments = {key: value for key, value in payload.items() if key != 'action'}
    encoded = tool_id + json.dumps(arguments, sort_keys=True)
    return SimpleNamespace(
        operation_id=operation_id, workload_id=workload.workload_id, workload_attempt=workload.attempt,
        lease_id=workload.lease_id, fencing_token=workload.fencing_token, tool_id=tool_id,
        invocation_id='grant-check-' + hashlib.sha256(encoded.encode()).hexdigest(),
        invocation_sha256=hashlib.sha256((operation_id + workload.workload_id + encoded).encode()).hexdigest(),
        arguments=arguments)


def _save(memory_id, capsule_id='workflow-wa', **extra):
    return {'action': 'memory_save', 'capsule_id': capsule_id, 'memory_id': memory_id, 'expected_revision': 0,
            'title': 'Lesson ' + memory_id, 'content': 'What worked.', 'command_id': 'save-' + memory_id, **extra}


@mock.patch.object(authorization, 'FULL_AUTO_SWITCHES_AT_START', frozenset())
class MemorySaveAuthorization(unittest.TestCase):
    def test_policy_84_grants_one_own_capsule_save_per_message(self):
        stack = wave9._Stack(self)
        stack.grant(maximum=8)

        def check(document):
            refused = (_save('foreign', capsule_id='rocko'),
                       _save('inherit', attributes={'source_block': {'capsule_id': 'rocko', 'memory_id': 'x'}}),
                       _save('locked', attributes={'read_only': True}))
            for payload in refused:
                self.assertIsNone(stack.authority.authorize(_call(stack, document, payload)), payload['memory_id'])
            self.assertEqual(stack.reserved(), 0)
            approval = stack.authority.authorize(_call(stack, document, _save('explicit', tags=['user-asked'])))
            self.assertIsNotNone(approval)
            self.assertIsNotNone(approval.task_grant)
            self.assertEqual(stack.reserved(), 1)
            with self.assertRaises(MediatedToolActionLimitReached):
                stack.authority.authorize(_call(stack, document, _save('voluntary', tags=['auto-lesson'])))
            self.assertEqual(stack.reserved(), 1)
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))
        rows = stack.authority._records(stack.capsule, wave9.REQUEST)
        self.assertEqual(sum(row.payload.get('memory_lesson_save') is True for row in rows[1:]), 1)

    def test_policy_84_typed_tool_grants_a_voluntary_auto_lesson(self):
        stack = wave9._Stack(self)
        stack.grant()

        def check(document):
            payload = _save('typed-voluntary', tags=['auto-lesson'], kind='episode',
                            attributes={'recall_mode': 'relevant', 'category': 'pattern'})
            self.assertIsNotNone(stack.authority.authorize(_call(stack, document, payload, TYPED_SAVE)))
            self.assertEqual(stack.reserved(), 1)
            self.assertIsNone(stack.authority.authorize(_call(
                stack, document, _save('typed-foreign', capsule_id='rocko'), TYPED_SAVE)))
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))

    def test_policy_83_grant_keeps_the_card_for_memory_save(self):
        stack = wave9._Stack(self)
        with mock.patch.object(authorization, '_POLICY_VERSION', 83):
            stack.grant()
        self.assertEqual(stack.authority._records(stack.capsule, wave9.REQUEST)[0].payload['policy_version'], 83)

        def check(document):
            self.assertIsNone(stack.authority.authorize(_call(stack, document, _save('old-grant'))))
            self.assertIsNone(stack.authority.authorize(_call(stack, document, _save('old-typed'), TYPED_SAVE)))
            self.assertEqual(stack.reserved(), 0)
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))


# 2. Anti-bloat cap --------------------------------------------------------------------------------------------------

class AutoLessonCap(unittest.TestCase):
    def test_35_saves_keep_30_active_and_never_touch_other_notes(self):
        store = _store(self)
        _note(store, 'explicit-user-note')
        _note(store, 'pinned-lesson', tags=('auto-lesson',), recall_mode='pinned')
        _note(store, 'locked-lesson', tags=('auto-lesson',), read_only=True)
        _note(store, 'expired-explicit', valid_to_ms=NOW_MS - DAY_MS)  # Expired but not an auto-lesson.
        for index in range(3):
            _note(store, f'expired-lesson-{index}', tags=('auto-lesson',), valid_to_ms=NOW_MS - DAY_MS)
        for index in range(35):
            self.assertIsNotNone(_bounded(store, index, NOW_MS + index))
            self.assertLessEqual(len(_capped(store)), lessons.MAX_AUTO_LESSONS_PER_CAPSULE)
        active = _active(store)
        self.assertEqual(sorted(_capped(store)), [f'auto-lesson-test-{index:02d}' for index in range(5, 35)])
        for kept in ('explicit-user-note', 'pinned-lesson', 'locked-lesson', 'expired-explicit'):
            self.assertIn(kept, active)
        self.assertFalse(any(key.startswith('expired-lesson-') for key in active))
        archived = store.search(capsule_id='rocko', archived=True, limit=50, check=_none)['hits']
        self.assertEqual(sorted(hit['memory_id'] for hit in archived),
                         sorted([f'expired-lesson-{index}' for index in range(3)]
                                + [f'auto-lesson-test-{index:02d}' for index in range(5)]))

    def test_expired_lessons_go_first_and_the_saved_record_is_never_archived(self):
        store = _store(self)
        for index in range(4):
            _note(store, f'live-{index}', tags=('auto-lesson',), valid_to_ms=NOW_MS + DAY_MS * (index + 1))
        _note(store, 'stale', tags=('auto-lesson',), valid_to_ms=NOW_MS - 1)
        archived = lessons.enforce_auto_lesson_cap(store, capsule_id='rocko', now_ms=NOW_MS, actor='system:test',
                                                   check=_none, max_active=4, exclude_memory_id='live-0')
        # Only the expired one goes: the three others are fewer than max_active.
        self.assertEqual(archived, 1)
        self.assertEqual(sorted(_capped(store)), ['live-0', 'live-1', 'live-2', 'live-3'])
        archived = lessons.enforce_auto_lesson_cap(store, capsule_id='rocko', now_ms=NOW_MS, actor='system:test',
                                                   check=_none, max_active=3, exclude_memory_id='live-3')
        self.assertEqual(archived, 1)  # Room for live-3: the earliest-expiring other one, live-0, is archived.
        self.assertEqual(sorted(_capped(store)), ['live-1', 'live-2', 'live-3'])

    def test_a_locked_or_untagged_record_is_never_overwritten(self):
        store = _store(self)
        _note(store, 'auto-lesson-test-00')  # A person's note that happens to use the ID.
        _note(store, 'auto-lesson-test-01', tags=('auto-lesson',), read_only=True)
        self.assertIsNone(_bounded(store, 0, NOW_MS))
        self.assertIsNone(_bounded(store, 1, NOW_MS))
        self.assertEqual(store.get(capsule_id='rocko', memory_id='auto-lesson-test-00', check=_none)['revision'], 1)


# 3. Voluntary auto-lesson through orchestrators.manage --------------------------------------------------------------

class VoluntaryAutoLessonService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='w15-service-', ignore_cleanup_errors=True)
        tmp = Path(cls._tmp.name)
        cls.fabric = OrchestratorFabric(
            state_root=tmp / 'state', source_root=ROOT, build_id='test', instance_id='test',
            resource_broker=None, harness=None, operation_log=OperationDebugLog(tmp / 'logs'))
        cls.registry = build_application_service_registry(build_orchestrator_application_service_bindings(cls.fabric))

    @classmethod
    def tearDownClass(cls):
        close = getattr(cls.fabric, 'close', None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        cls._tmp.cleanup()

    def invoke(self, payload):
        context = ApplicationServiceContext('w15-save', ApplicationPrincipal.internal(
            'user', ('history:read', 'orchestrators:manage')))
        result = self.registry.invoke('orchestrators.manage', context, payload)
        self.assertEqual(result.status, 200, result.as_dict())
        return result.result['record']

    def test_voluntary_lesson_gets_a_30_day_expiry_and_the_cap(self):
        store = self.fabric.memory
        for index in range(lessons.MAX_AUTO_LESSONS_PER_CAPSULE):
            _note(store, f'svc-old-{index:02d}', tags=('auto-lesson',), valid_to_ms=NOW_MS * 2 + index)
        _note(store, 'svc-explicit-keep')
        before = time.time_ns() // 1_000_000
        record = self.invoke({'action': 'memory_save', 'capsule_id': 'rocko', 'memory_id': 'svc-voluntary',
                              'expected_revision': 0, 'kind': 'episode', 'title': 'Retry the build with a clean cache',
                              'content': 'The build failed twice on a stale cache; clearing it fixed it.',
                              'tags': ['auto-lesson', 'build'], 'command_id': 'svc-voluntary-save',
                              'attributes': {'recall_mode': 'relevant', 'category': 'pattern'},
                              'episode': {'score': 0.9, 'learnings': 'Clear the cache first.'}})
        after = time.time_ns() // 1_000_000
        expiry = record['attributes']['valid_to_ms']
        self.assertTrue(before + lessons.AUTO_LESSON_TTL_MS <= expiry <= after + lessons.AUTO_LESSON_TTL_MS)
        self.assertEqual(record['attributes']['recall_mode'], 'relevant')
        capped = _capped(store)
        self.assertEqual(len(capped), lessons.MAX_AUTO_LESSONS_PER_CAPSULE)
        self.assertIn('svc-voluntary', capped)
        self.assertNotIn('svc-old-00', capped)  # The earliest-expiring one made room.
        self.assertIn('svc-explicit-keep', _active(store))

        explicit = self.invoke({'action': 'memory_save', 'capsule_id': 'rocko', 'memory_id': 'svc-explicit-new',
                                'expected_revision': 0, 'title': 'The person prefers short answers',
                                'content': 'Asked explicitly.', 'tags': ['preference'],
                                'command_id': 'svc-explicit-save'})
        self.assertNotIn('attributes', explicit)  # An explicit save is unchanged: no expiry, no cap.
        self.assertEqual(len(_capped(store)), lessons.MAX_AUTO_LESSONS_PER_CAPSULE)

        kept = self.invoke({'action': 'memory_save', 'capsule_id': 'rocko', 'memory_id': 'svc-own-expiry',
                            'expected_revision': 0, 'title': 'Own expiry', 'content': 'Kept as given.',
                            'tags': ['auto-lesson'], 'command_id': 'svc-own-expiry-save',
                            'attributes': {'recall_mode': 'relevant', 'valid_to_ms': NOW_MS * 3}})
        self.assertEqual(kept['attributes']['valid_to_ms'], NOW_MS * 3)
        self.assertLessEqual(len(_capped(store)), lessons.MAX_AUTO_LESSONS_PER_CAPSULE)


# 4. Workflow code backup --------------------------------------------------------------------------------------------

def _round(index, findings=(), prompt='Write the release notes for version two.'):
    context = {'blocking_findings': [{'workload_id': 'wa', 'kind': 'repairable', 'detail': detail}
                                     for detail in findings]}
    return {'round_index': index, 'operation_id': f'op-r{index}', 'created_at_ns': index + 1, 'context': context,
            'workloads': [{'workload_id': 'wa', 'role': 'worker', 'prompt': prompt},
                          {'workload_id': 'ra', 'role': 'reviewer', 'prompt': 'Review it.'}]}


def _workflow(rounds, status='accepted', workflow_id='wf-release-notes'):
    return {'workflow_id': workflow_id, 'status': status, 'rounds': rounds,
            'config': {'workflow_id': workflow_id, 'owner_capsule_id': 'rocko'}}


class WorkflowBackupLesson(unittest.TestCase):
    def setUp(self):
        self.store = _store(self)
        self.fabric = SimpleNamespace(memory=self.store)

    def test_a_clean_one_round_or_unaccepted_workflow_saves_nothing(self):
        self.assertIsNone(lessons.record_workflow_backup_lesson(self.fabric, _workflow([_round(0)])))
        struggle = [_round(0), _round(1, ['Missing changelog link.'])]
        self.assertIsNone(lessons.record_workflow_backup_lesson(self.fabric, _workflow(struggle, 'blocked')))
        self.assertEqual(_active(self.store), {})

    def test_struggle_then_success_saves_one_compact_relevant_episode_and_merges(self):
        struggle = [_round(0), _round(1, ['Missing changelog link.']), _round(2, ['Version number wrong.'])]
        before = time.time_ns() // 1_000_000
        saved = lessons.record_workflow_backup_lesson(self.fabric, _workflow(struggle), {'status': 'accepted'})
        record = saved['record']
        self.assertEqual(record['kind'], 'episode')
        self.assertEqual(record['memory_id'], 'auto-lesson-wf-wf-release-notes')
        self.assertEqual(record['tags'], ['auto-lesson', 'workflow-lesson'])
        self.assertEqual(record['attributes']['recall_mode'], 'relevant')
        self.assertEqual(record['attributes']['category'], 'pattern')
        self.assertGreaterEqual(record['attributes']['valid_to_ms'], before + lessons.AUTO_LESSON_TTL_MS)
        self.assertEqual(record['episode']['session_id'], 'wf-release-notes')
        self.assertIn('Missing changelog link.', record['content'])
        self.assertIn('3 rounds', record['content'])
        self.assertLessEqual(len(record['content'].encode()), 4096)
        self.assertLessEqual(len(record['episode']['learnings'].encode()), 2048)
        again = lessons.record_workflow_backup_lesson(self.fabric, _workflow(struggle))['record']
        self.assertEqual((again['memory_id'], again['revision']), (record['memory_id'], 2))
        self.assertEqual(list(_active(self.store)), [record['memory_id']])

    def test_a_lesson_the_agent_saved_for_that_workflow_wins(self):
        self.store.save(capsule_id='rocko', memory_id='rocko-own-lesson', expected_revision=0, kind='episode',
                        title='My lesson', content='Check the changelog first.', tags=['auto-lesson'], source='',
                        outcome='succeeded', archived=False, command_id='own-lesson', actor='capsule/rocko',
                        check=_none, attributes={'recall_mode': 'relevant'},
                        episode={'score': 1, 'learnings': '', 'session_id': 'wf-release-notes'})
        self.assertTrue(lessons.has_session_lesson(self.store, capsule_id='rocko', session_id='wf-release-notes',
                                                   check=_none))
        self.assertFalse(lessons.has_session_lesson(self.store, capsule_id='rocko', session_id='wf-other',
                                                    check=_none))
        struggle = [_round(0), _round(1, ['Missing changelog link.'])]
        self.assertIsNone(lessons.record_workflow_backup_lesson(self.fabric, _workflow(struggle)))
        self.assertEqual(list(_active(self.store)), ['rocko-own-lesson'])

    def test_the_backup_never_raises(self):
        broken = SimpleNamespace(memory=SimpleNamespace(database_path=None))
        struggle = [_round(0), _round(1, ['x'])]
        self.assertIsNone(lessons.record_workflow_backup_lesson(broken, _workflow(struggle)))
        self.assertIsNone(lessons.record_workflow_backup_lesson(self.fabric, None))


class WorkflowBackupWiring(unittest.TestCase):
    """The real controller's acceptance saves the lesson only after a repair round."""

    def test_one_round_saves_nothing_and_a_repaired_workflow_saves_one_lesson(self):
        stack = wave9._Stack(self)
        result, _ = stack.run_with(lambda document: None)
        self.assertEqual(result['status'], 'accepted')
        self.assertEqual(_capped(stack.fabric.memory), {})

        reviews = []

        def review_once_rejected(document):
            reviews.append(True)
            if len(reviews) > 1:
                return wave9._review(document)
            hashes = list(dict.fromkeys(item['artifact_sha256'] for item in document['dependencies']))
            return json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'], 'verdict': 'rejected',
                               'summary': 'Needs a fix.', 'evidence_sha256': hashes,
                               'blocking_findings': [{'workload_id': 'wa', 'kind': 'repairable',
                                                      'detail': 'Add the missing summary line.'}],
                               'suggested_tasks': []})
        with mock.patch.object(wave9, '_review', review_once_rejected):
            stack = wave9._Stack(self)
        result, _ = stack.run_with(lambda document: None)
        self.assertEqual(result['status'], 'accepted')
        self.assertEqual(len(result['rounds']), 2)
        capped = _capped(stack.fabric.memory)
        self.assertEqual(list(capped), ['auto-lesson-wf-wave9-workflow'])
        record = stack.fabric.memory.get(capsule_id='rocko', memory_id='auto-lesson-wf-wave9-workflow', check=_none)
        self.assertIn('Add the missing summary line.', record['content'])


# 5. Chat turn-recovery code backup ----------------------------------------------------------------------------------

class TurnRecoveryBackupLesson(unittest.TestCase):
    def setUp(self):
        self.store = _store(self)
        self.fabric = SimpleNamespace(memory=self.store)

    def record(self, failed, succeeded=('application.vme.render',), saved=False, request_id='turn-1'):
        return lessons.record_turn_recovery_backup_lesson(
            self.fabric, capsule_id='rocko', request_id=request_id, failed_tools=failed,
            succeeded_tools=succeeded, saved_memory_in_turn=saved)

    def test_fewer_than_two_failures_or_no_success_saves_nothing(self):
        self.assertIsNone(self.record([('application.vme.render', 'invalid_arguments')]))
        self.assertIsNone(self.record([('a.tool', 'x'), ('a.tool', 'y')], succeeded=()))
        self.assertEqual(_active(self.store), {})

    def test_two_failures_then_success_saves_one_tool_insight_and_merges(self):
        failed = [('application.vme.render', 'invalid_arguments'), ('application.vme.render', 'handler_failed')]
        record = self.record(failed)['record']
        self.assertEqual(record['attributes']['category'], 'tool_insight')
        self.assertEqual(record['tags'], ['auto-lesson', 'turn-recovery'])
        self.assertEqual(record['episode']['session_id'], 'turn-1')
        self.assertTrue(record['memory_id'].startswith('auto-lesson-turn-'))
        self.assertEqual(len(record['memory_id']), len('auto-lesson-turn-') + 16)
        again = self.record(list(reversed(failed)) + failed[:1], request_id='turn-2')['record']
        self.assertEqual((again['memory_id'], again['revision']), (record['memory_id'], 2))
        self.assertEqual(list(_active(self.store)), [record['memory_id']])

    def test_a_turn_that_saved_its_own_memory_is_skipped(self):
        failed = [('application.vme.render', 'invalid_arguments'), ('application.vme.render', 'handler_failed')]
        self.assertIsNone(self.record(failed, saved=True))
        trace = [('application.vme.render', 'render', 'failed', 'invalid_arguments'),
                 ('application.vme.render', 'render', 'failed', 'handler_failed'),
                 ('application.vme.render', 'render', 'succeeded', None),
                 (MANAGE, 'memory_save', 'succeeded', None)]
        self.assertIsNone(lessons.record_turn_recovery_from_trace(self.fabric, capsule_id='rocko',
                                                                  request_id='turn-3', trace=trace))
        self.assertEqual(_active(self.store), {})

    def test_the_trace_classifier_ignores_housekeeping_successes(self):
        failures = [('application.vme.render', 'render', 'failed', 'invalid_arguments')] * 2
        only_discovery = failures + [('tool.schema', None, 'succeeded', None)]
        self.assertIsNone(lessons.record_turn_recovery_from_trace(self.fabric, capsule_id='rocko',
                                                                  request_id='turn-4', trace=only_discovery))
        saved = lessons.record_turn_recovery_from_trace(
            self.fabric, capsule_id='rocko', request_id='turn-5',
            trace=failures + [('application.vme.render', 'render', 'succeeded', None)])
        self.assertIn('application.vme.render:render (invalid_arguments) x2', saved['record']['content'])


# 6. End-to-end recall -----------------------------------------------------------------------------------------------

class AutoLessonRecall(unittest.TestCase):
    def test_a_saved_lesson_is_recalled_by_relevance_until_it_expires(self):
        store = _store(self)
        struggle = [_round(0, prompt='Render the trailer video with subtitles.'),
                    _round(1, ['Subtitles were out of sync.'], prompt='Render the trailer video with subtitles.')]
        record = lessons.record_workflow_backup_lesson(SimpleNamespace(memory=store), _workflow(struggle))['record']
        now = time.time_ns() // 1_000_000
        recalled = store.recall(capsule_id='rocko', prompt='Please render another trailer with subtitles',
                                observed_at_ms=now, check=_none)
        self.assertIsNotNone(recalled)
        self.assertEqual([item['memory_id'] for item in json.loads(recalled)['records']], [record['memory_id']])
        self.assertIsNone(store.recall(capsule_id='rocko', prompt='Please render another trailer with subtitles',
                                       observed_at_ms=record['attributes']['valid_to_ms'], check=_none))


# 7. Production trajectory pruning -----------------------------------------------------------------------------------

def _turn(index):
    digest = lambda text: hashlib.sha256(text.encode()).hexdigest()  # noqa: E731
    return dict(service_id='service', build_id='build', instance_id='instance', session_id='session',
                request_id=f'request-{index:04d}', phase='chat', provider_id='provider', requested_model='model',
                policy_id='policy', policy_sha256=digest('policy'), role_id='worker', selected_skill_ids=(),
                prompt_sha256=digest(f'prompt-{index}'), routing_receipt_sha256=digest('routing'),
                response_sha256=digest(f'response-{index}'), started_at_ns=1, completed_at_ns=1000001,
                latency_us=1000, cpu_time_us=None, peak_rss_bytes=None, provider_tokens=3)


class ProductionTrajectoryPruning(unittest.TestCase):
    def test_510_production_rows_keep_the_newest_500_and_benchmark_splits_stay(self):
        folder = tempfile.TemporaryDirectory(prefix='w15-learning-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        recorder = ProductionLearningTrajectoryRecorder(Path(folder.name) / 'learning.sqlite3')
        self.assertEqual(recorder.max_production_trajectories, MAX_PRODUCTION_TRAJECTORIES)
        template, _ = recorder.record_completed_turn(**_turn(0))
        base = template.as_dict()
        rows, production_ids = [], [template.trajectory_id]
        for split, count in (('development', 3), ('held_out', 2), ('production', 508)):
            for index in range(count):
                trajectory = LearningTrajectory.from_dict(
                    {**base, 'trajectory_id': f'{split}-trajectory-{index:04d}', 'split': split})
                encoded = _canonical_json(trajectory.as_dict())
                rows.append((trajectory.trajectory_id, trajectory.fixture_id, split, trajectory.policy_artifact_id,
                             hashlib.sha256(encoded).hexdigest(), encoded))
                if split == 'production':
                    production_ids.append(trajectory.trajectory_id)
        with closing(sqlite3.connect(recorder.store.database_path)) as connection, connection:  # One transaction.
            connection.executemany('INSERT INTO learning_trajectories VALUES (?,?,?,?,?,?)', rows)
        self.assertEqual(recorder.store.count(split='production'), 509)
        newest, replayed = recorder.record_completed_turn(**_turn(1))  # The 510th production row.
        self.assertFalse(replayed)
        production_ids.append(newest.trajectory_id)
        self.assertEqual(recorder.store.count(split='production'), 500)
        kept = set(recorder.store.list_ids(split='production', limit=10_000))
        self.assertEqual(kept, set(production_ids[-500:]))
        self.assertEqual(recorder.store.load(newest.trajectory_id), newest)
        self.assertEqual((recorder.store.count(split='development'), recorder.store.count(split='held_out')), (3, 2))
        for split in ('development', 'held_out', 'validation'):
            with self.assertRaises(ValueError):
                recorder.store.prune_split(split, keep_latest=0)
        self.assertEqual((recorder.store.count(split='development'), recorder.store.count(split='held_out')), (3, 2))
        self.assertEqual(recorder.store.prune_split('production', keep_latest=500), 0)

    def test_a_small_cap_keeps_only_the_newest_recorded_turns(self):
        folder = tempfile.TemporaryDirectory(prefix='w15-learning-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        recorder = ProductionLearningTrajectoryRecorder(Path(folder.name) / 'learning.sqlite3',
                                                        max_production_trajectories=2)
        recorded = [recorder.record_completed_turn(**_turn(index))[0].trajectory_id for index in range(4)]
        self.assertEqual(set(recorder.store.list_ids(split='production')), set(recorded[-2:]))
        with self.assertRaises(ValueError):
            ProductionLearningTrajectoryRecorder(Path(folder.name) / 'other.sqlite3', max_production_trajectories=0)


if __name__ == '__main__':
    unittest.main()
