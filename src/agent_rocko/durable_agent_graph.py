"""Event-backed durable capsule graph on the canonical harness event store."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from threading import RLock
import time
from typing import Any

from .agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    CAPSULE_STATES,
    GOAL_STATES,
    AgentCapsule,
    AgentGoal,
    AgentGraphSnapshot,
    AgentSchedule,
    AgentTeam,
    AgentVisibilityGrant,
    MAX_AGENT_GRAPH_CAPSULES,
    MAX_AGENT_GRAPH_RETAINED_CAPSULES,
)
from .contract_spine import SessionIdentity
from .global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseView
from .harness_event_store import (
    HarnessCommandConflictError,
    HarnessEvent,
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
    session_stream_id,
)
from .retained_agent_authority import (
    RETAINED_AGENT_APPLIED,
    create_agent_mailbox,
    enqueue_agent_message,
    release_terminal_messages,
    transition_agent_message,
)
from .agent_graph_archive import AgentGraphArchive
from .agent_graph_checkpoint import AgentGraphCheckpoint, GRAPH_CHECKPOINT_EVENT, GRAPH_CHECKPOINT_INTERVAL
from .harness_artifacts import ImmutableHarnessArtifactStore
from .harness_event_store import HarnessExecutionLeaseUnavailable
import hashlib
import json


AGENT_GRAPH_EVENT_PREFIX = "agent_graph."
SYSTEM_RESOURCE_BROKER_AGENT_ID = "system/resource-broker"
SCHEDULE_SENDER_PREFIX = "schedule:"
MAX_AGENT_GRAPH_STREAM_EVENTS = 1_000_000
AGENT_GRAPH_STREAM_WARN_RATIO = 0.80
AGENT_GRAPH_STREAM_CRITICAL_RATIO = 0.95
AGENT_GRAPH_EVENT_PAGE_SIZE = 5_000


def schedule_sender_agent_id(schedule_id: str) -> str:
    """Return a collision-free canonical mailbox sender identity for a durable schedule."""
    if not isinstance(schedule_id, str) or not schedule_id:
        raise ValueError("schedule_id must be a nonempty string")
    if len(schedule_id) <= 116:
        return f"{SCHEDULE_SENDER_PREFIX}id:{schedule_id}"
    digest = hashlib.sha256(schedule_id.encode("utf-8")).hexdigest()
    return f"{SCHEDULE_SENDER_PREFIX}h:{digest}"
AGENT_GRAPH_EVENT_TYPES = frozenset('agent_graph.' + name for name in (
    'capsule_created', 'capsule_transitioned', 'capsule_model_selected', 'visibility_granted', 'visibility_revoked',
    'team_created', 'team_updated', 'team_deleted', 'goal_created', 'goal_transitioned',
    'goal_updated', 'schedule_created', 'schedule_advanced', 'schedule_updated',
    'mailbox_message_enqueued', 'mailbox_message_transitioned', 'mailbox_terminal_released',
))

_CAPSULE_TRANSITIONS = {
    "active": frozenset(
        ("waiting", "paused", "passivated", "completed", "failed", "cancelled")
    ),
    "waiting": frozenset(
        ("active", "paused", "passivated", "completed", "failed", "cancelled")
    ),
    "paused": frozenset(("active", "passivated", "cancelled")),
    "passivated": frozenset(("active", "cancelled", "archived")),
    "completed": frozenset(("archived",)),
    "failed": frozenset(("archived",)),
    "cancelled": frozenset(("archived",)),
    "archived": frozenset(),
}
_GOAL_TRANSITIONS = {
    "planned": frozenset(("active", "cancelled")),
    "active": frozenset(("blocked", "completed", "cancelled")),
    "blocked": frozenset(("active", "cancelled")),
    "completed": frozenset(),
    "cancelled": frozenset(),
}


class DurableAgentGraphError(RuntimeError):
    """Base error for durable capsule-graph commands and projection."""


class DurableAgentGraphConflict(DurableAgentGraphError):
    """Raised for revision, identity, or authorization conflicts."""


def _check_capsule_capacity(state) -> None:
    """Wave 18: refuse one more capsule when the active (non-archived) capsules fill the capsule limit, or when the
    retained total (archived included) would pass the graph's structural bound."""
    active = sum(capsule.status != 'archived' for capsule in state.capsules)
    if active >= MAX_AGENT_GRAPH_CAPSULES:
        raise DurableAgentGraphConflict('Active capsule capacity is exhausted; retire (archive) idle capsules to free '
                                        'capsule capacity. Archived capsules remain searchable.')
    if len(state.capsules) >= MAX_AGENT_GRAPH_RETAINED_CAPSULES:
        raise DurableAgentGraphConflict('Retained capsule capacity is exhausted, archived capsules included. '
                                        'Back up and review storage.')


class DurableAgentGraphIntegrityError(DurableAgentGraphError):
    """Raised when canonical events cannot reconstruct a valid graph."""


@dataclass(frozen=True)
class DurableAgentGraphResult:
    snapshot: AgentGraphSnapshot
    events: tuple[HarnessEvent, ...]


def _replace_snapshot(
    snapshot: AgentGraphSnapshot,
    *,
    last_event_hash: str | None,
    capsules: Sequence[AgentCapsule] | None = None,
    grants: Sequence[AgentVisibilityGrant] | None = None,
    teams: Sequence[AgentTeam] | None = None,
    goals: Sequence[AgentGoal] | None = None,
    schedules: Sequence[AgentSchedule] | None = None,
    mailboxes: Sequence[Any] | None = None,
) -> AgentGraphSnapshot:
    return AgentGraphSnapshot(
        schema_version=AGENT_GRAPH_SCHEMA_VERSION,
        graph_id=snapshot.graph_id,
        revision=snapshot.revision + 1,
        capsules=tuple(snapshot.capsules if capsules is None else capsules),
        grants=tuple(snapshot.grants if grants is None else grants),
        teams=tuple(snapshot.teams if teams is None else teams),
        goals=tuple(snapshot.goals if goals is None else goals),
        schedules=tuple(snapshot.schedules if schedules is None else schedules),
        mailboxes=tuple(snapshot.mailboxes if mailboxes is None else mailboxes),
        last_event_hash=last_event_hash,
    )


GRAPH_REVISION_MISMATCH = "agent graph revision mismatch"
MODEL_SELECT_ATTEMPTS = 8


def _expected_revision(snapshot: AgentGraphSnapshot, payload: Mapping[str, Any]) -> None:
    value = payload.get("expected_graph_revision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DurableAgentGraphIntegrityError(
            "expected_graph_revision must be a nonnegative integer"
        )
    if value != snapshot.revision:
        raise DurableAgentGraphConflict(GRAPH_REVISION_MISMATCH)


def _index(values: Sequence[Any], field: str) -> dict[str, Any]:
    return {getattr(item, field): item for item in values}


def _capsule_depth(capsules: Mapping[str, AgentCapsule], capsule_id: str) -> int:
    depth = 0
    cursor = capsules[capsule_id]
    seen: set[str] = set()
    while cursor.parent_capsule_id is not None:
        if cursor.capsule_id in seen:
            raise DurableAgentGraphIntegrityError("capsule parent graph contains a cycle")
        seen.add(cursor.capsule_id)
        depth += 1
        cursor = capsules[cursor.parent_capsule_id]
    return depth


