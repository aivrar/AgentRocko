"""Strict contracts for Agent Rocko's durable capsule graph."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .contract_spine import SessionIdentity, validate_session_identity
from .contract_spine.retained_agent import AgentMailboxSnapshot


AGENT_GRAPH_SCHEMA_VERSION = 1
MAX_AGENT_GRAPH_JSON_BYTES = 2 * 1024 * 1024
AGENT_GRAPH_JSON_CHUNK_BYTES = 64 * 1024
MAX_AGENT_GRAPH_CAPSULES = 2_048  # Active (non-archived) capsules; enforced when a capsule is created.
# Wave 18: archived capsules stay in the graph but no longer use active slots; this bounds the retained total.
MAX_AGENT_GRAPH_RETAINED_CAPSULES = 16_384
MAX_AGENT_GRAPH_GRANTS = 8_192
MAX_AGENT_GRAPH_TEAMS = 1_024
MAX_AGENT_GRAPH_GOALS = 4_096
MAX_AGENT_GRAPH_SCHEDULES = 4_096
MAX_AGENT_GRAPH_CHILD_DEPTH = 32
MAX_AGENT_GRAPH_COLLECTION_ITEMS = 256
MAX_AGENT_GRAPH_TEXT_BYTES = 16 * 1024

CAPSULE_KINDS = (
    "master_orchestrator",
    "sub_orchestrator",
    "worker",
    "verifier",
    "reviewer",
)
CAPSULE_ORIGINS = ("system", "user", "delegated")
CAPSULE_STATES = (
    "active",
    "waiting",
    "paused",
    "passivated",
    "completed",
    "failed",
    "cancelled",
    "archived",
)
CAPSULE_ISOLATION_LEVELS = (
    "logical",
    "dedicated_process",
    "sandbox",
    "remote_node",
)
VISIBILITY_PERMISSIONS = (
    "discover",
    "view_resource_metadata",
    "receive_summary",
    "read_content",
    "send_messages",
    "publish_content",
    "delegate_objective",
    "adjust_budget",
    "control_lifecycle",
    "change_authority",
    "archive_export",
)
VISIBILITY_SCOPE_KINDS = ("capsule", "project", "operation", "artifact")
GOAL_STATES = ("planned", "active", "blocked", "completed", "cancelled")
SCHEDULE_KINDS = ("once", "interval")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be text")
    if not allow_empty and not value:
        raise ValueError(f"{field} must be nonempty")
    if len(value.encode("utf-8")) > MAX_AGENT_GRAPH_TEXT_BYTES:
        raise ValueError(f"{field} exceeds its byte limit")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _optional_identifier(value: Any, field: str) -> str | None:
    return None if value is None else _identifier(value, field)


def _identifiers(
    value: Any,
    field: str,
    *,
    maximum: int = MAX_AGENT_GRAPH_COLLECTION_ITEMS,
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > maximum:
        raise ValueError(f"{field} exceeds its item limit")
    if len(set(result)) != len(result):
        raise ValueError(f"{field} must contain unique values")
    return result


def _strict(value: Any, field: str, names: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [name for name in names if name not in value]
    unexpected = sorted(key for key in value if key not in names)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {name: value[name] for name in names}


def _session(value: Any) -> SessionIdentity:
    if isinstance(value, SessionIdentity):
        return value
    issues = validate_session_identity(value)
    if issues:
        raise ValueError("; ".join(issues))
    if not isinstance(value, Mapping):
        raise TypeError("session must be an object")
    return SessionIdentity(**dict(value))


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_AGENT_GRAPH_JSON_BYTES:
        raise ValueError("agent graph JSON exceeds its persistence limit")
    return encoded


@dataclass(frozen=True)
class AgentCapsule:
    """One addressable logical orchestrator or bounded retained agent."""

    schema_version: int
    graph_id: str
    capsule_id: str
    session: SessionIdentity
    capsule_kind: str
    origin: str
    parent_capsule_id: str | None
    name: str
    objective: str
    status: str
    isolation_level: str
    revision: int
    created_at_ns: int
    updated_at_ns: int
    checkpoint_id: str | None
    project_ids: tuple[str, ...]
    capability_ids: tuple[str, ...]
    can_create_children: bool
    max_descendant_depth: int
    model_route_ref: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.graph_id, "graph_id")
        _identifier(self.capsule_id, "capsule_id")
        if len(self.capsule_id) > 128:
            raise ValueError("capsule_id must be at most 128 characters")
        object.__setattr__(self, "session", _session(self.session))
        if self.capsule_kind not in CAPSULE_KINDS:
            raise ValueError("capsule_kind is unsupported")
        if self.origin not in CAPSULE_ORIGINS:
            raise ValueError("origin is unsupported")
        object.__setattr__(
            self,
            "parent_capsule_id",
            _optional_identifier(self.parent_capsule_id, "parent_capsule_id"),
        )
        if self.parent_capsule_id is not None and len(self.parent_capsule_id) > 128:
            raise ValueError("parent_capsule_id must be at most 128 characters")
        if self.parent_capsule_id == self.capsule_id:
            raise ValueError("capsule cannot be its own parent")
        _text(self.name, "name")
        _text(self.objective, "objective")
        if self.status not in CAPSULE_STATES:
            raise ValueError("status is unsupported")
        if self.isolation_level not in CAPSULE_ISOLATION_LEVELS:
            raise ValueError("isolation_level is unsupported")
        _nonnegative(self.revision, "revision")
        _positive(self.created_at_ns, "created_at_ns")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.updated_at_ns < self.created_at_ns:
            raise ValueError("updated_at_ns cannot precede created_at_ns")
        object.__setattr__(
            self,
            "checkpoint_id",
            _optional_identifier(self.checkpoint_id, "checkpoint_id"),
        )
        object.__setattr__(
            self, "project_ids", _identifiers(self.project_ids, "project_id")
        )
        object.__setattr__(
            self,
            "capability_ids",
            _identifiers(self.capability_ids, "capability_id"),
        )
        object.__setattr__(
            self,
            "model_route_ref",
            _optional_identifier(self.model_route_ref, "model_route_ref"),
        )
        if not isinstance(self.can_create_children, bool):
            raise TypeError("can_create_children must be a boolean")
        _nonnegative(self.max_descendant_depth, "max_descendant_depth")
        if self.max_descendant_depth > MAX_AGENT_GRAPH_CHILD_DEPTH:
            raise ValueError("max_descendant_depth exceeds its limit")
        if not self.can_create_children and self.max_descendant_depth != 0:
            raise ValueError(
                "max_descendant_depth must be zero when child creation is disabled"
            )
        if self.status == "passivated" and self.checkpoint_id is None:
            raise ValueError("passivated capsules require checkpoint_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "capsule_id": self.capsule_id,
            "session": self.session.as_dict(),
            "capsule_kind": self.capsule_kind,
            "origin": self.origin,
            "parent_capsule_id": self.parent_capsule_id,
            "name": self.name,
            "objective": self.objective,
            "status": self.status,
            "isolation_level": self.isolation_level,
            "revision": self.revision,
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "checkpoint_id": self.checkpoint_id,
            "project_ids": list(self.project_ids),
            "capability_ids": list(self.capability_ids),
            "can_create_children": self.can_create_children,
            "max_descendant_depth": self.max_descendant_depth,
            "model_route_ref": self.model_route_ref,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentCapsule":
        if not isinstance(value, Mapping):
            raise TypeError("capsule must be an object")
        compatible = dict(value)
        # Schema v1 snapshots written before route-bound inference teams did not
        # carry this optional field. Missing means explicitly unbound; unknown
        # fields remain rejected by the same strict decoder below.
        compatible.setdefault("model_route_ref", None)
        fields = _strict(compatible, "capsule", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "session": _session(fields["session"]),
                "project_ids": tuple(fields["project_ids"]),
                "capability_ids": tuple(fields["capability_ids"]),
            }
        )


@dataclass(frozen=True)
class AgentVisibilityGrant:
    """Separate, revocable content/communication/control authority."""

    schema_version: int
    graph_id: str
    grant_id: str
    subject_capsule_id: str
    grantee_kind: str
    grantee_id: str
    scope_kind: str
    scope_id: str
    permissions: tuple[str, ...]
    created_at_ns: int
    expires_at_ns: int | None
    revoked_at_ns: int | None
    revision: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("graph_id", "grant_id", "subject_capsule_id", "grantee_id"):
            _identifier(getattr(self, field), field)
        if self.grantee_kind not in ("user", "capsule"):
            raise ValueError("grantee_kind is unsupported")
        if self.scope_kind not in VISIBILITY_SCOPE_KINDS:
            raise ValueError("scope_kind is unsupported")
        _identifier(self.scope_id, "scope_id")
        permissions = _identifiers(self.permissions, "permission", maximum=32)
        unknown = sorted(set(permissions) - set(VISIBILITY_PERMISSIONS))
        if unknown:
            raise ValueError(f"permissions contain unsupported value: {unknown[0]}")
        if not permissions:
            raise ValueError("permissions must not be empty")
        object.__setattr__(self, "permissions", permissions)
        _positive(self.created_at_ns, "created_at_ns")
        if self.expires_at_ns is not None:
            _positive(self.expires_at_ns, "expires_at_ns")
            if self.expires_at_ns <= self.created_at_ns:
                raise ValueError("expires_at_ns must follow created_at_ns")
        if self.revoked_at_ns is not None:
            _positive(self.revoked_at_ns, "revoked_at_ns")
            if self.revoked_at_ns < self.created_at_ns:
                raise ValueError("revoked_at_ns cannot precede created_at_ns")
        _nonnegative(self.revision, "revision")

    @property
    def active(self) -> bool:
        return self.revoked_at_ns is None

    def allows(self, permission: str, *, observed_at_ns: int) -> bool:
        return (
            self.active
            and permission in self.permissions
            and (self.expires_at_ns is None or observed_at_ns < self.expires_at_ns)
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "grant_id": self.grant_id,
            "subject_capsule_id": self.subject_capsule_id,
            "grantee_kind": self.grantee_kind,
            "grantee_id": self.grantee_id,
            "scope_kind": self.scope_kind,
            "scope_id": self.scope_id,
            "permissions": list(self.permissions),
            "created_at_ns": self.created_at_ns,
            "expires_at_ns": self.expires_at_ns,
            "revoked_at_ns": self.revoked_at_ns,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentVisibilityGrant":
        fields = _strict(value, "visibility_grant", tuple(cls.__dataclass_fields__))
        return cls(**{**fields, "permissions": tuple(fields["permissions"])})


@dataclass(frozen=True)
class AgentTeam:
    schema_version: int
    graph_id: str
    team_id: str
    name: str
    coordinator_capsule_id: str
    member_capsule_ids: tuple[str, ...]
    project_ids: tuple[str, ...]
    revision: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("graph_id", "team_id", "coordinator_capsule_id"):
            _identifier(getattr(self, field), field)
        _text(self.name, "name")
        object.__setattr__(
            self,
            "member_capsule_ids",
            _identifiers(self.member_capsule_ids, "member_capsule_id"),
        )
        if self.coordinator_capsule_id not in self.member_capsule_ids:
            raise ValueError("coordinator must be a team member")
        object.__setattr__(
            self, "project_ids", _identifiers(self.project_ids, "project_id")
        )
        _nonnegative(self.revision, "revision")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "team_id": self.team_id,
            "name": self.name,
            "coordinator_capsule_id": self.coordinator_capsule_id,
            "member_capsule_ids": list(self.member_capsule_ids),
            "project_ids": list(self.project_ids),
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentTeam":
        fields = _strict(value, "team", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "member_capsule_ids": tuple(fields["member_capsule_ids"]),
                "project_ids": tuple(fields["project_ids"]),
            }
        )


@dataclass(frozen=True)
class AgentGoal:
    schema_version: int
    graph_id: str
    goal_id: str
    owner_capsule_id: str
    parent_goal_id: str | None
    objective: str
    state: str
    acceptance_check_ids: tuple[str, ...]
    created_at_ns: int
    deadline_at_ns: int | None
    revision: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("graph_id", "goal_id", "owner_capsule_id"):
            _identifier(getattr(self, field), field)
        object.__setattr__(
            self,
            "parent_goal_id",
            _optional_identifier(self.parent_goal_id, "parent_goal_id"),
        )
        if self.parent_goal_id == self.goal_id:
            raise ValueError("goal cannot parent itself")
        _text(self.objective, "objective")
        if self.state not in GOAL_STATES:
            raise ValueError("goal state is unsupported")
        object.__setattr__(
            self,
            "acceptance_check_ids",
            _identifiers(self.acceptance_check_ids, "acceptance_check_id"),
        )
        if not self.acceptance_check_ids:
            raise ValueError("goal requires at least one acceptance check")
        _positive(self.created_at_ns, "created_at_ns")
        if self.deadline_at_ns is not None:
            _positive(self.deadline_at_ns, "deadline_at_ns")
            if self.deadline_at_ns <= self.created_at_ns:
                raise ValueError("deadline_at_ns must follow created_at_ns")
        _nonnegative(self.revision, "revision")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "goal_id": self.goal_id,
            "owner_capsule_id": self.owner_capsule_id,
            "parent_goal_id": self.parent_goal_id,
            "objective": self.objective,
            "state": self.state,
            "acceptance_check_ids": list(self.acceptance_check_ids),
            "created_at_ns": self.created_at_ns,
            "deadline_at_ns": self.deadline_at_ns,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentGoal":
        fields = _strict(value, "goal", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "acceptance_check_ids": tuple(fields["acceptance_check_ids"]),
            }
        )


@dataclass(frozen=True)
class AgentSchedule:
    schema_version: int
    graph_id: str
    schedule_id: str
    owner_capsule_id: str
    goal_id: str
    schedule_kind: str
    interval_ns: int | None
    next_due_at_ns: int
    enabled: bool
    revision: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("graph_id", "schedule_id", "owner_capsule_id", "goal_id"):
            _identifier(getattr(self, field), field)
        if self.schedule_kind not in SCHEDULE_KINDS:
            raise ValueError("schedule_kind is unsupported")
        if self.schedule_kind == "once" and self.interval_ns is not None:
            raise ValueError("once schedules cannot have interval_ns")
        if self.schedule_kind == "interval":
            _positive(self.interval_ns, "interval_ns")
        _positive(self.next_due_at_ns, "next_due_at_ns")
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be a boolean")
        _nonnegative(self.revision, "revision")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "schedule_id": self.schedule_id,
            "owner_capsule_id": self.owner_capsule_id,
            "goal_id": self.goal_id,
            "schedule_kind": self.schedule_kind,
            "interval_ns": self.interval_ns,
            "next_due_at_ns": self.next_due_at_ns,
            "enabled": self.enabled,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentSchedule":
        return cls(**_strict(value, "schedule", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class AgentGraphSnapshot:
    """Bounded deterministic projection reconstructed from canonical events."""

    schema_version: int
    graph_id: str
    revision: int
    capsules: tuple[AgentCapsule, ...]
    grants: tuple[AgentVisibilityGrant, ...]
    teams: tuple[AgentTeam, ...]
    goals: tuple[AgentGoal, ...]
    schedules: tuple[AgentSchedule, ...]
    mailboxes: tuple[AgentMailboxSnapshot, ...]
    last_event_hash: str | None

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.graph_id, "graph_id")
        _nonnegative(self.revision, "revision")
        object.__setattr__(
            self,
            "capsules",
            tuple(
                sorted(
                    (
                        item
                        if isinstance(item, AgentCapsule)
                        else AgentCapsule.from_dict(item)
                        for item in self.capsules
                    ),
                    key=lambda item: item.capsule_id,
                )
            ),
        )
        object.__setattr__(
            self,
            "grants",
            tuple(
                sorted(
                    (
                        item
                        if isinstance(item, AgentVisibilityGrant)
                        else AgentVisibilityGrant.from_dict(item)
                        for item in self.grants
                    ),
                    key=lambda item: item.grant_id,
                )
            ),
        )
        object.__setattr__(
            self,
            "teams",
            tuple(
                sorted(
                    (
                        item if isinstance(item, AgentTeam) else AgentTeam.from_dict(item)
                        for item in self.teams
                    ),
                    key=lambda item: item.team_id,
                )
            ),
        )
        object.__setattr__(
            self,
            "goals",
            tuple(
                sorted(
                    (
                        item if isinstance(item, AgentGoal) else AgentGoal.from_dict(item)
                        for item in self.goals
                    ),
                    key=lambda item: item.goal_id,
                )
            ),
        )
        object.__setattr__(
            self,
            "schedules",
            tuple(
                sorted(
                    (
                        item
                        if isinstance(item, AgentSchedule)
                        else AgentSchedule.from_dict(item)
                        for item in self.schedules
                    ),
                    key=lambda item: item.schedule_id,
                )
            ),
        )
        object.__setattr__(
            self,
            "mailboxes",
            tuple(
                sorted(
                    (
                        item
                        if isinstance(item, AgentMailboxSnapshot)
                        else AgentMailboxSnapshot.from_dict(item)
                        for item in self.mailboxes
                    ),
                    key=lambda item: item.owner_agent_id,
                )
            ),
        )
        self._validate_graph()
        if self.last_event_hash is not None and (
            not isinstance(self.last_event_hash, str)
            or len(self.last_event_hash) != 64
            or any(character not in "0123456789abcdef" for character in self.last_event_hash)
        ):
            raise ValueError("last_event_hash must be lowercase SHA-256 or null")

    def _validate_graph(self) -> None:
        limits = (
            (self.capsules, MAX_AGENT_GRAPH_RETAINED_CAPSULES, "capsules", "capsule_id"),
            (self.grants, MAX_AGENT_GRAPH_GRANTS, "grants", "grant_id"),
            (self.teams, MAX_AGENT_GRAPH_TEAMS, "teams", "team_id"),
            (self.goals, MAX_AGENT_GRAPH_GOALS, "goals", "goal_id"),
            (self.schedules, MAX_AGENT_GRAPH_SCHEDULES, "schedules", "schedule_id"),
            (self.mailboxes, MAX_AGENT_GRAPH_RETAINED_CAPSULES, "mailboxes", "owner_agent_id"),
        )
        for values, maximum, field, identity in limits:
            if len(values) > maximum:
                raise ValueError(f"{field} exceeds its item limit")
            ids = [getattr(item, identity) for item in values]
            if len(set(ids)) != len(ids):
                raise ValueError(f"{field} identities must be unique")
        capsules = {item.capsule_id: item for item in self.capsules}
        if set(capsules) != {item.owner_agent_id for item in self.mailboxes}:
            raise ValueError("every capsule must have exactly one mailbox")
        roots = [item for item in self.capsules if item.parent_capsule_id is None]
        if self.capsules and len(roots) != 1:
            raise ValueError("agent graph must have exactly one root capsule")
        if roots and roots[0].capsule_kind != "master_orchestrator":
            raise ValueError("agent graph root must be master_orchestrator")
        for capsule in self.capsules:
            if capsule.graph_id != self.graph_id:
                raise ValueError("capsule graph_id mismatch")
            if capsule.parent_capsule_id is not None and capsule.parent_capsule_id not in capsules:
                raise ValueError("capsule parent is missing")
        for capsule in self.capsules:
            seen: set[str] = set()
            cursor: AgentCapsule | None = capsule
            depth = 0
            while cursor is not None and cursor.parent_capsule_id is not None:
                if cursor.capsule_id in seen:
                    raise ValueError("capsule parent graph contains a cycle")
                seen.add(cursor.capsule_id)
                depth += 1
                if depth > MAX_AGENT_GRAPH_CHILD_DEPTH:
                    raise ValueError("capsule depth exceeds its limit")
                cursor = capsules.get(cursor.parent_capsule_id)
        for grant in self.grants:
            if grant.graph_id != self.graph_id or grant.subject_capsule_id not in capsules:
                raise ValueError("visibility grant references an unknown capsule")
            if grant.grantee_kind == "capsule" and grant.grantee_id not in capsules:
                raise ValueError("visibility grantee capsule is missing")
        for team in self.teams:
            if team.graph_id != self.graph_id or any(
                capsule_id not in capsules for capsule_id in team.member_capsule_ids
            ):
                raise ValueError("team references an unknown capsule")
        goals = {item.goal_id: item for item in self.goals}
        for goal in self.goals:
            if goal.graph_id != self.graph_id or goal.owner_capsule_id not in capsules:
                raise ValueError("goal references an unknown capsule")
            if goal.parent_goal_id is not None and goal.parent_goal_id not in goals:
                raise ValueError("goal parent is missing")
        for schedule in self.schedules:
            if (
                schedule.graph_id != self.graph_id
                or schedule.owner_capsule_id not in capsules
                or schedule.goal_id not in goals
                or goals[schedule.goal_id].owner_capsule_id != schedule.owner_capsule_id
            ):
                raise ValueError("schedule references an invalid capsule/goal pair")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "graph_id": self.graph_id,
            "revision": self.revision,
            "capsules": [item.as_dict() for item in self.capsules],
            "grants": [item.as_dict() for item in self.grants],
            "teams": [item.as_dict() for item in self.teams],
            "goals": [item.as_dict() for item in self.goals],
            "schedules": [item.as_dict() for item in self.schedules],
            "mailboxes": [item.as_dict() for item in self.mailboxes],
            "last_event_hash": self.last_event_hash,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def iter_json(self) -> Iterator[bytes]:
        """Stream canonical JSON for a validated graph in bounded byte chunks.

        A complete graph may exceed the small-document to_json/from_json limit.
        Export consumers own their destination and total byte budget; chunks may
        split a UTF-8 character and must be written as bytes or decoded together.
        """
        encoder = json.JSONEncoder(
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        pending = bytearray()
        for text in encoder.iterencode(self.as_dict()):
            encoded = text.encode("utf-8")
            offset = 0
            while offset < len(encoded):
                count = min(AGENT_GRAPH_JSON_CHUNK_BYTES - len(pending), len(encoded) - offset)
                pending.extend(encoded[offset : offset + count])
                offset += count
                if len(pending) == AGENT_GRAPH_JSON_CHUNK_BYTES:
                    yield bytes(pending)
                    pending.clear()
        if pending:
            yield bytes(pending)

    def sha256(self) -> str:
        digest = hashlib.sha256()
        for chunk in self.iter_json():
            digest.update(chunk)
        return digest.hexdigest()

    @classmethod
    def empty(cls, graph_id: str) -> "AgentGraphSnapshot":
        return cls(
            schema_version=AGENT_GRAPH_SCHEMA_VERSION,
            graph_id=graph_id,
            revision=0,
            capsules=(),
            grants=(),
            teams=(),
            goals=(),
            schedules=(),
            mailboxes=(),
            last_event_hash=None,
        )

    @classmethod
    def from_dict(cls, value: Any) -> "AgentGraphSnapshot":
        fields = _strict(value, "agent_graph", tuple(cls.__dataclass_fields__))
        return cls(
            schema_version=fields["schema_version"],
            graph_id=fields["graph_id"],
            revision=fields["revision"],
            capsules=tuple(AgentCapsule.from_dict(item) for item in fields["capsules"]),
            grants=tuple(
                AgentVisibilityGrant.from_dict(item) for item in fields["grants"]
            ),
            teams=tuple(AgentTeam.from_dict(item) for item in fields["teams"]),
            goals=tuple(AgentGoal.from_dict(item) for item in fields["goals"]),
            schedules=tuple(
                AgentSchedule.from_dict(item) for item in fields["schedules"]
            ),
            mailboxes=tuple(
                AgentMailboxSnapshot.from_dict(item) for item in fields["mailboxes"]
            ),
            last_event_hash=fields["last_event_hash"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "AgentGraphSnapshot":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_AGENT_GRAPH_JSON_BYTES)
        )


__all__ = [
    "AGENT_GRAPH_JSON_CHUNK_BYTES",
    "AGENT_GRAPH_SCHEMA_VERSION",
    "CAPSULE_ISOLATION_LEVELS",
    "CAPSULE_KINDS",
    "CAPSULE_ORIGINS",
    "CAPSULE_STATES",
    "GOAL_STATES",
    "MAX_AGENT_GRAPH_CAPSULES",
    "MAX_AGENT_GRAPH_CHILD_DEPTH",
    "MAX_AGENT_GRAPH_JSON_BYTES",
    "MAX_AGENT_GRAPH_RETAINED_CAPSULES",
    "SCHEDULE_KINDS",
    "VISIBILITY_PERMISSIONS",
    "VISIBILITY_SCOPE_KINDS",
    "AgentCapsule",
    "AgentGoal",
    "AgentGraphSnapshot",
    "AgentSchedule",
    "AgentTeam",
    "AgentVisibilityGrant",
]
