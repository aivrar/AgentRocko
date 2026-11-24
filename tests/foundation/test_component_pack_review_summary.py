"""Chat setup can review a large wheel closure without echoing it into a call."""
import copy
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.component_packs import QualifiedComponentPackManager
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_application_services import _context


def test_compact_review_preserves_authority_and_rejects_stale_install(tmp_path):
    selected=['inference.sglang']
    original={'schema_version':1,'component_plan':{'selected_components':selected},
        'packs':[{'entry_id':selected[0],'lock_sha256':'a'*64,'file_count':213,'total_bytes':4500000000,
                  'files':[{'relative_path':f'inputs/wheels/package-{i}.whl','sha256':'b'*64,
                            'source_origin':'https://files.pythonhosted.org','size_bytes':20000000}
                           for i in range(213)]}],
        'required_license_acceptances':{'upstream-notices':'c'*64},
        'execution_ready':True,'blockers':[],'storage_preflight':{'worst_case_new_disk_bytes':38000000000}}
    original['review_sha256']=QualifiedComponentPackManager._bundle_sha256(original)
    current=copy.deepcopy(original);calls=[]
    def review(ids,**kwargs):
        cancel_check=kwargs.pop('cancel_check',None)
        if cancel_check is not None: assert not cancel_check()
        assert ids==selected and kwargs=={'confirm_expensive':True,'repair_components':[]}
        return copy.deepcopy(current)
    def install(bundle,**kwargs):
        assert bundle==original
        assert kwargs['accepted_license_sha256']==original['required_license_acceptances']
        calls.append(bundle)
        return {'status':'installed'}
    def unused(*args,**kwargs): raise AssertionError('Unexpected package effect')
    manager=SimpleNamespace(review=review,install=install,qualified_pack_ids=(),acquisition_available=True,
        acquire=unused,recover=unused,verify=unused,set_enabled=unused,release=unused)
    binding={b.capability_id:b for b in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path),pack_manager=manager)}['components.manage']
    context=_context('components:manage')
    request={'action':'pack_review','component_ids':selected,'confirm_expensive':True}
    assert binding.handler(context,request)==original
    compact=binding.handler(context,{**request,'summary':True})
    assert len(json.dumps(compact).encode())<2000
    assert compact['review_sha256']==original['review_sha256']
    assert compact['packs'][0]['file_count']==213 and 'files' not in compact['packs'][0]
    for field in ('required_license_acceptances','storage_preflight','blockers','execution_ready'):
        assert compact[field]==original[field]
    effect={'action':'pack_install','review_reference':compact['review_reference'],
        'accepted_license_sha256':compact['required_license_acceptances'],
        'confirmed':True,'operation_id':'install-sglang'}
    assert binding.handler(context,effect)['status']=='installed' and len(calls)==1
    current['packs'][0]['files'][0]['sha256']='d'*64
    current['review_sha256']=QualifiedComponentPackManager._bundle_sha256(current)
    with pytest.raises(ApplicationServiceError) as caught:
        binding.handler(context,effect)
    assert caught.value.code=='components.review_changed' and len(calls)==1
    with pytest.raises(ApplicationServiceError) as caught:
        binding.handler(context,{**request,'summary':'true'})
    assert caught.value.status==400


@pytest.mark.parametrize('stop', ['cancel', 'deadline'])
def test_pack_review_stops_between_inputs_when_request_ends(tmp_path, monkeypatch, stop):
    import threading
    from dataclasses import replace
    from agent_rocko.component_transaction import ComponentDriverError

    stopped=threading.Event();clock=[1];checked=[]
    monkeypatch.setattr('agent_rocko.application_services.time.monotonic_ns',lambda:clock[0])
    context=replace(_context('components:manage'),cancel_event=stopped,deadline_monotonic_ns=10)

    def review(_ids, *, cancel_check=lambda:False, **_kwargs):
        for item in range(2):
            if cancel_check():
                raise ComponentDriverError('Review stopped between inputs')
            checked.append(item)
            if stop=='cancel':stopped.set()
            else:clock[0]=10
        return {'packs':[]}

    def unused(*_args,**_kwargs):raise AssertionError('Review must not perform package effects')
    manager=SimpleNamespace(review=review,qualified_pack_ids=(),acquisition_available=True,
        acquire=unused,install=unused,recover=unused,verify=unused,set_enabled=unused,release=unused)
    binding={b.capability_id:b for b in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path),pack_manager=manager)}['components.manage']
    with pytest.raises(ApplicationServiceError):
        binding.handler(context,{'action':'pack_review','component_ids':['inference.sglang'],
                                 'confirm_expensive':True})
    assert checked==[0]
