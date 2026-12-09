"""Wave 9 Bug 1: Full auto policy 83 adds only orchestrators.manage recover_workflow, and the conversation overview
shows a live own-tools call held on an approval card.

Pure stdlib unittest: the real grant() and authorize() run inside a real workflow worker; policy 82 grants keep
their frozen table; the overview adds keys only while a call is held and the turn is not stopping.
"""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import chat_tool_server
from agent_rocko import task_execution_authorization as authorization
from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelExecutionResult, ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor

ROOT = Path(__file__).resolve().parents[3]
MANAGE = 'application.orchestrators.manage'
USER = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
PROMPT = 'Recover the stopped workflow and report what its cleanup check found.'
REQUEST = 'requirements-user'
MARKER = '{"assignment":'


class _Executor:
    def __init__(self, provider_id, output, port, reply=None):
        self.route = ModelRoute(provider_id, f'http://127.0.0.1:{port}/v1', provider_id + '-model')
        self.output, self.reply = output, reply

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        output = self.output
        if self.reply is not None:
            for message in request.messages:
                content = message.get('content') if isinstance(message, dict) else message.content
                if isinstance(content, str) and MARKER in content and '"plan_sha256"' in content:
                    output = self.reply(json.JSONDecoder().raw_decode(content[content.index(MARKER):])[0])
                    break
            else:
                raise AssertionError('No workflow evidence document in the provider request')
        return ModelExecutionResult(
            request_id=request.request_id, provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin, requested_model=self.route.model,
            observed_model=self.route.model, privacy=self.route.privacy, content=output, finish_reason='stop',
            usage=None, started_at_ns=1, completed_at_ns=2, latency_ms=1, time_to_first_token_ms=None,
            stream_event_count=0, response_sha256=hashlib.sha256(output.encode()).hexdigest())


class _Resolver:
    def __init__(self, executors):
        self.executors = executors

    def configured_model_routes(self):
        return []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        return self.executors[model_route_ref]


def _review(document):
    hashes = list(dict.fromkeys(item['artifact_sha256'] for item in document['dependencies']))
    return json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'], 'verdict': 'approved',
                       'summary': 'Dependency output checked.', 'evidence_sha256': hashes,
                       'blocking_findings': [], 'suggested_tasks': []})


