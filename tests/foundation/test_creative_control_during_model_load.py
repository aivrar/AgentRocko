"""Remote control can progress without allowing competing cold allocations."""
from dataclasses import replace
import os
from pathlib import Path
import time

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration
from agent_rocko.comfy_private_supervisor import ComfySupervisorError
import agent_rocko.comfy_private_supervisor as comfy_module
from agent_rocko.comfy_start_options import normalize_startup_options, startup_args
from tests.foundation.test_global_resource_broker import _request
from tests.foundation.test_comfy_private_supervisor import _supervisor, _managed_port


def resources(**kwargs):
    values=dict(cpu_millicores=0,ram_bytes=0,process_slots=0,
                io_read_bytes_per_second=0,io_write_bytes_per_second=0,vram_bytes_by_device={})
    values.update(kwargs)
    return ResourceVector(**values)


def budget():
    return ResourceBudget(total=resources(cpu_millicores=8000, ram_bytes=16*1024**3,
        process_slots=10,io_read_bytes_per_second=256*1024**2,io_write_bytes_per_second=128*1024**2),
        interactive_reserve=resources(),recovery_reserve=resources())


def test_small_remote_work_still_runs_physical_guard_and_large_effect_peak_stays_fenced(tmp_path):
    calls=[]
    broker=GlobalResourceBroker(tmp_path/'broker.sqlite3',budget(),pressure_guard=lambda r:calls.append(r.request_id))
    cold=broker.admit(_request('cold',duration_ns=10**10),now_ns=100).receipt
    broker.acquire_model_load(cold,now_ns=101)
    small=_request('remote',resources=resources(cpu_millicores=500,ram_bytes=128*1024**2),duration_ns=10**10)
    result=broker.admit(small,now_ns=102)
    assert result.admitted and calls[-1]=='remote'
    assert broker.effect_headroom(result.receipt,now_ns=103) is None
    assert broker.effect_headroom(result.receipt,now_ns=103,required_ram_bytes=1024**3).startswith('host_pressure_loading')
    large=replace(small,request_id='large',requested=resources(cpu_millicores=500,ram_bytes=1024**3))
    assert broker.admit(large,now_ns=104).reason.startswith('host_pressure_loading')
    broker.pressure_guard=lambda _: 'host_pressure_ram: measured low headroom'
    refused=broker.admit(replace(small,request_id='low-memory'),now_ns=105)
    assert not refused.admitted and refused.reason.startswith('host_pressure_ram')
    assert broker.model_load_phase(cold) is not None


@pytest.mark.parametrize('value',[True,0,-1,1.5,1025,'4'])
def test_invalid_cpu_thread_claims_are_refused(value):
    with pytest.raises(ValueError):
        normalize_startup_options({'cpu_threads':value})


def test_cpu_claim_drives_real_worker_affinity_native_pools_and_reservation(tmp_path):
    if not hasattr(os,'sched_getaffinity') or len(os.sched_getaffinity(0))<3:
        pytest.skip('Requires at least three allowed CPUs for a two-thread background worker')
    config=ComfyLaunchConfiguration(instance_id='cpu-two',port=_managed_port(),gpu_uuids=(),
        vram_budget_mb_by_gpu={},cpu_memory_mb=1024,vram_mode='cpu',startup_options={'cpu_threads':2})
    supervisor,_,_=_supervisor(tmp_path,configuration=config)
    parser=supervisor.source_root/'comfy/cli_args.py'
    parser.parent.mkdir()
    parser.write_text('# No upstream flags in this fixture\n')
    supervisor.resource_broker=GlobalResourceBroker(tmp_path/'broker.sqlite3',budget())
    assert startup_args({'cpu_threads':2})==[]
    try:
        supervisor.start()
        pid=supervisor._process.pid
        assert len(os.sched_getaffinity(pid))==2
        env=(Path('/proc')/str(pid)/'environ').read_bytes().split(b'\0')
        assert b'OMP_NUM_THREADS=2' in env and b'MKL_NUM_THREADS=2' in env
        assert supervisor._resource_receipt.request.requested.cpu_millicores==2000
        assert supervisor.configuration.as_dict()['startup_options']['cpu_threads']==2
    finally:
        assert supervisor.stop()['cleanup_verified']


def test_default_gpu_cpu_claim_remains_unchanged():
    config=ComfyLaunchConfiguration(instance_id='default',port=18388,gpu_uuids=(),
        vram_budget_mb_by_gpu={},cpu_memory_mb=1024,vram_mode='cpu')
    assert config.cpu_millicores==500 and 'startup_options' not in config.as_dict()


def test_cpu_claim_above_usable_capacity_is_refused_before_spawn(tmp_path,monkeypatch):
    config=ComfyLaunchConfiguration(instance_id='too-many',port=_managed_port(),gpu_uuids=(),
        vram_budget_mb_by_gpu={},cpu_memory_mb=1024,vram_mode='cpu',startup_options={'cpu_threads':4})
    supervisor,containment,_=_supervisor(tmp_path,configuration=config)
    monkeypatch.setattr(comfy_module,'_native_cpu_assignment',lambda *_:(3,[0,1,2]))
    with pytest.raises(ComfySupervisorError,match='exceed usable background CPUs'):
        supervisor.start()
    assert supervisor._process is None and containment.active()==()
