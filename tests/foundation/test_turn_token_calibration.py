"""A conversation keeps its prepared token estimate through the adapter's admission."""
import io
import json
from dataclasses import replace

import pytest

from agent_rocko import model_request_context as context
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from agent_rocko.model_context_budget import history_room_bytes
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import ModelMessage, ModelRequest, OpenAICompatibleModelAdapter
from agent_rocko.model_route_switching import chat_context_rate, read_pin
from .test_chat_working_history_target import _tiny_history
from .test_mediated_context_rollover import _approve, _call, _registry, _request
from .test_mediated_tool_execution import _environment, _turn_runner
from .test_orchestrator_fabric import _ModelRouteResolver, _route_execution_fabric
from .test_prompt_calibration import isolated_calibration, teach


def install_transport(monkeypatch, responses):
    wire = []
    script = iter(responses)

    class Response(io.BytesIO):
        status = 200

        def getheader(self, name, default=None):
            return {"Content-Type": "application/json", "Content-Length": str(len(self.getbuffer()))}.get(
                name, default)

    class Connection:
        def request(self, method, path, body, headers):
            wire.append(body)

        def getresponse(self):
            content, call = next(script)
            message = {"content": content}
            if call is not None:
                message["tool_calls"] = [call.as_provider_dict()]
            return Response(json.dumps({"choices": [{"message": message,
                "finish_reason": "tool_calls" if call is not None else "stop"}]}).encode())

        def close(self):
            pass

    monkeypatch.setattr(HTTPExecutionControl, "connection", lambda *args, **kwargs: Connection())
    return wire


def estimated(body, rate):
    return context.estimate_http_context_tokens(body, json.loads(body)["max_tokens"], bytes_per_token=rate)


def test_direct_chat_packs_history_with_the_ratio_seen_by_admission(tmp_path, monkeypatch):
    fabric, _, worker, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({}))
    runtime = fabric.harness.runtime
    adapter = OpenAICompatibleModelAdapter(worker.route, context_tokens=16_384)
    teach(2.5, route=adapter.route)
    rate = context.route_bytes_per_token(adapter.route)
    monkeypatch.setattr(runtime, "worker", adapter)
    monkeypatch.setattr(runtime, "_quote_memory", lambda *args: (None, None))
    monkeypatch.setattr(fabric, "_mediated_chat_available", lambda capsule: False)
    capsule = fabric._retained_capsule("rocko")
    runtime._ensure_session(capsule.session)
    _tiny_history(fabric.event_store, 65, session=capsule.session, padding=550)
    ceilings = []
    original_projector = runtime._chat_context_projector

    def projector(*args, **kwargs):
        value = original_projector(*args, **kwargs)
        ceilings.append(value.max_bytes)
        return value

    monkeypatch.setattr(runtime, "_chat_context_projector", projector)
    execute = adapter.execute

    def tighten(request, **kwargs):
        teach(1.5, route=adapter.route)
        assert context.route_bytes_per_token(adapter.route) == rate
        return execute(request, **kwargs)

    monkeypatch.setattr(adapter, "execute", tighten)
    wire = install_transport(monkeypatch, [("Finished.", None)])
    result = fabric.chat(capsule_id="rocko", request_id="direct-frozen", prompt="What changed?")
    assert result["status"] == "completed"
    assert len(wire) == 1 and estimated(wire[0], rate) <= adapter.context_tokens
    assert estimated(wire[0], context.route_bytes_per_token(adapter.route)) > adapter.context_tokens
    rows = fabric.event_store.read_correlation(session_stream_id(capsule.session), "direct-frozen")
    routing = next(row.payload for row in rows if row.event_type == "model.execution.routing-bound")
    projected = routing["context_receipt"]["projected_bytes"]
    assert 0 < projected <= ceilings[-1]
    assert read_pin(fabric, capsule, "direct-frozen")["executor"]["bytes_per_token"] == rate