class _Stack:
    """A real fabric, harness, workflow controller, runtime and authorization under one temporary folder."""

    def __init__(self, test):
        folder = tempfile.TemporaryDirectory(prefix='wave9-', ignore_cleanup_errors=True)
        test.addCleanup(folder.cleanup)
        state = Path(folder.name) / 'state'
        self.check = None
        self.broker = GlobalResourceBroker(state / 'resources.sqlite3', ResourceBudget(
            ResourceVector(2_000, 2_000_000_000, 16, 0, 0, {}), ResourceVector(500, 500_000_000, 4, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {})))
        harness = ModelHarnessRuntime(
            HarnessEventStore(state / 'harness' / 'events.sqlite3'),
            _Executor('bootstrap.worker', 'unused', 18101), reviewer=_Executor('bootstrap.reviewer', 'unused', 18102),
            artifact_root=state / 'harness' / 'artifacts',
            resource_governor=HarnessResourceGovernor(
                self.broker, owner_instance_id='distro-one', lease_duration_ns=60_000_000_000,
                phase_resources={phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
                                 for phase in ('chat', 'worker', 'reviewer')}))
        resolver = _Resolver({'model-route:worker': _Executor('resolved.worker', '', 18201, self._work),
                              'model-route:reviewer': _Executor('resolved.reviewer', '', 18202, _review)})
        self.fabric = OrchestratorFabric(
            state_root=state, source_root=ROOT, build_id='build-one', instance_id='instance-one',
            resource_broker=self.broker, harness=HarnessBootstrap(harness, ROOT, self.broker),
            operation_log=OperationDebugLog(Path(folder.name) / 'logs'), model_route_execution_resolver=resolver)
        self.workloads = []
        for name, role, dependencies in (('ra', 'reviewer', ['wa']), ('wa', 'worker', [])):
            self.fabric.create_capsule(
                capsule_id=f'workflow-{name}', parent_capsule_id='rocko', capsule_kind=role, origin='delegated',
                name=f'workflow-{name}', objective='Use only the exact route.', isolation_level='logical',
                project_ids=(), capability_ids=(), can_create_children=False, max_descendant_depth=0,
                command_id=f'create-workflow-{name}', model_route_ref=f'model-route:{role}')
            self.workloads.append({'workload_id': name, 'capsule_id': f'workflow-{name}', 'role': role,
                                   'routing_phase': f'operation.repository-analysis.{role}',
                                   'prompt': f'Perform bounded assignment {name}.', 'depends_on': dependencies,
                                   'max_output_tokens': 512})
        self.controller = OrchestrationWorkflowController(self.fabric)
        self.runtime = BoundedWorkflowRuntime(self.controller)
        self.authority = authorization.TaskExecutionAuthorization(self.runtime)
        self.capsule = self.fabric._chat_capsule('rocko')

    def _work(self, document):
        if document['assignment']['workload_id'] == 'wa' and self.check is not None:
            check, self.check = self.check, None
            check(document)
        return json.dumps({'worker': document['assignment']['workload_id'], 'ok': True})

    def grant(self, mode='full_auto', maximum=2):
        return self.authority.grant(USER, capsule_id='rocko', request_id=REQUEST, prompt=PROMPT,
                                    options={'mode': mode, 'max_effects': maximum})

    def run_with(self, check):
        """Record the user's message, then run a workflow from it; check runs inside worker wa's live lease."""
        stream = session_stream_id(self.capsule.session)
        self.fabric.event_store.append_command(
            command_id=REQUEST, command={'prompt': PROMPT}, stream_id=stream, stream_kind='session',
            session=self.capsule.session, operation_id=None, correlation_id=REQUEST,
            events=(HarnessEventSpec('chat.user.message', {'content': PROMPT}),))
        event = self.fabric.event_store.read_correlation(stream, REQUEST)[-1]
        origin = dict(kind='user_message', stream_id=stream, event_id=event.event_id, event_hash=event.event_hash,
                      capsule_id='rocko')
        self.controller.create(workflow_id='wave9-workflow', owner_capsule_id='rocko', workloads=self.workloads,
                               policy={'max_workers': 2}, command_id='requirements-create',
                               _continuation={'origin': origin})
        seen = []
        self.check = lambda document: (check(document), seen.append(True))
        result = self.controller.run(workflow_id='wave9-workflow', run_id='test-run')
        return result, seen

    def call(self, document, payload):
        operation_id = self.controller.read('wave9-workflow')['current_operation_id']
        snapshot = self.fabric._operation_authority(operation_id).snapshot()
        workload = next(w for w in snapshot.workloads if w.workload_id == document['assignment']['workload_id'])
        encoded = json.dumps(payload, sort_keys=True)
        return SimpleNamespace(
            operation_id=operation_id, workload_id=workload.workload_id, workload_attempt=workload.attempt,
            lease_id=workload.lease_id, fencing_token=workload.fencing_token, tool_id=MANAGE,
            invocation_id='grant-check-' + hashlib.sha256(encoded.encode()).hexdigest(),
            invocation_sha256=hashlib.sha256((operation_id + workload.workload_id + encoded).encode()).hexdigest(),
            arguments={'payload_json': encoded})

    def reserved(self):
        rows = self.authority._records(self.capsule, REQUEST)
        return sum(row.event_type == authorization._RESERVE for row in rows[1:])


RECOVER = {'action': 'recover_workflow', 'workflow_id': 'wf-recover-1'}


class Policy83Table(unittest.TestCase):
    def test_policy_83_adds_only_recover_workflow_and_82_stays_frozen(self):
        v82, v83 = authorization._ACTIONS_V82, authorization._ACTIONS_V83
        self.assertGreaterEqual(authorization._POLICY_VERSION, 83)  # Wave 15: 84 adds memory_save.
        self.assertNotIn('recover_workflow', v82[MANAGE])
        self.assertIn('recover_workflow', v83[MANAGE])
        self.assertEqual(set(v83), set(v82))
        self.assertEqual({tool: set(v83[tool] - v82[tool]) for tool in v83 if v83[tool] - v82[tool]},
                         {MANAGE: {'recover_workflow'}})
        self.assertEqual({tool for tool in v82 if v82[tool] - v83[tool]}, set())
        for tool, lifecycle in authorization._LIFECYCLE_ACTIONS.items():
            self.assertFalse(v83.get(tool, frozenset()) & lifecycle, tool)
        self.assertIs(authorization.policy_actions_for_version(82), v82)
        self.assertIs(authorization.policy_actions_for_version(83), v83)

    def test_policy_83_full_auto_text_is_80s(self):
        for maximum in (1, 4, 128):
            self.assertEqual(authorization._context_text(maximum, 83), authorization._context_text(maximum, 80))


