"""Optional counter cannot own a load, slot, stale count or generation effect."""
from dataclasses import replace
import json
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_contracts import InferenceModelLaunchConfiguration, LlamaCppEngineOptions, ProductArtifactBinding
from agent_rocko.inference_model_fleet import InferenceModelFleetBusy
from agent_rocko.model_context_budget import CountedRequestBudget
from agent_rocko.model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest, ModelRoute
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition
from agent_rocko.native_prompt_count import QUALIFIED_LLAMA_COUNTERS, count_native_prompt
from agent_rocko.on_demand_models import OnDemandModels
from .test_inference_model_fleet import _composition, _configuration, _manager, _ready_record
from .test_on_demand_models import Fleet, save


def request():
    return ModelRequest('counter', (
        ModelMessage('system', 'Keep Unicode caf\u00e9 and complete tool history.'),
        ModelMessage('user', 'Read the result.'),
        ModelMessage('assistant', '', (ModelToolCall('one', 'read', {'name': 'source'}),)),
        ModelMessage('tool', 'exact content\\\n' * 100, tool_call_id='one')),
        max_output_tokens=512, tools=(ModelToolDefinition('read', 'Read source', {
            'type': 'object', 'properties': {'name': {'type': 'string', 'maxLength': 8000}},
            'required': ['name'], 'additionalProperties': False}, strict=False),))


@pytest.mark.parametrize('reply,status,expected', [
    ({'input_tokens': 302}, 200, 302), ({'input_tokens': True}, 200, None),
    ({'input_tokens': -1}, 200, None), ({'input_tokens': 2_097_153}, 200, None),
    ({'tokens': 302}, 200, None), ([], 200, None), ('bad-json', 200, None),
    ({'input_tokens': 302}, 404, None), ({'input_tokens': 302}, 501, None)])
def test_exact_wire_request_and_malformed_or_unsupported_fallback(monkeypatch, reply, status, expected):
    route = ModelRoute('agent-rocko-local', 'http://127.0.0.1:18561/v1', 'owned', 'local_only')
    candidate = request()
    calls = []
    raw = json.dumps(reply).encode() if reply != 'bad-json' else b'not json'
    class Connection:
        def request(self, method, path, **kwargs):
            calls.append((method, path, kwargs))
        def getresponse(self):
            return SimpleNamespace(status=status, read=lambda limit: raw[:limit])
        def close(self):
            calls.append('closed')
    monkeypatch.setattr(HTTPExecutionControl, 'connection', lambda *a, **k: Connection())
    assert count_native_prompt(route, candidate) == expected
    assert calls[0][0:2] == ('POST', '/v1/chat/completions/input_tokens')
    assert calls[0][2]['body'] == encode_http_model_request(route, candidate)
    assert calls[-1] == 'closed'


def test_timeout_retains_estimate_but_user_cancellation_escapes(monkeypatch):
    route = ModelRoute('agent-rocko-local', 'http://127.0.0.1:18561/v1', 'owned', 'local_only')
    cancel = threading.Event()
    def connection(control, *args, **kwargs):
        assert control.deadline - time.monotonic() <= 5
        raise HTTPExecutionStopped('timeout')
    monkeypatch.setattr(HTTPExecutionControl, 'connection', connection)
    assert count_native_prompt(route, request(), timeout_seconds=500) is None
    cancel.set()
    with pytest.raises(ModelExecutionCancelled):
        count_native_prompt(route, request(), cancellation=cancel)


def fleet_fixture(tmp_path, monkeypatch):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = replace(_configuration(18561), engine='llama_cpp', runtime_build='stock',
        preset_ref='local.llama-cpp-stock-next', model_binding=ProductArtifactBinding(artifact_id='sha256:'+'3'*64),
        engine_options=LlamaCppEngineOptions(tool_template=True, reasoning='off'))
    record = _ready_record(config)
    runtime, model = next(iter(QUALIFIED_LLAMA_COUNTERS))
    record.update(runtime_identity_sha256=runtime, model_content_identity_sha256=model)
    monkeypatch.setattr(manager, '_record_for_route', lambda _: record)
    monkeypatch.setattr(manager, '_get_record', lambda _: record)
    monkeypatch.setattr(manager, 'status', lambda *a, **k: {
        'published': True, 'worker_generation': record['worker_generation'],
        'configuration_sha256': config.semantic_sha256, 'request_context_tokens': config.request_context_tokens})
    manager._supervisors[config.instance_id] = object()
    return manager, record, manager.execution_binding(config.route_ref)


def test_counter_is_generation_and_owner_fenced_and_has_no_slot_or_idle_effect(tmp_path, monkeypatch):
    import agent_rocko.native_prompt_count as native
    manager, record, binding = fleet_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(native, 'count_native_prompt', lambda *a, **k: 302)
    assert manager.supports_prompt_token_count(binding)
    # Packing cannot block the global fleet lock behind any durable read.
    monkeypatch.setattr(manager, 'status', lambda *a, **k: pytest.fail('counter status I/O'))
    monkeypatch.setattr(manager, '_record_for_route', lambda *a: pytest.fail('counter route scan'))
    assert manager.measure_prompt_tokens(binding, request()) == 302
    assert not manager._route_slots and not manager._active_invocations_by_instance
    assert not manager._last_inference_activity and not manager._pending_prompt_counts
    def change(*args, **kwargs):
        manager._supervisors[binding.instance_id] = object()
        return 302
    monkeypatch.setattr(native, 'count_native_prompt', change)
    assert manager.measure_prompt_tokens(binding, request()) is None
    record['worker_generation'] += 1
    with manager._lock:
        manager._remember_prompt_counter_binding(replace(binding, worker_generation=2), record,
            InferenceModelLaunchConfiguration.from_dict(record['configuration']))
    assert not manager.supports_prompt_token_count(binding)
    assert manager.measure_prompt_tokens(binding, request()) is None


