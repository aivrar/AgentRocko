"""Pure revision authority and bounded prompt projection for control workspaces."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .contract_spine.control_workspace import (
    CONTROL_WORKSPACE_SCHEMA_VERSION,
    ControlWorkspaceEntry,
    ControlWorkspaceSnapshot,
    validate_control_workspace_key,
)
from .contract_spine.json_value import encoded_json_size
from .contract_spine.session import SessionIdentity


CONTROL_WORKSPACE_APPLIED = "applied"
CONTROL_WORKSPACE_DUPLICATE = "duplicate"
CONTROL_WORKSPACE_MISSING = "missing"
CONTROL_WORKSPACE_REJECTED = "rejected"
CONTROL_WORKSPACE_STALE = "stale"


@dataclass(frozen=True)
class ControlWorkspaceUpdate:
    status: str
    snapshot: ControlWorkspaceSnapshot
    reason: str


@dataclass(frozen=True)
class ControlWorkspaceSelection:
    entries: tuple[ControlWorkspaceEntry, ...]
    omitted_keys: tuple[str, ...]
    missing_keys: tuple[str, ...]
    encoded_bytes: int


def create_control_workspace(
    session: SessionIdentity | Mapping[str, Any], workspace_id: str
) -> ControlWorkspaceSnapshot:
    return ControlWorkspaceSnapshot(
        schema_version=CONTROL_WORKSPACE_SCHEMA_VERSION,
        session=session,
        workspace_id=workspace_id,
        revision=0,
        entries=(),
    )


def _snapshot(
    value: ControlWorkspaceSnapshot | Mapping[str, Any]
) -> ControlWorkspaceSnapshot:
    return ControlWorkspaceSnapshot.from_dict(value)


def _expected_revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def put_control_entry(
    current: ControlWorkspaceSnapshot | Mapping[str, Any],
    entry: ControlWorkspaceEntry | Mapping[str, Any],
    *,
    expected_revision: int,
) -> ControlWorkspaceUpdate:
    """Insert or replace one entry using optimistic revision authority."""

    snapshot = _snapshot(current)
    revision = _expected_revision(expected_revision)
    if revision is None:
        return ControlWorkspaceUpdate(
            CONTROL_WORKSPACE_REJECTED, snapshot, "expected_revision_must_be_nonnegative"
        )
    if revision != snapshot.revision:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_STALE, snapshot, "revision_mismatch")
    try:
        candidate = ControlWorkspaceEntry.from_dict(entry)
    except (TypeError, ValueError) as exc:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_REJECTED, snapshot, str(exc))

    entries = {item.key: item for item in snapshot.entries}
    if entries.get(candidate.key) == candidate:
        return ControlWorkspaceUpdate(
            CONTROL_WORKSPACE_DUPLICATE, snapshot, "entry_unchanged"
        )
    entries[candidate.key] = candidate
    try:
        updated = ControlWorkspaceSnapshot(
            schema_version=snapshot.schema_version,
            session=snapshot.session,
            workspace_id=snapshot.workspace_id,
            revision=snapshot.revision + 1,
            entries=tuple(entries.values()),
        )
    except ValueError as exc:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_REJECTED, snapshot, str(exc))
    return ControlWorkspaceUpdate(CONTROL_WORKSPACE_APPLIED, updated, "entry_stored")


def remove_control_entry(
    current: ControlWorkspaceSnapshot | Mapping[str, Any],
    key: str,
    *,
    expected_revision: int,
) -> ControlWorkspaceUpdate:
    """Remove one entry without allowing stale writers to erase newer state."""

    snapshot = _snapshot(current)
    revision = _expected_revision(expected_revision)
    if revision is None:
        return ControlWorkspaceUpdate(
            CONTROL_WORKSPACE_REJECTED, snapshot, "expected_revision_must_be_nonnegative"
        )
    if revision != snapshot.revision:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_STALE, snapshot, "revision_mismatch")
    issues = validate_control_workspace_key(key)
    if issues:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_REJECTED, snapshot, "; ".join(issues))
    entries = {item.key: item for item in snapshot.entries}
    if key not in entries:
        return ControlWorkspaceUpdate(CONTROL_WORKSPACE_MISSING, snapshot, "entry_not_found")
    del entries[key]
    updated = ControlWorkspaceSnapshot(
        schema_version=snapshot.schema_version,
        session=snapshot.session,
        workspace_id=snapshot.workspace_id,
        revision=snapshot.revision + 1,
        entries=tuple(entries.values()),
    )
    return ControlWorkspaceUpdate(CONTROL_WORKSPACE_APPLIED, updated, "entry_removed")


def select_control_entries(
    current: ControlWorkspaceSnapshot | Mapping[str, Any],
    keys: Iterable[str] | None = None,
    *,
    max_bytes: int = 32_768,
) -> ControlWorkspaceSelection:
    """Select a deterministic bounded packet for model context."""

    snapshot = _snapshot(current)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    by_key = {entry.key: entry for entry in snapshot.entries}
    if keys is None:
        requested = tuple(by_key)
    else:
        if isinstance(keys, (str, bytes, bytearray)):
            raise ValueError("keys must be an iterable of keys, not a string")
        requested_list: list[str] = []
        for key in keys:
            issues = validate_control_workspace_key(key)
            if issues:
                raise ValueError("; ".join(issues))
            if key not in requested_list:
                requested_list.append(key)
        requested = tuple(requested_list)

    selected: list[ControlWorkspaceEntry] = []
    omitted: list[str] = []
    missing: list[str] = []
    used = 0
    for key in requested:
        entry = by_key.get(key)
        if entry is None:
            missing.append(key)
            continue
        size = encoded_json_size(entry.as_dict())
        if used + size > max_bytes:
            omitted.append(key)
            continue
        selected.append(entry)
        used += size
    return ControlWorkspaceSelection(
        entries=tuple(selected),
        omitted_keys=tuple(omitted),
        missing_keys=tuple(missing),
        encoded_bytes=used,
    )


__all__ = [
    "CONTROL_WORKSPACE_APPLIED",
    "CONTROL_WORKSPACE_DUPLICATE",
    "CONTROL_WORKSPACE_MISSING",
    "CONTROL_WORKSPACE_REJECTED",
    "CONTROL_WORKSPACE_STALE",
    "ControlWorkspaceSelection",
    "ControlWorkspaceUpdate",
    "create_control_workspace",
    "put_control_entry",
    "remove_control_entry",
    "select_control_entries",
]
