"""Deterministic cooperative preemption planning for global resources."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    GlobalResourceLeaseView,
    GlobalResourceRequest,
)
from .resource_authority import ResourceAuthorityState, reserve


GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION = 1
MAX_PREEMPTION_VICTIMS = 64
PREEMPTION_PLAN_STATUSES = (
    "not_required",
    "possible",
    "blocked",
)
PREEMPTION_DISPATCH_STATUSES = (
    "cancellation_accepted",
    "cancellation_refused",
    "dispatch_error",
)
_PLAN_FIELDS = frozenset(
    {
        "schema_version",
        "broker_id",
        "broker_revision",
        "incoming_request_sha256",
        "incoming_operation_id",
        "incoming_workload_id",
        "created_at_ns",
        "status",
        "reason",
        "victims",
    }
)
_DISPATCH_ITEM_FIELDS = frozenset(
    {"lease_id", "fencing_token", "status", "reason"}
)
_DISPATCH_FIELDS = frozenset(
    {
        "schema_version",
        "plan_sha256",
        "dispatched_at_ns",
        "items",
    }
)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_JSON_BYTES:
        raise ValueError("preemption contract exceeds its JSON limit")
    return encoded


def _positive_int(value: Any, field_name: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field_name} exceeds {maximum}")
    return value


def _text(value: Any, field_name: str, *, maximum: int = 512) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"{field_name} must be bounded nonempty text")
    return value


@dataclass(frozen=True)
class GlobalResourcePreemptionPlan:
    """One revision-bound proposal; it never cancels or kills work itself."""

    schema_version: int
    broker_id: str
    broker_revision: int
    incoming_request_sha256: str
    incoming_operation_id: str
    incoming_workload_id: str
    created_at_ns: int
    status: str
    reason: str | None
    victims: tuple[GlobalResourceLeaseView, ...]

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _text(self.broker_id, "broker_id", maximum=256)
        if (
            isinstance(self.broker_revision, bool)
            or not isinstance(self.broker_revision, int)
            or self.broker_revision < 0
        ):
            raise ValueError("broker_revision must be a non-negative integer")
        if (
            not isinstance(self.incoming_request_sha256, str)
            or len(self.incoming_request_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in self.incoming_request_sha256
            )
        ):
            raise ValueError("incoming_request_sha256 must be lowercase SHA-256")
        _text(self.incoming_operation_id, "incoming_operation_id", maximum=256)
        _text(self.incoming_workload_id, "incoming_workload_id", maximum=256)
        _positive_int(self.created_at_ns, "created_at_ns")
        if self.status not in PREEMPTION_PLAN_STATUSES:
            raise ValueError("preemption plan status is unsupported")
        if self.reason is not None:
            _text(self.reason, "reason")
        if not isinstance(self.victims, tuple):
            raise TypeError("victims must be a tuple")
        victims = tuple(
            victim
            if isinstance(victim, GlobalResourceLeaseView)
            else GlobalResourceLeaseView.from_dict(victim)
            for victim in self.victims
        )
        if len(victims) > MAX_PREEMPTION_VICTIMS:
            raise ValueError("preemption victims exceed their limit")
        identities = [victim.receipt.lease_id for victim in victims]
        if len(set(identities)) != len(identities):
            raise ValueError("preemption victim leases must be unique")
        if self.status == "possible" and not victims:
            raise ValueError("possible preemption requires at least one victim")
        if self.status != "possible" and victims:
            raise ValueError("non-actionable preemption plan cannot contain victims")
        if self.status == "blocked" and self.reason is None:
            raise ValueError("blocked preemption plan requires a reason")
        object.__setattr__(self, "victims", victims)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "broker_id": self.broker_id,
            "broker_revision": self.broker_revision,
            "incoming_request_sha256": self.incoming_request_sha256,
            "incoming_operation_id": self.incoming_operation_id,
            "incoming_workload_id": self.incoming_workload_id,
            "created_at_ns": self.created_at_ns,
            "status": self.status,
            "reason": self.reason,
            "victims": [victim.as_dict() for victim in self.victims],
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourcePreemptionPlan":
        if not isinstance(value, Mapping) or frozenset(value) != _PLAN_FIELDS:
            raise ValueError("preemption plan has incorrect fields")
        victims = value["victims"]
        if isinstance(victims, (str, bytes, bytearray)) or not isinstance(
            victims, list
        ):
            raise TypeError("preemption victims must be an array")
        return cls(
            schema_version=value["schema_version"],
            broker_id=value["broker_id"],
            broker_revision=value["broker_revision"],
            incoming_request_sha256=value["incoming_request_sha256"],
            incoming_operation_id=value["incoming_operation_id"],
            incoming_workload_id=value["incoming_workload_id"],
            created_at_ns=value["created_at_ns"],
            status=value["status"],
            reason=value["reason"],
            victims=tuple(
                GlobalResourceLeaseView.from_dict(victim) for victim in victims
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourcePreemptionPlan":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalPreemptionDispatchItem:
    lease_id: str
    fencing_token: int
    status: str
    reason: str | None

    def __post_init__(self) -> None:
        _text(self.lease_id, "lease_id", maximum=256)
        _positive_int(self.fencing_token, "fencing_token")
        if self.status not in PREEMPTION_DISPATCH_STATUSES:
            raise ValueError("preemption dispatch status is unsupported")
        if self.reason is not None:
            _text(self.reason, "reason")
        if self.status != "cancellation_accepted" and self.reason is None:
            raise ValueError("unsuccessful cancellation dispatch requires a reason")

    def as_dict(self) -> dict[str, Any]:
        return {
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "status": self.status,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalPreemptionDispatchItem":
        if not isinstance(value, Mapping) or frozenset(value) != _DISPATCH_ITEM_FIELDS:
            raise ValueError("preemption dispatch item has incorrect fields")
        return cls(**dict(value))


@dataclass(frozen=True)
class GlobalPreemptionDispatchResult:
    schema_version: int
    plan_sha256: str
    dispatched_at_ns: int
    items: tuple[GlobalPreemptionDispatchItem, ...]

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        if (
            not isinstance(self.plan_sha256, str)
            or len(self.plan_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in self.plan_sha256
            )
        ):
            raise ValueError("plan_sha256 must be lowercase SHA-256")
        _positive_int(self.dispatched_at_ns, "dispatched_at_ns")
        if not isinstance(self.items, tuple) or not self.items:
            raise ValueError("preemption dispatch items must be a nonempty tuple")
        items = tuple(
            item
            if isinstance(item, GlobalPreemptionDispatchItem)
            else GlobalPreemptionDispatchItem.from_dict(item)
            for item in self.items
        )
        if len(items) > MAX_PREEMPTION_VICTIMS:
            raise ValueError("preemption dispatch exceeds its victim limit")
        object.__setattr__(self, "items", items)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "plan_sha256": self.plan_sha256,
            "dispatched_at_ns": self.dispatched_at_ns,
            "items": [item.as_dict() for item in self.items],
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalPreemptionDispatchResult":
        if not isinstance(value, Mapping) or frozenset(value) != _DISPATCH_FIELDS:
            raise ValueError("preemption dispatch result has incorrect fields")
        items = value["items"]
        if isinstance(items, (str, bytes, bytearray)) or not isinstance(items, list):
            raise TypeError("preemption dispatch items must be an array")
        return cls(
            schema_version=value["schema_version"],
            plan_sha256=value["plan_sha256"],
            dispatched_at_ns=value["dispatched_at_ns"],
            items=tuple(
                GlobalPreemptionDispatchItem.from_dict(item) for item in items
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalPreemptionDispatchResult":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


def plan_global_resource_preemption(
    broker: GlobalResourceBroker,
    request: GlobalResourceRequest,
    *,
    now_ns: int,
    max_victims: int = MAX_PREEMPTION_VICTIMS,
) -> GlobalResourcePreemptionPlan:
    """Plan the smallest deterministic lower-priority batch victim prefix."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    if not isinstance(request, GlobalResourceRequest):
        raise TypeError("request must be a GlobalResourceRequest")
    now_ns = _positive_int(now_ns, "now_ns")
    max_victims = _positive_int(
        max_victims,
        "max_victims",
        maximum=MAX_PREEMPTION_VICTIMS,
    )
    if now_ns < request.submitted_at_ns:
        raise ValueError("now_ns cannot precede request submission")
    broker.recover_expired(now_ns=now_ns)
    snapshot = broker.snapshot()

    quota_reason = _provider_quota_block_reason(broker, request, now_ns=now_ns)
    if quota_reason is not None:
        return _plan(
            broker,
            snapshot,
            request,
            now_ns,
            status="blocked",
            reason=quota_reason,
        )

    leases = tuple(
        GlobalResourceLeaseView.from_dict(value)
        for value in snapshot["active_leases"]
    )
    reservations = {
        lease.receipt.request.request_id: lease.receipt.reservation_record
        for lease in leases
    }
    requested_workspaces = set(request.exclusive_workspace_ids)
    workspace_conflict_leases = {
        lease.receipt.lease_id
        for lease in leases
        if requested_workspaces
        & set(lease.receipt.request.exclusive_workspace_ids)
    }
    decision, _ = reserve(
        ResourceAuthorityState(broker.budget, reservations),
        _reservation_request(request),
    )
    if decision.admitted and not workspace_conflict_leases:
        return _plan(
            broker,
            snapshot,
            request,
            now_ns,
            status="not_required",
            reason=None,
        )

    candidates = sorted(
        (
            lease
            for lease in leases
            if lease.status == "active"
            and lease.receipt.request.preemptible
            and lease.receipt.request.admission_class.name == "batch"
            and lease.receipt.request.priority < request.priority
        ),
        key=lambda lease: (
            0 if lease.receipt.lease_id in workspace_conflict_leases else 1,
            lease.receipt.request.priority,
            -lease.receipt.admitted_at_ns,
            lease.receipt.request.workload_id,
        ),
    )
    selected: list[GlobalResourceLeaseView] = []
    simulated = dict(reservations)
    remaining_workspace_conflicts = set(workspace_conflict_leases)
    for candidate in candidates[:max_victims]:
        selected.append(candidate)
        simulated.pop(candidate.receipt.request.request_id, None)
        remaining_workspace_conflicts.discard(candidate.receipt.lease_id)
        decision, _ = reserve(
            ResourceAuthorityState(broker.budget, simulated),
            _reservation_request(request),
        )
        if decision.admitted and not remaining_workspace_conflicts:
            return _plan(
                broker,
                snapshot,
                request,
                now_ns,
                status="possible",
                reason=None,
                victims=tuple(selected),
            )
    return _plan(
        broker,
        snapshot,
        request,
        now_ns,
        status="blocked",
        reason="insufficient_preemptible_resources",
    )


