"""Public workflow failure must identify its worker, irrespective of dependent ID."""
import pytest
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, _Blocked


@pytest.mark.parametrize('reviewer_id', ['a-review', 'z-review'])
@pytest.mark.parametrize('reason', [
    'acceptance_failed', 'acceptance_evidence_mismatch',
    'host_test_original_run_allowance_exhausted', 'unexpected_acceptance_check_contract',
    'invalid_waiting_resolver_outcome',
])
def test_initiating_worker_failure_precedes_unstarted_reviewer_output(reviewer_id, reason):
    controller = object.__new__(OrchestrationWorkflowController)
    specs = sorted([{'workload_id':'worker', 'role':'worker'},
                    {'workload_id':reviewer_id, 'role':'reviewer'}], key=lambda row:row['workload_id'])
    saved = {'operation':{'workloads':[
        {'workload_id':'worker', 'state':'failed', 'failure_reason':reason},
        {'workload_id':reviewer_id, 'state':'failed', 'failure_reason':'dependency_failed'},
    ]}, 'outputs':{}}
    with pytest.raises(_Blocked, match='^workload_state_blocked:worker$'):
        controller._assess(specs, {'workloads':specs}, saved, {})


def test_partial_observation_does_not_finish_a_failure_without_receipts():
    controller = object.__new__(OrchestrationWorkflowController)
    specs = [{'workload_id':'a-review', 'role':'reviewer'}, {'workload_id':'worker', 'role':'worker'}]
    saved = {'operation':{'workloads':[
        {'workload_id':'worker', 'state':'failed', 'failure_reason':'acceptance_failed'},
        {'workload_id':'a-review', 'state':'failed', 'failure_reason':'dependency_failed'},
    ]}, 'outputs':{}}
    assert controller._assess(specs, {'workloads':specs}, saved, {}, partial=True) == ({}, {})
