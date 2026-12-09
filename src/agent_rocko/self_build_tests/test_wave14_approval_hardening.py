"""Wave 14: approval hardening.

P1-4: destructive (_CARD_ONLY) and self-build cards are approved by the local person only; a remote principal is
refused with approvals.local_ui_required, while connector cards keep connectors.local_ui_required.
_run_resume: the resume claim is released last, after its tries and its approval_resumed row are recorded.
P1-3: pending_approvals_summary lists held and paused cards from memory, by capsule read permission.

Pure stdlib unittest: one real fabric and the real orchestrators.chat/read handlers; the card itself is a stand-in
handed to the real check_approval closure.
"""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import chat_tool_server
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.chat_approval_answer import ApprovalAnswerSweep
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.orchestrator_read_actions import PEOPLE_ONLY_READ_ACTIONS, visible_read_actions
from agent_rocko.task_execution_authorization import requires_local_card_approval, requires_local_tool_approval

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path('/usr/local/share/agent-rocko/source')
ROOT = _CANDIDATE_ROOT if (_CANDIDATE_ROOT / 'config').is_dir() else (
    _INSTALLED_ROOT if (_INSTALLED_ROOT / 'config').is_dir() else _CANDIDATE_ROOT)
SCOPES = ('orchestrators:chat', 'orchestrators:read')
LOCAL = ApplicationPrincipal.internal('user', SCOPES)
REMOTE = ApplicationPrincipal('user', 'http', SCOPES, True, True)


def _invocation(tool_id, payload=None):
    return SimpleNamespace(tool_id=tool_id, arguments={'payload': payload or {}})


