"""Wave 17: a compact paged agent directory (orchestrators.read capsule_directory) and one-card subtree retirement
(orchestrators.manage retire_capsules).

capsule_directory: kind/status/parent/archived/query filters, live child and descendant counts, cursor paging with
an exact total, and read_content filtering. retire_capsules: a subtree is cancelled and archived deepest first in one
call; archived targets are skipped; an exact replay answers the same; the master, a busy agent and a caller outside
its branch are refused before anything changes. Approval: retire_capsules is in no Full auto table, authorize never
approves it (not even with every stop switch on), and only the local person may answer its card.

Pure stdlib unittest: real fabrics and the real orchestrators.read/manage/chat handlers.
"""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import task_execution_authorization as authorization
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError, build_application_service_registry,
)
from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import (
    ORCHESTRATOR_MANAGEMENT_ACTIONS, build_orchestrator_application_service_bindings,
)
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.orchestrator_read_actions import PEOPLE_ONLY_READ_ACTIONS, visible_read_actions

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
MANAGE = 'application.orchestrators.manage'
SCOPES = ('orchestrators:chat', 'orchestrators:read', 'orchestrators:manage')
LOCAL = ApplicationPrincipal.internal('user', SCOPES)
REMOTE = ApplicationPrincipal('user', 'http', SCOPES, True, True)
SYSTEM = 'system'


