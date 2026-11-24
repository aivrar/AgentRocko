import pytest

from agent_rocko.tts_static_planning import (
    TtsStaticPlanningError, plan_tts_synthesis, tts_synthesis_contract_catalog,
    validate_model_numeric_parameters,
)


@pytest.mark.parametrize('model,value', [('audex',0), ('tada',0), ('tada3b',0), ('lux',0), ('drama3',4097)])
def test_advertised_sampler_defaults_are_accepted(model, value):
    validate_model_numeric_parameters(model, {'top_k': value})
    contracts = tts_synthesis_contract_catalog()['models']
    assert contracts[model]['field_overrides']['top_k']['minimum'] <= value
    assert contracts[model]['field_overrides']['top_k']['maximum'] >= value


@pytest.mark.parametrize('model,value', [('audex',201), ('drama3',4098), ('drama3',0), ('orpheus',0), ('orpheus',201)])
def test_engine_specific_bounds_are_not_widened_for_other_samplers(model, value):
    with pytest.raises(TtsStaticPlanningError):
        validate_model_numeric_parameters(model, {'top_k': value})


def test_public_planner_accepts_explicit_audex_default_and_drama_default():
    assert plan_tts_synthesis('audex', {'text':'A clear voice.', 'top_k':0})
    assert plan_tts_synthesis('drama3', {'text':'A clear voice.', 'top_k':4097})
