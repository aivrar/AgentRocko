"""H2-governed reviewed browser, computer, and creator service operations."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .global_resource_broker import GlobalResourceBroker
from .log_failure_note import note_failure
from .mediated_backend_tools import BACKEND_FAMILIES, MediatedBackendToolBinding
from .mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_RESULT_BYTES,
    MediatedToolContext,
    MediatedToolDefinition,
    MediatedToolHandler,
)
from .operation_debug_log import OperationDebugLog
from .resource_contracts import ResourceVector


MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION = 1
MAX_MEDIATED_EXTERNAL_OPERATIONS = 64
MAX_MEDIATED_EXTERNAL_TIMEOUT_SECONDS = 3600.0
EXTERNAL_OPERATION_ACTIVITY_KIND = {
    "browser": "provider_request",
    "computer": "provider_request",
    "creator": "media_job",
}

_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_VERSION = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")
_SCALAR_RESOURCE_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
)


class MediatedExternalOperationError(RuntimeError):
    """A reviewed external operation violated its H1/H2 boundary."""


class MediatedExternalOperationCancelled(MediatedExternalOperationError):
    """A reviewed external operation was cancelled."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{name} must be a lowercase dotted identifier")
    return value


def _clone_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


def _resources_fit(required: ResourceVector, available: ResourceVector) -> bool:
    if any(
        getattr(required, field) > getattr(available, field)
        for field in _SCALAR_RESOURCE_FIELDS
    ):
        return False
    if any(
        amount > available.vram_bytes_by_device.get(device, 0)
        for device, amount in required.vram_bytes_by_device.items()
    ):
        return False
    return not any(
        amount > available.provider_slots_by_provider.get(provider, 0)
        for provider, amount in required.provider_slots_by_provider.items()
    )


@dataclass(frozen=True)
class ReviewedExternalOperation:
    """One exact connector operation and its minimum resource envelope."""

    operation_id: str
    family: str
    version: str
    description: str
    argument_schema: Mapping[str, Any]
    required_resources: ResourceVector
    timeout_seconds: float
    max_result_bytes: int = MAX_MEDIATED_TOOL_RESULT_BYTES

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "operation_id",
            _identifier(self.operation_id, "operation_id"),
        )
        if self.family not in EXTERNAL_OPERATION_ACTIVITY_KIND:
            raise ValueError(
                "reviewed external operation family must be browser, computer, or creator"
            )
        prefix, _, _ = BACKEND_FAMILIES[self.family]
        if not self.operation_id.startswith(prefix):
            raise ValueError("external operation ID does not match its family")
        if (
            not isinstance(self.version, str)
            or _VERSION.fullmatch(self.version) is None
        ):
            raise ValueError("external operation version is invalid")
        if (
            not isinstance(self.description, str)
            or not self.description.strip()
            or len(self.description) > 1024
        ):
            raise ValueError("external operation description is invalid")
        if not isinstance(self.required_resources, ResourceVector):
            raise TypeError("required_resources must be a ResourceVector")
        if not any(self.required_resources.as_dict().values()):
            raise ValueError(
                "external operation must declare a positive resource floor"
            )
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 1
            <= float(self.timeout_seconds)
            <= MAX_MEDIATED_EXTERNAL_TIMEOUT_SECONDS
        ):
            raise ValueError(
                "external operation timeout is outside its supported bound"
            )
        object.__setattr__(self, "timeout_seconds", float(self.timeout_seconds))
        if (
            isinstance(self.max_result_bytes, bool)
            or not isinstance(self.max_result_bytes, int)
            or not 1 <= self.max_result_bytes <= MAX_MEDIATED_TOOL_RESULT_BYTES
        ):
            raise ValueError("external operation result bound is invalid")
        # Reuse the canonical definition validator to freeze and validate the
        # caller-visible schema before the catalog computes its identity.
        _, authority, skill_id = BACKEND_FAMILIES[self.family]
        validated = MediatedToolDefinition(
            tool_id=self.operation_id,
            version=self.version,
            description=self.description,
            category=self.family,
            effect="external_effect",
            required_authorities=(authority, "tool.invoke"),
            required_skill_ids=(skill_id,),
            argument_schema=self.argument_schema,
            approval_required=True,
            max_result_bytes=self.max_result_bytes,
        )
        object.__setattr__(self, "argument_schema", validated.argument_schema)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION,
            "operation_id": self.operation_id,
            "family": self.family,
            "version": self.version,
            "description": self.description,
            "argument_schema": _clone_json(self.argument_schema),
            "required_resources": self.required_resources.as_dict(),
            "timeout_seconds": self.timeout_seconds,
            "max_result_bytes": self.max_result_bytes,
            "activity_kind": EXTERNAL_OPERATION_ACTIVITY_KIND[self.family],
        }


