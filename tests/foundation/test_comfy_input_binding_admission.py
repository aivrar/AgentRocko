"""Unbound library inputs stop before every submission effect, not just acceptance."""
from collections import Counter

import pytest

from agent_rocko.comfy_api import (
    ComfyApiRequestError, ComfyPrivateApiClient, ComfyWorkflowValidationError,
    normalize_comfy_input_artifact_bindings,
)
from agent_rocko.comfy_workflow_runtime import PrivateWorkerComfyInstanceProvider
from .test_comfy_api import PNG
from .test_comfy_workflow_runtime import _MemoryInputStaging, _runtime


@pytest.mark.parametrize('node_type', ['LoadImage', 'LoadImageMask'])
@pytest.mark.parametrize('selection', ['absent', 'empty', 'partial'])
@pytest.mark.parametrize('filenames', [[], ['existing.png']])
def test_unbound_inputs_have_no_admission_or_submission_effects(tmp_path, monkeypatch, node_type, selection, filenames):
    counts=Counter()
    staging=_MemoryInputStaging()
    runtime,_=_runtime(tmp_path, 1, input_staging=staging)
    artifact=runtime.artifact_store.put_bytes(PNG,media_type='image/png',producer='fixture')
    inputs=dict(image=artifact.artifact_id)
    if node_type=='LoadImageMask':
        inputs['channel']='alpha'
    graph={str(i):dict(class_type=node_type,inputs=dict(inputs)) for i in (1,2)}
    bindings=None if selection=='absent' else []
    if selection=='partial':
        bindings=[dict(node_id='1',input_name='image',artifact_id=artifact.artifact_id)]
    instance=runtime.instances.resolve()
    provider=object.__new__(PrivateWorkerComfyInstanceProvider)
    provider.resolve=lambda _id: instance
    provider.instances=lambda: (instance,)
    provider.retain_operation_generation=lambda *_args: counts.update(['proof'])
    provider.release_operation_generation=lambda *_args,**_kwargs: None
    runtime.instances=provider
    monkeypatch.setattr(ComfyPrivateApiClient,'object_info',lambda _self: {
        node_type:dict(input={'required':{'image':[filenames,{}]}},output=['IMAGE'])})
    monkeypatch.setattr(ComfyPrivateApiClient,'system_stats',lambda _self: {'devices':[]})
    def request(_self,method,*args,**kwargs):
        counts.update(['all_requests'])
        if method=='POST':
            counts.update(['all_posts'])
        raise ComfyApiRequestError('Fixture refuses all upstream traffic')
    monkeypatch.setattr(ComfyPrivateApiClient,'_request',request)
    admit=runtime._admit_resource_lease
    def counted_admit(*args,**kwargs):
        counts.update(['admission'])
        return admit(*args,**kwargs)
    monkeypatch.setattr(runtime,'_admit_resource_lease',counted_admit)
    create=runtime.operation_store.create
    def counted_create(*args,**kwargs):
        counts.update(['reservation'])
        return create(*args,**kwargs)
    monkeypatch.setattr(runtime.operation_store,'create',counted_create)
    try:
        with pytest.raises(ComfyWorkflowValidationError,match='input_artifacts'):
            runtime.submit(graph,operation_id='unbound',owner_id='operator-one',
                           idempotency_key='unbound',input_artifacts=bindings)
    finally:
        assert counts=={},counts
        assert staging.stage_calls==0 and not staging.files
    with pytest.raises(KeyError):
        runtime.operation_store.load('unbound')


def test_complete_selectors_and_ordinary_filenames_preserve_existing_contract():
    digest='sha256:'+'a'*64
    graph={'1':dict(class_type='LoadImage',inputs={'image':digest}),
           '2':dict(class_type='LoadImageMask',inputs={'image':digest,'channel':'red'}),
           '3':dict(class_type='Text',inputs={'text':digest})}
    rows=[dict(node_id=str(i),input_name='image',artifact_id=digest) for i in (1,2)]
    assert [r.as_dict() for r in normalize_comfy_input_artifact_bindings(graph,rows)]==rows
    graph['1']['inputs']['image']='existing.png'
    graph['2']['inputs']['image']='other.png'
    assert normalize_comfy_input_artifact_bindings(graph,None)==()
    assert normalize_comfy_input_artifact_bindings(graph,[])==()
