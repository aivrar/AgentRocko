import copy
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko.api_contracts import build_api_contract_application_service_binding, load_api_examples
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
from agent_rocko.inference_model_contracts import InferenceModelContractError, InferenceModelLaunchConfiguration
from agent_rocko.optional_components import load_optional_component_catalog
from tests.foundation.test_api_contracts import _context


def basic_configuration():
    example=next(row for row in load_api_examples()['examples']
        if row['id'] == 'inference-compressed-fork-load-plan')
    configuration=copy.deepcopy(example['payload']['configuration'])
    configuration.update(preset_ref='local.llama-cpp-stock-cuda',engine='llama_cpp',
        runtime_build='stock',capacity=1,context_tokens=8192)
    configuration['engine_options']={'kv_cache_dtype':'q8_0','tool_template':True,'reasoning':'off',
        'reasoning_budget':None,'threads':4,'batch_size':512,'gpu_layers':'all','tensor_split':[]}
    return configuration


def test_exact_discoverable_vision_example_validates_without_loading():
    registry=build_application_service_registry((build_api_contract_application_service_binding(),))
    found=registry.invoke('contracts.read',_context('contracts:read'),
        {'action':'examples','example_id':'inference-llama-cpp-vision-load-plan'})
    assert found.ok, found.as_dict()
    assert len(found.result['examples']) == 1
    configuration=InferenceModelLaunchConfiguration.from_dict(found.as_dict()['result']['examples'][0]['payload']['configuration'])
    assert configuration.projector_binding is not None
    assert configuration.engine == 'llama_cpp' and configuration.runtime_build == 'stock'
    assert configuration.preset_ref == 'local.llama-cpp-stock-cuda'


@pytest.mark.parametrize('capability,example_id,expected_count,hint', [
    ('contracts.read', 'inference-llama-cpp-vision-load-plan', 0, 'models.fleet'),
    ('models.fleet', 'inference-llama-cpp-vision-load-plan', 1, None),
    (None, 'inference-llama-cpp-vision-load-plan', 1, None),
    ('contracts.read', 'unknown-example', 0, None),
])
def test_exact_example_filter_mismatch_names_service_without_returning_or_executing_payload(
        capability, example_id, expected_count, hint):
    registry=build_application_service_registry((build_api_contract_application_service_binding(),))
    payload={'action':'examples','example_id':example_id}
    if capability is not None:
        payload['capability_id']=capability
    found=registry.invoke('contracts.read',_context('contracts:read'),payload)
    assert found.ok, found.as_dict()
    assert len(found.result['examples']) == expected_count
    assert found.result.get('example_capability_id') == hint
    if hint is not None:
        assert all(row['capability_id'] == capability for row in found.result['available_examples'])
        assert 'does not grant execution permission' in found.result['guidance']


def test_preset_exposes_validated_launch_coordinates_without_replacing_versioned_ref():
    presets=InferenceFleetPresetCatalog(optional_component_catalog=load_optional_component_catalog()).project()['presets']
    row=next(row for row in presets if row['preset_id'] == 'local.llama-cpp-stock-cuda')
    assert row['preset_ref'] == row['preset_id']+'@'+row['version']
    configuration=basic_configuration()
    configuration.update(row['launch'])
    assert InferenceModelLaunchConfiguration.from_dict(configuration).preset_ref == row['preset_id']


def test_runtime_mismatch_names_the_expected_coordinates():
    configuration=basic_configuration()
    configuration['runtime_build']='buun'
    with pytest.raises(InferenceModelContractError,match='expected.*llama_cpp.*stock'):
        InferenceModelLaunchConfiguration.from_dict(configuration)


def test_versioned_preset_ref_is_refused_with_launch_guidance():
    configuration=basic_configuration()
    configuration['preset_ref']+='@1.0.0'
    with pytest.raises(InferenceModelContractError,match='use.*preset_id'):
        InferenceModelLaunchConfiguration.from_dict(configuration)


@pytest.mark.parametrize('first',['inference_fleet_presets','inference_model_contracts'])
def test_launch_metadata_imports_in_either_fresh_process_order(first):
    repo=Path(__file__).resolve().parents[2]
    source=str(repo/'src')
    code=(f'import sys;sys.path.insert(0,{source!r});'
        f'__import__("agent_rocko.{first}");'
        'from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog;'
        'from agent_rocko.optional_components import load_optional_component_catalog;'
        'assert InferenceFleetPresetCatalog(optional_component_catalog=load_optional_component_catalog()).project()["presets"];'
        'print("ok")')
    result=subprocess.run([sys.executable,'-I','-B','-c',code],cwd=repo,capture_output=True,text=True,timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'ok'
