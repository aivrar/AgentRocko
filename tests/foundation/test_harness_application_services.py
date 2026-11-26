from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.harness_application_services import (
    build_harness_application_service_bindings,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetInvocation,
    InferenceModelFleetRouteNotFound,
)
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import (
    ModelExecutionResult,
    ModelRoute,
    ModelStreamEvent,
)


class _Executor:
    def __init__(self, provider_id: str, outputs: list[str], *, port: int) -> None:
        self.route = ModelRoute(
            provider_id,
            f"http://127.0.0.1:{port}/v1",
            f"{provider_id}-model",
        )
        self.outputs = outputs
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        output = self.outputs.pop(0)
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta=output))
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=0.5 if request.stream else None,
            stream_event_count=1 if request.stream else 0,
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
        )


class _Fleet:
    def __init__(self, *, busy: bool = False) -> None:
        self.busy = busy
        self.requests = []

    def infer(
        self,
        route_ref,
        request,
        *,
        idempotency_scope,
        cancellation=None,
        on_stream_event=None,
    ):
        if route_ref != "local.fleet-one":
            raise InferenceModelFleetRouteNotFound(route_ref)
        if self.busy:
            raise InferenceModelFleetBusy("route capacity is occupied")
        self.requests.append((route_ref, request, idempotency_scope, cancellation))
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta="fleet"))
        return InferenceModelFleetInvocation(
            ModelExecutionResult(
                request_id=request.request_id,
                provider_id="agent-rocko-local",
                endpoint_origin="http://127.0.0.1:19101",
                requested_model="fleet-model",
                observed_model="fleet-model",
                privacy="local_only",
                content="fleet response",
                finish_reason="stop",
                usage=None,
                started_at_ns=1,
                completed_at_ns=2,
                latency_ms=1,
                time_to_first_token_ms=0.5 if request.stream else None,
                stream_event_count=1 if request.stream else 0,
                response_sha256=hashlib.sha256(b"fleet response").hexdigest(),
            ),
            replayed=False,
        )

    def configured_model_routes(self):
        return (
            {
                "route_ref": "local.fleet-one",
                "provider_id": "agent-rocko-local",
                "model": "fleet-model",
                "privacy": "local",
                "capacity": 1,
            },
        )

    def list_status(self):
        return (
            {
                "instance_id": "fleet-one",
                "route_ref": "local.fleet-one",
                "state": "ready",
                "published": True,
                "private_endpoint_exposed": False,
            },
        )


class _EmptyFleet(_Fleet):
    def configured_model_routes(self):
        return ()

    def list_status(self):
        return ()


def _registry(root: Path, outputs: list[str]):
    repository = root / "repository"
    repository.mkdir()
    (repository / "sample.txt").write_text("evidence", encoding="utf-8")
    worker = _Executor("worker.test", outputs, port=18001)
    reviewer = _Executor(
        "reviewer.test",
        [json.dumps({
            "verdict": "approved", "summary": "verified",
            "evidence_sha256": [hashlib.sha256(b"analysis result").hexdigest()],
            "blocking_findings": [],
        })],
        port=18002,
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(root / "events.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=root / "artifacts",
    )
    bootstrap = HarnessBootstrap(runtime, repository)
    bindings = build_harness_application_service_bindings(
        bootstrap,
        build_id="build-1",
        instance_id="instance-1",
    )
    return build_application_service_registry(bindings), worker


def _context(request_id: str = "remote-request") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id,
        ApplicationPrincipal.internal(
            "operator",
            (
                "harness:chat",
                "harness:operate",
                "models:invoke",
                "models:manage",
            ),
        ),
    )


