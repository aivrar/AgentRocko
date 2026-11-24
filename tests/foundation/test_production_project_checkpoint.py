"""A persisted timeline edit schedules a fresh bounded production checkpoint."""
# ruff: noqa: F811 -- pytest intentionally resolves the imported scenario fixture
import copy

import pytest

from .test_production_stage_delivery import scenario, capsule_session  # noqa: F401


def edit_project(s):
    authority = s.render.project_loader.__self__
    current = authority.load(s.row.document['project'])
    project = copy.deepcopy(current['project'])
    project['timeline']['clips'][0]['text'] = 'A readable revised title'
    return authority.projects.save_named(project, name='Title', expected_revision=current['revision'])


def test_changed_saved_project_wakes_owner_once_without_changing_review(scenario):
    s = scenario
    before = s.producer._load('stage-story', 'capsule/rocko')
    current = edit_project(s)
    saved, notice = s.delivery._publish(before)
    stage = notice.as_dict()['stage']
    assert notice.request_id != s.notice.request_id
    assert stage['snapshot']['current_project'] == {
        'revision': current['revision'], 'change_token': current['change_token']}
    assert stage['snapshot']['review']['revision'] == before.document['review']['revision']
    assert s.producer._load('stage-story', 'capsule/rocko') == before
    assert s.delivery._publish(before) == (saved, notice)
    s.worker.responses.append(('The revised project needs a fresh review.', ()))
    delivered = s.delivery.deliver_one(saved, notice)
    assert delivered.document['state'] == 'delivered'
    assert len(s.worker.requests) == 2
    assert s.delivery.deliver_one(saved, notice) == delivered
    assert len(s.worker.requests) == 2
    root = s.delivery.journal.root(before.document['stage_delivery']['root_id'])
    assert len(root['production_turns']) == 2


def test_old_notice_refuses_after_edit_and_refreshed_review_keeps_legacy_shape(scenario):
    s = scenario
    current = edit_project(s)
    with pytest.raises(ValueError, match='checkpoint changed'):
        s.delivery.validate_notice(capsule_session(s), s.notice)
    review = dict(s.row.document['review'], revision=current['revision'], change_token=current['change_token'])
    row = s.producer._save(s.row, review=review)
    snapshot = s.delivery._snapshot(row)
    assert 'current_project' not in snapshot
    assert snapshot['review']['revision'] == current['revision']
    assert len(s.worker.requests) == 1


@pytest.mark.parametrize('change', ['revoked', 'expired', 'stopped'])
def test_changed_project_cannot_bypass_original_task_controls(scenario, monkeypatch, change):
    s = scenario
    edit_project(s)
    saved, notice = s.delivery._publish(s.row)
    if change == 'revoked':
        from agent_rocko.application_services import ApplicationPrincipal
        s.fabric.task_execution_authority.revoke(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
            capsule_id='rocko', request_id='stage-task')
    elif change == 'expired':
        root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: root['expires_at_ns'] + 1)
    else:
        s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    if change == 'stopped':
        blocked = s.delivery.deliver_one(saved, notice)
        assert blocked.document['state'] == 'blocked'
        assert blocked.document['reason'] == 'PermissionError'
    else:
        with pytest.raises(PermissionError):
            s.delivery.deliver_one(saved, notice)
    assert len(s.worker.requests) == 1