def dispatch_global_resource_preemption(
    broker: GlobalResourceBroker,
    plan: GlobalResourcePreemptionPlan,
    cancellation_dispatch: Callable[[GlobalResourceLeaseView], bool],
    *,
    now_ns: int,
) -> GlobalPreemptionDispatchResult:
    """Dispatch one bounded cancellation request per exact planned victim."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    if not isinstance(plan, GlobalResourcePreemptionPlan):
        raise TypeError("plan must be a GlobalResourcePreemptionPlan")
    if plan.status != "possible":
        raise ValueError("only a possible preemption plan can be dispatched")
    if not callable(cancellation_dispatch):
        raise TypeError("cancellation_dispatch must be callable")
    now_ns = _positive_int(now_ns, "now_ns")
    snapshot = broker.snapshot()
    if (
        snapshot["broker_id"] != plan.broker_id
        or snapshot["revision"] != plan.broker_revision
    ):
        raise RuntimeError("preemption plan is stale")
    current = {
        value["receipt"]["lease_id"]: GlobalResourceLeaseView.from_dict(value)
        for value in snapshot["active_leases"]
    }
    for victim in plan.victims:
        observed = current.get(victim.receipt.lease_id)
        if (
            observed is None
            or observed.status != "active"
            or observed.receipt.fencing_token != victim.receipt.fencing_token
            or observed.receipt.request_sha256 != victim.receipt.request_sha256
        ):
            raise RuntimeError("preemption plan victim is stale")

    items: list[GlobalPreemptionDispatchItem] = []
    for victim in plan.victims:
        try:
            accepted = cancellation_dispatch(victim)
            if not isinstance(accepted, bool):
                raise TypeError("cancellation dispatcher must return a boolean")
            status = (
                "cancellation_accepted" if accepted else "cancellation_refused"
            )
            reason = None if accepted else "owner_refused_cancellation"
        except Exception as error:
            status = "dispatch_error"
            reason = f"{type(error).__name__}: cancellation dispatch failed"
        items.append(
            GlobalPreemptionDispatchItem(
                lease_id=victim.receipt.lease_id,
                fencing_token=victim.receipt.fencing_token,
                status=status,
                reason=reason,
            )
        )
    return GlobalPreemptionDispatchResult(
        schema_version=GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION,
        plan_sha256=plan.sha256(),
        dispatched_at_ns=now_ns,
        items=tuple(items),
    )


def _reservation_request(request: GlobalResourceRequest) -> dict[str, Any]:
    return {
        "request_id": request.request_id,
        "admission_class": request.admission_class.as_dict(),
        "requested": request.requested.as_dict(),
    }


def _provider_quota_block_reason(
    broker: GlobalResourceBroker,
    request: GlobalResourceRequest,
    *,
    now_ns: int,
) -> str | None:
    usage = {
        item.provider_id: item
        for item in broker.provider_quota_usage(now_ns=now_ns)
    }
    providers = sorted(
        set(request.provider_token_budget_by_provider)
        | set(request.provider_cost_microunits_budget_by_provider)
    )
    for provider_id in providers:
        current = usage.get(provider_id)
        if current is None:
            return f"provider_quota_not_configured:{provider_id}"
        requested_tokens = request.provider_token_budget_by_provider.get(
            provider_id, 0
        )
        requested_cost = request.provider_cost_microunits_budget_by_provider.get(
            provider_id, 0
        )
        if (
            current.token_limit > 0
            and current.tokens_consumed + requested_tokens > current.token_limit
        ):
            return f"provider_token_quota_exceeded:{provider_id}"
        if (
            current.cost_limit_microunits > 0
            and current.cost_microunits_consumed + requested_cost
            > current.cost_limit_microunits
        ):
            return f"provider_cost_quota_exceeded:{provider_id}"
    return None


def _plan(
    broker: GlobalResourceBroker,
    snapshot: Mapping[str, Any],
    request: GlobalResourceRequest,
    now_ns: int,
    *,
    status: str,
    reason: str | None,
    victims: tuple[GlobalResourceLeaseView, ...] = (),
) -> GlobalResourcePreemptionPlan:
    return GlobalResourcePreemptionPlan(
        schema_version=GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION,
        broker_id=broker.broker_id,
        broker_revision=snapshot["revision"],
        incoming_request_sha256=request.sha256(),
        incoming_operation_id=request.operation_id,
        incoming_workload_id=request.workload_id,
        created_at_ns=now_ns,
        status=status,
        reason=reason,
        victims=victims,
    )


__all__ = [
    "GLOBAL_RESOURCE_PREEMPTION_SCHEMA_VERSION",
    "MAX_PREEMPTION_VICTIMS",
    "PREEMPTION_PLAN_STATUSES",
    "PREEMPTION_DISPATCH_STATUSES",
    "GlobalResourcePreemptionPlan",
    "GlobalPreemptionDispatchItem",
    "GlobalPreemptionDispatchResult",
    "plan_global_resource_preemption",
    "dispatch_global_resource_preemption",
]