@pytest.mark.parametrize('route_ref',['endpoint:external','model-route:on-demand/test-setup'])
def test_standalone_external_inference_replays_without_a_default_chat_worker(tmp_path,route_ref):
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver

    executor = _Executor("external.test", ["external answer"], port=18004)
    executor.context_tokens = 32768
    class Pool:
        resolvable = True
        def configured_model_routes(self):
            return [{"route_ref": route_ref, "model": "external.test"}]
        def model_route_display_metadata(self):
            return {route_ref:{"display_name":"Friendly model", "reasoning_effort":"high"}}
        def executor(self, selected_ref, *scope):
            assert selected_ref == route_ref
            if route_ref.startswith('model-route:on-demand/'):
                assert scope == ('manual-inference','request-1')
            assert self.resolvable, "A completed request must not resolve its provider again"
            return executor

    resolver = ProductionModelRouteExecutionResolver(None, None)
    pool=Pool()
    if route_ref.startswith('model-route:on-demand/'):
        resolver.on_demand=pool
    else:
        resolver.endpoint_pool=pool
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"), None)
    registry = build_application_service_registry(build_harness_application_service_bindings(
        None, build_id="build", instance_id="instance", model_route_resolver=resolver,
        inference_runtime=runtime,
    ))
    payload = {"action": "invoke", "route_ref": route_ref,
               "session_id": "standalone", "request_id": "request-1",
               "messages": [{"role": "user", "content": "hello"}], "max_output_tokens": 64}
    catalog = registry.invoke("models.catalog", _context("catalog"), {})
    assert catalog.ok
    assert [row["id"] for row in catalog.result["models"]] == [route_ref]
    assert catalog.result["models"][0]["display_name"] == "Friendly model"
    assert catalog.result["models"][0]["reasoning_effort"] == "high"
    first = registry.invoke("models.inference", _context("first"), payload)
    assert first.ok, first.as_dict()
    assert first.result["result"]["content"] == "external answer"
    pool.resolvable = False
    replay = registry.invoke("models.inference", _context("replay"), payload)
    assert replay.ok and replay.result["replayed"] is True
    assert len(executor.requests) == 1
    assert [m.as_dict() for m in executor.requests[0].messages] == payload['messages']
    changed = registry.invoke("models.inference", _context("changed"),
        payload | {"messages": [{"role": "user", "content": "different"}]})
    assert not changed.ok
    assert registry.invoke("harness.chat", _context("chat"), {"session_id": "s", "request_id": "c", "prompt": "hello"}).status != 200


def test_chat_and_inference_use_native_harness_without_private_endpoint_leak(
    tmp_path: Path,
):
    registry, worker = _registry(tmp_path, ["chat response", "inference response"])

    chat = registry.invoke(
        "harness.chat",
        _context("remote-chat"),
        {
            "session_id": "session-1",
            "request_id": "chat-1",
            "prompt": "hello",
            "stream": False,
        },
    )
    inference_payload = {
        "action": "invoke",
        "session_id": "session-1",
        "request_id": "inference-1",
        "messages": [{"role": "user", "content": "return ready"}],
        "stream": False,
    }
    inference = registry.invoke(
        "models.inference", _context("remote-inference"), inference_payload
    )
    replay = registry.invoke(
        "models.inference", _context("remote-inference-replay"), inference_payload
    )

    assert chat.ok and chat.result["result"]["content"] == "chat response"
    assert inference.ok and inference.result["result"]["content"] == (
        "inference response"
    )
    assert inference.result["result"]["endpoint_origin"] is None
    assert inference.result["result"]["private_fields_redacted"] == 1
    assert replay.ok and replay.result["replayed"] is True
    assert len(worker.requests) == 2

    conflict = registry.invoke(
        "models.inference",
        _context("remote-inference-conflict"),
        inference_payload | {"messages": [{"role": "user", "content": "different"}]},
    )
    assert conflict.status == 409
    assert conflict.error_code == "models.inference.request_rejected"


