"""Reporting must preserve no-change results and committed lease-failure context."""
import time

import pytest

from agent_rocko.component_transaction import ComponentDriverError, ComponentTransactionExecutor, ComponentTransactionJournalStore
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from agent_rocko.resource_contracts import ResourceVector
from .test_python_install_outer_io import fixture, perform
from .test_python_assembly_io_admission import request, release, MIB


@pytest.mark.parametrize('failure', ['cancel', 'capacity'])
def test_no_change_result_needs_no_report_lease_or_fake_journal(tmp_path, monkeypatch, failure):
    manager, _, broker, _, _, initial = fixture(tmp_path, monkeypatch)
    perform(manager, initial)
    review = manager.review(['inference.vllm'], confirm_expensive=True)
    assert review['packs'] == []
    original_execute = ComponentTransactionExecutor.execute
    cancelled, occupied = False, None

    def execute(*args, **kwargs):
        nonlocal cancelled, occupied
        result = original_execute(*args, **kwargs)
        assert result['status'] == 'no_changes'
        if failure == 'cancel':
            cancelled = True
        else:
            occupied = broker.admit(request('report-pressure',
                ResourceVector(0, 0, 0, 112 * MIB, 56 * MIB, {}), kind='verification'),
                now_ns=time.time_ns()).receipt
        return result

    monkeypatch.setattr(ComponentTransactionExecutor, 'execute', execute)
    try:
        result = manager.install(review, accepted_license_sha256={}, confirmed=True,
            operation_id='no-op-install', cancellation_requested=lambda: cancelled)
        assert result['status'] == 'no_changes'
        assert result['projected_file_count'] == result['logical_view_bytes'] == result['isolated_copy_bytes'] == 0
        assert result['projection_storage'] == 'none'
        assert manager.installation_status('no-op-install', result['plan_digest'])['phase'] == 'unknown'
        assert len(ComponentTransactionJournalStore(manager.state_authority.state_root).list()) == 1
    finally:
        if occupied is not None:
            release(broker, occupied)
    assert not broker.active_leases()


@pytest.mark.parametrize('boundary', ['headroom', 'release'])
def test_report_broker_errors_retain_completed_context_and_true_lease_state(tmp_path, monkeypatch, boundary):
    manager, authority, broker, _, _, review = fixture(tmp_path, monkeypatch)
    original_headroom, original_release = broker.effect_headroom, broker.release
    report_lease = None

    def headroom(receipt, **kwargs):
        nonlocal report_lease
        if receipt.request.workload_id.endswith('/install_storage_report'):
            report_lease = receipt
            if boundary == 'headroom':
                release(broker, receipt)
        return original_headroom(receipt, **kwargs)

    def releasing(**kwargs):
        if boundary == 'release' and report_lease is not None and kwargs['lease_id'] == report_lease.lease_id:
            raise GlobalResourceLeaseRejected('injected release failure')
        return original_release(**kwargs)

    monkeypatch.setattr(broker, 'effect_headroom', headroom)
    monkeypatch.setattr(broker, 'release', releasing)
    with pytest.raises(ComponentDriverError, match='completed.*storage report') as failure:
        perform(manager, review)
    assert isinstance(failure.value.__cause__, GlobalResourceLeaseRejected)
    assert authority.load()['components']['inference.vllm']['status'] == 'installed'
    assert ComponentTransactionJournalStore(manager.state_authority.state_root).list()[0]['phase'] == 'completed'
    assert len(broker.active_leases()) == (1 if boundary == 'release' else 0)
    if boundary == 'release':
        monkeypatch.setattr(broker, 'release', original_release)
        release(broker, report_lease)
    assert not broker.active_leases()