@mock.patch.object(authorization, 'FULL_AUTO_SWITCHES_AT_START', frozenset())  # No stop switch: the default.
class RecoverWorkflowAuthorization(unittest.TestCase):
    def test_policy_83_full_auto_grant_runs_recover_workflow_and_counts_one_action(self):
        stack = _Stack(self)
        stack.grant()

        def check(document):
            approval = stack.authority.authorize(stack.call(document, RECOVER))
            self.assertIsNotNone(approval)
            self.assertIsNotNone(approval.task_grant)
            self.assertEqual(stack.reserved(), 1)
            self.assertIsNone(stack.authority.authorize(stack.call(document, {'action': 'archive_graph'})))
            self.assertEqual(stack.reserved(), 1)
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))

    def test_policy_82_grant_keeps_the_card_for_recover_workflow(self):
        stack = _Stack(self)
        with mock.patch.object(authorization, '_POLICY_VERSION', 82):
            stack.grant()
        self.assertEqual(stack.authority._records(stack.capsule, REQUEST)[0].payload['policy_version'], 82)

        def check(document):
            self.assertIsNone(stack.authority.authorize(stack.call(document, RECOVER)))
            self.assertEqual(stack.reserved(), 0)
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))

    def test_approval_guided_grant_keeps_the_card_for_recover_workflow(self):
        stack = _Stack(self)
        stack.grant(mode='approval_guided', maximum=0)

        def check(document):
            self.assertIsNone(stack.authority.authorize(stack.call(document, RECOVER)))
        result, seen = stack.run_with(check)
        self.assertEqual((result['status'], seen), ('accepted', [True]))


class HeldApprovalOverview(unittest.TestCase):
    def setUp(self):
        self.stack = _Stack(self)
        self.fabric = self.stack.fabric
        self.request_id = 'wave9-turn'
        self.turn_status = 'accepted'
        real = self.fabric.transcript

        def transcript(**kwargs):
            value = real(**kwargs)
            turn = {'request_id': self.request_id, 'first_sequence': 1, 'last_sequence': 1,
                    'submitted_at_ns': 1, 'status': self.turn_status}
            return {**value, 'turns': [turn]}
        patcher = mock.patch.object(self.fabric, 'transcript', transcript)
        patcher.start()
        self.addCleanup(patcher.stop)

    def overview(self):
        return self.fabric.conversation_control_overview(capsule_id='rocko')

    def held(self, invocation_id='inv-held-wave9', key=None):
        key = key or ('rocko', self.request_id)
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

    def assert_not_held(self, value):
        self.assertNotIn('held_approval', value['conversation'])
        self.assertNotIn('held_approval_invocation_id', value['conversation']['last_turn'])

    def test_nothing_held_keeps_the_schema_unchanged(self):
        for status in ('accepted', 'unresolved', 'waiting_approval'):
            self.turn_status = status
            value = self.overview()
            self.assert_not_held(value)
            self.assertEqual(set(value['conversation']['last_turn']),
                             {'request_id', 'first_sequence', 'last_sequence', 'submitted_at_ns', 'status'})
            self.assertIn('cancel', value['available_chat_controls'])

    def test_a_held_call_is_shown_with_opaque_ids_and_the_durable_status(self):
        self.held()
        for status in ('accepted', 'unresolved'):
            self.turn_status = status
            value = self.overview()
            conversation = value['conversation']
            self.assertEqual(conversation['held_approval'],
                             {'request_id': self.request_id, 'invocation_id': 'inv-held-wave9'})
            self.assertEqual(conversation['last_turn']['held_approval_invocation_id'], 'inv-held-wave9')
            self.assertEqual(conversation['last_turn']['status'], status)
            self.assertIn('cancel', value['available_chat_controls'])
            self.assertIs(value['content_included'], False)

    def test_a_stopping_turn_hides_its_held_call(self):
        self.held()
        stop = threading.Event()
        stop.set()
        key = ('rocko', self.request_id)
        with self.fabric._active_chat_lock:
            self.fabric._active_chat_cancellations[key] = stop
        try:
            self.assert_not_held(self.overview())
        finally:
            with self.fabric._active_chat_lock:
                self.fabric._active_chat_cancellations.pop(key, None)
        working = threading.Event()
        with self.fabric._active_chat_lock:
            self.fabric._active_chat_cancellations[key] = working
        try:
            self.assertEqual(self.overview()['conversation']['held_approval']['invocation_id'], 'inv-held-wave9')
        finally:
            with self.fabric._active_chat_lock:
                self.fabric._active_chat_cancellations.pop(key, None)

    def test_a_finished_turn_ignores_a_stale_held_entry(self):
        self.held()
        self.turn_status = 'completed'
        value = self.overview()
        self.assert_not_held(value)
        self.assertNotIn('cancel', value['available_chat_controls'])


