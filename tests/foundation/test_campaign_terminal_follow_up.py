"""Terminal versions may leave owner decisions, without new execution authority."""
from copy import deepcopy

import pytest

from agent_rocko.orchestrator_application_services import _workflow_follow_up


def _snapshot():
    return dict(workflow=dict(workflow_id='version1', owner_capsule_id='owner',
        status='blocked', desired_control='active', resource_status='clear',
        campaign=dict(campaign_id='campaign', version=1, deadline_unix_ns=1),
        suggested_tasks=[dict(title='Correct setup help', reason='Verified source fact',
                              workload_ids=['help'])]),
        completion=dict(status='blocked'), delivery=None,
        runtime=dict(state='stopped', cleanup_workflows=[]), principal_id='capsule/owner')


@pytest.mark.parametrize('status', ['accepted', 'blocked'])
def test_owner_inspects_remaining_campaign_and_grant_limits_before_deciding(status):
    snapshot = _snapshot()
    snapshot['workflow']['status'] = status
    snapshot['completion']['status'] = status
    before = deepcopy(snapshot)
    result = _workflow_follow_up(**snapshot)
    assert result['action'] == 'inspect_results'
    assert 'workflow_draft' in result['guidance']
    assert 'original permission' in result['guidance']
    assert 'deadline' in result['guidance']
    assert 'Do not renew' in result['guidance']
    assert 'not necessarily campaign completion' in result['guidance']
    assert snapshot == before


@pytest.mark.parametrize('change', ['other_caller', 'cancelled', 'paused', 'cleanup', 'runtime_cleanup', 'no_suggestions', 'no_campaign'])
def test_no_revision_hint_for_cancelled_unowned_or_unready_work(change):
    snapshot = _snapshot()
    if change == 'other_caller':
        snapshot['principal_id'] = 'capsule/other'
    elif change == 'cancelled':
        snapshot['workflow']['status'] = 'cancelled'
        snapshot['completion']['status'] = 'cancelled'
    elif change == 'paused':
        snapshot['workflow']['desired_control'] = 'paused'
    elif change == 'cleanup':
        snapshot['workflow']['resource_status'] = 'cleanup_required'
    elif change == 'runtime_cleanup':
        snapshot['runtime']['cleanup_workflows'] = ['version1']
    elif change == 'no_suggestions':
        snapshot['workflow']['suggested_tasks'] = []
    else:
        snapshot['workflow'].pop('campaign')
    result = _workflow_follow_up(**snapshot)
    assert result['action'] == 'inspect_results'
    assert 'workflow_draft' not in result['guidance']
