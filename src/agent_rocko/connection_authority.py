"""Pure generation-aware projection and bounded replay authority."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .contract_spine.connection import ConnectionEvent, ConnectionSnapshot


CONNECTION_APPLIED = "applied"
CONNECTION_DUPLICATE = "duplicate"
CONNECTION_STALE = "stale"
CONNECTION_RESYNC_REQUIRED = "resync_required"
CONNECTION_REJECTED = "rejected"


@dataclass(frozen=True)
class ConnectionUpdate:
    """Result of applying a snapshot, event, or bounded replay."""

    status: str
    snapshot: ConnectionSnapshot | None
    reason: str
    applied_events: int = 0

    @property
    def applied(self) -> bool:
        return self.status == CONNECTION_APPLIED


def _snapshot(value: ConnectionSnapshot | Mapping[str, Any]) -> ConnectionSnapshot:
    return ConnectionSnapshot.from_dict(value)


def _event(value: ConnectionEvent | Mapping[str, Any]) -> ConnectionEvent:
    return ConnectionEvent.from_dict(value)


def _same_session(
    left: ConnectionSnapshot,
    right: ConnectionSnapshot | ConnectionEvent,
) -> bool:
    """Compare session values across supported package import aliases."""

    return left.session.as_dict() == right.session.as_dict()


def replace_snapshot(
    current: ConnectionSnapshot | Mapping[str, Any] | None,
    incoming: ConnectionSnapshot | Mapping[str, Any],
) -> ConnectionUpdate:
    """Replace the projection only with a coherent authoritative snapshot."""

    try:
        candidate = _snapshot(incoming)
        existing = None if current is None else _snapshot(current)
    except (TypeError, ValueError) as exc:
        return ConnectionUpdate(
            CONNECTION_REJECTED,
            None if current is None else _safe_snapshot(current),
            str(exc),
        )

    if existing is None:
        return ConnectionUpdate(CONNECTION_APPLIED, candidate, "initial_snapshot")
    if not _same_session(existing, candidate):
        return ConnectionUpdate(CONNECTION_REJECTED, existing, "session_mismatch")
    if candidate.cursor.generation < existing.cursor.generation:
        return ConnectionUpdate(CONNECTION_STALE, existing, "retired_generation")
    if candidate.cursor.generation == existing.cursor.generation:
        if candidate.cursor.sequence < existing.cursor.sequence:
            return ConnectionUpdate(CONNECTION_STALE, existing, "older_sequence")
        if candidate.cursor.sequence == existing.cursor.sequence:
            if candidate == existing:
                return ConnectionUpdate(CONNECTION_DUPLICATE, existing, "duplicate_snapshot")
            return ConnectionUpdate(CONNECTION_REJECTED, existing, "cursor_conflict")
    return ConnectionUpdate(CONNECTION_APPLIED, candidate, "replacement_snapshot")


def _safe_snapshot(value: ConnectionSnapshot | Mapping[str, Any]) -> ConnectionSnapshot | None:
    try:
        return _snapshot(value)
    except (TypeError, ValueError):
        return None


def apply_connection_event(
    current: ConnectionSnapshot | Mapping[str, Any],
    incoming: ConnectionEvent | Mapping[str, Any],
) -> ConnectionUpdate:
    """Apply exactly the next event or request a resynchronizing snapshot."""

    try:
        existing = _snapshot(current)
        event = _event(incoming)
    except (TypeError, ValueError) as exc:
        return ConnectionUpdate(CONNECTION_REJECTED, _safe_snapshot(current), str(exc))

    if not _same_session(existing, event):
        return ConnectionUpdate(CONNECTION_REJECTED, existing, "session_mismatch")
    if event.cursor.generation < existing.cursor.generation:
        return ConnectionUpdate(CONNECTION_STALE, existing, "retired_generation")
    if event.cursor.generation > existing.cursor.generation:
        return ConnectionUpdate(
            CONNECTION_RESYNC_REQUIRED,
            existing,
            "new_generation_requires_snapshot",
        )
    if event.cursor.sequence < existing.cursor.sequence:
        return ConnectionUpdate(CONNECTION_STALE, existing, "older_sequence")
    if event.cursor.sequence == existing.cursor.sequence:
        return ConnectionUpdate(CONNECTION_DUPLICATE, existing, "duplicate_sequence")
    if event.cursor.sequence != existing.cursor.sequence + 1:
        return ConnectionUpdate(CONNECTION_RESYNC_REQUIRED, existing, "sequence_gap")

    next_state = dict(existing.as_dict()["state"])
    for key in event.removed_keys:
        next_state.pop(key, None)
    next_state.update(event.as_dict()["changes"])
    updated = ConnectionSnapshot(
        schema_version=existing.schema_version,
        session=existing.session,
        cursor=event.cursor,
        state=next_state,
    )
    return ConnectionUpdate(CONNECTION_APPLIED, updated, event.event_type, applied_events=1)


def apply_bounded_replay(
    current: ConnectionSnapshot | Mapping[str, Any],
    events: Iterable[ConnectionEvent | Mapping[str, Any]],
    *,
    max_events: int = 256,
) -> ConnectionUpdate:
    """Apply an ordered replay without crossing gaps or an explicit bound."""

    existing = _safe_snapshot(current)
    if existing is None:
        return ConnectionUpdate(CONNECTION_REJECTED, None, "invalid_current_snapshot")
    if isinstance(max_events, bool) or not isinstance(max_events, int) or max_events < 1:
        return ConnectionUpdate(CONNECTION_REJECTED, existing, "max_events_must_be_positive")

    projection = existing
    applied = 0
    observed = 0
    try:
        iterator = iter(events)
    except TypeError:
        return ConnectionUpdate(CONNECTION_REJECTED, existing, "events_must_be_iterable")

    for incoming in iterator:
        observed += 1
        if observed > max_events:
            return ConnectionUpdate(
                CONNECTION_RESYNC_REQUIRED,
                projection,
                "replay_limit_exceeded",
                applied,
            )
        outcome = apply_connection_event(projection, incoming)
        if outcome.status in {CONNECTION_DUPLICATE, CONNECTION_STALE}:
            continue
        if outcome.status != CONNECTION_APPLIED or outcome.snapshot is None:
            return ConnectionUpdate(outcome.status, projection, outcome.reason, applied)
        projection = outcome.snapshot
        applied += 1

    if applied == 0:
        return ConnectionUpdate(CONNECTION_DUPLICATE, projection, "no_new_events")
    return ConnectionUpdate(CONNECTION_APPLIED, projection, "replay_applied", applied)


__all__ = [
    "CONNECTION_APPLIED",
    "CONNECTION_DUPLICATE",
    "CONNECTION_REJECTED",
    "CONNECTION_RESYNC_REQUIRED",
    "CONNECTION_STALE",
    "ConnectionUpdate",
    "apply_bounded_replay",
    "apply_connection_event",
    "replace_snapshot",
]
