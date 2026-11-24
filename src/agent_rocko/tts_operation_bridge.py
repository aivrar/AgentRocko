"""Transport-neutral bridge between a TTS restart and durable authorities."""

from __future__ import annotations

import base64
from dataclasses import dataclass, fields
from typing import Any, Callable, Mapping

from .connection_authority import ConnectionUpdate, apply_connection_event
from .contract_spine import ConnectionEvent, ConnectionSnapshot, ReceiptIdentity
from .operation_authority import (
    OperationAuthorityRejection,
    OperationAuthorityState,
    apply_operation_event,
)
from .shared_ingress import SharedIngressGateway
from .shared_ingress_tts import TtsIngressRoutingError
from .shared_ingress_tts_restart import (
    SharedIngressTtsRestartRequest,
    dispatch_tts_restart_through_ingress,
)
from .tts_artifact_workflow import TtsArtifactWorkflowOutcome
from .tts_job_artifact_continuation import TtsJobArtifactContinuationOutcome
from .tts_job_lifecycle import (
    TtsJobArtifactOutcome,
    TtsJobLifecycleHandle,
    TtsJobStartOutcome,
    TtsJobStatusOutcome,
    TtsJobWaitOutcome,
)
from .tts_restart_dispatcher import TtsRestartDispatchOutcome
from .adapters.tts import (
    TtsArtifactBytesError,
    TtsArtifactBytesResult,
    TtsArtifactContent,
    TtsJobStatusError as TtsAdapterJobStatusError,
    TtsJobStatusResult as TtsAdapterJobStatusResult,
    TtsSynthesisSubmissionError,
    TtsSynthesisSubmissionResult,
)