class _Fabric:
    """Fixture: _setup builds one real fabric and its registry for the whole class (it is the slow part)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='w14-', ignore_cleanup_errors=True)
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


class LocalOnlyCards(_Fabric, unittest.TestCase):
    def approve(self, principal, invocation):
        """Through the real orchestrators.chat approve handler; the card's lookup is a stand-in that runs the real
        check_approval closure on the given invocation."""
        seen = {}

        def chat_tool_control(**kwargs):
            seen['local_ui_approved'] = kwargs['check_approval'](invocation)
            return {'approved': True}
        # The chat capability is open only with a worker; a stand-in one, since no model is called here.
        harness = SimpleNamespace(runtime=SimpleNamespace(worker=object()))
        with mock.patch.object(self.fabric, 'chat_tool_control', chat_tool_control), \
                mock.patch.object(self.fabric, 'harness', harness), \
                mock.patch.object(self.fabric, 'require_capsule_permission', lambda **kwargs: None):
            result = self.registry.invoke('orchestrators.chat', ApplicationServiceContext('w14-approve', principal), {
                'action': 'approve', 'capsule_id': 'rocko', 'request_id': 'turn-1', 'invocation_id': 'inv-1',
                'expected_invocation_sha256': 'a' * 64, 'approval_id': 'approval-1', 'expires_at_ns': 2**62})
        return result, seen

    def test_card_only_and_self_build_tools_need_the_local_card(self):
        for tool_id in ('application.models.hub.remove', 'application.storage.manage.effects',
                        'application.self_build.manage.effects', 'application.self_build.application_update',
                        'application.self_build.application_restart', 'application.self_build.promote'):
            self.assertTrue(requires_local_card_approval(_invocation(tool_id)), tool_id)
            self.assertFalse(requires_local_tool_approval(_invocation(tool_id)), tool_id)
        for tool_id in ('application.models.fleet.effects', 'application.connectors.invoke.effects',
                        'application.workspaces.manage'):
            self.assertFalse(requires_local_card_approval(_invocation(tool_id)), tool_id)

    def test_a_remote_principal_is_refused_on_destructive_and_self_build_cards(self):
        for tool_id in ('application.models.hub.remove', 'application.storage.manage.effects',
                        'application.self_build.manage.effects', 'application.self_build.application_update'):
            result, seen = self.approve(REMOTE, _invocation(tool_id, {'action': 'apply'}))
            self.assertFalse(result.ok, tool_id)
            self.assertEqual((result.status, result.error_code), (403, 'approvals.local_ui_required'), tool_id)
            self.assertEqual(seen, {}, tool_id)

    def test_the_local_person_approves_destructive_and_self_build_cards(self):
        for tool_id in ('application.models.hub.remove', 'application.self_build.application_update'):
            result, seen = self.approve(LOCAL, _invocation(tool_id, {'action': 'apply'}))
            self.assertTrue(result.ok, (tool_id, result.as_dict()))
            self.assertEqual(seen, {'local_ui_approved': False}, tool_id)

    def test_connector_cards_keep_their_own_refusal(self):
        result, _seen = self.approve(REMOTE, _invocation('application.connectors.invoke.effects',
                                                         {'action': 'account_access'}))
        self.assertEqual((result.status, result.error_code), (403, 'connectors.local_ui_required'))

    def test_an_ordinary_card_is_still_approvable_remotely(self):
        result, seen = self.approve(REMOTE, _invocation('application.models.fleet.effects',
                                                        {'action': 'endpoints.check'}))
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(seen, {'local_ui_approved': False})


class ResumeClaim(unittest.TestCase):
    def test_the_claim_is_released_only_after_the_tries_and_the_row(self):
        observed = []
        fabric = SimpleNamespace()
        sweep = ApprovalAnswerSweep(fabric, monotonic=lambda: 100.0)
        key = ('rocko', 'turn-1')

        def emit(**kwargs):
            with sweep._lock:
                observed.append((kwargs['event_type'], key in sweep._resuming, dict(sweep._tries.get(key, {}))))
        fabric._emit = emit
        fabric._application_services = SimpleNamespace(definition=lambda name: None)  # The invoke fails at once.
        sweep._resuming[key] = threading.current_thread()
        sweep._run_resume(key, {'action': 'send'}, {'deadline_at_ms': 1})
        self.assertEqual(len(observed), 1)
        event_type, still_claimed, tries = observed[0]
        self.assertEqual(event_type, 'orchestrator.chat.approval_resumed')
        self.assertTrue(still_claimed, 'the claim was released before the row')
        self.assertEqual((tries['tries'], tries['last']), (1, 'failed'))
        self.assertNotIn(key, sweep._resuming)

    def test_a_failing_row_still_releases_the_claim(self):
        sweep = ApprovalAnswerSweep(SimpleNamespace(), monotonic=lambda: 100.0)
        key = ('rocko', 'turn-2')
        sweep._resuming[key] = threading.current_thread()
        with mock.patch('agent_rocko.chat_approval_answer._row', side_effect=RuntimeError('row')):
            with self.assertRaises(RuntimeError):
                sweep._run_resume(key, {'action': 'send'}, {'deadline_at_ms': 1})
        self.assertNotIn(key, sweep._resuming)


class PendingApprovalsSummary(unittest.TestCase):
    def fabric(self, readable=('rocko', 'other')):
        def require_capsule_permission(*, principal_id, capsule_id, permission):
            self.assertEqual(permission, 'read_content')
            if capsule_id == 'gone':
                raise KeyError(capsule_id)
            if principal_id != 'user' or capsule_id not in readable:
                raise PermissionError(capsule_id)
        fake = SimpleNamespace(_active_chat_lock=threading.Lock(), _active_chat_cancellations={},
                               _waiting_cards=set(), require_capsule_permission=require_capsule_permission)
        fake.summary = lambda principal_id='user': OrchestratorFabric.pending_approvals_summary(
            fake, principal_id=principal_id)
        return fake

    def held(self, key, invocation_id):
        with chat_tool_server._HELD_LOCK:
            previous = chat_tool_server.HELD.get(key)
            chat_tool_server.HELD[key] = invocation_id

        def restore():
            with chat_tool_server._HELD_LOCK:
                if previous is None:
                    chat_tool_server.HELD.pop(key, None)
                else:
                    chat_tool_server.HELD[key] = previous
        self.addCleanup(restore)

    def test_nothing_waiting_is_an_empty_list(self):
        with chat_tool_server._HELD_LOCK:
            saved = dict(chat_tool_server.HELD)
            chat_tool_server.HELD.clear()
        try:
            self.assertEqual(self.fabric().summary(), {'approvals': []})
        finally:
            with chat_tool_server._HELD_LOCK:
                chat_tool_server.HELD.update(saved)

    def test_held_and_paused_cards_by_read_permission_without_stopping_turns(self):
        fake = self.fabric()
        self.held(('rocko', 'turn-b'), 'inv-b')
        self.held(('rocko', 'turn-stopping'), 'inv-stop')
        self.held(('secret', 'turn-x'), 'inv-x')
        self.held(('gone', 'turn-g'), 'inv-g')
        stopping = threading.Event()
        stopping.set()
        fake._active_chat_cancellations[('rocko', 'turn-stopping')] = stopping
        fake._active_chat_cancellations[('rocko', 'turn-b')] = threading.Event()
        fake._waiting_cards.update({('other', 'turn-a'), ('rocko', 'turn-a'), ('secret', 'turn-y')})
        self.assertEqual(fake.summary()['approvals'], [
            {'capsule_id': 'other', 'request_id': 'turn-a', 'kind': 'paused', 'invocation_id': None},
            {'capsule_id': 'rocko', 'request_id': 'turn-a', 'kind': 'paused', 'invocation_id': None},
            {'capsule_id': 'rocko', 'request_id': 'turn-b', 'kind': 'held', 'invocation_id': 'inv-b'},
        ])
        self.assertEqual(fake.summary(principal_id='someone-else')['approvals'], [])

    def test_a_cleared_paused_card_is_gone(self):
        fake = self.fabric()
        fake._waiting_cards.add(('rocko', 'turn-a'))
        self.assertEqual(len(fake.summary()['approvals']), 1)
        fake._waiting_cards.discard(('rocko', 'turn-a'))
        self.assertEqual(fake.summary()['approvals'], [])


class PendingApprovalsReadAction(_Fabric, unittest.TestCase):
    def read(self, principal, payload):
        return self.registry.invoke('orchestrators.read', ApplicationServiceContext('w14-read', principal), payload)

    def test_the_person_reads_it_and_an_agent_is_not_told_of_it(self):
        self.assertIn('pending_approvals', PEOPLE_ONLY_READ_ACTIONS)
        self.assertNotIn('pending_approvals', visible_read_actions('capsule/rocko'))
        with mock.patch.object(self.fabric, '_waiting_cards', set()), \
                mock.patch.object(chat_tool_server, 'HELD', {}):
            result = self.read(LOCAL, {'action': 'pending_approvals'})
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(list(result.result['approvals']), [])

    def test_an_agent_or_remote_caller_and_extra_fields_are_refused(self):
        agent = ApplicationPrincipal.internal('capsule/rocko', SCOPES)
        self.assertFalse(self.read(agent, {'action': 'pending_approvals'}).ok)
        self.assertFalse(self.read(REMOTE, {'action': 'pending_approvals'}).ok)
        self.assertFalse(self.read(LOCAL, {'action': 'pending_approvals', 'capsule_id': 'rocko'}).ok)


if __name__ == '__main__':
    unittest.main()