def test_direct_adapter_accepts_history_at_the_exact_frozen_cap(tmp_path, monkeypatch):
    fabric, _, worker, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({}))
    adapter = OpenAICompatibleModelAdapter(worker.route, context_tokens=8192)
    teach(2.5, route=adapter.route)
    monkeypatch.setattr(context, "streams", lambda route: True)
    rate = context.route_bytes_per_token(adapter.route)
    wire = install_transport(monkeypatch, [("Finished.", None)])
    capsule = fabric._retained_capsule("rocko")
    with chat_context_rate(fabric, capsule, "exact-cap", adapter):
        output = 512
        skeleton = ModelRequest("exact-cap", (ModelMessage("user", "x"),), max_output_tokens=output, stream=False)
        envelope = len(context.packing_http_body(adapter.route, skeleton)) - 1
        room = history_room_bytes(adapter, output_tokens=output, instruction_bytes=envelope, tool_bytes=0)
        item = ModelRequest("exact-cap", (ModelMessage("user", "x" * room),), max_output_tokens=output, stream=False)
        teach(1.5, route=adapter.route)
        assert adapter.execute(item).content == "Finished."
    assert json.loads(wire[0])["stream_options"] == {"include_usage": True}
    assert estimated(wire[0], rate) == adapter.context_tokens
    assert estimated(wire[0], context.route_bytes_per_token(adapter.route)) > adapter.context_tokens