def test_inference_stream_and_model_status_are_bounded_and_truthful(tmp_path: Path):
    registry, _worker = _registry(tmp_path, ["stream response"])
    events = []

    result = registry.stream(
        "models.inference",
        _context("remote-stream"),
        {
            "action": "invoke",
            "session_id": "session-stream",
            "request_id": "inference-stream",
            "messages": [{"role": "user", "content": "stream"}],
            "stream": True,
        },
        lambda event: events.append(event.as_dict()) or True,
    )
    status = registry.invoke("models.manage", _context("model-status"), {})
    catalog = registry.invoke("models.catalog", _context("model-catalog"), {})
    rejected = registry.invoke(
        "models.manage", _context("model-load"), {"action": "load"}
    )

    assert result.ok
    assert [event["sequence"] for event in events] == [1, 2, 3]
    assert events[0]["data"]["activity"]["status"] == "running"
    assert events[2]["data"]["activity"]["status"] == "completed"
    assert events[1:2] == [
        {
            "sequence": 2,
            "event_type": "content.delta",
            "data": {
                "delta": "stream response",
                "observed_model": None,
                "finish_reason": None,
            },
        }
    ]
    assert status.ok
    assert catalog.ok
    assert [dict(item) for item in catalog.result["models"]] == [
        {
            "id": "agent-rocko.default",
            "object": "model",
            "created": 0,
            "owned_by": "agent-rocko",
            "route_kind": "canonical",
            "route_ref": None,
            "served_model": "worker.test-model",
        }
    ]
    assert status.result["provider"]["endpoint_private"] is True
    assert "endpoint" not in status.result["provider"]
    assert rejected.status == 409
    assert rejected.error_code == "models.native_contract_required"


def test_fleet_route_is_remotely_invokable_without_fixed_harness():
    fleet = _Fleet()
    registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None,
            build_id="build-1",
            instance_id="instance-1",
            model_fleet_manager=fleet,
        )
    )
    payload = {
        "action": "invoke",
        "route_ref": "local.fleet-one",
        "session_id": "session-fleet",
        "request_id": "inference-fleet",
        "messages": [{"role": "user", "content": "respond"}],
        "stream": False,
    }

    result = registry.invoke(
        "models.inference", _context("remote-fleet"), payload
    )
    status = registry.invoke("models.manage", _context("fleet-status"), {})
    catalog = registry.invoke("models.catalog", _context("fleet-catalog"), {})

    assert result.ok
    assert result.result["status"] == "completed"
    assert result.result["result"]["content"] == "fleet response"
    assert result.result["result"]["endpoint_origin"] is None
    assert result.result["result"]["private_fields_redacted"] == 1
    assert result.result["replayed"] is False
    assert fleet.requests[0][0] == "local.fleet-one"
    assert status.ok
    assert status.result["provider"] is None
    assert status.result["fleet_routes"][0]["route_ref"] == "local.fleet-one"
    assert status.result["load_unload_authority"] == "models.fleet"
    assert catalog.ok
    assert catalog.result["models"][0]["id"] == "local.fleet-one"
    assert catalog.result["models"][0]["provider_id"] == "agent-rocko-local"
    assert "endpoint" not in str(catalog.result)

    oversized = registry.invoke("models.inference", _context("remote-too-many"),
        payload | {"request_id": "inference-too-many", "messages": payload["messages"] * 257})
    assert oversized.status == 400 and oversized.error_code == "models.invalid_request"
    assert len(fleet.requests) == 1


def test_fleet_sampling_is_preserved_and_rejected_on_other_routes():
    fleet = _Fleet()
    registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None, build_id="build-1", instance_id="instance-1",
            model_fleet_manager=fleet,
        )
    )
    payload = {
        "action": "invoke", "route_ref": "local.fleet-one",
        "session_id": "session-sampling", "request_id": "inference-sampling",
        "messages": [{"role": "user", "content": "respond"}],
        "stream": False, "top_p": 0.9, "top_k": 40, "min_p": 0.05,
    }
    accepted = registry.invoke("models.inference", _context(), payload)
    assert accepted.ok
    assert len(fleet.requests) == 1
    assert {name: getattr(fleet.requests[0][1], name) for name in ("top_p", "top_k", "min_p")} == {
        "top_p": 0.9, "top_k": 40, "min_p": 0.05,
    }

    rejected = registry.invoke("models.inference", _context(),
                               payload | {"route_ref": "endpoint:other", "request_id": "sampling-other"})
    assert rejected.status == 400
    assert rejected.error_code == "models.inference.sampler_route_unsupported"
    assert len(fleet.requests) == 1


