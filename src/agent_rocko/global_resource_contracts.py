"""Strict workload attribution contracts for AR's global resource broker."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .bounded_json import loads_bounded_json
from .resource_contracts import AdmissionClass, ReservationRecord, ResourceVector


GLOBAL_RESOURCE_SCHEMA_VERSION = 1
MAX_GLOBAL_RESOURCE_JSON_BYTES = 262_144
MAX_RESOURCE_LEASE_DURATION_NS = 7 * 24 * 60 * 60 * 1_000_000_000
MAX_PROVIDER_QUOTA_WINDOW_NS = 31 * 24 * 60 * 60 * 1_000_000_000
MAX_PROVIDER_QUOTA_VALUE = 10**18
MAX_EXCLUSIVE_WORKSPACES_PER_REQUEST = 64
WORKLOAD_KINDS = (
    "chat",
    "model",
    "review",
    "verification",
    "build",
    "tts",
    "omni",
    "vme",
    "tool",
    "system",
)
WORKLOAD_LEASE_STATUSES = (
    "active",
    "cleanup_required",
    "released",
    "expired",
    "revoked",
)
PROCESS_BINDING_STATUSES = ("active", "stopped")
ACTIVITY_BINDING_KINDS = (
    "tts_job",
    "media_job",
    "comfy_workflow",
    "provider_request",
    "remote_job",
    "browser_session",
    "build_job",
    "download_job",
    "model_residency",
    "native_process_launch",
)
_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_REQUEST_FIELDS = (
    "schema_version",
    "request_id",
    "operation_id",
    "workload_id",
    "workload_kind",
    "owner_instance_id",
    "admission_class",
    "requested",
    "submitted_at_ns",
    "lease_duration_ns",
    "priority",
    "preemptible",
)
_REQUEST_OPTIONAL_FIELDS = (
    "provider_token_budget_by_provider",
    "provider_cost_microunits_budget_by_provider",
    "exclusive_workspace_ids",
)
_PROVIDER_QUOTA_LIMIT_FIELDS = (
    "schema_version",
    "provider_id",
    "window_duration_ns",
    "token_limit",
    "cost_limit_microunits",
)
_PROVIDER_QUOTA_USAGE_FIELDS = (
    "schema_version",
    "provider_id",
    "window_start_ns",
    "window_end_ns",
    "token_limit",
    "cost_limit_microunits",
    "tokens_consumed",
    "cost_microunits_consumed",
    "tokens_remaining",
    "cost_microunits_remaining",
    "reservation_count",
)
_RECEIPT_FIELDS = (
    "schema_version",
    "broker_id",
    "request_sha256",
    "request",
    "reservation_record",
    "lease_id",
    "fencing_token",
    "admitted_at_ns",
    "expires_at_ns",
    "broker_revision",
)
_OUTCOME_FIELDS = (
    "schema_version",
    "admitted",
    "reason",
    "receipt",
    "replayed",
)
_LEASE_VIEW_FIELDS = (
    "schema_version",
    "status",
    "receipt",
    "terminal_at_ns",
    "terminal_reason",
)
_PROCESS_BINDING_FIELDS = (
    "schema_version",
    "lease_id",
    "fencing_token",
    "owner_instance_id",
    "operation_id",
    "workload_id",
    "pid",
    "process_start_token",
    "bound_at_ns",
    "status",
    "stopped_at_ns",
    "stop_reason",
)
_ACTIVITY_BINDING_FIELDS = (
    "schema_version",
    "lease_id",
    "fencing_token",
    "owner_instance_id",
    "operation_id",
    "workload_id",
    "activity_kind",
    "activity_id",
    "bound_at_ns",
    "status",
    "stopped_at_ns",
    "stop_reason",
)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _strict_mapping(
    value: Any,
    *,
    field: str,
    expected: tuple[str, ...],
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [key for key in expected if key not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        details = [f"missing={','.join(missing)}"] if missing else []
        if unexpected:
            details.append(f"unexpected={','.join(unexpected)}")
        raise ValueError(f"{field} has incorrect fields: {'; '.join(details)}")
    return {key: value[key] for key in expected}


def _strict_mapping_with_optional(
    value: Any,
    *,
    field: str,
    expected: tuple[str, ...],
    optional: tuple[str, ...],
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [key for key in expected if key not in value]
    allowed = frozenset((*expected, *optional))
    unexpected = sorted(key for key in value if key not in allowed)
    if missing or unexpected:
        details = [f"missing={','.join(missing)}"] if missing else []
        if unexpected:
            details.append(f"unexpected={','.join(unexpected)}")
        raise ValueError(f"{field} has incorrect fields: {'; '.join(details)}")
    return {key: value[key] for key in value}


def _quota_mapping(value: Any, field: str) -> MappingProxyType:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    normalized: dict[str, int] = {}
    for provider_id, amount in value.items():
        _identifier(provider_id, f"{field} provider_id")
        normalized_amount = _non_negative_int(
            amount,
            f"{field}[{provider_id!r}]",
            maximum=MAX_PROVIDER_QUOTA_VALUE,
        )
        if normalized_amount > 0:
            normalized[provider_id] = normalized_amount
    return MappingProxyType(dict(sorted(normalized.items())))


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field} must match {_ID_PATTERN.pattern}")
    return value


def _positive_int(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _non_negative_int(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError(f"{field} must be null or 1..512 characters")
    return value


@dataclass(frozen=True)
class GlobalProviderQuotaLimit:
    """One provider's durable token/cost ceiling for fixed time windows."""

    schema_version: int
    provider_id: str
    window_duration_ns: int
    token_limit: int
    cost_limit_microunits: int

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.provider_id, "provider_id")
        _positive_int(
            self.window_duration_ns,
            "window_duration_ns",
            maximum=MAX_PROVIDER_QUOTA_WINDOW_NS,
        )
        _non_negative_int(
            self.token_limit,
            "token_limit",
            maximum=MAX_PROVIDER_QUOTA_VALUE,
        )
        _non_negative_int(
            self.cost_limit_microunits,
            "cost_limit_microunits",
            maximum=MAX_PROVIDER_QUOTA_VALUE,
        )
        if self.token_limit == 0 and self.cost_limit_microunits == 0:
            raise ValueError("provider quota must limit tokens, cost, or both")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "provider_id": self.provider_id,
            "window_duration_ns": self.window_duration_ns,
            "token_limit": self.token_limit,
            "cost_limit_microunits": self.cost_limit_microunits,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalProviderQuotaLimit":
        fields = _strict_mapping(
            value,
            field="provider_quota_limit",
            expected=_PROVIDER_QUOTA_LIMIT_FIELDS,
        )
        return cls(**fields)

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalProviderQuotaLimit":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalProviderQuotaUsage:
    """Immutable current-window provider quota accounting evidence."""

    schema_version: int
    provider_id: str
    window_start_ns: int
    window_end_ns: int
    token_limit: int
    cost_limit_microunits: int
    tokens_consumed: int
    cost_microunits_consumed: int
    tokens_remaining: int
    cost_microunits_remaining: int
    reservation_count: int

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.provider_id, "provider_id")
        _non_negative_int(self.window_start_ns, "window_start_ns")
        _positive_int(self.window_end_ns, "window_end_ns")
        if self.window_end_ns <= self.window_start_ns:
            raise ValueError("window_end_ns must follow window_start_ns")
        for name in (
            "token_limit",
            "cost_limit_microunits",
            "tokens_consumed",
            "cost_microunits_consumed",
            "tokens_remaining",
            "cost_microunits_remaining",
            "reservation_count",
        ):
            _non_negative_int(
                getattr(self, name),
                name,
                maximum=MAX_PROVIDER_QUOTA_VALUE,
            )
        if self.tokens_remaining != max(0, self.token_limit - self.tokens_consumed):
            raise ValueError("tokens_remaining is inconsistent")
        if self.cost_microunits_remaining != max(
            0,
            self.cost_limit_microunits - self.cost_microunits_consumed,
        ):
            raise ValueError("cost_microunits_remaining is inconsistent")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "provider_id": self.provider_id,
            "window_start_ns": self.window_start_ns,
            "window_end_ns": self.window_end_ns,
            "token_limit": self.token_limit,
            "cost_limit_microunits": self.cost_limit_microunits,
            "tokens_consumed": self.tokens_consumed,
            "cost_microunits_consumed": self.cost_microunits_consumed,
            "tokens_remaining": self.tokens_remaining,
            "cost_microunits_remaining": self.cost_microunits_remaining,
            "reservation_count": self.reservation_count,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalProviderQuotaUsage":
        fields = _strict_mapping(
            value,
            field="provider_quota_usage",
            expected=_PROVIDER_QUOTA_USAGE_FIELDS,
        )
        return cls(**fields)

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalProviderQuotaUsage":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceRequest:
    """One fully attributed request for atomic global resource admission."""

    schema_version: int
    request_id: str
    operation_id: str
    workload_id: str
    workload_kind: str
    owner_instance_id: str
    admission_class: AdmissionClass
    requested: ResourceVector
    submitted_at_ns: int
    lease_duration_ns: int
    priority: int
    preemptible: bool
    provider_token_budget_by_provider: dict[str, int] = field(default_factory=dict)
    provider_cost_microunits_budget_by_provider: dict[str, int] = field(
        default_factory=dict
    )
    exclusive_workspace_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.request_id, "request_id")
        _identifier(self.operation_id, "operation_id")
        _identifier(self.workload_id, "workload_id")
        _identifier(self.owner_instance_id, "owner_instance_id")
        if self.workload_kind not in WORKLOAD_KINDS:
            raise ValueError("workload_kind is unsupported")
        if not isinstance(self.admission_class, AdmissionClass):
            object.__setattr__(
                self,
                "admission_class",
                AdmissionClass.from_dict(self.admission_class),
            )
        if not isinstance(self.requested, ResourceVector):
            object.__setattr__(
                self,
                "requested",
                ResourceVector.from_dict(self.requested),
            )
        _positive_int(self.submitted_at_ns, "submitted_at_ns")
        _positive_int(
            self.lease_duration_ns,
            "lease_duration_ns",
            maximum=MAX_RESOURCE_LEASE_DURATION_NS,
        )
        _non_negative_int(self.priority, "priority", maximum=1_000)
        if not isinstance(self.preemptible, bool):
            raise TypeError("preemptible must be a boolean")
        object.__setattr__(
            self,
            "provider_token_budget_by_provider",
            _quota_mapping(
                self.provider_token_budget_by_provider,
                "provider_token_budget_by_provider",
            ),
        )
        object.__setattr__(
            self,
            "provider_cost_microunits_budget_by_provider",
            _quota_mapping(
                self.provider_cost_microunits_budget_by_provider,
                "provider_cost_microunits_budget_by_provider",
            ),
        )
        quota_providers = set(self.provider_token_budget_by_provider) | set(
            self.provider_cost_microunits_budget_by_provider
        )
        if any(
            self.requested.provider_slots_by_provider.get(provider_id, 0) < 1
            for provider_id in quota_providers
        ):
            raise ValueError(
                "provider quota budgets require a matching provider slot reservation"
            )
        if not isinstance(self.exclusive_workspace_ids, tuple):
            raise TypeError("exclusive_workspace_ids must be a tuple")
        if len(self.exclusive_workspace_ids) > MAX_EXCLUSIVE_WORKSPACES_PER_REQUEST:
            raise ValueError("exclusive_workspace_ids exceeds its limit")
        workspaces = tuple(
            sorted(
                _identifier(workspace_id, "exclusive_workspace_id")
                for workspace_id in self.exclusive_workspace_ids
            )
        )
        if len(set(workspaces)) != len(workspaces):
            raise ValueError("exclusive_workspace_ids must be unique")
        object.__setattr__(self, "exclusive_workspace_ids", workspaces)
        if not any(
            (
                self.requested.cpu_millicores,
                self.requested.ram_bytes,
                self.requested.process_slots,
                self.requested.io_read_bytes_per_second,
                self.requested.io_write_bytes_per_second,
                self.requested.network_receive_bytes_per_second,
                self.requested.network_send_bytes_per_second,
                *self.requested.vram_bytes_by_device.values(),
                *self.requested.provider_slots_by_provider.values(),
            )
        ):
            raise ValueError("requested resources must contain a positive quantity")

    def as_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "workload_kind": self.workload_kind,
            "owner_instance_id": self.owner_instance_id,
            "admission_class": self.admission_class.as_dict(),
            "requested": self.requested.as_dict(),
            "submitted_at_ns": self.submitted_at_ns,
            "lease_duration_ns": self.lease_duration_ns,
            "priority": self.priority,
            "preemptible": self.preemptible,
        }
        if self.provider_token_budget_by_provider:
            result["provider_token_budget_by_provider"] = dict(
                self.provider_token_budget_by_provider
            )
        if self.provider_cost_microunits_budget_by_provider:
            result["provider_cost_microunits_budget_by_provider"] = dict(
                self.provider_cost_microunits_budget_by_provider
            )
        if self.exclusive_workspace_ids:
            result["exclusive_workspace_ids"] = list(
                self.exclusive_workspace_ids
            )
        return result

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceRequest":
        fields = _strict_mapping_with_optional(
            value,
            field="request",
            expected=_REQUEST_FIELDS,
            optional=_REQUEST_OPTIONAL_FIELDS,
        )
        workspace_ids = fields.get("exclusive_workspace_ids", ())
        if not isinstance(workspace_ids, (list, tuple)):
            raise TypeError("exclusive_workspace_ids must be an array")
        return cls(
            schema_version=fields["schema_version"],
            request_id=fields["request_id"],
            operation_id=fields["operation_id"],
            workload_id=fields["workload_id"],
            workload_kind=fields["workload_kind"],
            owner_instance_id=fields["owner_instance_id"],
            admission_class=(
                fields["admission_class"]
                if isinstance(fields["admission_class"], AdmissionClass)
                else AdmissionClass.from_dict(fields["admission_class"])
            ),
            requested=(
                fields["requested"]
                if isinstance(fields["requested"], ResourceVector)
                else ResourceVector.from_dict(fields["requested"])
            ),
            submitted_at_ns=fields["submitted_at_ns"],
            lease_duration_ns=fields["lease_duration_ns"],
            priority=fields["priority"],
            preemptible=fields["preemptible"],
            provider_token_budget_by_provider=dict(
                fields.get("provider_token_budget_by_provider", {})
            ),
            provider_cost_microunits_budget_by_provider=dict(
                fields.get("provider_cost_microunits_budget_by_provider", {})
            ),
            exclusive_workspace_ids=tuple(workspace_ids),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceRequest":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceLeaseReceipt:
    """Immutable current receipt for one admitted global resource lease."""

    schema_version: int
    broker_id: str
    request_sha256: str
    request: GlobalResourceRequest
    reservation_record: ReservationRecord
    lease_id: str
    fencing_token: int
    admitted_at_ns: int
    expires_at_ns: int
    broker_revision: int

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.broker_id, "broker_id")
        if not isinstance(self.request_sha256, str) or _SHA256_PATTERN.fullmatch(
            self.request_sha256
        ) is None:
            raise ValueError("request_sha256 must be lowercase SHA-256")
        if not isinstance(self.request, GlobalResourceRequest):
            object.__setattr__(
                self, "request", GlobalResourceRequest.from_dict(self.request)
            )
        if not isinstance(self.reservation_record, ReservationRecord):
            object.__setattr__(
                self,
                "reservation_record",
                ReservationRecord.from_dict(self.reservation_record),
            )
        _identifier(self.lease_id, "lease_id")
        _positive_int(self.fencing_token, "fencing_token")
        _positive_int(self.admitted_at_ns, "admitted_at_ns")
        _positive_int(self.expires_at_ns, "expires_at_ns")
        _positive_int(self.broker_revision, "broker_revision")
        if self.request.sha256() != self.request_sha256:
            raise ValueError("request_sha256 does not match request")
        if self.expires_at_ns <= self.admitted_at_ns:
            raise ValueError("expires_at_ns must follow admitted_at_ns")
        if self.reservation_record.request_id != self.request.request_id:
            raise ValueError("reservation request identity mismatch")
        if self.reservation_record.record_id != self.request.request_id:
            raise ValueError("reservation record identity mismatch")
        if self.reservation_record.admission_class != self.request.admission_class:
            raise ValueError("reservation admission class mismatch")
        if self.reservation_record.reserved != self.request.requested:
            raise ValueError("reservation resource vector mismatch")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "broker_id": self.broker_id,
            "request_sha256": self.request_sha256,
            "request": self.request.as_dict(),
            "reservation_record": self.reservation_record.as_dict(),
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "admitted_at_ns": self.admitted_at_ns,
            "expires_at_ns": self.expires_at_ns,
            "broker_revision": self.broker_revision,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceLeaseReceipt":
        fields = _strict_mapping(value, field="receipt", expected=_RECEIPT_FIELDS)
        return cls(
            schema_version=fields["schema_version"],
            broker_id=fields["broker_id"],
            request_sha256=fields["request_sha256"],
            request=(
                fields["request"]
                if isinstance(fields["request"], GlobalResourceRequest)
                else GlobalResourceRequest.from_dict(fields["request"])
            ),
            reservation_record=(
                fields["reservation_record"]
                if isinstance(fields["reservation_record"], ReservationRecord)
                else ReservationRecord.from_dict(fields["reservation_record"])
            ),
            lease_id=fields["lease_id"],
            fencing_token=fields["fencing_token"],
            admitted_at_ns=fields["admitted_at_ns"],
            expires_at_ns=fields["expires_at_ns"],
            broker_revision=fields["broker_revision"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceLeaseReceipt":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceAdmissionOutcome:
    """Typed admission result; a rejection never carries a lease receipt."""

    schema_version: int
    admitted: bool
    reason: str | None
    receipt: GlobalResourceLeaseReceipt | None
    replayed: bool

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        if not isinstance(self.admitted, bool) or not isinstance(self.replayed, bool):
            raise TypeError("admitted and replayed must be booleans")
        normalized_reason = _optional_text(self.reason, "reason")
        object.__setattr__(self, "reason", normalized_reason)
        if self.receipt is not None and not isinstance(
            self.receipt, GlobalResourceLeaseReceipt
        ):
            object.__setattr__(
                self,
                "receipt",
                GlobalResourceLeaseReceipt.from_dict(self.receipt),
            )
        if self.admitted:
            if self.reason is not None or self.receipt is None:
                raise ValueError("admitted outcome requires only a receipt")
        elif self.reason is None or self.receipt is not None or self.replayed:
            raise ValueError("rejected outcome requires only a reason")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "admitted": self.admitted,
            "reason": self.reason,
            "receipt": None if self.receipt is None else self.receipt.as_dict(),
            "replayed": self.replayed,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceAdmissionOutcome":
        fields = _strict_mapping(value, field="outcome", expected=_OUTCOME_FIELDS)
        return cls(
            schema_version=fields["schema_version"],
            admitted=fields["admitted"],
            reason=fields["reason"],
            receipt=(
                None
                if fields["receipt"] is None
                else (
                    fields["receipt"]
                    if isinstance(fields["receipt"], GlobalResourceLeaseReceipt)
                    else GlobalResourceLeaseReceipt.from_dict(fields["receipt"])
                )
            ),
            replayed=fields["replayed"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceAdmissionOutcome":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceLeaseView:
    """Current active or terminal view of one broker-owned workload lease."""

    schema_version: int
    status: str
    receipt: GlobalResourceLeaseReceipt
    terminal_at_ns: int | None
    terminal_reason: str | None

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        if self.status not in WORKLOAD_LEASE_STATUSES:
            raise ValueError("status is unsupported")
        if not isinstance(self.receipt, GlobalResourceLeaseReceipt):
            object.__setattr__(
                self,
                "receipt",
                GlobalResourceLeaseReceipt.from_dict(self.receipt),
            )
        if self.status == "active":
            if self.terminal_at_ns is not None or self.terminal_reason is not None:
                raise ValueError("active lease cannot have terminal fields")
        else:
            _positive_int(self.terminal_at_ns, "terminal_at_ns")
            _optional_text(self.terminal_reason, "terminal_reason")
            if self.terminal_reason is None:
                raise ValueError("terminal lease requires terminal_reason")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "receipt": self.receipt.as_dict(),
            "terminal_at_ns": self.terminal_at_ns,
            "terminal_reason": self.terminal_reason,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceLeaseView":
        fields = _strict_mapping(value, field="lease_view", expected=_LEASE_VIEW_FIELDS)
        return cls(
            schema_version=fields["schema_version"],
            status=fields["status"],
            receipt=(
                fields["receipt"]
                if isinstance(fields["receipt"], GlobalResourceLeaseReceipt)
                else GlobalResourceLeaseReceipt.from_dict(fields["receipt"])
            ),
            terminal_at_ns=fields["terminal_at_ns"],
            terminal_reason=fields["terminal_reason"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceLeaseView":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceProcessBinding:
    """One PID identity bound to an exact fenced workload lease."""

    schema_version: int
    lease_id: str
    fencing_token: int
    owner_instance_id: str
    operation_id: str
    workload_id: str
    pid: int
    process_start_token: str
    bound_at_ns: int
    status: str
    stopped_at_ns: int | None
    stop_reason: str | None
    process_group_id: int | None = None

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.lease_id, "lease_id")
        _positive_int(self.fencing_token, "fencing_token")
        _identifier(self.owner_instance_id, "owner_instance_id")
        _identifier(self.operation_id, "operation_id")
        _identifier(self.workload_id, "workload_id")
        _positive_int(self.pid, "pid", maximum=4_294_967_295)
        if self.process_group_id is not None:
            _positive_int(self.process_group_id, "process_group_id", maximum=4_294_967_295)
            if self.process_group_id != self.pid:
                raise ValueError("owned process group must have this PID as its leader")
        _identifier(self.process_start_token, "process_start_token")
        _positive_int(self.bound_at_ns, "bound_at_ns")
        if self.status not in PROCESS_BINDING_STATUSES:
            raise ValueError("process binding status is unsupported")
        if self.status == "active":
            if self.stopped_at_ns is not None or self.stop_reason is not None:
                raise ValueError("active process binding cannot have stop fields")
        else:
            _positive_int(self.stopped_at_ns, "stopped_at_ns")
            if self.stopped_at_ns < self.bound_at_ns:
                raise ValueError("stopped_at_ns cannot precede bound_at_ns")
            _optional_text(self.stop_reason, "stop_reason")
            if self.stop_reason is None:
                raise ValueError("stopped process binding requires stop_reason")

    def as_dict(self) -> dict[str, Any]:
        value = {
            "schema_version": self.schema_version,
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "owner_instance_id": self.owner_instance_id,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "pid": self.pid,
            "process_start_token": self.process_start_token,
            "bound_at_ns": self.bound_at_ns,
            "status": self.status,
            "stopped_at_ns": self.stopped_at_ns,
            "stop_reason": self.stop_reason,
        }
        if self.process_group_id is not None:
            value["process_group_id"] = self.process_group_id
        return value

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceProcessBinding":
        fields = _strict_mapping_with_optional(
            value,
            field="process_binding",
            expected=_PROCESS_BINDING_FIELDS,
            optional=("process_group_id",),
        )
        if "process_group_id" in fields and fields["process_group_id"] is None:
            raise ValueError("process group identity cannot be null")
        return cls(**fields)

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceProcessBinding":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalResourceActivityBinding:
    """One non-process activity bound to an exact fenced workload lease."""

    schema_version: int
    lease_id: str
    fencing_token: int
    owner_instance_id: str
    operation_id: str
    workload_id: str
    activity_kind: str
    activity_id: str
    bound_at_ns: int
    status: str
    stopped_at_ns: int | None
    stop_reason: str | None
    local_owner_pid: int | None = None
    local_owner_start_token: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.lease_id, "lease_id")
        _positive_int(self.fencing_token, "fencing_token")
        _identifier(self.owner_instance_id, "owner_instance_id")
        _identifier(self.operation_id, "operation_id")
        _identifier(self.workload_id, "workload_id")
        if self.activity_kind not in ACTIVITY_BINDING_KINDS:
            raise ValueError("activity_kind is unsupported")
        if self.local_owner_pid is not None or self.local_owner_start_token is not None:
            if self.activity_kind not in {"provider_request", "model_residency"}:
                raise ValueError("local owner requires a synchronous request or model residency")
            _positive_int(self.local_owner_pid, "local_owner_pid", maximum=4_294_967_295)
            _identifier(self.local_owner_start_token, "local_owner_start_token")
        if self.activity_kind == "model_residency" and self.local_owner_pid is None:
            raise ValueError("model residency requires an exact local session owner")
        _identifier(self.activity_id, "activity_id")
        _positive_int(self.bound_at_ns, "bound_at_ns")
        if self.status not in PROCESS_BINDING_STATUSES:
            raise ValueError("activity binding status is unsupported")
        if self.status == "active":
            if self.stopped_at_ns is not None or self.stop_reason is not None:
                raise ValueError("active activity binding cannot have stop fields")
        else:
            _positive_int(self.stopped_at_ns, "stopped_at_ns")
            if self.stopped_at_ns < self.bound_at_ns:
                raise ValueError("stopped_at_ns cannot precede bound_at_ns")
            _optional_text(self.stop_reason, "stop_reason")
            if self.stop_reason is None:
                raise ValueError("stopped activity binding requires stop_reason")

    def as_dict(self) -> dict[str, Any]:
        value = {
            "schema_version": self.schema_version,
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "owner_instance_id": self.owner_instance_id,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "activity_kind": self.activity_kind,
            "activity_id": self.activity_id,
            "bound_at_ns": self.bound_at_ns,
            "status": self.status,
            "stopped_at_ns": self.stopped_at_ns,
            "stop_reason": self.stop_reason,
        }
        if self.local_owner_pid is not None:
            value.update(local_owner_pid=self.local_owner_pid,
                         local_owner_start_token=self.local_owner_start_token)
        return value

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceActivityBinding":
        fields = _strict_mapping_with_optional(
            value,
            field="activity_binding",
            expected=_ACTIVITY_BINDING_FIELDS,
            optional=("local_owner_pid", "local_owner_start_token"),
        )
        if any(key in fields for key in ("local_owner_pid", "local_owner_start_token")):
            if fields.get("local_owner_pid") is None or fields.get("local_owner_start_token") is None:
                raise ValueError("local owner identity requires both non-null fields")
        return cls(**fields)

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceActivityBinding":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


__all__ = [
    "GLOBAL_RESOURCE_SCHEMA_VERSION",
    "MAX_GLOBAL_RESOURCE_JSON_BYTES",
    "MAX_RESOURCE_LEASE_DURATION_NS",
    "MAX_PROVIDER_QUOTA_WINDOW_NS",
    "MAX_PROVIDER_QUOTA_VALUE",
    "MAX_EXCLUSIVE_WORKSPACES_PER_REQUEST",
    "WORKLOAD_KINDS",
    "WORKLOAD_LEASE_STATUSES",
    "PROCESS_BINDING_STATUSES",
    "ACTIVITY_BINDING_KINDS",
    "GlobalProviderQuotaLimit",
    "GlobalProviderQuotaUsage",
    "GlobalResourceRequest",
    "GlobalResourceLeaseReceipt",
    "GlobalResourceAdmissionOutcome",
    "GlobalResourceLeaseView",
    "GlobalResourceProcessBinding",
    "GlobalResourceActivityBinding",
]
