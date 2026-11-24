"""A real completed callback cannot hide failed post-runtime resource verification."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.production_stage_delivery import ProductionStageDelivery
from .test_production_stage_delivery import scenario  # noqa: F401

pytestmark = pytest.mark.parametrize('scenario', [22], indirect=True)


@pytest.mark.parametrize('failure', ['active_lease', 'resource_read', 'wrong_owner'])
def test_post_runtime_failure_reconciles_same_callback_without_model_or_effect_replay(scenario, monkeypatch, failure):  # noqa: F811
    s = scenario
    capsule = s.fabric._chat_capsule('rocko')
    original_production = s.producer._load('stage-story', 'capsule/rocko')
    original_grants = s.fabric.task_execution_authority._records(capsule, 'stage-task')
    notify = s.fabric.harness.runtime.notify
    operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
    authority = s.fabric._operation_authority
    lease_view = s.broker.lease_view
    after_runtime = []
    calls = len(s.worker.requests)

    def completed(*args, **kwargs):
        result = notify(*args, **kwargs)
        after_runtime.append(True)
        return result

    def resource_lookup(key):
        value = authority(key)
        if key != operation or not after_runtime or failure == 'active_lease':
            return value

        def snapshot():
            if failure == 'resource_read':
                raise OSError('injected post-runtime graph read')
            return replace(value.snapshot(), owner_capsule_id='wrong-owner')

        return SimpleNamespace(snapshot=snapshot)

    def lease_lookup(key):
        value = lease_view(key)
        if after_runtime and failure == 'active_lease' and value.receipt.request.operation_id == operation:
            return SimpleNamespace(status='active', receipt=value.receipt)
        return value

    monkeypatch.setattr(s.fabric.harness.runtime, 'notify', completed)
    monkeypatch.setattr(s.fabric, '_operation_authority', resource_lookup)
    monkeypatch.setattr(s.broker, 'lease_view', lease_lookup)
    s.worker.responses.append(('The saved checkpoint is reported.', ()))
    result = s.delivery.deliver_one(s.saved, s.notice)
    assert result.document['state'] == 'cleanup_required', result.document
    assert len(s.worker.requests) == calls + 1
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    pending = restarted.deliver_one(result, s.notice)
    assert pending.document['state'] == 'cleanup_required'
    assert restarted.deliver_one(pending, s.notice) == pending, 'Unchanged failure must not grow history'
    monkeypatch.setattr(s.fabric, '_operation_authority', authority)
    monkeypatch.setattr(s.broker, 'lease_view', lease_view)
    final = restarted.deliver_one(pending, s.notice)
    assert final.document['state'] == 'delivered'
    assert restarted.deliver_one(final, s.notice) == final
    assert len(s.worker.requests) == calls + 1 and after_runtime == [True]
    assert s.producer._load('stage-story', 'capsule/rocko') == original_production
    assert s.fabric.task_execution_authority._records(capsule, 'stage-task') == original_grants
