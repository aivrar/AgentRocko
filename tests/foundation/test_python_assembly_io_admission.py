"""Real broker checks for isolated-install I/O and parent verification."""
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from agent_rocko import isolated_python_runtime as runtime
from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from .test_isolated_python_runtime import runtime_fixture, install

MIB = 1024 ** 2


def composition(tmp_path, monkeypatch, *, read=128 * MIB, write=64 * MIB):
    reserve = ResourceVector(500, 128 * MIB, 1, 8 * MIB, 4 * MIB, {})
    budget = ResourceBudget(ResourceVector(4000, 4 * 1024 ** 3, 32, read, write, {}),
                            reserve, reserve)
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', budget)
    containment = DistroProcessContainment(tmp_path / 'containment.sqlite3',
                                           distro_instance_id='io-test')
    value = SimpleNamespace(resource_broker=broker, containment=containment,
                            resource_configuration=SimpleNamespace(owner_instance_id='io-test'),
                            log_root=tmp_path / 'logs')
    return value, broker


def make_assembler(comp, monkeypatch):
    # Only composition is Linux-gated; do not switch unrelated filesystem locks.
    with monkeypatch.context() as scoped:
        scoped.setattr(runtime.sys, 'platform', 'linux')
        return runtime.compose_python_assembler(comp)


def request(name, vector, *, kind='model'):
    return GlobalResourceRequest(1, name, name, name, kind, 'io-test',
        AdmissionClass('batch'), vector, time.time_ns(), 120 * 10 ** 9, 500, False)


def release(broker, receipt):
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id, now_ns=time.time_ns(), reason='test complete')


def test_assembly_reserves_both_io_dimensions_without_protected_capacity(tmp_path, monkeypatch):
    comp, broker = composition(tmp_path, monkeypatch)
    assembler = make_assembler(comp, monkeypatch)
    req = assembler.request_factory({'transaction_id': 'tx-' + 'a' * 32, 'id': 'inference.vllm'}, 60)
    assert req.requested.io_read_bytes_per_second == 56 * MIB
    assert req.requested.io_write_bytes_per_second == 28 * MIB
    assert req.requested.cpu_millicores == 2000
    # The child and parent claims together fit exactly inside the batch share.
    with assembler.file_phase({'transaction_id': 'tx-' + 'a' * 32, 'id': 'inference.vllm'},
                              phase='commit', timeout_seconds=120,
                              cancellation_requested=lambda: False):
        child = broker.admit(req, now_ns=time.time_ns())
        assert child.admitted
        competing = broker.admit(replace(req, request_id='another-install',
            operation_id='another-install', requested=ResourceVector(0, 0, 0, 1, 1, {})),
            now_ns=time.time_ns())
        assert not competing.admitted
        release(broker, child.receipt)
    assert broker.active_leases() == ()


@pytest.mark.parametrize('read,write', [(16 * MIB, 64 * MIB), (128 * MIB, 8 * MIB)])
def test_missing_io_capacity_disables_assembler(tmp_path, monkeypatch, read, write):
    comp, _ = composition(tmp_path, monkeypatch, read=read, write=write)
    assert make_assembler(comp, monkeypatch) is None


def test_busy_provider_refuses_install_before_journal_or_source_access(tmp_path, monkeypatch):
    comp, broker = composition(tmp_path / 'broker', monkeypatch)
    real = make_assembler(comp, monkeypatch)
    (tmp_path / 'pack').mkdir()
    manager, _, _, fake = runtime_fixture(tmp_path / 'pack')
    manager.python_assembler = real
    lease = broker.admit(request('active-chat', ResourceVector(250, 32 * MIB, 1, 0, 0, {})),
                         now_ns=time.time_ns()).receipt
    broker.bind_activity(lease, activity_kind='provider_request', activity_id='call', now_ns=time.time_ns())
    review = manager.review(['inference.vllm'], confirm_expensive=True)
    monkeypatch.setattr(manager, '_current_review', lambda *_: pytest.fail('expensive review started'))
    with pytest.raises(ComponentDriverError, match='model requests'):
        manager.install(review, accepted_license_sha256={}, confirmed=True, operation_id='busy-install')
    assert not manager.install_root.exists()
    broker.confirm_activity_stopped(lease_id=lease.lease_id, fencing_token=lease.fencing_token,
        owner_instance_id=lease.request.owner_instance_id, operation_id=lease.request.operation_id,
        activity_kind='provider_request', activity_id='call', now_ns=time.time_ns(), reason='finished')
    # Idle resident model reservation alone must not starve installs.
    real.preflight(lambda: False)
    release(broker, lease)


