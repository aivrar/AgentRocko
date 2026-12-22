"""Canonical permission blend presets, diff helper, and plan_hash binding
shared by chat Approval Cards, harness_save, and standing autonomous grants."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

PERMISSION_BLEND_SCHEMA_VERSION = 1

# Named permission blends a user can request in chat ("set strict / blended / full_auto_free_reign").
# full_auto_free_reign sets full_auto_never_asks='UNLOCK' (a PERSON_ONLY_SETTINGS key), so it always
# requires an explicit person-approved Approval Card bound to expected_plan_hash.
PERMISSION_BLENDS: dict[str, dict[str, Any]] = {
    "strict": {
        "label": "Strict (ask before actions)",
        "orchestrator_level_default": "ask",
        "ask_before_raising_level": True,
        "full_auto_skip_stops": [],
        "full_auto_never_asks": None,
    },
    "blended": {
        "label": "Blended (ask only for risky actions)",
        "orchestrator_level_default": "ask_risky",
        "ask_before_raising_level": True,
        "full_auto_skip_stops": ["research"],
        "full_auto_never_asks": None,
    },
    "full_auto_free_reign": {
        "label": "Full auto free reign (never asks)",
        "orchestrator_level_default": "full_auto",
        "ask_before_raising_level": False,
        "full_auto_skip_stops": [
            "folder_access",
            "research",
            "runtime_stops",
            "workspace_edits",
            "write_back",
        ],
        "full_auto_never_asks": "UNLOCK",
    },
}

# Intentional parity exceptions: raw secret/token/account-auth surfaces stay strictly UI-only
# so language models never receive, import, or handle raw credentials.
PARITY_INTENTIONAL_UI_ONLY_SURFACES: tuple[str, ...] = (
    "hugging_face_access.require_local_ui",
    "connector_application_services._require_local_ui",
    "native_cli_auth_service._local_owner",
    "endpoint_key_intake.import_chat_keys",
)


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def apply_permission_blend(
    base_settings: Mapping[str, Any],
    blend_name: str,
    *,
    orchestrator_overrides: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return a copy of base_settings with a named permission blend applied."""
    if not isinstance(blend_name, str) or blend_name not in PERMISSION_BLENDS:
        raise ValueError(
            f"Unsupported permission blend; choose one of {', '.join(sorted(PERMISSION_BLENDS))}"
        )
    spec = PERMISSION_BLENDS[blend_name]
    merged = dict(base_settings)
    merged["orchestrator_level_default"] = spec["orchestrator_level_default"]
    merged["ask_before_raising_level"] = spec["ask_before_raising_level"]
    merged["full_auto_skip_stops"] = list(spec["full_auto_skip_stops"])
    if spec["full_auto_never_asks"] is None:
        merged.pop("full_auto_never_asks", None)
    else:
        merged["full_auto_never_asks"] = spec["full_auto_never_asks"]
    if orchestrator_overrides:
        levels = dict(merged.get("orchestrator_levels") or {})
        for capsule_id, level in orchestrator_overrides.items():
            levels[str(capsule_id)] = str(level)
        merged["orchestrator_levels"] = levels
    return merged


def permission_blend_diff(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> dict[str, Any]:
    """Single-source-of-truth diff between before and after permission/harness settings."""
    from .harness_settings import person_only_changes

    person_only_keys = list(person_only_changes(before, after))
    old_levels = dict(before.get("orchestrator_levels") or {})
    new_levels = dict(after.get("orchestrator_levels") or {})
    level_changes: dict[str, dict[str, Any]] = {}
    for cid in sorted(set(old_levels) | set(new_levels)):
        if old_levels.get(cid) != new_levels.get(cid):
            level_changes[cid] = {"before": old_levels.get(cid), "after": new_levels.get(cid)}
    default_changed = before.get("orchestrator_level_default") != after.get("orchestrator_level_default")
    confirm_before = before.get("ask_before_raising_level") is True
    confirm_after = after.get("ask_before_raising_level") is True
    confirm_changed = confirm_before != confirm_after
    stops_before = sorted(before.get("full_auto_skip_stops") or ())
    stops_after = sorted(after.get("full_auto_skip_stops") or ())
    never_before = before.get("full_auto_never_asks") == "UNLOCK"
    never_after = after.get("full_auto_never_asks") == "UNLOCK"
    return {
        "schema_version": PERMISSION_BLEND_SCHEMA_VERSION,
        "person_only_keys": person_only_keys,
        "level_changes": level_changes,
        "default_level": {
            "changed": default_changed,
            "before": before.get("orchestrator_level_default"),
            "after": after.get("orchestrator_level_default"),
        },
        "confirm_changes": {
            "changed": confirm_changed,
            "before": confirm_before,
            "after": confirm_after,
        },
        "stop_changes": {
            "changed": stops_before != stops_after or never_before != never_after,
            "skip_stops_before": stops_before,
            "skip_stops_after": stops_after,
            "never_asks_before": never_before,
            "never_asks_after": never_after,
        },
        "requires_approval_card": bool(person_only_keys or confirm_changed or level_changes or default_changed),
    }


def settings_plan_hash(
    *,
    expected_revision: int,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> str:
    """Canonical SHA-256 binding expected_revision and the exact settings diff."""
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected_revision must be a nonnegative integer")
    changed_fields: dict[str, dict[str, Any]] = {}
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            changed_fields[key] = {"before": before.get(key), "after": after.get(key)}
    return _canonical_hash({
        "kind": "harness_settings_plan",
        "schema_version": PERMISSION_BLEND_SCHEMA_VERSION,
        "expected_revision": expected_revision,
        "diff": permission_blend_diff(before, after),
        "changed_fields": changed_fields,
    })


def standing_grant_plan_hash(
    *,
    capsule_id: str,
    max_daily_effects: int,
    max_effects_per_wake: int | None,
    lifetime_seconds: int | None,
    expires_at_ns: int | None,
    allowed_trigger_kinds: Sequence[str],
    allowed_sender_ids: Sequence[str],
    allowed_tools: Sequence[str],
    note: str = "",
) -> str:
    """Canonical SHA-256 binding every parameter of a standing autonomous grant card."""
    return _canonical_hash({
        "kind": "standing_autonomous_grant_plan",
        "schema_version": PERMISSION_BLEND_SCHEMA_VERSION,
        "capsule_id": str(capsule_id),
        "max_daily_effects": max_daily_effects,
        "max_effects_per_wake": max_effects_per_wake,
        "lifetime_seconds": lifetime_seconds,
        "expires_at_ns": expires_at_ns,
        "allowed_trigger_kinds": sorted(str(v) for v in allowed_trigger_kinds),
        "allowed_sender_ids": sorted(str(v) for v in allowed_sender_ids),
        "allowed_tools": sorted(str(v) for v in allowed_tools),
        "note": str(note),
    })