def test_mediated_adapter_accepts_history_at_the_exact_frozen_cap(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    adapter = OpenAICompatibleModelAdapter(env.binding.route, context_tokens=8192)
    teach(2.5, route=adapter.route)
    monkeypatch.setattr(context, "streams", lambda route: True)
    rate = context.route_bytes_per_token(adapter.route)
    wire = install_transport(monkeypatch, [("Finished.", None)])
    runner, _ = _turn_runner(env, adapter, _registry(lambda *_: pytest.fail("unexpected tool call")))
    runner._initialize_context_policy = lambda *_: 1  # Use the envelope without execution-status cues.
    skeleton = ModelRequest("mediated-cap", (ModelMessage("user", "x"),), max_output_tokens=512, stream=False)
    envelope = len(context.packing_http_body(adapter.route, replace(skeleton, tools=runner.catalog.definitions))) - 1
    room = history_room_bytes(adapter, output_tokens=512, instruction_bytes=envelope, tool_bytes=0)
    request = ModelRequest("mediated-cap", (ModelMessage("user", "x" * room),), max_output_tokens=512, stream=False)
    execute = adapter.execute

    def tighten(item, **kwargs):
        teach(1.5, route=adapter.route)
        return execute(item, **kwargs)

    monkeypatch.setattr(adapter, "execute", tighten)
    assert runner.run(request).final_result.content == "Finished."
    assert json.loads(wire[0])["stream_options"] == {"include_usage": True}
    assert estimated(wire[0], rate) == adapter.context_tokens
    assert estimated(wire[0], context.route_bytes_per_token(adapter.route)) > adapter.context_tokens


def test_dense_mediated_history_rollover_uses_frozen_admission(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    adapter = OpenAICompatibleModelAdapter(env.binding.route, context_tokens=8192)
    teach(2.5, route=adapter.route)
    rate = context.route_bytes_per_token(adapter.route)

    def evidence(_ctx, args):
        teach(1.5, route=adapter.route)
        assert context.route_bytes_per_token(adapter.route) == rate
        return {"retained_evidence": "x" * 9000, "source": args["value"]}

    wire = install_transport(monkeypatch, [("", _call(1)), ("", _call(2)), ("Finished.", None)])
    runner, _ = _turn_runner(env, adapter, _registry(evidence))
    request = _request("dense-rollover")
    outcome = runner.run(request)
    assert outcome.turn_count == 3
    events = runner._events(request.request_id)
    assert any(row.event_type == ROLLOVER_EVENT for row in events)
    assert all(estimated(body, rate) <= adapter.context_tokens for body in wire)
    assert estimated(wire[-1], rate) > adapter.context_tokens * 0.64
    assert estimated(wire[-1], context.route_bytes_per_token(adapter.route)) > adapter.context_tokens


def test_sparse_mediated_history_uses_extra_room(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    adapter = OpenAICompatibleModelAdapter(env.binding.route, context_tokens=8192)
    for _ in range(3):
        teach(4, route=adapter.route)
    rate = context.route_bytes_per_token(adapter.route)
    evidence = "s" * 20_500
    monkeypatch.setattr(context, "streams", lambda route: True)
    wire = install_transport(monkeypatch, [("", _call(1)), ("Finished.", None)])
    runner, _ = _turn_runner(env, adapter, _registry(lambda *_: {"extra_evidence": evidence}))
    outcome = runner.run(_request("sparse-room"))
    assert outcome.turn_count == 2
    assert evidence in wire[-1].decode()
    assert json.loads(wire[-1])["stream_options"] == {"include_usage": True}
    assert estimated(wire[-1], 3) > adapter.context_tokens
    assert all(estimated(body, rate) <= adapter.context_tokens for body in wire)


@pytest.mark.parametrize("calibrated", [False, True])
def test_mediated_resume_keeps_the_prepared_ratio(tmp_path, monkeypatch, calibrated):
    env = _environment(tmp_path)
    adapter = OpenAICompatibleModelAdapter(env.binding.route, context_tokens=16_384)
    if calibrated:
        teach(2.5, route=adapter.route)
    rate = context.route_bytes_per_token(adapter.route)
    registry = _registry(lambda *_: {"approved_evidence": "p" * 12_000}, effect="external_effect")
    monkeypatch.setattr(context, "streams", lambda route: True)
    wire = install_transport(monkeypatch, [("", _call(1)), ("Finished.", None)])
    request = _request("resume-ratio")
    runner, executor = _turn_runner(env, adapter, registry)
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    saved = next(e.payload for e in runner._events(request.request_id)
                 if e.event_type == "mediated_model_turn.budget_started")
    if calibrated:
        assert saved["bytes_per_token"] == rate
    else:
        assert "bytes_per_token" not in saved
    before = next(e for e in runner._events(request.request_id)
                  if e.event_type == "mediated_model_turn.model_prepared").payload["request_sha256"]
    assert json.loads(wire[0])["stream"] is True
    context._learn_stream_refusal(adapter.route)
    teach(1, route=adapter.route)
    _approve(executor, env, pending.value, 1)
    runner, _ = _turn_runner(env, adapter, registry)
    execute = adapter.execute

    def verify_frozen(item, **kwargs):
        assert context.route_bytes_per_token(adapter.route) == rate
        return execute(item, **kwargs)

    monkeypatch.setattr(adapter, "execute", verify_frozen)
    assert runner.run(request).turn_count == 2
    assert len(wire) == 2
    assert json.loads(wire[-1])["stream"] is False
    after = next(e for e in runner._events(request.request_id)
                 if e.event_type == "mediated_model_turn.model_prepared").payload["request_sha256"]
    assert after == before
    assert estimated(wire[-1], rate) <= adapter.context_tokens
    assert context.route_bytes_per_token(adapter.route) == 1.5
    assert runner.run(request).replayed and len(wire) == 2


def test_repository_worker_and_reviewer_keep_the_packing_rate(tmp_path, monkeypatch):
    from .test_model_harness_runtime import _repository, _runtime, _session

    runtime, worker, reviewer = _runtime(tmp_path, ["The sample contains durable evidence."])
    for executor in (worker, reviewer):
        teach(2.5, route=executor.route)
        execute = executor.execute

        def checked(item, *, target=executor, original=execute, **kwargs):
            assert context.route_bytes_per_token(target.route) == 2.25
            return original(item, **kwargs)

        monkeypatch.setattr(executor, "execute", checked)
    routed = runtime._routed_prompt

    def tighten(phase, executor, *args, **kwargs):
        result = routed(phase, executor, *args, **kwargs)
        teach(1, route=executor.route)
        return result

    monkeypatch.setattr(runtime, "_routed_prompt", tighten)
    outcome = runtime.analyze_repository(_session(), operation_id="calibrated-analysis",
        request_id="calibrated-analysis", objective="Analyze the sample", repository_root=_repository(tmp_path),
        inspection_paths=("sample.txt",), start=True)
    assert outcome.status == "completed"
    assert all(context.route_bytes_per_token(executor.route) == 1.5 for executor in (worker, reviewer))
