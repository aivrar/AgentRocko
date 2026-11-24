"""The real creation path must reserve mediated host overhead without preview."""
import pytest

from .test_orchestration_workflow import _Scenario


@pytest.mark.parametrize('campaign', [False, True])
def test_mediated_local_creation_does_not_require_a_prior_preview(tmp_path, campaign):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 16384
    specs = [dict(row) for row in scenario.workloads]
    for row in specs:
        if row['role'] == 'worker':
            row['routing_phase'] = 'operation.repository-tool.worker'
    options = {'campaign': dict(campaign_id='local-create', expected_version=0)} if campaign else {}
    result = scenario.controller.create(workflow_id='local-create-v1', owner_capsule_id='rocko',
        workloads=specs, policy={'max_workers': 1}, command_id='create-local', **options)
    assert result['status'] == 'ready'
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
