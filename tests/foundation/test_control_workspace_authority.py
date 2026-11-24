"""Tests for pure control-workspace revision and projection authority."""

from __future__ import annotations

import pytest

from agent_rocko.control_workspace_authority import (
    CONTROL_WORKSPACE_APPLIED,
    CONTROL_WORKSPACE_DUPLICATE,
    CONTROL_WORKSPACE_MISSING,
    CONTROL_WORKSPACE_REJECTED,
    CONTROL_WORKSPACE_STALE,
    create_control_workspace,
    put_control_entry,
    remove_control_entry,
    select_control_entries,
)
from agent_rocko.contract_spine import ControlWorkspaceEntry, ControlWorkspaceSnapshot


SESSION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-1",
    "instance_id": "instance-1",
    "session_id": "session-1",
}


def _entry(key: str, value: object) -> dict[str, object]:
    return {
        "schema_version": 1,
        "key": key,
        "value_type": "json",
        "value": value,
        "source_event": None,
    }


def test_create_accepts_mapping_and_starts_at_revision_zero():
    snapshot = create_control_workspace(SESSION, "control/main")
    assert isinstance(snapshot, ControlWorkspaceSnapshot)
    assert snapshot.session.as_dict() == SESSION
    assert snapshot.revision == 0
    assert snapshot.entries == ()


def test_put_replace_duplicate_and_stale_updates_are_deterministic():
    empty = create_control_workspace(SESSION, "control/main")
    first = put_control_entry(empty, _entry("b.second", 2), expected_revision=0)
    assert first.status == CONTROL_WORKSPACE_APPLIED
    assert first.snapshot.revision == 1

    duplicate = put_control_entry(
        first.snapshot, _entry("b.second", 2), expected_revision=1
    )
    assert duplicate.status == CONTROL_WORKSPACE_DUPLICATE
    assert duplicate.snapshot is first.snapshot

    stale = put_control_entry(
        first.snapshot, _entry("a.first", 1), expected_revision=0
    )
    assert stale.status == CONTROL_WORKSPACE_STALE
    assert stale.snapshot is first.snapshot

    second = put_control_entry(
        first.snapshot, _entry("a.first", 1), expected_revision=1
    )
    replaced = put_control_entry(
        second.snapshot, _entry("b.second", 3), expected_revision=2
    )
    assert [entry.key for entry in replaced.snapshot.entries] == [
        "a.first",
        "b.second",
    ]
    assert replaced.snapshot.entries[1].value == 3


def test_invalid_entry_or_revision_is_rejected_without_mutation():
    snapshot = create_control_workspace(SESSION, "control/main")
    bad_entry = put_control_entry(
        snapshot, _entry("bad key", 1), expected_revision=0
    )
    bad_revision = put_control_entry(
        snapshot, _entry("valid", 1), expected_revision=True
    )
    assert bad_entry.status == CONTROL_WORKSPACE_REJECTED
    assert bad_revision.status == CONTROL_WORKSPACE_REJECTED
    assert bad_entry.snapshot is snapshot
    assert bad_revision.snapshot is snapshot


def test_remove_reports_missing_stale_and_applied():
    empty = create_control_workspace(SESSION, "control/main")
    stored = put_control_entry(empty, _entry("plan", {"done": False}), expected_revision=0)

    missing = remove_control_entry(
        stored.snapshot, "unknown", expected_revision=1
    )
    stale = remove_control_entry(stored.snapshot, "plan", expected_revision=0)
    removed = remove_control_entry(stored.snapshot, "plan", expected_revision=1)

    assert missing.status == CONTROL_WORKSPACE_MISSING
    assert stale.status == CONTROL_WORKSPACE_STALE
    assert removed.status == CONTROL_WORKSPACE_APPLIED
    assert removed.snapshot.revision == 2
    assert removed.snapshot.entries == ()


def test_selection_is_requested_order_deduplicated_and_bounded():
    snapshot = create_control_workspace(SESSION, "control/main")
    for key, value in (("a", "A" * 30), ("b", "B" * 30), ("c", "C" * 30)):
        update = put_control_entry(
            snapshot, _entry(key, value), expected_revision=snapshot.revision
        )
        snapshot = update.snapshot

    one_entry_bytes = snapshot.entries[0].encoded_bytes + 80
    selection = select_control_entries(
        snapshot,
        ["b", "missing", "a", "b", "c"],
        max_bytes=one_entry_bytes,
    )
    assert [entry.key for entry in selection.entries] == ["b"]
    assert selection.missing_keys == ("missing",)
    assert selection.omitted_keys == ("a", "c")
    assert 0 < selection.encoded_bytes <= one_entry_bytes


def test_default_selection_uses_canonical_key_order():
    snapshot = create_control_workspace(SESSION, "control/main")
    for key in ("z", "a"):
        snapshot = put_control_entry(
            snapshot, _entry(key, key), expected_revision=snapshot.revision
        ).snapshot
    selection = select_control_entries(snapshot)
    assert [entry.key for entry in selection.entries] == ["a", "z"]


@pytest.mark.parametrize("max_bytes", [0, -1, True, 1.5])
def test_selection_rejects_invalid_byte_bounds(max_bytes):
    snapshot = create_control_workspace(SESSION, "control/main")
    with pytest.raises(ValueError, match="positive integer"):
        select_control_entries(snapshot, max_bytes=max_bytes)


def test_selection_rejects_a_string_as_an_iterable_of_keys():
    snapshot = create_control_workspace(SESSION, "control/main")
    with pytest.raises(ValueError, match="iterable of keys"):
        select_control_entries(snapshot, "plan")


def test_authority_accepts_serialized_checkpoint_state():
    snapshot = create_control_workspace(SESSION, "control/main")
    update = put_control_entry(
        snapshot.as_dict(), _entry("plan", ["one"]), expected_revision=0
    )
    assert update.status == CONTROL_WORKSPACE_APPLIED
    assert isinstance(update.snapshot.entries[0], ControlWorkspaceEntry)