def _apply_event(
    snapshot: AgentGraphSnapshot,
    *,
    event_type: str,
    payload: Mapping[str, Any],
    event_hash: str | None,
) -> AgentGraphSnapshot:
    if payload.get("schema_version") != AGENT_GRAPH_SCHEMA_VERSION:
        raise DurableAgentGraphIntegrityError("agent graph event schema is unsupported")
    if payload.get("graph_id") != snapshot.graph_id:
        raise DurableAgentGraphIntegrityError("agent graph event graph_id mismatch")
    _expected_revision(snapshot, payload)
    capsules = _index(snapshot.capsules, "capsule_id")

    if event_type == "agent_graph.capsule_created":
        capsule = AgentCapsule.from_dict(payload.get("capsule"))
        if capsule.graph_id != snapshot.graph_id or capsule.revision != 0:
            raise DurableAgentGraphIntegrityError("new capsule identity is invalid")
        if capsule.capsule_id in capsules:
            raise DurableAgentGraphConflict("capsule_id already exists")
        if not capsules:
            if (
                capsule.parent_capsule_id is not None
                or capsule.capsule_kind != "master_orchestrator"
            ):
                raise DurableAgentGraphConflict(
                    "first capsule must be a parentless master_orchestrator"
                )
        else:
            if capsule.parent_capsule_id is None:
                raise DurableAgentGraphConflict("only one root capsule is allowed")
            parent = capsules.get(capsule.parent_capsule_id)
            if parent is None:
                raise DurableAgentGraphConflict("parent capsule is missing")
            if parent.status in ("completed", "failed", "cancelled", "archived"):
                raise DurableAgentGraphConflict("terminal parent cannot create a child")
            if not parent.can_create_children or parent.max_descendant_depth < 1:
                raise DurableAgentGraphConflict("parent cannot create children")
            if capsule.max_descendant_depth >= parent.max_descendant_depth:
                raise DurableAgentGraphConflict(
                    "child descendant authority must be narrower than parent"
                )
            if _capsule_depth(capsules, parent.capsule_id) + 1 > 32:
                raise DurableAgentGraphConflict("capsule depth exceeds its limit")
        mailbox = create_agent_mailbox(capsule.session, capsule.capsule_id)
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            capsules=(*snapshot.capsules, capsule),
            mailboxes=(*snapshot.mailboxes, mailbox),
        )

    if event_type == "agent_graph.capsule_model_selected":
        capsule = capsules.get(payload.get("capsule_id"))
        if (capsule is None or type(payload.get("expected_capsule_revision")) is not int
                or payload["expected_capsule_revision"] != capsule.revision):
            raise DurableAgentGraphConflict("capsule revision mismatch")
        if capsule.status not in {"active", "waiting", "paused", "passivated"}:
            raise DurableAgentGraphConflict("terminal capsule cannot select a model")
        observed = payload.get("observed_at_ns")
        if type(observed) is not int or observed < capsule.updated_at_ns:
            raise DurableAgentGraphConflict("observed_at_ns is invalid")
        if "model_route_ref" not in payload:
            raise DurableAgentGraphConflict("model route selection is missing")
        updated = replace(capsule, model_route_ref=payload["model_route_ref"],
                          revision=capsule.revision + 1, updated_at_ns=observed)
        return _replace_snapshot(snapshot, last_event_hash=event_hash,
            capsules=tuple(updated if c.capsule_id == capsule.capsule_id else c for c in snapshot.capsules))

    if event_type == "agent_graph.capsule_transitioned":
        capsule_id = payload.get("capsule_id")
        capsule = capsules.get(capsule_id)
        if capsule is None:
            raise DurableAgentGraphConflict("capsule is missing")
        if payload.get("expected_capsule_revision") != capsule.revision:
            raise DurableAgentGraphConflict("capsule revision mismatch")
        status = payload.get("status")
        if status not in CAPSULE_STATES:
            raise DurableAgentGraphConflict("capsule status is unsupported")
        checkpoint_id = payload.get("checkpoint_id", capsule.checkpoint_id)
        if status == capsule.status and checkpoint_id == capsule.checkpoint_id:
            raise DurableAgentGraphConflict("capsule transition is unchanged")
        if status != capsule.status and status not in _CAPSULE_TRANSITIONS[capsule.status]:
            raise DurableAgentGraphConflict("illegal capsule status transition")
        if status == "passivated":
            if not payload.get("confirmed_no_active_resource_leases"):
                raise DurableAgentGraphConflict(
                    "passivation requires confirmed resource release"
                )
            if checkpoint_id is None:
                raise DurableAgentGraphConflict("passivation requires a checkpoint")
        observed_at_ns = payload.get("observed_at_ns")
        if (
            isinstance(observed_at_ns, bool)
            or not isinstance(observed_at_ns, int)
            or observed_at_ns < capsule.updated_at_ns
        ):
            raise DurableAgentGraphConflict("observed_at_ns is invalid")
        updated = replace(
            capsule,
            status=status,
            revision=capsule.revision + 1,
            updated_at_ns=observed_at_ns,
            checkpoint_id=checkpoint_id,
        )
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            capsules=tuple(updated if item.capsule_id == capsule_id else item for item in snapshot.capsules),
        )

    if event_type == "agent_graph.visibility_granted":
        grant = AgentVisibilityGrant.from_dict(payload.get("grant"))
        grants = _index(snapshot.grants, "grant_id")
        if grant.graph_id != snapshot.graph_id or grant.revision != 0:
            raise DurableAgentGraphIntegrityError("new grant identity is invalid")
        if grant.grant_id in grants:
            raise DurableAgentGraphConflict("grant_id already exists")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            grants=(*snapshot.grants, grant),
        )

    if event_type == "agent_graph.visibility_revoked":
        grants = _index(snapshot.grants, "grant_id")
        grant_id = payload.get("grant_id")
        grant = grants.get(grant_id)
        if grant is None:
            raise DurableAgentGraphConflict("grant is missing")
        if payload.get("expected_grant_revision") != grant.revision:
            raise DurableAgentGraphConflict("grant revision mismatch")
        if not grant.active:
            raise DurableAgentGraphConflict("grant is already revoked")
        revoked_at_ns = payload.get("revoked_at_ns")
        if (
            isinstance(revoked_at_ns, bool)
            or not isinstance(revoked_at_ns, int)
            or revoked_at_ns < grant.created_at_ns
        ):
            raise DurableAgentGraphConflict("revoked_at_ns is invalid")
        updated = replace(
            grant,
            revoked_at_ns=revoked_at_ns,
            revision=grant.revision + 1,
        )
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            grants=tuple(updated if item.grant_id == grant_id else item for item in snapshot.grants),
        )

    if event_type == "agent_graph.visibility_granted_batch":
        raw_grants = payload.get("grants")
        raw_revocations = payload.get("revocations", ())
        if not isinstance(raw_grants, (list, tuple)) or not 1 <= len(raw_grants) <= 4:
            raise DurableAgentGraphConflict("visibility grant batch must contain 1-4 grants")
        if not isinstance(raw_revocations, (list, tuple)) or len(raw_revocations) > 4:
            raise DurableAgentGraphConflict("visibility revocation batch must contain at most 4 revocations")
        capsules = _index(snapshot.capsules, "capsule_id")
        grants_by_id = dict(_index(snapshot.grants, "grant_id"))
        updated_grants: dict[str, AgentVisibilityGrant] = {}
        for rev in raw_revocations:
            if not isinstance(rev, Mapping):
                raise DurableAgentGraphConflict("invalid batch revocation entry")
            gid = rev.get("grant_id")
            existing = grants_by_id.get(gid)
            if existing is None or not existing.active:
                raise DurableAgentGraphConflict("grant in batch revocation is missing or already revoked")
            if rev.get("expected_grant_revision") != existing.revision:
                raise DurableAgentGraphConflict("batch revocation grant revision mismatch")
            revoked_at_ns = rev.get("revoked_at_ns")
            if isinstance(revoked_at_ns, bool) or not isinstance(revoked_at_ns, int) or revoked_at_ns < existing.created_at_ns:
                raise DurableAgentGraphConflict("batch revoked_at_ns is invalid")
            revoked_obj = replace(existing, revoked_at_ns=revoked_at_ns, revision=existing.revision + 1)
            updated_grants[gid] = revoked_obj
            grants_by_id[gid] = revoked_obj
        new_grants: list[AgentVisibilityGrant] = []
        for raw in raw_grants:
            grant = AgentVisibilityGrant.from_dict(raw)
            if grant.graph_id != snapshot.graph_id or grant.revision != 0:
                raise DurableAgentGraphIntegrityError("new grant identity is invalid")
            if grant.subject_capsule_id not in capsules:
                raise DurableAgentGraphConflict("subject capsule does not exist")
            if grant.grantee_kind == "capsule" and grant.grantee_id not in capsules:
                raise DurableAgentGraphConflict("grantee capsule does not exist")
            if grant.grant_id in grants_by_id:
                raise DurableAgentGraphConflict("grant_id already exists")
            grants_by_id[grant.grant_id] = grant
            new_grants.append(grant)
        next_grants = tuple(updated_grants.get(item.grant_id, item) for item in snapshot.grants) + tuple(new_grants)
        return _replace_snapshot(snapshot, last_event_hash=event_hash, grants=next_grants)

    if event_type == "agent_graph.visibility_revoked_batch":
        raw_revocations = payload.get("revocations")
        if not isinstance(raw_revocations, (list, tuple)) or not 1 <= len(raw_revocations) <= 4:
            raise DurableAgentGraphConflict("visibility revocation batch must contain 1-4 revocations")
        grants_by_id = _index(snapshot.grants, "grant_id")
        updated_grants: dict[str, AgentVisibilityGrant] = {}
        for rev in raw_revocations:
            if not isinstance(rev, Mapping):
                raise DurableAgentGraphConflict("invalid batch revocation entry")
            gid = rev.get("grant_id")
            if gid in updated_grants:
                raise DurableAgentGraphConflict("duplicate grant_id in revocation batch")
            existing = grants_by_id.get(gid)
            if existing is None or not existing.active:
                raise DurableAgentGraphConflict("grant in batch revocation is missing or already revoked")
            if rev.get("expected_grant_revision") != existing.revision:
                raise DurableAgentGraphConflict("batch revocation grant revision mismatch")
            revoked_at_ns = rev.get("revoked_at_ns")
            if isinstance(revoked_at_ns, bool) or not isinstance(revoked_at_ns, int) or revoked_at_ns < existing.created_at_ns:
                raise DurableAgentGraphConflict("batch revoked_at_ns is invalid")
            updated_grants[gid] = replace(existing, revoked_at_ns=revoked_at_ns, revision=existing.revision + 1)
        next_grants = tuple(updated_grants.get(item.grant_id, item) for item in snapshot.grants)
        return _replace_snapshot(snapshot, last_event_hash=event_hash, grants=next_grants)

    if event_type == "agent_graph.team_created":
        team = AgentTeam.from_dict(payload.get("team"))
        if team.team_id in _index(snapshot.teams, "team_id"):
            raise DurableAgentGraphConflict("team_id already exists")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            teams=(*snapshot.teams, team),
        )

    if event_type == "agent_graph.team_updated":
        teams = _index(snapshot.teams, "team_id")
        updated = AgentTeam.from_dict(payload.get("team"))
        existing = teams.get(updated.team_id)
        if existing is None:
            raise DurableAgentGraphConflict("team is missing")
        if payload.get("expected_team_revision") != existing.revision:
            raise DurableAgentGraphConflict("team revision mismatch")
        if (
            updated.graph_id != snapshot.graph_id
            or updated.revision != existing.revision + 1
        ):
            raise DurableAgentGraphConflict("updated team identity is invalid")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            teams=tuple(
                updated if item.team_id == updated.team_id else item
                for item in snapshot.teams
            ),
        )

    if event_type == "agent_graph.team_deleted":
        teams = _index(snapshot.teams, "team_id")
        team_id = payload.get("team_id")
        existing = teams.get(team_id)
        if existing is None:
            raise DurableAgentGraphConflict("team is missing")
        if payload.get("expected_team_revision") != existing.revision:
            raise DurableAgentGraphConflict("team revision mismatch")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            teams=tuple(item for item in snapshot.teams if item.team_id != team_id),
        )

    if event_type == "agent_graph.goal_created":
        goal = AgentGoal.from_dict(payload.get("goal"))
        goals = _index(snapshot.goals, "goal_id")
        if goal.goal_id in goals:
            raise DurableAgentGraphConflict("goal_id already exists")
        if goal.parent_goal_id is not None:
            parent = goals.get(goal.parent_goal_id)
            if parent is None:
                raise DurableAgentGraphConflict("parent goal is missing")
            if parent.owner_capsule_id != goal.owner_capsule_id:
                raise DurableAgentGraphConflict("goal lineage cannot change owner")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            goals=(*snapshot.goals, goal),
        )

    if event_type == "agent_graph.goal_transitioned":
        goals = _index(snapshot.goals, "goal_id")
        goal_id = payload.get("goal_id")
        goal = goals.get(goal_id)
        if goal is None:
            raise DurableAgentGraphConflict("goal is missing")
        if payload.get("expected_goal_revision") != goal.revision:
            raise DurableAgentGraphConflict("goal revision mismatch")
        state = payload.get("state")
        if state not in GOAL_STATES or state not in _GOAL_TRANSITIONS[goal.state]:
            raise DurableAgentGraphConflict("illegal goal state transition")
        updated = replace(goal, state=state, revision=goal.revision + 1)
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            goals=tuple(updated if item.goal_id == goal_id else item for item in snapshot.goals),
        )

    if event_type == "agent_graph.goal_updated":
        goals = _index(snapshot.goals, "goal_id")
        updated = AgentGoal.from_dict(payload.get("goal"))
        existing = goals.get(updated.goal_id)
        if existing is None:
            raise DurableAgentGraphConflict("goal is missing")
        if payload.get("expected_goal_revision") != existing.revision:
            raise DurableAgentGraphConflict("goal revision mismatch")
        if (
            updated.graph_id != snapshot.graph_id
            or updated.revision != existing.revision + 1
            or updated.owner_capsule_id != existing.owner_capsule_id
            or updated.parent_goal_id != existing.parent_goal_id
            or updated.created_at_ns != existing.created_at_ns
            or updated.state != existing.state
        ):
            raise DurableAgentGraphConflict("updated goal changes immutable state")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            goals=tuple(
                updated if item.goal_id == updated.goal_id else item
                for item in snapshot.goals
            ),
        )

    if event_type == "agent_graph.schedule_created":
        schedule = AgentSchedule.from_dict(payload.get("schedule"))
        if schedule.schedule_id in _index(snapshot.schedules, "schedule_id"):
            raise DurableAgentGraphConflict("schedule_id already exists")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            schedules=(*snapshot.schedules, schedule),
        )

    if event_type == "agent_graph.schedule_advanced":
        schedules = _index(snapshot.schedules, "schedule_id")
        schedule_id = payload.get("schedule_id")
        schedule = schedules.get(schedule_id)
        if schedule is None:
            raise DurableAgentGraphConflict("schedule is missing")
        if payload.get("expected_schedule_revision") != schedule.revision:
            raise DurableAgentGraphConflict("schedule revision mismatch")
        observed_at_ns = payload.get("observed_at_ns")
        if (
            isinstance(observed_at_ns, bool)
            or not isinstance(observed_at_ns, int)
            or observed_at_ns < schedule.next_due_at_ns
        ):
            raise DurableAgentGraphConflict("schedule is not due")
        if not schedule.enabled:
            raise DurableAgentGraphConflict("schedule is disabled")
        if schedule.schedule_kind == "once":
            updated = replace(
                schedule,
                enabled=False,
                revision=schedule.revision + 1,
            )
        else:
            if schedule.interval_ns is None:
                raise DurableAgentGraphIntegrityError("interval schedule is malformed")
            missed = (observed_at_ns - schedule.next_due_at_ns) // schedule.interval_ns
            updated = replace(
                schedule,
                next_due_at_ns=schedule.next_due_at_ns + (missed + 1) * schedule.interval_ns,
                revision=schedule.revision + 1,
            )
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            schedules=tuple(
                updated if item.schedule_id == schedule_id else item
                for item in snapshot.schedules
            ),
        )

    if event_type == "agent_graph.schedule_updated":
        schedules = _index(snapshot.schedules, "schedule_id")
        updated = AgentSchedule.from_dict(payload.get("schedule"))
        existing = schedules.get(updated.schedule_id)
        if existing is None:
            raise DurableAgentGraphConflict("schedule is missing")
        if payload.get("expected_schedule_revision") != existing.revision:
            raise DurableAgentGraphConflict("schedule revision mismatch")
        if (
            updated.graph_id != snapshot.graph_id
            or updated.revision != existing.revision + 1
            or updated.owner_capsule_id != existing.owner_capsule_id
            or updated.goal_id != existing.goal_id
        ):
            raise DurableAgentGraphConflict("updated schedule changes immutable identity")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            schedules=tuple(
                updated if item.schedule_id == updated.schedule_id else item
                for item in snapshot.schedules
            ),
        )

    if event_type == "agent_graph.mailbox_message_enqueued":
        mailboxes = _index(snapshot.mailboxes, "owner_agent_id")
        recipient = payload.get("recipient_agent_id")
        mailbox = mailboxes.get(recipient)
        if mailbox is None:
            raise DurableAgentGraphConflict("recipient mailbox is missing")
        sender = payload.get("sender_agent_id")
        is_schedule_sender = (
            isinstance(sender, str)
            and sender.startswith((f"{SCHEDULE_SENDER_PREFIX}id:", f"{SCHEDULE_SENDER_PREFIX}h:"))
            and sender not in capsules
        )
        if is_schedule_sender:
            if payload.get("message_type") != "assignment":
                raise DurableAgentGraphConflict(
                    "schedule sender may send only assignment messages"
                )
            body = payload.get("payload")
            schedule_id = body.get("schedule_id") if isinstance(body, Mapping) else None
            dispatch_id = body.get("dispatch_id") if isinstance(body, Mapping) else None
            goal_id = body.get("goal_id") if isinstance(body, Mapping) else None
            if (
                not isinstance(schedule_id, str)
                or not schedule_id
                or not isinstance(dispatch_id, str)
                or not dispatch_id
                or sender != schedule_sender_agent_id(schedule_id)
            ):
                raise DurableAgentGraphConflict("sender lacks schedule message authority")
            expected_msg_id = (
                "schedule-" + hashlib.sha256(dispatch_id.encode("utf-8")).hexdigest()[:40]
            )
            if payload.get("message_id") != expected_msg_id:
                raise DurableAgentGraphConflict("schedule message identity mismatch")
            schedule = next(
                (item for item in snapshot.schedules if item.schedule_id == schedule_id),
                None,
            )
            if (
                schedule is None
                or schedule.owner_capsule_id != recipient
                or (goal_id is not None and goal_id != schedule.goal_id)
            ):
                raise DurableAgentGraphConflict("sender lacks schedule message authority")
        elif sender != SYSTEM_RESOURCE_BROKER_AGENT_ID and sender != "user":
            if sender not in capsules:
                raise DurableAgentGraphConflict("sender capsule is missing")
            if not _allows(
                snapshot,
                subject_capsule_id=recipient,
                grantee_kind="capsule",
                grantee_id=sender,
                permission="send_messages",
                scope_kind="capsule",
                scope_id=recipient,
                observed_at_ns=payload.get("created_at_ns"),
            ):
                raise DurableAgentGraphConflict("sender lacks message authority")
        if sender == SYSTEM_RESOURCE_BROKER_AGENT_ID:
            if payload.get("message_type") != "control":
                raise DurableAgentGraphConflict(
                    "resource broker may send only control messages"
                )
            body = payload.get("payload")
            if not isinstance(body, Mapping) or body.get("action") != "cancel_lease":
                raise DurableAgentGraphConflict(
                    "resource broker control payload is unsupported"
                )
        update = enqueue_agent_message(
            mailbox,
            expected_revision=payload.get("expected_mailbox_revision"),
            message_id=payload.get("message_id"),
            sender_agent_id=sender,
            recipient_agent_id=recipient,
            message_type=payload.get("message_type"),
            visibility=payload.get("visibility"),
            created_at_ms=payload.get("created_at_ms"),
            deadline_at_ms=payload.get("deadline_at_ms"),
            payload=payload.get("payload"),
            artifact_refs=tuple(payload.get("artifact_refs", ())),
        )
        if update.status != RETAINED_AGENT_APPLIED:
            raise DurableAgentGraphConflict(f"mailbox enqueue rejected: {update.reason}")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            mailboxes=tuple(
                update.snapshot if item.owner_agent_id == recipient else item
                for item in snapshot.mailboxes
            ),
        )

    if event_type == "agent_graph.mailbox_message_transitioned":
        mailboxes = _index(snapshot.mailboxes, "owner_agent_id")
        owner = payload.get("owner_agent_id")
        mailbox = mailboxes.get(owner)
        if mailbox is None:
            raise DurableAgentGraphConflict("mailbox is missing")
        expected_msg_seq = payload.get("expected_message_sequence")
        if expected_msg_seq is not None:
            if isinstance(expected_msg_seq, bool) or not isinstance(expected_msg_seq, int) or expected_msg_seq < 1:
                raise DurableAgentGraphConflict("mailbox transition rejected: invalid_message_sequence")
            target_msg = next(
                (item for item in mailbox.messages if item.message_id == payload.get("message_id")),
                None,
            )
            if target_msg is None or int(target_msg.sequence) != expected_msg_seq:
                raise DurableAgentGraphConflict("mailbox transition rejected: message_sequence_mismatch")
        update = transition_agent_message(
            mailbox,
            payload.get("message_id"),
            payload.get("state"),
            expected_revision=payload.get("expected_mailbox_revision"),
            observed_at_ms=payload.get("observed_at_ms"),
        )
        if update.status != RETAINED_AGENT_APPLIED:
            raise DurableAgentGraphConflict(
                f"mailbox transition rejected: {update.reason}"
            )
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            mailboxes=tuple(
                update.snapshot if item.owner_agent_id == owner else item
                for item in snapshot.mailboxes
            ),
        )

    if event_type == "agent_graph.mailbox_terminal_released":
        mailboxes = _index(snapshot.mailboxes, "owner_agent_id")
        owner = payload.get("owner_agent_id")
        mailbox = mailboxes.get(owner)
        if mailbox is None:
            raise DurableAgentGraphConflict("mailbox is missing")
        update = release_terminal_messages(
            mailbox,
            expected_revision=payload.get("expected_mailbox_revision"),
            through_sequence=payload.get("through_sequence"),
        )
        if update.status != RETAINED_AGENT_APPLIED:
            raise DurableAgentGraphConflict(f"mailbox release rejected: {update.reason}")
        return _replace_snapshot(
            snapshot,
            last_event_hash=event_hash,
            mailboxes=tuple(
                update.snapshot if item.owner_agent_id == owner else item
                for item in snapshot.mailboxes
            ),
        )

    raise DurableAgentGraphIntegrityError(f"unsupported agent graph event: {event_type}")


