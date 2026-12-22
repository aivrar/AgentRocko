"""Policy-gated auto-trigger hook for proposing/saving inert formal skill candidates."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .skill_learning_policy import load_policy, try_consume_trigger
from .skill_value_check import evaluate_skill_value


def evaluate_auto_trigger(
    packages: Any,
    *,
    policy_root: Path,
    name: str,
    description: str,
    procedure: str,
    source_kind: str,
    source_ref: str,
    evidence: Any = None,
    now_ns: int | None = None,
    capture_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    emit_warning: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Evaluate a formal skill auto-trigger under user policy and mandatory Value Check.

    Auto-trigger NEVER calls propose, evaluate, qualify, canary, activate, or publish.
    At most (in free_reign mode when Value Check does not reject) it saves an inert candidate,
    and it ALWAYS emits the mandatory user warning.
    """
    policy = load_policy(policy_root)
    mode = policy["mode"]
    vc = evaluate_skill_value(
        packages,
        name=name,
        description=description,
        procedure=procedure,
        evidence=evidence,
        policy_mode=mode,
    )
    warning_event = {
        "source_kind": source_kind,
        "source_ref": source_ref,
        "skill_name": name,
        "policy_mode": mode,
        "verdict": vc["verdict"],
        "warning_text": vc["warning_text"],
        "warning_sha256": vc["warning_sha256"],
        "mandatory_user_warning": True,
    }
    if callable(emit_warning):
        emit_warning(warning_event)

    if not policy["auto_trigger_enabled"]:
        return {
            "schema_version": 1,
            "triggered": False,
            "outcome": "auto_trigger_disabled",
            "saved": False,
            "activation_performed": False,
            "qualification_performed": False,
            "policy_mode": mode,
            "value_check": vc,
            "warning_text": vc["warning_text"],
            "mandatory_user_warning": True,
        }

    if vc["verdict"] == "reject":
        return {
            "schema_version": 1,
            "triggered": False,
            "outcome": "rejected_by_value_check",
            "saved": False,
            "activation_performed": False,
            "qualification_performed": False,
            "policy_mode": mode,
            "value_check": vc,
            "warning_text": vc["warning_text"],
            "mandatory_user_warning": True,
        }

    allowed, updated_policy = try_consume_trigger(policy_root, now_ns=now_ns)
    if not allowed:
        return {
            "schema_version": 1,
            "triggered": False,
            "outcome": "daily_cap_reached",
            "saved": False,
            "activation_performed": False,
            "qualification_performed": False,
            "policy_mode": mode,
            "daily_cap": updated_policy["daily_cap"],
            "value_check": vc,
            "warning_text": vc["warning_text"],
            "mandatory_user_warning": True,
        }

    if mode == "strict_ui":
        return {
            "schema_version": 1,
            "triggered": True,
            "outcome": "suggestion_only",
            "saved": False,
            "activation_performed": False,
            "qualification_performed": False,
            "policy_mode": mode,
            "value_check": vc,
            "warning_text": vc["warning_text"],
            "mandatory_user_warning": True,
        }

    if mode == "ask_card":
        return {
            "schema_version": 1,
            "triggered": True,
            "outcome": "approval_card_required",
            "saved": False,
            "activation_performed": False,
            "qualification_performed": False,
            "policy_mode": mode,
            "value_check": vc,
            "warning_text": vc["warning_text"],
            "mandatory_user_warning": True,
        }

    # free_reign: may save an inert candidate ONLY (never activate/qualify/publish),
    # always carrying the mandatory user warning.
    captured = capture_fn(vc) if callable(capture_fn) else None
    return {
        "schema_version": 1,
        "triggered": True,
        "outcome": "inert_candidate_saved" if captured is not None else "ready_to_capture",
        "saved": captured is not None,
        "candidate": captured,
        "activation_performed": False,
        "qualification_performed": False,
        "policy_mode": mode,
        "value_check": vc,
        "warning_text": vc["warning_text"],
        "mandatory_user_warning": True,
    }
