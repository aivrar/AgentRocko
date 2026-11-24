"""Observation outages must not remove routes or permit stale load limits."""
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio_lifecycle import LMStudioLifecycleBusy
from agent_rocko.model_provider import ModelRoute
from .test_lm_studio_lifecycle import owned


@pytest.mark.parametrize('owned', [2], indirect=True)
@pytest.mark.parametrize('change', ['instance', 'context', 'parallel', 'cache'])
def test_observation_outage_preserves_route_but_fresh_executor_refuses_drift(owned, monkeypatch, change):
    manager, sdk, broker = owned
    snapshot = {'type': 'llm', 'modelKey': 'user-model', 'identifier': 'user-load',
                'instanceReference': 'first', 'context_length': 8192,
                'load_config': {'contextLength': 8192, 'maxParallelPredictions': 2, 'useUnifiedKvCache': False}}
    sdk.models['user-load'] = snapshot
    manager.refresh_external_routes({'loaded': [sdk.inspect('user-load')]})
    def unavailable(**kwargs):
        raise TimeoutError('Temporary loaded-model observation outage')
    sdk.loaded = unavailable
    sdk.inventory = unavailable
    rows = manager.refresh_external_routes()
    assert rows[0]['published'] and manager.external_refresh_error == 'TimeoutError'
    assert manager.configured_model_routes()[0]['context_tokens'] == 8192
    def adapter(*args, **kwargs):
        observed = sdk.inspect('user-load')
        return SimpleNamespace(instance_id='user-load', instance_reference=observed['instanceReference'],
            loaded_context_tokens=observed['context_length'], context_tokens=8192,
            context_readback=observed['load_config'], route=ModelRoute('lmstudio', sdk.endpoint+'/v1', 'user-load'))
    monkeypatch.setattr('agent_rocko.lm_studio_lifecycle.LMStudioModelAdapter', adapter)
    assert manager.executor('user-load').context_tokens == 8192
    if change == 'instance':
        snapshot['instanceReference'] = 'replaced'
    elif change == 'context':
        snapshot['context_length'] = 16384
    elif change == 'parallel':
        snapshot['load_config']['maxParallelPredictions'] = 4
    else:
        snapshot['load_config']['useUnifiedKvCache'] = True
    with pytest.raises(LMStudioLifecycleBusy, match='changed'):
        manager.executor('user-load')
    manager.refresh_external_routes({'loaded': []})
    assert manager.configured_model_routes() == [] and manager.external_refresh_error is None
    manager.stop()
    assert sdk.unloads == [] and 'user-load' in sdk.models
