"""Bounded Full Auto creative-effect delegation for opt-in workflow stages.

This module enforces least-privilege creative-service execution for the explicit
``operation.creative-effect.worker`` phase (``worker.creative-effect`` role) while
keeping default recursive roles (``orchestrator.recursive`` and
``worker.application-service``) strictly observe-only.

Creative-effect workers NEVER mint a fresh execution grant. Every effect inherits
the parent user's active Full Auto ``TaskExecutionAuthorization`` grant, including
its exact ``policy_version``, expiry, revocation state, and finite shared
``max_effects`` counter.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from .harness_event_store import session_stream_id
from .mediated_tool_contracts import (
    MediatedToolGrantRefused,
    MediatedToolInvalidArguments,
    MediatedToolPermissionDenied,
)

CREATIVE_EFFECT_PHASE = "operation.creative-effect.worker"
CREATIVE_EFFECT_ROLE_ID = "worker.creative-effect"
CREATIVE_EFFECT_SKILL_ID = "creative.effect"
CREATIVE_EFFECT_AUTHORITY = "creative.effect"
CREATIVE_EFFECT_STAGE_KIND = "creative_effect"

# Explicit allowlist of creative and Rocko Apps effect capabilities permitted on
# the opt-in ``worker.creative-effect`` role. Workspace, self-build, publication,
# orchestration, component install, storage delete, connector, browser, settings,
# and model-hub mutation capabilities are strictly excluded.
CREATIVE_EFFECT_CAPABILITY_IDS = frozenset(
    {
        "apps.actions",
        "comfy.manage",
        "comfy.workflows",
        "media.audio",
        "media.finish",
        "omni.generate",
        "omni.manage",
        "tts.manage",
        "tts.synthesize",
        "tts.transcribe",
        "vme.audio",
        "vme.beats",
        "vme.production",
        "vme.projects",
        "vme.render",
        "vme.speech",
        "vme.timeline",
        "vme.transcription",
    }
)

CREATIVE_READ_CAPABILITY_IDS = frozenset(
    {
        "apps.read",
        "artifacts.content",
        "artifacts.read",
        "contracts.read",
        "resources.read",
    }
)

CREATIVE_EFFECT_ALLOWED_CAPABILITY_IDS = (
    CREATIVE_EFFECT_CAPABILITY_IDS | CREATIVE_READ_CAPABILITY_IDS
)

CREATIVE_EFFECT_TOOL_IDS = frozenset(
    f"application.{capability_id}"
    for capability_id in CREATIVE_EFFECT_CAPABILITY_IDS
)

# CRIT-01: Explicit creative-studio Rocko Apps allowlist for worker.creative-effect.
# Strictly excludes code/shell, torrent, training, app-manager, and unknown apps.
CREATIVE_EFFECT_ALLOWED_APP_IDS = frozenset(
    {
        "rocko-motion-studio",
        "rocko-daw",
        "rocko-3d-studio",
        "rocko-cad-studio",
        "rocko-game-studio",
        "rocko-talking-studio",
        "rocko-lora-studio",
    }
)

# Defense-in-depth denylist for destructive, lifecycle, install, and delete
# actions that a creative-effect worker may never run even if Full Auto stop
# overrides are configured in host settings.
DISALLOWED_CREATIVE_EFFECT_ACTIONS = frozenset(
    {
        "asset_remove",
        "delete",
        "delete_project",
        "disable",
        "enable",
        "install",
        "model_unbind",
        "publish",
        "publish_preview",
        "remove",
        "scaffold",
        "stop",
        "uninstall",
        "unload",
        "update",
        "whisper_unload",
        "worker_abort",
        "worker_restart",
        "worker_stop",
        "worker_unload",
        "wrap_github",
    }
)

# Authorities strictly forbidden on ``worker.creative-effect``.
FORBIDDEN_CREATIVE_WORKER_AUTHORITIES = frozenset(
    {
        "browser.control",
        "computer.control",
        "connectors.observe",
        "conversation.read",
        "conversation.respond",
        "creator.execute",
        "history.read",
        "operation.plan",
        "orchestration.coordinate",
        "publication.execute",
        "repository.candidate.execute",
        "repository.candidate.write",
        "repository.read",
        "review.record",
        "web.request",
        "worker.delegate",
        "workspace.task.effect",
    }
)


def is_creative_effect_stage(spec: Mapping[str, Any]) -> bool:
    """Return True when a workload explicitly opts into creative-effect execution."""
    return (
        spec.get("routing_phase") == CREATIVE_EFFECT_PHASE
        or spec.get("stage_kind") == CREATIVE_EFFECT_STAGE_KIND
    )


def validate_creative_effect_stage_spec(spec: Mapping[str, Any]) -> None:
    """Validate optional ``stage_kind`` and ``operation.creative-effect.worker`` alignment."""
    if "stage_kind" in spec:
        stage_kind = spec["stage_kind"]
        if type(stage_kind) is not str or stage_kind != CREATIVE_EFFECT_STAGE_KIND:
            raise ValueError(
                f"stage_kind must be {CREATIVE_EFFECT_STAGE_KIND!r} when supplied"
            )
        if spec.get("role") != "worker":
            raise ValueError(
                "creative_effect stage_kind requires workload role 'worker'"
            )
        if "test_command" in spec:
            raise ValueError(
                "creative_effect stage_kind cannot combine with test_command"
            )
        if spec.get("routing_phase") != CREATIVE_EFFECT_PHASE:
            raise ValueError(
                f"creative_effect stage_kind requires routing_phase {CREATIVE_EFFECT_PHASE!r}"
            )
    elif spec.get("routing_phase") == CREATIVE_EFFECT_PHASE:
        if spec.get("role") != "worker":
            raise ValueError(
                f"{CREATIVE_EFFECT_PHASE} requires workload role 'worker'"
            )
        if "test_command" in spec:
            raise ValueError(
                f"{CREATIVE_EFFECT_PHASE} cannot combine with test_command"
            )


def scoped_creative_capability_ids(
    allowed_capability_ids: tuple[str, ...] | None,
) -> tuple[str, ...]:
    """Intersect a capsule's capabilities with the strict creative-effect ceiling."""
    if allowed_capability_ids is None:
        return tuple(sorted(CREATIVE_EFFECT_ALLOWED_CAPABILITY_IDS))
    return tuple(
        sorted(set(allowed_capability_ids) & CREATIVE_EFFECT_ALLOWED_CAPABILITY_IDS)
    )


