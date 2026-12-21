"""Native remote bindings for the optional canonical model harness."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from .harness_bootstrap import HarnessBootstrap
from .harness_event_store import operation_stream_id
from .inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetConflict,
    InferenceModelFleetError,
    InferenceModelFleetInvocation,
    InferenceModelFleetRouteNotFound,
)
from .model_harness_runtime import (
    ExplicitOperationStartRequired,
    HarnessOperationCancelled,
    HarnessOperationPaused,
    IndeterminateModelAttempt,
    InferenceRequestIdentityConflict,
    ModelHarnessRuntimeError,
    ModelHarnessUnavailable,
    ModelHarnessRuntime,
)
from .model_provider import (
    ModelExecutionCancelled,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelStreamEvent,
)


MAX_HARNESS_APPLICATION_EVENT_PAGE = 10_000
_PRIVATE_RESULT_FIELDS = frozenset(
    {
        "endpoint",
        "endpoint_origin",
        "relative_path",
        "source_path",
        "output_path",
    }
)


class InferenceModelFleetProvider(Protocol):
    def infer(
        self,
        route_ref: str,
        request: ModelRequest,
        *,
        idempotency_scope: str,
        cancellation: Any | None = None,
        on_stream_event: Any | None = None,
    ) -> InferenceModelFleetInvocation: ...

    def list_status(self) -> Sequence[Mapping[str, Any]]: ...

    def configured_model_routes(self) -> Sequence[Mapping[str, Any]]: ...


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "harness.invalid_request",
            "Harness request contains unsupported fields: " + ", ".join(unexpected),
            status=400,
        )


def _text(
    value: Any,
    name: str,
    *,
    maximum: int = 256,
    error_code: str = "harness.invalid_request",
) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
    ):
        raise ApplicationServiceError(
            error_code, f"{name} must be bounded text", status=400
        )
    return value


def _boolean(value: Any, name: str, default: bool | None = None) -> bool:
    selected = default if value is None else value
    if not isinstance(selected, bool):
        raise ApplicationServiceError(
            "harness.invalid_request", f"{name} must be boolean", status=400
        )
    return selected


def _integer(
    value: Any,
    name: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "harness.invalid_request",
            f"{name} must be between {minimum} and {maximum}",
            status=400,
        )
    return value


def _session(
    payload: Mapping[str, Any],
    *,
    build_id: str,
    instance_id: str,
) -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        build_id,
        instance_id,
        _text(payload.get("session_id"), "session_id"),
    )


def _inspection_paths(value: Any) -> tuple[str, ...]:
    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, Sequence)
        or not value
        or len(value) > 128
    ):
        raise ApplicationServiceError(
            "harness.invalid_request",
            "inspection_paths must be a bounded non-empty array",
        )
    result = tuple(_text(item, "inspection_path", maximum=4096) for item in value)
    if len(result) != len(set(result)):
        raise ApplicationServiceError(
            "harness.invalid_request", "inspection_paths must be unique"
        )
    return result


def _public(value: Any) -> Any:
    if isinstance(value, Mapping):
        result = {}
        redacted = 0
        for key, item in value.items():
            if str(key).lower() in _PRIVATE_RESULT_FIELDS:
                result[str(key)] = None
                redacted += 1
            else:
                result[str(key)] = _public(item)
        if redacted:
            result["private_fields_redacted"] = redacted
        return result
    if isinstance(value, (tuple, list)):
        return [_public(item) for item in value]
    return value


def _model_request(payload: Mapping[str, Any], *, stream: bool) -> ModelRequest:
    messages = payload.get("messages")
    if (
        isinstance(messages, (str, bytes, bytearray))
        or not isinstance(messages, Sequence)
    ):
        raise ApplicationServiceError(
            "models.invalid_request", "messages must be an array", status=400
        )
    if not 1 <= len(messages) <= 256:
        raise ApplicationServiceError(
            "models.invalid_request", "messages must contain between 1 and 256 entries", status=400
        )
    tools = payload.get("tools", ())
    if isinstance(tools, (str, bytes, bytearray)) or not isinstance(tools, Sequence):
        raise ApplicationServiceError(
            "models.invalid_request", "tools must be an array", status=400
        )
    try:
        normalized_messages = []
        for item in messages:
            if isinstance(item, ModelMessage):
                normalized_messages.append(item)
                continue
            message = dict(item)
            if "tool_calls" in message:
                calls = message["tool_calls"]
                if (
                    isinstance(calls, (str, bytes, bytearray))
                    or not isinstance(calls, Sequence)
                ):
                    raise TypeError("message tool_calls must be an array")
                message["tool_calls"] = tuple(calls)
            normalized_messages.append(ModelMessage(**message))
        return ModelRequest(
            request_id=_text(payload.get("request_id"), "request_id"),
            messages=tuple(normalized_messages),
            max_output_tokens=payload.get("max_output_tokens", 2048),
            temperature=payload.get("temperature", 0.2),
            top_p=payload.get("top_p"),
            top_k=payload.get("top_k"),
            min_p=payload.get("min_p"),
            stream=stream,
            require_json_object=payload.get("require_json_object", False),
            tools=tuple(tools),
        )
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceError(
            "models.invalid_request", str(exc), status=400
        ) from None


def _generation(session: SessionIdentity, operation_id: str) -> str:
    material = (
        f"{session.service_id}\0{session.build_id}\0{session.instance_id}\0"
        f"{session.session_id}\0{operation_id}"
    ).encode("utf-8")
    return "gen-" + hashlib.sha256(material).hexdigest()[:24]


def _translate(error: BaseException, *, prefix: str) -> ApplicationServiceError:
    from .orchestrator_fabric import ModelRouteExecutionUnavailable
    if isinstance(error, ModelRouteExecutionUnavailable):
        return ApplicationServiceError(f"{prefix}.{error.code}", "The selected model route is unavailable",
            status=429 if error.code == "capacity_exhausted" else 404 if error.code == "route_missing" else 503)
    if isinstance(error, ApplicationServiceError):
        return error
    if isinstance(error, InferenceRequestIdentityConflict):
        return ApplicationServiceError(
            f"{prefix}.request_identity_conflict",
            "This request ID belongs to another app session or different input. "
            "Its earlier result cannot be recovered here. Before reviewing and sending a new request, "
            "check whether the earlier request already did the work.",
            status=409,
        )
    if isinstance(error, InferenceModelFleetBusy):
        return ApplicationServiceError(
            f"{prefix}.route_busy", str(error), status=429
        )
    if isinstance(error, InferenceModelFleetRouteNotFound):
        return ApplicationServiceError(
            f"{prefix}.route_not_found", "The selected local model route was not found", status=404
        )
    if isinstance(error, InferenceModelFleetConflict):
        return ApplicationServiceError(
            f"{prefix}.route_conflict", str(error), status=409
        )
    if isinstance(error, InferenceModelFleetError):
        return ApplicationServiceError(
            f"{prefix}.route_unavailable",
            "Local model-route execution is unavailable",
            status=503,
        )
    if isinstance(error, ExplicitOperationStartRequired):
        return ApplicationServiceError(
            f"{prefix}.explicit_start_required", str(error), status=409
        )
    if isinstance(error, IndeterminateModelAttempt):
        return ApplicationServiceError(
            f"{prefix}.attempt_indeterminate", str(error), status=409
        )
    if isinstance(error, (HarnessOperationPaused, HarnessOperationCancelled)):
        return ApplicationServiceError(
            f"{prefix}.interrupted", str(error), status=409
        )
    if isinstance(error, ModelExecutionCancelled):
        return ApplicationServiceError(
            f"{prefix}.cancelled", "Model execution was cancelled", status=409
        )
    if isinstance(error, ModelProviderError):
        if error.code == "output_budget_exhausted":
            return ApplicationServiceError(
                f"{prefix}.output_budget_exhausted",
                "The model reached the output token limit before finishing. "
                "Its incomplete response was not accepted. Increase Maximum output tokens "
                "or shorten the request, then review and send a new request.",
                status=422,
            )
        if error.code in {"capacity_exhausted", "rate_limited"}:
            return ApplicationServiceError(f"{prefix}.{error.code}", "The selected provider is temporarily at capacity", status=429)
        if error.code == "resource_not_admitted":
            return ApplicationServiceError(
                f"{prefix}.resource_not_admitted",
                "Model request was refused by resource admission (resource_not_admitted). "
                "No provider call was started. Check available resource and provider slots before retrying. "
                "Each call needs its own admission; an existing task may occupy the required capacity. "
                "Reuse completed results; do not resubmit unchanged while capacity is unavailable.",
                status=429,
            )
        return ApplicationServiceError(
            f"{prefix}.provider_failed", "Model provider execution failed", status=503
        )
    if isinstance(error, ModelHarnessUnavailable):
        return ApplicationServiceError(
            f"{prefix}.unavailable", "Model harness execution is unavailable", status=503
        )
    if isinstance(error, (ModelHarnessRuntimeError, TypeError, ValueError, KeyError)):
        return ApplicationServiceError(
            f"{prefix}.request_rejected", str(error), status=409
        )
    return ApplicationServiceError(
        f"{prefix}.operation_failed", "Harness operation failed", status=503
    )


# The actions operations() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
HARNESS_OPERATION_ACTIONS = frozenset({
    "analyze_repository", "cancel", "capabilities", "events", "pause", "status", "steer",
})


def build_harness_application_service_bindings(
    bootstrap: HarnessBootstrap | None,
    *,
    build_id: str,
    instance_id: str,
    model_fleet_manager: InferenceModelFleetProvider | None = None,
    model_route_resolver: Any | None = None,
    inference_runtime: ModelHarnessRuntime | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind H1 services and private fleet routes without exposing listeners."""

    if bootstrap is not None and not isinstance(bootstrap, HarnessBootstrap):
        raise TypeError("bootstrap must be a HarnessBootstrap or null")
    if model_fleet_manager is not None:
        for method_name in ("infer", "list_status", "configured_model_routes"):
            if not callable(getattr(model_fleet_manager, method_name, None)):
                raise TypeError(
                    "model_fleet_manager does not implement the required protocol"
                )
    if bootstrap is None and model_fleet_manager is None and inference_runtime is None:
        raise ValueError("a harness, model fleet or explicit inference runtime must be composed")
    build_id = _text(build_id, "build_id")
    instance_id = _text(instance_id, "instance_id")
    runtime = None if bootstrap is None else bootstrap.runtime
    if inference_runtime is not None and not isinstance(inference_runtime, ModelHarnessRuntime):
        raise TypeError("inference_runtime must be a ModelHarnessRuntime or null")
    model_runtime = runtime or inference_runtime
    repository_root = None if bootstrap is None else bootstrap.repository_root

    def require_runtime(capability_id: str) -> Any:
        if runtime is None or runtime.worker is None:
            raise ApplicationServiceError(
                f"{capability_id}.unavailable",
                "The canonical model harness is not configured",
                status=503,
            )
        return runtime

    def chat_call(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        emit: Any | None = None,
    ) -> Mapping[str, Any]:
        active_runtime = require_runtime("harness.chat")
        _fields(payload, {"session_id", "request_id", "prompt", "stream"})
        session = _session(payload, build_id=build_id, instance_id=instance_id)

        def stream_event(event: ModelStreamEvent) -> None:
            if emit is not None:
                accepted = emit(
                    ApplicationServiceStreamEvent(
                        event.sequence,
                        event.event_type,
                        {
                            "delta": event.delta,
                            "observed_model": event.observed_model,
                            "finish_reason": event.finish_reason,
                        },
                    )
                )
                if not accepted:
                    raise ModelExecutionCancelled()

        outcome = active_runtime.chat(
            session,
            request_id=_text(payload.get("request_id"), "request_id"),
            prompt=_text(payload.get("prompt"), "prompt", maximum=256 * 1024),
            cancellation=context.effective_cancellation,
            on_stream_event=stream_event if emit is not None else None,
        )
        return _public(outcome.as_dict())

    def chat(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            return chat_call(context, payload)
        except BaseException as exc:
            raise _translate(exc, prefix="harness.chat") from exc

    def chat_stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            return chat_call(context, payload, emit=emit)
        except BaseException as exc:
            raise _translate(exc, prefix="harness.chat") from exc

    def operations(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            active_runtime = require_runtime("harness.operations")
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in HARNESS_OPERATION_ACTIONS:
                raise ApplicationServiceError(
                    "harness.action_unsupported",
                    "Harness operation action is unsupported",
                )
            session = _session(payload, build_id=build_id, instance_id=instance_id)
            if action == "capabilities":
                _fields(payload, {"action", "session_id"})
                return {
                    "actions": [
                        "capabilities",
                        "analyze_repository",
                        "status",
                        "events",
                        "steer",
                        "pause",
                        "cancel",
                    ],
                    "durable_events": True,
                    "reconnect_by_generation_cursor": True,
                    "repository_root_caller_controlled": False,
                }
            operation_id = _text(payload.get("operation_id"), "operation_id")
            if action == "analyze_repository":
                _fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "operation_id",
                        "request_id",
                        "objective",
                        "inspection_paths",
                        "start",
                    },
                )
                outcome = active_runtime.analyze_repository(
                    session,
                    operation_id=operation_id,
                    request_id=_text(payload.get("request_id"), "request_id"),
                    objective=_text(
                        payload.get("objective"), "objective", maximum=32 * 1024
                    ),
                    repository_root=repository_root,
                    inspection_paths=_inspection_paths(payload.get("inspection_paths")),
                    start=_boolean(payload.get("start"), "start", False),
                )
                return _public(outcome.as_dict())
            stream_id = operation_stream_id(session, operation_id)
            if action == "status":
                _fields(payload, {"action", "session_id", "operation_id"})
                events = active_runtime.store.read_stream(stream_id)
                if not events:
                    raise KeyError("operation was not found")
                state = next(
                    (
                        event.payload["operation_state"]
                        for event in reversed(events)
                        if isinstance(event.payload.get("operation_state"), Mapping)
                    ),
                    None,
                )
                return _public(
                    {
                        "operation_id": operation_id,
                        "generation": _generation(session, operation_id),
                        "event_cursor": events[-1].sequence,
                        "operation_state": state,
                        "last_event_type": events[-1].event_type,
                        "last_event_hash": events[-1].event_hash,
                    }
                )
            if action == "events":
                _fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "operation_id",
                        "after_cursor",
                        "limit",
                        "generation",
                    },
                )
                after = _integer(
                    payload.get("after_cursor", 0),
                    "after_cursor",
                    minimum=0,
                    maximum=2**63 - 1,
                )
                limit = _integer(
                    payload.get("limit", 1000),
                    "limit",
                    minimum=1,
                    maximum=MAX_HARNESS_APPLICATION_EVENT_PAGE,
                )
                generation = _generation(session, operation_id)
                requested_generation = payload.get("generation")
                if requested_generation is not None:
                    requested_generation = _text(
                        requested_generation, "generation", maximum=128
                    )
                if requested_generation is not None and requested_generation != generation:
                    after = 0
                page = active_runtime.store.read_stream_page(
                    stream_id, after_sequence=after, limit=limit
                )
                if page.stream_sequence == 0:
                    raise KeyError("operation was not found")
                return _public(
                    {
                        "operation_id": operation_id,
                        "generation": generation,
                        "requested_generation_replaced": (
                            requested_generation is not None
                            and requested_generation != generation
                        ),
                        "after_cursor": page.after_sequence,
                        "next_cursor": page.next_sequence,
                        "has_more": page.has_more,
                        "events": [event.as_dict() for event in page.events],
                    }
                )
            if action == "steer":
                _fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "operation_id",
                        "steer_id",
                        "instruction",
                    },
                )
                instruction = _text(
                    payload.get("instruction"),
                    "instruction",
                    maximum=32 * 1024,
                )
                if len(instruction) > 16 * 1024:
                    raise ApplicationServiceError(
                        "harness.invalid_request",
                        "instruction exceeds its character limit",
                        status=400,
                    )
                return active_runtime.steer_operation(
                    session,
                    operation_id=operation_id,
                    steer_id=_text(payload.get("steer_id"), "steer_id"),
                    instruction=instruction,
                )
            if action == "pause":
                _fields(
                    payload,
                    {"action", "session_id", "operation_id", "pause_id"},
                )
                return active_runtime.pause_operation(
                    session,
                    operation_id=operation_id,
                    pause_id=_text(payload.get("pause_id"), "pause_id"),
                )
            if action == "cancel":
                _fields(
                    payload,
                    {"action", "session_id", "operation_id", "cancellation_id"},
                )
                return active_runtime.cancel_operation(
                    session,
                    operation_id=operation_id,
                    cancellation_id=_text(
                        payload.get("cancellation_id"), "cancellation_id"
                    ),
                )
            raise ApplicationServiceError(
                "harness.action_unsupported",
                "Harness operation action is unsupported",
            )
        except BaseException as exc:
            raise _translate(exc, prefix="harness.operations") from exc

    def operation_stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        if payload.get("action") == "analyze_repository":
            try:
                active_runtime = require_runtime("harness.operations")
                sequence = 0

                def emit_model(event: ModelStreamEvent) -> None:
                    nonlocal sequence
                    sequence += 1
                    accepted = emit(
                        ApplicationServiceStreamEvent(
                            sequence,
                            event.event_type,
                            {
                                "model_sequence": event.sequence,
                                "delta": event.delta,
                                "observed_model": event.observed_model,
                                "finish_reason": event.finish_reason,
                            },
                        )
                    )
                    if not accepted:
                        raise ModelExecutionCancelled()

                action = _text(payload.get("action"), "action", maximum=32)
                if action != "analyze_repository":
                    raise AssertionError("unreachable operation stream action")
                _fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "operation_id",
                        "request_id",
                        "objective",
                        "inspection_paths",
                        "start",
                    },
                )
                session = _session(payload, build_id=build_id, instance_id=instance_id)
                outcome = active_runtime.analyze_repository(
                    session,
                    operation_id=_text(payload.get("operation_id"), "operation_id"),
                    request_id=_text(payload.get("request_id"), "request_id"),
                    objective=_text(
                        payload.get("objective"), "objective", maximum=32 * 1024
                    ),
                    repository_root=repository_root,
                    inspection_paths=_inspection_paths(payload.get("inspection_paths")),
                    start=_boolean(payload.get("start"), "start", False),
                    on_stream_event=emit_model,
                )
                return _public(outcome.as_dict())
            except BaseException as exc:
                raise _translate(exc, prefix="harness.operations") from exc
        result = operations(context, payload)
        events = result.get("events", [])
        delivered = 0
        if isinstance(events, list):
            for event in events:
                if context.cancelled() or context.deadline_expired():
                    break
                if not emit(
                    ApplicationServiceStreamEvent(
                        delivered + 1,
                        "harness.operation.event",
                        event if isinstance(event, Mapping) else {"value": event},
                    )
                ):
                    break
                delivered += 1
        return {**dict(result), "delivered_events": delivered}

    def inference_call(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        emit: Any | None = None,
    ) -> Mapping[str, Any]:
        _fields(
            payload,
            {
                "action",
                "session_id",
                "request_id",
                "messages",
                "max_output_tokens",
                "temperature",
                "top_p",
                "top_k",
                "min_p",
                "require_json_object",
                "tools",
                "stream",
                "route_ref",
            },
        )
        if payload.get("action") != "invoke":
            raise ApplicationServiceError(
                "models.action_unsupported", "Model inference action is unsupported"
            )
        session = _session(payload, build_id=build_id, instance_id=instance_id)
        request = _model_request(payload, stream=emit is not None)
        # Host-only mediation identity cannot come from an HTTP/tool payload.
        # A nested call owns a fresh bounded worker lease, never the caller's
        # foreground lease or an extra allocation from the interactive reserve.
        inference_resources = {"model_only": True, **({"resource_phase": "worker"}
            if context.mediated_workload_id is not None or context.principal.remote else {})}
        if any(getattr(request, name) is not None for name in ("top_p", "top_k", "min_p")):
            local_routes = {row["route_ref"]
                for owner in (model_fleet_manager, getattr(model_route_resolver, "on_demand", None))
                if owner is not None for row in owner.configured_model_routes()
                if row.get("provider_id") == "agent-rocko-local"}
            if payload.get("route_ref") not in local_routes:
                raise ApplicationServiceError(
                    "models.inference.sampler_route_unsupported",
                    "Top-P, Top-K and Min-P require a Rocko-owned local model route",
                    status=400,
                )
        stream_sequence = 0

        def stream_event(event: ModelStreamEvent) -> None:
            nonlocal stream_sequence
            if emit is not None:
                stream_sequence += 1
                accepted = emit(
                    ApplicationServiceStreamEvent(
                        stream_sequence,
                        event.event_type,
                        {
                            "delta": event.delta,
                            "observed_model": event.observed_model,
                            "finish_reason": event.finish_reason,
                            **({"activity": dict(event.activity)} if event.activity is not None else {}),
                        },
                    )
                )
                if not accepted:
                    raise ModelExecutionCancelled()

        if "route_ref" not in payload:
            if runtime is None or runtime.worker is None:
                raise ApplicationServiceError(
                    "models.inference.route_required",
                    "route_ref is required when no canonical harness route is configured",
                    status=400,
                )
            active_runtime = require_runtime("models.inference")
            completed = active_runtime.completed_inference(session, request, model_route_ref=None)
            if completed is not None:
                return _public(completed.as_dict())
            outcome = active_runtime.infer(
                session,
                request,
                cancellation=context.effective_cancellation,
                on_stream_event=stream_event if emit is not None else None,
                **inference_resources,
            )
            return _public(outcome.as_dict())
        else:
            route_ref = _text(
                payload["route_ref"],
                "route_ref",
                error_code="models.invalid_request",
            )
            if model_route_resolver is not None and (
                route_ref.startswith("endpoint:") or route_ref.startswith(("model-route:lmstudio/", "model-route:cli/", "model-route:on-demand/"))
                or route_ref in {"model-route:worker", "model-route:reviewer"}
            ):
                if model_runtime is None:
                    raise ApplicationServiceError("models.inference.unavailable", "Model inference is not composed", status=503)
                active_runtime = model_runtime
                completed = active_runtime.completed_inference(session, request, model_route_ref=route_ref)
                if completed is not None:
                    return _public(completed.as_dict())
                with active_runtime.primary_changes.using():
                    executor = model_route_resolver.resolve(route_ref, capsule_id="manual-inference", dispatch_id=request.request_id)
                    active_runtime.primary_changes.resolved(active_runtime.worker, executor)
                    outcome = active_runtime.infer(session, request, model_executor=executor, model_route_ref=route_ref,
                        cancellation=context.effective_cancellation, on_stream_event=stream_event if emit is not None else None,
                        **inference_resources)
                return _public(outcome.as_dict())
            if model_fleet_manager is None:
                raise ApplicationServiceError(
                    "models.inference.route_unavailable",
                    "Local model-route execution is not composed",
                    status=503,
                )
            scope_material = (
                f"{context.principal.principal_id}\0{session.service_id}\0"
                f"{session.build_id}\0{session.instance_id}\0{session.session_id}"
            ).encode("utf-8")
            outcome = model_fleet_manager.infer(
                route_ref,
                request,
                idempotency_scope=(
                    "session-" + hashlib.sha256(scope_material).hexdigest()
                ),
                cancellation=context.effective_cancellation,
                on_stream_event=stream_event if emit is not None else None,
            )
            return _public(
                {
                    "session_id": session.session_id,
                    "request_id": request.request_id,
                    "status": "completed",
                    "result": outcome.result.as_dict(),
                    "replayed": outcome.replayed,
                }
            )

    def inference(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            return inference_call(context, payload)
        except BaseException as exc:
            raise _translate(exc, prefix="models.inference") from exc

    def inference_stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            return inference_call(context, payload, emit=emit)
        except BaseException as exc:
            raise _translate(exc, prefix="models.inference") from exc

    def manage_call(
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        action = payload.get("action", "status")
        if action not in {"status", "catalog"} or set(payload) - {"action"}:
            raise ApplicationServiceError(
                "models.native_contract_required",
                "This harness binding supports status/catalog only; use the owning optional-component or private-worker native contract for model lifecycle",
                status=409,
            )
        provider = None
        reviewer = None
        if runtime is not None and runtime.worker is not None:
            provider = {
                "provider_id": runtime.worker.route.provider_id,
                "model": runtime.worker.route.model,
                "privacy": runtime.worker.route.privacy,
                "transport": type(runtime.worker).__name__,
                "endpoint_private": True,
            }
        if runtime is not None and runtime.reviewer is not None:
            reviewer = {
                "provider_id": runtime.reviewer.route.provider_id,
                "model": runtime.reviewer.route.model,
                "privacy": runtime.reviewer.route.privacy,
                "transport": type(runtime.reviewer).__name__,
                "endpoint_private": True,
            }
        fleet_routes = (
            []
            if model_fleet_manager is None
            else [dict(item) for item in model_fleet_manager.configured_model_routes()]
        )
        fleet_inventory = (
            []
            if model_fleet_manager is None
            else [dict(item) for item in model_fleet_manager.list_status()]
        )
        return _public({
            "schema_version": 1,
            "actions": ["catalog", "status"],
            "provider": provider,
            "reviewer": reviewer,
            "fleet_routes": fleet_routes,
            "fleet_route_inventory": fleet_inventory,
            "route_selection": "route_ref",
            "load_unload_authority": (
                "models.fleet"
                if model_fleet_manager is not None
                else "components.manage/private-worker-native-contract"
            ),
        })

    def manage(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            return manage_call(payload)
        except BaseException as exc:
            raise _translate(exc, prefix="models.manage") from exc

    def catalog(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        # read-bounds: up to 1024 models outgrow a model's tool result; a model caller gets short rows and pages.
        from .model_read_bounds import MODEL_READ_BOUNDS, bounded_read, take_bound_fields
        own, request = take_bound_fields(payload)
        answer = _catalog_answer(context, own)
        try:
            return bounded_read(MODEL_READ_BOUNDS[("models.catalog", None)], answer, request,
                                model_read=(context.mediated_workload_id is not None
                                            or context.principal.principal_id.startswith("capsule/")))
        except LookupError as exc:
            raise ApplicationServiceError("models.catalog.item_not_found", str(exc), status=404) from None
        except ValueError as exc:
            raise ApplicationServiceError("models.catalog.invalid_request", str(exc), status=400) from None

    def _catalog_answer(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Return the bounded public model IDs accepted by compatibility ingress."""

        try:
            _fields(payload, set())
            models: list[dict[str, Any]] = []
            if runtime is not None and runtime.worker is not None:
                models.append(
                    {
                        "id": "agent-rocko.default",
                        "object": "model",
                        "created": 0,
                        "owned_by": "agent-rocko",
                        "route_kind": "canonical",
                        "route_ref": None,
                        "served_model": runtime.worker.route.model,
                    }
                )
            catalog_owner = model_route_resolver or model_fleet_manager
            if catalog_owner is not None:
                metadata_reader = getattr(catalog_owner, "model_route_display_metadata", None)
                display_metadata = metadata_reader() if callable(metadata_reader) else {}
                for raw_route in catalog_owner.configured_model_routes():
                    route = dict(raw_route)
                    route_ref = _text(
                        route.get("route_ref"),
                        "route_ref",
                        error_code="models.catalog.invalid_route",
                    )
                    served_model = _text(
                        route.get("model"),
                        "model",
                        maximum=512,
                        error_code="models.catalog.invalid_route",
                    )
                    models.append(
                        {
                            "id": route_ref,
                            "object": "model",
                            "created": 0,
                            "owned_by": "agent-rocko",
                            "route_kind": "configured" if model_route_resolver is not None else "configured_local",
                            "route_ref": route_ref,
                            "served_model": served_model,
                            **{key: display_metadata.get(route_ref, {})[key]
                               for key in ("display_name", "reasoning_effort")
                               if isinstance(display_metadata.get(route_ref, {}).get(key), str)
                               and 0 < len(display_metadata[route_ref][key]) <= (512 if key == "display_name" else 64)},
                            **({"provider_id": route["provider_id"]}
                               if isinstance(route.get("provider_id"), str) else {}),
                            **{key: route[key] for key in ("context_tokens", "capacity", "supported_roles") if key in route},
                        }
                    )
            models.sort(key=lambda item: item["id"])
            if len(models) > 1024 or len({item["id"] for item in models}) != len(models):
                raise ApplicationServiceError(
                    "models.catalog.invalid_inventory",
                    "Model catalog is not uniquely bounded",
                    status=503,
                )
            return {"schema_version": 1, "models": models}
        except BaseException as exc:
            raise _translate(exc, prefix="models.catalog") from exc

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        harness_capability = capability_id.startswith("harness.")
        if harness_capability:
            composed = runtime is not None and runtime.worker is not None
        elif capability_id == "models.inference":
            composed = (model_runtime is not None and bool(
                model_route_resolver is not None and model_route_resolver.configured_model_routes()
            )) or (runtime is not None and runtime.worker is not None) or (
                model_fleet_manager is not None
                and bool(model_fleet_manager.configured_model_routes())
            )
        else:
            composed = model_runtime is not None or model_fleet_manager is not None
        if not composed:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "deferred",
                "deferred",
                False,
                reason=(
                    "No canonical model harness or published local model route "
                    "is configured"
                    if capability_id == "models.inference"
                    else "The canonical model harness is not configured"
                ),
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Canonical harness routes and/or bounded local fleet routing are bound; "
                "private listeners remain internal and lifecycle stays under models.fleet"
            ),
        )

    model_bindings = (
        ApplicationServiceBinding(
            "models.inference",
            inference,
            lambda: status("models.inference"),
            inference_stream,
        ),
        ApplicationServiceBinding(
            "models.catalog", catalog, lambda: status("models.catalog")
        ),
        ApplicationServiceBinding(
            "models.manage", manage, lambda: status("models.manage")
        ),
    )
    if runtime is None:
        return model_bindings
    return (
        ApplicationServiceBinding(
            "harness.chat", chat, lambda: status("harness.chat"), chat_stream
        ),
        ApplicationServiceBinding(
            "harness.operations",
            operations,
            lambda: status("harness.operations"),
            operation_stream,
            actions=HARNESS_OPERATION_ACTIONS,
        ),
        *model_bindings,
    )


__all__ = [
    "MAX_HARNESS_APPLICATION_EVENT_PAGE",
    "build_harness_application_service_bindings",
]
