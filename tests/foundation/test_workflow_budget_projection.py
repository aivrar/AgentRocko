"""Workflow feedback preserves configured allowances after request archival."""

from copy import deepcopy

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop, _until
from .test_orchestration_workflow_services import (
    MANAGE, _create, _invoke, _journal, _ok, _read, _registry, _run,
)


def test_configured_allowances_survive_create_read_run_and_reconstruction(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    for spec, allowance in zip(scenario.workloads, (3000, 3200, 4000, 4200), strict=True):
        spec['max_output_tokens'] = allowance
    expected = {spec['workload_id']: spec['max_output_tokens'] for spec in scenario.workloads}

    def assert_allowances(workflow):
        assert {
            task['workload_id']: task['configured_max_output_tokens']
            for task in workflow['task_list']
        } == expected

    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    try:
        created = _ok(_invoke(registry, MANAGE, _create(
            scenario, policy={'max_workers': 2, 'task_list_requested': True},
        )))
        assert_allowances(created['workflow'])
        original_config = deepcopy(_journal(scenario)['config'])
        assert_allowances(_ok(_read(registry, scenario))['workflow'])
        assert _journal(scenario)['config'] == original_config
        runtime.start()
        assert_allowances(_ok(_run(registry, scenario))['workflow'])
        _until(lambda: runtime.completion(scenario.workflow_id))
        final = _ok(_read(registry, scenario))['workflow']
        assert final['status'] == 'accepted'
        assert_allowances(final)
        assert all(task['status'] == 'completed' for task in final['task_list'])
        assert _journal(scenario)['config'] == original_config
        restored = OrchestrationWorkflowController(scenario.fabric)
        assert_allowances(restored.read(scenario.workflow_id))
        # Configured ceilings come from durable task specs, not response usage.
        for adapter in (scenario.worker, scenario.reviewer):
            for request, payload in zip(adapter.requests, adapter.payloads, strict=True):
                assert request.max_output_tokens == expected[payload['assignment']['workload_id']]
    finally:
        _stop(runtime)
    _clear(scenario.broker)