def test_release_interrupts_counter_but_does_not_hide_a_real_active_generation(tmp_path, monkeypatch):
    import agent_rocko.native_prompt_count as native
    manager, record, binding = fleet_fixture(tmp_path, monkeypatch)
    entered = threading.Event()
    ended = []
    def count(*args, cancellation, **kwargs):
        entered.set()
        deadline = time.monotonic()+2
        while not cancellation.is_set() and time.monotonic() < deadline:
            time.sleep(.005)
        assert cancellation.is_set()
        raise ModelExecutionCancelled()
    monkeypatch.setattr(native, 'count_native_prompt', count)
    thread = threading.Thread(target=lambda: ended.append(manager.measure_prompt_tokens(binding, request())))
    thread.start()
    assert entered.wait(1)
    manager._active_invocations_by_instance[binding.instance_id] = 1
    with pytest.raises(InferenceModelFleetBusy, match='active invocations'):
        with manager._release_admission_drain(binding.instance_id):
            pytest.fail('counter pending must not conceal an executing model call')
    thread.join(2)
    assert not thread.is_alive() and ended == [None] and not manager._pending_prompt_counts
    manager._active_invocations_by_instance.clear()
    with manager._release_admission_drain(binding.instance_id):
        assert manager.measure_prompt_tokens(binding, request()) is None


def test_unqualified_model_or_template_never_calls_counter(tmp_path, monkeypatch):
    import agent_rocko.native_prompt_count as native
    manager, record, binding = fleet_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(native, 'count_native_prompt', lambda *a, **k: pytest.fail('unqualified count'))
    record['model_content_identity_sha256'] = 'a'*64
    manager.execution_binding(binding.route_ref)
    assert not manager.supports_prompt_token_count(binding)
    assert manager.measure_prompt_tokens(binding, request()) is None


def test_stalled_http_counter_is_cancelled_promptly_by_release(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from .test_inference_model_fleet import _port
    entered = threading.Event(); done = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            entered.set()
            done.wait(2)  # Deliberately stall getresponse, not a fake cancellation.
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', _port()), Handler)
    serving = threading.Thread(target=lambda: server.serve_forever(poll_interval=.02), daemon=True)
    serving.start()
    manager, record, binding = fleet_fixture(tmp_path, monkeypatch)
    binding = replace(binding, route=replace(binding.route, endpoint=f'http://127.0.0.1:{server.server_port}/v1'))
    with manager._lock:
        manager._remember_prompt_counter_binding(binding, record,
            InferenceModelLaunchConfiguration.from_dict(record['configuration']))
    counts = []
    counter = threading.Thread(target=lambda: counts.append(manager.measure_prompt_tokens(binding, request())))
    try:
        counter.start(); assert entered.wait(1)
        started = time.monotonic()
        with manager._release_admission_drain(binding.instance_id):
            assert not manager._pending_prompt_counts
        counter.join(1)
        assert time.monotonic()-started < 1 and not counter.is_alive() and counts == [None]
    finally:
        done.set(); server.shutdown(); server.server_close(); serving.join(1); counter.join(1)


def test_memo_refuses_identity_change_during_or_between_reads():
    route = ModelRoute('agent-rocko-local', 'http://127.0.0.1:18561/v1', 'owned', 'local_only')
    executor = SimpleNamespace(route=route, context_tokens=8192, supports_prompt_token_count=True,
        prompt_counter_identity=('model', 1), measure_prompt_tokens=lambda *a, **k: 302)
    budget = CountedRequestBudget(executor)
    assert budget.count(request()) == 302
    executor.prompt_counter_identity = ('model', 2)
    with pytest.raises(ModelProviderError, match='model changed'):
        budget.count(request())
    budget = CountedRequestBudget(executor)
    def changed(*a, **k):
        executor.prompt_counter_identity = ('model', 3)
        return 302
    executor.measure_prompt_tokens = changed
    with pytest.raises(ModelProviderError, match='during measurement'):
        budget.count(request())


def test_on_demand_counter_does_not_load_wait_claim_slot_or_refresh_activity(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)['route_ref']
    executor = manager.executor(ref, 'one', 'turn')
    assert not executor.supports_prompt_token_count
    assert executor.measure_prompt_tokens(request()) is None and fleet.loads == 0
    cancelled = threading.Event(); cancelled.set()
    with pytest.raises(ModelExecutionCancelled):
        executor.measure_prompt_tokens(request(), cancellation=cancelled)
    state = {'record': executor.record, 'lock': threading.RLock(), 'active': 1,
        'last': 123., 'instance': 'model', 'executor': SimpleNamespace(
            supports_prompt_token_count=True, prompt_counter_identity=('model', 1),
            measure_prompt_tokens=lambda *a, **k: 302)}
    manager._routes[ref] = state
    assert executor.supports_prompt_token_count
    assert executor.measure_prompt_tokens(request()) == 302
    assert state['active'] == 1 and state['last'] == 123. and fleet.loads == 0
    ready = threading.Event(); release = threading.Event()
    def loading():
        with state['lock']:
            ready.set(); release.wait(2)
    thread = threading.Thread(target=loading); thread.start(); assert ready.wait(1)
    try:
        started = time.monotonic()
        assert executor.measure_prompt_tokens(request()) is None
        assert time.monotonic()-started < .2
    finally:
        release.set(); thread.join(2)
