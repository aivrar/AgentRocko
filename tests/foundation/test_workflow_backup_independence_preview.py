"""Expose unavailable or non-independent backups before any model call."""
from dataclasses import replace

import pytest

from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_workflow_failure_recovery import _scenario, _policy


@pytest.mark.parametrize('same', ['reviewer', 'primary', 'none'])
def test_preview_matches_real_recovery_identity_checks_without_dispatch(tmp_path, same):
    scenario = _scenario(tmp_path, backup=True, code='context_budget_exhausted')
    if same == 'reviewer':
        scenario.backup.route = replace(scenario.reviewer.route, provider_id='different-provider-label')
    elif same == 'primary':
        scenario.backup.route = scenario.worker.route
    policy = {'max_repair_rounds': 1, 'failure_recovery': _policy(retry_once=False, fallback_capsules={'wa': ['backup']})}
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads, policy=policy)
    observed = result['recovery']['backup_independence']
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == []
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert observed['checked_backup_count'] == 1 and not observed['details_truncated']
    if same == 'none':
        assert observed['status'] == 'compatible_with_current_assignments' and not observed['conflicts']
    else:
        assert observed['status'] == 'conflicts'
        assert observed['conflicts'] == [{'workload_id': 'wa', 'fallback_capsule_id': 'backup',
            'other_workload_id': 'ra' if same == 'reviewer' else 'wa',
            'reason': 'reviewer_not_independent' if same == 'reviewer' else 'same_model_as_primary'}]
    scenario.create(**policy)
    final = scenario.run()
    if same == 'none':
        assert final['status'] == 'accepted' and len(scenario.backup.requests) == 1
    else:
        assert final['status'] == 'blocked' and not scenario.backup.requests
        assert ('recovery_reviewer_not_independent' if same == 'reviewer'
                else 'recovery_candidates_exhausted:wa') in final['reason']


def test_unavailable_backup_is_not_reported_independent_or_ready(tmp_path):
    scenario = _scenario(tmp_path, backup=True)
    inspect = scenario.controller.failure_recovery.inspection_route
    def unavailable(workflow, capsule, role, **kwargs):
        if capsule.capsule_id == 'backup':
            raise ModelRouteExecutionUnavailable('route_missing', 'Unavailable fixture')
        return inspect(workflow, capsule, role, **kwargs)
    scenario.controller.failure_recovery.inspection_route = unavailable
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'failure_recovery': _policy(fallback_capsules={'wa': ['backup']})})
    status = result['recovery']['backup_independence']
    assert status['status'] == 'unavailable' and status['unavailable_pair_count'] == 2
    assert not status['conflicts']
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == []


def test_many_shared_reviewers_have_bounded_details_and_honest_conflict_count(tmp_path):
    scenario = _scenario(tmp_path, backup=True)
    scenario.backup.route = scenario.reviewer.route
    worker = next(s for s in scenario.workloads if s['workload_id'] == 'wa')
    reviewer = next(s for s in scenario.workloads if s['workload_id'] == 'ra')
    specs = [worker, *[{**reviewer, 'workload_id': 'review-' + str(i)} for i in range(32)]]
    result = scenario.controller.failure_recovery._preview_backup_independence(specs, {'wa': ['backup']})
    assert result['status'] == 'conflicts' and result['conflict_count'] == 32
    assert len(result['conflicts']) == 16 and result['details_truncated']
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == []
