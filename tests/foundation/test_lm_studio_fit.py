"""Fit planning respects broker commitments; loading still admits atomically."""
from types import SimpleNamespace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.lm_studio import validate_load_config
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
from agent_rocko.resource_contracts import ResourceBudget
from .test_lm_studio_lifecycle import SDK, vector

GIB = 1024**3


def setup(tmp_path):
    sdk = SDK()
    sdk.extended_sdk = SimpleNamespace(stop=lambda: None)
    calls = []

    def fit(model_key, config, resources, **kwargs):
        calls.append(resources)
        return {"config": config, "resources":resources, "estimate": {"memory": {"confidence": "high"}}, "safety_margin": 1.1}

    sdk.fit = fit
    broker = GlobalResourceBroker(tmp_path / 'broker.sqlite3', ResourceBudget(vector(16*GIB), vector(2*GIB), vector(GIB)))
    return LMStudioLifecycle(tmp_path, sdk, broker, 'fit-test'), sdk, broker, calls


def test_fit_subtracts_reserves_and_existing_idle_leases_without_changing_ownership(tmp_path):
    manager, sdk, broker, calls = setup(tmp_path)
    config = {'contextLength': 8192, 'gpu': {'ratio': 'off'}}
    try:
        manager.load(command_key='existing', model_key='existing', config=config, resources=vector(6*GIB))
        result = manager.fit(model_key='small', config=config, resources=vector(10*GIB))
        assert calls[0]['ram_bytes'] == 7*GIB
        assert result['resources']['ram_bytes'] == 7*GIB
        assert result['reservation_created'] is result['model_loaded'] is False
        assert len(broker.active_leases()) == 1 and sdk.loads == 1
        # Fit is a plan, never a reservation: a later commitment wins admission.
        manager.load(command_key='competing', model_key='other', config=config, resources=vector(4*GIB))
        denied = manager.load(command_key='fitted', model_key='small', config=result['config'], resources=result['resources'])
        assert denied['state'] == 'rejected' and sdk.loads == 2
    finally:
        manager.stop()
    assert not broker.active_leases()


@pytest.mark.parametrize('changes', [
    {'engineConfigFileContents': 'override'}, {'speculativeDraftMtp': True}, {'autoFit': True}])
def test_fit_refuses_unaccountable_config_before_sdk(tmp_path, changes):
    manager, sdk, broker, calls = setup(tmp_path)
    try:
        with pytest.raises(ValueError):
            manager.fit(model_key='small', config={'contextLength':8192,'gpu':{'ratio':'off'},**changes}, resources=vector(GIB))
        assert not calls and not sdk.loads and not broker.active_leases()
    finally:
        manager.stop()


def test_python_sdk_validation_matches_public_autofit_cross_rule():
    for field in ({'contextLength':8192}, {'gpu':{'ratio':'off'}}, {'gpuStrictVramCap':False}):
        with pytest.raises(ValueError,match='autoFit cannot'):
            validate_load_config({'autoFit':True,**field},full_sdk=True)
    assert validate_load_config({'autoFit':True,'gpu':{'disabledGpus':[1]}},full_sdk=True)['autoFit'] is True
