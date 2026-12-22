"""Pure helpers for least-privilege two-way inter-role communication links.

Links are built exclusively from explicit per-capsule visibility grants
identified by the ``connect-`` grant_id prefix, so disconnecting never
disturbs parent/child reciprocal messaging, user grants, or unrelated grants.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

CONNECT_GRANT_PREFIX = "connect-"
ROLE_LINK_PRESETS: dict[str, tuple[str, ...]] = {
    "message": ("send_messages",),
    "message_read": ("send_messages", "read_content"),
    "message_read_archive": ("send_messages", "read_content", "archive_export"),
}
ROLE_LINK_PRESET_LABELS: dict[str, str] = {
    "message": "Message only",
    "message_read": "Message and read",
    "message_read_archive": "Message, read and archive",
}


def ordered_pair(capsule_a: str, capsule_b: str) -> tuple[str, str]:
    """Return canonical sorted (lo, hi) pair, refusing self-links."""
    if not isinstance(capsule_a, str) or not capsule_a.strip():
        raise ValueError("capsule_a must be a non-empty capsule ID")
    if not isinstance(capsule_b, str) or not capsule_b.strip():
        raise ValueError("capsule_b must be a non-empty capsule ID")
    if capsule_a == capsule_b:
        raise ValueError("Cannot connect a role to itself")
    return (capsule_a, capsule_b) if capsule_a < capsule_b else (capsule_b, capsule_a)


def permissions_for_preset(preset: str) -> tuple[str, ...]:
    """Return the exact least-privilege permission tuple for a preset."""
    if not isinstance(preset, str) or preset not in ROLE_LINK_PRESETS:
        raise ValueError(
            f"Unsupported role link preset; choose one of {', '.join(ROLE_LINK_PRESETS)}"
        )
    return ROLE_LINK_PRESETS[preset]


def preset_for_permissions(permissions: Iterable[str]) -> str:
    """Identify the preset name matching a permission set, or 'custom'."""
    perm_set = frozenset(permissions)
    for name, expected in ROLE_LINK_PRESETS.items():
        if perm_set == frozenset(expected):
            return name
    return "custom"


def connect_grant_id(
    capsule_a: str,
    capsule_b: str,
    *,
    subject_capsule_id: str,
    grantee_id: str,
    preset: str,
) -> str:
    """Deterministic grant ID for one leg of a two-way connect_roles link."""
    lo, hi = ordered_pair(capsule_a, capsule_b)
    permissions_for_preset(preset)
    raw = f"{lo}|{hi}|{subject_capsule_id}|{grantee_id}|{preset}".encode("utf-8")
    return CONNECT_GRANT_PREFIX + hashlib.sha256(raw).hexdigest()[:32]


def is_connect_grant_id(grant_id: str) -> bool:
    return isinstance(grant_id, str) and grant_id.startswith(CONNECT_GRANT_PREFIX)


def summarize_role_links(
    snapshot: Any,
    *,
    capsule_id: str | None = None,
    readable_capsule_ids: frozenset[str] | None = None,
    now_ns: int | None = None,
) -> dict[str, Any]:
    """Summarize live inter-role connect links (never exposes message content)."""
    by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for grant in snapshot.grants:
        if not grant.active:
            continue
        if now_ns is not None and grant.expires_at_ns is not None and now_ns >= grant.expires_at_ns:
            continue
        if grant.grantee_kind != "capsule" or grant.scope_kind != "capsule":
            continue
        if grant.scope_id != grant.subject_capsule_id:
            continue
        if grant.subject_capsule_id == grant.grantee_id:
            continue
        if not is_connect_grant_id(grant.grant_id) and "send_messages" not in grant.permissions:
            continue
        if readable_capsule_ids is not None and (
            grant.subject_capsule_id not in readable_capsule_ids
            and grant.grantee_id not in readable_capsule_ids
        ):
            continue
        lo, hi = ordered_pair(grant.subject_capsule_id, grant.grantee_id)
        if capsule_id is not None and capsule_id not in (lo, hi):
            continue
        entry = by_pair.setdefault(
            (lo, hi),
            {
                "pair": [lo, hi],
                "connect_grant_ids": [],
                "lo_to_hi": set(),
                "hi_to_lo": set(),
                "managed_by_connect": False,
            },
        )
        if is_connect_grant_id(grant.grant_id):
            entry["connect_grant_ids"].append(grant.grant_id)
            entry["managed_by_connect"] = True
        # When subject=hi, grantee=lo, lo can act on hi (lo -> hi)
        if grant.grantee_id == lo and grant.subject_capsule_id == hi:
            entry["lo_to_hi"].update(grant.permissions)
        elif grant.grantee_id == hi and grant.subject_capsule_id == lo:
            entry["hi_to_lo"].update(grant.permissions)

    links: list[dict[str, Any]] = []
    for (lo, hi) in sorted(by_pair):
        row = by_pair[(lo, hi)]
        lo_perms = sorted(row["lo_to_hi"])
        hi_perms = sorted(row["hi_to_lo"])
        direction = "two_way" if (lo_perms and hi_perms) else "one_way"
        preset = (
            preset_for_permissions(lo_perms)
            if lo_perms == hi_perms and lo_perms
            else "custom"
        )
        links.append({
            "pair": [lo, hi],
            "direction": direction,
            "preset": preset,
            "managed_by_connect": row["managed_by_connect"],
            "grant_ids": sorted(row["connect_grant_ids"]),
            "permissions": {
                f"{lo}->{hi}": lo_perms,
                f"{hi}->{lo}": hi_perms,
            },
        })
    return {
        "schema_version": 1,
        "graph_revision": snapshot.revision,
        "presets": {k: list(v) for k, v in ROLE_LINK_PRESETS.items()},
        "links": links,
    }


def validate_role_link_payload(payload: Mapping[str, Any], *, require_preset: bool) -> dict[str, Any]:
    """Validate connect_roles / disconnect_roles fields strictly."""
    capsule_a = payload.get("capsule_a")
    capsule_b = payload.get("capsule_b")
    ordered_pair(capsule_a, capsule_b)
    result = {"capsule_a": capsule_a, "capsule_b": capsule_b}
    if require_preset:
        preset = payload.get("preset", "message")
        permissions_for_preset(preset)
        result["preset"] = preset
    return result
