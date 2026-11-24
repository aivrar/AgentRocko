"""Least-privilege product-state adapters for supplemental domain authorities.

Every adapter selects named safe fields from one owning authority.  No raw
authority mapping is returned and none of these providers owns transitions.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import secrets
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .inference_team_specs import INFERENCE_TEAM_ROLE_KINDS
from .product_state import (
    MAX_PRODUCT_STATE_PAGE_SIZE,
    PRODUCT_STATE_SCHEMA_VERSION,
    ProductStateItemWatermark,
    ProductStateProviderHealth,
    ProductStateProviderWatermark,
    ProductStateSupplementalItem,
    ProductStateSupplementalSection,
)
from .vme_project_store import VmeProjectInventoryPage


_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CAPSULE_KINDS = frozenset(
    {"master_orchestrator", "sub_orchestrator", "worker", "verifier", "reviewer"}
)
_CAPSULE_STATES = frozenset(
    {
        "active",
        "waiting",
        "paused",
        "passivated",
        "completed",
        "failed",
        "cancelled",
        "archived",
    }
)
_GOAL_STATES = frozenset({"planned", "active", "blocked", "completed", "cancelled"})
_SCHEDULE_KINDS = frozenset({"once", "interval"})
_COMPONENT_STATES = frozenset(
    {
        "absent",
        "installing",
        "installed",
        "disabled",
        "update_available",
        "updating",
        "failed",
        "removing",
    }
)
_PRIVATE_WORKER_STATES = frozenset(
    {
        "reserved",
        "process_live",
        "ready",
        "loading",
        "loaded",
        "busy",
        "draining",
        "unloading",
        "stopping",
        "stopped",
        "degraded",
        "quarantined",
        "failed",
    }
)
_RESOURCE_STATES = frozenset(
    {"active", "cleanup_required", "released", "expired", "revoked"}
)
_COLLECTOR_STATES = (
    "healthy",
    "degraded",
    "failed",
    "never_collected",
    "unavailable",
)
_FRESHNESS_STATES = ("fresh", "stale", "unknown")
_COMPLETENESS_STATES = ("complete", "partial", "unknown")


def _id(value: object, field: str) -> str:
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _optional_id(value: object, field: str) -> str | None:
    if value is None:
        return None
    return _id(value, field)


def _nonnegative(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _positive(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _optional_positive(value: object, field: str) -> int | None:
    if value is None:
        return None
    return _positive(value, field)


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be boolean")
    return value


def _text(value: object, field: str, *, maximum_bytes: int = 512) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum_bytes
        or any(character in value for character in "\r\n\0")
    ):
        raise ValueError(f"{field} must be bounded control-free text")
    return value


def _remote_endpoint(endpoint: object) -> bool:
    if not isinstance(endpoint, str):
        raise TypeError("model route endpoint must be text")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ValueError("model route endpoint is invalid")
    host = parsed.hostname.split("%", 1)[0]
    if host.lower() == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def _sha256(value: object, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _limit(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_PRODUCT_STATE_PAGE_SIZE
    ):
        raise ValueError("limit is outside the product-state bound")
    return value


def _item_id(prefix: str, source_id: str) -> str:
    _id(source_id, "source item identity")
    candidate = f"{prefix}:{source_id}"
    if _OPAQUE_ID.fullmatch(candidate) is not None:
        return candidate
    digest = hashlib.sha256(f"{prefix}\0{source_id}".encode("utf-8")).hexdigest()
    return f"{prefix}-sha256:{digest}"


def _health(
    provider_id: str,
    observed_at_ns: int,
    *,
    has_more: bool = False,
    state: str = "available",
    freshness: str = "fresh",
    completeness: str | None = None,
    safe_error_code: str | None = None,
) -> ProductStateProviderHealth:
    return ProductStateProviderHealth(
        provider_id=provider_id,
        state=state,
        freshness=freshness,
        completeness=("partial" if has_more else "complete")
        if completeness is None
        else completeness,
        observed_at_ns=observed_at_ns,
        safe_error_code=safe_error_code,
    )


def _section(
    provider_id: str,
    *,
    after_item_id: str | None,
    limit: int,
    observed_at_ns: int,
    items: Sequence[ProductStateSupplementalItem],
    item_watermarks: Sequence[ProductStateItemWatermark],
    has_more: bool,
    health: ProductStateProviderHealth | None = None,
    omitted_item_count: int = 0,
    generation: str | None = None,
    revision: int | None = None,
    sequence: int | None = None,
    change_token: str | None = None,
) -> ProductStateSupplementalSection:
    bounded = _limit(limit)
    observed = _positive(observed_at_ns, "observed_at_ns")
    accepted_items = tuple(items)
    if after_item_id is not None:
        _id(after_item_id, "after_item_id")
    return ProductStateSupplementalSection(
        provider_id=provider_id,
        after_item_id=after_item_id,
        next_item_id=(accepted_items[-1].item_id if accepted_items else after_item_id),
        requested_limit=bounded,
        items=accepted_items,
        omitted_item_count=omitted_item_count,
        has_more=has_more,
        health=(
            _health(provider_id, observed, has_more=has_more)
            if health is None
            else health
        ),
        watermark=ProductStateProviderWatermark(
            provider_id=provider_id,
            page_after=after_item_id,
            page_next=(
                after_item_id
                if not accepted_items
                else max(item.item_id for item in accepted_items)
            ),
            has_more=has_more,
            item_watermarks=tuple(item_watermarks),
            generation=generation,
            revision=revision,
            sequence=sequence,
            change_token=change_token,
        ),
    )


def _configured_off(
    provider_id: str,
    *,
    after_item_id: str | None,
    limit: int,
    observed_at_ns: int,
) -> ProductStateSupplementalSection:
    observed = _positive(observed_at_ns, "observed_at_ns")
    return _section(
        provider_id,
        after_item_id=after_item_id,
        limit=limit,
        observed_at_ns=observed,
        items=(),
        item_watermarks=(),
        has_more=False,
        change_token=f"{provider_id}:configured-off",
    )


def _keyset_page(
    items: Sequence[ProductStateSupplementalItem],
    *,
    after_item_id: str | None,
    limit: int,
) -> tuple[tuple[ProductStateSupplementalItem, ...], bool]:
    bounded = _limit(limit)
    if after_item_id is not None:
        _id(after_item_id, "after_item_id")
    ordered = tuple(sorted(items, key=lambda item: item.item_id))
    eligible = (
        ordered
        if after_item_id is None
        else tuple(item for item in ordered if item.item_id > after_item_id)
    )
    return eligible[:bounded], len(eligible) > bounded


@dataclass(frozen=True)
class ProductStateCapsuleSummary(ProductStateSupplementalItem):
    item_id: str
    capsule_id: str
    capsule_kind: str
    state: str
    revision: int
    parent_capsule_id: str | None
    isolation_level: str
    project_count: int
    capability_count: int
    can_create_children: bool
    updated_at_ns: int

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        _id(self.capsule_id, "capsule_id")
        if self.capsule_kind not in _CAPSULE_KINDS:
            raise ValueError("capsule_kind is unsupported")
        if self.state not in _CAPSULE_STATES:
            raise ValueError("capsule state is unsupported")
        _nonnegative(self.revision, "revision")
        _optional_id(self.parent_capsule_id, "parent_capsule_id")
        _id(self.isolation_level, "isolation_level")
        _nonnegative(self.project_count, "project_count")
        _nonnegative(self.capability_count, "capability_count")
        _boolean(self.can_create_children, "can_create_children")
        _positive(self.updated_at_ns, "updated_at_ns")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "capsule",
            "capsule_id": self.capsule_id,
            "capsule_kind": self.capsule_kind,
            "state": self.state,
            "revision": self.revision,
            "parent_capsule_id": self.parent_capsule_id,
            "isolation_level": self.isolation_level,
            "project_count": self.project_count,
            "capability_count": self.capability_count,
            "can_create_children": self.can_create_children,
            "updated_at_ns": self.updated_at_ns,
        }


@dataclass(frozen=True)
class ProductStateGoalSummary(ProductStateSupplementalItem):
    item_id: str
    goal_id: str
    owner_capsule_id: str
    parent_goal_id: str | None
    state: str
    revision: int
    acceptance_check_count: int
    created_at_ns: int
    deadline_at_ns: int | None

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        _id(self.goal_id, "goal_id")
        _id(self.owner_capsule_id, "owner_capsule_id")
        _optional_id(self.parent_goal_id, "parent_goal_id")
        if self.state not in _GOAL_STATES:
            raise ValueError("goal state is unsupported")
        _nonnegative(self.revision, "revision")
        _nonnegative(self.acceptance_check_count, "acceptance_check_count")
        _positive(self.created_at_ns, "created_at_ns")
        _optional_positive(self.deadline_at_ns, "deadline_at_ns")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "goal",
            "goal_id": self.goal_id,
            "owner_capsule_id": self.owner_capsule_id,
            "parent_goal_id": self.parent_goal_id,
            "state": self.state,
            "revision": self.revision,
            "acceptance_check_count": self.acceptance_check_count,
            "created_at_ns": self.created_at_ns,
            "deadline_at_ns": self.deadline_at_ns,
        }


@dataclass(frozen=True)
class ProductStateScheduleSummary(ProductStateSupplementalItem):
    item_id: str
    schedule_id: str
    owner_capsule_id: str
    goal_id: str
    schedule_kind: str
    revision: int
    enabled: bool
    next_due_at_ns: int
    interval_ns: int | None

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        for field in ("schedule_id", "owner_capsule_id", "goal_id"):
            _id(getattr(self, field), field)
        if self.schedule_kind not in _SCHEDULE_KINDS:
            raise ValueError("schedule_kind is unsupported")
        _nonnegative(self.revision, "revision")
        _boolean(self.enabled, "enabled")
        _positive(self.next_due_at_ns, "next_due_at_ns")
        _optional_positive(self.interval_ns, "interval_ns")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "schedule",
            "schedule_id": self.schedule_id,
            "owner_capsule_id": self.owner_capsule_id,
            "goal_id": self.goal_id,
            "schedule_kind": self.schedule_kind,
            "revision": self.revision,
            "enabled": self.enabled,
            "next_due_at_ns": self.next_due_at_ns,
            "interval_ns": self.interval_ns,
        }


@dataclass(frozen=True)
class ProductStateTeamSummary(ProductStateSupplementalItem):
    item_id: str
    team_id: str
    coordinator_capsule_id: str
    member_count: int
    project_count: int
    revision: int

    def __post_init__(self) -> None:
        for field in ("item_id", "team_id", "coordinator_capsule_id"):
            _id(getattr(self, field), field)
        _nonnegative(self.member_count, "member_count")
        _nonnegative(self.project_count, "project_count")
        _nonnegative(self.revision, "revision")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "team",
            "team_id": self.team_id,
            "coordinator_capsule_id": self.coordinator_capsule_id,
            "member_count": self.member_count,
            "project_count": self.project_count,
            "revision": self.revision,
        }


class OrchestratorGraphStateProvider:
    provider_id = "orchestrator-graph"

    def __init__(self, fabric: Any) -> None:
        if not callable(
            getattr(getattr(fabric, "agent_graph", None), "snapshot", None)
        ):
            raise TypeError("fabric must expose the durable agent graph authority")
        self._fabric = fabric

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        if after_item_id is not None:
            _id(after_item_id, "after_item_id")
        snapshot = self._fabric.agent_graph.snapshot()
        candidates: list[ProductStateSupplementalItem] = []
        watermarks_by_id: dict[str, ProductStateItemWatermark] = {}

        def source_slice(prefix: str, rows: Sequence[Any], identity: str):
            remaining = bounded + 1 - len(candidates)
            if remaining <= 0:
                return ()
            item_prefix = prefix + ":"
            if after_item_id is None or after_item_id < item_prefix:
                start = 0
            elif after_item_id.startswith(item_prefix):
                source_cursor = after_item_id.removeprefix(item_prefix)
                start = bisect_right(
                    rows,
                    source_cursor,
                    key=lambda row: getattr(row, identity),
                )
            else:
                return ()
            return rows[start : start + remaining]

        for capsule in source_slice("capsule", snapshot.capsules, "capsule_id"):
            item = ProductStateCapsuleSummary(
                item_id=_item_id("capsule", capsule.capsule_id),
                capsule_id=capsule.capsule_id,
                capsule_kind=capsule.capsule_kind,
                state=capsule.status,
                revision=capsule.revision,
                parent_capsule_id=capsule.parent_capsule_id,
                isolation_level=capsule.isolation_level,
                project_count=len(capsule.project_ids),
                capability_count=len(capsule.capability_ids),
                can_create_children=capsule.can_create_children,
                updated_at_ns=capsule.updated_at_ns,
            )
            candidates.append(item)
            watermarks_by_id[item.item_id] = ProductStateItemWatermark(
                item.item_id, revision=capsule.revision
            )
        for goal in source_slice("goal", snapshot.goals, "goal_id"):
            item = ProductStateGoalSummary(
                item_id=_item_id("goal", goal.goal_id),
                goal_id=goal.goal_id,
                owner_capsule_id=goal.owner_capsule_id,
                parent_goal_id=goal.parent_goal_id,
                state=goal.state,
                revision=goal.revision,
                acceptance_check_count=len(goal.acceptance_check_ids),
                created_at_ns=goal.created_at_ns,
                deadline_at_ns=goal.deadline_at_ns,
            )
            candidates.append(item)
            watermarks_by_id[item.item_id] = ProductStateItemWatermark(
                item.item_id, revision=goal.revision
            )
        for schedule in source_slice("schedule", snapshot.schedules, "schedule_id"):
            item = ProductStateScheduleSummary(
                item_id=_item_id("schedule", schedule.schedule_id),
                schedule_id=schedule.schedule_id,
                owner_capsule_id=schedule.owner_capsule_id,
                goal_id=schedule.goal_id,
                schedule_kind=schedule.schedule_kind,
                revision=schedule.revision,
                enabled=schedule.enabled,
                next_due_at_ns=schedule.next_due_at_ns,
                interval_ns=schedule.interval_ns,
            )
            candidates.append(item)
            watermarks_by_id[item.item_id] = ProductStateItemWatermark(
                item.item_id, revision=schedule.revision
            )
        for team in source_slice("team", snapshot.teams, "team_id"):
            item = ProductStateTeamSummary(
                item_id=_item_id("team", team.team_id),
                team_id=team.team_id,
                coordinator_capsule_id=team.coordinator_capsule_id,
                member_count=len(team.member_capsule_ids),
                project_count=len(team.project_ids),
                revision=team.revision,
            )
            candidates.append(item)
            watermarks_by_id[item.item_id] = ProductStateItemWatermark(
                item.item_id, revision=team.revision
            )
        has_more = len(candidates) > bounded
        selected = tuple(candidates[:bounded])
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=tuple(watermarks_by_id[item.item_id] for item in selected),
            has_more=has_more,
            generation=snapshot.graph_id,
            revision=snapshot.revision,
            # Older adapters can still supply bounded pages without a hash;
            # clients then keep their normal pagination instead of reusing it.
            change_token=getattr(snapshot, "last_event_hash", None),
        )


@dataclass(frozen=True)
class ProductStateComponentSummary(ProductStateSupplementalItem):
    item_id: str
    component_id: str
    component_kind: str
    state: str
    installed: bool
    update_available: bool
    has_failure: bool
    shared_dependency_group_count: int

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        _id(self.component_id, "component_id")
        if self.component_kind not in {"component", "shared_dependency_group"}:
            raise ValueError("component_kind is unsupported")
        if self.state not in _COMPONENT_STATES:
            raise ValueError("component state is unsupported")
        for field in ("installed", "update_available", "has_failure"):
            _boolean(getattr(self, field), field)
        _nonnegative(
            self.shared_dependency_group_count,
            "shared_dependency_group_count",
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "optional_component",
            "component_id": self.component_id,
            "component_kind": self.component_kind,
            "state": self.state,
            "installed": self.installed,
            "update_available": self.update_available,
            "has_failure": self.has_failure,
            "shared_dependency_group_count": self.shared_dependency_group_count,
        }


class OptionalComponentStateProvider:
    provider_id = "optional-components"

    def __init__(self, authority: Any) -> None:
        if not callable(getattr(authority, "observe", None)) or not isinstance(
            getattr(authority, "catalog", None), Mapping
        ):
            raise TypeError(
                "authority must expose optional-component state and catalog"
            )
        self._authority = authority

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        state = self._authority.observe()
        if not isinstance(state, Mapping):
            raise TypeError("optional-component authority returned invalid state")
        revision = _nonnegative(state.get("revision"), "component revision")
        source_change_token = state.get("change_token")
        if not isinstance(source_change_token, str) or not source_change_token:
            raise ValueError("component change token is invalid")
        catalog_changed = _boolean(
            state.get("catalog_changed"), "component catalog_changed"
        )
        stored_components = state.get("components")
        stored_groups = state.get("shared_dependency_groups")
        if not isinstance(stored_components, Mapping) or not isinstance(
            stored_groups, Mapping
        ):
            raise TypeError("optional-component collections are invalid")
        catalog = self._authority.catalog
        catalog_components = catalog.get("components")
        catalog_groups = catalog.get("shared_dependency_groups")
        if not isinstance(catalog_components, Sequence) or not isinstance(
            catalog_groups, Sequence
        ):
            raise TypeError("optional-component catalog collections are invalid")
        candidates: list[ProductStateComponentSummary] = []
        for kind, rows, persisted in (
            ("component", catalog_components, stored_components),
            ("shared_dependency_group", catalog_groups, stored_groups),
        ):
            for row in rows:
                if not isinstance(row, Mapping):
                    raise TypeError("optional-component catalog entry is invalid")
                component_id = _id(row.get("id"), "component_id")
                value = persisted.get(component_id, {})
                if not isinstance(value, Mapping):
                    raise TypeError("optional-component state entry is invalid")
                status = value.get("status", "absent")
                groups = value.get("shared_dependency_groups", ())
                if not isinstance(groups, Sequence) or isinstance(
                    groups, (str, bytes, bytearray)
                ):
                    raise TypeError("component dependency groups are invalid")
                candidates.append(
                    ProductStateComponentSummary(
                        item_id=_item_id(
                            "component" if kind == "component" else "dependency-group",
                            component_id,
                        ),
                        component_id=component_id,
                        component_kind=kind,
                        state=status,
                        installed=status in {"installed", "update_available"},
                        update_available=status == "update_available",
                        has_failure=status == "failed",
                        shared_dependency_group_count=len(groups),
                    )
                )
        selected, has_more = _keyset_page(
            candidates, after_item_id=after_item_id, limit=bounded
        )
        item_tokens = {
            item.item_id: "optional-component:sha256:"
            + hashlib.sha256(
                json.dumps(
                    item.as_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            for item in candidates
        }
        collection_material = json.dumps(
            {
                "catalog_changed": catalog_changed,
                "items": [
                    item.as_dict()
                    for item in sorted(candidates, key=lambda row: row.item_id)
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        collection_token = (
            "optional-components:sha256:"
            + hashlib.sha256(collection_material).hexdigest()
        )
        watermarks = tuple(
            ProductStateItemWatermark(
                item.item_id,
                revision=revision,
                change_token=item_tokens[item.item_id],
            )
            for item in selected
        )
        health = (
            _health(
                self.provider_id,
                observed,
                has_more=has_more,
                state="partial",
                freshness="stale",
                completeness="partial",
                safe_error_code="product_state.component_catalog_changed",
            )
            if catalog_changed
            else None
        )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=watermarks,
            has_more=has_more,
            health=health,
            revision=revision,
            change_token=collection_token,
        )


@dataclass(frozen=True)
class ProductStatePrivateWorkerSummary(ProductStateSupplementalItem):
    item_id: str
    worker_id: str
    component_id: str
    capability_id: str
    operation_id: str
    state: str
    generation: int
    updated_at_ns: int
    warm_policy: str
    supports_load: bool
    supports_unload: bool
    supports_cancel: bool
    cleanup_verified: bool
    has_failure: bool

    def __post_init__(self) -> None:
        for field in (
            "item_id",
            "worker_id",
            "component_id",
            "capability_id",
            "operation_id",
            "warm_policy",
        ):
            _id(getattr(self, field), field)
        if self.state not in _PRIVATE_WORKER_STATES:
            raise ValueError("private-worker state is unsupported")
        _positive(self.generation, "generation")
        _positive(self.updated_at_ns, "updated_at_ns")
        for field in (
            "supports_load",
            "supports_unload",
            "supports_cancel",
            "cleanup_verified",
            "has_failure",
        ):
            _boolean(getattr(self, field), field)

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "private_worker",
            "worker_id": self.worker_id,
            "component_id": self.component_id,
            "capability_id": self.capability_id,
            "operation_id": self.operation_id,
            "state": self.state,
            "generation": self.generation,
            "updated_at_ns": self.updated_at_ns,
            "warm_policy": self.warm_policy,
            "supports_load": self.supports_load,
            "supports_unload": self.supports_unload,
            "supports_cancel": self.supports_cancel,
            "cleanup_verified": self.cleanup_verified,
            "has_failure": self.has_failure,
        }


class PrivateWorkerStateProvider:
    provider_id = "private-workers"

    def __init__(self, authority: Any) -> None:
        if not any(
            callable(getattr(authority, method, None))
            for method in ("inventory_page", "list")
        ):
            raise TypeError("authority must expose a private-worker read plane")
        self._authority = authority

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        if after_item_id is not None:
            _id(after_item_id, "after_item_id")
        page_reader = getattr(self._authority, "inventory_page", None)
        if callable(page_reader):
            source_page = page_reader(
                after_worker_id=after_item_id,
                limit=bounded + 1,
            )
            workers = tuple(source_page.workers)
            source_has_more = source_page.has_more
            collection_revision = _positive(
                source_page.revision, "private-worker collection revision"
            )
            collection_token = None
        else:
            workers = tuple(self._authority.list(include_terminal=True))
            source_has_more = False
            collection_revision = None
        candidates = []
        for worker in workers:
            definition = worker.definition
            candidates.append(
                ProductStatePrivateWorkerSummary(
                    # The provider is already an identity namespace. Keeping
                    # the bounded source ID intact makes its keyset cursor
                    # exactly reversible for every valid worker identifier.
                    item_id=worker.worker_id,
                    worker_id=worker.worker_id,
                    component_id=definition.component_id,
                    capability_id=definition.capability_id,
                    operation_id=worker.operation_id,
                    state=worker.state,
                    generation=worker.generation,
                    updated_at_ns=worker.updated_at_ns,
                    warm_policy=definition.warm_policy,
                    supports_load=definition.supports_load,
                    supports_unload=definition.supports_unload,
                    supports_cancel=definition.supports_cancel,
                    cleanup_verified=worker.cleanup_verified,
                    has_failure=worker.failure_code is not None,
                )
            )
        selected, page_has_more = _keyset_page(
            candidates, after_item_id=after_item_id, limit=bounded
        )
        has_more = page_has_more or source_has_more
        item_tokens = {
            item.item_id: "private-worker:sha256:"
            + hashlib.sha256(
                json.dumps(
                    item.as_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            for item in candidates
        }
        if collection_revision is None:
            collection_material = json.dumps(
                [
                    item.as_dict()
                    for item in sorted(candidates, key=lambda row: row.item_id)
                ],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            collection_token = (
                "private-workers:sha256:"
                + hashlib.sha256(collection_material).hexdigest()
            )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=tuple(
                ProductStateItemWatermark(
                    item.item_id,
                    revision=item.generation,
                    change_token=item_tokens[item.item_id],
                )
                for item in selected
            ),
            has_more=has_more,
            revision=collection_revision,
            change_token=collection_token,
        )


@dataclass(frozen=True)
class ProductStateResourceBrokerSummary(ProductStateSupplementalItem):
    item_id: str
    broker_id: str
    revision: int
    active_count: int
    cleanup_required_count: int
    active_process_count: int
    active_activity_count: int
    provider_quota_count: int
    provider_quota_reservation_count: int

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        _id(self.broker_id, "broker_id")
        _nonnegative(self.revision, "revision")
        for field in (
            "active_count",
            "cleanup_required_count",
            "active_process_count",
            "active_activity_count",
            "provider_quota_count",
            "provider_quota_reservation_count",
        ):
            _nonnegative(getattr(self, field), field)

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "resource_broker",
            "broker_id": self.broker_id,
            "revision": self.revision,
            "active_count": self.active_count,
            "cleanup_required_count": self.cleanup_required_count,
            "active_process_count": self.active_process_count,
            "active_activity_count": self.active_activity_count,
            "provider_quota_count": self.provider_quota_count,
            "provider_quota_reservation_count": self.provider_quota_reservation_count,
        }


@dataclass(frozen=True)
class ProductStateResourceLeaseSummary(ProductStateSupplementalItem):
    item_id: str
    lease_id: str
    operation_id: str
    workload_id: str
    workload_kind: str
    admission_class: str
    state: str
    broker_revision: int
    expires_at_ns: int
    preemptible: bool

    def __post_init__(self) -> None:
        for field in (
            "item_id",
            "lease_id",
            "operation_id",
            "workload_id",
            "workload_kind",
            "admission_class",
        ):
            _id(getattr(self, field), field)
        if self.state not in _RESOURCE_STATES:
            raise ValueError("resource lease state is unsupported")
        _positive(self.broker_revision, "broker_revision")
        _positive(self.expires_at_ns, "expires_at_ns")
        _boolean(self.preemptible, "preemptible")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "resource_lease",
            "lease_id": self.lease_id,
            "operation_id": self.operation_id,
            "workload_id": self.workload_id,
            "workload_kind": self.workload_kind,
            "admission_class": self.admission_class,
            "state": self.state,
            "broker_revision": self.broker_revision,
            "expires_at_ns": self.expires_at_ns,
            "preemptible": self.preemptible,
        }


class GlobalResourceStateProvider:
    provider_id = "global-resources"

    def __init__(self, authority: Any | None) -> None:
        if authority is not None and not any(
            callable(getattr(authority, method, None))
            for method in ("active_lease_page", "snapshot")
        ):
            raise TypeError(
                "authority must expose a global-resource read plane or be null"
            )
        self._authority = authority
        # The broker owns a stable product identity and monotonic database
        # revision, but no durable observation generation.  Scope that revision
        # to this app-lifetime provider so a process restart or restored broker
        # database cannot masquerade as uninterrupted revision continuity.
        self._generation = "global-resource-provider:" + secrets.token_hex(16)

    @staticmethod
    def _source_after_lease_id(after_item_id: str | None) -> str | None:
        """Translate the product cursor into the broker's native lease cursor."""

        if after_item_id is None or after_item_id <= "resource-broker":
            return None
        prefix = "resource-lease:"
        if after_item_id.startswith(prefix):
            suffix = after_item_id.removeprefix(prefix)
            return suffix or None
        if after_item_id < prefix:
            return None
        # Broker-created lease IDs start with ``resource-lease-``.  A cursor
        # beyond the product lease namespace therefore maps to a valid upper
        # sentinel and correctly returns an empty source page.
        return "z" * 256

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        if self._authority is None:
            return _configured_off(
                self.provider_id,
                after_item_id=after_item_id,
                limit=bounded,
                observed_at_ns=observed,
            )
        source_page_reader = getattr(self._authority, "active_lease_page", None)
        native_page = callable(source_page_reader)
        if native_page:
            snapshot = source_page_reader(
                after_lease_id=self._source_after_lease_id(after_item_id),
                limit=bounded + 1,
            )
            source_has_more = snapshot.get("has_more")
            if not isinstance(source_has_more, bool):
                raise TypeError("global-resource page has_more is invalid")
        else:
            snapshot = self._authority.snapshot()
            source_has_more = False
        if not isinstance(snapshot, Mapping):
            raise TypeError("global-resource authority returned invalid snapshot")
        broker_id = _id(snapshot.get("broker_id"), "broker_id")
        revision = _nonnegative(snapshot.get("revision"), "broker revision")
        broker = ProductStateResourceBrokerSummary(
            item_id="resource-broker",
            broker_id=broker_id,
            revision=revision,
            active_count=_nonnegative(snapshot.get("active_count"), "active_count"),
            cleanup_required_count=_nonnegative(
                snapshot.get("cleanup_required_count"), "cleanup_required_count"
            ),
            active_process_count=_nonnegative(
                snapshot.get("active_process_count"), "active_process_count"
            ),
            active_activity_count=_nonnegative(
                snapshot.get("active_activity_count"), "active_activity_count"
            ),
            provider_quota_count=_nonnegative(
                snapshot.get("provider_quota_count"), "provider_quota_count"
            ),
            provider_quota_reservation_count=_nonnegative(
                snapshot.get("provider_quota_reservation_count"),
                "provider_quota_reservation_count",
            ),
        )
        raw_leases = snapshot.get("active_leases")
        if not isinstance(raw_leases, Sequence) or isinstance(
            raw_leases, (str, bytes, bytearray)
        ):
            raise TypeError("global-resource active leases are invalid")
        candidates: list[ProductStateSupplementalItem] = [broker]
        watermarks_by_id = {
            broker.item_id: ProductStateItemWatermark(
                broker.item_id,
                revision=revision,
            )
        }
        for raw in raw_leases:
            if not isinstance(raw, Mapping):
                raise TypeError("global-resource lease is invalid")
            receipt = raw.get("receipt")
            if not isinstance(receipt, Mapping):
                raise TypeError("global-resource lease receipt is invalid")
            request = receipt.get("request")
            admission = (
                request.get("admission_class") if isinstance(request, Mapping) else None
            )
            if not isinstance(request, Mapping) or not isinstance(admission, Mapping):
                raise TypeError("global-resource request is invalid")
            lease_id = _id(receipt.get("lease_id"), "lease_id")
            item = ProductStateResourceLeaseSummary(
                item_id=_item_id("resource-lease", lease_id),
                lease_id=lease_id,
                operation_id=request.get("operation_id"),
                workload_id=request.get("workload_id"),
                workload_kind=request.get("workload_kind"),
                admission_class=admission.get("name"),
                state=raw.get("status"),
                broker_revision=receipt.get("broker_revision"),
                expires_at_ns=receipt.get("expires_at_ns"),
                preemptible=request.get("preemptible"),
            )
            candidates.append(item)
            watermarks_by_id[item.item_id] = ProductStateItemWatermark(
                item.item_id, revision=item.broker_revision
            )
        selected, page_has_more = _keyset_page(
            candidates, after_item_id=after_item_id, limit=bounded
        )
        has_more = page_has_more or source_has_more
        collection_token = None
        if not native_page:
            collection_material = json.dumps(
                [
                    item.as_dict()
                    for item in sorted(candidates, key=lambda row: row.item_id)
                ],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            collection_token = (
                "global-resources:sha256:"
                + hashlib.sha256(collection_material).hexdigest()
            )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=tuple(watermarks_by_id[item.item_id] for item in selected),
            has_more=has_more,
            generation=self._generation,
            revision=revision,
            change_token=collection_token,
        )


