"""Engine-specific controls are checked before public or private model effects."""
import ast
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from agent_rocko.tts_static_planning import (
    TtsStaticPlanningError, plan_tts_synthesis, tts_synthesis_contract_catalog,
)

INVALID = [
    ('chatterbox',{'temperature':0},'temperature'),
    ('chatterbox_mtl',{'temperature':0},'temperature'),
    ('chatterbox_turbo',{'temperature':0},'temperature'),
    ('audex',{'cfg_scale':0},'guidance strength'),
    ('audex',{'cfg_scale':3.01},'guidance strength'),
]


@pytest.mark.parametrize('model,fields,message',INVALID)
def test_public_dry_run_rejects_unsupported_model_controls(model,fields,message):
    with pytest.raises(TtsStaticPlanningError,match=message):
        plan_tts_synthesis(model,{'text':'A short message.',**fields})


@pytest.mark.parametrize('model,fields',[
    ('chatterbox',{'temperature':0.001}),
    ('chatterbox_mtl',{'temperature':0.8}),
    ('chatterbox_turbo',{'temperature':1.0}),
    ('audex',{'cfg_scale':1.0}),('audex',{'cfg_scale':3.0}),
    ('qwen3tts_custom_small',{'temperature':0}),('breeze',{'temperature':0}),
])
def test_model_specific_valid_boundaries_remain_available(model,fields):
    assert plan_tts_synthesis(model,{'text':'A short message.',**fields})['model']==model


@pytest.fixture
def private_requirement_check():
    path=Path(__file__).resolve().parents[2]/'engines/tts_server/server/tts_api_server.py'
    node=next(item for item in ast.parse(path.read_text(encoding='utf8')).body
              if isinstance(item,ast.FunctionDef) and item.name=='_validate_model_requirements')
    namespace={'PipelineTTSRequest':object,'HTTPException':HTTPException,'_MODEL_REQUIRED_FIELDS':{}}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)
    return namespace['_validate_model_requirements']


@pytest.mark.parametrize('model,fields,message',INVALID)
def test_private_gateway_rejects_same_controls_without_loading(private_requirement_check,model,fields,message):
    with pytest.raises(HTTPException) as raised:
        private_requirement_check(model,SimpleNamespace(reference_audios=None,**fields))
    assert raised.value.status_code==400 and message in raised.value.detail['message']


def test_catalog_advertises_the_same_positive_temperature_boundary():
    models=tts_synthesis_contract_catalog()['models']
    for name in ('chatterbox','chatterbox_mtl','chatterbox_turbo'):
        assert models[name]['field_overrides']['temperature']['exclusive_minimum']==0
