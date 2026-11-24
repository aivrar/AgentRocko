"""Released Magnitude memory census validates the reviewed host and GPU budgets."""
import copy
import uuid
from types import SimpleNamespace
import pytest

from agent_rocko.native_inference_launcher import validate_magnitude_allocation
from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor, InferenceModelWorkerProtocolError
from .test_managed_native_engines import native_config


@pytest.mark.parametrize('case',['device','host','canonical','alias-duplicate','unbound-label','host-over','gpu-over','foreign','duplicate','missing-gpu','negative','boolean','missing-counter'])
def test_launcher_and_worker_use_the_same_memory_domain_validation(case):
    config=native_config('magnitude')
    expected='cuda:'+config.gpu_uuids[0].removeprefix('GPU-')
    gpu={'memoryDomainId':expected,'modelBytes':1024,'contextBytes':2048,'computeBytes':512,'auxiliaryBytes':0}
    host={'memoryDomainId':'system','modelBytes':4096,'contextBytes':0,'computeBytes':0,'auxiliaryBytes':64}
    domains=[gpu] if case=='device' else [gpu,host]
    canonical='device-memory:uuid:'+uuid.UUID(expected[5:]).hex
    if case=='canonical':gpu['memoryDomainId']=canonical
    if case=='unbound-label':gpu['memoryDomainId']='gpu'
    if case=='alias-duplicate':domains=[gpu,{**copy.deepcopy(gpu),'memoryDomainId':canonical}]
    if case=='host-over':host['modelBytes']=config.resource_request.ram_bytes+1
    if case=='gpu-over':gpu['modelBytes']=config.resource_request.vram_bytes_by_device[config.gpu_uuids[0]]+1
    if case=='foreign':host['memoryDomainId']='cuda:other-device'
    if case=='duplicate':domains=[gpu,copy.deepcopy(gpu)]
    if case=='missing-gpu':domains=[host]
    if case=='negative':gpu['computeBytes']=-1
    if case=='boolean':gpu['auxiliaryBytes']=False
    if case=='missing-counter':del gpu['contextBytes']
    allocation={'contextWindowTokens':8192,'memoryDomains':domains}
    owner=object.__new__(InferenceModelWorkerSupervisor)
    owner.configuration=config;owner._context_readback=None
    owner._client=SimpleNamespace(_get_json=lambda *a,**k:{'instances':[{'modelId':config.served_model_id,'lifecycle':{'_tag':'Ready','allocation':allocation}}]})
    arguments=dict(expected_gpu=expected,vram_bytes=config.resource_request.vram_bytes_by_device[config.gpu_uuids[0]],ram_bytes=config.resource_request.ram_bytes)
    if case in{'device','host','canonical'}:
        assert validate_magnitude_allocation(allocation,**arguments)==8192
        owner._read_context(4)
        assert owner.context_status(generation=4)['request_context_tokens']==8192
    else:
        with pytest.raises(ValueError):validate_magnitude_allocation(allocation,**arguments)
        with pytest.raises(InferenceModelWorkerProtocolError):owner._read_context(4)
        assert owner.context_status(generation=4)is None