@dataclass(frozen=True)
class ProductStateVmeProjectSummary(ProductStateSupplementalItem):
    item_id: str
    project_kind: str
    state: str
    revision: int
    size_bytes: int | None
    modified_at_ns: int | None
    recovered: bool

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        if self.project_kind not in {"current", "named"}:
            raise ValueError("project_kind is unsupported")
        if self.state not in {"available", "unavailable"}:
            raise ValueError("VME project state is unsupported")
        _nonnegative(self.revision, "revision")
        if self.size_bytes is not None:
            _nonnegative(self.size_bytes, "size_bytes")
        _optional_positive(self.modified_at_ns, "modified_at_ns")
        _boolean(self.recovered, "recovered")
        if self.state == "available" and (
            self.size_bytes is None or self.modified_at_ns is None
        ):
            raise ValueError("available VME project requires bounded metadata")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "vme_project",
            "project_kind": self.project_kind,
            "state": self.state,
            "revision": self.revision,
            "size_bytes": self.size_bytes,
            "modified_at_ns": self.modified_at_ns,
            "recovered": self.recovered,
            "project_name_included": False,
        }


class VmeProjectInventoryStateProvider:
    provider_id = "vme-projects"

    def __init__(self, store: Any) -> None:
        if not callable(getattr(store, "inventory_page", None)):
            raise TypeError("store must expose bounded VME inventory pages")
        self._store = store

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        page = self._store.inventory_page(
            after_item_id=after_item_id,
            limit=bounded,
        )
        if (
            not isinstance(page, VmeProjectInventoryPage)
            or page.after_item_id != after_item_id
            or page.requested_limit != bounded
        ):
            raise TypeError("VME project inventory page is invalid")
        items = tuple(
            ProductStateVmeProjectSummary(
                item_id=entry.item_id,
                project_kind=entry.project_kind,
                state=entry.state,
                revision=entry.revision,
                size_bytes=entry.size_bytes,
                modified_at_ns=entry.modified_at_ns,
                recovered=entry.recovered,
            )
            for entry in page.projects
        )
        item_watermarks = tuple(
            ProductStateItemWatermark(
                entry.item_id,
                revision=entry.revision,
                change_token=entry.change_token,
            )
            for entry in page.projects
        )
        if page.unavailable_count or page.truncated:
            health = _health(
                self.provider_id,
                observed,
                has_more=page.has_more,
                state="partial",
                freshness="unknown" if page.unavailable_count else "fresh",
                completeness="partial",
                safe_error_code=(
                    "product_state.vme_project_unavailable"
                    if page.unavailable_count
                    else "product_state.vme_project_inventory_truncated"
                ),
            )
        else:
            health = None
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=items,
            item_watermarks=item_watermarks,
            has_more=page.has_more,
            health=health,
            revision=page.revision,
            change_token=page.change_token,
        )


