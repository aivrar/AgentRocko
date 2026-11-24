"""Interrupted native assembly must recover only after exact exit proof."""
import os
import sys
import time
from dataclasses import replace

import pytest

from agent_rocko import global_resource_broker as resources
from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.isolated_python_runtime import ResourceGovernedPythonAssembler
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from tests.foundation.test_resource_governed_native_process import _broker, _request


pytestmark = pytest.mark.skipif(os.name != 'posix', reason='POSIX exact session/group evidence')


@pytest.mark.parametrize('new_composition', [False, True])
def test_interrupted_assembly_retains_live_or_unknown_work_then_recovers(tmp_path, monkeypatch, new_composition):
    broker = _broker(tmp_path)
    identity = 'python-runtime:tx-interrupted:inference.sglang'
    base = _request('assembly')
    request = replace(base, request_id=identity, operation_id=identity, workload_id=identity,
                      requested=replace(base.requested, ram_bytes=16 * 1024**2))
    receipt = broker.admit(request, now_ns=time.time_ns()).receipt
    other = _request('unrelated')
    unrelated = broker.admit(replace(other, requested=replace(other.requested, ram_bytes=16 * 1024**2)), now_ns=time.time_ns()).receipt
    assert receipt is not None and unrelated is not None
    containment = DistroProcessContainment(tmp_path/'containment.sqlite3', distro_instance_id='before')
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path/'logs', containment=containment)
    assembler = ResourceGovernedPythonAssembler(runner, None)
    ack = broker.confirm_activity_stopped
    observed = []

    def acknowledge_launch(**kwargs):
        result = ack(**kwargs)
        with pytest.raises(ComponentDriverError, match='recovery|cleanup'):
            assembler.recover_stopped('tx-interrupted', 'inference.sglang')
        assert broker.lease_view(receipt.lease_id).status == 'active'
        observed.append(True)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(broker, 'confirm_activity_stopped', acknowledge_launch)
        patch.setattr(broker, 'confirm_process_stopped', lambda **kw: (_ for _ in ()).throw(resources.GlobalResourceBrokerError('lost stop receipt')))
        patch.setattr(containment, 'stop_exact', lambda record, **kw: (None, record))
        with pytest.raises(resources.GlobalResourceBrokerError, match='lost stop receipt'):
            runner.run_borrowed(receipt, [sys.executable, '-B', '-c', 'import time; time.sleep(.1)'],
                                execution_id='assembly-test', cwd=tmp_path, timeout_seconds=5)
    assert observed == [True]
    assert containment.active()
    if new_composition:
        replacement = DistroProcessContainment(tmp_path/'containment.sqlite3', distro_instance_id='after')
        assembler = ResourceGovernedPythonAssembler(ResourceGovernedNativeProcessRunner(broker, tmp_path/'logs2', containment=replacement), None)
    with monkeypatch.context() as patch:
        patch.setattr(resources, '_process_group_absent', lambda group: False)
        with pytest.raises(ComponentDriverError, match='recovery|cleanup'):
            assembler.recover_stopped('tx-interrupted', 'inference.sglang')
        assert broker.lease_view(receipt.lease_id).status == 'active'
    assembler.recover_stopped('tx-interrupted', 'inference.sglang')
    assembler.assert_stopped('tx-interrupted', 'inference.sglang')
    assert broker.lease_view(receipt.lease_id).status == 'released'
    assert broker.lease_view(unrelated.lease_id).status == 'active'
    if not new_composition:
        assert containment.active() == ()


def test_unbound_assembly_lease_is_not_guessed_stopped(tmp_path):
    broker = _broker(tmp_path)
    identity = 'python-runtime:tx-unbound:inference.sglang'
    request = replace(_request('unbound'), request_id=identity, operation_id=identity, workload_id=identity)
    receipt = broker.admit(request, now_ns=time.time_ns()).receipt
    containment = DistroProcessContainment(tmp_path/'containment.sqlite3', distro_instance_id='test')
    assembler = ResourceGovernedPythonAssembler(ResourceGovernedNativeProcessRunner(broker, tmp_path/'logs', containment=containment), None)
    with pytest.raises(ComponentDriverError, match='recovery|cleanup'):
        assembler.recover_stopped('tx-unbound', 'inference.sglang')
    assert broker.lease_view(receipt.lease_id).status == 'active'