def test_empty_fleet_keeps_catalog_and_management_but_not_inference():
    fleet = _EmptyFleet()
    registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None,
            build_id="build-1",
            instance_id="instance-1",
            model_fleet_manager=fleet,
        )
    )

    capabilities = {
        entry["capability_id"]: entry for entry in registry.catalog()["capabilities"]
    }
    inference_status = capabilities["models.inference"]["status"]
    assert inference_status["availability"] == "unavailable"
    assert inference_status["accepts_requests"] is False
    assert inference_status["reason"] == (
        "No canonical model harness or published local model route is configured"
    )
    for capability_id in ("models.catalog", "models.manage"):
        assert capabilities[capability_id]["status"]["availability"] == "available"
        assert capabilities[capability_id]["status"]["accepts_requests"] is True

    rejected = registry.invoke(
        "models.inference",
        _context("empty-fleet-inference"),
        {
            "action": "invoke",
            "route_ref": "local.fleet-one",
            "session_id": "session-fleet",
            "request_id": "inference-fleet",
            "messages": [{"role": "user", "content": "respond"}],
            "stream": False,
        },
    )
    catalog = registry.invoke("models.catalog", _context("empty-fleet-catalog"), {})
    status = registry.invoke("models.manage", _context("empty-fleet-status"), {})

    assert rejected.status == 503
    assert rejected.error_code == "capability.unavailable"
    assert fleet.requests == []
    assert catalog.ok and catalog.result["models"] == ()
    assert status.ok and status.result["fleet_routes"] == ()
    assert status.result["fleet_route_inventory"] == ()


def test_explicit_fleet_route_never_falls_back_and_busy_is_bounded():
    missing_registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None,
            build_id="build-1",
            instance_id="instance-1",
            model_fleet_manager=_Fleet(),
        )
    )
    busy_registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None,
            build_id="build-1",
            instance_id="instance-1",
            model_fleet_manager=_Fleet(busy=True),
        )
    )
    payload = {
        "action": "invoke",
        "route_ref": "local.missing",
        "session_id": "session-fleet",
        "request_id": "inference-missing",
        "messages": [{"role": "user", "content": "respond"}],
        "stream": False,
    }

    missing = missing_registry.invoke(
        "models.inference", _context("remote-missing"), payload
    )
    required = missing_registry.invoke(
        "models.inference",
        _context("remote-required"),
        {key: value for key, value in payload.items() if key != "route_ref"}
        | {"request_id": "inference-required"},
    )
    explicit_null = missing_registry.invoke(
        "models.inference",
        _context("remote-null"),
        payload | {"route_ref": None, "request_id": "inference-null"},
    )
    busy = busy_registry.invoke(
        "models.inference",
        _context("remote-busy"),
        payload
        | {
            "route_ref": "local.fleet-one",
            "request_id": "inference-busy",
        },
    )

    assert missing.status == 404
    assert missing.error_code == "models.inference.route_not_found"
    assert required.status == 400
    assert required.error_code == "models.inference.route_required"
    assert explicit_null.status == 400
    assert explicit_null.error_code == "models.invalid_request"
    assert busy.status == 429
    assert busy.error_code == "models.inference.route_busy"


