"""Focused state-transition tests for client/runtime reconnection."""

from __future__ import annotations

from agent_rocko.connection_authority import (
    CONNECTION_APPLIED,
    CONNECTION_DUPLICATE,
    CONNECTION_REJECTED,
    CONNECTION_RESYNC_REQUIRED,
    CONNECTION_STALE,
    apply_bounded_replay,
    apply_connection_event,
    replace_snapshot,
)
from agent_rocko.contract_spine import (
    ConnectionCursor,
    ConnectionEvent,
    ConnectionSnapshot,
    SessionIdentity,
)


def _session(name: str = "session-1") -> SessionIdentity:
    return SessionIdentity(1, "tq", "build-1", "instance-1", name)


def _cursor(generation: int = 1, sequence: int = 0) -> ConnectionCursor:
    return ConnectionCursor(1, generation, sequence)


def _snapshot(
    generation: int = 1,
    sequence: int = 0,
    *,
    state=None,
    session: SessionIdentity | None = None,
) -> ConnectionSnapshot:
    return ConnectionSnapshot(
        1,
        session or _session(),
        _cursor(generation, sequence),
        state or {"status": "idle", "stale_preview": "old"},
    )


def _event(
    sequence: int,
    *,
    generation: int = 1,
    changes=None,
    removed=(),
    session: SessionIdentity | None = None,
    event_type: str = "state.changed",
) -> ConnectionEvent:
    return ConnectionEvent(
        1,
        session or _session(),
        _cursor(generation, sequence),
        event_type,
        changes or {},
        tuple(removed),
    )


def test_initial_and_newer_snapshots_replace_complete_projection():
    initial = replace_snapshot(None, _snapshot())
    assert initial.status == CONNECTION_APPLIED
    assert initial.reason == "initial_snapshot"

    replacement = _snapshot(2, 0, state={"status": "recovered"})
    updated = replace_snapshot(initial.snapshot, replacement)
    assert updated.status == CONNECTION_APPLIED
    assert updated.snapshot == replacement
    assert "stale_preview" not in updated.snapshot.state


def test_duplicate_stale_conflicting_and_wrong_session_snapshots_do_not_replace():
    current = _snapshot(2, 4)
    assert replace_snapshot(current, current).status == CONNECTION_DUPLICATE
    assert replace_snapshot(current, _snapshot(1, 99)).status == CONNECTION_STALE
    assert replace_snapshot(current, _snapshot(2, 3)).status == CONNECTION_STALE
    conflict = _snapshot(2, 4, state={"status": "different"})
    assert replace_snapshot(current, conflict).status == CONNECTION_REJECTED
    wrong = _snapshot(3, 0, session=_session("other"))
    assert replace_snapshot(current, wrong).reason == "session_mismatch"


def test_next_event_changes_and_explicitly_removes_top_level_state():
    current = _snapshot()
    outcome = apply_connection_event(
        current,
        _event(1, changes={"status": "thinking", "elapsed": 2}, removed=("stale_preview",)),
    )

    assert outcome.status == CONNECTION_APPLIED
    assert outcome.applied_events == 1
    assert outcome.snapshot.cursor.sequence == 1
    assert outcome.snapshot.as_dict()["state"] == {"status": "thinking", "elapsed": 2}
    assert current.as_dict()["state"]["stale_preview"] == "old"


def test_heartbeat_event_can_advance_without_state_changes():
    current = _snapshot()
    outcome = apply_connection_event(current, _event(1, event_type="heartbeat"))
    assert outcome.status == CONNECTION_APPLIED
    assert outcome.snapshot.as_dict()["state"] == current.as_dict()["state"]
    assert outcome.snapshot.cursor.sequence == 1


def test_event_duplicate_stale_gap_generation_and_session_handling():
    current = _snapshot(2, 5)
    assert (
        apply_connection_event(current, _event(5, generation=2)).status
        == CONNECTION_DUPLICATE
    )
    assert apply_connection_event(current, _event(4, generation=2)).status == CONNECTION_STALE
    assert apply_connection_event(current, _event(7, generation=2)).reason == "sequence_gap"
    assert apply_connection_event(current, _event(1, generation=3)).reason == "new_generation_requires_snapshot"
    wrong = _event(6, generation=2, session=_session("other"))
    assert apply_connection_event(current, wrong).reason == "session_mismatch"


def test_bounded_replay_applies_ordered_events_and_ignores_duplicate_prefix():
    current = _snapshot(sequence=1, state={"status": "one"})
    outcome = apply_bounded_replay(
        current,
        [
            _event(1, changes={"status": "duplicate"}),
            _event(2, changes={"status": "two"}),
            _event(3, changes={"status": "three"}),
        ],
    )
    assert outcome.status == CONNECTION_APPLIED
    assert outcome.applied_events == 2
    assert outcome.snapshot.cursor.sequence == 3
    assert outcome.snapshot.state["status"] == "three"


def test_bounded_replay_stops_on_gap_without_applying_later_events():
    current = _snapshot()
    outcome = apply_bounded_replay(
        current,
        [_event(1, changes={"status": "one"}), _event(3, changes={"status": "three"})],
    )
    assert outcome.status == CONNECTION_RESYNC_REQUIRED
    assert outcome.reason == "sequence_gap"
    assert outcome.applied_events == 1
    assert outcome.snapshot.cursor.sequence == 1


def test_bounded_replay_enforces_limit_and_rejects_invalid_bound():
    current = _snapshot()
    limited = apply_bounded_replay(
        current,
        [_event(1), _event(2)],
        max_events=1,
    )
    assert limited.status == CONNECTION_RESYNC_REQUIRED
    assert limited.reason == "replay_limit_exceeded"
    assert limited.snapshot.cursor.sequence == 1

    invalid = apply_bounded_replay(current, [], max_events=0)
    assert invalid.status == CONNECTION_REJECTED
    assert invalid.snapshot == current


def test_empty_replay_is_an_explicit_noop():
    current = _snapshot()
    outcome = apply_bounded_replay(current, [])
    assert outcome.status == CONNECTION_DUPLICATE
    assert outcome.reason == "no_new_events"
    assert outcome.snapshot == current
