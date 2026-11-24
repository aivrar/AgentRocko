"""Unavailable external metadata ages out without acquiring unload ownership."""
import pytest

from .test_lm_studio_lifecycle import owned


@pytest.mark.parametrize('owned', [1], indirect=True)
def test_three_consecutive_observation_failures_withdraw_but_success_resets_count(owned):
    manager, sdk, broker = owned
    value = {'type': 'llm', 'modelKey': 'user-model', 'identifier': 'user-load',
             'instanceReference': 'first', 'context_length': 8192, 'load_config': {'contextLength': 8192}}
    def fail(**kwargs):
        raise TimeoutError('Fixture unavailable')
    sdk.inventory = sdk.loaded = fail
    manager.refresh_external_routes({'loaded': [value]})
    manager.refresh_external_routes()
    assert manager.configured_model_routes()
    manager.refresh_external_routes({'loaded': [value]})
    manager.refresh_external_routes()
    manager.refresh_external_routes()
    assert manager.configured_model_routes()
    manager.refresh_external_routes()
    assert not manager.configured_model_routes() and manager.external_refresh_error == 'TimeoutError'
    manager.stop()
    assert sdk.unloads == []