def test_repository_operation_uses_fixed_root_and_replays_durable_events(
    tmp_path: Path,
):
    registry, _worker = _registry(tmp_path, ["analysis result"])
    payload = {
        "action": "analyze_repository",
        "session_id": "session-operation",
        "operation_id": "operation-1",
        "request_id": "analysis-1",
        "objective": "Analyze the sample",
        "inspection_paths": ["sample.txt"],
        "start": True,
    }

    outcome = registry.invoke(
        "harness.operations", _context("remote-operation"), payload
    )
    status = registry.invoke(
        "harness.operations",
        _context("remote-operation-status"),
        {
            "action": "status",
            "session_id": "session-operation",
            "operation_id": "operation-1",
        },
    )
    events = registry.invoke(
        "harness.operations",
        _context("remote-operation-events"),
        {
            "action": "events",
            "session_id": "session-operation",
            "operation_id": "operation-1",
            "after_cursor": 0,
            "limit": 100,
        },
    )

    assert outcome.ok and outcome.result["status"] == "completed"
    assert outcome.result["artifact"]["relative_path"] is None
    assert status.ok and status.result["operation_state"]["status"] == "completed"
    assert events.ok and events.result["events"]
    assert events.result["generation"].startswith("gen-")

    escaped = registry.invoke(
        "harness.operations",
        _context("remote-operation-escaped"),
        payload | {"inspection_paths": ["../outside.txt"], "operation_id": "escape"},
    )
    assert escaped.status in {400, 409}


def test_fleet_registry_preserves_nested_tools_and_completed_tool_transcript():
    # The real registry freezes nested JSON before invoking the binding.
    fleet = _Fleet()
    registry = build_application_service_registry(
        build_harness_application_service_bindings(
            None, build_id="build-1", instance_id="instance-1",
            model_fleet_manager=fleet,
        )
    )
    schema = {
        "type": "object", "additionalProperties": False, "required": ["items"],
        "properties": {"items": {"type": "array", "items": {
            "type": "object", "properties": {"sku": {"type": "string"}},
            "required": ["sku"], "additionalProperties": False,
        }}},
    }
    arguments = {"items": [{"sku": "SKU-914"}]}
    payload = {
        "action": "invoke", "route_ref": "local.fleet-one",
        "session_id": "session-tools", "request_id": "tools-first", "stream": False,
        "messages": [{"role": "user", "content": "Look up the stock."}],
        "tools": [{"name": "lookup", "description": "Find stock", "parameters": schema}],
    }
    first = registry.invoke("models.inference", _context(), payload)
    assert first.ok, (first.error_code, first.error_message)
    followup = payload | {
        "request_id": "tools-followup",
        "messages": payload["messages"] + [
            {"role": "assistant", "content": "", "tool_calls": [
                {"call_id": "call-1", "name": "lookup", "arguments": arguments}
            ]},
            {"role": "tool", "tool_call_id": "call-1", "content": '{"stock":7}'},
            {"role": "user", "content": "Report the stock."},
        ],
    }
    second = registry.invoke("models.inference", _context(), followup)
    assert second.ok, (second.error_code, second.error_message)
    request = fleet.requests[1][1]
    assert request.tools[0].as_dict()["parameters"] == schema
    assert request.messages[1].tool_calls[0].as_dict()["arguments"] == arguments
    schema["properties"]["items"]["items"]["required"].append("extra")
    arguments["items"][0]["sku"] = "changed"
    assert request.tools[0].as_dict()["parameters"]["properties"]["items"]["items"]["required"] == ["sku"]
    assert request.messages[1].tool_calls[0].as_dict()["arguments"] == {"items": [{"sku": "SKU-914"}]}