@dataclass(frozen=True)
class TtsOperationBridgeCommand:
    """Durable inputs for one restart dispatch and its authoritative projection."""

    request: SharedIngressTtsRestartRequest
    operation_state: OperationAuthorityState
    connection_snapshot: ConnectionSnapshot
    connection_event: ConnectionEvent
    operation_event: str = "run"
    completion_receipt: ReceiptIdentity | None = None

    def to_dict(self) -> dict[str, Any]:
        request = self.request
        return {
            "request": {
                "checkpoint_path": str(request.checkpoint_path),
                "checkpoint_max_size": request.checkpoint_max_size,
                "synthesis_request": request.synthesis_request,
                "artifact_id": request.artifact_id,
                "max_bytes": request.max_bytes,
                "timeout": request.timeout,
                "polling_interval": request.polling_interval,
                "now": request.now,
                "artifact_path": None if request.artifact_path is None else str(request.artifact_path),
                "receipt_path": None if request.receipt_path is None else str(request.receipt_path),
            },
            "operation_state": self.operation_state.to_dict(),
            "connection_snapshot": self.connection_snapshot.as_dict(),
            "connection_event": self.connection_event.as_dict(),
            "operation_event": self.operation_event,
            "completion_receipt": None if self.completion_receipt is None else self.completion_receipt.as_dict(),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TtsOperationBridgeCommand":
        if not isinstance(value, Mapping):
            raise TypeError("command must be a mapping")
        request = value.get("request")
        if not isinstance(request, Mapping):
            raise TypeError("request must be a mapping")
        receipt = value.get("completion_receipt")
        return cls(
            request=SharedIngressTtsRestartRequest(**dict(request)),
            operation_state=OperationAuthorityState.from_dict(value.get("operation_state")),
            connection_snapshot=ConnectionSnapshot.from_dict(value.get("connection_snapshot")),
            connection_event=ConnectionEvent.from_dict(value.get("connection_event")),
            operation_event=value.get("operation_event", "run"),
            completion_receipt=None if receipt is None else ReceiptIdentity(**dict(receipt)),
        )


@dataclass(frozen=True)
class TtsOperationBridgeResult:
    """Original restart outcome paired with the authority-owned final projections."""

    dispatch_outcome: TtsRestartDispatchOutcome | None
    operation_state: OperationAuthorityState
    connection_update: ConnectionUpdate
    operation_rejection: OperationAuthorityRejection | None = None

    @property
    def accepted(self) -> bool:
        return self.dispatch_outcome is not None

    def to_dict(self) -> dict[str, Any]:
        outcome = self.dispatch_outcome
        return {
            "accepted": self.accepted,
            "dispatch_outcome": None if outcome is None else {
                "kind": outcome.kind,
                "outcome": _encode_durable(outcome.outcome),
            },
            "operation_state": self.operation_state.to_dict(),
            "connection_update": {
                "status": self.connection_update.status,
                "reason": self.connection_update.reason,
                "applied_events": self.connection_update.applied_events,
                "snapshot": None if self.connection_update.snapshot is None else self.connection_update.snapshot.as_dict(),
            },
            "operation_rejection": None if self.operation_rejection is None else self.operation_rejection.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TtsOperationBridgeResult":
        """Strictly restore the complete durable result; never re-run transport."""
        if not isinstance(value, Mapping):
            raise TypeError("result must be a mapping")
        required = {"accepted", "dispatch_outcome", "operation_state", "connection_update", "operation_rejection"}
        if set(value) != required:
            raise ValueError("result has unexpected or missing fields")
        dispatch_value = value["dispatch_outcome"]
        outcome = None
        if dispatch_value is not None:
            if not isinstance(dispatch_value, Mapping) or set(dispatch_value) != {"kind", "outcome"}:
                raise ValueError("dispatch_outcome must contain exactly kind and outcome")
            outcome = TtsRestartDispatchOutcome(str(dispatch_value["kind"]), _decode_durable(dispatch_value["outcome"]))
        update = value["connection_update"]
        if not isinstance(update, Mapping) or set(update) != {"status", "reason", "applied_events", "snapshot"}:
            raise ValueError("connection_update has unexpected or missing fields")
        snapshot = update["snapshot"]
        connection_update = ConnectionUpdate(
            str(update["status"]), None if snapshot is None else ConnectionSnapshot.from_dict(snapshot),
            str(update["reason"]), int(update["applied_events"]),
        )
        rejection = value["operation_rejection"]
        operation_rejection = None
        if rejection is not None:
            if not isinstance(rejection, Mapping) or set(rejection) != {"ok", "state", "error", "issues"}:
                raise ValueError("operation_rejection has unexpected or missing fields")
            from .contract_spine import ErrorIdentity
            operation_rejection = OperationAuthorityRejection(
                OperationAuthorityState.from_dict(rejection["state"]),
                ErrorIdentity(**dict(rejection["error"])), tuple(rejection["issues"]),
            )
        if type(value["accepted"]) is not bool:
            raise TypeError("accepted must be a boolean")
        if value["accepted"] != (outcome is not None):
            raise ValueError("accepted does not match dispatch_outcome")
        return cls(outcome, OperationAuthorityState.from_dict(value["operation_state"]), connection_update, operation_rejection)


# Explicitly supported durable outcome types.  The wire value contains a
# stable tag, never a module or Python type name supplied by a caller.
_DURABLE_TYPES = {
    cls.__name__: cls for cls in (
        TtsArtifactWorkflowOutcome, TtsJobArtifactContinuationOutcome,
        TtsJobArtifactOutcome, TtsJobStartOutcome,
        TtsJobStatusOutcome, TtsJobWaitOutcome,
        TtsIngressRoutingError,
        TtsArtifactBytesError, TtsArtifactBytesResult, TtsArtifactContent,
        TtsAdapterJobStatusError, TtsAdapterJobStatusResult,
        TtsSynthesisSubmissionError, TtsSynthesisSubmissionResult,
    )
}


def _encode_durable(value: Any) -> Any:
    """Encode supported restart outcomes using an allow-listed typed codec."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"tag": "bytes", "value": base64.b64encode(value).decode("ascii")}
    if isinstance(value, Exception):
        return {"tag": "exception", "value": str(value)}
    if isinstance(value, TtsJobLifecycleHandle):
        return {"tag": "TtsJobLifecycleHandle", "value": value.as_dict()}
    if type(value) in _DURABLE_TYPES.values():
        return {"tag": type(value).__name__, "fields": {
            field.name: _encode_durable(getattr(value, field.name)) for field in fields(value)
        }}
    if isinstance(value, tuple):
        return {"tag": "tuple", "value": [_encode_durable(item) for item in value]}
    if isinstance(value, list):
        return {"tag": "list", "value": [_encode_durable(item) for item in value]}
    if isinstance(value, Mapping):
        if any(type(key) is not str for key in value):
            raise TypeError("durable outcome mappings require string keys")
        return {"tag": "mapping", "value": {
            key: _encode_durable(item) for key, item in value.items()
        }}
    raise TypeError(f"unsupported durable outcome value: {type(value).__name__}")


def _decode_durable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if not isinstance(value, Mapping) or "tag" not in value:
        raise ValueError("invalid durable outcome value")
    tag = value["tag"]
    if tag == "bytes":
        if set(value) != {"tag", "value"} or type(value["value"]) is not str:
            raise ValueError("invalid durable bytes value")
        return base64.b64decode(value["value"], validate=True)
    if tag == "exception":
        if set(value) != {"tag", "value"} or type(value["value"]) is not str:
            raise ValueError("invalid durable exception value")
        return RuntimeError(str(value["value"]))
    if tag in ("tuple", "list"):
        if set(value) != {"tag", "value"} or not isinstance(value["value"], list):
            raise ValueError("invalid durable sequence value")
        decoded = [_decode_durable(item) for item in value["value"]]
        return tuple(decoded) if tag == "tuple" else decoded
    if tag == "mapping":
        if set(value) != {"tag", "value"} or not isinstance(value["value"], Mapping):
            raise ValueError("invalid durable mapping value")
        if any(type(key) is not str for key in value["value"]):
            raise ValueError("durable outcome mappings require string keys")
        return {str(key): _decode_durable(item) for key, item in value["value"].items()}
    if tag == "TtsJobLifecycleHandle":
        if set(value) != {"tag", "value"}:
            raise ValueError("invalid durable lifecycle handle")
        return TtsJobLifecycleHandle.from_dict(value["value"])
    target = _DURABLE_TYPES.get(str(tag))
    payload = value.get("fields")
    if target is None or set(value) != {"tag", "fields"} or not isinstance(payload, Mapping):
        raise ValueError("unsupported durable outcome tag")
    expected = {field.name for field in fields(target)}
    if set(payload) != expected:
        raise ValueError("durable outcome fields do not match type")
    return target(**{name: _decode_durable(payload[name]) for name in expected})


def dispatch_tts_restart_operation(
    gateway: SharedIngressGateway,
    command: TtsOperationBridgeCommand,
    *,
    submission_transport: Any,
    status_transport: Any,
    artifact_transport: Any,
    dispatch: Callable[..., TtsRestartDispatchOutcome] = dispatch_tts_restart_through_ingress,
    **dispatch_dependencies: Any,
) -> TtsOperationBridgeResult:
    """Validate authorities first, dispatch once, then publish their projections.

    The bridge never manufactures a lifecycle: the operation and connection
    modules remain the sole authorities.  Any invalid, stale, or rejected
    authority input returns before calling the shared-ingress dispatcher.
    """
    if type(command) is not TtsOperationBridgeCommand:
        raise TypeError("command must be exactly TtsOperationBridgeCommand")
    if type(command.request) is not SharedIngressTtsRestartRequest:
        raise TypeError("command.request must be exactly SharedIngressTtsRestartRequest")
    if type(command.operation_state) is not OperationAuthorityState:
        raise TypeError("command.operation_state must be exactly OperationAuthorityState")
    if type(command.connection_snapshot) is not ConnectionSnapshot:
        raise TypeError("command.connection_snapshot must be exactly ConnectionSnapshot")
    if type(command.connection_event) is not ConnectionEvent:
        raise TypeError("command.connection_event must be exactly ConnectionEvent")

    prior_snapshot = command.connection_snapshot
    operation = command.operation_state.operation
    session = command.connection_snapshot.session
    # The operation authority and connection authority must describe one exact
    # context before either authority is allowed to project or dispatch.
    identity_fields = ("service_id", "build_id", "instance_id", "session_id")
    if any(getattr(operation, field) != getattr(session, field) for field in identity_fields):
        return TtsOperationBridgeResult(
            None, command.operation_state,
            ConnectionUpdate("rejected", prior_snapshot, "operation_context_mismatch"),
        )
    if command.connection_event.session.as_dict() != session.as_dict():
        return TtsOperationBridgeResult(
            None, command.operation_state,
            ConnectionUpdate("rejected", prior_snapshot, "session_mismatch"),
        )
    try:
        next_operation, rejection = apply_operation_event(
            command.operation_state,
            command.operation_event,
            completion_receipt=command.completion_receipt,
        )
    except (TypeError, ValueError) as exc:
        return TtsOperationBridgeResult(
            None, command.operation_state,
            ConnectionUpdate("rejected", prior_snapshot, str(exc)),
        )
    if rejection is not None or next_operation is None:
        return TtsOperationBridgeResult(
            None, command.operation_state,
            ConnectionUpdate("rejected", prior_snapshot, "operation_rejected"),
            rejection,
        )

    connection_update = apply_connection_event(prior_snapshot, command.connection_event)
    if not connection_update.applied or connection_update.snapshot is None:
        # A stale/conflicting cursor never advances either projection.
        return TtsOperationBridgeResult(None, command.operation_state, connection_update)

    outcome = dispatch(
        gateway,
        command.request,
        submission_transport=submission_transport,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
        **dispatch_dependencies,
    )
    # Only successful restart branches advance the durable operation.  A
    # failure result is still exposed verbatim, while its prior state remains.
    final_operation = next_operation if outcome.kind in {
        "fresh_submission", "checkpoint_continuation", "already_delivered"
    } else command.operation_state
    return TtsOperationBridgeResult(outcome, final_operation, connection_update)


bridge_tts_operation = dispatch_tts_restart_operation

__all__ = [
    "TtsOperationBridgeCommand",
    "TtsOperationBridgeResult",
    "bridge_tts_operation",
    "dispatch_tts_restart_operation",
]
