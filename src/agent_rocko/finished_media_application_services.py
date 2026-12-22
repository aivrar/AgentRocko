"""Unified remote and in-process bindings for the shared media finisher."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .finished_media_contracts import FinishedMediaPlan, finished_media_capability_matrix
from .finished_media_runtime import (
    FinishedMediaConflict,
    FinishedMediaRuntime,
    FinishedMediaRuntimeError,
)
from .job_document_store import JobDocumentConflict, JobDocumentError
from .log_failure_note import note_failure
from .product_artifacts import ProductArtifactError
from .product_operation_contracts import normalize_product_idempotency_key


def _text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value:
        raise ApplicationServiceError("media.invalid_request", f"{field} is required")
    return value


def _idempotency_key(payload: Mapping[str, Any]) -> str:
    try:
        return normalize_product_idempotency_key(payload.get("idempotency_key"))
    except ValueError as exc:
        raise ApplicationServiceError(
            "media.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _optional_text(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is not None and (not isinstance(value, str) or not value):
        raise ApplicationServiceError(
            "media.invalid_request", f"{field} must be nonempty text or null"
        )
    return value


def _integer(
    payload: Mapping[str, Any], field: str, default: int, *, minimum: int, maximum: int
) -> int:
    value = payload.get(field, default)
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ApplicationServiceError(
                "media.invalid_request", f"{field} must be an integer"
            ) from exc
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ApplicationServiceError(
            "media.invalid_request", f"{field} is outside its allowed range"
        )
    return value


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "media.invalid_request",
            "Finished-media request contains unsupported fields: " + ", ".join(unexpected),
        )


def _plan(payload: Mapping[str, Any]) -> FinishedMediaPlan:
    value = payload.get("plan")
    if not isinstance(value, Mapping):
        raise ApplicationServiceError("media.invalid_request", "plan must be an object")
    return FinishedMediaPlan.from_dict(value)


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, KeyError):
        return ApplicationServiceError(
            "media.not_found", "Finished-media operation or artifact was not found", status=404
        )
    if isinstance(error, (FinishedMediaConflict, JobDocumentConflict)):
        return ApplicationServiceError("media.conflict", str(error), status=409)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError("media.invalid_request", str(error), status=400)
    if isinstance(error, ProductArtifactError):
        return ApplicationServiceError(
            "media.artifact_failed", "Artifact verification failed", status=409
        )
    if isinstance(error, (FinishedMediaRuntimeError, JobDocumentError, OSError)):
        return ApplicationServiceError("media.runtime_failed", str(error), status=503)
    note_failure(
        "media.request_failed_internally",
        "A finished-media request failed with an error AR does not translate; the caller got only the generic failure answer.",
        component="finished_media_application_services",
        error=error,
        code="media.internal_failure",
    )
    return ApplicationServiceError(
        "media.internal_failure", "Finished-media processing failed", status=500
    )


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
FINISHED_MEDIA_ACTIONS = frozenset({"analyze", "cancel", "capabilities", "events", "recover", "status", "submit"})


def build_finished_media_application_service_bindings(
    runtime: FinishedMediaRuntime,
    *,
    include_vme_compatibility_alias: bool = True,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind the shared finisher and, when requested, its legacy VME alias.

    Production composition disables the alias once the dedicated project
    renderer is present.  Keeping the opt-in default preserves compatibility
    for existing in-process callers without making the generic single-artifact
    finisher masquerade as project-timeline rendering in the product.
    """

    if not isinstance(runtime, FinishedMediaRuntime):
        raise TypeError("runtime must be FinishedMediaRuntime")

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in FINISHED_MEDIA_ACTIONS:
                raise ApplicationServiceError(
                    "media.action_unsupported", "Finished-media action is unsupported"
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "capability_matrix": dict(finished_media_capability_matrix()),
                    "availability": runtime.availability(),
                }
            if action == "analyze":
                _fields(payload, {"action", "plan"})
                return runtime.analyze(_plan(payload))
            if action == "submit":
                _fields(payload, {"action", "plan", "operation_id", "idempotency_key"})
                snapshot = runtime.submit(
                    _plan(payload),
                    operation_id=_text(payload, "operation_id"),
                    owner_id=context.principal.principal_id,
                    idempotency_key=_idempotency_key(payload),
                    request_cancellation=context.effective_cancellation,
                    deadline_monotonic_ns=context.deadline_monotonic_ns,
                )
                return {"operation": snapshot.as_dict()}
            if action == "status":
                _fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.operation(_text(payload, "operation_id")).as_dict()
                }
            if action == "recover":
                _fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.recover(
                        _text(payload, "operation_id"),
                        request_cancellation=context.effective_cancellation,
                        deadline_monotonic_ns=context.deadline_monotonic_ns,
                    ).as_dict()
                }
            if action == "cancel":
                _fields(payload, {"action", "operation_id"})
                return {
                    "operation": runtime.cancel(_text(payload, "operation_id")).as_dict()
                }
            if action == "events":
                _fields(
                    payload,
                    {"action", "operation_id", "after_cursor", "limit", "generation"},
                )
                page = runtime.events(
                    _text(payload, "operation_id"),
                    after_cursor=_integer(
                        payload, "after_cursor", 0, minimum=0, maximum=2**63 - 1
                    ),
                    limit=_integer(payload, "limit", 1000, minimum=1, maximum=10_000),
                    generation=_optional_text(payload, "generation"),
                )
                return {"event_page": page.as_dict()}
            raise ApplicationServiceError(
                "media.action_unsupported", "Finished-media action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            _fields(payload, {"operation_id", "after_cursor", "limit", "generation"})
            page = runtime.events(
                _text(payload, "operation_id"),
                after_cursor=_integer(
                    payload, "after_cursor", 0, minimum=0, maximum=2**63 - 1
                ),
                limit=_integer(payload, "limit", 1000, minimum=1, maximum=10_000),
                generation=_optional_text(payload, "generation"),
            )
            delivered = 0
            truncated = False
            next_cursor = page.after_cursor
            if page.replacement_snapshot is not None:
                if context.cancelled() or context.deadline_expired():
                    truncated = True
                elif emit(
                    ApplicationServiceStreamEvent(
                        1,
                        "media.finish.snapshot_replaced",
                        {"operation": page.replacement_snapshot.as_dict()},
                    )
                ):
                    delivered = 1
                else:
                    truncated = True
            else:
                for sequence, event in enumerate(page.events, 1):
                    if context.cancelled() or context.deadline_expired():
                        truncated = True
                        break
                    if not emit(
                        ApplicationServiceStreamEvent(
                            sequence, "media.finish.event", event.as_dict()
                        )
                    ):
                        truncated = True
                        break
                    delivered = sequence
                    next_cursor = event.cursor
            if not truncated:
                next_cursor = page.next_cursor
            return {
                "generation": page.generation,
                "next_cursor": next_cursor,
                "has_more": page.has_more or truncated,
                "delivered_events": delivered,
            }
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            return ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "CPU-first immutable-artifact media finishing is available; "
                    "perceptual review and deferred advanced operations remain separate gates"
                ),
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "degraded",
            "blocked",
            "qualified_with_limits",
            True,
            reason="Execution is blocked: " + ", ".join(availability["blockers"]),
        )

    bindings = [
        ApplicationServiceBinding(
            "media.finish", handle, lambda: status("media.finish"), stream,
            actions=FINISHED_MEDIA_ACTIONS,
        )
    ]
    if include_vme_compatibility_alias:
        bindings.append(
            ApplicationServiceBinding(
                "vme.render", handle, lambda: status("vme.render"), stream,
                actions=FINISHED_MEDIA_ACTIONS,
            )
        )
    return tuple(bindings)


__all__ = ["build_finished_media_application_service_bindings"]
