"""Deterministic dependency-ready scheduling over the global resource broker."""

from __future__ import annotations

import hashlib
import json
import heapq
import re
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .resource_concurrency_tuning import AdaptiveResourceConcurrencyController


GLOBAL_WORK_GRAPH_SCHEMA_VERSION = 1
MAX_WORK_GRAPH_ITEMS = 2_048
MAX_WORK_DEPENDENCIES = 256
MAX_WORK_ACCEPTANCE_CHECKS = 256
MAX_WORK_ESTIMATED_DURATION_NS = 7 * 24 * 60 * 60 * 1_000_000_000
MAX_FRONTIER_ITEMS = MAX_WORK_GRAPH_ITEMS
MAX_FRONTIER_ADMISSIONS = 512
_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")
_SCHEDULED_WORK_FIELDS = (
    "request",
    "dependency_workload_ids",
    "estimated_duration_ns",
    "acceptance_check_ids",
)
_GRAPH_FIELDS = ("schema_version", "graph_id", "revision", "items")
_FRONTIER_FIELDS = (
    "graph_id",
    "graph_revision",
    "evaluated_at_ns",
    "ready",
    "waiting_workload_ids",
    "failed_dependency_workload_ids",
)
_ADMISSION_FIELDS = (
    "graph_id",
    "graph_revision",
    "evaluated_at_ns",
    "admitted",
    "backpressured",
    "waiting_workload_ids",
    "failed_dependency_workload_ids",
    "unevaluated_ready_workload_ids",
)
_CLASS_RANK = {"recovery": 0, "interactive": 1, "batch": 2}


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


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_JSON_BYTES:
        raise ValueError("work graph JSON exceeds its persistence limit")
    return encoded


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
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {key: value[key] for key in expected}


def _id_set(values: Iterable[str], field: str) -> frozenset[str]:
    if isinstance(values, (str, bytes, bytearray)):
        raise TypeError(f"{field} must be an iterable of identifiers")
    result = frozenset(_identifier(value, field) for value in values)
    if len(result) > MAX_WORK_GRAPH_ITEMS:
        raise ValueError(f"{field} exceeds the work graph item limit")
    return result