class _Fabric:
    """One real fabric (no broker, no model) per test class; _make adds capsules under it."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='w17-', ignore_cleanup_errors=True)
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

    @classmethod
    def _make(cls, capsule_id, parent, kind, *, depth=0, name=None):
        orchestrator = kind == 'sub_orchestrator'
        cls.fabric.create_capsule(
            capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='delegated',
            name=name or capsule_id, objective='Wave 17 fixture.', isolation_level='logical', project_ids=(),
            capability_ids=('orchestrators.manage', 'orchestrators.read') if orchestrator else (),
            can_create_children=depth > 0, max_descendant_depth=depth, command_id='create-' + capsule_id)

    @classmethod
    def _archive(cls, capsule_id):
        for status in ('cancelled', 'archived'):
            cls.fabric.transition_capsule(capsule_id=capsule_id, status=status, checkpoint_id=None,
                                          command_id=f'fixture-{status}-{capsule_id}')

    def statuses(self, *capsule_ids):
        capsules = {item.capsule_id: item.status for item in self.fabric.agent_graph.snapshot().capsules}
        return [capsules[capsule_id] for capsule_id in capsule_ids]


class CapsuleDirectory(_Fabric, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._make('d-a', 'rocko', 'sub_orchestrator', depth=2, name='Planner Alpha')
        cls._make('d-a-w', 'd-a', 'worker', name='Worker Wendy')
        cls._make('d-a-r', 'd-a', 'reviewer', name='Reviewer Rex')
        cls._make('d-a-x', 'd-a', 'worker', name='Old Worker')
        cls._archive('d-a-x')
        cls._make('d-b', 'rocko', 'sub_orchestrator', depth=1, name='Planner Beta')
        cls.fabric.grant_visibility(
            grant_id='grant-db-reads-daw', subject_capsule_id='d-a-w', grantee_kind='capsule', grantee_id='d-b',
            scope_kind='capsule', scope_id='d-a-w', permissions=('read_content',), expires_at_ns=None,
            command_id='grant-db-reads-daw')

    def page(self, principal_id=SYSTEM, **filters):
        return self.fabric.capsule_directory(principal_id=principal_id, **filters)

    def ids(self, principal_id=SYSTEM, **filters):
        return [item['capsule_id'] for item in self.page(principal_id, **filters)['capsules']]

    def test_filters_by_kind_status_parent_archived_and_query(self):
        self.assertEqual(self.ids(), ['d-a', 'd-a-r', 'd-a-w', 'd-b', 'rocko'])
        self.assertEqual(self.ids(capsule_kind='worker'), ['d-a-w'])
        self.assertEqual(self.ids(capsule_kind='worker', include_archived=True), ['d-a-w', 'd-a-x'])
        self.assertEqual(self.ids(status='archived'), ['d-a-x'])  # Asking for archived includes them.
        self.assertEqual(self.ids(status='active', capsule_kind='sub_orchestrator'), ['d-a', 'd-b'])
        self.assertEqual(self.ids(parent_capsule_id='d-a'), ['d-a-r', 'd-a-w'])
        self.assertEqual(self.ids(parent_capsule_id='d-a', include_archived=True), ['d-a-r', 'd-a-w', 'd-a-x'])
        self.assertEqual(self.ids(query='D-A-R'), ['d-a-r'])  # ID, any case.
        self.assertEqual(self.ids(query='planner'), ['d-a', 'd-b'])  # Display name, any case.
        self.assertEqual(self.ids(query='old'), [])
        self.assertEqual(self.ids(query='old', include_archived=True), ['d-a-x'])

    def test_rows_are_compact_and_counts_leave_archived_out(self):
        page = self.page()
        self.assertEqual(page['schema_version'], 1)
        self.assertEqual(page['graph_revision'], self.fabric.agent_graph.snapshot().revision)
        rows = {row['capsule_id']: row for row in page['capsules']}
        self.assertEqual(set(rows['d-a']), {'capsule_id', 'display_name', 'capsule_kind', 'status',
                                            'parent_capsule_id', 'active_child_count', 'descendant_count',
                                            'updated_at_ns'})
        self.assertEqual((rows['d-a']['display_name'], rows['d-a']['capsule_kind'], rows['d-a']['parent_capsule_id']),
                         ('Planner Alpha', 'sub_orchestrator', 'rocko'))
        self.assertEqual((rows['rocko']['active_child_count'], rows['rocko']['descendant_count']), (2, 4))
        self.assertEqual((rows['d-a']['active_child_count'], rows['d-a']['descendant_count']), (2, 2))
        self.assertEqual((rows['d-a-w']['active_child_count'], rows['d-a-w']['descendant_count']), (0, 0))

    def test_pages_with_cursor_and_an_exact_total(self):
        seen, cursor, totals = [], None, set()
        for expected in (['d-a', 'd-a-r'], ['d-a-w', 'd-b'], ['rocko']):
            page = self.page(limit=2, cursor=cursor)
            self.assertEqual([row['capsule_id'] for row in page['capsules']], expected)
            totals.add(page['total_matching'])
            seen.extend(expected)
            cursor = page['next_cursor']
        self.assertIsNone(cursor)
        self.assertEqual(totals, {5})
        self.assertEqual(seen, self.ids())
        exact = self.page(limit=5)
        self.assertEqual((len(exact['capsules']), exact['next_cursor']), (5, None))

    def test_only_capsules_the_principal_may_read(self):
        self.assertEqual(self.ids('capsule/rocko'), ['d-a', 'd-a-r', 'd-a-w', 'd-b', 'rocko'])  # Master sees its whole managed tree.
        self.assertEqual(self.ids('capsule/d-a'), ['d-a', 'd-a-r', 'd-a-w'])  # Sub-orchestrator sees its own branch, never sibling d-b.
        self.assertEqual(self.ids('capsule/d-b'), ['d-a-w', 'd-b'])  # Itself, and one exact read grant.
        self.assertEqual(self.ids('capsule/d-a-r'), ['d-a-r'])
        self.assertEqual(self.ids('first-party-ui:local'), ['rocko'])
        self.assertEqual(self.page('capsule/d-b')['total_matching'], 2)

    def test_bad_inputs_are_refused(self):
        for filters in ({'capsule_kind': 'verifier'}, {'status': 'running'}, {'limit': 0}, {'limit': 65},
                        {'query': 'x' * 129}, {'cursor': 'bad cursor'}, {'parent_capsule_id': ''}):
            with self.assertRaises(ValueError, msg=filters):
                self.page(**filters)
        with self.assertRaises(TypeError):
            self.page(include_archived='yes')

    def test_the_read_service_answers_agents_and_people(self):
        self.assertNotIn('capsule_directory', PEOPLE_ONLY_READ_ACTIONS)
        self.assertIn('capsule_directory', visible_read_actions('capsule/rocko'))
        agent = ApplicationPrincipal.internal('capsule/d-b', SCOPES)
        result = self.registry.invoke('orchestrators.read', ApplicationServiceContext('w17-dir', agent), {
            'action': 'capsule_directory', 'capsule_kind': 'worker', 'limit': 8})
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual([row['capsule_id'] for row in result.result['capsules']], ['d-a-w'])
        refused = self.registry.invoke('orchestrators.read', ApplicationServiceContext('w17-dir-2', LOCAL), {
            'action': 'capsule_directory', 'capsule_id': 'rocko'})
        self.assertEqual((refused.ok, refused.status), (False, 400))


class RetireCapsules(_Fabric, unittest.TestCase):
    def tree(self, prefix):
        """prefix (sub-orchestrator) > prefix-sub (sub-orchestrator) > prefix-sub-w; prefix > prefix-w, prefix-r."""
        self._make(prefix, 'rocko', 'sub_orchestrator', depth=3)
        self._make(prefix + '-sub', prefix, 'sub_orchestrator', depth=1)
        self._make(prefix + '-sub-w', prefix + '-sub', 'worker')
        self._make(prefix + '-w', prefix, 'worker')
        self._make(prefix + '-r', prefix, 'reviewer')
        return [prefix, prefix + '-r', prefix + '-sub', prefix + '-sub-w', prefix + '-w']

    def retire(self, capsule_ids, command_id, principal_id=SYSTEM, **options):
        return self.fabric.retire_capsules(principal_id=principal_id, capsule_ids=capsule_ids,
                                           command_id=command_id, **options)

    def test_a_subtree_is_cancelled_then_archived_deepest_first_in_one_call(self):
        ids = self.tree('ra')
        calls = []
        real = self.fabric.transition_capsule

        def transition(**kwargs):
            calls.append((kwargs['capsule_id'], kwargs['status']))
            return real(**kwargs)
        with mock.patch.object(self.fabric, 'transition_capsule', transition):
            result = self.retire(['ra'], 'retire-ra-1')
        order = ['ra-sub-w', 'ra-r', 'ra-sub', 'ra-w', 'ra']
        self.assertEqual(calls, [(capsule_id, status) for capsule_id in order for status in ('cancelled', 'archived')])
        self.assertEqual(self.statuses(*ids), ['archived'] * 5)
        self.assertEqual(result['retired'], ids)
        self.assertEqual((result['retired_count'], result['already_archived'], result['already_archived_count']),
                         (5, [], 0))
        self.assertIs(result['include_descendants'], True)
        self.assertEqual(result['graph_revision'], self.fabric.agent_graph.snapshot().revision)
        self.assertEqual(self.statuses('rocko'), ['active'])

    def test_archived_targets_are_skipped_and_a_replay_answers_the_same(self):
        self.tree('rb')
        self._archive('rb-w')
        self.fabric.transition_capsule(capsule_id='rb-r', status='paused', checkpoint_id=None,
                                       command_id='fixture-pause-rb-r')
        first = self.retire(['rb'], 'retire-rb-1')
        self.assertEqual(first['retired'], ['rb', 'rb-r', 'rb-sub', 'rb-sub-w'])
        self.assertEqual(first['already_archived'], ['rb-w'])
        revision = self.fabric.agent_graph.snapshot().revision
        self.assertEqual(self.retire(['rb'], 'retire-rb-1'), first)  # Exact replay: same answer, nothing new.
        self.assertEqual(self.fabric.agent_graph.snapshot().revision, revision)
        later = self.retire(['rb'], 'retire-rb-2')
        self.assertEqual((later['retired'], later['already_archived_count']), ([], 5))

    def test_without_descendants_only_the_named_capsules_go(self):
        self.tree('rc')
        result = self.retire(['rc-sub-w', 'rc-w'], 'retire-rc-1', include_descendants=False)
        self.assertEqual(result['retired'], ['rc-sub-w', 'rc-w'])
        self.assertEqual(self.statuses('rc', 'rc-sub', 'rc-sub-w', 'rc-w'), ['active', 'active', 'archived', 'archived'])

    def test_a_sub_orchestrator_may_retire_its_own_branch_only(self):
        self.tree('rd')
        self.tree('re')
        before = self.statuses('re', 're-w')
        with self.assertRaises(PermissionError):
            self.retire(['re'], 'retire-re-by-rd', principal_id='capsule/rd')
        with self.assertRaises(PermissionError):
            self.retire(['rd-sub'], 'retire-rd-by-worker', principal_id='capsule/rd-w')
        self.assertEqual(self.statuses('re', 're-w'), before)
        result = self.retire(['rd-sub'], 'retire-rd-sub', principal_id='capsule/rd')
        self.assertEqual(result['retired'], ['rd-sub', 'rd-sub-w'])
        self.assertEqual(self.statuses('rd', 'rd-w'), ['active', 'active'])

    def test_the_master_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'Cannot retire the master orchestrator'):
            self.retire(['rocko'], 'retire-master')
        self.assertEqual(self.statuses('rocko'), ['active'])

    def test_a_live_chat_turn_refuses_the_whole_call_before_any_change(self):
        ids = self.tree('rf')
        key = ('rf-sub', 'turn-live')
        with self.fabric._active_chat_lock:
            self.fabric._active_chat_cancellations[key] = threading.Event()
        try:
            with self.assertRaises(ApplicationServiceError) as caught:
                self.retire(['rf'], 'retire-rf-1')
            self.assertEqual((caught.exception.code, caught.exception.status), ('orchestrators.retire_busy', 409))
            self.assertIn('rf-sub', str(caught.exception))
            self.assertEqual(self.statuses(*ids), ['active'] * 5)
            # Wave 19: a turn told to Stop is still running work until its handler leaves the turn.
            self.fabric._active_chat_cancellations[key].set()
            with self.assertRaises(ApplicationServiceError) as caught:
                self.retire(['rf'], 'retire-rf-2')
            self.assertEqual(caught.exception.code, 'orchestrators.retire_busy')
            with self.fabric._active_chat_lock:
                self.fabric._active_chat_cancellations.pop(key, None)
            self.assertEqual(self.retire(['rf'], 'retire-rf-1')['retired_count'], 5)
        finally:
            with self.fabric._active_chat_lock:
                self.fabric._active_chat_cancellations.pop(key, None)

    def test_bad_inputs_are_refused(self):
        self.tree('rg')
        for capsule_ids, error in (([], ValueError), ('rg', TypeError), (['rg', 'rg'], ValueError),
                                   (['missing-capsule'], KeyError), ([f'x{n}' for n in range(129)], ValueError)):
            with self.assertRaises(error, msg=capsule_ids):
                self.retire(capsule_ids, 'retire-rg-bad')
        with self.assertRaises(TypeError):
            self.retire(['rg'], 'retire-rg-bad', include_descendants='yes')
        with self.assertRaises(ValueError):
            self.retire(['rg'], 'x' * 129)
        self.assertEqual(self.statuses('rg'), ['active'])

    def test_the_manage_service_runs_it_and_says_busy_with_409(self):
        self.tree('rh')
        self.assertIn('retire_capsules', ORCHESTRATOR_MANAGEMENT_ACTIONS)
        context = ApplicationServiceContext('w17-retire', LOCAL)
        key = ('rh-w', 'turn-live')
        with self.fabric._active_chat_lock:
            self.fabric._active_chat_cancellations[key] = threading.Event()
        try:
            busy = self.registry.invoke('orchestrators.manage', context, {
                'action': 'retire_capsules', 'capsule_ids': ['rh'], 'command_id': 'retire-rh-1'})
            self.assertEqual((busy.ok, busy.status, busy.error_code), (False, 409, 'orchestrators.retire_busy'))
        finally:
            with self.fabric._active_chat_lock:
                self.fabric._active_chat_cancellations.pop(key, None)
        result = self.registry.invoke('orchestrators.manage', context, {
            'action': 'retire_capsules', 'capsule_ids': ['rh'], 'command_id': 'retire-rh-1'})
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(result.result['retired_count'], 5)
        stray = self.registry.invoke('orchestrators.manage', context, {
            'action': 'retire_capsules', 'capsule_ids': ['rh'], 'command_id': 'retire-rh-2', 'force': True})
        self.assertEqual((stray.ok, stray.status), (False, 400))
        master = self.registry.invoke('orchestrators.manage', context, {
            'action': 'retire_capsules', 'capsule_ids': ['rocko'], 'command_id': 'retire-rh-3'})
        self.assertEqual((master.ok, master.status), (False, 400))


def _invocation(tool_id, payload=None):
    return SimpleNamespace(tool_id=tool_id, arguments={'payload': payload or {}})


RETIRE = {'action': 'retire_capsules', 'capsule_ids': ['some-agent'], 'command_id': 'retire-card-1'}


class RetireNeedsTheLocalPersonsCard(_Fabric, unittest.TestCase):
    def approve(self, principal, invocation):
        """Through the real orchestrators.chat approve handler, as Wave 14's tests do."""
        seen = {}

        def chat_tool_control(**kwargs):
            seen['local_ui_approved'] = kwargs['check_approval'](invocation)
            return {'approved': True}
        harness = SimpleNamespace(runtime=SimpleNamespace(worker=object()))
        with mock.patch.object(self.fabric, 'chat_tool_control', chat_tool_control), \
                mock.patch.object(self.fabric, 'harness', harness), \
                mock.patch.object(self.fabric, 'require_capsule_permission', lambda **kwargs: None):
            result = self.registry.invoke('orchestrators.chat', ApplicationServiceContext('w17-approve', principal), {
                'action': 'approve', 'capsule_id': 'rocko', 'request_id': 'turn-1', 'invocation_id': 'inv-1',
                'expected_invocation_sha256': 'a' * 64, 'approval_id': 'approval-1', 'expires_at_ns': 2**62})
        return result, seen

    def test_no_full_auto_table_lists_it(self):
        for version in range(1, authorization._POLICY_VERSION + 1):
            for tool, actions in authorization.policy_actions_for_version(version).items():
                self.assertNotIn('retire_capsules', actions, (version, tool))

    def test_only_retire_capsules_needs_the_local_card(self):
        self.assertTrue(authorization.requires_local_card_approval(_invocation(MANAGE, RETIRE)))
        self.assertTrue(authorization.requires_local_card_approval(SimpleNamespace(
            tool_id=MANAGE, arguments={'payload_json': '{"action": "retire_capsules"}'})))
        for payload in ({'action': 'transition'}, {}, {'action': 'retire_capsules_x'}):
            self.assertFalse(authorization.requires_local_card_approval(_invocation(MANAGE, payload)), payload)
        self.assertFalse(authorization.requires_local_tool_approval(_invocation(MANAGE, RETIRE)))

    def test_a_remote_principal_is_refused_and_the_local_person_approves(self):
        result, seen = self.approve(REMOTE, _invocation(MANAGE, RETIRE))
        self.assertEqual((result.ok, result.status, result.error_code), (False, 403, 'approvals.local_ui_required'))
        self.assertEqual(seen, {})
        result, seen = self.approve(LOCAL, _invocation(MANAGE, RETIRE))
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(seen, {'local_ui_approved': False})
        result, _seen = self.approve(REMOTE, _invocation(MANAGE, {'action': 'transition'}))
        self.assertTrue(result.ok, result.as_dict())  # Other management cards stay as they were.

    def test_policy_84_text_names_both_actions(self):
        text = authorization._context_text(4, 84)
        self.assertIn('capsule_directory', text)
        self.assertIn('retire_capsules', text)


@mock.patch.object(authorization, 'FULL_AUTO_SWITCHES_AT_START', frozenset())
class RetireNeverRunsOnAFullAutoGrant(unittest.TestCase):
    def test_full_auto_keeps_the_card_even_with_every_stop_switch_on(self):
        from agent_rocko.self_build_tests.test_wave9_recover_workflow_policy import _Stack
        stack = _Stack(self)
        stack.grant(maximum=4)

        def check(document):
            invocation = stack.call(document, RETIRE)
            self.assertIsNone(stack.authority.authorize(invocation))
            with mock.patch.object(authorization, 'FULL_AUTO_SWITCHES_AT_START', authorization._ALL_SWITCHES):
                self.assertIsNone(stack.authority.authorize(invocation))
            granted = SimpleNamespace(task_grant={'stream_id': 's'}, approved_by='user')
            with self.assertRaises(MediatedToolGrantRefused):
                stack.authority.authorize(invocation, previous=granted)
            self.assertEqual(stack.reserved(), 0)
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))


if __name__ == '__main__':
    unittest.main()