def test_parent_phases_are_reserved_and_failed_verification_releases(tmp_path, monkeypatch):
    comp, broker = composition(tmp_path / 'broker', monkeypatch)
    real = make_assembler(comp, monkeypatch)
    (tmp_path / 'pack').mkdir()
    manager, _, lock, fake = runtime_fixture(tmp_path / 'pack')
    phases = []
    observed = []
    original_verify = runtime.verify_runtime

    @contextmanager
    def phase(receipt, **kwargs):
        with real.file_phase(receipt, **kwargs) as cancelled:
            phases.append(kwargs['phase'])
            yield cancelled

    fake.file_phase = phase
    fake.preflight = real.preflight

    def verify(*args, **kwargs):
        leases = broker.active_leases()
        assert leases and all(v.receipt.request.requested.io_read_bytes_per_second > 0 for v in leases)
        observed.append(len(leases))
        return original_verify(*args, **kwargs)

    monkeypatch.setattr(runtime, 'verify_runtime', verify)
    install(manager)
    assert {'prepare', 'verify_prepared', 'commit', 'verify_committed', 'cleanup'} <= set(phases)
    assert len(observed) >= 3
    assert broker.active_leases() == ()
    driver = manager._driver('inference.vllm')
    from agent_rocko.component_transaction import ComponentTransactionJournalStore
    journal = ComponentTransactionJournalStore(manager.state_authority.state_root).list()[0]
    receipt = journal['steps'][0]['receipt']
    target = manager.install_root / 'components/inference.vllm/runtime/sample.py'
    target.write_bytes(target.read_bytes().replace(b'qualified', b'untrusted'))
    with pytest.raises(ComponentDriverError, match='integrity'):
        driver.verify_committed(receipt)
    assert broker.active_leases() == ()


def test_cancelled_or_exhausted_file_phase_starts_no_read(tmp_path, monkeypatch):
    comp, broker = composition(tmp_path, monkeypatch)
    assembler = make_assembler(comp, monkeypatch)
    receipt = {'transaction_id': 'tx-' + 'b' * 32, 'id': 'inference.vllm'}
    with pytest.raises(ComponentDriverError, match='cancelled'):
        with assembler.file_phase(receipt, phase='verify', timeout_seconds=60,
                                   cancellation_requested=lambda: True):
            pytest.fail('read after cancellation')
    vector = ResourceVector(0, 0, 0, 112 * MIB, 56 * MIB, {})
    occupied = broker.admit(request('occupied', vector, kind='verification'), now_ns=time.time_ns()).receipt
    with pytest.raises(Exception, match='insufficient_resources'):
        with assembler.file_phase(receipt, phase='verify', timeout_seconds=60,
                                   cancellation_requested=lambda: False):
            pytest.fail('read without I/O capacity')
    assert len(broker.active_leases()) == 1
    release(broker, occupied)


@pytest.mark.parametrize('cancel_after_child', [False, True])
def test_child_release_does_not_leave_parent_verification_uncharged(
        tmp_path, monkeypatch, cancel_after_child):
    comp, broker = composition(tmp_path / 'broker', monkeypatch)
    real = make_assembler(comp, monkeypatch)
    (tmp_path / 'pack').mkdir()
    manager, _, lock, _ = runtime_fixture(tmp_path / 'pack')
    installed = install(manager)
    target = manager.install_root / 'components/inference.vllm'
    receipt = {'transaction_id': installed['transaction_id'], 'id': 'inference.vllm'}
    cancelled = False
    checked = []
    original_verify = runtime.verify_runtime

    def child(request, *args, **kwargs):
        nonlocal cancelled
        outcome = broker.admit(request, now_ns=time.time_ns())
        assert outcome.admitted
        assert request.requested.io_read_bytes_per_second > 0
        release(broker, outcome.receipt)
        assert not broker.active_leases()
        cancelled = cancel_after_child
        return SimpleNamespace(status='completed', returncode=0,
            log_sha256='a' * 64, receipt=outcome.receipt)

    def verify(*args, **kwargs):
        assert not cancelled
        active = broker.active_leases()
        assert len(active) == 1
        assert active[0].receipt.request.workload_kind == 'verification'
        checked.append(active[0].receipt.request.requested.io_read_bytes_per_second)
        return original_verify(*args, **kwargs)

    monkeypatch.setattr(real.runner, 'run', child)
    monkeypatch.setattr(runtime, 'verify_runtime', verify)
    if cancel_after_child:
        with pytest.raises(ComponentDriverError, match='cancelled'):
            real.assemble(target, lock, receipt, lambda: cancelled)
        assert not checked
    else:
        result = real.assemble(target, lock, receipt, lambda: cancelled)
        assert result['file_count'] == 1
        assert checked == [56 * MIB]
    assert not broker.active_leases()
