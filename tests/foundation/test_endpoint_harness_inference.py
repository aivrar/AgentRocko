from types import SimpleNamespace

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.harness_application_services import build_harness_application_service_bindings
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from .test_harness_application_services import _context
from .test_model_harness_runtime import FakeExecutor, _runtime


def test_manual_explicit_route_uses_shared_receipts_and_rejects_route_rebinding(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, [])
    external = FakeExecutor('lmstudio', 'loaded-one', ['42'], port=1234)
    catalog = [{'route_ref': 'model-route:lmstudio/loaded-one', 'model': 'loaded-one'}]
    resolver = SimpleNamespace(resolve=lambda *args, **kwargs: external, configured_model_routes=lambda: catalog)
    registry = build_application_service_registry(build_harness_application_service_bindings(
        HarnessBootstrap(runtime, tmp_path), build_id='test', instance_id='test', model_route_resolver=resolver))
    payload = {'action': 'invoke', 'session_id': 'manual', 'request_id': 'exact-call',
               'route_ref': catalog[0]['route_ref'], 'messages': [{'role': 'user', 'content': '19+23'}]}
    first = registry.invoke('models.inference', _context(), payload)
    assert first.ok, first.error_message
    assert first.result['result']['content'] == '42'
    replay = registry.invoke('models.inference', _context(), payload)
    assert replay.ok and replay.result['replayed']
    assert not worker.requests and len(external.requests) == 1
    def unavailable(*args, **kwargs):
        raise AssertionError('Completed replay must not resolve an unloaded or replaced model')
    resolver.resolve = unavailable
    after_unload = registry.invoke('models.inference', _context(), payload)
    assert after_unload.ok and after_unload.result['replayed']
    assert after_unload.result['result']['requested_model'] == 'loaded-one'
    conflict = registry.invoke('models.inference', _context(), {**payload, 'route_ref':'endpoint:different'})
    assert not conflict.ok and 'conflict' in conflict.error_message
    models = registry.invoke('models.catalog', _context(), {})
    assert models.ok and any(m['id'] == payload['route_ref'] for m in models.result['models'])


def test_local_http_provider_uses_its_pool_bucket_instead_of_main_cli_bucket(tmp_path):
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    total = ResourceVector(1000, 0, 8, 0, 0, {}, provider_slots_by_provider={'lmstudio': 1, 'openai.codex-cli': 2})
    broker = GlobalResourceBroker(tmp_path/'broker.sqlite3', ResourceBudget(total, empty, empty))
    phase = ResourceVector(50, 0, 1, 0, 0, {}, provider_slots_by_provider={'openai.codex-cli': 1})
    governor = HarnessResourceGovernor(broker, owner_instance_id='qa', phase_resources={name:phase for name in ('chat','worker','reviewer')})
    executor = FakeExecutor('lmstudio', 'loaded', [], port=1234)
    request = governor.resource_request(executor, ModelRequest('local', (ModelMessage('user', 'hello'),)),
        phase='worker', operation_id='op', workload_id='work')
    assert request.requested.provider_slots_by_provider == {'lmstudio': 1}
    first = broker.admit(request, now_ns=request.submitted_at_ns)
    assert first.admitted
    second_request = governor.resource_request(executor, ModelRequest('local-2', (ModelMessage('user', 'hello'),)),
        phase='worker', operation_id='op', workload_id='work-2')
    assert not broker.admit(second_request, now_ns=second_request.submitted_at_ns).admitted


def test_api_context_guard_includes_tool_and_output_overhead_before_http():
    adapter = OpenAICompatibleModelAdapter(ModelRoute('lmstudio', 'http://127.0.0.1:1/v1', 'loaded'), context_tokens=4096)
    with pytest.raises(ModelProviderError) as failure:
        adapter.execute(ModelRequest('too-large', (ModelMessage('user', 'x'*20000),), max_output_tokens=512))
    assert failure.value.code == 'context_budget_exhausted'