def permitted_creative_actions(tool_id: str, policy_version: int) -> frozenset[str]:
    """Return the exact action allowlist for a creative-effect tool under policy_version."""
    if tool_id not in CREATIVE_EFFECT_TOOL_IDS or type(policy_version) is not int or policy_version < 1:
        return frozenset()
    from .task_execution_authorization import (
        _LIFECYCLE_ACTIONS,
        policy_actions_for_version,
    )

    actions = policy_actions_for_version(policy_version).get(tool_id, frozenset())
    return (
        frozenset(actions)
        - _LIFECYCLE_ACTIONS.get(tool_id, frozenset())
        - DISALLOWED_CREATIVE_EFFECT_ACTIONS
    )


def _load_user_full_auto_grant(fabric: Any, original_request: Any):
    """Load and cryptographically bind the parent user's Full Auto grant record."""
    from .task_execution_authorization import _REVOKE
    from .workflow_task_requirements import _canonical_task, validate_task_request

    authority = getattr(fabric, "task_execution_authority", None)
    if authority is None:
        raise PermissionError(
            "Creative-effect workflow execution requires TaskExecutionAuthorization, "
            "which is unavailable."
        )
    if original_request is None:
        raise PermissionError(
            "Creative-effect workflow execution requires an active user Full Auto "
            "task execution grant."
        )
    try:
        reference = validate_task_request(original_request)
    except ValueError as exc:
        raise PermissionError(
            "Creative-effect workflow execution requires a valid user task origin."
        ) from exc
    origin = reference["origin"]
    try:
        prompt = _canonical_task(fabric, origin)
    except (KeyError, ValueError, RuntimeError) as exc:
        raise PermissionError(
            "Creative-effect origin differs from canonical user input."
        ) from exc
    owner = fabric._chat_capsule(origin["capsule_id"])
    event = authority.store.read_event(origin["stream_id"], origin["event_id"])
    if (
        event is None
        or event.event_type != "chat.user.message"
        or event.event_hash != origin["event_hash"]
        or event.stream_id != session_stream_id(owner.session)
    ):
        raise PermissionError(
            "Creative-effect origin differs from canonical user input."
        )
    rows = authority._records(owner, event.correlation_id)
    if not rows:
        raise PermissionError(
            "Creative-effect workflow execution requires an active user Full Auto "
            "task execution grant."
        )
    grant = rows[0]
    value = grant.payload
    if value["options"]["mode"] != "full_auto":
        raise PermissionError(
            "Creative-effect workflow execution requires an active user Full Auto "
            "task execution grant (approval_guided mode cannot run recursive creative effects)."
        )
    expected_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    if grant.sequence >= event.sequence or value["prompt_sha256"] != expected_sha:
        raise PermissionError(
            "Creative-effect execution grant differs from the original user request."
        )
    revoked = any(row.event_type == _REVOKE for row in rows)
    return authority, owner, event, origin, value, rows, revoked


