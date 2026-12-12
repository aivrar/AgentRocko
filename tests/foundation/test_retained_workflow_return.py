"""A parent reuses its waiting team for delayed work with one durable return."""

import time

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_delivery_origin import resolve_workflow_continuation
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _stop, _clear
from .test_workflow_completion_delivery import _create, _done, _execution_context


def test_parent_reuses_waiting_team_after_restart_without_resetting_budget(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    restarted = None
    _create(scenario, runtime)
    original_execute = scenario.bootstrap_worker.execute
    capsule_ids = [item.capsule_id for item in scenario.fabric.agent_graph.snapshot().capsules]
    followup = 'retained-followup'
    recorded = {}

    def parent_execute(request, **kwargs):
        if not recorded:
            assert runtime.completion_owner_released(scenario.workflow_id)
            continuation = resolve_workflow_continuation(runtime, _execution_context(scenario, request),
                owner_capsule_id='rocko', command_id='retained-followup-create')
            first = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
            for work in scenario.workloads:
                scenario.fabric.transition_capsule(capsule_id=work['capsule_id'], status='waiting',
                    checkpoint_id=None, command_id='retain-' + work['capsule_id'])
            _create(scenario, runtime, name=followup, **continuation)
            saved = scenario.controller._journal(followup).snapshot()['config']
            assert saved['completion_delivery']['root_id'] == first['completion_delivery']['root_id']
            # A completed round has spent its own execution window. Parent
            # follow-up retains the original task root, not that finished
            # workflow's now-irrelevant per-round deadline.
            deadline = runtime.nested.deadline(first, for_delivery=True)
            assert runtime.nested.deadline(saved) == deadline
            start = time.time_ns() // 1_000_000 + 5_000
            response = runtime.submit(followup, 'followup-run', not_before_at_ms=start)
            assert response['runtime']['dispatch_status'] == 'scheduled'
            recorded.update(start=start, deadline=deadline)
        return original_execute(request, **kwargs)

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', parent_execute)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'first-run')
        returned = _done(runtime, scenario.workflow_id)
        assert returned['state'] == 'delivered', returned
        assert len(scenario.bootstrap_worker.requests) == 1
        assert not scenario.controller._journal(followup).snapshot()['rounds']
        assert not runtime._eligible(followup)
        _stop(runtime)
        _clear(scenario.broker)
        restarted = BoundedWorkflowRuntime(scenario.controller, max_active=1)
        restarted.start()
        returned = _done(restarted, followup)
        assert returned['state'] == 'delivered', returned
        completed = restarted.completion(followup)
        assert completed['status'] == 'accepted'
        restarted.submit(followup, 'followup-run', not_before_at_ms=recorded['start'])
        assert restarted.delivery.deliver_one(followup)['state'] == 'delivered'
        assert len(scenario.bootstrap_worker.requests) == 2
        assert scenario.counts() == {'wa': 2, 'wb': 2, 'ra': 2, 'rb': 2}
        config = scenario.controller._journal(followup).snapshot()['config']
        root_state = restarted.delivery.journal.root(config['completion_delivery']['root_id'])
        assert restarted.nested.deadline(config, for_delivery=True) == root_state['expires_at_ns']
        assert recorded['deadline'] <= root_state['expires_at_ns']
        assert root_state['extensions'] >= 1
        assert not scenario.controller.read(followup)['task_list']
        assert capsule_ids == [item.capsule_id for item in scenario.fabric.agent_graph.snapshot().capsules]
        _stop(restarted)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
        if restarted is not None:
            restarted.stop(timeout_seconds=10)
