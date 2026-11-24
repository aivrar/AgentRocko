"""Long cold-load/busy observations retain one bounded continuation identity."""
import time

import pytest

from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_completion_delivery import _completed_without_delivery


@pytest.mark.parametrize('reason', ['route_unhealthy', 'conversation_busy', 'resource_capacity'])
def test_twenty_minute_prestart_wait_delivers_once_without_extending_turn_budget(tmp_path, monkeypatch, reason):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    delivery = runtime.delivery
    now = [time.time_ns()]
    origin = now[0]
    delivery.clock = delivery.journal.clock = lambda: now[0]
    real_notify = scenario.fabric.notify
    observations = []
    def notify(**kwargs):
        observations.append(now[0])
        if now[0] - origin < 1200 * 10**9:
            if reason == 'route_unhealthy':
                raise ModelRouteExecutionUnavailable(reason, 'fixture local model is still loading')
            raise HarnessNotificationDeferred(reason)
        return real_notify(**kwargs)
    monkeypatch.setattr(scenario.fabric, 'notify', notify)
    for _ in range(32):
        result = delivery.deliver_one(scenario.workflow_id)
        if result['state'] != 'deferred':
            break
        assert scenario.bootstrap_worker.requests == []
        count = len(observations)
        assert delivery.deliver_one(scenario.workflow_id) == result
        assert len(observations) == count
        now[0] = result['next_attempt_at_ns'] + 1
    assert result['state'] == 'delivered', result
    assert len(scenario.bootstrap_worker.requests) == 1 and len(observations) < 32
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = delivery.journal.validate_workflow(config)
    assert len(root['turns']) == 1 and root['limits']['max_deferrals'] == 32
    assert all(0 < (b-a)/10**9 <= 60.000001 for a,b in zip(observations, observations[1:]))
    assert delivery.deliver_one(scenario.workflow_id) == result
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)
