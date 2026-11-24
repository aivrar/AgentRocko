"""A repaired operation exposes unchanged inputs without replacing its outputs."""
import json
import pytest

from .test_orchestration_workflow import _Scenario


def repaired(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'accepted'
    return scenario, outcome


def test_repair_preview_contains_exact_reused_worker_and_original_locator(tmp_path):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    current = outcome['current_operation_id']
    before = fabric.operation(current)
    value = fabric.operation_with_output_pages(current, principal_id='capsule/rocko')
    assert value['outputs'] == before['outputs']
    assert 'wb' not in value['outputs'] and 'wa' in value['outputs']
    assert set(value['inherited_output_pages']) == {'wb'}
    page = value['inherited_output_pages']['wb']
    assert json.loads(page['content']) == {'worker': 'wb', 'ok': True}
    assert page['complete'] and page['operation_id'] != current
    original = fabric.operation_output(page['operation_id'], 'wb', principal_id='capsule/rocko', limit=16000)
    assert page == original
    assert value['inherited_output_reads']['wb']['request']['operation_id'] == page['operation_id']
    assert value['inherited_output_reads']['wb']['artifact_sha256'] == page['artifact']['sha256']
    assert sum(len(json.dumps(p, ensure_ascii=False).encode()) for p in [*value['output_pages'].values(), *value['inherited_output_pages'].values()]) <= 16000


def test_metadata_only_reader_never_loads_prior_plan_or_output(tmp_path, monkeypatch):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    protected = {row['artifact']['sha256'] for round in outcome['rounds']
                 for row in fabric.operation(round['operation_id'])['outputs'].values()}
    original = fabric.artifact_store.read

    def read(artifact):
        assert artifact.sha256 not in protected, 'ungranted output read'
        return original(artifact)

    monkeypatch.setattr(fabric.artifact_store, 'read', read)
    monkeypatch.setattr(fabric, '_operation_plan_from_events',
                        lambda *_: pytest.fail('ungranted plan read'))
    value = fabric.operation_with_output_pages(outcome['current_operation_id'], principal_id='ungranted-reader')
    assert 'inherited_output_pages' not in value and 'output_pages' not in value


def test_changed_prior_receipt_refuses_preview_instead_of_returning_unbound_text(tmp_path, monkeypatch):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    original = fabric._operation_plan_from_events
    def changed(*args):
        plan, artifact = original(*args)
        plan = json.loads(json.dumps(plan))
        plan['workflow_context']['prior_outputs']['wb']['artifact'] = fabric.artifact_store.put_text('forged').as_dict()
        return plan, artifact
    monkeypatch.setattr(fabric, '_operation_plan_from_events', changed)
    with pytest.raises(ValueError, match='recorded completed attempt'):
        fabric.operation_with_output_pages(outcome['current_operation_id'], principal_id='capsule/rocko')


def test_missing_current_result_never_resurrects_superseded_worker(tmp_path, monkeypatch):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    original = fabric._outputs_from_events
    monkeypatch.setattr(fabric, '_outputs_from_events',
                        lambda events: {k: v for k, v in original(events).items() if k != 'wa'})
    value = fabric.operation_with_output_pages(outcome['current_operation_id'], principal_id='capsule/rocko')
    assert set(value['inherited_output_reads']) == {'wb'}
    assert 'wa' not in value['outputs'] and 'wa' not in value['inherited_output_pages']


def test_foreign_owner_refuses_before_prior_content_read(tmp_path, monkeypatch):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    source = outcome['rounds'][0]['operation_id']
    original = fabric.operation
    prior_hash = original(source)['outputs']['wb']['artifact']['sha256']
    read = fabric.artifact_store.read

    def foreign(operation_id):
        value = original(operation_id)
        if operation_id == source:
            value['operation']['owner_capsule_id'] = 'other-owner'
        return value

    def guarded(artifact):
        assert artifact.sha256 != prior_hash, 'Foreign content must never be read'
        return read(artifact)

    monkeypatch.setattr(fabric, 'operation', foreign)
    monkeypatch.setattr(fabric.artifact_store, 'read', guarded)
    with pytest.raises(ValueError, match='another owner'):
        fabric.operation_with_output_pages(outcome['current_operation_id'], principal_id='capsule/rocko')


def test_revocation_during_prior_read_prevents_response(tmp_path, monkeypatch):
    scenario, outcome = repaired(tmp_path)
    fabric = scenario.fabric
    prior_hash = fabric.operation(outcome['rounds'][0]['operation_id'])['outputs']['wb']['artifact']['sha256']
    original = fabric.artifact_store.read

    def revoked(**kwargs):
        raise PermissionError('grant revoked')

    def read(artifact):
        value = original(artifact)
        if artifact.sha256 == prior_hash:
            monkeypatch.setattr(fabric, 'require_capsule_permission', revoked)
        return value

    monkeypatch.setattr(fabric.artifact_store, 'read', read)
    with pytest.raises(PermissionError, match='grant revoked'):
        fabric.operation_with_output_pages(outcome['current_operation_id'], principal_id='capsule/rocko')


@pytest.mark.parametrize('unit,budget', [('🚀e\u0301', 2500), ('\n"\\\x01', 2500), ('a', 1)])
def test_prior_pages_obey_byte_budget_and_continue_from_original(tmp_path, unit, budget):
    from agent_rocko.operation_inherited_outputs import inherited_output_previews

    scenario = _Scenario(tmp_path)
    reply = scenario.worker.reply

    def padded(document):
        value = json.loads(reply(document))
        if value['worker'] == 'wb':
            value['evidence'] = unit * 600
        return json.dumps(value, ensure_ascii=False)

    scenario.worker.reply = padded
    scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'accepted'
    fabric = scenario.fabric
    current = outcome['current_operation_id']
    snapshot, events = fabric._operation_authority(current).snapshot_with_events()
    value = inherited_output_previews(fabric, current, snapshot, events, budget)
    assert sum(len(json.dumps(p, ensure_ascii=False).encode('utf-8'))
               for p in value['inherited_output_pages'].values()) <= budget
    locator = value['inherited_output_reads']['wb']['request']
    assert locator['operation_id'] != current
    full = fabric.operation_output(locator['operation_id'], 'wb', principal_id='capsule/rocko', limit=16000)
    if budget == 1:
        assert not value['inherited_output_pages'] and value['inherited_output_pages_omitted'] == 1
    else:
        page = value['inherited_output_pages']['wb']
        assert not page['complete'] and page['content']
        request = page['next_read']['request']
        assert request['operation_id'] == locator['operation_id']
        tail = fabric.operation_output(request['operation_id'], 'wb', principal_id='capsule/rocko',
                                       offset=request['offset'], limit=16000)
        assert page['content'] + tail['content'] == full['content']