@dataclass(frozen=True)
class ProductStateSelfBuildSummary(ProductStateSupplementalItem):
    item_id: str
    state: str
    base_build_id: str
    dependency_lock_sha256: str
    effect_policy_sha256: str
    candidate_inventory_available: bool
    network_allowed: bool
    exact_approval_required: bool
    independent_review_required: bool

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        if self.state not in {"ready", "qualification_unavailable"}:
            raise ValueError("self-build state is unsupported")
        _id(self.base_build_id, "base_build_id")
        _sha256(self.dependency_lock_sha256, "dependency_lock_sha256")
        _sha256(self.effect_policy_sha256, "effect_policy_sha256")
        for field in (
            "candidate_inventory_available",
            "network_allowed",
            "exact_approval_required",
            "independent_review_required",
        ):
            _boolean(getattr(self, field), field)

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "self_build_status",
            "state": self.state,
            "base_build_id": self.base_build_id,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "effect_policy_sha256": self.effect_policy_sha256,
            "candidate_inventory_available": self.candidate_inventory_available,
            "network_allowed": self.network_allowed,
            "exact_approval_required": self.exact_approval_required,
            "independent_review_required": self.independent_review_required,
        }


class SelfBuildStatusStateProvider:
    provider_id = "self-build"

    def __init__(self, authority: Any) -> None:
        if not callable(getattr(getattr(authority, "policy", None), "sha256", None)):
            raise TypeError("authority must expose production self-build policy")
        self._authority = authority

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        available = _boolean(self._authority.available, "self-build available")
        build_id = _id(self._authority.build_id, "self-build build_id")
        dependency = _sha256(
            self._authority.dependency_lock_sha256,
            "self-build dependency lock",
        )
        policy = _sha256(self._authority.policy.sha256(), "self-build policy")
        item = ProductStateSelfBuildSummary(
            item_id="self-build-status",
            state="ready" if available else "qualification_unavailable",
            base_build_id=build_id,
            dependency_lock_sha256=dependency,
            effect_policy_sha256=policy,
            candidate_inventory_available=False,
            network_allowed=False,
            exact_approval_required=True,
            independent_review_required=True,
        )
        change_material = json.dumps(
            {
                "available": available,
                "build_id": build_id,
                "dependency_lock_sha256": dependency,
                "effect_policy_sha256": policy,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        change_token = (
            "self-build:sha256:" + hashlib.sha256(change_material).hexdigest()
        )
        selected, has_more = _keyset_page(
            (item,), after_item_id=after_item_id, limit=bounded
        )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=(
                ProductStateItemWatermark(
                    item.item_id,
                    generation=build_id,
                    change_token=change_token,
                ),
            )
            if selected
            else (),
            has_more=has_more,
            generation=build_id,
            change_token=change_token,
        )


@dataclass(frozen=True)
class ProductStateTelemetrySummary(ProductStateSupplementalItem):
    item_id: str
    generation: str
    collector_count: int
    healthy_count: int
    degraded_count: int
    failed_count: int
    never_collected_count: int
    unavailable_count: int
    fresh_count: int
    stale_count: int
    unknown_freshness_count: int
    complete_count: int
    partial_count: int
    unknown_completeness_count: int
    accepted_event_count: int
    dropped_event_count: int
    rejected_event_count: int

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        _id(self.generation, "generation")
        for field in (
            "collector_count",
            "healthy_count",
            "degraded_count",
            "failed_count",
            "never_collected_count",
            "unavailable_count",
            "fresh_count",
            "stale_count",
            "unknown_freshness_count",
            "complete_count",
            "partial_count",
            "unknown_completeness_count",
            "accepted_event_count",
            "dropped_event_count",
            "rejected_event_count",
        ):
            _nonnegative(getattr(self, field), field)
        if (
            sum(
                (
                    self.healthy_count,
                    self.degraded_count,
                    self.failed_count,
                    self.never_collected_count,
                    self.unavailable_count,
                )
            )
            != self.collector_count
        ):
            raise ValueError("telemetry collector-state counts disagree")
        if (
            sum((self.fresh_count, self.stale_count, self.unknown_freshness_count))
            != self.collector_count
        ):
            raise ValueError("telemetry freshness counts disagree")
        if (
            sum(
                (
                    self.complete_count,
                    self.partial_count,
                    self.unknown_completeness_count,
                )
            )
            != self.collector_count
        ):
            raise ValueError("telemetry completeness counts disagree")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "telemetry_summary",
            "telemetry_only": True,
            "generation": self.generation,
            "collector_count": self.collector_count,
            "collector_state_counts": {
                "healthy": self.healthy_count,
                "degraded": self.degraded_count,
                "failed": self.failed_count,
                "never_collected": self.never_collected_count,
                "unavailable": self.unavailable_count,
            },
            "freshness_counts": {
                "fresh": self.fresh_count,
                "stale": self.stale_count,
                "unknown": self.unknown_freshness_count,
            },
            "completeness_counts": {
                "complete": self.complete_count,
                "partial": self.partial_count,
                "unknown": self.unknown_completeness_count,
            },
            "event_ingest_counts": {
                "accepted": self.accepted_event_count,
                "dropped": self.dropped_event_count,
                "rejected": self.rejected_event_count,
            },
            "lifecycle_truth": False,
        }