def _allows(
    snapshot: AgentGraphSnapshot,
    *,
    subject_capsule_id: str,
    grantee_kind: str,
    grantee_id: str,
    permission: str,
    scope_kind: str,
    scope_id: str,
    observed_at_ns: int,
) -> bool:
    if grantee_kind == "user":
        return True
    if (
        isinstance(observed_at_ns, bool)
        or not isinstance(observed_at_ns, int)
        or observed_at_ns < 1
    ):
        return False
    return any(
        grant.subject_capsule_id == subject_capsule_id
        and grant.grantee_kind == grantee_kind
        and grant.grantee_id == grantee_id
        and grant.scope_kind == scope_kind
        and grant.scope_id == scope_id
        and grant.allows(permission, observed_at_ns=observed_at_ns)
        for grant in snapshot.grants
    )


class DurableAgentGraphAuthority:
    """Mutate and reconstruct one capsule graph through canonical events."""

    def __init__(
        self,
        event_store: HarnessEventStore,
        *,
        session: SessionIdentity,
        graph_id: str,
        resource_broker: GlobalResourceBroker | None = None,
        artifact_store: ImmutableHarnessArtifactStore | None = None,
    ) -> None:
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        AgentGraphSnapshot.empty(graph_id)
        if resource_broker is not None and not isinstance(
            resource_broker, GlobalResourceBroker
        ):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        self.event_store = event_store
        self.session = session
        self.graph_id = graph_id
        self.resource_broker = resource_broker
        self.stream_id = session_stream_id(session)
        self._snapshot_lock = RLock()
        self._snapshot_cache_initialized = False
        self._cached_snapshot = AgentGraphSnapshot.empty(self.graph_id)
        self._cached_stream_sequence = 0
        self._cached_stream_head_hash: str | None = None
        self._checkpoint_archive = AgentGraphArchive(artifact_store) if artifact_store is not None else None
        self._checkpoint_revision = 0
        self._checkpoint_state = 'missing' if artifact_store is not None else 'disabled'
        self._checkpoint_restored = False
        self._restore_verified_events = 0
        self._restore_replayed_events = 0
        # OW34: disjoint verified-checkpoint key bound cryptographically to one
        # exact verified AgentGraphCheckpoint (never shared with context_history_window).
        self._verified_checkpoint_key = (
            "agent-graph-ckpt/"
            + hashlib.sha256(f"{self.stream_id}\0{self.graph_id}".encode("utf-8")).hexdigest()[:48]
        )
        self._verified_from_seq1_revision: Any = None
        self._verified_checkpoint: tuple[int, str, Any] | None = None
        self._saved_verified_checkpoint: tuple[int, str, Any] | None = None
        self._capacity_warning_level: str = "ok"

    def stream_capacity_status(self) -> dict[str, Any]:
        """Wave 22: report live agent-graph stream utilization and checkpoint health before the 1M ceiling."""
        with self._snapshot_lock:
            self.snapshot()
            seq = int(self._cached_stream_sequence)
            ckpt_rev = int(self._checkpoint_revision)
            ckpt_state = str(self._checkpoint_state)
        ratio = seq / float(MAX_AGENT_GRAPH_STREAM_EVENTS) if MAX_AGENT_GRAPH_STREAM_EVENTS > 0 else 1.0
        if seq >= MAX_AGENT_GRAPH_STREAM_EVENTS:
            level = "exhausted"
        elif ratio >= AGENT_GRAPH_STREAM_CRITICAL_RATIO:
            level = "critical"
        elif ratio >= AGENT_GRAPH_STREAM_WARN_RATIO:
            level = "warning"
        else:
            level = "ok"
        return {
            "schema_version": 1,
            "sequence": seq,
            "max_events": MAX_AGENT_GRAPH_STREAM_EVENTS,
            "remaining_events": max(0, MAX_AGENT_GRAPH_STREAM_EVENTS - seq),
            "utilization_ratio": round(ratio, 6),
            "warning_level": level,
            "checkpoint_revision": ckpt_rev,
            "checkpoint_state": ckpt_state,
        }

    def _checkpoint_binding_hash(
        self,
        *,
        checkpoint_event_sequence: int,
        checkpoint_event_hash: str,
        source_sequence: int,
        source_head_hash: str,
        snapshot_revision: int,
        snapshot_last_event_hash: str | None,
    ) -> str:
        material = json.dumps(
            {
                "stream_id": self.stream_id,
                "graph_id": self.graph_id,
                "checkpoint_event_sequence": checkpoint_event_sequence,
                "checkpoint_event_hash": checkpoint_event_hash,
                "source_sequence": source_sequence,
                "source_head_hash": source_head_hash,
                "snapshot_revision": snapshot_revision,
                "snapshot_last_event_hash": snapshot_last_event_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(material).hexdigest()

    def save_verified_prefix(self) -> bool:
        """OW34: persist the cryptographically bound verified checkpoint proof for long streams."""
        with self._snapshot_lock:
            verified = self._verified_checkpoint
            already_saved = self._saved_verified_checkpoint
        if verified is None or verified == already_saved:
            return False
        checkpoint_seq, binding_hash, revision = verified
        if checkpoint_seq < 64:
            return False
        current_revision = self.event_store.context_history_revision()
        if current_revision is None or current_revision != revision:
            return False
        if not self.event_store.save_verified_prefix(
            self._verified_checkpoint_key, checkpoint_seq, binding_hash, revision
        ):
            return False
        with self._snapshot_lock:
            self._saved_verified_checkpoint = verified
        return True

    def checkpoint_status(self) -> dict[str, Any]:
        return dict(state=self._checkpoint_state, revision=self._checkpoint_revision,
                    restored=self._checkpoint_restored, verified_events=self._restore_verified_events,
                    replayed_events=self._restore_replayed_events)

    def retention_status(self) -> dict[str, Any]:
        with self._snapshot_lock:
            state = self.snapshot()
            events = self._cached_stream_sequence
            archived = sum(c.status == 'archived' for c in state.capsules)
            active = len(state.capsules) - archived
            # Wave 18: only active capsules use the capsule limit; archived ones are bounded by the retained total.
            fraction = max(events / MAX_AGENT_GRAPH_STREAM_EVENTS, active / MAX_AGENT_GRAPH_CAPSULES,
                           len(state.capsules) / MAX_AGENT_GRAPH_RETAINED_CAPSULES)
            return dict(events=events, max_events=MAX_AGENT_GRAPH_STREAM_EVENTS,
                        capsules=len(state.capsules), max_capsules=MAX_AGENT_GRAPH_CAPSULES,
                        active_capsules=active, archived_capsules=archived,
                        max_retained_capsules=MAX_AGENT_GRAPH_RETAINED_CAPSULES,
                        pressure='exhausted' if fraction >= 1 else 'warning' if fraction >= .8 else 'normal',
                        automatic_deletion=False, archived_capsules_count_toward_limit=False,
                        full_history_verification=True)

    def checkpoint_if_due(self) -> dict[str, Any]:
        """Best-effort derived checkpoint after 128 revisions; never trim events."""
        if self._checkpoint_archive is None:
            return self.checkpoint_status()
        if (self._snapshot_cache_initialized
                and self._cached_snapshot.revision - self._checkpoint_revision < GRAPH_CHECKPOINT_INTERVAL):
            return self.checkpoint_status()
        capacity = self._checkpoint_archive.artifacts.capacity
        if capacity is not None and capacity.verification_pending:
            # Source277: this optional save never waits on the evidence ledger's check after a start.
            self._checkpoint_state = 'busy'
            return self.checkpoint_status()
        try:
            # Same lock order as mutations. Another writer defers this optional save.
            with self.event_store.acquire_execution_lease(self.stream_id):
                with self._snapshot_lock:
                    state = self.snapshot()
                    if self._cached_stream_sequence >= MAX_AGENT_GRAPH_STREAM_EVENTS:
                        self._checkpoint_state = 'capacity_exhausted'
                        return self.checkpoint_status()
                    if state.revision - self._checkpoint_revision < GRAPH_CHECKPOINT_INTERVAL:
                        return self.checkpoint_status()
                    source_sequence = self._cached_stream_sequence
                    source_head_hash = self._cached_stream_head_hash
                reference = self._checkpoint_archive.save(state)
                payload = dict(schema_version=1, graph_id=self.graph_id, revision=state.revision,
                    source_sequence=source_sequence,
                    source_head_hash=source_head_hash, archive=reference.as_dict())
                identity = 'graph-checkpoint-' + hashlib.sha256(json.dumps(
                    payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                committed_events = self.event_store.append_command(command_id=identity, command=payload,
                    stream_id=self.stream_id, stream_kind='session', session=self.session,
                    operation_id=None, correlation_id=identity,
                    events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, payload),))
                # Advance snapshot and publish checkpoint revision/state atomically under _snapshot_lock.
                with self._snapshot_lock:
                    self.snapshot()
                    self._checkpoint_revision = state.revision
                    self._checkpoint_state = 'captured'
                    cur_rev = self.event_store.context_history_revision()
                    if (
                        committed_events
                        and source_head_hash is not None
                        and cur_rev is not None
                        and self._verified_from_seq1_revision == cur_rev
                    ):
                        ckpt_ev = committed_events[0]
                        binding_hash = self._checkpoint_binding_hash(
                            checkpoint_event_sequence=ckpt_ev.sequence,
                            checkpoint_event_hash=ckpt_ev.event_hash,
                            source_sequence=source_sequence,
                            source_head_hash=source_head_hash,
                            snapshot_revision=state.revision,
                            snapshot_last_event_hash=state.last_event_hash,
                        )
                        self._verified_checkpoint = (ckpt_ev.sequence, binding_hash, cur_rev)
                self.save_verified_prefix()
        except HarnessExecutionLeaseUnavailable:
            self._checkpoint_state = 'busy'
        except (OSError, ValueError):
            # An optional snapshot failure cannot undo an already committed command.
            # Journal integrity failures deliberately propagate instead.
            self._checkpoint_state = 'write_failed'
        return self.checkpoint_status()

    def snapshot(self) -> AgentGraphSnapshot:
        # The shared session stream may contain events owned by other
        # authorities.  Track its complete verified chain while applying only
        # events for this exact agent graph.  Each authority replays once;
        # subsequent reads begin at the last verified durable head.
        with self._snapshot_lock:
            state = (
                self._cached_snapshot
                if self._snapshot_cache_initialized
                else AgentGraphSnapshot.empty(self.graph_id)
            )
            cursor = (
                self._cached_stream_sequence
                if self._snapshot_cache_initialized
                else 0
            )
            previous_hash = (
                self._cached_stream_head_hash
                if self._snapshot_cache_initialized
                else None
            )
            try:
                cold = not self._snapshot_cache_initialized
                revision = self.event_store.context_history_revision()
                # Wave 11: the checkpoint lookup, its anchors and the replay share one read_snapshot() (one SQLite
                # connection, not one per page). It ends before the live history-revision checks below, so an
                # UPDATE or DELETE committed meanwhile by another connection is never hidden by the snapshot.
                read_snapshot = getattr(self.event_store, "read_snapshot", None)
                with read_snapshot() if callable(read_snapshot) else nullcontext():
                    checkpoint = None
                    if cold and self._checkpoint_archive is not None:
                        records = self.event_store.read_stream_events_by_type(
                            self.stream_id, GRAPH_CHECKPOINT_EVENT, newest=True, limit=1)
                        if records:
                            try:
                                checkpoint = AgentGraphCheckpoint.read(records[0], self._checkpoint_archive, self.graph_id)
                                self._checkpoint_revision = checkpoint.snapshot.revision
                                self._checkpoint_state = 'available'
                            except (OSError, ValueError):
                                self._checkpoint_state = 'unavailable'
                    prefix_revision, prefix_graph_hash = 0, None
                    checkpoint_anchor_seen = checkpoint is None
                    checkpoint_event_seen = checkpoint is None
                    verified_count = replayed_count = 0
                    used_verified_checkpoint = False
                    checkpoint_binding_hash = None
                    warm_checkpoint_rev: int | None = None
                    if (
                        cold
                        and checkpoint is not None
                        and checkpoint.source_sequence >= 64
                        and revision is not None
                    ):
                        # OW34: require a disjoint, cryptographically bound checkpoint
                        # proof recorded at this exact history_revision, plus live anchor
                        # reads for both checkpoint.event and checkpoint.source_head_hash.
                        checkpoint_binding_hash = self._checkpoint_binding_hash(
                            checkpoint_event_sequence=checkpoint.event.sequence,
                            checkpoint_event_hash=checkpoint.event.event_hash,
                            source_sequence=checkpoint.source_sequence,
                            source_head_hash=checkpoint.source_head_hash,
                            snapshot_revision=checkpoint.snapshot.revision,
                            snapshot_last_event_hash=checkpoint.snapshot.last_event_hash,
                        )
                        durable = self.event_store.verified_prefix(
                            self._verified_checkpoint_key, revision
                        )
                        if durable == (checkpoint.event.sequence, checkpoint_binding_hash):
                            try:
                                ckpt_anchor = self.event_store.read_event_by_hash(
                                    self.stream_id, checkpoint.event.event_hash
                                )
                                source_anchor = self.event_store.read_event_by_hash(
                                    self.stream_id, checkpoint.source_head_hash
                                )
                            except (HarnessEventStoreIntegrityError, ValueError):
                                ckpt_anchor = None
                                source_anchor = None
                            if (
                                ckpt_anchor is not None
                                and ckpt_anchor.sequence == checkpoint.event.sequence
                                and source_anchor is not None
                                and source_anchor.sequence == checkpoint.source_sequence
                                and self.event_store.context_history_revision() == revision
                            ):
                                cursor = checkpoint.source_sequence
                                previous_hash = checkpoint.source_head_hash
                                state = checkpoint.snapshot
                                checkpoint_anchor_seen = True
                                used_verified_checkpoint = True
                                self._saved_verified_checkpoint = (
                                    checkpoint.event.sequence,
                                    checkpoint_binding_hash,
                                    revision,
                                )
                    while True:
                        page = self.event_store.read_stream_page(
                            self.stream_id,
                            after_sequence=cursor,
                            limit=AGENT_GRAPH_EVENT_PAGE_SIZE,
                        )
                        if page.stream_sequence > MAX_AGENT_GRAPH_STREAM_EVENTS:
                            raise DurableAgentGraphIntegrityError(
                                "agent graph stream exceeds its reconstruction limit"
                            )
                        for event in page.events:
                            if event.previous_event_hash != previous_hash:
                                raise DurableAgentGraphIntegrityError(
                                    "agent graph cache anchor does not match event chain"
                                )
                            previous_hash = event.event_hash
                            verified_count += 1
                            if checkpoint is not None and event.sequence <= checkpoint.source_sequence:
                                if (event.event_type.startswith(AGENT_GRAPH_EVENT_PREFIX)
                                        and event.payload.get('graph_id') == self.graph_id):
                                    if (event.event_type not in AGENT_GRAPH_EVENT_TYPES
                                            or event.payload.get('schema_version') != AGENT_GRAPH_SCHEMA_VERSION
                                            or type(event.payload.get('expected_graph_revision')) is not int
                                            or event.payload.get('expected_graph_revision') != prefix_revision):
                                        raise DurableAgentGraphIntegrityError('checkpoint prefix graph revision is invalid')
                                    prefix_revision += 1
                                    prefix_graph_hash = event.event_hash
                                if event.sequence == checkpoint.source_sequence:
                                    if (event.event_hash != checkpoint.source_head_hash
                                            or prefix_revision != checkpoint.snapshot.revision
                                            or prefix_graph_hash != checkpoint.snapshot.last_event_hash):
                                        raise DurableAgentGraphIntegrityError('checkpoint source does not match verified journal')
                                    state = checkpoint.snapshot
                                    checkpoint_anchor_seen = True
                                continue
                            if checkpoint is not None and event.sequence == checkpoint.event.sequence:
                                if event.event_hash != checkpoint.event.event_hash:
                                    raise DurableAgentGraphIntegrityError('checkpoint event changed during restoration')
                                checkpoint_event_seen = True
                            if (
                                not cold
                                and self._checkpoint_archive is not None
                                and event.event_type == GRAPH_CHECKPOINT_EVENT
                                and event.payload.get("graph_id") == self.graph_id
                            ):
                                try:
                                    warm_ckpt = AgentGraphCheckpoint.read(
                                        event, self._checkpoint_archive, self.graph_id
                                    )
                                except Exception:
                                    warm_ckpt = None
                                if (
                                    warm_ckpt is not None
                                    and warm_ckpt.source_sequence == event.sequence - 1
                                    and warm_ckpt.source_head_hash == event.previous_event_hash
                                    and warm_ckpt.snapshot == state
                                    and (warm_checkpoint_rev is None or warm_ckpt.snapshot.revision > warm_checkpoint_rev)
                                ):
                                    warm_checkpoint_rev = warm_ckpt.snapshot.revision
                            if not event.event_type.startswith(AGENT_GRAPH_EVENT_PREFIX):
                                continue
                            if event.payload.get("graph_id") != self.graph_id:
                                continue
                            try:
                                state = _apply_event(
                                    state,
                                    event_type=event.event_type,
                                    payload=event.payload,
                                    event_hash=event.event_hash,
                                )
                                replayed_count += 1
                            except DurableAgentGraphError:
                                raise
                            except Exception as exc:
                                raise DurableAgentGraphIntegrityError(
                                    f"agent graph event {event.event_id} is invalid"
                                ) from exc
                        if not page.has_more:
                            if not checkpoint_anchor_seen or not checkpoint_event_seen:
                                raise DurableAgentGraphIntegrityError(
                                    'checkpoint anchor is missing from verified journal')
                            if previous_hash != page.stream_head_hash:
                                raise DurableAgentGraphIntegrityError(
                                    "agent graph cache does not match stream head"
                                )
                            break
                        if page.next_sequence <= cursor:
                            raise DurableAgentGraphIntegrityError(
                                "agent graph event paging made no progress"
                            )
                        cursor = page.next_sequence
                if used_verified_checkpoint and self.event_store.context_history_revision() != revision:
                    raise DurableAgentGraphIntegrityError(
                        "agent graph history changed during restoration"
                    )
                self._cached_snapshot = state
                self._cached_stream_sequence = page.next_sequence
                self._cached_stream_head_hash = page.stream_head_hash
                self._snapshot_cache_initialized = True
                if warm_checkpoint_rev is not None and warm_checkpoint_rev >= self._checkpoint_revision:
                    self._checkpoint_revision = warm_checkpoint_rev
                    self._checkpoint_state = "captured"
                after_revision = self.event_store.context_history_revision()
                if cold and revision is not None and after_revision == revision:
                    self._verified_from_seq1_revision = revision
                    if checkpoint is not None and checkpoint.source_sequence >= 64:
                        binding_hash = checkpoint_binding_hash or self._checkpoint_binding_hash(
                            checkpoint_event_sequence=checkpoint.event.sequence,
                            checkpoint_event_hash=checkpoint.event.event_hash,
                            source_sequence=checkpoint.source_sequence,
                            source_head_hash=checkpoint.source_head_hash,
                            snapshot_revision=checkpoint.snapshot.revision,
                            snapshot_last_event_hash=checkpoint.snapshot.last_event_hash,
                        )
                        self._verified_checkpoint = (
                            checkpoint.event.sequence,
                            binding_hash,
                            revision,
                        )
                elif after_revision != self._verified_from_seq1_revision:
                    self._verified_from_seq1_revision = None
                    self._verified_checkpoint = None
                if cold:
                    self._restore_verified_events = verified_count
                    self._restore_replayed_events = replayed_count
                    self._checkpoint_restored = checkpoint is not None
                return state
            except (HarnessEventStoreIntegrityError, ValueError) as exc:
                raise DurableAgentGraphIntegrityError(str(exc)) from exc

    def allows(
        self,
        *,
        subject_capsule_id: str,
        grantee_kind: str,
        grantee_id: str,
        permission: str,
        scope_kind: str,
        scope_id: str,
        observed_at_ns: int,
    ) -> bool:
        return _allows(
            self.snapshot(),
            subject_capsule_id=subject_capsule_id,
            grantee_kind=grantee_kind,
            grantee_id=grantee_id,
            permission=permission,
            scope_kind=scope_kind,
            scope_id=scope_id,
            observed_at_ns=observed_at_ns,
        )

    @staticmethod
    def _reject_reserved_command_id(command_id: str) -> None:
        if isinstance(command_id, str) and command_id.startswith("host.standing."):
            raise DurableAgentGraphConflict("command_id uses a reserved host prefix")

    def _commit(
        self,
        *,
        command_id: str,
        event_type: str,
        payload: Mapping[str, Any],
        _before_publish: Callable[[bool], None] | None = None,
        _check_state: Callable[[AgentGraphSnapshot], None] | None = None,
    ) -> DurableAgentGraphResult:
        self._reject_reserved_command_id(command_id)
        full_payload = {
            "schema_version": AGENT_GRAPH_SCHEMA_VERSION,
            "graph_id": self.graph_id,
            **dict(payload),
        }
        event_spec = HarnessEventSpec(event_type=event_type, payload=full_payload)
        try:
            with self._mutation_lease():
                existing = self.event_store.read_correlation(self.stream_id, command_id)
                if not existing:
                    state = self.snapshot()
                    if self._cached_stream_sequence >= MAX_AGENT_GRAPH_STREAM_EVENTS:
                        raise DurableAgentGraphConflict('Retained graph event capacity is exhausted; history remains readable. Back up and review storage.')
                    if event_type == 'agent_graph.capsule_created':
                        _check_capsule_capacity(state)
                    _apply_event(
                        state,
                        event_type=event_type,
                        payload=full_payload,
                        event_hash=state.last_event_hash,
                    )
                    if _check_state is not None:
                        _check_state(state)  # Wave 19: the state this commit already read under its lease.
                    if _before_publish is not None:
                        _before_publish(False)
                events = self.event_store.append_command(
                    command_id=command_id,
                    command={"event_type": event_type, "payload": full_payload},
                    stream_id=self.stream_id,
                    stream_kind="session",
                    session=self.session,
                    operation_id=None,
                    correlation_id=command_id,
                    events=(event_spec,),
                )
                if existing and _before_publish is not None:
                    _before_publish(True)  # append_command verified exact replay; no new event.
                result = DurableAgentGraphResult(self.snapshot(), events)
            self.checkpoint_if_due()
            return result
        except HarnessCommandConflictError as exc:
            raise DurableAgentGraphConflict(str(exc)) from exc

    @contextmanager
    def _mutation_lease(self):
        """Queue only short graph bookkeeping, never the session/model lease.

        Independent sessions share this graph. Failing its nonblocking lock on
        ordinary contention prevents useful concurrency before inference even
        starts. Keep cross-process exclusion and exact revisions, with a small
        bounded wait. Callers still re-read stale revisions; no effect is
        repeated and a busy *session* remains immediately unavailable.
        """
        deadline = time.monotonic() + self.event_store.busy_timeout_ms / 1000
        while True:
            try:
                lease = self.event_store.acquire_execution_lease(self.stream_id)
                break
            except HarnessExecutionLeaseUnavailable:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(0.005, remaining))
        with lease:
            yield

    def create_capsule(
        self,
        capsule: AgentCapsule,
        *,
        expected_graph_revision: int,
        command_id: str,
        _before_publish: Callable[[bool], None] | None = None,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.capsule_created",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "capsule": capsule.as_dict(),
            },
            _before_publish=_before_publish,
        )

    def create_shared_capsule(self, capsule: AgentCapsule,
                              grants: Sequence[AgentVisibilityGrant], *,
                              expected_graph_revision: int, command_id: str,
                              _before_publish: Callable[[bool], None] | None = None) -> DurableAgentGraphResult:
        """Create the handle and its explicit visibility in one H1 transaction.

        Reuse existing event types/readers. The semantic command excludes only
        host-generated timestamps and CAS revisions, so uncertain retries can
        return the original records without re-granting revoked permissions.
        """
        if not 1 <= len(grants) <= 4:
            raise ValueError('shared creation needs one to four initial grants')
        identity = capsule.as_dict()
        identity.pop('created_at_ns')
        identity.pop('updated_at_ns')
        permissions = []
        child_grants = 0
        reciprocal_grants = 0
        for grant in grants:
            is_child_grant = (
                grant.subject_capsule_id == capsule.capsule_id
                and grant.scope_kind == 'capsule'
                and grant.scope_id == capsule.capsule_id
                and grant.revision == 0
                and grant.revoked_at_ns is None
            )
            is_reciprocal_parent_messaging = (
                capsule.parent_capsule_id is not None
                and grant.subject_capsule_id == capsule.parent_capsule_id
                and grant.grantee_kind == 'capsule'
                and grant.grantee_id == capsule.capsule_id
                and grant.scope_kind == 'capsule'
                and grant.scope_id == capsule.parent_capsule_id
                and grant.permissions == ('send_messages',)
                and grant.revision == 0
                and grant.revoked_at_ns is None
            )
            if is_child_grant:
                child_grants += 1
            elif is_reciprocal_parent_messaging:
                reciprocal_grants += 1
            else:
                raise ValueError('initial grant must name only the new capsule')
            if child_grants > 3 or reciprocal_grants > 1:
                raise ValueError('shared creation exceeds its initial grant bounds')
            row = grant.as_dict()
            row.pop('created_at_ns')
            permissions.append(row)
        command = {'action': 'create_shared_capsule', 'capsule': identity, 'grants': permissions}
        self._reject_reserved_command_id(command_id)
        try:
            with self._mutation_lease():
                existing = self.event_store.read_correlation(self.stream_id, command_id)
                if existing:
                    specs = tuple(HarnessEventSpec(event.event_type, event.payload) for event in existing)
                else:
                    state = self.snapshot()
                    _check_capsule_capacity(state)
                    if self._cached_stream_sequence + 1 + len(grants) > MAX_AGENT_GRAPH_STREAM_EVENTS:
                        raise DurableAgentGraphConflict('Retained graph event capacity is exhausted; history remains readable.')
                    changes = [('agent_graph.capsule_created', {'capsule': capsule.as_dict()})]
                    changes.extend(('agent_graph.visibility_granted', {'grant': grant.as_dict()}) for grant in grants)
                    specs = []
                    for offset, (kind, change) in enumerate(changes):
                        payload = {'schema_version': AGENT_GRAPH_SCHEMA_VERSION, 'graph_id': self.graph_id,
                                   'expected_graph_revision': expected_graph_revision + offset, **change}
                        state = _apply_event(state, event_type=kind, payload=payload,
                                             event_hash=state.last_event_hash)
                        specs.append(HarnessEventSpec(kind, payload))
                    if _before_publish is not None:
                        _before_publish(False)
                events = self.event_store.append_command(
                    command_id=command_id, command=command, stream_id=self.stream_id,
                    stream_kind='session', session=self.session, operation_id=None,
                    correlation_id=command_id, events=tuple(specs))
                if existing and _before_publish is not None:
                    _before_publish(True)
                result = DurableAgentGraphResult(self.snapshot(), events)
            self.checkpoint_if_due()
            return result
        except HarnessCommandConflictError as exc:
            raise DurableAgentGraphConflict(str(exc)) from exc

    def select_capsule_model_route(self, capsule_id, model_route_ref, *, expected_graph_revision,
                                   expected_capsule_revision, observed_at_ns, command_id,
                                   _before_publish=None):
        """The agent's own revision guards this. Every chat start and end moves the graph's,
        so a stale one says nothing about this agent. A replay keeps its saved revision."""
        saved = self.event_store.read_correlation(self.stream_id, command_id)
        for attempt in range(MODEL_SELECT_ATTEMPTS):
            revision = saved[0].payload.get("expected_graph_revision") if saved else self.snapshot().revision
            try:
                return self._commit(command_id=command_id, event_type="agent_graph.capsule_model_selected",
                    payload={"expected_graph_revision": revision,
                             "expected_capsule_revision": expected_capsule_revision,
                             "capsule_id": capsule_id, "model_route_ref": model_route_ref,
                             "observed_at_ns": observed_at_ns}, _before_publish=_before_publish)
            except DurableAgentGraphConflict as error:
                # A chat can land between that read and the commit's lease.
                if saved or str(error) != GRAPH_REVISION_MISMATCH or attempt == MODEL_SELECT_ATTEMPTS - 1:
                    raise

    def transition_capsule(
        self,
        capsule_id: str,
        status: str,
        *,
        expected_graph_revision: int,
        expected_capsule_revision: int,
        observed_at_ns: int,
        command_id: str,
        checkpoint_id: str | None = None,
    ) -> DurableAgentGraphResult:
        confirmed_no_leases = True
        if status == "passivated" and not self.event_store.read_correlation(self.stream_id, command_id):
            # Replaying an already committed passivation owns no new effect;
            # the agent may have resumed and acquired work since that receipt.
            # _commit verifies the exact original command before any replay.
            if self.resource_broker is None:
                raise DurableAgentGraphConflict(
                    "passivation requires the global resource broker"
                )
            confirmed_no_leases = not any(
                lease.receipt.request.owner_instance_id == capsule_id
                for lease in self.resource_broker.active_leases()
            )
            if not confirmed_no_leases:
                raise DurableAgentGraphConflict(
                    "capsule still owns active global resource leases"
                )
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.capsule_transitioned",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "capsule_id": capsule_id,
                "expected_capsule_revision": expected_capsule_revision,
                "status": status,
                "observed_at_ns": observed_at_ns,
                "checkpoint_id": checkpoint_id,
                "confirmed_no_active_resource_leases": confirmed_no_leases,
            },
        )

    def create_visibility_grant(
        self,
        grant: AgentVisibilityGrant,
        *,
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.visibility_granted",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "grant": grant.as_dict(),
            },
        )

    def revoke_visibility_grant(
        self,
        grant_id: str,
        *,
        expected_graph_revision: int,
        expected_grant_revision: int,
        revoked_at_ns: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.visibility_revoked",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "grant_id": grant_id,
                "expected_grant_revision": expected_grant_revision,
                "revoked_at_ns": revoked_at_ns,
            },
        )

    def create_visibility_grants_atomic(
        self,
        grants: Sequence[AgentVisibilityGrant],
        *,
        revocations: Sequence[Mapping[str, Any]] = (),
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        if not 1 <= len(grants) <= 4:
            raise ValueError("Atomic visibility grant batch requires 1-4 grants")
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.visibility_granted_batch",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "grants": [grant.as_dict() for grant in grants],
                "revocations": [dict(rev) for rev in revocations],
            },
        )

    def revoke_visibility_grants_atomic(
        self,
        revocations: Sequence[Mapping[str, Any]],
        *,
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        if not 1 <= len(revocations) <= 4:
            raise ValueError("Atomic visibility revocation batch requires 1-4 revocations")
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.visibility_revoked_batch",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "revocations": [dict(rev) for rev in revocations],
            },
        )

    def create_team(
        self,
        team: AgentTeam,
        *,
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.team_created",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "team": team.as_dict(),
            },
        )

    def update_team(
        self,
        team: AgentTeam,
        *,
        expected_graph_revision: int,
        expected_team_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        if not isinstance(team, AgentTeam):
            raise TypeError("team must be an AgentTeam")
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.team_updated",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "expected_team_revision": expected_team_revision,
                "team": team.as_dict(),
            },
        )

    def delete_team(
        self,
        team_id: str,
        *,
        expected_graph_revision: int,
        expected_team_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.team_deleted",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "team_id": team_id,
                "expected_team_revision": expected_team_revision,
            },
        )

    def create_goal(
        self,
        goal: AgentGoal,
        *,
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.goal_created",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "goal": goal.as_dict(),
            },
        )

    def transition_goal(
        self,
        goal_id: str,
        state: str,
        *,
        expected_graph_revision: int,
        expected_goal_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.goal_transitioned",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "goal_id": goal_id,
                "expected_goal_revision": expected_goal_revision,
                "state": state,
            },
        )

    def update_goal(
        self,
        goal: AgentGoal,
        *,
        expected_graph_revision: int,
        expected_goal_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        if not isinstance(goal, AgentGoal):
            raise TypeError("goal must be an AgentGoal")

        def _check_goal_mutable(state: AgentGraphSnapshot) -> None:
            existing = next(
                (item for item in state.goals if item.goal_id == goal.goal_id),
                None,
            )
            if existing is not None and existing.state in {"completed", "cancelled"}:
                raise DurableAgentGraphConflict(
                    "completed or cancelled goals cannot be updated"
                )

        return self._commit(
            command_id=command_id,
            event_type="agent_graph.goal_updated",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "expected_goal_revision": expected_goal_revision,
                "goal": goal.as_dict(),
            },
            _check_state=_check_goal_mutable,
        )

    def create_schedule(
        self,
        schedule: AgentSchedule,
        *,
        expected_graph_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        def _check_goal_accepts_schedule(state: AgentGraphSnapshot) -> None:
            if not schedule.enabled:
                return
            goal = next(
                (item for item in state.goals if item.goal_id == schedule.goal_id),
                None,
            )
            if goal is not None and goal.state in {"completed", "cancelled"}:
                raise DurableAgentGraphConflict(
                    "cannot create an enabled schedule for a completed or cancelled goal"
                )

        return self._commit(
            command_id=command_id,
            event_type="agent_graph.schedule_created",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "schedule": schedule.as_dict(),
            },
            _check_state=_check_goal_accepts_schedule,
        )

    def advance_schedule(
        self,
        schedule_id: str,
        *,
        expected_graph_revision: int,
        expected_schedule_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.schedule_advanced",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "schedule_id": schedule_id,
                "expected_schedule_revision": expected_schedule_revision,
                "observed_at_ns": observed_at_ns,
            },
        )

    def claim_schedule_dispatch(
        self,
        schedule_id: str,
        dispatch_id: str,
        *,
        expected_graph_revision: int,
        expected_schedule_revision: int,
        observed_at_ns: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        """Atomically advance one due schedule and persist its effect barrier.

        The schedule advance remains an ``agent_graph`` event owned by this
        authority. ``schedule_dispatch.prepared`` is colocated in the same
        canonical command so a crash can produce neither a lost occurrence nor
        an unrecorded external dispatch.
        """

        if command_id != dispatch_id:
            raise ValueError("schedule dispatch command_id must equal dispatch_id")
        if isinstance(observed_at_ns, bool) or not isinstance(observed_at_ns, int):
            raise ValueError("observed_at_ns must be an integer")
        advance_payload = {
            "schema_version": AGENT_GRAPH_SCHEMA_VERSION,
            "graph_id": self.graph_id,
            "expected_graph_revision": expected_graph_revision,
            "schedule_id": schedule_id,
            "expected_schedule_revision": expected_schedule_revision,
            "observed_at_ns": observed_at_ns,
        }
        self._reject_reserved_command_id(command_id)
        try:
            with self._mutation_lease():
                existing = self.event_store.read_correlation(self.stream_id, command_id)
                if not existing:
                    state = self.snapshot()
                    schedule = next(
                        (
                            item
                            for item in state.schedules
                            if item.schedule_id == schedule_id
                        ),
                        None,
                    )
                    if schedule is None:
                        raise DurableAgentGraphConflict("schedule is missing")
                    advanced = _apply_event(
                        state,
                        event_type="agent_graph.schedule_advanced",
                        payload=advance_payload,
                        event_hash=state.last_event_hash,
                    )
                    prepared_payload = {
                        "schema_version": AGENT_GRAPH_SCHEMA_VERSION,
                        "graph_id": self.graph_id,
                        "dispatch_id": dispatch_id,
                        "claimed_at_ns": observed_at_ns,
                        "schedule": schedule.as_dict(),
                        "advanced_graph_revision": advanced.revision,
                    }
                else:
                    prepared = next(
                        (
                            event
                            for event in existing
                            if event.event_type == "schedule_dispatch.prepared"
                        ),
                        None,
                    )
                    if prepared is None:
                        raise DurableAgentGraphIntegrityError(
                            "schedule dispatch correlation lacks its prepared event"
                        )
                    prepared_payload = dict(prepared.payload)
                stream_id = self.stream_id
                claimed_specs = (
                    HarnessEventSpec(
                        event_type="agent_graph.schedule_advanced",
                        payload=advance_payload,
                        occurred_at_ns=observed_at_ns,
                    ),
                    HarnessEventSpec(
                        event_type="schedule_dispatch.prepared",
                        payload=prepared_payload,
                        occurred_at_ns=observed_at_ns,
                    ),
                )

                def _claimed_occurrence_events(connection):
                    row = connection.execute(
                        "SELECT sequence FROM harness_streams WHERE stream_id=?",
                        (stream_id,),
                    ).fetchone()
                    sequence = 0 if row is None else int(row["sequence"])
                    if sequence + 4 > MAX_AGENT_GRAPH_STREAM_EVENTS:
                        raise DurableAgentGraphConflict(
                            "Retained graph event capacity is exhausted; history remains readable. Back up and review storage."
                        )
                    return claimed_specs

                events = self.event_store.append_command(
                    command_id=command_id,
                    command={
                        "event_type": "schedule_dispatch.claimed",
                        "advance": advance_payload,
                        "prepared": prepared_payload,
                    },
                    stream_id=stream_id,
                    stream_kind="session",
                    session=self.session,
                    operation_id=None,
                    correlation_id=command_id,
                    events=_claimed_occurrence_events,
                )
                return DurableAgentGraphResult(self.snapshot(), events)
        except HarnessCommandConflictError as exc:
            raise DurableAgentGraphConflict(str(exc)) from exc

    def update_schedule(
        self,
        schedule: AgentSchedule,
        *,
        expected_graph_revision: int,
        expected_schedule_revision: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        if not isinstance(schedule, AgentSchedule):
            raise TypeError("schedule must be an AgentSchedule")

        def _check_goal_accepts_schedule(state: AgentGraphSnapshot) -> None:
            if not schedule.enabled:
                return
            goal = next(
                (item for item in state.goals if item.goal_id == schedule.goal_id),
                None,
            )
            if goal is not None and goal.state in {"completed", "cancelled"}:
                raise DurableAgentGraphConflict(
                    "cannot enable a schedule for a completed or cancelled goal"
                )

        return self._commit(
            command_id=command_id,
            event_type="agent_graph.schedule_updated",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "expected_schedule_revision": expected_schedule_revision,
                "schedule": schedule.as_dict(),
            },
            _check_state=_check_goal_accepts_schedule,
        )

    def enqueue_message(
        self,
        *,
        expected_graph_revision: int,
        expected_mailbox_revision: int,
        message_id: str,
        sender_agent_id: str,
        recipient_agent_id: str,
        message_type: str,
        visibility: str,
        created_at_ns: int,
        deadline_at_ns: int | None,
        payload: Any,
        artifact_refs: Sequence[Mapping[str, Any]] = (),
        command_id: str,
        wake_hop: int = 0,
        _reserve_transition_headroom: bool = False,
    ) -> DurableAgentGraphResult:
        if created_at_ns < 1:
            raise ValueError("created_at_ns must be positive")
        if deadline_at_ns is not None and deadline_at_ns < 1:
            raise ValueError("deadline_at_ns must be positive or null")
        if isinstance(wake_hop, bool) or not isinstance(wake_hop, int) or wake_hop < 0:
            raise ValueError("wake_hop must be a nonnegative integer")

        def recipient_admits(state):
            # Wave 19: under the mutation lease, so serialized with archival, on the state the commit already read
            # (new commands only). Not part of event replay: messages recorded before this check stay valid history.
            if any(capsule.capsule_id == recipient_agent_id and capsule.status == "archived"
                   for capsule in state.capsules):
                raise DurableAgentGraphConflict("recipient capsule is archived")
            # Wave 20: enforce exact per-message and per-mailbox transition headroom under the mutation lease
            # so queued -> delivered/acknowledged/expired/rejected can never fail byte-cap validation.
            if _reserve_transition_headroom:
                from .contract_spine.retained_agent import (
                    AgentMailboxMessage,
                    MAX_AGENT_MAILBOX_BYTES,
                    MAX_AGENT_MESSAGE_BYTES,
                    RETAINED_AGENT_SCHEMA_VERSION,
                )
                target_box = next(
                    (item for item in state.mailboxes if item.owner_agent_id == recipient_agent_id),
                    None,
                )
                if target_box is not None:
                    created_at_ms = created_at_ns // 1_000_000
                    deadline_at_ms = (
                        None if deadline_at_ns is None else deadline_at_ns // 1_000_000
                    )
                    if deadline_at_ms is not None and deadline_at_ms <= created_at_ms:
                        raise DurableAgentGraphConflict(
                            "mailbox enqueue rejected: deadline_expired"
                        )
                    candidate_msg = AgentMailboxMessage(
                        schema_version=RETAINED_AGENT_SCHEMA_VERSION,
                        message_id=message_id,
                        sender_agent_id=sender_agent_id,
                        recipient_agent_id=recipient_agent_id,
                        message_type=message_type,
                        visibility=visibility,
                        state="queued",
                        sequence=target_box.next_sequence,
                        created_at_ms=created_at_ms,
                        deadline_at_ms=deadline_at_ms,
                        payload=payload,
                        artifact_refs=tuple(artifact_refs),
                    )
                    # "acknowledged" is 6 bytes longer than "queued"; reserve 8 bytes per message + 1024 mailbox margin.
                    if candidate_msg.encoded_bytes + 8 > MAX_AGENT_MESSAGE_BYTES:
                        raise DurableAgentGraphConflict("mailbox enqueue rejected: message_byte_limit")
                    if target_box.encoded_bytes + candidate_msg.encoded_bytes + 1024 > MAX_AGENT_MAILBOX_BYTES:
                        raise DurableAgentGraphConflict("mailbox enqueue rejected: mailbox_byte_limit")
            # Wave 20: a new schedule-attributed message must correspond to an exact prepared,
            # non-terminal schedule dispatch occurrence in this graph stream.
            if (
                isinstance(sender_agent_id, str)
                and sender_agent_id.startswith((f"{SCHEDULE_SENDER_PREFIX}id:", f"{SCHEDULE_SENDER_PREFIX}h:"))
                and not any(c.capsule_id == sender_agent_id for c in state.capsules)
            ):
                body = payload if isinstance(payload, Mapping) else None
                schedule_id = body.get("schedule_id") if body is not None else None
                dispatch_id = body.get("dispatch_id") if body is not None else None
                goal_id = body.get("goal_id") if body is not None else None
                if (
                    not isinstance(schedule_id, str)
                    or not isinstance(dispatch_id, str)
                    or not dispatch_id
                    or not isinstance(goal_id, str)
                    or not goal_id
                ):
                    raise DurableAgentGraphConflict("sender lacks schedule message authority")
                expected_msg_id = (
                    "schedule-" + hashlib.sha256(dispatch_id.encode("utf-8")).hexdigest()[:40]
                )
                expected_cmd = "schedule-message-" + hashlib.sha256(dispatch_id.encode("utf-8")).hexdigest()
                if message_id != expected_msg_id or command_id != expected_cmd:
                    raise DurableAgentGraphConflict("schedule message command identity mismatch")
                dispatch_events = self.event_store.read_correlation(self.stream_id, dispatch_id)
                prepared = [
                    ev for ev in dispatch_events if ev.event_type == "schedule_dispatch.prepared"
                ]
                terminal = [
                    ev for ev in dispatch_events
                    if ev.event_type in {
                        "schedule_dispatch.succeeded",
                        "schedule_dispatch.failed",
                        "schedule_dispatch.indeterminate",
                    }
                ]
                if len(prepared) != 1 or terminal:
                    raise DurableAgentGraphConflict("schedule dispatch occurrence is not prepared")
                prepared_sched = prepared[0].payload.get("schedule")
                if (
                    not isinstance(prepared_sched, Mapping)
                    or prepared_sched.get("schedule_id") != schedule_id
                    or prepared_sched.get("owner_capsule_id") != recipient_agent_id
                    or prepared_sched.get("goal_id") != goal_id
                ):
                    raise DurableAgentGraphConflict("schedule dispatch ownership mismatch")

        event_payload = {
            "expected_graph_revision": expected_graph_revision,
            "expected_mailbox_revision": expected_mailbox_revision,
            "message_id": message_id,
            "sender_agent_id": sender_agent_id,
            "recipient_agent_id": recipient_agent_id,
            "message_type": message_type,
            "visibility": visibility,
            "created_at_ns": created_at_ns,
            "created_at_ms": created_at_ns // 1_000_000,
            "deadline_at_ns": deadline_at_ns,
            "deadline_at_ms": (
                None if deadline_at_ns is None else deadline_at_ns // 1_000_000
            ),
            "payload": payload,
            "artifact_refs": list(artifact_refs),
        }
        if wake_hop > 0:
            event_payload["wake_hop"] = wake_hop

        return self._commit(
            _check_state=recipient_admits,
            command_id=command_id,
            event_type="agent_graph.mailbox_message_enqueued",
            payload=event_payload,
        )

    def transition_message(
        self,
        *,
        expected_graph_revision: int,
        owner_agent_id: str,
        expected_mailbox_revision: int,
        message_id: str,
        state: str,
        observed_at_ns: int,
        command_id: str,
        expected_message_sequence: int | None = None,
    ) -> DurableAgentGraphResult:
        if expected_message_sequence is not None and (
            isinstance(expected_message_sequence, bool)
            or not isinstance(expected_message_sequence, int)
            or expected_message_sequence < 1
        ):
            raise ValueError("expected_message_sequence must be a positive integer or null")
        event_payload = {
            "expected_graph_revision": expected_graph_revision,
            "owner_agent_id": owner_agent_id,
            "expected_mailbox_revision": expected_mailbox_revision,
            "message_id": message_id,
            "state": state,
            "observed_at_ms": observed_at_ns // 1_000_000,
        }
        if expected_message_sequence is not None:
            event_payload["expected_message_sequence"] = expected_message_sequence
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.mailbox_message_transitioned",
            payload=event_payload,
        )

    def release_terminal_mailbox_messages(
        self,
        *,
        expected_graph_revision: int,
        owner_agent_id: str,
        expected_mailbox_revision: int,
        through_sequence: int,
        command_id: str,
    ) -> DurableAgentGraphResult:
        return self._commit(
            command_id=command_id,
            event_type="agent_graph.mailbox_terminal_released",
            payload={
                "expected_graph_revision": expected_graph_revision,
                "owner_agent_id": owner_agent_id,
                "expected_mailbox_revision": expected_mailbox_revision,
                "through_sequence": through_sequence,
            },
        )

    def enqueue_preemption_cancellation(
        self,
        lease: GlobalResourceLeaseView,
        *,
        observed_at_ns: int,
    ) -> bool:
        """Durably route one H2 preemption request to its exact capsule owner."""

        if not isinstance(lease, GlobalResourceLeaseView):
            raise TypeError("lease must be a GlobalResourceLeaseView")
        owner = lease.receipt.request.owner_instance_id
        snapshot = self.snapshot()
        capsule = next(
            (item for item in snapshot.capsules if item.capsule_id == owner), None
        )
        if capsule is None or capsule.status in ("completed", "failed", "cancelled", "archived"):
            return False
        mailbox = next(
            item for item in snapshot.mailboxes if item.owner_agent_id == owner
        )
        message_id = (
            f"preempt/{lease.receipt.lease_id}/{lease.receipt.fencing_token}"
        )
        try:
            self.enqueue_message(
                expected_graph_revision=snapshot.revision,
                expected_mailbox_revision=mailbox.revision,
                message_id=message_id,
                sender_agent_id=SYSTEM_RESOURCE_BROKER_AGENT_ID,
                recipient_agent_id=owner,
                message_type="control",
                visibility="resource_metadata",
                created_at_ns=observed_at_ns,
                deadline_at_ns=lease.receipt.expires_at_ns,
                payload={
                    "action": "cancel_lease",
                    "lease_id": lease.receipt.lease_id,
                    "fencing_token": lease.receipt.fencing_token,
                    "operation_id": lease.receipt.request.operation_id,
                    "workload_id": lease.receipt.request.workload_id,
                },
                command_id=message_id,
            )
        except DurableAgentGraphConflict:
            # The conflict may be this same control message committed after
            # the snapshot above, so read the mailbox again.
            current = next(
                (item for item in self.snapshot().mailboxes if item.owner_agent_id == owner),
                None,
            )
            return current is not None and any(
                item.message_id == message_id for item in current.messages
            )
        return True


__all__ = [
    "AGENT_GRAPH_EVENT_PREFIX",
    "AGENT_GRAPH_EVENT_PAGE_SIZE",
    "GRAPH_REVISION_MISMATCH",
    "MAX_AGENT_GRAPH_STREAM_EVENTS",
    "SCHEDULE_SENDER_PREFIX",
    "SYSTEM_RESOURCE_BROKER_AGENT_ID",
    "DurableAgentGraphAuthority",
    "DurableAgentGraphConflict",
    "DurableAgentGraphError",
    "DurableAgentGraphIntegrityError",
    "DurableAgentGraphResult",
    "schedule_sender_agent_id",
]