def creative_effect_grant_context(
    fabric: Any, original_request: Any
) -> dict[str, int] | None:
    """Return immutable original Full Auto ceiling metadata for evidence prompts.

    Excludes mutable counters, revocation, and live timestamps so prompt hashes
    stay deterministic across replays. Live authorization still checks current
    revocation, expiry, and remaining ``max_effects`` before every effect.
    """
    if original_request is None or getattr(fabric, "task_execution_authority", None) is None:
        return None
    try:
        _authority, _owner, _event, _origin, value, _rows, _revoked = (
            _load_user_full_auto_grant(fabric, original_request)
        )
    except PermissionError:
        return None
    return {
        "policy_version": int(value["policy_version"]),
        "max_effects": int(value["options"]["max_effects"]),
    }


def preflight_creative_effect(
    fabric: Any,
    original_request: Any,
    *,
    require_remaining: bool = True,
) -> dict[str, Any]:
    """Read-only live check of the parent user's active Full Auto grant.

    Never mints a grant or reserves an effect. Fails closed with a clear
    ``PermissionError`` when the grant is absent, not ``full_auto``, revoked,
    expired, or has exhausted ``max_effects``.
    """
    from .task_execution_authorization import _RESERVE

    authority, owner, event, origin, value, rows, revoked = _load_user_full_auto_grant(
        fabric, original_request
    )
    if revoked:
        raise PermissionError("Creative-effect execution grant was revoked.")
    now = time.time_ns()
    expires_at_ns = authority.expiry_of(value, origin)
    if not value["granted_at_ns"] <= now < expires_at_ns:
        raise PermissionError("Creative-effect execution grant has expired.")
    used = sum(row.event_type == _RESERVE for row in rows)
    standing = getattr(authority, "standing", None)
    if standing is not None and standing.has_any_grants(owner):
        turn_request_id = origin.get("request_id") or event.correlation_id
        used += standing.turn_effect_count(owner, turn_request_id)
    maximum = int(value["options"]["max_effects"])
    if require_remaining and used >= maximum:
        raise PermissionError(
            "Creative-effect execution grant has no automatic actions remaining "
            f"(max_effects={maximum} exhausted)."
        )
    return {
        "policy_version": int(value["policy_version"]),
        "max_effects": maximum,
        "effects_used": used,
        "effects_remaining": max(0, maximum - used),
        "expires_at_ns": expires_at_ns,
        "guidance": (
            "Read-only snapshot of the parent user's active Full Auto grant, not a "
            "reservation. All parent and delegated effects share max_effects, expiry, "
            "revocation, and inherited policy_version. Every effect rechecks live state."
        ),
    }


def _extract_creative_payload(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    if "payload" in arguments:
        if "payload_json" in arguments:
            raise MediatedToolInvalidArguments(
                "Supply payload or payload_json, never both; nothing was approved or executed"
            )
        payload = arguments["payload"]
    else:
        raw = arguments.get("payload_json", "{}")
        if not isinstance(raw, str):
            raise MediatedToolInvalidArguments(
                "Use a complete finite JSON object; nothing was approved or executed"
            )
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError, RecursionError) as error:
            raise MediatedToolInvalidArguments(
                "Use a complete finite JSON object; nothing was approved or executed"
            ) from error
    if not isinstance(payload, Mapping):
        raise MediatedToolInvalidArguments(
            "Use a complete finite JSON object; nothing was approved or executed"
        )
    return payload


