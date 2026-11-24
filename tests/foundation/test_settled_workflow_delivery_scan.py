"""Finished delivery needs its receipt, not repeated replay of workflow artifacts."""
from collections import Counter

import pytest

from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _completed_without_delivery, _create
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('state', ['delivered', 'failed', 'cancelled', 'blocked', 'indeterminate'])
def test_settled_receipt_avoids_artifact_replay_and_new_work_still_enters_scan(
    tmp_path, monkeypatch, state,
):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    delivery = runtime.delivery
    if state == 'delivered':
        assert delivery.deliver_one(scenario.workflow_id)['state'] == state
    else:
        delivery.journal.update_delivery(scenario.workflow_id, 'finished-notice', state)
    calls_before = len(scenario.bootstrap_worker.requests)
    created = next(e for e in runtime.store.read_stream(journal.stream_id)
                   if e.event_type == 'workflow.created')
    digest = created.payload['artifact']['sha256']
    reads = Counter()
    original_read = scenario.fabric.artifact_store.read

    def counted(reference, *args, **kwargs):
        reads[reference.sha256] += 1
        return original_read(reference, *args, **kwargs)

    monkeypatch.setattr(scenario.fabric.artifact_store, 'read', counted)
    assert delivery._scan() is False
    assert delivery._scan() is False
    assert reads[digest] == 0
    assert not delivery._pending
    assert len(scenario.bootstrap_worker.requests) == calls_before
    # A fresh workflow under that same root must remain discoverable; no cached
    # root outcome may hide newly reserved work on a later scan.
    _create(scenario, runtime, name='next-workflow')
    reads.clear()
    delivery._scan()
    # Discovered, then remembered as created and never run: nothing to deliver until its journal grows.
    assert not delivery._pending and set(delivery._unrun_hints) == {'next-workflow'}
    assert reads[digest] == 0
    assert sum(reads.values()) > 0
    assert len(scenario.bootstrap_worker.requests) == calls_before
    _clear(scenario.broker)


def test_settled_background_hint_defers_old_damage_but_actual_delivery_still_verifies(
    tmp_path, monkeypatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    delivery = runtime.delivery
    assert delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    delivery._scan()
    _create(scenario, runtime, name='healthy-sibling')
    receipt_stream = delivery.journal._stream('delivery', scenario.workflow_id)[1]
    original_read = runtime.store.read_stream

    def damaged(stream_id, *args, **kwargs):
        if stream_id == receipt_stream:
            raise HarnessEventStoreIntegrityError('damaged delivery fixture')
        return original_read(stream_id, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, 'read_stream', damaged)
        delivery._scan()
        assert not delivery._pending and set(delivery._unrun_hints) == {'healthy-sibling'}
        assert delivery.snapshot()['skipped_record_count'] == 0
        from agent_rocko.workflow_completion_delivery import _InvalidDeliveryRecord
        with pytest.raises(_InvalidDeliveryRecord) as refused:
            delivery.deliver_one(scenario.workflow_id)
        assert isinstance(refused.value.__cause__, HarnessEventStoreIntegrityError)
        # A restarted owner has no hints and redetects old damage during scan.
        restarted = BoundedWorkflowRuntime(scenario.controller).delivery
        restarted._scan()
        assert restarted.snapshot()['skipped_record_count'] == 1
    delivery._scan()
    assert delivery.snapshot()['skipped_record_count'] == 0
    assert not delivery._pending and set(delivery._unrun_hints) == {'healthy-sibling'}
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)


def test_nonterminal_receipt_still_validates_workflow_and_recovers_after_damage(
    tmp_path, monkeypatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    delivery = runtime.delivery
    notice = runtime.completion_notice(scenario.workflow_id)
    delivery.journal.update_delivery(scenario.workflow_id, notice.request_id, 'cleanup_required')
    created = next(e for e in runtime.store.read_stream(journal.stream_id)
                   if e.event_type == 'workflow.created')
    digest = created.payload['artifact']['sha256']
    original_read = scenario.fabric.artifact_store.read

    def damaged(reference, *args, **kwargs):
        if reference.sha256 == digest:
            raise ValueError('damaged workflow fixture')
        return original_read(reference, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(scenario.fabric.artifact_store, 'read', damaged)
        delivery._scan()
        assert not delivery._pending
        assert delivery.snapshot()['skipped_record_count'] == 1
    delivery._scan()
    assert set(delivery._pending) == {scenario.workflow_id}
    assert not scenario.bootstrap_worker.requests
    # The general workflow damage diagnostic clears only after delivery checks
    # the complete notice as well; merely queuing it is not that validation.
    delivery._deliver(scenario.workflow_id)
    assert delivery.snapshot()['skipped_record_count'] == 0
    assert delivery.journal.delivery(scenario.workflow_id)['state'] == 'delivered'
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)
