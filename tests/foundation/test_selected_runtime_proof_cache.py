"""Selected releases must retain the existing bounded, namespaced verifier proof."""
import hashlib
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import isolated_python_runtime,native_inference_runtime
from agent_rocko.inference_model_contracts import HuggingFaceFileBinding,InferenceModelLaunchConfiguration,MagnitudeEngineOptions
from agent_rocko.inference_model_resolution import InferenceRuntimeResolver
from agent_rocko.optional_components import load_optional_component_catalog
from .test_inference_model_resolution import GPU_UUID,HF_REVISION,_resources,_State,_Graph,_vllm_configuration


@pytest.mark.parametrize('engine',['vllm','magnitude'])
def test_selected_scope_reuses_proof_but_changed_manifest_does_not(tmp_path,monkeypatch,engine):
    catalog=load_optional_component_catalog()
    component_id='inference.vllm-isolated'if engine=='vllm'else'inference.magnitude'
    component=next(row for row in catalog['components']if row['id']==component_id)
    catalog['components']=[component]
    state={'components':{component_id:{'status':'installed','installed_version':component['target']['version'],
        'installed_ref':component['target']['ref'],'shared_dependency_groups':component['shared_dependency_groups']}},
        'shared_dependency_groups':{}}
    authority=_State(catalog,state)
    directory=tmp_path/'selected';root=directory/'runtime';target=root/'components'/component_id
    launcher=target/'bin'/engine;launcher.parent.mkdir(parents=True);launcher.write_bytes(b'verified launcher')
    lock={'activation':'isolated_python_runtime'if engine=='vllm'else'native_inference_runtime',
          'version':component['target']['version'],'ref':component['target']['ref'],
          'python':{'version':component['compatibility']['python']},'isolated_runtime':{'engine':engine},
          'files':[{'relative_path':'bin/'+engine,'executable':True,'size_bytes':launcher.stat().st_size,
                    'sha256':hashlib.sha256(launcher.read_bytes()).hexdigest()}]}
    manager=SimpleNamespace(install_root=root,locks={component_id:lock})
    selected=SimpleNamespace(selected=lambda _:{'scope_id':'a'*64},read=lambda _:({'catalog':catalog},directory),
        authority=lambda _:authority,pack_manager=lambda _:manager)
    resolver=InferenceRuntimeResolver(authority,shared_python_graph=_Graph(),component_root=tmp_path/'base',
        catalog=catalog,optional_releases=selected)
    if engine=='vllm':
        configuration=replace(_vllm_configuration(),preset_ref='local.vllm-isolated')
    else:
        configuration=InferenceModelLaunchConfiguration(instance_id='cache-magnitude',preset_ref='local.magnitude',
            engine=engine,runtime_build=engine,port=18500,served_model_id='hf:Test/Target/target.gguf',
            model_binding=HuggingFaceFileBinding(repository_id='Test/Target',revision=HF_REVISION,filename='target.gguf',sha256='e'*64),
            supported_roles=('worker',),capacity=1,context_tokens=4096,resource_request=replace(_resources(),process_slots=2),
            gpu_uuids=(GPU_UUID,),engine_options=MagnitudeEngineOptions())
    module=isolated_python_runtime if engine=='vllm'else native_inference_runtime
    manifest=['b'*64];proof={'verified-file':'identity'};received=[]
    monkeypatch.setattr(module,'read_assembly_proof',lambda *_:{'lock_sha256':'c'*64,'manifest_sha256':manifest[0]})
    def verify(actual_target,actual_lock,*,cached,expected_manifest_sha256):
        assert actual_target==target and actual_lock is lock and expected_manifest_sha256==manifest[0]
        received.append(cached);return {},proof
    monkeypatch.setattr(module,'verify_runtime',verify)
    resolver.resolve(configuration);resolver.resolve(configuration)
    assert received==[None,proof]
    manifest[0]='d'*64
    resolver.resolve(configuration)
    assert received[-1]is None
    assert len(resolver._python_runtime_cache)==2
