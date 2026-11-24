"""Model-tool inference uses a distinct bounded worker admission, not another chat."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_application_services import build_harness_application_service_bindings
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from .test_harness_application_services import _context
from .test_model_harness_runtime import FakeExecutor


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('worker_busy', [False, True])
def test_nested_inference_admits_worker_while_preserving_foreground_and_replay(tmp_path, stream, worker_busy):
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    # Room for the chat and one worker, so the undelegated call has nothing to borrow.
    total = ResourceVector(150, 0, 8, 0, 0, {}, provider_slots_by_provider={'lead': 1, 'checker': 1})
    chat = ResourceVector(100, 0, 1, 0, 0, {}, provider_slots_by_provider={'lead': 1})
    worker = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'checker': 1})
    broker = GlobalResourceBroker(tmp_path/'resources.sqlite3', ResourceBudget(total, chat, empty))
    governor = HarnessResourceGovernor(broker, owner_instance_id='test',
        phase_resources={'chat': chat, 'worker': worker, 'reviewer': worker})
    lead = FakeExecutor('lead', 'lead-model', [], port=18001)
    checker = FakeExecutor('checker', 'checker-model', ['supported'], port=18002)
    parent = governor.resource_request(lead, ModelRequest('parent', (ModelMessage('user', 'work'),)),
        phase='chat', operation_id='parent', workload_id='parent')
    held = broker.admit(parent, now_ns=parent.submitted_at_ns)
    assert held.admitted
    store = HarnessEventStore(tmp_path/'events.sqlite3')
    runtime = ModelHarnessRuntime(store, lead, artifact_root=tmp_path/'artifacts', resource_governor=governor)
    resolver = SimpleNamespace(resolve=lambda *a, **k: checker, configured_model_routes=lambda: [])
    registry = build_application_service_registry(build_harness_application_service_bindings(
        HarnessBootstrap(runtime, tmp_path), build_id='test', instance_id='test', model_route_resolver=resolver))
    base = {'action': 'invoke', 'route_ref': 'model-route:reviewer', 'session_id': 'review',
        'messages': [{'role': 'user', 'content': 'Check this exact evidence'}], 'stream': stream}
    manual = registry.invoke('models.inference', _context(), {**base, 'request_id': 'manual', 'stream': False})
    assert not manual.ok and manual.error_code == 'models.inference.resource_not_admitted'
    ctx = ApplicationServiceContext('tool-request', _context().principal, operation_id='parent',
        mediated_workload_id='parent', mediated_lease_id=held.receipt.lease_id,
        mediated_fencing_token=held.receipt.fencing_token)
    if worker_busy:
        other_request = governor.resource_request(checker, ModelRequest('other-worker', (ModelMessage('user', 'busy'),)),
            phase='worker', operation_id='other-worker', workload_id='other-worker')
        other = broker.admit(other_request, now_ns=other_request.submitted_at_ns)
        assert other.admitted
    request = {**base, 'request_id': 'delegated'}
    result = (registry.stream('models.inference', ctx, request, lambda event: True) if stream else
              registry.invoke('models.inference', ctx, request))
    if worker_busy:
        assert not result.ok and result.error_code == 'models.inference.resource_not_admitted'
        assert not checker.requests and not lead.requests
        assert broker.lease_view(held.receipt.lease_id).status == 'active'
        assert broker.lease_view(other.receipt.lease_id).status == 'active'
        return
    assert result.ok, result.error_message
    assert result.result['result']['content'] == 'supported'
    assert len(checker.requests) == 1 and not lead.requests
    assert broker.lease_view(held.receipt.lease_id).status == 'active'
    assert len(broker.active_leases()) == 1
    session = SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, 'agent_rocko', 'test', 'test', 'review')
    accepted = [e for e in store.read_stream(session_stream_id(session))
        if e.event_type == 'model.inference.accepted' and e.correlation_id == 'delegated']
    assert len(accepted) == 1 and accepted[0].payload['resource_phase'] == 'worker'
    def unavailable(*args, **kwargs):
        raise AssertionError('Completed replay must not resolve or contact the checker')
    resolver.resolve = unavailable
    replay = (registry.stream('models.inference', _context(), request, lambda event: True) if stream else
              registry.invoke('models.inference', _context(), request))
    assert replay.ok and replay.result['replayed']
    assert len(checker.requests) == 1


def test_public_payload_cannot_select_its_admission_phase(tmp_path):
    from .test_harness_application_services import _registry
    registry, worker = _registry(tmp_path, [])
    result = registry.invoke('models.inference', _context(), {'action': 'invoke', 'session_id': 'x',
        'request_id': 'injected', 'messages': [{'role': 'user', 'content': 'hello'}], 'resource_phase': 'worker'})
    assert not result.ok and result.error_code == 'harness.invalid_request'
    assert not worker.requests


def test_completed_default_route_replay_survives_the_new_delegated_admission(tmp_path):
    from .test_harness_application_services import _registry
    registry, worker = _registry(tmp_path, ['saved result'])
    request = {'action': 'invoke', 'session_id': 'saved', 'request_id': 'original',
        'messages': [{'role': 'user', 'content': 'original task'}]}
    first = registry.invoke('models.inference', _context(), request)
    assert first.ok and not first.result['replayed']
    mediated = ApplicationServiceContext('replay', _context().principal, operation_id='parent',
        mediated_workload_id='parent', mediated_lease_id='parent-lease', mediated_fencing_token=1)
    replay = registry.invoke('models.inference', mediated, request)
    assert replay.ok and replay.result['replayed']
    assert replay.result['result'] == first.result['result']
    assert len(worker.requests) == 1
    changed = registry.invoke('models.inference', mediated,
        {**request, 'messages': [{'role': 'user', 'content': 'changed task'}]})
    assert not changed.ok and len(worker.requests) == 1