@pytest.mark.parametrize("legacy_initialization", [False, True])
def test_playground_can_initialize_again_after_an_app_restart(tmp_path, monkeypatch, legacy_initialization):
    import agent_rocko.model_harness_runtime as runtime_module

    store = HarnessEventStore(tmp_path / "events.sqlite3")
    worker = _Executor("worker.test", ["first", "after restart"], port=18001)
    repository = tmp_path / "repository"
    repository.mkdir()

    def registry_for(instance):
        runtime = ModelHarnessRuntime(store, worker)
        return build_application_service_registry(build_harness_application_service_bindings(
            HarnessBootstrap(runtime, repository), build_id="build", instance_id=instance,
        ))

    payload = {"action": "invoke", "session_id": "models-playground", "request_id": "before-restart",
               "messages": [{"role": "user", "content": "hello"}], "max_output_tokens": 64}
    with monkeypatch.context() as patch:
        if legacy_initialization:
            original_hash = runtime_module._hash_id
            patch.setattr(runtime_module, "_hash_id", lambda prefix, *parts:
                original_hash(prefix, "models-playground") if prefix == "session-init"
                else original_hash(prefix, *parts))
        before = registry_for("instance-before").invoke("models.inference", _context("first"), payload)
    assert before.ok, before.as_dict()
    after = registry_for("instance-after")
    payload = payload | {"request_id": "after-restart"}
    result = after.invoke("models.inference", _context("second"), payload)
    assert result.ok, result.as_dict()
    replay = after.invoke("models.inference", _context("replay"), payload)
    assert replay.ok and replay.result["replayed"]
    assert len(worker.requests) == 2
    # Reusing an earlier app run's request must not execute it twice or
    # disguise the identity conflict as a provider/server outage.
    conflict = after.invoke("models.inference", _context("earlier-request"),
        payload | {"request_id": "before-restart"})
    assert conflict.status == 409
    assert conflict.error_code == "models.inference.request_identity_conflict"
    assert "cannot be recovered here" in conflict.error_message
    assert len(worker.requests) == 2


@pytest.mark.parametrize("stream", [False, True])
def test_inference_keeps_internal_failure_diagnostics_out_of_public_response(tmp_path, monkeypatch, stream):
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"),
        _Executor("worker.test", [], port=18001))
    def fail(*args, **kwargs):
        raise OSError("private diagnostic, not for an API response")
    monkeypatch.setattr(runtime, "completed_inference", fail)
    events = []
    bindings = build_harness_application_service_bindings(
        HarnessBootstrap(runtime, tmp_path), build_id="build", instance_id="instance",
    )
    registry = build_application_service_registry(bindings, audit_sink=lambda event: events.append(dict(event)))
    payload = {"action": "invoke", "session_id": "playground",
               "request_id": "failure", "messages": [{"role": "user", "content": "hello"}]}
    if stream:
        result = registry.stream("models.inference", _context(), payload, lambda event: True)
    else:
        result = registry.invoke("models.inference", _context(), payload)
    assert result.status == 503 and result.error_message == "Harness operation failed"
    assert "private diagnostic" not in json.dumps(result.as_dict())
    failure = next(event for event in events if event["event_type"].endswith(".failed"))
    assert failure["exception"]["type"] == "OSError"


def test_internal_session_command_conflict_is_not_reported_as_a_user_request_error(tmp_path, monkeypatch):
    from agent_rocko.harness_event_store import HarnessCommandConflictError

    store = HarnessEventStore(tmp_path / "events.sqlite3")
    worker = _Executor("worker.test", [], port=18001)
    runtime = ModelHarnessRuntime(store, worker)
    def collide(**kwargs):
        assert kwargs["command"]["command_name"] == "session.initialize"
        raise HarnessCommandConflictError("internal command collision")
    monkeypatch.setattr(store, "append_command", collide)
    events = []
    registry = build_application_service_registry(build_harness_application_service_bindings(
        HarnessBootstrap(runtime, tmp_path), build_id="build", instance_id="instance",
    ), audit_sink=lambda event: events.append(dict(event)))
    result = registry.invoke("models.inference", _context(), {
        "action":"invoke", "session_id":"playground", "request_id":"fresh-request",
        "messages":[{"role":"user", "content":"hello"}],
    })
    assert result.status == 503 and result.error_code == "models.inference.operation_failed"
    assert worker.requests == []
    failure = next(event for event in events if event["event_type"].endswith(".failed"))
    assert failure["exception"]["type"] == "HarnessCommandConflictError"


def test_inference_output_limit_has_an_actionable_public_error():
    from agent_rocko.harness_application_services import _translate
    from agent_rocko.model_provider import ModelProviderError
    result = _translate(ModelProviderError("output_budget_exhausted", "private response content"), prefix="models.inference")
    assert result.status == 422 and result.code == "models.inference.output_budget_exhausted"
    assert "Maximum output tokens" in result.message and "incomplete response was not accepted" in result.message
    assert "private response content" not in result.message