class RecoverWorkflowSubtreeAuthority(unittest.TestCase):
    """recover_workflow binds a sub-orchestrator to its own subtree exactly as run_workflow and control_workflow
    do: a read_content grant on another branch is visibility only, never management authority there."""

    ACTIONS = ('run_workflow', 'control_workflow', 'recover_workflow')

    def setUp(self):
        self.stack = _Stack(self)
        self.fabric = self.stack.fabric
        for capsule_id, parent, depth in (('sub-a', 'rocko', 2), ('sub-b', 'rocko', 1), ('sub-a-child', 'sub-a', 1)):
            self._capsule(capsule_id, parent, 'sub_orchestrator', depth, capabilities=('orchestrators.manage',))
        self.workflows = {owner: self._workflow(owner) for owner in ('rocko', 'sub-a', 'sub-b', 'sub-a-child')}

    def _capsule(self, capsule_id, parent, kind, depth=0, capabilities=(), route=None):
        self.fabric.create_capsule(
            capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='delegated',
            name=capsule_id, objective='Own one bounded branch.', isolation_level='logical', project_ids=(),
            capability_ids=capabilities, can_create_children=depth > 0, max_descendant_depth=depth,
            command_id=f'create-{capsule_id}', model_route_ref=route)

    def _workflow(self, owner):
        workloads = self.stack.workloads
        if owner != 'rocko':
            workloads = []
            for name, role, dependencies in (('ra', 'reviewer', ['wa']), ('wa', 'worker', [])):
                capsule_id = f'{owner}-{name}'
                self._capsule(capsule_id, owner, role, route=f'model-route:{role}')
                workloads.append({'workload_id': name, 'capsule_id': capsule_id, 'role': role,
                                  'routing_phase': f'operation.repository-analysis.{role}',
                                  'prompt': f'Perform bounded assignment {name}.', 'depends_on': dependencies,
                                  'max_output_tokens': 512})
        workflow_id = f'wf-{owner}'
        self.stack.controller.create(workflow_id=workflow_id, owner_capsule_id=owner, workloads=workloads,
                                     policy={'max_workers': 2}, command_id=f'create-wf-{owner}')
        return workflow_id

    def require(self, caller, owner, action='recover_workflow'):
        self.fabric.require_orchestrator_management_authority(
            principal_id=f'capsule/{caller}', action=action, payload={'workflow_id': self.workflows[owner]})

    def test_a_read_grant_outside_the_subtree_does_not_allow_recover(self):
        for owner in ('rocko', 'sub-a'):
            self.fabric.grant_visibility(
                grant_id=f'sub-b-reads-{owner}', subject_capsule_id=owner, grantee_kind='capsule',
                grantee_id='sub-b', scope_kind='capsule', scope_id=owner, permissions=('read_content',),
                expires_at_ns=None, command_id=f'grant-sub-b-reads-{owner}')
            self.fabric.require_capsule_permission(principal_id='capsule/sub-b', capsule_id=owner,
                                                   permission='read_content')
            for action in self.ACTIONS:
                with self.subTest(owner=owner, action=action):
                    with self.assertRaisesRegex(PermissionError, 'outside the caller subtree'):
                        self.require('sub-b', owner, action)

    def test_a_sub_orchestrator_may_recover_inside_its_own_subtree(self):
        for owner in ('sub-a', 'sub-a-child'):
            for action in self.ACTIONS:
                with self.subTest(owner=owner, action=action):
                    self.assertIsNone(self.require('sub-a', owner, action))

    def test_the_master_may_recover_any_workflow(self):
        for owner in ('rocko', 'sub-a', 'sub-b', 'sub-a-child'):
            with self.subTest(owner=owner):
                self.assertIsNone(self.require('rocko', owner))


if __name__ == '__main__':
    unittest.main()