class ObservabilityTelemetryStateProvider:
    provider_id = "observability-telemetry"

    def __init__(self, authority: Any) -> None:
        if not callable(getattr(authority, "generation", None)) or not callable(
            getattr(authority, "collectors", None)
        ):
            raise TypeError(
                "authority must expose observability generation and collectors"
            )
        self._authority = authority

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        generation = _id(self._authority.generation(), "observability generation")
        collectors = tuple(self._authority.collectors(now_ns=observed))
        state_counts = {key: 0 for key in _COLLECTOR_STATES}
        freshness_counts = {key: 0 for key in _FRESHNESS_STATES}
        completeness_counts = {key: 0 for key in _COMPLETENESS_STATES}
        accepted = dropped = rejected = 0
        for collector in collectors:
            if not isinstance(collector, Mapping):
                raise TypeError("observability collector state is invalid")
            state = collector.get("state")
            freshness = collector.get("freshness")
            completeness = collector.get("completeness")
            if state not in state_counts or freshness not in freshness_counts:
                raise ValueError("observability collector health is unsupported")
            if completeness not in completeness_counts:
                raise ValueError("observability collector completeness is unsupported")
            state_counts[state] += 1
            freshness_counts[freshness] += 1
            completeness_counts[completeness] += 1
            accepted += _nonnegative(
                collector.get("accepted_events"), "accepted_events"
            )
            dropped += _nonnegative(collector.get("dropped_events"), "dropped_events")
            rejected += _nonnegative(
                collector.get("rejected_events"), "rejected_events"
            )
        item = ProductStateTelemetrySummary(
            item_id="telemetry-summary",
            generation=generation,
            collector_count=len(collectors),
            healthy_count=state_counts["healthy"],
            degraded_count=state_counts["degraded"],
            failed_count=state_counts["failed"],
            never_collected_count=state_counts["never_collected"],
            unavailable_count=state_counts["unavailable"],
            fresh_count=freshness_counts["fresh"],
            stale_count=freshness_counts["stale"],
            unknown_freshness_count=freshness_counts["unknown"],
            complete_count=completeness_counts["complete"],
            partial_count=completeness_counts["partial"],
            unknown_completeness_count=completeness_counts["unknown"],
            accepted_event_count=accepted,
            dropped_event_count=dropped,
            rejected_event_count=rejected,
        )
        change_material = json.dumps(
            item.as_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        change_token = "telemetry:sha256:" + hashlib.sha256(change_material).hexdigest()
        degraded = (
            not collectors
            or state_counts["healthy"] != len(collectors)
            or freshness_counts["fresh"] != len(collectors)
            or completeness_counts["complete"] != len(collectors)
        )
        health = None
        if degraded:
            health = _health(
                self.provider_id,
                observed,
                state="partial",
                freshness=(
                    "stale"
                    if freshness_counts["stale"]
                    else "unknown"
                    if freshness_counts["unknown"] or not collectors
                    else "fresh"
                ),
                completeness=(
                    "unknown"
                    if completeness_counts["unknown"] == len(collectors)
                    else "partial"
                ),
                safe_error_code="product_state.telemetry_degraded",
            )
        selected, has_more = _keyset_page(
            (item,), after_item_id=after_item_id, limit=bounded
        )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=(
                ProductStateItemWatermark(
                    item.item_id,
                    generation=generation,
                    change_token=change_token,
                ),
            )
            if selected
            else (),
            has_more=has_more,
            health=health,
            generation=generation,
            change_token=change_token,
        )


