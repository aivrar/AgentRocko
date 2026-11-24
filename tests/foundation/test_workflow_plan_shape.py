"""Compact workflow planning keeps exact independent coverage and repair."""
from copy import deepcopy

import pytest

from .test_orchestration_workflow import _Scenario


@pytest.mark.parametrize('shape, expected', [
    ('separate', (2, 2, 2, 0, 4)),
    ('shared', (2, 1, 2, 0, 3)),
    ('overlapping', (2, 2, 4, 2, 4)),
])
def test_preview_counts_real_coverage_without_changing_plan_or_admitting(tmp_path, shape, expected):
    scenario = _Scenario(tmp_path)
    if shape == 'shared':
        scenario.workloads = [s for s in scenario.workloads if s['workload_id'] != 'rb']
    if shape != 'separate':
        for spec in scenario.workloads:
            if spec['role'] == 'reviewer':
                spec['depends_on'] = ['wa', 'wb']
    before = deepcopy(scenario.workloads)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    summary = result['plan_shape']
    assert tuple(summary[k] for k in ('worker_assignments', 'reviewer_assignments',
        'review_dependency_pairs', 'workers_with_multiple_reviewers',
        'initial_assignments')) == expected
    assert 'not model-call counts or a latency estimate' in summary['basis']
    assert 'Reviewers cannot depend on other reviewers' in result['guidance']
    assert 'Resource admission enforces route limits' in result['guidance']
    assert 'max_workers=1 also serializes workers on other routes' in result['guidance']
    assert 'one independent reviewer' in result['guidance']
    assert scenario.workloads == before
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert scenario.broker.snapshot()['active_count'] == 0
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_shared_reviewer_repairs_rejected_worker_and_keeps_other_output(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.workloads = [s for s in scenario.workloads if s['workload_id'] != 'rb']
    scenario.workloads[0]['depends_on'] = ['wa', 'wb']  # normalized order: ra, wa, wb
    scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'accepted'
    assert scenario.counts() == {'wa': 2, 'wb': 1, 'ra': 2}
    first, final = scenario.reviewer.payloads
    assert [d['workload_id'] for d in final['dependencies']] == ['wa', 'wb']
    assert first['dependencies'][1] == final['dependencies'][1]
    assert first['dependencies'][0]['artifact_sha256'] != final['dependencies'][0]['artifact_sha256']
    scenario.assert_persisted(outcome)
    assert scenario.broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('invalid', ['reviewer_chain', 'missing_coverage'])
def test_plan_simplification_never_weakens_graph_validation(tmp_path, invalid):
    scenario = _Scenario(tmp_path)
    if invalid == 'reviewer_chain':
        scenario.workloads[1]['depends_on'].append('ra')
        reason = 'reviewers must depend directly on worker workloads only'
    else:
        scenario.workloads = [s for s in scenario.workloads if s['workload_id'] != 'rb']
        reason = 'every worker must have direct independent reviewer coverage'
    with pytest.raises(ValueError, match=reason):
        scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    with pytest.raises(ValueError, match=reason):
        scenario.create()
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_invalid_worker_dependency_preserves_verification_in_repaired_plan(tmp_path):
    scenario = _Scenario(tmp_path)
    verifier = next(s for s in scenario.workloads if s['workload_id'] == 'wa')
    verifier['prompt'] = 'Verify the implementation using the existing approved tests.'
    verifier['depends_on'] = ['rb']
    for attempt in (lambda: scenario.controller.preview_context(
            owner_capsule_id='rocko', workloads=scenario.workloads), scenario.create):
        with pytest.raises(ValueError, match='invalid dependency scope') as error:
            attempt()
        assert 'existing worker workloads' in str(error.value)
        assert 'Keep required verification' in str(error.value)
        assert scenario.controller._journal(scenario.workflow_id)._read() is None
    # Keep the verification assignment; move it before review rather than
    # dropping it to get past validation. All existing review coverage remains.
    verifier['depends_on'] = ['wb']
    original = deepcopy(scenario.workloads)
    preview = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=original)
    assert preview['plan_shape']['worker_assignments'] == 2
    assert preview['plan_shape']['reviewer_assignments'] == 2
    scenario.create()
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config']['original_workloads'] == original
    assert scenario.workloads == original
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
