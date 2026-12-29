"""Operator-approved, revocable standing autonomous execution grants.

Standing grants allow an explicit local operator to authorize one orchestrator
capsule (Master Rocko or a sub-orchestrator) to execute bounded, safe actions
during host-delivered ``mailbox.wake`` turns (from scheduled assignments or
graph-authorized inter-agent messages) without requiring an interactive user
message on each wake.

Security invariants:
- Only the local operator (never an agent or remote caller) may create or revoke
  a standing grant.
- Incoming mailbox message text NEVER carries execution authority.
- Standing grants use a dedicated narrow action allowlist (never inheriting the
  broad Full auto table for shared media/workspace/VME/self-build/connection
  resources). Person-only tools and actions are ALWAYS refused.
- Typed coordination actions (``create``, ``create_workflow``, ``run_workflow``,
  ``control_workflow``) invoked from a ``mailbox_wake`` root MUST pass through
  this standing authority as well.
- Every effect is bounded by an expiry timestamp, a rolling 24-hour action cap,
  a per-wake-turn action cap, and optional trigger-kind, sender, and tool
  allowlists, and can be revoked immediately with serialized preparation guards.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
import hashlib
import re
import threading
import time
from typing import Any

from .contract_spine.json_value import thaw_json_value
from .harness_event_store import (
    HarnessEventSpec,
    HarnessExecutionLeaseUnavailable,
    session_stream_id,
)
from .mailbox_wake_notice import WAKE_ORIGIN
from .mediated_tool_contracts import (
    MediatedToolActionLimitReached,
    MediatedToolApproval,
    MediatedToolGrantRefused,
    _canonical_json,
)
from .task_workspace_authorization import _local_user


STANDING_GRANT_EVENT = "standing.execution.granted"
STANDING_REVOKE_EVENT = "standing.execution.revoked"
STANDING_RESERVE_EVENT = "standing.execution.effect_reserved"

STANDING_COMMAND_PREFIX = "host.standing."

MIN_STANDING_LIFETIME_SECONDS = 60
DEFAULT_STANDING_LIFETIME_SECONDS = 30 * 86_400
MAX_STANDING_LIFETIME_SECONDS = 365 * 86_400
ROLLING_DAY_SECONDS = 86_400

DEFAULT_MAX_DAILY_EFFECTS = 50
MAX_STANDING_DAILY_EFFECTS = 500
DEFAULT_MAX_WAKE_EFFECTS = 16
MAX_STANDING_WAKE_EFFECTS = 64
MAX_STANDING_GRANTS_PER_CAPSULE = 16
MAX_ALLOWLIST_ITEMS = 64

LEASE_WAIT_SECONDS = 2.0
LEASE_POLL_SECONDS = 0.01

STANDING_TRIGGER_KINDS = frozenset({"schedule", "agent", "user_chat"})
STANDING_ELIGIBLE_CAPSULE_KINDS = frozenset({"master_orchestrator", "sub_orchestrator"})
STANDING_ELIGIBLE_CAPSULE_STATES = frozenset({"active", "waiting"})

STANDING_FORBIDDEN_TOOLS = frozenset({
    "application.self_build.application_update",
    "application.self_build.application_restart",
    "application.updates.apply",
    "application.runtime.restart",
    "application.settings.manage",
})
STANDING_SAFE_ORCHESTRATOR_ACTIONS = frozenset({
    "create",
    "create_team",
    "update_team",
    "create_goal",
    "goal_transition",
    "update_goal",
    "create_schedule",
    "update_schedule",
    "create_workflow",
    "run_workflow",
    "message",
    "message_transition",
    "model_select",
    "memory_save",
    "capture_skill_candidate",
})
STANDING_COORDINATION_ACTIONS = frozenset({
    "create",
    "create_workflow",
    "run_workflow",
    "control_workflow",
})
STANDING_SAFE_WORKFLOW_CONTROLS = frozenset({
    "pause",
    "resume",
    "cancel",
})
STANDING_HUB_READ_ACTIONS = frozenset({
    "credential_status",
    "status",
    "search",
    "info",
    "model_card",
    "downloads",
    "inventory",
    "download_review",
    "url_review",
})
STANDING_UPSTREAM_ISSUE_ACTIONS = frozenset({
    "github.comment_issue",
    "github.update_issue",
})
STANDING_UPSTREAM_CONNECTOR_ACTIONS = frozenset({
    "github.contribute_upstream_fix",
    "github.report_upstream_bug",
    "github.comment_discussion",
}) | STANDING_UPSTREAM_ISSUE_ACTIONS
STANDING_BROWSER_UNRESTRICTED_ACTIONS = frozenset({
    "session.open",
    "session.close",
    "navigate",
    "snapshot",
    "screenshot",
    "video.export",
    "interact",
    "download",
    "extract_html",
    "journal",
})
STANDING_ALLOWED_ACTIONS: Mapping[str, frozenset[str]] = {
    "application.orchestrators.manage": STANDING_SAFE_ORCHESTRATOR_ACTIONS,
    "application.orchestrators.create": frozenset({"create"}),
    "application.orchestrators.create_workflow": frozenset({"create_workflow"}),
    "application.orchestrators.run_workflow": frozenset({"run_workflow"}),
    "application.orchestrators.control_workflow": frozenset({"control_workflow"}),
    "application.orchestrators.memory_save": frozenset({"memory_save"}),
    "application.orchestrators.capture_skill_candidate": frozenset({"capture_skill_candidate"}),
    "application.models.hub.read": STANDING_HUB_READ_ACTIONS,
    "application.browser.control.effects": frozenset({"vision.describe"}) | STANDING_BROWSER_UNRESTRICTED_ACTIONS,
    "application.connectors.invoke.effects": STANDING_UPSTREAM_CONNECTOR_ACTIONS,
}

_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_TOOL_ALLOW_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value, name="standing autonomous grant")).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _refuse(condition: bool, message: str) -> None:
    if not condition:
        raise MediatedToolGrantRefused(message)


def _validate_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValueError(f"{field} must be a valid bounded identifier")
    return value


def _validate_str_list(
    value: Any,
    field: str,
    *,
    pattern: re.Pattern[str] = _ID_RE,
    allowed: frozenset[str] | None = None,
    require_nonempty: bool = False,
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{field} must be a list of strings")
    items: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str) or not pattern.fullmatch(raw):
            raise ValueError(f"{field} contains an invalid entry")
        if allowed is not None and raw not in allowed:
            raise ValueError(f"{field} contains unsupported value: {raw}")
        if raw not in seen:
            seen.add(raw)
            items.append(raw)
    if require_nonempty and not items:
        raise ValueError(f"{field} must not be empty")
    if len(items) > MAX_ALLOWLIST_ITEMS:
        raise ValueError(f"{field} exceeds its item limit")
    return tuple(sorted(items))


def _validate_int(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
    return value


def _validate_allowed_tools(tools: Sequence[str]) -> tuple[str, ...]:
    validated = _validate_str_list(tools, "allowed_tools", pattern=_TOOL_ALLOW_RE)
    for tool_spec in validated:
        parts = tool_spec.split(":", 1)
        tool_name = parts[0]
        action_name = parts[1] if len(parts) == 2 else None
        if tool_name in STANDING_FORBIDDEN_TOOLS:
            raise ValueError(f"Standing grants cannot authorize person-only tool: {tool_name}")
        allowed_actions = STANDING_ALLOWED_ACTIONS.get(tool_name)
        if allowed_actions is None:
            raise ValueError(f"Standing grants do not support tool: {tool_name}")
        if action_name is not None and action_name not in allowed_actions:
            raise ValueError(f"Standing grants do not support action: {tool_spec}")
    return validated


class StandingAutonomousGrantAuthority:
    """Durable event-sourced standing autonomous grant authority per orchestrator capsule."""

    def __init__(self, task_authority: Any) -> None:
        self.task_authority = task_authority
        self.fabric = task_authority.fabric
        self.store = task_authority.store
        self._cache_lock = threading.Lock()
        # Per-stream incremental replay cache: stream_id -> {"capsule_id", "last_seq", "grants"}
        self._stream_cache: dict[str, dict[str, Any]] = {}
        # Single-flight scan locks per stream so concurrent chat / grant / wake reads coalesce instead of rescanning SQLite in parallel.
        self._stream_scan_locks: dict[str, threading.Lock] = {}

    @staticmethod
    def _lease_key(capsule_id: str) -> str:
        return f"{STANDING_COMMAND_PREFIX}lease.{_hash([capsule_id])}"

    @staticmethod
    def _grant_correlation(capsule_id: str, grant_id: str) -> str:
        return f"{STANDING_COMMAND_PREFIX}corr.{_hash([capsule_id, grant_id])}"

    @staticmethod
    def _grant_command_id(capsule_id: str, grant_id: str) -> str:
        return f"{STANDING_COMMAND_PREFIX}grant.{_hash([capsule_id, grant_id])}"

    @staticmethod
    def _revoke_command_id(capsule_id: str, grant_id: str, grant_event_hash: str) -> str:
        return f"{STANDING_COMMAND_PREFIX}revoke.{_hash([capsule_id, grant_id, grant_event_hash])}"

    @staticmethod
    def _reserve_command_id(capsule_id: str, grant_id: str, invocation_key: str) -> str:
        return f"{STANDING_COMMAND_PREFIX}reserve.{_hash([capsule_id, grant_id, invocation_key])}"

    @contextmanager
    def _acquire_lease(self, capsule_id: str):
        """Acquire the per-capsule standing lease with bounded retry on routine contention."""
        key = self._lease_key(capsule_id)
        deadline = time.monotonic() + LEASE_WAIT_SECONDS
        while True:
            try:
                cm = self.store.acquire_execution_lease(key)
                cm.__enter__()
                break
            except HarnessExecutionLeaseUnavailable:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(LEASE_POLL_SECONDS)
        try:
            yield
        finally:
            cm.__exit__(None, None, None)

    def _read_capsule_standing_events(self, capsule: Any) -> dict[str, dict[str, Any]]:
        """Incrementally reconstruct standing grants, revocations, and reservations on capsule.session."""
        stream_id = session_stream_id(capsule.session)
        read_head = getattr(self.store, "read_stream_head", None)

        def _current_head_seq() -> int:
            if callable(read_head):
                head = read_head(stream_id)
                if head is not None:
                    return int(head[0]) if isinstance(head, tuple) else int(head.sequence)
            return 0

        def _clone_grants(source: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
            return {
                gid: {
                    "event": entry["event"],
                    "payload": entry["payload"],
                    "revoked_event": entry["revoked_event"],
                    "reservations": list(entry["reservations"]),
                }
                for gid, entry in source.items()
            }

        head_seq = _current_head_seq()
        with self._cache_lock:
            cached = self._stream_cache.get(stream_id)
            if (
                cached is not None
                and cached["capsule_id"] == capsule.capsule_id
                and head_seq > 0
                and cached["last_seq"] >= head_seq
            ):
                return _clone_grants(cached["grants"])
            scan_lock = self._stream_scan_locks.get(stream_id)
            if scan_lock is None:
                scan_lock = threading.Lock()
                self._stream_scan_locks[stream_id] = scan_lock

        with scan_lock:
            head_seq = _current_head_seq()
            with self._cache_lock:
                cached = self._stream_cache.get(stream_id)
                if (
                    cached is not None
                    and cached["capsule_id"] == capsule.capsule_id
                    and head_seq > 0
                    and cached["last_seq"] >= head_seq
                ):
                    return _clone_grants(cached["grants"])
                if (
                    cached is not None
                    and cached["capsule_id"] == capsule.capsule_id
                    and cached["last_seq"] <= head_seq
                ):
                    start_after = cached["last_seq"]
                    grants = _clone_grants(cached["grants"])
                else:
                    start_after = 0
                    grants = {}

            def _scan(event_type: str, after_seq: int) -> list[Any]:
                collected: list[Any] = []
                cursor = after_seq
                while True:
                    page = self.store.read_stream_events_by_type(
                        stream_id,
                        event_type,
                        after_sequence=cursor,
                        limit=500,
                        newest=False,
                    )
                    if not page:
                        break
                    collected.extend(page)
                    if len(page) < 500:
                        break
                    cursor = page[-1].sequence
                return collected

            max_seen = start_after
            new_grants = _scan(STANDING_GRANT_EVENT, start_after)
            new_revokes = _scan(STANDING_REVOKE_EVENT, start_after)
            new_reserves = _scan(STANDING_RESERVE_EVENT, start_after)
            if head_seq > 0:
                new_grants = [ev for ev in new_grants if ev.sequence <= head_seq]
                new_revokes = [ev for ev in new_revokes if ev.sequence <= head_seq]
                new_reserves = [ev for ev in new_reserves if ev.sequence <= head_seq]

            for ev in new_grants:
                max_seen = max(max_seen, ev.sequence)
                payload = thaw_json_value(ev.payload)
                if not isinstance(payload, dict):
                    continue
                gid = payload.get("grant_id")
                if not isinstance(gid, str) or payload.get("capsule_id") != capsule.capsule_id:
                    continue
                if gid not in grants:
                    grants[gid] = {
                        "event": ev,
                        "payload": payload,
                        "revoked_event": None,
                        "reservations": [],
                    }
            for ev in new_revokes:
                max_seen = max(max_seen, ev.sequence)
                payload = thaw_json_value(ev.payload)
                if not isinstance(payload, dict) or payload.get("capsule_id") != capsule.capsule_id:
                    continue
                gid = payload.get("grant_id")
                entry = grants.get(gid) if isinstance(gid, str) else None
                if entry is not None and entry["revoked_event"] is None:
                    entry["revoked_event"] = ev
            for ev in new_reserves:
                max_seen = max(max_seen, ev.sequence)
                payload = thaw_json_value(ev.payload)
                if not isinstance(payload, dict) or payload.get("capsule_id") != capsule.capsule_id:
                    continue
                gid = payload.get("grant_id")
                entry = grants.get(gid) if isinstance(gid, str) else None
                if entry is not None:
                    entry["reservations"].append(ev)

            new_watermark = max(head_seq, max_seen)
            with self._cache_lock:
                current = self._stream_cache.get(stream_id)
                if (
                    current is None
                    or current["capsule_id"] != capsule.capsule_id
                    or new_watermark >= current["last_seq"]
                ):
                    self._stream_cache[stream_id] = {
                        "capsule_id": capsule.capsule_id,
                        "last_seq": new_watermark,
                        "grants": _clone_grants(grants),
                    }
            return grants

    @staticmethod
    def _project_grant(
        entry: Mapping[str, Any],
        *,
        now_ns: int,
        capsule_active: bool = True,
    ) -> dict[str, Any]:
        ev = entry["event"]
        payload = entry["payload"]
        revoked_ev = entry["revoked_event"]
        reservations = entry["reservations"]
        day_cutoff_ns = max(0, now_ns - ROLLING_DAY_SECONDS * 1_000_000_000)
        daily_used = sum(
            1
            for row in reservations
            if int(row.payload.get("reserved_at_ns", 0)) >= day_cutoff_ns
        )
        max_daily = int(payload["max_daily_effects"])
        if revoked_ev is not None:
            status = "revoked"
        elif now_ns >= int(payload["expires_at_ns"]):
            status = "expired"
        elif not capsule_active:
            status = "inactive_capsule"
        else:
            status = "active"
        return {
            "schema_version": 1,
            "grant_id": payload["grant_id"],
            "capsule_id": payload["capsule_id"],
            "status": status,
            "policy_version": int(payload["policy_version"]),
            "granted_by": payload["granted_by"],
            "granted_at_ns": int(payload["granted_at_ns"]),
            "expires_at_ns": int(payload["expires_at_ns"]),
            "revoked_at_ns": (
                None if revoked_ev is None else int(revoked_ev.payload.get("revoked_at_ns", 0))
            ),
            "revoked_by": (
                None if revoked_ev is None else revoked_ev.payload.get("revoked_by")
            ),
            "max_daily_effects": max_daily,
            "max_effects_per_wake": int(payload["max_effects_per_wake"]),
            "daily_effects_used": daily_used,
            "daily_effects_remaining": max(0, max_daily - daily_used),
            "total_effects_used": len(reservations),
            "allowed_trigger_kinds": list(payload["allowed_trigger_kinds"]),
            "allowed_sender_ids": list(payload["allowed_sender_ids"]),
            "allowed_tools": list(payload["allowed_tools"]),
            "note": payload.get("note", ""),
            "source": {
                "stream_id": ev.stream_id,
                "event_id": ev.event_id,
                "event_hash": ev.event_hash,
            },
        }

    def grant_from_card(
        self,
        principal: Any,
        *,
        approval: Any,
        capsule_id: str,
        grant_id: str | None = None,
        max_daily_effects: int = DEFAULT_MAX_DAILY_EFFECTS,
        max_effects_per_wake: int | None = None,
        lifetime_seconds: int | None = None,
        expires_at_ns: int | None = None,
        allowed_trigger_kinds: Sequence[str] = ("schedule", "agent"),
        allowed_sender_ids: Sequence[str] = (),
        allowed_tools: Sequence[str] = (),
        note: str = "",
        command_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a standing autonomous grant from an explicit person-approved chat Approval Card.

        Requires local_ui_approved=True, no task_grant, and expected_plan_hash equal to the
        canonical hash of all grant parameters. Mailbox-wake or unapproved callers are refused.
        """
        from .permission_blend_plan import standing_grant_plan_hash

        if getattr(approval, "local_ui_approved", False) is not True:
            raise PermissionError("Standing autonomous grant creation requires a person-approved Approval Card")
        if getattr(approval, "task_grant", None) is not None:
            raise PermissionError("A task grant cannot approve a standing autonomous grant")
        expected_hash = getattr(approval, "expected_plan_hash", None)
        computed = standing_grant_plan_hash(
            capsule_id=capsule_id,
            max_daily_effects=max_daily_effects,
            max_effects_per_wake=max_effects_per_wake,
            lifetime_seconds=lifetime_seconds,
            expires_at_ns=expires_at_ns,
            allowed_trigger_kinds=allowed_trigger_kinds,
            allowed_sender_ids=allowed_sender_ids,
            allowed_tools=allowed_tools,
            note=note,
        )
        if not isinstance(expected_hash, str) or expected_hash != computed:
            raise PermissionError("Standing autonomous grant plan_hash mismatch; review and approve the updated card")
        # Delegate through an explicit local-operator principal bound to the person's card approval.
        from .application_services import ApplicationPrincipal

        card_principal = (
            principal
            if getattr(principal, "principal_id", "").startswith("first-party-ui:")
            else ApplicationPrincipal.internal("first-party-ui:approved-card", ("orchestrators:manage",))
        )
        return self.grant(
            card_principal,
            capsule_id=capsule_id,
            grant_id=grant_id,
            max_daily_effects=max_daily_effects,
            max_effects_per_wake=max_effects_per_wake,
            lifetime_seconds=lifetime_seconds,
            expires_at_ns=expires_at_ns,
            allowed_trigger_kinds=allowed_trigger_kinds,
            allowed_sender_ids=allowed_sender_ids,
            allowed_tools=allowed_tools,
            note=note,
            command_id=command_id,
        )

    def grant(
        self,
        principal: Any,
        *,
        capsule_id: str,
        grant_id: str | None = None,
        max_daily_effects: int = DEFAULT_MAX_DAILY_EFFECTS,
        max_effects_per_wake: int | None = None,
        lifetime_seconds: int | None = None,
        expires_at_ns: int | None = None,
        allowed_trigger_kinds: Sequence[str] = ("schedule", "agent"),
        allowed_sender_ids: Sequence[str] = (),
        allowed_tools: Sequence[str] = (),
        note: str = "",
        command_id: str | None = None,
    ) -> dict[str, Any]:
        """Create one operator-approved revocable standing autonomous grant for a capsule."""
        _local_user(principal)
        capsule_id = _validate_id(capsule_id, "capsule_id")
        self.fabric.require_capsule_permission(
            principal_id=principal.principal_id,
            capsule_id=capsule_id,
            permission="publish_content",
        )

        max_daily = _validate_int(
            max_daily_effects,
            "max_daily_effects",
            minimum=1,
            maximum=MAX_STANDING_DAILY_EFFECTS,
        )
        effective_max_wake = (
            min(DEFAULT_MAX_WAKE_EFFECTS, max_daily)
            if max_effects_per_wake is None
            else _validate_int(
                max_effects_per_wake,
                "max_effects_per_wake",
                minimum=1,
                maximum=min(MAX_STANDING_WAKE_EFFECTS, max_daily),
            )
        )
        triggers = _validate_str_list(
            allowed_trigger_kinds,
            "allowed_trigger_kinds",
            allowed=STANDING_TRIGGER_KINDS,
            require_nonempty=True,
        )
        senders = _validate_str_list(allowed_sender_ids, "allowed_sender_ids")
        tools = _validate_allowed_tools(allowed_tools)
        if not isinstance(note, str) or len(note.encode("utf-8")) > 256:
            raise ValueError("note must be a string up to 256 UTF-8 bytes")

        if expires_at_ns is not None and lifetime_seconds is not None:
            raise ValueError("Specify either expires_at_ns or lifetime_seconds, not both")
        req_expires_at_ns: int | None = None
        req_lifetime_seconds: int | None = None
        if expires_at_ns is not None:
            if isinstance(expires_at_ns, bool) or not isinstance(expires_at_ns, int) or expires_at_ns <= 0:
                raise ValueError("expires_at_ns must be a positive integer")
            req_expires_at_ns = expires_at_ns
        else:
            req_lifetime_seconds = (
                DEFAULT_STANDING_LIFETIME_SECONDS
                if lifetime_seconds is None
                else _validate_int(
                    lifetime_seconds,
                    "lifetime_seconds",
                    minimum=MIN_STANDING_LIFETIME_SECONDS,
                    maximum=MAX_STANDING_LIFETIME_SECONDS,
                )
            )

        operator_command_id = _validate_id(command_id, "command_id") if command_id is not None else None
        if grant_id is None:
            if operator_command_id is not None:
                effective_grant_id = "standing-" + _hash(["cmd", capsule_id, operator_command_id])[:32]
            else:
                effective_grant_id = "standing-" + _hash(
                    ["auto", capsule_id, time.time_ns(), max_daily, effective_max_wake, list(triggers)]
                )[:32]
        else:
            effective_grant_id = _validate_id(grant_id, "grant_id")

        request_spec = {
            "schema_version": 1,
            "grant_id": effective_grant_id,
            "capsule_id": capsule_id,
            "granted_by": principal.principal_id,
            "max_daily_effects": max_daily,
            "max_effects_per_wake": effective_max_wake,
            "requested_lifetime_seconds": req_lifetime_seconds,
            "requested_expires_at_ns": req_expires_at_ns,
            "allowed_trigger_kinds": list(triggers),
            "allowed_sender_ids": list(senders),
            "allowed_tools": list(tools),
            "note": note,
            "operator_command_id": operator_command_id,
        }
        request_fingerprint = _hash(request_spec)

        from .task_execution_authorization import _POLICY_VERSION

        # Fence against concurrent retirement/archival while creating the grant.
        admit = getattr(self.fabric, "_admit_capsules", None)
        admit_cm = admit((capsule_id,)) if callable(admit) else contextmanager(lambda: (yield))()
        with admit_cm:
            with self._acquire_lease(capsule_id):
                capsule = self.fabric._chat_capsule(capsule_id)
                if (
                    capsule.capsule_kind not in STANDING_ELIGIBLE_CAPSULE_KINDS
                    or capsule.status not in STANDING_ELIGIBLE_CAPSULE_STATES
                ):
                    raise ValueError("Standing autonomous grants require an active orchestrator capsule")
                self.fabric.harness.runtime._ensure_session(capsule.session, policy_only=True)
                stream_id = session_stream_id(capsule.session)
                existing = self._read_capsule_standing_events(capsule)
                now_ns = max(time.time_ns(), 1)

                # Check exact idempotent retry BEFORE moving time-window validation.
                if operator_command_id is not None:
                    for entry in existing.values():
                        if entry["payload"].get("operator_command_id") == operator_command_id:
                            _require(
                                entry["payload"].get("grant_id") == effective_grant_id
                                and entry["payload"].get("request_fingerprint") == request_fingerprint,
                                "Standing command_id already used with different parameters",
                            )
                            return self._project_grant(entry, now_ns=now_ns, capsule_active=True)

                if effective_grant_id in existing:
                    saved = existing[effective_grant_id]
                    _require(
                        saved["payload"].get("request_fingerprint") == request_fingerprint,
                        "Standing grant ID already exists with different parameters",
                    )
                    return self._project_grant(saved, now_ns=now_ns, capsule_active=True)

                if req_expires_at_ns is not None:
                    expires_ns = _validate_int(
                        req_expires_at_ns,
                        "expires_at_ns",
                        minimum=now_ns + MIN_STANDING_LIFETIME_SECONDS * 1_000_000_000,
                        maximum=now_ns + MAX_STANDING_LIFETIME_SECONDS * 1_000_000_000,
                    )
                else:
                    assert req_lifetime_seconds is not None
                    expires_ns = now_ns + req_lifetime_seconds * 1_000_000_000

                active_count = sum(
                    1
                    for entry in existing.values()
                    if entry["revoked_event"] is None
                    and int(entry["payload"]["expires_at_ns"]) > now_ns
                )
                if active_count >= MAX_STANDING_GRANTS_PER_CAPSULE:
                    raise ValueError("Active standing grant limit reached for this capsule")

                payload = {
                    "schema_version": 1,
                    "policy_version": _POLICY_VERSION,
                    "grant_id": effective_grant_id,
                    "capsule_id": capsule_id,
                    "granted_by": principal.principal_id,
                    "granted_at_ns": now_ns,
                    "expires_at_ns": expires_ns,
                    "requested_lifetime_seconds": req_lifetime_seconds,
                    "requested_expires_at_ns": req_expires_at_ns,
                    "operator_command_id": operator_command_id,
                    "request_fingerprint": request_fingerprint,
                    "max_daily_effects": max_daily,
                    "max_effects_per_wake": effective_max_wake,
                    "allowed_trigger_kinds": list(triggers),
                    "allowed_sender_ids": list(senders),
                    "allowed_tools": list(tools),
                    "note": note,
                }
                correlation = self._grant_correlation(capsule_id, effective_grant_id)
                recorded = self.store.append_command(
                    command_id=self._grant_command_id(capsule_id, effective_grant_id),
                    command=payload,
                    stream_id=stream_id,
                    stream_kind="session",
                    session=capsule.session,
                    operation_id=None,
                    correlation_id=correlation,
                    events=(HarnessEventSpec(STANDING_GRANT_EVENT, payload),),
                )[0]
                return self._project_grant(
                    {
                        "event": recorded,
                        "payload": payload,
                        "revoked_event": None,
                        "reservations": [],
                    },
                    now_ns=now_ns,
                    capsule_active=True,
                )

    def revoke(
        self,
        principal: Any,
        *,
        capsule_id: str,
        grant_id: str,
        reason: str = "operator_revoked",
    ) -> dict[str, Any]:
        """Immediately revoke an existing standing autonomous grant."""
        _local_user(principal)
        capsule_id = _validate_id(capsule_id, "capsule_id")
        grant_id = _validate_id(grant_id, "grant_id")
        if not isinstance(reason, str) or not reason or len(reason.encode("utf-8")) > 256:
            raise ValueError("reason must be nonempty text up to 256 UTF-8 bytes")
        retained = getattr(self.fabric, "_retained_capsule", None)
        capsule = retained(capsule_id) if callable(retained) else self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(
            principal_id=principal.principal_id,
            capsule_id=capsule_id,
            permission="publish_content",
        )
        stream_id = session_stream_id(capsule.session)
        correlation = self._grant_correlation(capsule_id, grant_id)
        with self._acquire_lease(capsule_id):
            existing = self._read_capsule_standing_events(capsule)
            entry = existing.get(grant_id)
            if entry is None:
                raise KeyError(grant_id)
            now_ns = max(time.time_ns(), 1)
            capsule_active = capsule.status in STANDING_ELIGIBLE_CAPSULE_STATES
            if entry["revoked_event"] is not None:
                return self._project_grant(entry, now_ns=now_ns, capsule_active=capsule_active)
            revoke_payload = {
                "schema_version": 1,
                "grant_id": grant_id,
                "capsule_id": capsule_id,
                "revoked_by": principal.principal_id,
                "revoked_at_ns": now_ns,
                "reason": reason,
            }
            revoked_ev = self.store.append_command(
                command_id=self._revoke_command_id(capsule_id, grant_id, entry["event"].event_hash),
                command={
                    "grant_id": grant_id,
                    "capsule_id": capsule_id,
                    "grant_event_hash": entry["event"].event_hash,
                    "revoked_by": principal.principal_id,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=capsule.session,
                operation_id=None,
                correlation_id=correlation,
                events=(HarnessEventSpec(STANDING_REVOKE_EVENT, revoke_payload),),
            )[0]
            entry["revoked_event"] = revoked_ev
            return self._project_grant(entry, now_ns=now_ns, capsule_active=capsule_active)

    def status(
        self,
        principal: Any,
        *,
        capsule_id: str,
        include_inactive: bool = True,
    ) -> dict[str, Any]:
        """List standing autonomous grants and live daily budget usage for a capsule."""
        capsule_id = _validate_id(capsule_id, "capsule_id")
        retained = getattr(self.fabric, "_retained_capsule", None)
        capsule = retained(capsule_id) if callable(retained) else self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(
            principal_id=principal.principal_id,
            capsule_id=capsule_id,
            permission="read_content",
        )
        capsule_active = (
            capsule.capsule_kind in STANDING_ELIGIBLE_CAPSULE_KINDS
            and capsule.status in STANDING_ELIGIBLE_CAPSULE_STATES
        )
        now_ns = max(time.time_ns(), 1)
        entries = self._read_capsule_standing_events(capsule)
        projected = [
            self._project_grant(entry, now_ns=now_ns, capsule_active=capsule_active)
            for entry in sorted(
                entries.values(),
                key=lambda item: int(item["payload"]["granted_at_ns"]),
                reverse=True,
            )
        ]
        if not include_inactive:
            projected = [row for row in projected if row["status"] == "active"]
        return {
            "schema_version": 1,
            "capsule_id": capsule_id,
            "capsule_status": capsule.status,
            "active_count": sum(1 for row in projected if row["status"] == "active"),
            "grants": projected,
        }

    def _validate_wake_origin(self, origin: Mapping[str, Any]) -> tuple[Any, Any, Any]:
        """Validate canonical mailbox wake origin, active owner capsule, and non-cancelled turn."""
        if origin.get("kind") != "mailbox_wake":
            raise ValueError("Standing execution requires a mailbox_wake origin")
        retained = getattr(self.fabric, "_retained_capsule", None)
        owner = retained(origin["capsule_id"]) if callable(retained) else self.fabric._chat_capsule(origin["capsule_id"])
        if (
            owner.capsule_kind not in STANDING_ELIGIBLE_CAPSULE_KINDS
            or owner.status not in STANDING_ELIGIBLE_CAPSULE_STATES
        ):
            raise MediatedToolGrantRefused("Standing autonomous grant owner capsule is no longer active")
        wake_event = self.store.read_event(origin["stream_id"], origin["event_id"])
        _require(
            wake_event is not None
            and wake_event.event_hash == origin["event_hash"]
            and wake_event.event_type == "chat.notification.message"
            and wake_event.stream_id == session_stream_id(owner.session),
            "Standing execution origin differs from canonical mailbox wake input",
        )
        wake_corr = self.store.read_correlation(wake_event.stream_id, wake_event.correlation_id)
        if any(
            ev.event_type in {"chat.turn.cancelled", "model.execution.cancelled"}
            for ev in wake_corr
        ):
            raise MediatedToolGrantRefused("Mailbox wake turn was cancelled")
        delivery = getattr(self.fabric, "mailbox_wake_delivery", None)
        if delivery is None:
            raise MediatedToolGrantRefused("Mailbox wake authority is unavailable")
        notice = delivery.accepted_notice(wake_event)
        notice_dict = notice.as_dict()
        _require(
            notice_dict.get("origin") == WAKE_ORIGIN
            and notice_dict.get("instruction_authority") is False
            and notice_dict["wake"]["owner_capsule_id"] == owner.capsule_id
            and notice_dict["wake"]["wake_id"] == origin.get("wake_id")
            and notice.request_id == origin.get("request_id"),
            "Standing execution wake provenance mismatch",
        )
        return owner, wake_event, notice

    def _validate_user_message_origin(
        self,
        origin: Mapping[str, Any],
        *,
        root: Mapping[str, Any] | None = None,
    ) -> tuple[Any, Any]:
        """Validate canonical user_message origin, active owner capsule, and non-cancelled/non-revoked turn."""
        if origin.get("kind") != "user_message":
            raise ValueError("Standing user-chat execution requires a user_message origin")
        retained = getattr(self.fabric, "_retained_capsule", None)
        owner = retained(origin["capsule_id"]) if callable(retained) else self.fabric._chat_capsule(origin["capsule_id"])
        if (
            owner.capsule_kind not in STANDING_ELIGIBLE_CAPSULE_KINDS
            or owner.status not in STANDING_ELIGIBLE_CAPSULE_STATES
        ):
            raise MediatedToolGrantRefused("Standing autonomous grant owner capsule is no longer active")
        msg_event = self.store.read_event(origin["stream_id"], origin["event_id"])
        _require(
            msg_event is not None
            and msg_event.event_hash == origin["event_hash"]
            and msg_event.event_type == "chat.user.message"
            and msg_event.stream_id == session_stream_id(owner.session),
            "Standing execution origin differs from canonical user input",
        )
        msg_corr = self.store.read_correlation(msg_event.stream_id, msg_event.correlation_id)
        if any(
            ev.event_type in {"chat.turn.cancelled", "model.execution.cancelled"}
            for ev in msg_corr
        ):
            raise MediatedToolGrantRefused("User turn was cancelled")
        # P1-1: Never override an explicitly revoked or expired per-message task.execution.granted grant.
        from .task_execution_authorization import _REVOKE, grant_expiry

        rows = self.task_authority._records(owner, msg_event.correlation_id)
        if rows:
            if any(row.event_type == _REVOKE for row in rows):
                raise MediatedToolGrantRefused("Execution grant revoked")
            now_ns = max(time.time_ns(), 1)
            value = rows[0].payload
            if not (int(value["granted_at_ns"]) <= now_ns < grant_expiry(value, root)):
                raise MediatedToolGrantRefused("Execution grant expired")
        return owner, msg_event

    def has_any_grants(self, owner: Any) -> bool:
        """Fast cached check for whether this capsule has ever recorded a standing grant."""
        return bool(self._read_capsule_standing_events(owner))

    def has_reservation(self, owner: Any, invocation_sha256: str) -> bool:
        """Check whether an exact invocation already holds a standing reservation on this owner capsule."""
        if not isinstance(invocation_sha256, str) or not invocation_sha256:
            return False
        grants = self._read_capsule_standing_events(owner)
        entry, row = self._find_existing_reservation(grants, invocation_sha256)
        return entry is not None and row is not None

    def turn_effect_counts(self, owner: Any, turn_request_ids: Sequence[str]) -> dict[str, int]:
        """Count distinct standing reservations per user_message turn in one cached standing read."""
        wanted = {rid for rid in turn_request_ids if isinstance(rid, str) and rid}
        if not wanted:
            return {}
        grants = self._read_capsule_standing_events(owner)
        seen_by_turn: dict[str, set[str]] = {rid: set() for rid in wanted}
        for entry in grants.values():
            for row in entry["reservations"]:
                rid = row.payload.get("wake_request_id")
                if rid in seen_by_turn:
                    digest = row.payload.get("invocation_sha256")
                    if isinstance(digest, str) and digest:
                        seen_by_turn[rid].add(digest)
        return {rid: len(digests) for rid, digests in seen_by_turn.items()}

    def turn_effect_count(self, owner: Any, turn_request_id: str) -> int:
        """Count distinct standing reservations charged to one user_message turn across all grants."""
        if not isinstance(turn_request_id, str) or not turn_request_id:
            return 0
        return self.turn_effect_counts(owner, (turn_request_id,)).get(turn_request_id, 0)

    def _grant_matches_wake(
        self,
        grant_payload: Mapping[str, Any],
        wake_messages: Sequence[Mapping[str, Any]],
    ) -> bool:
        allowed_triggers = set(grant_payload.get("allowed_trigger_kinds", ()))
        allowed_senders = set(grant_payload.get("allowed_sender_ids", ()))
        if not wake_messages:
            return False
        for msg in wake_messages:
            if msg.get("sender_kind") not in allowed_triggers:
                return False
            if allowed_senders and msg.get("sender_agent_id") not in allowed_senders:
                return False
        return True

    def _workflow_matches_wake_root(
        self,
        workflow_id: Any,
        origin: Mapping[str, Any],
    ) -> bool:
        if not isinstance(workflow_id, str) or not workflow_id:
            return False
        runtime = getattr(self.task_authority, "runtime", None)
        if runtime is None:
            return False
        try:
            config = runtime.controller._journal(workflow_id).snapshot()["config"]
            target_root = runtime.delivery.journal.validate_workflow(config)
            expected_root = runtime.delivery.journal.root_id(dict(origin))
            return target_root["root_id"] == expected_root
        except Exception:
            return False

    def _message_is_non_control(self, payload: Mapping[str, Any]) -> bool:
        owner_capsule_id = payload.get("owner_capsule_id")
        message_id = payload.get("message_id")
        if (
            not isinstance(owner_capsule_id, str)
            or not owner_capsule_id
            or not isinstance(message_id, str)
            or not message_id
        ):
            return False
        mailbox = next(
            (
                item
                for item in self.fabric.agent_graph.snapshot().mailboxes
                if item.owner_agent_id == owner_capsule_id
            ),
            None,
        )
        if mailbox is None:
            return False
        target = next((msg for msg in mailbox.messages if msg.message_id == message_id), None)
        if target is None:
            return False
        return target.message_type != "control"

    def _tool_in_allowlist(
        self,
        grant_payload: Mapping[str, Any],
        *,
        tool_ids: Sequence[str],
        action: str | None,
    ) -> bool:
        allowed_tools = tuple(grant_payload.get("allowed_tools", ()))
        if not allowed_tools:
            return True
        for tool_id in tool_ids:
            if tool_id in allowed_tools:
                return True
            if isinstance(action, str) and f"{tool_id}:{action}" in allowed_tools:
                return True
        return False

    def _grant_permits_action(
        self,
        grant_payload: Mapping[str, Any],
        *,
        invocation: Any,
        origin: Mapping[str, Any],
        caller: str,
        context: Any,
        payload: Mapping[str, Any] | None,
        public_search: bool,
        reservations: Sequence[Any] = (),
    ) -> bool:
        from .task_execution_authorization import (
            _LIFECYCLE_ACTIONS,
            _MEMORY_SAVE,
            _permits_own_memory_save,
            _retires_agents,
            ecosystem_pack_effect_requires_card,
            requires_local_card_approval,
            requires_local_tool_approval,
            role_pack_effect_requires_card,
        )

        if (
            public_search
            or invocation.tool_id in STANDING_FORBIDDEN_TOOLS
            or requires_local_tool_approval(invocation)
            or requires_local_card_approval(invocation)
            or _retires_agents(invocation)
            or role_pack_effect_requires_card(invocation)
            or ecosystem_pack_effect_requires_card(invocation)
            or self.task_authority._changes_person_only(invocation, payload)
        ):
            return False

        action = payload.get("action") if isinstance(payload, Mapping) else None
        if not isinstance(payload, Mapping) or not isinstance(action, str):
            return False
        if action in _LIFECYCLE_ACTIONS.get(invocation.tool_id, ()):
            return False

        allowed_actions = STANDING_ALLOWED_ACTIONS.get(invocation.tool_id)
        if allowed_actions is None or action not in allowed_actions:
            return False

        if not self._tool_in_allowlist(grant_payload, tool_ids=(invocation.tool_id,), action=action):
            return False

        if invocation.tool_id == "application.browser.control.effects":
            if action == "vision.describe":
                return (
                    isinstance(payload.get("artifact_id"), str)
                    and "session_id" not in payload
                )
            from .task_browser_permissions import permits_unrestricted

            wake_req_id = origin.get("wake_request_id") or origin.get("request_id")
            wake_id = origin.get("wake_id") or origin.get("event_id")
            wake_hashes = {
                row.payload["invocation_sha256"]
                for row in reservations
                if isinstance(row.payload.get("invocation_sha256"), str)
                and (
                    (wake_req_id and row.payload.get("wake_request_id") == wake_req_id)
                    or (wake_id and row.payload.get("wake_id") == wake_id)
                )
            }
            return permits_unrestricted(self.fabric, context, payload, wake_hashes)

        if invocation.tool_id == "application.models.hub.read":
            return True

        if invocation.tool_id == "application.connectors.invoke.effects":
            from .task_execution_authorization import _upstream_standing_auto_allowed

            # P1-3: Existing wake-only grants without user_chat opt-in never gain new issue write actions.
            if action in STANDING_UPSTREAM_ISSUE_ACTIONS and "user_chat" not in grant_payload.get("allowed_trigger_kinds", ()):
                return False
            return _upstream_standing_auto_allowed(invocation)

        if invocation.tool_id == _MEMORY_SAVE:
            return _permits_own_memory_save(payload, caller)

        if invocation.tool_id == "application.orchestrators.capture_skill_candidate":
            from .workflow_skill_candidates import permits_task_capture

            try:
                return bool(permits_task_capture(self.fabric, context, payload, origin))
            except (KeyError, OSError, ValueError, RuntimeError, PermissionError):
                return False

        if invocation.tool_id == "application.orchestrators.manage":
            if action == "message":
                target = payload.get("recipient_capsule_id")
                if (
                    payload.get("sender_capsule_id") != caller
                    or not isinstance(target, str)
                    or payload.get("message_type") == "control"
                ):
                    return False
                try:
                    self.fabric.require_capsule_permission(
                        principal_id=context.principal.principal_id,
                        capsule_id=target,
                        permission="send_messages",
                    )
                except PermissionError:
                    return False
                if origin.get("kind") == "user_message":
                    from .task_message_permissions import permits as _permits_task_message

                    try:
                        runtime = self.task_authority.runtime
                        message_root = runtime.delivery.journal.root(
                            runtime.delivery.journal.root_id(dict(origin))
                        )
                        return bool(
                            _permits_task_message(
                                self.fabric, context, payload, origin, message_root
                            )
                        )
                    except (KeyError, OSError, ValueError, RuntimeError, PermissionError):
                        return False
                return True
            if action == "message_transition":
                return self._message_is_non_control(payload)
            if action == "memory_save":
                return _permits_own_memory_save(payload, caller)
            if action == "run_workflow":
                return self._workflow_matches_wake_root(payload.get("workflow_id"), origin)
            if action == "model_select":
                from .model_route_switching import permits_task_selection

                try:
                    return bool(permits_task_selection(self.fabric, context, payload, origin))
                except (KeyError, OSError, ValueError, RuntimeError, PermissionError):
                    return False
            if action == "capture_skill_candidate":
                from .workflow_skill_candidates import permits_task_capture

                try:
                    return bool(permits_task_capture(self.fabric, context, payload, origin))
                except (KeyError, OSError, ValueError, RuntimeError, PermissionError):
                    return False
            return True

        return False

    def _find_existing_reservation(
        self,
        grants: Mapping[str, Mapping[str, Any]],
        invocation_key: str,
    ) -> tuple[Mapping[str, Any] | None, Any | None]:
        for entry in grants.values():
            for row in entry["reservations"]:
                if row.payload.get("invocation_sha256") == invocation_key:
                    return entry, row
        return None, None

    def _reserve_or_revalidate(
        self,
        *,
        owner: Any,
        origin: Mapping[str, Any],
        wake_request_id: str,
        selected_entry: Mapping[str, Any],
        existing_reservation: Any | None,
        invocation_key: str,
        now_ns: int,
        require_existing: bool,
    ) -> tuple[dict[str, Any], int, int]:
        grant_event = selected_entry["event"]
        gp = selected_entry["payload"]
        grant_id = gp["grant_id"]
        reference = {
            "stream_id": grant_event.stream_id,
            "event_id": grant_event.event_id,
            "event_hash": grant_event.event_hash,
        }
        reservations = selected_entry["reservations"]
        day_cutoff_ns = max(0, now_ns - ROLLING_DAY_SECONDS * 1_000_000_000)

        if existing_reservation is None:
            _require(not require_existing, "Saved standing approval lacks its reservation")
            daily_used = sum(
                1
                for row in reservations
                if int(row.payload.get("reserved_at_ns", 0)) >= day_cutoff_ns
            )
            if daily_used >= int(gp["max_daily_effects"]):
                raise MediatedToolActionLimitReached(
                    "Standing autonomous daily action limit reached. This call was not approved or run; "
                    "wait for the rolling 24-hour window to reset or ask the operator to raise the limit."
                )
            wake_used = sum(
                1
                for row in reservations
                if row.payload.get("wake_request_id") == wake_request_id
            )
            if wake_used >= int(gp["max_effects_per_wake"]):
                raise MediatedToolActionLimitReached(
                    "Standing autonomous per-wake action limit reached. This call was not approved or run; "
                    "finish this wake turn with what you have."
                )
            reserved_at_ns = now_ns
            reservation = {
                "schema_version": 1,
                "grant_id": grant_id,
                "capsule_id": owner.capsule_id,
                "invocation_sha256": invocation_key,
                "wake_request_id": wake_request_id,
                "wake_id": origin.get("wake_id") or origin.get("event_id"),
                "reserved_at_ns": reserved_at_ns,
            }
            self.store.append_command(
                command_id=self._reserve_command_id(owner.capsule_id, grant_id, invocation_key),
                command={
                    "grant_id": grant_id,
                    "capsule_id": owner.capsule_id,
                    "invocation_sha256": invocation_key,
                    "wake_request_id": wake_request_id,
                },
                stream_id=grant_event.stream_id,
                stream_kind="session",
                session=owner.session,
                operation_id=None,
                correlation_id=self._grant_correlation(owner.capsule_id, grant_id),
                events=(HarnessEventSpec(STANDING_RESERVE_EVENT, reservation),),
            )
        else:
            reserved_at_ns = int(existing_reservation.payload["reserved_at_ns"])

        approval_expires_at_ns = min(
            int(gp["expires_at_ns"]),
            reserved_at_ns + ROLLING_DAY_SECONDS * 1_000_000_000,
        )
        _refuse(
            reserved_at_ns <= now_ns < approval_expires_at_ns,
            "Standing invocation approval expired",
        )
        return reference, reserved_at_ns, approval_expires_at_ns

    def authorize_mailbox_wake(
        self,
        *,
        invocation: Any,
        origin: Mapping[str, Any],
        caller: str,
        context: Any,
        payload: Mapping[str, Any] | None,
        public_search: bool,
        previous: MediatedToolApproval | None,
    ) -> MediatedToolApproval | None:
        """Authorize one tool effect under an active operator-approved standing grant."""
        if origin.get("kind") != "mailbox_wake":
            _require(previous is None, "Standing execution approval lost its mailbox wake origin")
            return None

        try:
            owner, _wake_event, notice = self._validate_wake_origin(origin)
        except MediatedToolGrantRefused:
            if previous is None:
                return None
            raise

        notice_dict = notice.as_dict()
        wake_messages = notice_dict["wake"]["messages"]
        wake_request_id = notice.request_id

        with self._acquire_lease(owner.capsule_id):
            # Re-verify orchestrator levels, live capsule status, and wake cancellation under the standing lease.
            try:
                self._check_orchestrator_levels(
                    caller=caller,
                    owner_id=owner.capsule_id,
                    for_coordination=False,
                    allow_ask_risky=True,
                )
                owner, _wake_event, _notice = self._validate_wake_origin(origin)
            except MediatedToolGrantRefused:
                if previous is None:
                    return None
                raise
            grants = self._read_capsule_standing_events(owner)
            now_ns = max(time.time_ns(), 1)
            selected_entry = None
            existing_reservation = None

            if previous is not None:
                if previous.task_grant is None:
                    return None
                for entry in grants.values():
                    ev = entry["event"]
                    ref = {"stream_id": ev.stream_id, "event_id": ev.event_id, "event_hash": ev.event_hash}
                    if ref == previous.task_grant:
                        selected_entry = entry
                        break
                _require(selected_entry is not None, "Saved standing approval references an unknown grant")
                _refuse(selected_entry["revoked_event"] is None, "Standing autonomous grant revoked")
                gp = selected_entry["payload"]
                _refuse(int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"]), "Standing autonomous grant expired")
                _refuse(
                    self._grant_matches_wake(gp, wake_messages)
                    and self._grant_permits_action(
                        gp,
                        invocation=invocation,
                        origin=origin,
                        caller=caller,
                        context=context,
                        payload=payload,
                        public_search=public_search,
                        reservations=selected_entry["reservations"],
                    ),
                    "Action is outside this standing autonomous grant",
                )
                existing_reservation = next(
                    (
                        row
                        for row in selected_entry["reservations"]
                        if row.payload.get("invocation_sha256") == invocation.invocation_sha256
                    ),
                    None,
                )
            else:
                # Crash-safe single-charge lookup: reuse any existing reservation for this invocation first.
                prior_entry, prior_res = self._find_existing_reservation(grants, invocation.invocation_sha256)
                if prior_entry is not None:
                    _refuse(prior_entry["revoked_event"] is None, "Standing autonomous grant revoked")
                    gp = prior_entry["payload"]
                    _refuse(
                        int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"]),
                        "Standing autonomous grant expired",
                    )
                    _refuse(
                        self._grant_matches_wake(gp, wake_messages)
                        and self._grant_permits_action(
                            gp,
                            invocation=invocation,
                            origin=origin,
                            caller=caller,
                            context=context,
                            payload=payload,
                            public_search=public_search,
                            reservations=prior_entry["reservations"],
                        ),
                        "Action is outside this standing autonomous grant",
                    )
                    selected_entry = prior_entry
                    existing_reservation = prior_res
                else:
                    for entry in sorted(
                        grants.values(),
                        key=lambda item: int(item["payload"]["granted_at_ns"]),
                        reverse=True,
                    ):
                        if entry["revoked_event"] is not None:
                            continue
                        gp = entry["payload"]
                        if not (int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"])):
                            continue
                        if not self._grant_matches_wake(gp, wake_messages):
                            continue
                        if not self._grant_permits_action(
                            gp,
                            invocation=invocation,
                            origin=origin,
                            caller=caller,
                            context=context,
                            payload=payload,
                            public_search=public_search,
                            reservations=entry["reservations"],
                        ):
                            continue
                        selected_entry = entry
                        break
                    if selected_entry is None:
                        return None

            gp = selected_entry["payload"]
            reference, reserved_at_ns, approval_expires_at_ns = self._reserve_or_revalidate(
                owner=owner,
                origin=origin,
                wake_request_id=wake_request_id,
                selected_entry=selected_entry,
                existing_reservation=existing_reservation,
                invocation_key=invocation.invocation_sha256,
                now_ns=now_ns,
                require_existing=previous is not None,
            )
            approval = MediatedToolApproval(
                "standing-approval-" + _hash([reference, invocation.invocation_sha256]),
                invocation.invocation_sha256,
                gp["granted_by"],
                reserved_at_ns,
                approval_expires_at_ns,
                task_grant=reference,
            )
            if previous is not None:
                _require(approval == previous, "Saved approval differs from exact standing grant")
            return approval

    def authorize_user_chat(
        self,
        *,
        invocation: Any,
        origin: Mapping[str, Any],
        caller: str,
        context: Any,
        payload: Mapping[str, Any] | None,
        public_search: bool,
        previous: MediatedToolApproval | None,
        root: Mapping[str, Any] | None = None,
        lease_held: bool = False,
    ) -> MediatedToolApproval | None:
        """Authorize one tool effect on a user_message turn under an active operator-approved standing grant."""
        from contextlib import nullcontext

        if origin.get("kind") != "user_message":
            _require(previous is None, "Standing execution approval lost its user request origin")
            return None

        try:
            owner, msg_event = self._validate_user_message_origin(origin, root=root)
        except MediatedToolGrantRefused:
            if previous is None:
                return None
            raise

        turn_request_id = origin.get("request_id") or msg_event.correlation_id
        if not isinstance(turn_request_id, str) or not turn_request_id:
            if previous is None:
                return None
            raise MediatedToolGrantRefused("Standing execution approval lacks a canonical turn request id")

        standing_cm = nullcontext() if lease_held else self._acquire_lease(owner.capsule_id)
        effect_cm = (
            nullcontext()
            if lease_held
            else self.task_authority._effect_lease(
                self.task_authority._correlation(owner.capsule_id, msg_event.correlation_id)
            )
        )
        with standing_cm:
            with effect_cm:
                try:
                    self._check_orchestrator_levels(
                        caller=caller,
                        owner_id=owner.capsule_id,
                        for_coordination=False,
                        allow_ask_risky=False,
                    )
                    owner, _msg_event = self._validate_user_message_origin(origin, root=root)
                except MediatedToolGrantRefused:
                    if previous is None:
                        return None
                    raise
                grants = self._read_capsule_standing_events(owner)
                now_ns = max(time.time_ns(), 1)
                selected_entry = None
                existing_reservation = None

                if previous is not None:
                    if previous.task_grant is None:
                        return None
                    for entry in grants.values():
                        ev = entry["event"]
                        ref = {"stream_id": ev.stream_id, "event_id": ev.event_id, "event_hash": ev.event_hash}
                        if ref == previous.task_grant:
                            selected_entry = entry
                            break
                    _require(selected_entry is not None, "Saved standing approval references an unknown grant")
                    _refuse(selected_entry["revoked_event"] is None, "Standing autonomous grant revoked")
                    gp = selected_entry["payload"]
                    _refuse(int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"]), "Standing autonomous grant expired")
                    _refuse(
                        "user_chat" in gp.get("allowed_trigger_kinds", ())
                        and self._grant_permits_action(
                            gp,
                            invocation=invocation,
                            origin=origin,
                            caller=caller,
                            context=context,
                            payload=payload,
                            public_search=public_search,
                            reservations=selected_entry["reservations"],
                        ),
                        "Action is outside this standing autonomous grant",
                    )
                    existing_reservation = next(
                        (
                            row
                            for row in selected_entry["reservations"]
                            if row.payload.get("invocation_sha256") == invocation.invocation_sha256
                        ),
                        None,
                    )
                else:
                    prior_entry, prior_res = self._find_existing_reservation(grants, invocation.invocation_sha256)
                    if prior_entry is not None:
                        _refuse(prior_entry["revoked_event"] is None, "Standing autonomous grant revoked")
                        gp = prior_entry["payload"]
                        _refuse(
                            int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"]),
                            "Standing autonomous grant expired",
                        )
                        _refuse(
                            "user_chat" in gp.get("allowed_trigger_kinds", ())
                            and self._grant_permits_action(
                                gp,
                                invocation=invocation,
                                origin=origin,
                                caller=caller,
                                context=context,
                                payload=payload,
                                public_search=public_search,
                                reservations=prior_entry["reservations"],
                            ),
                            "Action is outside this standing autonomous grant",
                        )
                        selected_entry = prior_entry
                        existing_reservation = prior_res
                    else:
                        for entry in sorted(
                            grants.values(),
                            key=lambda item: int(item["payload"]["granted_at_ns"]),
                            reverse=True,
                        ):
                            if entry["revoked_event"] is not None:
                                continue
                            gp = entry["payload"]
                            if not (int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"])):
                                continue
                            if "user_chat" not in gp.get("allowed_trigger_kinds", ()):
                                continue
                            if not self._grant_permits_action(
                                gp,
                                invocation=invocation,
                                origin=origin,
                                caller=caller,
                                context=context,
                                payload=payload,
                                public_search=public_search,
                                reservations=entry["reservations"],
                            ):
                                continue
                            selected_entry = entry
                            break
                        if selected_entry is None:
                            return None

                gp = selected_entry["payload"]
                reference, reserved_at_ns, approval_expires_at_ns = self._reserve_or_revalidate(
                    owner=owner,
                    origin=origin,
                    wake_request_id=turn_request_id,
                    selected_entry=selected_entry,
                    existing_reservation=existing_reservation,
                    invocation_key=invocation.invocation_sha256,
                    now_ns=now_ns,
                    require_existing=previous is not None,
                )
                approval = MediatedToolApproval(
                    "standing-approval-" + _hash([reference, invocation.invocation_sha256]),
                    invocation.invocation_sha256,
                    gp["granted_by"],
                    reserved_at_ns,
                    approval_expires_at_ns,
                    task_grant=reference,
                )
                if previous is not None:
                    _require(approval == previous, "Saved approval differs from exact standing grant")
                return approval

    @contextmanager
    def guard_preparation(self, invocation: Any, approval: MediatedToolApproval | None):
        """Hold the standing lease and re-check live grant/revocation/expiry across mediated_tool.prepared."""
        if (
            approval is None
            or approval.task_grant is None
            or not str(approval.approval_id).startswith("standing-approval-")
        ):
            yield
            return

        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        from .workflow_delivery_origin import resolve_workflow_continuation

        snapshot = self.fabric._operation_authority(invocation.operation_id).snapshot()
        workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None) if snapshot else None
        _require(workload is not None and workload.attempt == invocation.workload_attempt, "Execution workload differs")
        caller = workload.owner_capsule_id
        context = ApplicationServiceContext(
            invocation.invocation_id,
            ApplicationPrincipal.internal("capsule/" + caller, ("tool:invoke",)),
            operation_id=invocation.operation_id,
            mediated_workload_id=invocation.workload_id,
            mediated_lease_id=invocation.lease_id,
            mediated_fencing_token=invocation.fencing_token,
        )
        lineage = resolve_workflow_continuation(
            self.task_authority.runtime,
            context,
            owner_capsule_id=caller,
            command_id=invocation.invocation_id,
            include_worker_origin=True,
        )
        root = (
            None
            if "origin" in lineage
            else self.task_authority.runtime.delivery.journal.root(lineage["root_id"])
        )
        origin = lineage["origin"] if root is None else root["origin"]
        origin_kind = origin.get("kind")
        if origin_kind not in {"mailbox_wake", "user_message"}:
            raise MediatedToolGrantRefused("Standing execution approval lost its authorized origin")

        owner_id = origin["capsule_id"]
        with self._acquire_lease(owner_id):
            from contextlib import nullcontext

            effect_cm = nullcontext()
            if origin_kind == "user_message":
                retained = getattr(self.fabric, "_retained_capsule", None)
                prelim_owner = retained(owner_id) if callable(retained) else self.fabric._chat_capsule(owner_id)
                prelim_msg = self.store.read_event(origin["stream_id"], origin["event_id"])
                if prelim_msg is not None:
                    effect_cm = self.task_authority._effect_lease(
                        self.task_authority._correlation(prelim_owner.capsule_id, prelim_msg.correlation_id)
                    )
            with effect_cm:
                self._check_orchestrator_levels(
                    caller=caller,
                    owner_id=owner_id,
                    for_coordination=False,
                    allow_ask_risky=(origin_kind == "mailbox_wake"),
                )
                if origin_kind == "mailbox_wake":
                    owner, _wake_event, _notice = self._validate_wake_origin(origin)
                else:
                    owner, _msg_event = self._validate_user_message_origin(origin, root=root)
                grants = self._read_capsule_standing_events(owner)
                now_ns = max(time.time_ns(), 1)
                selected_entry = None
                for entry in grants.values():
                    ev = entry["event"]
                    ref = {"stream_id": ev.stream_id, "event_id": ev.event_id, "event_hash": ev.event_hash}
                    if ref == approval.task_grant:
                        selected_entry = entry
                        break
                _require(selected_entry is not None, "Saved standing approval references an unknown grant")
                _refuse(selected_entry["revoked_event"] is None, "Standing autonomous grant revoked")
                gp = selected_entry["payload"]
                if origin_kind == "user_message":
                    _refuse(
                        "user_chat" in gp.get("allowed_trigger_kinds", ()),
                        "Standing autonomous grant does not authorize user chat turns",
                    )
                _refuse(
                    int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"]),
                    "Standing autonomous grant expired",
                )
                existing_res = next(
                    (
                        row
                        for row in selected_entry["reservations"]
                        if row.payload.get("invocation_sha256") == invocation.invocation_sha256
                    ),
                    None,
                )
                _require(existing_res is not None, "Saved standing approval lacks its reservation")
                reserved_at_ns = int(existing_res.payload["reserved_at_ns"])
                approval_expires_at_ns = min(
                    int(gp["expires_at_ns"]),
                    reserved_at_ns + ROLLING_DAY_SECONDS * 1_000_000_000,
                )
                _refuse(
                    reserved_at_ns <= now_ns < approval_expires_at_ns,
                    "Standing invocation approval expired",
                )
                expected = MediatedToolApproval(
                    "standing-approval-" + _hash([approval.task_grant, invocation.invocation_sha256]),
                    invocation.invocation_sha256,
                    gp["granted_by"],
                    reserved_at_ns,
                    approval_expires_at_ns,
                    task_grant=approval.task_grant,
                )
                _require(expected == approval, "Saved approval differs from exact standing grant")
                yield

    def _check_orchestrator_levels(
        self,
        *,
        caller: str,
        owner_id: str,
        for_coordination: bool,
        allow_ask_risky: bool = True,
    ) -> None:
        from . import orchestrator_levels as _levels

        settings = _levels.saved_settings(self.fabric)
        if not _levels.configured(settings):
            return
        governing_orch = _levels.governing(self.fabric, caller)
        for orch_id in dict.fromkeys((governing_orch, owner_id)):
            level = _levels.level_in(settings, orch_id)
            if level == _levels.READ_ONLY:
                msg = (
                    "This orchestrator is on Read only; autonomous coordination is disabled"
                    if for_coordination
                    else "This orchestrator is on Read only; standing autonomous execution is disabled"
                )
                if for_coordination:
                    raise PermissionError(msg)
                raise MediatedToolGrantRefused(msg)
            if level == _levels.ASK:
                msg = (
                    "This orchestrator is on Ask before actions; autonomous coordination requires approval"
                    if for_coordination
                    else "This orchestrator is on Ask before actions; standing autonomous execution requires approval"
                )
                if for_coordination:
                    raise PermissionError(msg)
                raise MediatedToolGrantRefused(msg)
            if not allow_ask_risky and level == _levels.ASK_RISKY:
                msg = "This orchestrator is on Ask only for risky actions; standing autonomous execution requires approval"
                if for_coordination:
                    raise PermissionError(msg)
                raise MediatedToolGrantRefused(msg)

    def authorize_coordination(
        self,
        *,
        context: Any,
        action: str,
        payload: Mapping[str, Any],
        origin: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Enforce standing grants and orchestrator levels for typed coordination on a mailbox wake."""
        if origin.get("kind") != "mailbox_wake":
            raise PermissionError("Standing coordination authorization requires a mailbox wake origin")
        if action not in STANDING_COORDINATION_ACTIONS:
            raise PermissionError(f"Standing grants do not permit coordination action: {action}")
        if action == "control_workflow":
            control = payload.get("control")
            if control not in STANDING_SAFE_WORKFLOW_CONTROLS:
                raise PermissionError(
                    f"Standing grants cannot run workflow control {control!r}; operator approval is required"
                )
        if action in {"run_workflow", "control_workflow"}:
            if not self._workflow_matches_wake_root(payload.get("workflow_id"), origin):
                raise PermissionError(
                    "Standing autonomous coordination can only run or control workflows created by this wake"
                )

        caller = context.principal.principal_id.removeprefix("capsule/")
        typed_tool_id = f"application.orchestrators.{action}"
        invocation_key = _hash([
            "coordination",
            context.operation_id,
            context.mediated_workload_id,
            context.request_id,
            action,
            thaw_json_value(payload),
        ])

        guard_fn = getattr(self.task_authority, "guard_effect_preparation", None)
        guard_cm = guard_fn() if callable(guard_fn) else contextmanager(lambda: (yield))()
        with guard_cm:
            with self._acquire_lease(origin["capsule_id"]):
                self._check_orchestrator_levels(
                    caller=caller, owner_id=origin["capsule_id"], for_coordination=True
                )
                try:
                    owner, _wake_event, notice = self._validate_wake_origin(origin)
                except MediatedToolGrantRefused as exc:
                    raise PermissionError(str(exc)) from exc
                notice_dict = notice.as_dict()
                wake_messages = notice_dict["wake"]["messages"]
                wake_request_id = notice.request_id
                grants = self._read_capsule_standing_events(owner)
                now_ns = max(time.time_ns(), 1)
                prior_entry, prior_res = self._find_existing_reservation(grants, invocation_key)
                if prior_entry is not None:
                    if prior_entry["revoked_event"] is not None:
                        raise PermissionError("Standing autonomous grant revoked")
                    gp = prior_entry["payload"]
                    if not (int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"])):
                        raise PermissionError("Standing autonomous grant expired")
                    if not (
                        self._grant_matches_wake(gp, wake_messages)
                        and self._tool_in_allowlist(
                            gp,
                            tool_ids=(typed_tool_id, "application.orchestrators.manage"),
                            action=action,
                        )
                    ):
                        raise PermissionError("Coordination action is outside this standing autonomous grant")
                    selected_entry = prior_entry
                    existing_reservation = prior_res
                else:
                    selected_entry = None
                    existing_reservation = None
                    for entry in sorted(
                        grants.values(),
                        key=lambda item: int(item["payload"]["granted_at_ns"]),
                        reverse=True,
                    ):
                        if entry["revoked_event"] is not None:
                            continue
                        gp = entry["payload"]
                        if not (int(gp["granted_at_ns"]) <= now_ns < int(gp["expires_at_ns"])):
                            continue
                        if not self._grant_matches_wake(gp, wake_messages):
                            continue
                        if not self._tool_in_allowlist(
                            gp,
                            tool_ids=(typed_tool_id, "application.orchestrators.manage"),
                            action=action,
                        ):
                            continue
                        selected_entry = entry
                        break
                    if selected_entry is None:
                        raise PermissionError(
                            "Autonomous coordination from a mailbox wake requires an active operator-approved standing grant"
                        )

                try:
                    reference, reserved_at_ns, approval_expires_at_ns = self._reserve_or_revalidate(
                        owner=owner,
                        origin=origin,
                        wake_request_id=wake_request_id,
                        selected_entry=selected_entry,
                        existing_reservation=existing_reservation,
                        invocation_key=invocation_key,
                        now_ns=now_ns,
                        require_existing=False,
                    )
                except (MediatedToolActionLimitReached, MediatedToolGrantRefused) as exc:
                    raise PermissionError(str(exc)) from exc
                return {
                    "grant_id": selected_entry["payload"]["grant_id"],
                    "task_grant": reference,
                    "reserved_at_ns": reserved_at_ns,
                    "expires_at_ns": approval_expires_at_ns,
                }


__all__ = [
    "DEFAULT_MAX_DAILY_EFFECTS",
    "DEFAULT_MAX_WAKE_EFFECTS",
    "DEFAULT_STANDING_LIFETIME_SECONDS",
    "MAX_STANDING_DAILY_EFFECTS",
    "MAX_STANDING_GRANTS_PER_CAPSULE",
    "MAX_STANDING_LIFETIME_SECONDS",
    "MAX_STANDING_WAKE_EFFECTS",
    "MIN_STANDING_LIFETIME_SECONDS",
    "STANDING_ALLOWED_ACTIONS",
    "STANDING_COMMAND_PREFIX",
    "STANDING_COORDINATION_ACTIONS",
    "STANDING_FORBIDDEN_TOOLS",
    "STANDING_GRANT_EVENT",
    "STANDING_RESERVE_EVENT",
    "STANDING_REVOKE_EVENT",
    "STANDING_SAFE_ORCHESTRATOR_ACTIONS",
    "STANDING_SAFE_WORKFLOW_CONTROLS",
    "STANDING_TRIGGER_KINDS",
    "StandingAutonomousGrantAuthority",
]