class ScopedCreativeEffectAuthority:
    """Task approval adapter binding ``worker.creative-effect`` to parent Full Auto.

    Delegates atomic reservation and shared ``max_effects`` accounting to the
    parent user's existing ``TaskExecutionAuthorization``, while strictly fencing
    tool IDs, role identity, disallowed actions, and inherited ``policy_version``.
    Never mints a grant, never widens scope via ``never_asks``, and never falls
    back to standing grants or manual approval cards.
    """

    def __init__(
        self,
        fabric: Any,
        task_execution_authority: Any,
        *,
        original_request: Any,
    ) -> None:
        from .task_workspace_authorization import TaskApprovalRouter

        self.fabric = fabric
        self.execution = task_execution_authority
        self.original_request = original_request
        self._router = TaskApprovalRouter(None, None, task_execution_authority)

    def authorize(self, invocation: Any, *, previous: Any = None) -> Any:
        if getattr(invocation, "role_id", None) != CREATIVE_EFFECT_ROLE_ID:
            raise MediatedToolGrantRefused(
                "Creative-effect delegation requires the worker.creative-effect role."
            )
        if invocation.tool_id not in CREATIVE_EFFECT_TOOL_IDS:
            raise MediatedToolGrantRefused(
                f"Tool {invocation.tool_id!r} is outside bounded creative-effect worker scope."
            )
        try:
            grant_info = preflight_creative_effect(
                self.fabric, self.original_request, require_remaining=False
            )
        except PermissionError as exc:
            raise MediatedToolGrantRefused(str(exc)) from None

        payload = _extract_creative_payload(invocation.arguments)
        action = payload.get("action")
        allowed_actions = permitted_creative_actions(
            invocation.tool_id, grant_info["policy_version"]
        )
        if not isinstance(action, str) or action not in allowed_actions:
            raise MediatedToolGrantRefused(
                f"Action {action!r} on {invocation.tool_id} is outside bounded "
                f"creative-effect worker scope under inherited policy version "
                f"{grant_info['policy_version']}."
            )
        if invocation.tool_id == "application.apps.actions":
            app_id = payload.get("app_id")
            if not isinstance(app_id, str) or app_id not in CREATIVE_EFFECT_ALLOWED_APP_IDS:
                raise MediatedToolGrantRefused(
                    f"App {app_id!r} on application.apps.actions is outside the bounded "
                    "creative-studio allowlist for worker.creative-effect."
                )
        if previous is not None and str(getattr(previous, "approval_id", "")).startswith(
            "standing-approval-"
        ):
            raise MediatedToolGrantRefused(
                "Creative-effect workflow execution requires the parent user's active "
                "Full Auto grant, not a standing autonomous grant."
            )

        approval = self.execution.authorize(
            invocation,
            previous=previous,
            allow_standing=False,
            allow_never_asks=False,
        )
        if approval is None:
            raise MediatedToolGrantRefused(
                "Creative-effect workflow execution requires an active user Full Auto "
                "task execution grant."
            )
        if str(getattr(approval, "approval_id", "")).startswith("standing-approval-"):
            raise MediatedToolGrantRefused(
                "Creative-effect workflow execution requires the parent user's active "
                "Full Auto grant, not a standing autonomous grant."
            )
        return approval

    def full_auto_refusal(self, invocation: Any) -> Any:
        return self._router.full_auto_refusal(invocation)

    def level_refusal(self, invocation: Any) -> Any:
        return self._router.level_refusal(invocation)

    def permission_message_live(self, invocation: Any, *, raising: bool) -> bool:
        return False

    def guard_effect_preparation(self) -> Any:
        return self._router.guard_effect_preparation()

    def guard_standing_preparation(self, invocation: Any, approval: Any) -> Any:
        return nullcontext()

    def admit_workspace_run(self, invocation: Any, *, previous: Any) -> Any:
        raise MediatedToolPermissionDenied(
            "Creative-effect workers cannot run workspace commands."
        )


__all__ = [
    "CREATIVE_EFFECT_ALLOWED_APP_IDS",
    "CREATIVE_EFFECT_ALLOWED_CAPABILITY_IDS",
    "CREATIVE_EFFECT_AUTHORITY",
    "CREATIVE_EFFECT_CAPABILITY_IDS",
    "CREATIVE_EFFECT_PHASE",
    "CREATIVE_EFFECT_ROLE_ID",
    "CREATIVE_EFFECT_SKILL_ID",
    "CREATIVE_EFFECT_STAGE_KIND",
    "CREATIVE_EFFECT_TOOL_IDS",
    "CREATIVE_READ_CAPABILITY_IDS",
    "DISALLOWED_CREATIVE_EFFECT_ACTIONS",
    "FORBIDDEN_CREATIVE_WORKER_AUTHORITIES",
    "ScopedCreativeEffectAuthority",
    "creative_effect_grant_context",
    "is_creative_effect_stage",
    "permitted_creative_actions",
    "preflight_creative_effect",
    "scoped_creative_capability_ids",
    "validate_creative_effect_stage_spec",
]
