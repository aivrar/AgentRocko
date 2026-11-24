"""Preview the real worker-then-reviewer failure path without model calls."""
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_orchestration_workflow import _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _policy, _scenario


def _with_review_backup(tmp_path, *, shared):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    good_review = scenario.reviewer.reply

    def review(document):
        if document['assignment']['workload_id'] == 'ra':
            raise ModelProviderError('timeout', 'Reviewer failed after worker recovery')
        return good_review(document)

    scenario.reviewer.reply = review
    backup = _Adapter('reviewer', good_review)
    # A different provider label must not disguise the same model identity.
    backup.route = (replace(scenario.backup.route, provider_id='alias-provider') if shared
                    else replace(backup.route, model='independent-review-backup'))
    backup.native_tool_owner = False
    backup.context_tokens = 32768
    scenario.resolver.executors['model-route:review-backup'] = backup
    _create_route_bound_capsule(scenario.fabric, capsule_id='review-backup', capsule_kind='reviewer',
                               model_route_ref='model-route:review-backup')
    # These fake worker models answer only as workers, so they offer no review route to the recovery pool.
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, 'supported_roles': ['worker']} if row['route_ref'] in ('model-route:worker', 'model-route:backup')
        else row for row in rows()]
    return scenario, backup


@pytest.mark.parametrize('rounds,shared,expected', [
    (1, True, 'recovery_budget_exhausted'),
    (2, True, 'recovery_reviewer_not_independent'),
    (2, False, None),
])
def test_preview_explains_actual_sequential_recovery_outcome(tmp_path, rounds, shared, expected):
    scenario, backup_review = _with_review_backup(tmp_path, shared=shared)
    policy = {'max_repair_rounds': rounds, 'max_workers': 1, 'failure_recovery': _policy(
        retry_once=False, fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']})}
    recovery = scenario.controller.preview_context(owner_capsule_id='rocko',
        workloads=scenario.workloads, policy=policy)['recovery']
    independence = recovery['backup_independence']
    assert independence['status'] == 'compatible_with_current_assignments'
    pairs = independence['fallback_combinations']
    assert pairs['checked_pair_count'] == 1
    assert pairs['conflict_count'] == int(shared)
    assert pairs['status'] == ('conflicts' if shared else 'compatible_pairs')
    assert bool(recovery['round_budget_warning']) == (rounds == 1)
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == backup_review.requests == []
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None

    scenario.create(**policy)
    result = scenario.run()
    if expected:
        assert result['status'] == 'blocked' and expected in result['reason']
        assert not backup_review.requests
    else:
        assert result['status'] == 'accepted', result['reason']
        assert len(backup_review.requests) == 1
    assert result['outputs']['wa']['capsule_id'] == 'backup'
    assert scenario.counts() == {'wa': 1, 'wb': 1, 'ra': 1, 'rb': 1}
    assert len(scenario.backup.requests) == 1
    assert result['resource_status'] == 'clear'


def test_unavailable_backup_pair_is_unknown_not_compatible(tmp_path, monkeypatch):
    scenario, backup_review = _with_review_backup(tmp_path, shared=False)
    inspect = scenario.controller.failure_recovery.inspection_route

    def unavailable(workflow, capsule, role, **kwargs):
        if capsule.capsule_id == 'review-backup':
            raise ModelRouteExecutionUnavailable('route_missing', 'Offline backup fixture')
        return inspect(workflow, capsule, role, **kwargs)

    monkeypatch.setattr(scenario.controller.failure_recovery, 'inspection_route', unavailable)
    policy = {'failure_recovery': _policy(fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']})}
    recovery = scenario.controller.preview_context(owner_capsule_id='rocko',
        workloads=scenario.workloads, policy=policy)['recovery']
    pairs = recovery['backup_independence']['fallback_combinations']
    assert pairs['status'] == 'unavailable' and pairs['unavailable_pair_count'] == 1
    assert pairs['conflict_count'] == 0
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == backup_review.requests == []


def test_pair_details_are_bounded_and_route_inspections_are_reused(tmp_path, monkeypatch):
    scenario, _ = _with_review_backup(tmp_path, shared=True)
    worker = next(s for s in scenario.workloads if s['workload_id'] == 'wa')
    reviewer = next(s for s in scenario.workloads if s['workload_id'] == 'ra')
    specs = [worker, *[{**reviewer, 'workload_id': 'review-' + str(i)} for i in range(32)]]
    backups = {'wa': ['backup'], **{s['workload_id']: ['review-backup'] for s in specs[1:]}}
    calls = []
    inspect = scenario.controller.failure_recovery.inspection_route

    def counted(workflow, capsule, role, **kwargs):
        calls.append((capsule.capsule_id, role))
        return inspect(workflow, capsule, role, **kwargs)

    monkeypatch.setattr(scenario.controller.failure_recovery, 'inspection_route', counted)
    independence = scenario.controller.failure_recovery._preview_backup_independence(specs, backups)
    pairs = independence['fallback_combinations']
    assert pairs['checked_pair_count'] == pairs['conflict_count'] == 32
    assert len(pairs['conflicts']) == 16 and pairs['details_truncated']
    assert pairs['conflicts'][0] == {'workload_id': 'wa', 'fallback_capsule_id': 'backup',
        'reviewer_workload_id': 'review-0', 'reviewer_fallback_capsule_id': 'review-backup'}
    assert len(calls) == len(set(calls)) == 4


def test_recovery_turned_off_does_not_resolve_routes_or_warn(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path)

    def no_route(*args, **kwargs):
        raise AssertionError('Unconfigured recovery must not inspect any route')

    monkeypatch.setattr(scenario.controller.failure_recovery, 'inspection_route', no_route)
    recovery = scenario.controller.failure_recovery.preview('rocko', scenario.workloads,
                                                          {'max_repair_rounds': 1, 'failure_recovery': None})
    assert recovery['round_budget_warning'] is None
    pairs = recovery['backup_independence']['fallback_combinations']
    assert pairs['status'] == 'not_configured' and pairs['checked_pair_count'] == 0


def test_backup_mapping_order_is_stable_but_candidate_priority_remains_bound(tmp_path):
    scenario, backup_review = _with_review_backup(tmp_path, shared=False)
    _create_route_bound_capsule(scenario.fabric, capsule_id='later-backup', capsule_kind='worker',
                               model_route_ref='model-route:backup')
    choices = {'wa': ['backup', 'later-backup'], 'ra': ['review-backup']}
    reordered = dict(reversed(list(choices.items())))
    priority_changed = {**choices, 'wa': list(reversed(choices['wa']))}

    def fingerprint(mapping):
        return scenario.controller._config_fingerprint('rocko', scenario.workloads,
            {'failure_recovery': _policy(fallback_capsules=mapping)})

    original = fingerprint(choices)
    assert fingerprint(reordered) == original
    assert fingerprint(priority_changed) != original
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == backup_review.requests == []