@dataclass(frozen=True)
class ReviewedExternalOperationBinding:
    operation: ReviewedExternalOperation
    backend_id: str
    backend_version: str
    handler: MediatedToolHandler = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.operation, ReviewedExternalOperation):
            raise TypeError("operation must be a ReviewedExternalOperation")
        object.__setattr__(
            self, "backend_id", _identifier(self.backend_id, "backend_id")
        )
        if (
            not isinstance(self.backend_version, str)
            or _VERSION.fullmatch(self.backend_version) is None
        ):
            raise ValueError("backend_version is invalid")
        if not callable(self.handler):
            raise TypeError("external operation handler must be callable")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION,
            "operation": self.operation.as_dict(),
            "backend_id": self.backend_id,
            "backend_version": self.backend_version,
        }


class ReviewedExternalOperationCatalog:
    """Seal reviewed connector operations into canonical backend bindings."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        bindings: Sequence[ReviewedExternalOperationBinding],
        *,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        normalized = tuple(bindings)
        if not normalized or len(normalized) > MAX_MEDIATED_EXTERNAL_OPERATIONS:
            raise ValueError("external operation catalog size is outside its bound")
        if any(
            not isinstance(binding, ReviewedExternalOperationBinding)
            for binding in normalized
        ):
            raise TypeError("external operation catalog contains an invalid binding")
        ids = [binding.operation.operation_id for binding in normalized]
        if len(ids) != len(set(ids)):
            raise ValueError(
                "external operation catalog contains duplicate operation IDs"
            )
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.broker = broker
        self.bindings = tuple(
            sorted(normalized, key=lambda binding: binding.operation.operation_id)
        )
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.catalog_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION,
                    "bindings": [binding.as_dict() for binding in self.bindings],
                }
            )
        ).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "bindings": [binding.as_dict() for binding in self.bindings],
            "ambient_discovery": False,
            "generic_execution_allowed": False,
        }

    def backend_bindings(self) -> tuple[MediatedBackendToolBinding, ...]:
        return tuple(self._backend_binding(binding) for binding in self.bindings)

    def _backend_binding(
        self,
        binding: ReviewedExternalOperationBinding,
    ) -> MediatedBackendToolBinding:
        operation = binding.operation
        _, authority, skill_id = BACKEND_FAMILIES[operation.family]
        definition = MediatedToolDefinition(
            tool_id=operation.operation_id,
            version=operation.version,
            description=operation.description,
            category=operation.family,
            effect="external_effect",
            required_authorities=(authority, "tool.invoke"),
            required_skill_ids=(skill_id,),
            argument_schema=_clone_json(operation.argument_schema),
            approval_required=True,
            max_result_bytes=operation.max_result_bytes,
            implementation_sha256=self.catalog_sha256,
        )
        return MediatedBackendToolBinding(
            backend_id=binding.backend_id,
            backend_family=operation.family,
            backend_version=binding.backend_version,
            backend_configuration_sha256=self.catalog_sha256,
            definition=definition,
            handler=self._handler(binding),
        )

    @staticmethod
    def _cancelled(context: MediatedToolContext) -> bool:
        return context.cancellation is not None and context.cancellation.is_set()

    def _emit(
        self,
        context: MediatedToolContext,
        operation: ReviewedExternalOperation,
        *,
        event_type: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="mediated_external_operation",
            message=message,
            correlation={
                "operation_id": context.operation_id,
                "workload_id": context.workload_id,
                "invocation_id": context.invocation_id,
                "lease_id": context.lease_id,
            },
            details={
                "external_operation_id": operation.operation_id,
                "external_family": operation.family,
                "catalog_sha256": self.catalog_sha256,
                **dict(details),
            },
            outcome=outcome,
            durable=True,
        )

    def _active_receipt(
        self,
        context: MediatedToolContext,
        operation: ReviewedExternalOperation,
        *,
        now_ns: int,
    ):
        self.broker.recover_expired(now_ns=now_ns)
        view = self.broker.lease_view(context.lease_id)
        receipt = view.receipt
        if (
            view.status != "active"
            or receipt.fencing_token != context.fencing_token
            or receipt.request.operation_id != context.operation_id
            or receipt.request.workload_id != context.workload_id
        ):
            raise MediatedExternalOperationError(
                "external operation does not own the exact active H2 lease"
            )
        if not _resources_fit(
            operation.required_resources,
            receipt.request.requested,
        ):
            raise MediatedExternalOperationError(
                "parent H2 resource envelope is below the reviewed operation floor"
            )
        return receipt

    def _handler(
        self,
        binding: ReviewedExternalOperationBinding,
    ) -> MediatedToolHandler:
        operation = binding.operation

        def execute(
            context: MediatedToolContext,
            arguments: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            if self._cancelled(context):
                raise MediatedExternalOperationCancelled(
                    "external operation was cancelled before start"
                )
            started_at_ns = max(int(self.clock_ns()), 1)
            receipt = self._active_receipt(
                context,
                operation,
                now_ns=started_at_ns,
            )
            required_until_ns = started_at_ns + math.ceil(
                operation.timeout_seconds * 1_000_000_000
            )
            if receipt.expires_at_ns <= required_until_ns:
                raise MediatedExternalOperationError(
                    "H2 lease does not cover the reviewed operation timeout"
                )
            activity_kind = EXTERNAL_OPERATION_ACTIVITY_KIND[operation.family]
            activity_id = (
                "external-"
                + hashlib.sha256(
                    (
                        context.invocation_id
                        + operation.operation_id
                        + self.catalog_sha256
                    ).encode("utf-8")
                ).hexdigest()[:48]
            )
            activity_bound = False
            primary_error: BaseException | None = None
            result: dict[str, Any] | None = None
            self._emit(
                context,
                operation,
                event_type="harness.external_operation.started",
                message="Started one exact reviewed external operation.",
                outcome="started",
                details={
                    "activity_id": activity_id,
                    "activity_kind": activity_kind,
                },
            )
            try:
                self.broker.bind_activity(
                    receipt,
                    activity_kind=activity_kind,
                    activity_id=activity_id,
                    now_ns=started_at_ns,
                )
                activity_bound = True
                raw = binding.handler(context, arguments)
                if not isinstance(raw, Mapping):
                    raise TypeError(
                        "external operation handler result must be an object"
                    )
                if self._cancelled(context):
                    raise MediatedExternalOperationCancelled(
                        "external operation was cancelled"
                    )
                completed_at_ns = max(int(self.clock_ns()), started_at_ns)
                if completed_at_ns > required_until_ns:
                    raise MediatedExternalOperationError(
                        "external operation exceeded its reviewed timeout"
                    )
                self._active_receipt(
                    context,
                    operation,
                    now_ns=completed_at_ns,
                )
                result = {
                    "schema_version": MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION,
                    "external_operation_id": operation.operation_id,
                    "external_family": operation.family,
                    "catalog_sha256": self.catalog_sha256,
                    "activity_id": activity_id,
                    "activity_kind": activity_kind,
                    "lease_id": receipt.lease_id,
                    "fencing_token": receipt.fencing_token,
                    "result": dict(raw),
                    "ambient_discovery_used": False,
                    "generic_execution_used": False,
                }
                result_sha256 = hashlib.sha256(_canonical_json(result)).hexdigest()
            except BaseException as error:
                primary_error = error
            finally:
                cleanup_error: BaseException | None = None
                if activity_bound:
                    try:
                        self.broker.confirm_activity_stopped(
                            lease_id=receipt.lease_id,
                            fencing_token=receipt.fencing_token,
                            owner_instance_id=receipt.request.owner_instance_id,
                            operation_id=receipt.request.operation_id,
                            activity_kind=activity_kind,
                            activity_id=activity_id,
                            now_ns=max(int(self.clock_ns()), started_at_ns),
                            reason=(
                                "external_operation_completed"
                                if primary_error is None
                                else "external_operation_failed"
                            ),
                        )
                    except BaseException as error:
                        note_failure("external_operation.cleanup_failed",
                                     "The external operation's activity could not be closed with the resource broker; the operation ends with an error.",
                                     component="mediated_external_operations",
                                     error=error, code="activity_stop_unconfirmed", kind="resource",
                                     correlation={"external_operation_id": getattr(operation, "operation_id", None)})
                        cleanup_error = error
                if cleanup_error is not None:
                    if primary_error is not None and hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "external activity cleanup also failed: "
                            f"{type(cleanup_error).__name__}"
                        )
                    else:
                        primary_error = MediatedExternalOperationError(
                            "external operation ended but H2 cleanup is incomplete"
                        )
            if primary_error is not None:
                self._emit(
                    context,
                    operation,
                    event_type="harness.external_operation.failed",
                    message="Exact reviewed external operation failed.",
                    outcome="failed",
                    level="ERROR",
                    details={
                        "activity_id": activity_id,
                        "exception_type": type(primary_error).__name__,
                    },
                )
                raise primary_error
            if result is None:
                raise MediatedExternalOperationError(
                    "external operation has no terminal result"
                )
            self._emit(
                context,
                operation,
                event_type="harness.external_operation.completed",
                message="Completed one exact reviewed external operation.",
                outcome="completed",
                details={
                    "activity_id": activity_id,
                    "result_sha256": result_sha256,
                },
            )
            return result

        return execute


__all__ = [
    "EXTERNAL_OPERATION_ACTIVITY_KIND",
    "MAX_MEDIATED_EXTERNAL_OPERATIONS",
    "MAX_MEDIATED_EXTERNAL_TIMEOUT_SECONDS",
    "MEDIATED_EXTERNAL_OPERATION_SCHEMA_VERSION",
    "MediatedExternalOperationCancelled",
    "MediatedExternalOperationError",
    "ReviewedExternalOperation",
    "ReviewedExternalOperationBinding",
    "ReviewedExternalOperationCatalog",
]
