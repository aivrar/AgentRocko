"""A refused model call reports resource admission, without leaking diagnostics."""
import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.harness_application_services import build_harness_application_service_bindings
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from .test_harness_application_services import _context
from .test_model_harness_runtime import FakeExecutor


@pytest.mark.parametrize('stream', [False, True])
def test_occupied_provider_is_reported_without_starting_or_releasing_another_call(tmp_path, stream):
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    total = ResourceVector(1000, 0, 8, 0, 0, {}, provider_slots_by_provider={'test.provider': 1})
    phase = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'test.provider': 1})
    broker = GlobalResourceBroker(tmp_path/'resources.sqlite3', ResourceBudget(total, phase, empty))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test',
        phase_resources={name: phase for name in ('chat', 'worker', 'reviewer')})
    executor = FakeExecutor('test.provider', 'test-model', [], port=18001)
    held_request = governor.resource_request(executor,
        ModelRequest('occupied', (ModelMessage('user', 'existing work'),)),
        phase='chat', operation_id='held', workload_id='held')
    held = broker.admit(held_request, now_ns=held_request.submitted_at_ns)
    assert held.admitted
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'events.sqlite3'), executor,
        artifact_root=tmp_path/'artifacts', resource_governor=governor)
    registry = build_application_service_registry(build_harness_application_service_bindings(
        HarnessBootstrap(runtime, tmp_path), build_id='test', instance_id='test'))
    payload = {'action': 'invoke', 'session_id': 'caller', 'request_id': 'blocked',
        'messages': [{'role': 'user', 'content': 'independent review'}], 'stream': stream}
    if stream:
        response = registry.stream('models.inference', _context(), payload, lambda event: True)
    else:
        response = registry.invoke('models.inference', _context(), payload)
    assert not response.ok and response.status == 429
    assert response.error_code == 'models.inference.resource_not_admitted'
    assert 'resource admission' in response.error_message
    assert 'No provider call was started' in response.error_message
    assert not executor.requests
    assert broker.lease_view(held.receipt.lease_id).status == 'active'


def test_resource_feedback_does_not_expose_raw_provider_or_admission_text():
    from agent_rocko.harness_application_services import _translate
    private = 'secret-token /private/profile http://127.0.0.1:19001'
    refused = _translate(ModelProviderError('resource_not_admitted', private), prefix='models.inference')
    assert refused.status == 429 and private not in str(refused)
    unknown = _translate(ModelProviderError('unknown-private-code', private), prefix='models.inference')
    assert unknown.status == 503
    assert unknown.code == 'models.inference.provider_failed'
    assert private not in str(unknown) and 'unknown-private-code' not in str(unknown)
