"""Old completed callbacks reconcile cleanup without authorizing any new work."""
from types import SimpleNamespace

import pytest

from agent_rocko.production_stage_delivery import ProductionStageDelivery
from .test_production_stage_delivery import (_completed_saved_production,
                                            scenario)  # noqa: F401

pytestmark = pytest.mark.parametrize('scenario', [22], indirect=True)


def completed_callbacks(s):
    s.worker.responses.append(('The saved review checkpoint is reported.', ()))
    old = s.delivery.deliver_one(s.saved, s.notice)
    assert old.document['state'] == 'delivered'
    production = _completed_saved_production(s)
    current, notice = s.delivery._publish(production)
    s.worker.responses.append(('The finished video is saved.', ()))
    assert s.delivery.deliver_one(current, notice).document['state'] == 'delivered'
    old = s.delivery._save_delivery(old, state='cleanup_required',
                                   reason='notification_resources_not_clear')
    operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
    resources = s.fabric._operation_authority(operation).snapshot()
    return old, production, resources.workloads[0].lease_id


def join(delivery):
    for thread in delivery.threads():
        thread.join(10)
        assert not thread.is_alive()


def test_restart_reconciles_old_cleanup_only_after_its_exact_resources_clear(scenario, monkeypatch):  # noqa: F811
    s = scenario
    old, production, lease_id = completed_callbacks(s)
    owner = s.fabric._chat_capsule('rocko')
    grants = s.fabric.task_execution_authority._records(owner, 'stage-task')
    root = s.delivery.journal.root(production.document['stage_delivery']['root_id'])
    calls = len(s.worker.requests)
    lookup = s.broker.lease_view
    monkeypatch.setattr(s.broker, 'lease_view',
        lambda key: SimpleNamespace(status='active') if key == lease_id else lookup(key))
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    for _ in range(2):
        restarted.scan_page()
        join(restarted)
        held = s.producer.store.load(old.document_id)
        assert held == old, 'Unchanged unresolved cleanup must not grow its saved history'
    monkeypatch.setattr(s.broker, 'lease_view', lookup)
    restarted.scan_page()
    join(restarted)
    reconciled = s.producer.store.load(old.document_id)
    assert reconciled.document['state'] == 'delivered'
    assert reconciled.revision == old.revision + 1
    restarted.scan_page()
    join(restarted)
    assert s.producer.store.load(old.document_id) == reconciled
    assert len(s.worker.requests) == calls
    assert s.producer._load('stage-story', 'capsule/rocko') == production
    assert s.fabric.task_execution_authority._records(owner, 'stage-task') == grants
    assert s.delivery.journal.root(root['root_id']) == root


def test_cleanup_reconciliation_refuses_replaced_production_root(scenario):  # noqa: F811
    s = scenario
    old, production, _ = completed_callbacks(s)
    calls = len(s.worker.requests)
    replaced = s.producer._save(production, stage_delivery={'schema_version': 1, 'root_id': 'foreign'})
    try:
        restarted = ProductionStageDelivery(s.workflow, s.producer)
        restarted.scan_page()
        join(restarted)
        assert s.producer.store.load(old.document_id) == old
        assert restarted.failures
        assert len(s.worker.requests) == calls
    finally:
        s.producer._save(replaced, stage_delivery=dict(production.document['stage_delivery']))


def test_cleanup_without_durable_model_completion_cannot_restart_a_model(scenario):  # noqa: F811
    s = scenario
    old = s.delivery._save_delivery(s.saved, state='cleanup_required',
                                   reason='notification_resources_not_clear')
    production = _completed_saved_production(s)
    current, _ = s.delivery._publish(production)
    s.delivery._save_delivery(current, state='blocked', reason='fixture_unadmitted')
    calls = len(s.worker.requests)
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    restarted.scan_page()
    join(restarted)
    assert s.producer.store.load(old.document_id) == old
    assert len(s.worker.requests) == calls
    assert s.producer._load('stage-story', 'capsule/rocko') == production