@dataclass(frozen=True)
class ProductStateModelRouteSummary(ProductStateSupplementalItem):
    item_id: str
    role: str
    provider_id: str
    model: str
    privacy: str
    remote_endpoint: bool

    def __post_init__(self) -> None:
        _id(self.item_id, "item_id")
        if self.role not in {"worker", "reviewer"}:
            raise ValueError("model route role is unsupported")
        _id(self.provider_id, "model route provider_id")
        _text(self.model, "model", maximum_bytes=512)
        if self.privacy not in {"local_only", "remote_allowed"}:
            raise ValueError("model route privacy is unsupported")
        _boolean(self.remote_endpoint, "remote_endpoint")
        if self.privacy == "local_only" and self.remote_endpoint:
            raise ValueError("local-only model route cannot be remote")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PRODUCT_STATE_SCHEMA_VERSION,
            "item_id": self.item_id,
            "entity_kind": "model_route",
            "role": self.role,
            "provider_id": self.provider_id,
            "model": self.model,
            "privacy": self.privacy,
            "remote_endpoint": self.remote_endpoint,
        }


class ModelRouteStateProvider:
    provider_id = "model-routes"

    def __init__(self, harness: Any | None, model_fleet: Any | None = None) -> None:
        if model_fleet is not None and not callable(
            getattr(model_fleet, "configured_model_routes", None)
        ):
            raise TypeError("model_fleet must expose configured_model_routes")
        self._harness = harness
        self._model_fleet = model_fleet

    def read_supplemental(
        self, *, after_item_id: str | None, limit: int, observed_at_ns: int
    ) -> ProductStateSupplementalSection:
        bounded = _limit(limit)
        observed = _positive(observed_at_ns, "observed_at_ns")
        if self._harness is None and self._model_fleet is None:
            return _configured_off(
                self.provider_id,
                after_item_id=after_item_id,
                limit=bounded,
                observed_at_ns=observed,
            )
        candidates: list[ProductStateModelRouteSummary] = []
        if self._harness is not None:
            runtime = getattr(self._harness, "runtime", None)
            for role in ("worker", "reviewer"):
                participant = getattr(runtime, role, None)
                if role == "reviewer" and participant is None:
                    continue
                route = getattr(participant, "route", None)
                if route is None:
                    raise TypeError("model harness route is unavailable")
                remote_endpoint = _remote_endpoint(route.endpoint)
                candidates.append(
                    ProductStateModelRouteSummary(
                        item_id=f"model-route:{role}",
                        role=role,
                        provider_id=route.provider_id,
                        model=route.model,
                        privacy=route.privacy,
                        remote_endpoint=remote_endpoint,
                    )
                )
        if self._model_fleet is not None:
            routes = tuple(self._model_fleet.configured_model_routes())
            if len(routes) > 64:
                raise ValueError("configured model-route inventory exceeds its bound")
            for route in routes:
                if not isinstance(route, Mapping):
                    raise TypeError("configured model route must be an object")
                route_ref = _id(route.get("route_ref"), "model route_ref")
                provider_id = _id(route.get("provider_id"), "model route provider_id")
                model = _text(route.get("model"), "model", maximum_bytes=512)
                roles = route.get("supported_roles")
                if (
                    isinstance(roles, (str, bytes, bytearray))
                    or not isinstance(roles, Sequence)
                    or not roles
                ):
                    raise TypeError("configured model route roles are unavailable")
                normalized_roles = tuple(
                    _id(role, "configured model route role") for role in roles
                )
                if any(
                    role not in INFERENCE_TEAM_ROLE_KINDS for role in normalized_roles
                ):
                    raise ValueError("configured model route role is unsupported")
                projected_roles = []
                if any(role != "reviewer" for role in normalized_roles):
                    projected_roles.append("worker")
                if "reviewer" in normalized_roles:
                    projected_roles.append("reviewer")
                for role in projected_roles:
                    candidates.append(
                        ProductStateModelRouteSummary(
                            item_id=f"model-route:{route_ref}:{role}",
                            role=role,
                            provider_id=provider_id,
                            model=model,
                            privacy="local_only",
                            remote_endpoint=False,
                        )
                    )
        candidates.sort(key=lambda item: item.item_id)
        if len({item.item_id for item in candidates}) != len(candidates):
            raise ValueError("model route projection identities must be unique")
        material = json.dumps(
            [item.as_dict() for item in candidates],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        change_token = "model-routes:sha256:" + hashlib.sha256(material).hexdigest()
        selected, has_more = _keyset_page(
            candidates, after_item_id=after_item_id, limit=bounded
        )
        return _section(
            self.provider_id,
            after_item_id=after_item_id,
            limit=bounded,
            observed_at_ns=observed,
            items=selected,
            item_watermarks=tuple(
                ProductStateItemWatermark(item.item_id, change_token=change_token)
                for item in selected
            ),
            has_more=has_more,
            change_token=change_token,
        )


__all__ = [
    "GlobalResourceStateProvider",
    "ModelRouteStateProvider",
    "ObservabilityTelemetryStateProvider",
    "OptionalComponentStateProvider",
    "OrchestratorGraphStateProvider",
    "PrivateWorkerStateProvider",
    "ProductStateCapsuleSummary",
    "ProductStateComponentSummary",
    "ProductStateGoalSummary",
    "ProductStateModelRouteSummary",
    "ProductStatePrivateWorkerSummary",
    "ProductStateResourceBrokerSummary",
    "ProductStateResourceLeaseSummary",
    "ProductStateScheduleSummary",
    "ProductStateSelfBuildSummary",
    "ProductStateTelemetrySummary",
    "ProductStateTeamSummary",
    "ProductStateVmeProjectSummary",
    "SelfBuildStatusStateProvider",
    "VmeProjectInventoryStateProvider",
]
