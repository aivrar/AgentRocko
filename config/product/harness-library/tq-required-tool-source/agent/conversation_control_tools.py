"""Main-orchestrator tools for bounded cross-chat oversight."""

from __future__ import annotations

import json

from .agent_context import get_profile, get_session_id
from .agent_tools import register_tool
from .conversation_control import ConversationControlService
from .conversation_history import ConversationHistoryValidation
from .conversation_history_api import _history_store


def _orchestrator_identity() -> tuple[str, str]:
    profile = str(get_profile() or "").strip().lower()
    session_id = str(get_session_id() or "").strip()
    if profile != "orchestrator":
        raise ConversationHistoryValidation(
            "cross-chat control requires the orchestrator profile"
        )
    if not session_id:
        raise ConversationHistoryValidation("cross-chat control requires a session")
    return profile, session_id


def _json_result(action, call) -> str:
    try:
        return json.dumps({"ok": True, "action": action, "result": call()})
    except Exception as exc:  # noqa: BLE001 - typed tool boundary
        return json.dumps(
            {
                "ok": False,
                "action": action,
                "error": str(exc),
                "error_type": type(exc).__name__,
            }
        )


@register_tool(
    "conversation_control_overview",
    "List bounded metadata for recent chats and managed operations, including "
    "state, pending work, and which controls are actually available. No transcript "
    "content is returned.",
    category="orchestrator",
)
def conversation_control_overview(limit: int = 50) -> str:
    def call():
        _orchestrator_identity()
        return ConversationControlService(_history_store()).overview(
            limit=max(1, min(int(limit), 100))
        )

    return _json_result("overview", call)


@register_tool(
    "conversation_control_directive",
    "Send one bounded directive to another ordinary chat. It is durably "
    "delivered on that chat's next turn; this does not pretend an idle chat is running.",
    category="orchestrator",
    parallel_safe=False,
    retryable=False,
)
def conversation_control_directive(target_session_id: str, message: str) -> str:
    def call():
        profile, source_session_id = _orchestrator_identity()
        event = ConversationControlService(_history_store()).send_directive(
            source_session_id=source_session_id,
            target_session_id=target_session_id,
            message=message,
            authority=f"agent-profile:{profile}",
        )
        return {
            "event_id": event.event_id,
            "target_session_id": target_session_id,
            "delivery": "next_target_turn",
        }

    return _json_result("directive", call)


@register_tool(
    "conversation_control_steer_operation",
    "Queue a bounded steering message for another durable managed operation. "
    "The owning supervisor receives it between turns.",
    category="orchestrator",
    parallel_safe=False,
    retryable=False,
)
def conversation_control_steer_operation(operation_id: str, message: str) -> str:
    def call():
        profile, source_session_id = _orchestrator_identity()
        from agent import managed_operations

        record = managed_operations.steer(
            operation_id,
            message,
            actor=f"{profile}:{source_session_id}",
        )
        return {
            "operation_id": operation_id,
            "state": str(record.get("state") or ""),
            "delivery": "next_supervisor_turn",
        }

    return _json_result("steer_operation", call)
