"""Resource admission failures reach the user without weakening load checks."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.inference_model_worker import InferenceModelWorkerUnavailable
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_application_services import _catalog, _context, _ModelFleetManager


@pytest.mark.parametrize('known', [True, False])
def test_native_load_admission_reason_is_preserved_but_unknown_failure_is_private(tmp_path, known):
    manager = _ModelFleetManager()
    calls = []
    def failed(configuration, **kwargs):
        calls.append((configuration, kwargs))
        if known:
            raise InferenceModelWorkerUnavailable('model resource admission was rejected: insufficient_resources')
        raise RuntimeError('private diagnostic must not be returned')
    manager.load = failed
    authority = OptionalComponentStateAuthority(tmp_path / 'state', catalog=_catalog())
    fleet = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    with pytest.raises(ApplicationServiceError) as caught:
        fleet.handler(_context('models:manage'), {'action': 'load',
            'configuration': manager.configuration.as_dict(), 'reviewed_plan_sha256': 'a' * 64,
            'idempotency_key': 'test-load', 'confirmed': True})
    assert len(calls) == 1 and calls[0][1]['confirmed'] is True
    assert caught.value.code == ('models.fleet.route_unavailable' if known else 'models.fleet.operation_failed')
    if known:
        assert 'insufficient_resources' in str(caught.value)
    else:
        assert 'private diagnostic' not in str(caught.value)
