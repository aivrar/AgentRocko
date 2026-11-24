import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget,ResourceVector


@pytest.mark.parametrize('cpus,ram,expected_jobs',[(2000,4,1),(8000,12,2),(64000,128,9)])
def test_source_pack_build_keeps_compiler_memory_instead_of_the_wheel_install_profile(tmp_path,monkeypatch,cpus,ram,expected_jobs):
    import agent_rocko.native_runtime_update as module
    import agent_rocko.host_resource_pressure as pressure
    monkeypatch.setattr(pressure,'windows_host_observer_environment',lambda:{})
    zero=ResourceVector(0,0,0,0,0,{})
    budget=ResourceVector(cpus,ram*1024**3,40,64*1024**2,64*1024**2,{},network_receive_bytes_per_second=64*1024**2)
    broker=GlobalResourceBroker(tmp_path/'resource.sqlite3',ResourceBudget(budget,zero,zero))
    captured=[]
    class Observed(Exception):pass
    class Runner:
        def __init__(self,*args,**kwargs):pass
        def run_admitted(self,receipt,*args,**kwargs):
            captured.append(receipt.request.requested)
            broker.release(lease_id=receipt.lease_id,fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,operation_id=receipt.request.operation_id,
                now_ns=time.time_ns(),reason='no fixture compiler started')
            raise Observed()
    monkeypatch.setattr(module,'ResourceGovernedNativeProcessRunner',Runner)
    composition=SimpleNamespace(state_root=tmp_path,log_root=tmp_path/'logs',resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id='fixture'),containment=None)
    releases=SimpleNamespace(validate_bundle=lambda *args,**kwargs:{'preparation':{'recipe':'tqllm-cmake','may_compile':True}},
        prepared=lambda *args,**kwargs:None)
    request={'component_id':'inference.tqllm','reviewed_bundle':{'schema_version':3,
        'upstream_review':{'review_reference':'fixture'}},'timeout_seconds':60}
    with pytest.raises(Observed):module.NativeRuntimeUpdate(composition,latest_releases=releases)(
        'runtime-update-'+'a'*40,request,threading.Event(),tmp_path)
    assert len(captured)==1
    resources=captured[0]
    assert resources.cpu_millicores==expected_jobs*1000
    assert resources.ram_bytes==expected_jobs*3*1024**3+512*1024**2
    assert resources.ram_bytes<budget.ram_bytes and not resources.vram_bytes_by_device
    assert not broker.active_leases()
