"""Real workflow/delivery authorities with deterministic, local provider adapters."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import threading
import traceback

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable, session_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, catch_all_of
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.product_operation_contracts import DurableGraphProjectionSource
from agent_rocko.workflow_delivery_journal import WorkflowContinuationLimits
from .test_orchestrator_fabric import _Executor, _ModelRouteResolver, _route_execution_fabric
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _until, _stop, _clear, _requested
from .test_orchestration_workflow_services import _registry, _invoke, _ok


class _NestedScenario:
    def __init__(self, tmp_path, *, child_gate=None, turn_limit=8, duplicate=False, child_failure=False, child_deadline_seconds=None, memory=False, parent_review_id="parent-review", parent_route=None):
        self.memory = memory
        self.parent_review_id = parent_review_id
        self.worker = _Executor('resolved.worker', 'nested-worker', '', 18201)
        self.reviewer = _Executor('resolved.reviewer', 'nested-reviewer', '', 18202)
        resolver = _ModelRouteResolver({'model-route:worker': self.worker,
                                        'model-route:reviewer': self.reviewer})
        self.moved_ids = []
        if parent_route is not None:  # A connected route at another provider, for the pool to move the parent to.
            self.moved = _Executor('resolved.moved', 'nested-moved', '', 18201)  # _result answers from this port
            self.moved.execute = lambda request, **kwargs: (self.moved_ids.append(request.request_id),
                                                            self._worker(request, **kwargs))[1]
            resolver.executors[parent_route] = self.moved
            for executor in (self.worker, self.moved):  # Host tools only: what workflow recovery needs to move work.
                executor.native_tool_owner, executor.host_only_exchange, executor.context_tokens = False, True, 32768
            resolver.configured_model_routes = lambda: [{'route_ref': ref, 'provider_id': executor.route.provider_id,
                'model': executor.route.model, 'privacy': executor.route.privacy, 'context_tokens': 32768,
                'supported_roles': ['worker', 'reviewer']} for ref, executor in resolver.executors.items()]
            resolver.route_statuses = lambda: [{'route_ref': ref, 'published': True, 'available_capacity': 2,
                                                'active_health': None} for ref in resolver.executors]
        self.fabric, self.broker, self.main, _ = _route_execution_fabric(tmp_path, resolver)
        self.controller = OrchestrationWorkflowController(self.fabric)
        self.runtime = BoundedWorkflowRuntime(self.controller, max_active=1,
            continuation_limits=WorkflowContinuationLimits(max_automatic_turns=turn_limit))
        self.calls = Counter()
        self.inputs = []
        self.child_started = threading.Event()
        self.child_gate = child_gate
        self.duplicate = duplicate
        self.child_failure = child_failure
        self.child_deadline_seconds = child_deadline_seconds
        self.duplicate_error = None
        self.registry = _registry(self, self.runtime)
        self._capsule('nested-parent', 'sub_orchestrator', 'rocko', children=True)
        self._capsule('parent-reviewer', 'reviewer', 'rocko')
        self.workloads = [self._spec('parent', 'nested-parent', 'worker'),
                          self._spec(parent_review_id, 'parent-reviewer', 'reviewer', ['parent'])]
        self.controller.create(workflow_id='parent-workflow', owner_capsule_id='rocko',
            workloads=self.workloads, policy={'max_workers': 2, **({'failure_recovery': {'retry_once': False,
                'fallback_capsules': {}, 'minimum_context_tokens': 16384, 'privacy': 'local_only'}}
                if parent_route else {})}, command_id='parent-create',
            _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'nested-user-task'}})
        self.worker.execute = self._worker if parent_route is None else self._parent_fails_here
        self.reviewer.execute = self._reviewer

    @staticmethod
    def _spec(name, capsule, role, dependencies=None):
        return {'workload_id': name, 'capsule_id': capsule, 'role': role,
                'routing_phase': 'operation.repository-analysis.' + role,
                'prompt': 'Return exact nested acceptance marker NESTED-42.' if name == 'parent' else name,
                'depends_on': dependencies or [], 'max_output_tokens': 512}

    def _capsule(self, name, kind, parent, *, children=False):
        self.fabric.create_capsule(capsule_id=name, parent_capsule_id=parent, capsule_kind=kind,
            origin='delegated', name=name, objective='Bounded deterministic nested test',
            isolation_level='logical', project_ids=(),
            capability_ids=(('orchestrators.manage', 'orchestrators.read') if children else ()) + (('history.read',) if self.memory else ()),
            can_create_children=children, max_descendant_depth=2 if children else 0,
            command_id='create-' + name, model_route_ref='model-route:' + ('reviewer' if kind == 'reviewer' else 'worker'))

    def _context(self, action):
        operation_id = self.controller.read('parent-workflow')['current_operation_id']
        state = next(w for w in self.fabric._operation_authority(operation_id).snapshot().workloads
                     if w.workload_id == 'parent')
        return ApplicationServiceContext(request_id='nested-' + action,
            principal=ApplicationPrincipal.internal('capsule/nested-parent', ('orchestrators:manage', 'orchestrators:read')),
            operation_id=operation_id, mediated_workload_id=state.workload_id,
            mediated_lease_id=state.lease_id, mediated_fencing_token=state.fencing_token,
            coordination_action=action)

    def _launch(self):
        self._capsule('nested-worker', 'worker', 'nested-parent')
        self._capsule('nested-reviewer', 'reviewer', 'nested-parent')
        child_work = [self._spec('child', 'nested-worker', 'worker'),
                      self._spec('child-review', 'nested-reviewer', 'reviewer', ['child'])]
        payload = {'action': 'create_workflow', 'workflow_id': 'child-workflow',
                   'owner_capsule_id': 'nested-parent', 'workloads': child_work,
                   'policy': {'max_workers': 2}, 'command_id': 'child-create'}
        if self.child_deadline_seconds is not None:
            payload['policy']['deadline_seconds'] = self.child_deadline_seconds
        _ok(_invoke(self.registry, 'orchestrators.manage', payload, self._context('create_workflow')))
        if self.duplicate:
            changed = {**payload, 'workflow_id': 'forbidden-second-child', 'command_id': 'second-child-create'}
            self.duplicate_error = _invoke(self.registry, 'orchestrators.manage', changed,
                                          self._context('create_workflow')).error_code
        _ok(_invoke(self.registry, 'orchestrators.manage',
            {'action': 'run_workflow', 'workflow_id': 'child-workflow', 'run_id': 'child-run'},
            self._context('run_workflow')))

    def _result(self, request, content, kwargs, *, reviewer=False):
        provider = (self.reviewer if reviewer else self.moved if request.request_id in self.moved_ids
                    else self.worker)
        return _Executor(provider.route.provider_id, provider.route.model, content,
                         18202 if reviewer else 18201).execute(request, **kwargs)

    def _parent_fails_here(self, request, **kwargs):
        """The parent's own route can't take its tools; the child and any continuation sent here still run."""
        from agent_rocko.model_provider import ModelProviderError
        if (_payload(request)['assignment']['workload_id'] == 'parent'
                and not request.request_id.startswith('workflow-completion-')):
            raise ModelProviderError('unsupported_tool_calls', 'test failure')
        return self._worker(request, **kwargs)

    def _worker(self, request, **kwargs):
        document = _payload(request)
        name = document['assignment']['workload_id']
        self.inputs.append(request)
        if request.request_id.startswith('workflow-completion-'):
            self.calls['continuation'] += 1
            assert self.runtime.completion('child-workflow')['status'] == 'accepted'
            assert self.runtime.workflow_owner_released('parent-workflow')
            assert self.controller.read('parent-workflow')['outputs'] == {}
            return self._result(request, 'NESTED-42', kwargs)
        self.calls[name] += 1
        if name == 'parent':
            self._launch()
            return self._result(request, 'Child launched; this is not a finished task.', kwargs)
        self.child_started.set()
        if self.child_failure:
            raise RuntimeError('deterministic child failure')
        if self.child_gate is not None:
            assert self.child_gate.wait(20), 'child gate timed out'
        return self._result(request, 'NESTED-42', kwargs)

    def _reviewer(self, request, **kwargs):
        document = _payload(request)
        name = document['assignment']['workload_id']
        self.calls[name] += 1
        if name == self.parent_review_id:
            assert self.calls['continuation'] == 1
            assert document['dependencies'][0]['output'] == 'NESTED-42'
        result = {'schema_version': 2, 'plan_sha256': document['plan_sha256'],
                  'verdict': 'approved', 'summary': 'Exact result checked.',
                  'evidence_sha256': [d['artifact_sha256'] for d in document['dependencies']],
                  'blocking_findings': [], 'suggested_tasks': []}
        return self._result(request, json.dumps(result), kwargs, reviewer=True)

    def start(self):
        self.runtime.start()
        self.runtime.submit('parent-workflow', 'parent-run')

    def done(self):
        return _until(lambda: (row if (row := self.runtime.delivery.journal.delivery('parent-workflow'))
                               and row['state'] in {'delivered', 'failed', 'blocked', 'cancelled', 'indeterminate'} else None),
                      timeout=20)


def test_single_slot_nested_team_waits_for_real_return_and_survives_restart(tmp_path):
    scenario = _NestedScenario(tmp_path, duplicate=True)
    try:
        scenario.start()
        delivered = scenario.done()
        assert delivered['state'] == 'delivered', (delivered, scenario.controller.read('parent-workflow'))
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted', scenario.controller.read('parent-workflow')
        assert scenario.calls == Counter(parent=1, child=1, **{'child-review': 1, 'continuation': 1, 'parent-review': 1})
        public = scenario.controller.read('parent-workflow')
        assert public['status'] == 'accepted' and public['task_list'] is None
        assert public['outputs']['parent']['nested_return']['child_completion']
        continuation = next(r for r in scenario.inputs if r.request_id.startswith('workflow-completion-'))
        original = scenario.inputs[0]
        assert original.messages[-1] == continuation.messages[-2]
        assert all('NESTED-42' not in m.content for m in continuation.messages if m.role == 'system')
        capsule = scenario.fabric._chat_capsule('nested-parent')
        events = scenario.fabric.event_store.read_correlation(session_stream_id(capsule.session), continuation.request_id)
        routing, = [e for e in events if e.event_type == 'model.execution.routing-bound']
        assert routing.payload['routing_receipt']['phase'] == 'operation.repository-analysis.worker'
        assert scenario.duplicate_error is not None
        assert scenario.controller._journal('forbidden-second-child')._read() is None
        _stop(scenario.runtime)
        _clear(scenario.broker)
        before = scenario.calls.copy()
        scenario.runtime.start()
        assert scenario.runtime.delivery.deliver_one('parent-workflow') == delivered
        assert scenario.controller.run(workflow_id='parent-workflow', run_id='read-terminal')['status'] == 'accepted'
        assert scenario.calls == before
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_a_parent_moved_by_recovery_continues_on_its_new_route_after_its_child(tmp_path):
    scenario = _NestedScenario(tmp_path, parent_route='model-route:moved')
    try:
        scenario.start()
        delivered = scenario.done()
        assert delivered['state'] == 'delivered', (delivered, scenario.controller.read('parent-workflow'))
        public = scenario.controller.read('parent-workflow')
        assert public['status'] == 'accepted', public['reason']
        decision, = public['rounds'][1]['recovery']['decisions']
        assert decision['to_route_ref'] == 'model-route:moved'
        continuation = next(r for r in scenario.inputs if r.request_id.startswith('workflow-completion-'))
        assert scenario.inputs[0].request_id in scenario.moved_ids  # The moved parent started the child there,
        assert continuation.request_id in scenario.moved_ids  # and continued there, not on the route that failed.
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_completed_child_returns_within_unchanged_parent_budget_after_child_deadline(tmp_path, monkeypatch):
    scenario = _NestedScenario(tmp_path, child_deadline_seconds=30)
    original_notice = scenario.runtime.completion_notice
    advanced = []
    def notice(workflow_id):
        value = original_notice(workflow_id)
        if workflow_id == 'child-workflow' and value is not None and not advanced:
            child = scenario.controller._journal(workflow_id).snapshot()['config']
            parent = scenario.controller._journal('parent-workflow').snapshot()['config']
            child_deadline = scenario.runtime.nested.deadline(child)
            parent_deadline = scenario.runtime.nested.deadline(parent)
            assert child_deadline < parent_deadline
            assert scenario.runtime.nested.deadline(child, for_delivery=True) == parent_deadline
            advanced.append(child_deadline)
            scenario.runtime.nested.clock = lambda: child_deadline + 1
        return value
    monkeypatch.setattr(scenario.runtime, 'completion_notice', notice)
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        assert advanced and scenario.calls['continuation'] == 1
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
        assert scenario.calls['parent'] == scenario.calls['child'] == 1
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_live_outer_review_supersedes_previous_child_wait_observation(tmp_path):
    scenario = _NestedScenario(tmp_path)
    reviewing, release = threading.Event(), threading.Event()
    original = scenario.reviewer.execute

    def held_review(request, **kwargs):
        if _payload(request)['assignment']['workload_id'] == 'parent-review':
            reviewing.set()
            assert release.wait(20), 'outer review gate timed out'
        return original(request, **kwargs)

    scenario.reviewer.execute = held_review
    try:
        scenario.start()
        assert reviewing.wait(20), scenario.controller.read('parent-workflow')
        public = scenario.controller.read('parent-workflow')
        assert scenario.controller._observed[public['current_operation_id']] == 'waiting_children'
        assert public['status'] == 'reviewing'
        assert public['resource_status'] == 'active'
        assert set(public['outputs']) == {'parent'}
        # A reconstructed reader reports the same current phase without the
        # old in-memory supervisor observation or any dispatch side effects.
        fresh = OrchestrationWorkflowController(scenario.fabric)
        assert fresh.read('parent-workflow')['status'] == 'reviewing'
        assert scenario.calls['parent'] == scenario.calls['continuation'] == 1
        release.set()
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
    finally:
        release.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


def _pause_after_launch(scenario, gate):
    scenario.start()
    assert scenario.child_started.wait(10), scenario.controller.read('parent-workflow')
    scenario.runtime.control('parent-workflow', 'pause', 'parent-pause')
    gate.set()
    _until(lambda: (row if (row := scenario.runtime.delivery.journal.delivery('child-workflow'))
                   and row['state'] == 'waiting_parent' else None))


def test_pause_preserves_exact_pending_task_and_resume_returns_once(tmp_path):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    try:
        _pause_after_launch(scenario, gate)
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'paused' and parent['outputs'] == {}
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0
        _stop(scenario.runtime)
        _clear(scenario.broker)
        scenario.runtime.start()
        assert scenario.runtime.delivery.deliver_one('child-workflow')['state'] == 'waiting_parent'
        scenario.runtime.control('parent-workflow', 'resume', 'parent-resume')
        assert scenario.done()['state'] == 'delivered'
        assert scenario.calls['parent'] == scenario.calls['continuation'] == 1
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_cancel_while_child_runs_prevents_parent_continuation_and_cleans_descendants(tmp_path):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    try:
        scenario.start()
        assert scenario.child_started.wait(10)
        scenario.runtime.control('parent-workflow', 'cancel', 'cancel-tree')
        gate.set()
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'cancelled'
        assert scenario.controller.read('child-workflow')['status'] == 'cancelled'
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0
        assert scenario.controller.read('parent-workflow')['outputs'] == {}
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize("parent_review_id", ["a-review", "z-review"])
def test_child_failure_is_terminal_evidence_not_a_successful_parent_output(tmp_path, monkeypatch, parent_review_id):
    scenario = _NestedScenario(tmp_path, child_failure=True, parent_review_id=parent_review_id)
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'blocked'
        assert scenario.controller.read('child-workflow')['status'] == 'blocked'
        assert scenario.controller.read('parent-workflow')['reason'] == 'workload_nested_failed:parent:nested_delivery_blocked'
        assert scenario.controller.read('parent-workflow')['outputs'] == {}
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0
        operation_id = scenario.controller.read('parent-workflow')['current_operation_id']
        private = scenario.fabric.operation_with_output_pages(operation_id, principal_id='user')
        assert 'child_workflow_reads' not in private
        scenario.fabric.grant_visibility(grant_id='share-child-result',subject_capsule_id='nested-parent',
            grantee_kind='user',grantee_id='user',scope_kind='capsule',scope_id='nested-parent',
            permissions=('read_content',),expires_at_ns=None,command_id='share-child-result')
        read = scenario.fabric.operation_with_output_pages(operation_id, principal_id='user')
        assert read['child_workflow_reads'] == [{'workload_id':'parent',
            'capability_id':'orchestrators.read',
            'request':{'action':'workflow','workflow_id':'child-workflow'}}]
        assert read['outputs'] == {}
        calls = scenario.calls.copy()
        original = scenario.fabric.capsule_permission_allowed
        with monkeypatch.context() as denied:
            denied.setattr(scenario.fabric, 'capsule_permission_allowed',
                lambda **kw: False if kw['capsule_id']=='nested-parent' else original(**kw))
            private = scenario.fabric.operation_with_output_pages(operation_id, principal_id='user')
            assert 'child_workflow_reads' not in private
        snapshot = scenario.fabric._operation_authority(operation_id).snapshot()
        assert scenario.runtime.nested.child_reads(operation_id,snapshot,
            principal_id='user',byte_limit=0) == []
        child = scenario.runtime.nested.child_for(operation_id,'parent')
        changed = json.loads(json.dumps(child))
        changed['completion_delivery']['parent']['attempt'] += 1
        with monkeypatch.context() as stale:
            stale.setattr(scenario.runtime.nested,'child_for',lambda *_, **__: changed)
            with pytest.raises(ValueError):
                scenario.fabric.operation_with_output_pages(operation_id,principal_id='user')
        assert scenario.calls == calls
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_nested_continuation_and_main_share_the_original_turn_budget(tmp_path):
    scenario = _NestedScenario(tmp_path, turn_limit=1)
    try:
        scenario.start()
        # Source309c: the nested return used the one automatic turn, but the child and the parent were accepted,
        # and each adds two turns. So the main result is delivered, from the same shared count.
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
        assert len(scenario.main.requests) == 1
        root = scenario.runtime.delivery.journal.validate_workflow(
            scenario.controller._journal('child-workflow').snapshot()['config'])
        assert len(root['workflows']) == 2 and len(root['turns']) == 2
        assert root['limits']['max_automatic_turns'] == 5
        assert scenario.calls['continuation'] == 1
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize('paused', [False, True])
def test_original_parent_deadline_wakes_wait_and_blocks_late_child_return(tmp_path, paused):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    failures = []
    original_failure = scenario.runtime._failure

    def capture_failure(workflow_id, error, **kwargs):
        failures.append((workflow_id, ''.join(traceback.format_exception(error))))
        original_failure(workflow_id, error, **kwargs)

    scenario.runtime._failure = capture_failure
    try:
        if paused:
            _pause_after_launch(scenario, gate)
        else:
            scenario.start()
            assert scenario.child_started.wait(10)
        parent = scenario.controller._journal('parent-workflow').snapshot()
        child = scenario.controller._journal('child-workflow').snapshot()
        now = scenario.runtime.nested.clock()
        scenario.runtime.nested.clock = lambda: now
        # Source307b: each catch-all as it stands (its round's growth, and its pause so far); the earlier one counts.
        deadline = min(catch_all_of(parent, now_ns=now)['ends_at_ns'], catch_all_of(child, now_ns=now)['ends_at_ns'])
        assert scenario.runtime.nested.deadline(child['config']) == deadline
        assert child['rounds'][0]['created_at_ns'] > parent['rounds'][0]['created_at_ns']
        signal = scenario.runtime.nested.cancellation(child['config'], None)
        assert not signal.is_set()
        scenario.runtime.nested.clock = lambda: deadline + 1
        if paused:
            # Source307b: paused time doesn't spend the parent's limit (its end moves with the nested clock while
            # paused); the child isn't paused and still stops at its own.
            parent_end = lambda at: catch_all_of(parent, now_ns=at)['ends_at_ns']  # noqa: E731
            assert parent_end(deadline + 1) > parent_end(now)
            assert scenario.runtime.nested.deadline(parent['config']) == parent_end(deadline + 1)
            assert signal.is_set() is (catch_all_of(child, now_ns=now)['ends_at_ns'] == deadline)
            assert scenario.controller.read('parent-workflow')['status'] == 'paused'
            return
        assert signal.is_set() and signal.reason == 'workflow_deadline'
        assert scenario.runtime._eligible('parent-workflow')
        gate.set()
        _until(lambda: scenario.controller.read('parent-workflow')['status'] == 'blocked', timeout=20)
        _until(lambda: scenario.controller.read('parent-workflow')['resource_status'] == 'clear')
        assert scenario.controller.read('parent-workflow')['reason'] == 'workflow_deadline'
        assert scenario.calls['parent'] == 1
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0
        assert scenario.controller.read('parent-workflow')['outputs'] == {}
        assert scenario.controller.read('child-workflow')['status'] in {'blocked', 'cancelled'}
        assert scenario.calls['child-review'] == 0
    finally:
        gate.set()
        stopped = scenario.runtime.stop(timeout_seconds=10)
        assert stopped['clean'] and stopped['thread_count'] == 0, json.dumps(failures)
        _clear(scenario.broker)


def test_child_owner_release_does_not_invalidate_terminal_resource_projection(tmp_path):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    lease = None
    prior = []
    try:
        _pause_after_launch(scenario, gate)
        lease = scenario.controller._journal('child-workflow').execution_lease()
        original_run = scenario.controller.run

        def release_after_projection(**kwargs):
            result = original_run(**kwargs)
            if kwargs['workflow_id'] == 'parent-workflow':
                prior.append((result['status'], result['resource_status']))
                lease.close()
            return result

        scenario.controller.run = release_after_projection
        config = scenario.controller._journal('parent-workflow').snapshot()['config']
        deadline = scenario.runtime.nested.deadline(config)
        # Source307b: a paused parent's pause would move this deadline; hold it so the owner-release check runs.
        scenario.runtime.nested.deadline = lambda config, for_delivery=False: deadline
        scenario.runtime.nested.clock = lambda: deadline + 1
        completion = _until(lambda: scenario.runtime.completion('parent-workflow'), timeout=20)
        assert prior == [('blocked', 'clear')]
        assert scenario.controller.read('parent-workflow')['status'] == 'blocked'
        assert scenario.runtime.snapshot()['failures'] == []
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0

        def owner_probe():
            try:
                return scenario.controller._journal('child-workflow').execution_lease()
            except HarnessExecutionLeaseUnavailable:
                return None

        with _until(owner_probe):
            with ThreadPoolExecutor(max_workers=4) as readers:
                results = list(readers.map(lambda _index: scenario.runtime.completion('parent-workflow'), range(8)))
            assert results == [completion] * 8
            assert scenario.controller.read('parent-workflow')['resource_status'] == 'clear'
    finally:
        if lease is not None:
            lease.close()
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_expired_root_cannot_start_an_unstarted_paused_parent(tmp_path):
    scenario = _NestedScenario(tmp_path)
    _requested(scenario, 'parent-workflow', 'parent-run')
    scenario.controller.control(workflow_id='parent-workflow', action='pause', command_id='pause-before-start')
    config = scenario.controller._journal('parent-workflow').snapshot()['config']
    deadline = scenario.runtime.nested.deadline(config)
    scenario.runtime.nested.clock = lambda: deadline + 1
    try:
        scenario.runtime.start()
        _until(lambda: scenario.runtime.completion('parent-workflow'), timeout=20)
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'blocked' and parent['reason'] == 'workflow_deadline'
        assert parent['rounds'] == [] and parent['outputs'] == {}
        assert scenario.calls == {} and scenario.main.requests == []
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize('field,value', [('prompt', 'forged instruction'),
                                       ('original_request_sha256', '0' * 64),
                                       ('routing_phase', 'operation.repository-repair.worker'),
                                       ('max_output_tokens', 513)])
def test_substituted_nested_task_input_is_rejected_before_model_admission(tmp_path, field, value):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    try:
        _pause_after_launch(scenario, gate)
        # Keep dispatchers stopped while reviewing exact host-only continuation input.
        _stop(scenario.runtime)
        scenario.controller.control(workflow_id='parent-workflow', action='resume', command_id='resume-without-dispatch')
        config = scenario.controller._journal('child-workflow').snapshot()['config']
        task, system = scenario.runtime.nested.task_input(config)
        notice = scenario.runtime.completion_notice('child-workflow')
        with pytest.raises(ValueError, match='differs from its saved parent'):
            scenario.fabric.notify(capsule_id='nested-parent', notice=notice,
                validate_notice=lambda *_args: None, task_continuation=replace(task, **{field: value}),
                task_system_context=system)
        assert scenario.calls['continuation'] == 0
        capsule = scenario.fabric._chat_capsule('nested-parent')
        assert scenario.fabric.event_store.read_correlation(session_stream_id(capsule.session), notice.request_id) == ()
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_missing_saved_prompt_blocks_delivery_without_replaying_launch(tmp_path):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    try:
        _pause_after_launch(scenario, gate)
        config = scenario.controller._journal('child-workflow').snapshot()['config']
        _parent, _workflow, _state, _spec, wait, *_rest = scenario.runtime.nested._wait(config)
        reference = wait.payload['original_prompt']
        path = scenario.fabric.artifact_store.root / reference['relative_path']
        path.unlink()
        scenario.runtime.control('parent-workflow', 'resume', 'resume-corrupt-wait')
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'blocked'
        assert scenario.calls['parent'] == 1 and scenario.calls['continuation'] == 0
        assert scenario.controller.read('parent-workflow')['outputs'] == {}
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize('changes', [
    {'prompt': 'changed saved instruction'}, {'suspension_evidence_sha256': '2' * 64},
    {'original_request_sha256': '3' * 64}, {'routing_phase': 'operation.repository-repair.worker'},
    {'max_output_tokens': 513},
])
def test_notification_replay_fingerprints_every_task_continuation_field(tmp_path, changes):
    from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
    from agent_rocko.workflow_completion_notice import WorkflowTaskContinuation
    from .test_model_harness_runtime import _runtime
    from .test_workflow_notification_runtime import NotificationHost

    runtime, worker, _ = _runtime(tmp_path, ['finished original task'])
    runtime.context_projector = lambda _events: pytest.fail('nested continuation must not project chat history')
    host = NotificationHost(runtime, worker)
    task = WorkflowTaskContinuation('a' * 64, 'b' * 64, 'Exact original USER instruction',
                                    'operation.repository-analysis.worker', 512)
    result = host.call(task_continuation=task)
    assert result.status == 'completed'
    before = host.history()
    with pytest.raises(ModelHarnessRuntimeError, match='conflicts with its durable notice'):
        host.call(task_continuation=replace(task, **changes))
    assert host.history() == before and len(host.dispatches) == 1
    assert host.call(task_continuation=task).replayed
    assert len(host.dispatches) == 1


def test_parent_has_no_output_review_or_lease_while_child_is_running(tmp_path):
    gate = threading.Event()
    scenario = _NestedScenario(tmp_path, child_gate=gate)
    try:
        scenario.start()
        assert scenario.child_started.wait(10), scenario.controller.read('parent-workflow')
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'waiting_children' and parent['outputs'] == {}
        assert scenario.calls['parent-review'] == scenario.calls['continuation'] == 0
        operation = scenario.fabric._operation_authority(parent['current_operation_id']).snapshot()
        worker = next(w for w in operation.workloads if w.workload_id == 'parent')
        assert worker.state == 'waiting_children'
        assert scenario.broker.lease_view(worker.lease_id).status == 'released'
        assert scenario.runtime.workflow_owner_released('parent-workflow')
        assert scenario.runtime.snapshot()['active_workflows'] == ['child-workflow']
        projection = DurableGraphProjectionSource(scenario.fabric._operation_authority(parent['current_operation_id']))
        assert next(job.state for job in projection.snapshot().jobs if job.job_id == 'parent') == 'waiting_children'
        scheduling = projection.scheduler_waiting_snapshot(observed_at_ns=operation.updated_at_ns)
        assert scheduling.ready_but_unadmitted_count == 0 and scheduling.dependency_waiting_count == 2
        gate.set()
        assert scenario.done()['state'] == 'delivered'
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)
