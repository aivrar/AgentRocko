"""Agent tools for safe workspace checkpoints and reviewed promotion."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .agent_context import (
    get_managed_workspace_root,
    get_profile,
    get_session_id,
)
from .agent_tools import register_tool
from .conversation_history import ConversationHistoryValidation
from .hindsight_context import ensure_runtime_history_scope
from .workspace_control import get_workspace_control_service, stable_workspace_id


def _request_identity() -> tuple[str, Path]:
    session_id = str(get_session_id() or "").strip()
    workspace_root = str(get_managed_workspace_root() or "").strip()
    if not session_id:
        raise ConversationHistoryValidation("workspace operation requires a chat session")
    if not workspace_root:
        raise ConversationHistoryValidation(
            "workspace operation requires a request-scoped workspace"
        )
    root = Path(workspace_root).resolve(strict=True)
    digest = hashlib.sha256(
        os.path.normcase(str(root)).encode("utf-8")
    ).hexdigest()
    service = get_workspace_control_service()
    ensure_runtime_history_scope(
        service.history,
        session_id,
        workspace_id=stable_workspace_id(root),
        workspace_root_sha256=digest,
    )
    return session_id, root


def _result(action: str, call) -> str:
    try:
        value = call()
        return json.dumps({"ok": True, "action": action, "result": value})
    except Exception as exc:  # noqa: BLE001 - typed JSON at the model boundary
        return json.dumps(
            {
                "ok": False,
                "action": action,
                "error": str(exc),
                "error_type": type(exc).__name__,
            }
        )


@register_tool(
    "workspace_checkpoint_capture",
    "Capture one exact bounded checkpoint of the active request workspace. "
    "This is read-only for the source tree and stores a verified immutable archive.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_checkpoint_capture() -> str:
    def call():
        session_id, root = _request_identity()
        return get_workspace_control_service().capture(root, session_id=session_id)

    return _result("capture", call)


@register_tool(
    "workspace_checkpoint_list",
    "List bounded checkpoint metadata for the active request workspace.",
    category="workflow",
)
def workspace_checkpoint_list(limit: int = 20) -> str:
    def call():
        _, root = _request_identity()
        bounded = max(1, min(int(limit), 100))
        return get_workspace_control_service().list_checkpoints_for_root(
            root, limit=bounded
        )

    return _result("list", call)


@register_tool(
    "workspace_checkpoint_materialize",
    "Restore one checkpoint into a new server-generated isolated experiment "
    "directory. The destination cannot be chosen by the model.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_checkpoint_materialize(checkpoint_id: str) -> str:
    def call():
        session_id, root = _request_identity()
        return get_workspace_control_service().materialize(
            checkpoint_id,
            session_id=session_id,
            source_workspace_root=root,
            holder_agent_id=f"profile:{get_profile()}",
        )

    return _result("materialize", call)


@register_tool(
    "workspace_checkpoint_compare",
    "Compare one managed experiment against its immutable checkpoint without "
    "mutating either workspace.",
    category="workflow",
)
def workspace_checkpoint_compare(
    checkpoint_id: str, experiment_workspace_id: str
) -> str:
    def call():
        _, root = _request_identity()
        service = get_workspace_control_service()
        service.assert_checkpoint_source(checkpoint_id, root)
        return service.compare(
            checkpoint_id,
            experiment_workspace_id=experiment_workspace_id,
        )

    return _result("compare", call)


@register_tool(
    "workspace_promotion_plan",
    "Create an immutable path-by-path promotion plan from one managed "
    "experiment to the active request workspace. This does not apply changes.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_promotion_plan(
    checkpoint_id: str, experiment_workspace_id: str
) -> str:
    def call():
        session_id, root = _request_identity()
        service = get_workspace_control_service()
        service.assert_checkpoint_source(checkpoint_id, root)
        return service.plan_promotion(
            checkpoint_id,
            experiment_workspace_id=experiment_workspace_id,
            planner_session_id=session_id,
            planner_agent_id=f"profile:{get_profile()}",
        )

    return _result("plan_promotion", call)


@register_tool(
    "workspace_promotion_review",
    "For an independent reviewer profile only: durably approve exact ready "
    "paths or reject one promotion plan. This never mutates workspace files.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_promotion_review(
    plan_event_id: str,
    decision: str,
    reason: str,
    selected_paths_json: str = "[]",
) -> str:
    def call():
        profile = str(get_profile() or "").strip().lower()
        if "reviewer" not in profile:
            raise ConversationHistoryValidation(
                "promotion review requires a reviewer profile"
            )
        session_id, root = _request_identity()
        try:
            selected = json.loads(selected_paths_json or "[]")
        except json.JSONDecodeError as exc:
            raise ConversationHistoryValidation(
                "selected_paths_json must be valid JSON"
            ) from exc
        if not isinstance(selected, list) or not all(
            isinstance(path, str) for path in selected
        ):
            raise ConversationHistoryValidation(
                "selected_paths_json must contain a text array"
            )
        service = get_workspace_control_service()
        service.assert_plan_target(plan_event_id, root)
        return service.review_promotion(
            plan_event_id,
            reviewer_session_id=session_id,
            reviewer_authority=f"agent-profile:{profile}",
            reviewer_agent_id=f"profile:{profile}",
            decision=decision,
            reason=reason,
            selected_paths=selected,
        )

    return _result("review_promotion", call)


@register_tool(
    "workspace_promotion_apply_reviewed",
    "Apply only the exact paths in a durable approved promotion review to the "
    "active request workspace. Every path is independently hash-checked, backed "
    "up, applied atomically, and receipt-recorded; interrupted calls are restartable.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_promotion_apply_reviewed(
    review_event_id: str, max_paths: int = 100
) -> str:
    def call():
        session_id, root = _request_identity()
        return get_workspace_control_service().apply_reviewed(
            review_event_id,
            holder_session_id=session_id,
            active_workspace_root=root,
            holder_agent_id=f"profile:{get_profile()}",
            max_paths=max(1, min(int(max_paths), 500)),
        )

    return _result("apply_reviewed", call)


@register_tool(
    "workspace_branch",
    "Use the safe workspace-history workflow with one action: list, capture, "
    "materialize, compare, plan_promotion, or apply_reviewed. Destinations are "
    "server-generated and apply_reviewed still requires a durable reviewer approval.",
    category="workflow",
    parallel_safe=False,
    retryable=False,
)
def workspace_branch(
    action: str,
    checkpoint_id: str = "",
    experiment_workspace_id: str = "",
    review_event_id: str = "",
    max_paths: int = 100,
) -> str:
    selected = str(action or "").strip().lower()
    calls = {
        "list": lambda: workspace_checkpoint_list(),
        "capture": workspace_checkpoint_capture,
        "materialize": lambda: workspace_checkpoint_materialize(checkpoint_id),
        "compare": lambda: workspace_checkpoint_compare(
            checkpoint_id, experiment_workspace_id
        ),
        "plan_promotion": lambda: workspace_promotion_plan(
            checkpoint_id, experiment_workspace_id
        ),
        "apply_reviewed": lambda: workspace_promotion_apply_reviewed(
            review_event_id, max_paths
        ),
    }
    call = calls.get(selected)
    if call is None:
        return json.dumps(
            {
                "ok": False,
                "action": selected,
                "error": "action must be list, capture, materialize, compare, "
                "plan_promotion, or apply_reviewed",
            }
        )
    return call()
