"""A failed notification preflight must retain its cause without model replay."""
import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _completed_without_delivery
from .test_orchestration_workflow_runtime import _clear


def test_expired_root_before_notification_records_deadline_and_stays_terminal(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    deadline = runtime.nested.deadline(journal.snapshot()['config'], for_delivery=True)
    runtime.nested.clock = lambda: deadline + 1
    try:
        result = runtime.delivery.deliver_one(scenario.workflow_id)
        assert (result['state'], result['reason']) == ('blocked', 'workflow_deadline')
        assert scenario.bootstrap_worker.requests == []
        # An expired notice never starts execution or silently renews its budget.
        runtime.nested.clock = lambda: deadline - 1
        assert runtime.delivery.deliver_one(scenario.workflow_id) == result
        assert scenario.bootstrap_worker.requests == []
        _clear(scenario.broker)
    finally:
        runtime.stop()


def test_completed_workflow_report_uses_remaining_original_root_budget(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    config = journal.snapshot()['config']
    root = runtime.delivery.journal.validate_workflow(config)
    work_deadline = runtime.nested.deadline(config)
    assert work_deadline < root['expires_at_ns']
    runtime.nested.clock = lambda: work_deadline + 1
    try:
        assert runtime.nested.expired(config)
        assert not runtime.nested.expired(config, for_delivery=True)
        assert runtime.nested.deadline(config, for_delivery=True) == root['expires_at_ns']
        result = runtime.delivery.deliver_one(scenario.workflow_id)
        assert result['state'] == 'delivered'
        assert runtime.delivery.deliver_one(scenario.workflow_id) == result
        assert len(scenario.bootstrap_worker.requests) == 1
        assert runtime.delivery.journal.validate_workflow(config)['expires_at_ns'] == root['expires_at_ns']
        _clear(scenario.broker)
    finally:
        runtime.stop()


@pytest.mark.parametrize('code,expected', [
    ('context_budget_exhausted', 'context_budget_exhausted'),
    ('task_timeout', 'application_deadline'),
    ('arbitrary message with secrets', 'ModelProviderError'),
])
def test_provider_resolution_failure_keeps_bounded_code_not_prose(tmp_path, monkeypatch, code, expected):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise ModelProviderError(code, 'Never persist this sensitive diagnostic prose.')
    monkeypatch.setattr(scenario.fabric, '_capsule_model_executor', fail)
    try:
        result = runtime.delivery.deliver_one(scenario.workflow_id)
        assert (result['state'], result['reason']) == ('blocked', expected)
        assert runtime.delivery.deliver_one(scenario.workflow_id) == result
        assert calls == [True] and scenario.bootstrap_worker.requests == []
        assert 'sensitive' not in str(result)
        _clear(scenario.broker)
    finally:
        runtime.stop()