def _array_tuple(value: Any, field: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    return tuple(value)


def _normalized_id_tuple(values: Any, field: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise TypeError(f"{field}s must be a tuple")
    normalized = tuple(_identifier(value, field) for value in values)
    if len(normalized) > MAX_WORK_GRAPH_ITEMS:
        raise ValueError(f"{field}s exceed the work graph item limit")
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field}s must be unique")
    return tuple(sorted(normalized))


@dataclass(frozen=True)
class GlobalScheduledWork:
    """One resource request plus its exact workload dependencies."""

    request: GlobalResourceRequest
    dependency_workload_ids: tuple[str, ...] = ()
    estimated_duration_ns: int = 1
    acceptance_check_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.request, GlobalResourceRequest):
            object.__setattr__(
                self,
                "request",
                GlobalResourceRequest.from_dict(self.request),
            )
        if not isinstance(self.dependency_workload_ids, tuple):
            raise TypeError("dependency_workload_ids must be a tuple")
        if len(self.dependency_workload_ids) > MAX_WORK_DEPENDENCIES:
            raise ValueError("dependency_workload_ids exceeds its limit")
        normalized = tuple(
            _identifier(item, "dependency_workload_id")
            for item in self.dependency_workload_ids
        )
        if len(set(normalized)) != len(normalized):
            raise ValueError("dependency_workload_ids must be unique")
        if self.request.workload_id in normalized:
            raise ValueError("workload cannot depend on itself")
        object.__setattr__(self, "dependency_workload_ids", tuple(sorted(normalized)))
        _positive_int(
            self.estimated_duration_ns,
            "estimated_duration_ns",
            maximum=MAX_WORK_ESTIMATED_DURATION_NS,
        )
        if not isinstance(self.acceptance_check_ids, tuple):
            raise TypeError("acceptance_check_ids must be a tuple")
        if len(self.acceptance_check_ids) > MAX_WORK_ACCEPTANCE_CHECKS:
            raise ValueError("acceptance_check_ids exceeds its limit")
        acceptance = tuple(
            _identifier(item, "acceptance_check_id")
            for item in self.acceptance_check_ids
        )
        if len(set(acceptance)) != len(acceptance):
            raise ValueError("acceptance_check_ids must be unique")
        object.__setattr__(self, "acceptance_check_ids", tuple(sorted(acceptance)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "request": self.request.as_dict(),
            "dependency_workload_ids": list(self.dependency_workload_ids),
            "estimated_duration_ns": self.estimated_duration_ns,
            "acceptance_check_ids": list(self.acceptance_check_ids),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalScheduledWork":
        fields = _strict_mapping(
            value,
            field="scheduled_work",
            expected=_SCHEDULED_WORK_FIELDS,
        )
        dependencies = fields["dependency_workload_ids"]
        if isinstance(dependencies, (str, bytes, bytearray)) or not isinstance(
            dependencies, Sequence
        ):
            raise TypeError("dependency_workload_ids must be an array")
        return cls(
            request=(
                fields["request"]
                if isinstance(fields["request"], GlobalResourceRequest)
                else GlobalResourceRequest.from_dict(fields["request"])
            ),
            dependency_workload_ids=tuple(dependencies),
            estimated_duration_ns=fields["estimated_duration_ns"],
            acceptance_check_ids=_array_tuple(
                fields["acceptance_check_ids"],
                "acceptance_check_ids",
            ),
        )


@dataclass(frozen=True)
class GlobalWorkGraph:
    """One immutable acyclic graph revision submitted to the scheduler."""

    schema_version: int
    graph_id: str
    revision: int
    items: tuple[GlobalScheduledWork, ...]

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_WORK_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.graph_id, "graph_id")
        _positive_int(self.revision, "revision")
        if not isinstance(self.items, tuple):
            raise TypeError("items must be a tuple")
        if not self.items or len(self.items) > MAX_WORK_GRAPH_ITEMS:
            raise ValueError("items must contain between 1 and 2048 entries")
        normalized = tuple(
            item if isinstance(item, GlobalScheduledWork) else GlobalScheduledWork.from_dict(item)
            for item in self.items
        )
        by_workload: dict[str, GlobalScheduledWork] = {}
        request_ids: set[str] = set()
        for item in normalized:
            workload_id = item.request.workload_id
            if workload_id in by_workload:
                raise ValueError("workload_id must be unique within graph")
            if item.request.request_id in request_ids:
                raise ValueError("request_id must be unique within graph")
            by_workload[workload_id] = item
            request_ids.add(item.request.request_id)
        for item in normalized:
            missing = sorted(set(item.dependency_workload_ids) - set(by_workload))
            if missing:
                raise ValueError(
                    f"workload {item.request.workload_id} has unknown dependencies: {missing}"
                )
        _assert_acyclic(by_workload)
        object.__setattr__(
            self,
            "items",
            tuple(sorted(normalized, key=lambda item: item.request.workload_id)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "revision": self.revision,
            "items": [item.as_dict() for item in self.items],
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalWorkGraph":
        fields = _strict_mapping(value, field="work_graph", expected=_GRAPH_FIELDS)
        items = fields["items"]
        if isinstance(items, (str, bytes, bytearray)) or not isinstance(items, Sequence):
            raise TypeError("items must be an array")
        return cls(
            schema_version=fields["schema_version"],
            graph_id=fields["graph_id"],
            revision=fields["revision"],
            items=tuple(
                item if isinstance(item, GlobalScheduledWork) else GlobalScheduledWork.from_dict(item)
                for item in items
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalWorkGraph":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalReadyFrontier:
    """Deterministic projection of runnable, waiting, and failed-dependency work."""

    graph_id: str
    graph_revision: int
    evaluated_at_ns: int
    ready: tuple[GlobalScheduledWork, ...]
    waiting_workload_ids: tuple[str, ...]
    failed_dependency_workload_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.graph_id, "graph_id")
        _positive_int(self.graph_revision, "graph_revision")
        _positive_int(self.evaluated_at_ns, "evaluated_at_ns")
        if not isinstance(self.ready, tuple):
            raise TypeError("ready must be a tuple")
        ready = tuple(
            item if isinstance(item, GlobalScheduledWork) else GlobalScheduledWork.from_dict(item)
            for item in self.ready
        )
        if len(ready) > MAX_FRONTIER_ITEMS:
            raise ValueError("ready exceeds the frontier limit")
        waiting = _normalized_id_tuple(self.waiting_workload_ids, "waiting_workload_id")
        failed = _normalized_id_tuple(
            self.failed_dependency_workload_ids,
            "failed_dependency_workload_id",
        )
        ready_ids = {item.request.workload_id for item in ready}
        if len(ready_ids) != len(ready):
            raise ValueError("ready workload identities must be unique")
        if (ready_ids & set(waiting)) or (ready_ids & set(failed)) or (
            set(waiting) & set(failed)
        ):
            raise ValueError("frontier status groups must not overlap")
        object.__setattr__(self, "ready", ready)
        object.__setattr__(self, "waiting_workload_ids", waiting)
        object.__setattr__(self, "failed_dependency_workload_ids", failed)

    def as_dict(self) -> dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "graph_revision": self.graph_revision,
            "evaluated_at_ns": self.evaluated_at_ns,
            "ready": [item.as_dict() for item in self.ready],
            "waiting_workload_ids": list(self.waiting_workload_ids),
            "failed_dependency_workload_ids": list(
                self.failed_dependency_workload_ids
            ),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalReadyFrontier":
        fields = _strict_mapping(value, field="ready_frontier", expected=_FRONTIER_FIELDS)
        return cls(
            graph_id=fields["graph_id"],
            graph_revision=fields["graph_revision"],
            evaluated_at_ns=fields["evaluated_at_ns"],
            ready=_array_tuple(fields["ready"], "ready"),
            waiting_workload_ids=_array_tuple(
                fields["waiting_workload_ids"], "waiting_workload_ids"
            ),
            failed_dependency_workload_ids=tuple(
                _array_tuple(
                    fields["failed_dependency_workload_ids"],
                    "failed_dependency_workload_ids",
                )
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalReadyFrontier":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


@dataclass(frozen=True)
class GlobalFrontierAdmission:
    """Resource results for one ready-frontier admission pass."""

    graph_id: str
    graph_revision: int
    evaluated_at_ns: int
    admitted: tuple[GlobalResourceLeaseReceipt, ...]
    backpressured: tuple[tuple[str, str], ...]
    waiting_workload_ids: tuple[str, ...]
    failed_dependency_workload_ids: tuple[str, ...]
    unevaluated_ready_workload_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.graph_id, "graph_id")
        _positive_int(self.graph_revision, "graph_revision")
        _positive_int(self.evaluated_at_ns, "evaluated_at_ns")
        if not isinstance(self.admitted, tuple):
            raise TypeError("admitted must be a tuple")
        admitted = tuple(
            item
            if isinstance(item, GlobalResourceLeaseReceipt)
            else GlobalResourceLeaseReceipt.from_dict(item)
            for item in self.admitted
        )
        if len(admitted) > MAX_FRONTIER_ITEMS:
            raise ValueError("admitted exceeds the frontier limit")
        if not isinstance(self.backpressured, tuple):
            raise TypeError("backpressured must be a tuple")
        backpressured: list[tuple[str, str]] = []
        for item in self.backpressured:
            if isinstance(item, Mapping):
                if set(item) != {"workload_id", "reason"}:
                    raise ValueError("backpressured entry has incorrect fields")
                workload_id = item["workload_id"]
                reason = item["reason"]
            elif isinstance(item, tuple) and len(item) == 2:
                workload_id, reason = item
            else:
                raise TypeError("backpressured entries must be pairs")
            workload_id = _identifier(workload_id, "backpressured.workload_id")
            if not isinstance(reason, str) or not reason or len(reason) > 512:
                raise ValueError("backpressured reason must be 1..512 characters")
            backpressured.append((workload_id, reason))
        waiting = _normalized_id_tuple(self.waiting_workload_ids, "waiting_workload_id")
        failed = _normalized_id_tuple(
            self.failed_dependency_workload_ids,
            "failed_dependency_workload_id",
        )
        unevaluated = _normalized_id_tuple(
            self.unevaluated_ready_workload_ids,
            "unevaluated_ready_workload_id",
        )
        groups = (
            {item.request.workload_id for item in admitted},
            {item[0] for item in backpressured},
            set(waiting),
            set(failed),
            set(unevaluated),
        )
        if sum(len(group) for group in groups) != len(set().union(*groups)):
            raise ValueError("frontier admission status groups must not overlap")
        object.__setattr__(self, "admitted", admitted)
        object.__setattr__(self, "backpressured", tuple(backpressured))
        object.__setattr__(self, "waiting_workload_ids", waiting)
        object.__setattr__(self, "failed_dependency_workload_ids", failed)
        object.__setattr__(self, "unevaluated_ready_workload_ids", unevaluated)

    def as_dict(self) -> dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "graph_revision": self.graph_revision,
            "evaluated_at_ns": self.evaluated_at_ns,
            "admitted": [item.as_dict() for item in self.admitted],
            "backpressured": [
                {"workload_id": workload_id, "reason": reason}
                for workload_id, reason in self.backpressured
            ],
            "waiting_workload_ids": list(self.waiting_workload_ids),
            "failed_dependency_workload_ids": list(
                self.failed_dependency_workload_ids
            ),
            "unevaluated_ready_workload_ids": list(
                self.unevaluated_ready_workload_ids
            ),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalFrontierAdmission":
        fields = _strict_mapping(
            value,
            field="frontier_admission",
            expected=_ADMISSION_FIELDS,
        )
        return cls(
            graph_id=fields["graph_id"],
            graph_revision=fields["graph_revision"],
            evaluated_at_ns=fields["evaluated_at_ns"],
            admitted=_array_tuple(fields["admitted"], "admitted"),
            backpressured=_array_tuple(fields["backpressured"], "backpressured"),
            waiting_workload_ids=_array_tuple(
                fields["waiting_workload_ids"], "waiting_workload_ids"
            ),
            failed_dependency_workload_ids=_array_tuple(
                fields["failed_dependency_workload_ids"],
                "failed_dependency_workload_ids",
            ),
            unevaluated_ready_workload_ids=_array_tuple(
                fields["unevaluated_ready_workload_ids"],
                "unevaluated_ready_workload_ids",
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalFrontierAdmission":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


def project_ready_frontier(
    graph: GlobalWorkGraph | Mapping[str, Any],
    *,
    completed_workload_ids: Iterable[str] = (),
    active_workload_ids: Iterable[str] = (),
    failed_workload_ids: Iterable[str] = (),
    now_ns: int,
) -> GlobalReadyFrontier:
    """Project the dependency-ready frontier without reading clocks or state."""

    normalized = graph if isinstance(graph, GlobalWorkGraph) else GlobalWorkGraph.from_dict(graph)
    now_ns = _positive_int(now_ns, "now_ns")
    completed = _id_set(completed_workload_ids, "completed_workload_id")
    active = _id_set(active_workload_ids, "active_workload_id")
    failed = _id_set(failed_workload_ids, "failed_workload_id")
    if (completed & active) or (completed & failed) or (active & failed):
        raise ValueError("completed, active, and failed workload sets must not overlap")
    known = {item.request.workload_id for item in normalized.items}
    unexpected = sorted((completed | active | failed) - known)
    if unexpected:
        raise ValueError(f"workload state references unknown graph items: {unexpected}")

    ready: list[GlobalScheduledWork] = []
    waiting_set: set[str] = set()
    dependency_failed_set: set[str] = set()
    for item in normalized.items:
        workload_id = item.request.workload_id
        if workload_id in completed or workload_id in active or workload_id in failed:
            continue
        dependencies = set(item.dependency_workload_ids)
        if dependencies & failed:
            dependency_failed_set.add(workload_id)
        elif dependencies <= completed and item.request.submitted_at_ns <= now_ns:
            ready.append(item)
        else:
            waiting_set.add(workload_id)
    if dependency_failed_set and waiting_set:
        # Transitively propagate dependency failures through pending waiting workloads so
        # projection, admission, and durable graph authority stay consistent on chains a -> b -> c.
        dependents: dict[str, list[str]] = {}
        for item in normalized.items:
            workload_id = item.request.workload_id
            if workload_id in waiting_set:
                for dependency in item.dependency_workload_ids:
                    dependents.setdefault(dependency, []).append(workload_id)
        blocked_queue = deque(dependency_failed_set)
        while blocked_queue:
            for workload_id in dependents.pop(blocked_queue.popleft(), []):
                if workload_id in waiting_set:
                    waiting_set.remove(workload_id)
                    dependency_failed_set.add(workload_id)
                    blocked_queue.append(workload_id)
    return GlobalReadyFrontier(
        graph_id=normalized.graph_id,
        graph_revision=normalized.revision,
        evaluated_at_ns=now_ns,
        ready=_fair_ready_order(
            ready,
            critical_path_ns=_critical_path_remaining_ns(normalized),
        ),
        waiting_workload_ids=tuple(sorted(waiting_set)),
        failed_dependency_workload_ids=tuple(sorted(dependency_failed_set)),
    )


def admit_ready_frontier(
    broker: GlobalResourceBroker,
    graph: GlobalWorkGraph | Mapping[str, Any],
    *,
    completed_workload_ids: Iterable[str] = (),
    active_workload_ids: Iterable[str] = (),
    failed_workload_ids: Iterable[str] = (),
    now_ns: int,
    max_admissions: int = MAX_FRONTIER_ADMISSIONS,
    admission_controller: AdaptiveResourceConcurrencyController | None = None,
    pressure_state: str = "within_budget",
    recent_verified_rate_ppm: int = 1_000_000,
    recent_throughput_ratio_ppm: int = 1_000_000,
    busy_owner_instances: Iterable[str] | None = None,
) -> GlobalFrontierAdmission:
    """Admit a bounded fair ready frontier; receipts may dispatch concurrently."""

    if not isinstance(broker, GlobalResourceBroker):
        raise TypeError("broker must be a GlobalResourceBroker")
    max_admissions = _positive_int(
        max_admissions,
        "max_admissions",
        maximum=MAX_FRONTIER_ADMISSIONS,
    )
    active_state = _id_set(active_workload_ids, "active_workload_id")
    normalized = graph if isinstance(graph, GlobalWorkGraph) else GlobalWorkGraph.from_dict(graph)
    frontier = project_ready_frontier(
        normalized,
        completed_workload_ids=completed_workload_ids,
        active_workload_ids=active_state,
        failed_workload_ids=failed_workload_ids,
        now_ns=now_ns,
    )
    candidate_limit = max_admissions
    if admission_controller is not None:
        if not isinstance(
            admission_controller,
            AdaptiveResourceConcurrencyController,
        ):
            raise TypeError(
                "admission_controller must be an AdaptiveResourceConcurrencyController"
            )
        candidate_limit = min(
            candidate_limit,
            admission_controller.admission_limit(
                active_workload_count=len(active_state),
                pressure_state=pressure_state,
                recent_verified_rate_ppm=recent_verified_rate_ppm,
                recent_throughput_ratio_ppm=recent_throughput_ratio_ppm,
            ),
        )
    admitted: list[GlobalResourceLeaseReceipt] = []
    backpressured: list[tuple[str, str]] = []
    deferred_same_owner: list[str] = []
    claimed_owners: set[str] | None = (
        None if busy_owner_instances is None else set(busy_owner_instances)
    )
    evaluated_count = 0
    # Capacity refusals seen in this pass: (admission class, vector, reason).
    # Admissions in one pass only consume headroom, so a later request of the
    # same class needing at least as much in every dimension cannot fit either.
    exhausted: list[tuple[str, dict[str, Any], str]] = []
    # The graph bounds this scan. Rejected large requests must not occupy an
    # admission slot and strand runnable work later in the fair frontier.
    for item in frontier.ready:
        if len(admitted) >= candidate_limit:
            break
        evaluated_count += 1
        if claimed_owners is not None and item.request.owner_instance_id in claimed_owners:
            deferred_same_owner.append(item.request.workload_id)
            continue
        shortfall = _exhausted_headroom_reason(broker, item.request, exhausted)
        if shortfall is not None:
            backpressured.append((item.request.workload_id, shortfall))
            continue
        outcome = broker.admit(item.request, now_ns=now_ns)
        if outcome.admitted:
            if outcome.receipt is None:
                raise RuntimeError("admitted resource outcome omitted its receipt")
            admitted.append(outcome.receipt)
            if claimed_owners is not None:
                claimed_owners.add(item.request.owner_instance_id)
        else:
            reason = outcome.reason or "resource_rejected"
            backpressured.append((item.request.workload_id, reason))
            if reason.startswith("insufficient_resources"):
                exhausted.append((
                    item.request.admission_class.name,
                    item.request.requested.as_dict(),
                    reason,
                ))
    waiting = set(frontier.waiting_workload_ids)
    dependency_failed = set(frontier.failed_dependency_workload_ids)
    if dependency_failed and waiting:
        # Follow dependency failures through pending workloads for this admission.
        dependents: dict[str, list[str]] = {}
        for item in normalized.items:
            workload_id = item.request.workload_id
            if workload_id in waiting:
                for dependency in item.dependency_workload_ids:
                    dependents.setdefault(dependency, []).append(workload_id)
        blocked_queue = deque(dependency_failed)
        while blocked_queue:
            for workload_id in dependents.pop(blocked_queue.popleft(), []):
                if workload_id in waiting:
                    waiting.remove(workload_id)
                    dependency_failed.add(workload_id)
                    blocked_queue.append(workload_id)

    return GlobalFrontierAdmission(
        graph_id=frontier.graph_id,
        graph_revision=frontier.graph_revision,
        evaluated_at_ns=frontier.evaluated_at_ns,
        admitted=tuple(admitted),
        backpressured=tuple(backpressured),
        waiting_workload_ids=tuple(sorted(waiting)),
        failed_dependency_workload_ids=tuple(sorted(dependency_failed)),
        unevaluated_ready_workload_ids=(
            *deferred_same_owner,
            *(item.request.workload_id for item in frontier.ready[evaluated_count:]),
        ),
    )


def _vector_dominates(candidate: Mapping[str, Any], refused: Mapping[str, Any]) -> bool:
    """Whether ``candidate`` needs at least ``refused`` in every dimension."""

    for dimension, amount in refused.items():
        wanted = candidate.get(dimension)
        if isinstance(amount, Mapping):
            if not isinstance(wanted, Mapping):
                return False
            for key, value in amount.items():
                if value and wanted.get(key, 0) < value:
                    return False
        elif not isinstance(wanted, int) or wanted < amount:
            return False
    return True


def _exhausted_headroom_reason(
    broker: GlobalResourceBroker,
    request: GlobalResourceRequest,
    exhausted: Sequence[tuple[str, Mapping[str, Any], str]],
) -> str | None:
    """Reuse this pass's capacity refusal instead of re-admitting a larger twin."""

    if not exhausted:
        return None
    vector = request.requested.as_dict()
    for admission_class, refused, reason in exhausted:
        if admission_class == request.admission_class.name and _vector_dominates(vector, refused):
            break
    else:
        return None
    try:
        # An already saved request replays without needing new capacity.
        if broker.request_lease_view(request) is not None:
            return None
    except Exception:
        return None  # let admit() report the authoritative outcome
    return reason


def _ready_key(
    item: GlobalScheduledWork,
    critical_path_ns: Mapping[str, int],
) -> tuple[int, int, int, int, str]:
    request = item.request
    return (
        _CLASS_RANK.get(request.admission_class.name, 99),
        -request.priority,
        -critical_path_ns[request.workload_id],
        request.submitted_at_ns,
        request.workload_id,
    )


def _fair_ready_order(
    items: Sequence[GlobalScheduledWork],
    *,
    critical_path_ns: Mapping[str, int],
) -> tuple[GlobalScheduledWork, ...]:
    """Round-robin operations within each admission class while preserving strict class priority."""

    queues: dict[str, deque[GlobalScheduledWork]] = {}
    for item in sorted(items, key=lambda item: _ready_key(item, critical_path_ns)):
        queues.setdefault(item.request.operation_id, deque()).append(item)
    ordered: list[GlobalScheduledWork] = []
    while queues:
        best_class = min(
            _ready_key(queue[0], critical_path_ns)[0] for queue in queues.values()
        )
        operation_ids = sorted(
            (
                key
                for key, queue in queues.items()
                if _ready_key(queue[0], critical_path_ns)[0] == best_class
            ),
            key=lambda key: _ready_key(queues[key][0], critical_path_ns),
        )
        for operation_id in operation_ids:
            queue = queues[operation_id]
            ordered.append(queue.popleft())
            if not queue:
                del queues[operation_id]
    return tuple(ordered)


def _critical_path_remaining_ns(graph: GlobalWorkGraph) -> dict[str, int]:
    """Compute deterministic bottom-level duration without recursion."""

    by_workload = {
        item.request.workload_id: item
        for item in graph.items
    }
    indegree = {
        workload_id: len(item.dependency_workload_ids)
        for workload_id, item in by_workload.items()
    }
    dependents: dict[str, list[str]] = {
        workload_id: [] for workload_id in by_workload
    }
    for workload_id, item in by_workload.items():
        for dependency in item.dependency_workload_ids:
            dependents[dependency].append(workload_id)
    ready = [workload_id for workload_id, degree in indegree.items() if degree == 0]
    heapq.heapify(ready)
    topological: list[str] = []
    while ready:
        workload_id = heapq.heappop(ready)
        topological.append(workload_id)
        for dependent in sorted(dependents[workload_id]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready, dependent)
    remaining: dict[str, int] = {}
    for workload_id in reversed(topological):
        downstream = max(
            (remaining[dependent] for dependent in dependents[workload_id]),
            default=0,
        )
        remaining[workload_id] = (
            by_workload[workload_id].estimated_duration_ns + downstream
        )
    return remaining


def _assert_acyclic(by_workload: Mapping[str, GlobalScheduledWork]) -> None:
    indegree = {
        workload_id: len(item.dependency_workload_ids)
        for workload_id, item in by_workload.items()
    }
    dependents: dict[str, list[str]] = {workload_id: [] for workload_id in by_workload}
    for workload_id, item in by_workload.items():
        for dependency in item.dependency_workload_ids:
            dependents[dependency].append(workload_id)
    ready = [workload_id for workload_id, degree in indegree.items() if degree == 0]
    heapq.heapify(ready)
    visited = 0
    while ready:
        workload_id = heapq.heappop(ready)
        visited += 1
        for dependent in sorted(dependents[workload_id]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready, dependent)
    if visited != len(by_workload):
        raise ValueError("work graph contains a dependency cycle")


__all__ = [
    "GLOBAL_WORK_GRAPH_SCHEMA_VERSION",
    "MAX_WORK_GRAPH_ITEMS",
    "MAX_WORK_DEPENDENCIES",
    "MAX_WORK_ACCEPTANCE_CHECKS",
    "MAX_WORK_ESTIMATED_DURATION_NS",
    "MAX_FRONTIER_ITEMS",
    "MAX_FRONTIER_ADMISSIONS",
    "GlobalScheduledWork",
    "GlobalWorkGraph",
    "GlobalReadyFrontier",
    "GlobalFrontierAdmission",
    "project_ready_frontier",
    "admit_ready_frontier",
]
