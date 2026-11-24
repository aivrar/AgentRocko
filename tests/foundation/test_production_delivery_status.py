"""Current-checkpoint diagnostics remain readable without admitting another turn."""
# ruff: noqa: F811 -- pytest uses the imported canonical scenario fixture
import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.production_stage_delivery import _hash
from .test_production_stage_delivery import scenario, replace_enrollment  # noqa: F401
from .test_production_project_checkpoint import edit_project


def context(owner='capsule/rocko'):
    return ApplicationServiceContext('read-delivery', ApplicationPrincipal.internal(owner, ('vme:projects',)))


def read(s, owner='capsule/rocko', **options):
    return s.producer.binding(fabric=s.fabric).handler(context(owner),
        dict(action='status', production_id='stage-story', **options))


def test_expiry_before_admission_is_visible_without_execution_or_mutation(scenario, monkeypatch):
    s = scenario
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns',
        lambda: s.delivery.journal.root(root['root_id'])['expires_at_ns'])
    s.delivery._run(s.saved, s.notice, False)
    saved = s.producer.store.load(s.saved.document_id)
    assert saved.document['state'] == 'blocked' and saved.document['reason'] == '_StageDeadline'
    root = s.delivery.journal.root(root['root_id'])
    assert len(root['production_turns']) == 1  # The fixture's original refused admission only.
    production = s.producer._load('stage-story', 'capsule/rocko')
    for options in ({}, {'summary': True}, {}):
        value = read(s, **options)
        delivery = value['automatic_continuation']['delivery']
        assert delivery['state'] == 'blocked' and delivery['reason'] == 'continuation_expired'
        assert delivery['request_id'] == s.notice.request_id
        assert value['follow_up']['action'] == 'report_state'
    assert s.delivery.journal.root(root['root_id']) == root
    assert s.producer.store.load(s.saved.document_id) == saved
    assert s.producer._load('stage-story', 'capsule/rocko') == production
    assert len(s.worker.requests) == 1


@pytest.mark.parametrize(('reason', 'public'), [
    ('PermissionError', 'authorization_or_control_unavailable'),
    ('ValueError', 'checkpoint_or_saved_evidence_unavailable'),
    ('WorkflowContinuationExhausted', 'continuation_budget_exhausted'),
    ('started_without_terminal_receipt', 'execution_outcome_unconfirmed'),
    ('private/path and arbitrary detail', 'other'),
])
def test_saved_reasons_are_conservative_and_do_not_expose_detail(scenario, reason, public):
    s = scenario
    saved = s.delivery._save_delivery(s.saved, state='indeterminate', reason=reason)
    value = read(s)['automatic_continuation']['delivery']
    assert value['state'] == 'indeterminate' and value['reason'] == public
    assert s.producer.store.load(saved.document_id) == saved


def test_delegated_read_has_visibility_but_no_owner_continuation_promise(scenario):
    s = scenario
    s.delivery._save_delivery(s.saved, state='blocked', reason='PermissionError')
    s.fabric.grant_visibility(grant_id='delivery-observer', subject_capsule_id='rocko',
        grantee_kind='user', grantee_id='observer', scope_kind='capsule', scope_id='rocko',
        permissions=['read_content'], expires_at_ns=None, command_id='delivery-observer')
    result = read(s, 'observer')
    assert result['automatic_continuation']['delivery']['state'] == 'blocked'
    assert 'follow_up' not in result
    for owner in ('capsule/another-owner', 'unknown'):
        with pytest.raises(ApplicationServiceError, match='not found'):
            read(s, owner)
    s.fabric.revoke_visibility(grant_id='delivery-observer', command_id='delivery-observer-revoke')
    with pytest.raises(ApplicationServiceError, match='not found'):
        read(s, 'observer')
    assert len(s.worker.requests) == 1


@pytest.mark.parametrize('completed', [False, True])
def test_external_project_edit_never_attributes_old_block_to_current_project(scenario, completed):
    s = scenario
    row = s.producer._save(s.row, state='completed') if completed else s.row
    saved, _notice = s.delivery._publish(row)
    saved = s.delivery._save_delivery(saved, state='blocked', reason='_StageDeadline')
    original_snapshot = s.delivery._snapshot(row)
    edit_project(s)
    result = read(s)
    assert result['automatic_continuation']['delivery']['state'] == 'stale'
    assert 'follow_up' not in result
    assert result['review']['revision'] == row.document['review']['revision']
    assert s.producer.store.load(saved.document_id) == saved
    if completed:
        assert s.delivery._snapshot(row) == original_snapshot  # Legacy completion identity stays unchanged.


def test_new_root_never_uses_an_older_block(scenario):
    s = scenario
    s.delivery._save_delivery(s.saved, state='blocked', reason='_StageDeadline')
    row = replace_enrollment(s)
    value = read(s)['automatic_continuation']['delivery']
    assert value['root_id'] == row.document['stage_delivery']['root_id']
    assert value['root_id'] != s.row.document['stage_delivery']['root_id']
    assert value['state'] == 'not_published' and value['request_id'] is None


@pytest.mark.parametrize('field', ['request', 'source', 'schema', 'count'])
def test_malformed_saved_evidence_cannot_become_a_terminal_diagnosis(scenario, field):
    s = scenario
    changes = dict(state='blocked', reason='_StageDeadline')
    if field == 'request':
        changes['request_id'] = 'another-request'
    elif field == 'source':
        notice = thaw_json_value(s.saved.document['notice'])
        notice['source']['event_hash'] = '0' * 64
        changes['notice'] = notice
    elif field == 'count':
        changes['deferrals'] = True
    if field == 'schema':
        s.producer.store._write(s.saved.document_id, {**thaw_json_value(s.saved.document), **changes},
            expected_revision=s.saved.revision, command_id='bad-schema', action='save', changed_at_ns=None,
            document_schema_version=2)
    else:
        s.delivery._save_delivery(s.saved, **changes)
    value = read(s)
    assert value['automatic_continuation']['delivery']['state'] == 'unconfirmed'
    assert 'follow_up' not in value and len(s.worker.requests) == 1


def test_project_race_returns_unconfirmed_instead_of_a_current_block(scenario, monkeypatch):
    s = scenario
    s.delivery._save_delivery(s.saved, state='blocked', reason='_StageDeadline')
    load = s.producer.authority.load
    calls = []
    def moving(selector):
        value = load(selector)
        calls.append(True)
        if len(calls) == 2:
            edit_project(s)
        return value
    monkeypatch.setattr(s.producer.authority, 'load', moving)
    assert read(s)['automatic_continuation']['delivery']['state'] == 'unconfirmed'


def test_legacy_core_and_occurrence_identity_are_preserved(scenario):
    s = scenario
    snapshot = s.delivery._snapshot(s.row)
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    doc = s.row.document
    expected = _hash([doc['production_id'], root['root_id'], doc['state'], doc.get('review_token'),
        doc['stage'], doc.get('failure'), snapshot])
    assert s.notice.as_dict()['stage']['occurrence_id'] == expected
    assert s.delivery._publish(s.row) == (s.saved, s.notice)
    assert 'delivery' not in s.producer.status('stage-story', 'capsule/rocko')['automatic_continuation']
    assert 'delivery' not in s.producer.summary('stage-story', 'capsule/rocko')['automatic_continuation']
