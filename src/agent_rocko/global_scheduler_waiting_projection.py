"""Bounded content-free waiting projection over durable H3 operation graphs.

The projection reads exact immutable graph revisions through the product-wide
operation directory.  It never performs resource admission, invents a broker
queue, probes an endpoint, or becomes a scheduler/lifecycle authority.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .product_operation_contracts import (
    MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    ProductOperationProjectionDirectory,
    ProductSchedulerSourceSnapshot,
)


GLOBAL_SCHEDULER_WAITING_SCHEMA_VERSION = 1
GLOBAL_SCHEDULER_WAITING_PROJECTION_ID = "agent-rocko.global-scheduler-waiting/1"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")


class GlobalSchedulerWaitingProjectionError(RuntimeError):
    """The bounded directory/source projection could not prove exact truth."""


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _optional_id(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} is invalid")
    return value


def _source_from_dict(value: Any) -> ProductSchedulerSourceSnapshot:
    if not isinstance(value, Mapping):
        raise TypeError("scheduler source coordinate must be an object")
    expected = {
        "schema_version",
        "operation_id",
        "source_generation",
        "source_revision",
        "source_event_cursor",
        "graph_id",
        "graph_revision",
        "operation_state",
        "scheduler_eligible",
        "observed_at_ns",
        "pending_workload_count",
        "ready_but_unadmitted_count",
        "dependency_waiting_count",
        "not_yet_eligible_count",
        "failed_dependency_count",
    }
    if set(value) != expected:
        raise ValueError("scheduler source coordinate fields differ")
    source = ProductSchedulerSourceSnapshot(
        schema_version=value["schema_version"],
        operation_id=value["operation_id"],
        source_generation=value["source_generation"],
        source_revision=value["source_revision"],
        source_event_cursor=value["source_event_cursor"],
        graph_id=value["graph_id"],
        graph_revision=value["graph_revision"],
        operation_state=value["operation_state"],
        scheduler_eligible=value["scheduler_eligible"],
        observed_at_ns=value["observed_at_ns"],
        ready_but_unadmitted_count=value["ready_but_unadmitted_count"],
        dependency_waiting_count=value["dependency_waiting_count"],
        not_yet_eligible_count=value["not_yet_eligible_count"],
        failed_dependency_count=value["failed_dependency_count"],
    )
    if source.pending_workload_count != value["pending_workload_count"]:
        raise ValueError("scheduler source pending count differs")
    return source


@dataclass(frozen=True)
class GlobalSchedulerWaitingSnapshot:
    """One bounded directory page and its exact source coordinates."""

    schema_version: int
    projection_id: str
    observed_at_ns: int
    directory_generation: str
    directory_revision: int
    after_operation_id: str | None
    next_operation_id: str | None
    requested_limit: int
    examined_operation_count: int
    durable_scheduler_source_count: int
    active_scheduler_source_count: int
    pending_workload_count: int
    ready_but_unadmitted_count: int
    dependency_waiting_count: int
    not_yet_eligible_count: int
    failed_dependency_count: int
    source_coordinates: tuple[ProductSchedulerSourceSnapshot, ...]
    has_more: bool
    coverage_complete: bool
    broker_queue_available: bool
    broker_queue_history_available: bool
    admission_history_included: bool
    performs_admission: bool
    mutates_state: bool

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_SCHEDULER_WAITING_SCHEMA_VERSION:
            raise ValueError("scheduler waiting schema_version is unsupported")
        if self.projection_id != GLOBAL_SCHEDULER_WAITING_PROJECTION_ID:
            raise ValueError("scheduler waiting projection_id is unsupported")
        _positive(self.observed_at_ns, "observed_at_ns")
        if _optional_id(self.directory_generation, "directory_generation") is None:
            raise ValueError("directory_generation is required")
        _nonnegative(self.directory_revision, "directory_revision")
        after = _optional_id(self.after_operation_id, "after_operation_id")
        next_id = _optional_id(self.next_operation_id, "next_operation_id")
        if (
            not 1
            <= _positive(self.requested_limit, "requested_limit")
            <= (MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE)
        ):
            raise ValueError("requested_limit exceeds the directory page bound")
        examined = _nonnegative(
            self.examined_operation_count, "examined_operation_count"
        )
        if examined > self.requested_limit:
            raise ValueError("examined operations exceed the requested limit")
        if next_id is None and (examined or after is not None):
            raise ValueError("scheduler page next identity is inconsistent")
        if examined == 0 and next_id != after:
            raise ValueError("empty scheduler page cannot advance its cursor")
        if examined and next_id is None:
            raise ValueError("nonempty scheduler page requires a next identity")
        if self.has_more and examined != self.requested_limit:
            raise ValueError("scheduler page with a tail must fill its requested limit")
        coordinates = tuple(self.source_coordinates)
        if any(
            not isinstance(item, ProductSchedulerSourceSnapshot) for item in coordinates
        ):
            raise TypeError("source_coordinates contain an invalid source")
        operation_ids = tuple(item.operation_id for item in coordinates)
        if operation_ids != tuple(sorted(set(operation_ids))):
            raise ValueError("scheduler source operation identities differ")
        if any(item.observed_at_ns != self.observed_at_ns for item in coordinates):
            raise ValueError("scheduler source observation times differ")
        if len(coordinates) > examined:
            raise ValueError("scheduler sources exceed examined operations")
        if self.durable_scheduler_source_count != len(coordinates):
            raise ValueError("durable scheduler source count differs")
        if self.active_scheduler_source_count != sum(
            item.scheduler_eligible for item in coordinates
        ):
            raise ValueError("active scheduler source count differs")
        aggregate_fields = (
            "pending_workload_count",
            "ready_but_unadmitted_count",
            "dependency_waiting_count",
            "not_yet_eligible_count",
            "failed_dependency_count",
        )
        for field in aggregate_fields:
            value = _nonnegative(getattr(self, field), field)
            expected = sum(getattr(item, field) for item in coordinates)
            if value != expected:
                raise ValueError(f"{field} differs from source coordinates")
        if self.pending_workload_count != (
            self.ready_but_unadmitted_count
            + self.dependency_waiting_count
            + self.not_yet_eligible_count
            + self.failed_dependency_count
        ):
            raise ValueError("scheduler aggregate pending count differs")
        for field in (
            "has_more",
            "coverage_complete",
            "broker_queue_available",
            "broker_queue_history_available",
            "admission_history_included",
            "performs_admission",
            "mutates_state",
        ):
            if not isinstance(getattr(self, field), bool):
                raise TypeError(f"{field} must be boolean")
        expected_complete_coverage = after is None and not self.has_more
        if self.coverage_complete is not expected_complete_coverage:
            raise ValueError("scheduler global coverage truth differs")
        if any(
            (
                self.broker_queue_available,
                self.broker_queue_history_available,
                self.admission_history_included,
                self.performs_admission,
                self.mutates_state,
            )
        ):
            raise ValueError("scheduler read projection claimed an unsupported effect")
        object.__setattr__(self, "source_coordinates", coordinates)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "projection_id": self.projection_id,
            "observed_at_ns": self.observed_at_ns,
            "directory_generation": self.directory_generation,
            "directory_revision": self.directory_revision,
            "after_operation_id": self.after_operation_id,
            "next_operation_id": self.next_operation_id,
            "requested_limit": self.requested_limit,
            "examined_operation_count": self.examined_operation_count,
            "durable_scheduler_source_count": (self.durable_scheduler_source_count),
            "active_scheduler_source_count": self.active_scheduler_source_count,
            "pending_workload_count": self.pending_workload_count,
            "ready_but_unadmitted_count": self.ready_but_unadmitted_count,
            "dependency_waiting_count": self.dependency_waiting_count,
            "not_yet_eligible_count": self.not_yet_eligible_count,
            "failed_dependency_count": self.failed_dependency_count,
            "source_coordinates": [item.as_dict() for item in self.source_coordinates],
            "has_more": self.has_more,
            "coverage_complete": self.coverage_complete,
            "broker_queue_available": self.broker_queue_available,
            "broker_queue_history_available": self.broker_queue_history_available,
            "admission_history_included": self.admission_history_included,
            "performs_admission": self.performs_admission,
            "mutates_state": self.mutates_state,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalSchedulerWaitingSnapshot":
        if not isinstance(value, Mapping) or set(value) != set(
            cls.__dataclass_fields__
        ):
            raise ValueError("scheduler waiting snapshot fields differ")
        fields = dict(value)
        raw_sources = fields["source_coordinates"]
        if not isinstance(raw_sources, list):
            raise TypeError("source_coordinates must be an array")
        fields["source_coordinates"] = tuple(
            _source_from_dict(item) for item in raw_sources
        )
        return cls(**fields)


class GlobalSchedulerWaitingProjection:
    """Project one stable bounded page without invoking scheduler admission."""

    def __init__(self, directory: ProductOperationProjectionDirectory) -> None:
        if not isinstance(directory, ProductOperationProjectionDirectory):
            raise TypeError("directory must be ProductOperationProjectionDirectory")
        self.directory = directory

    def project(
        self,
        *,
        observed_at_ns: int,
        after_operation_id: str | None = None,
        limit: int = MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    ) -> GlobalSchedulerWaitingSnapshot:
        _positive(observed_at_ns, "observed_at_ns")
        after_operation_id = _optional_id(after_operation_id, "after_operation_id")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE
        ):
            raise ValueError("limit is outside the operation-directory page bound")
        page = self.directory.operation_id_page(
            after_operation_id=after_operation_id,
            limit=limit,
        )
        coordinates: list[ProductSchedulerSourceSnapshot] = []
        for operation_id in page.operation_ids:
            source = self.directory.scheduler_waiting_snapshot(
                operation_id,
                observed_at_ns=observed_at_ns,
            )
            if source is not None:
                coordinates.append(source)
        next_operation_id = (
            page.operation_ids[-1] if page.operation_ids else after_operation_id
        )
        if len(page.operation_ids) == limit and next_operation_id is not None:
            tail = self.directory.operation_id_page(
                after_operation_id=next_operation_id,
                limit=1,
            )
            if tail.generation != page.generation or tail.revision != page.revision:
                raise GlobalSchedulerWaitingProjectionError(
                    "operation directory changed during scheduler projection"
                )
            has_more = bool(tail.operation_ids)
        else:
            has_more = False
        fence = self.directory.operation_id_page(
            after_operation_id=after_operation_id,
            limit=limit,
        )
        if (
            fence.generation != page.generation
            or fence.revision != page.revision
            or fence.operation_ids != page.operation_ids
        ):
            raise GlobalSchedulerWaitingProjectionError(
                "operation directory changed during scheduler projection"
            )
        coordinates_tuple = tuple(coordinates)
        return GlobalSchedulerWaitingSnapshot(
            schema_version=GLOBAL_SCHEDULER_WAITING_SCHEMA_VERSION,
            projection_id=GLOBAL_SCHEDULER_WAITING_PROJECTION_ID,
            observed_at_ns=observed_at_ns,
            directory_generation=page.generation,
            directory_revision=page.revision,
            after_operation_id=after_operation_id,
            next_operation_id=next_operation_id,
            requested_limit=limit,
            examined_operation_count=len(page.operation_ids),
            durable_scheduler_source_count=len(coordinates_tuple),
            active_scheduler_source_count=sum(
                item.scheduler_eligible for item in coordinates_tuple
            ),
            pending_workload_count=sum(
                item.pending_workload_count for item in coordinates_tuple
            ),
            ready_but_unadmitted_count=sum(
                item.ready_but_unadmitted_count for item in coordinates_tuple
            ),
            dependency_waiting_count=sum(
                item.dependency_waiting_count for item in coordinates_tuple
            ),
            not_yet_eligible_count=sum(
                item.not_yet_eligible_count for item in coordinates_tuple
            ),
            failed_dependency_count=sum(
                item.failed_dependency_count for item in coordinates_tuple
            ),
            source_coordinates=coordinates_tuple,
            has_more=has_more,
            coverage_complete=after_operation_id is None and not has_more,
            broker_queue_available=False,
            broker_queue_history_available=False,
            admission_history_included=False,
            performs_admission=False,
            mutates_state=False,
        )


__all__ = [
    "GLOBAL_SCHEDULER_WAITING_PROJECTION_ID",
    "GLOBAL_SCHEDULER_WAITING_SCHEMA_VERSION",
    "GlobalSchedulerWaitingProjection",
    "GlobalSchedulerWaitingProjectionError",
    "GlobalSchedulerWaitingSnapshot",
]
