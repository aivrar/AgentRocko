"""Bounded cross-chat oversight without creating a second orchestrator."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from .conversation_history import (
    ConversationEvent,
    ConversationHistoryConflict,
    ConversationHistoryStore,
    ConversationHistoryValidation,
    redact_history_text,
)


MAX_DIRECTIVE_CHARACTERS = 4_000
MAX_PENDING_DIRECTIVES = 20


@dataclass(frozen=True, slots=True)
class ControlDirectiveContext:
    prompt_block: str
    events: tuple[ConversationEvent, ...]

    @property
    def receipt(self) -> dict[str, Any]:
        return {
            "directive_event_ids": [event.event_id for event in self.events],
            "directive_count": len(self.events),
            "prompt_characters": len(self.prompt_block),
            "directive_content_retained": False,
        }


class ConversationControlService:
    """Read aggregate state and leave bounded next-turn directives."""

    def __init__(self, history: ConversationHistoryStore) -> None:
        self.history = history

    def overview(self, *, limit: int = 50) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        sessions = self.history.list_sessions(limit=limit)
        try:
            from agent import managed_operations

            operations = managed_operations.list_operations(
                include_terminal=True, limit=limit
            )
        except (ImportError, OSError, RuntimeError, TypeError, ValueError):
            operations = []
        pending_counts = self._pending_counts(
            [session.session_id for session in sessions]
        )
        by_session: dict[str, list[dict[str, Any]]] = {}
        operation_rows: list[dict[str, Any]] = []
        for operation in operations:
            owner = str(operation.get("owner_session_id") or "")
            supervisor = operation.get("supervisor") or {}
            checklist = (operation.get("contract") or {}).get("checklist") or []
            row = {
                "operation_id": str(operation.get("operation_id") or ""),
                "owner_session_id": owner,
                "title": str(operation.get("title") or "")[:240],
                "state": str(operation.get("state") or ""),
                "execution_authorized": bool(operation.get("execution_authorized")),
                "supervisor_status": str(supervisor.get("status") or ""),
                "pending_steering": sum(
                    1 for item in operation.get("steering", []) if not item.get("delivered")
                ),
                "checklist_total": len(checklist),
                "checklist_pending": sum(
                    1
                    for item in checklist
                    if str(item.get("status") or "pending") not in {"passed", "waived"}
                ),
            }
            operation_rows.append(row)
            by_session.setdefault(owner, []).append(row)
        return {
            "sessions": [
                {
                    "session_id": session.session_id,
                    "title": session.title,
                    "mode": session.mode,
                    "workspace_id": session.workspace_id,
                    "branch_id": session.branch_id,
                    "updated_at_us": session.updated_at_us,
                    "message_count": session.message_count,
                    "event_count": session.event_count,
                    "pending_directives": pending_counts.get(session.session_id, 0),
                    "operations": by_session.get(session.session_id, []),
                    "live_control": (
                        "managed_operation"
                        if by_session.get(session.session_id)
                        else "next_turn_directive_only"
                    ),
                }
                for session in sessions
            ],
            "operations": operation_rows,
            "limits": {
                "sessions": limit,
                "pending_directives_per_session": MAX_PENDING_DIRECTIVES,
            },
        }

    def send_directive(
        self,
        *,
        source_session_id: str,
        target_session_id: str,
        message: str,
        authority: str,
    ) -> ConversationEvent:
        self.history.get_session(source_session_id)
        self.history.get_session(target_session_id)
        if source_session_id == target_session_id:
            raise ConversationHistoryValidation(
                "cross-chat directive target must differ from its source"
            )
        authority = str(authority or "").strip()[:160]
        if not authority:
            raise ConversationHistoryValidation("directive authority is required")
        message = str(message or "").strip()
        if not message:
            raise ConversationHistoryValidation("directive message is required")
        if len(message) > MAX_DIRECTIVE_CHARACTERS:
            raise ConversationHistoryValidation(
                f"directive exceeds {MAX_DIRECTIVE_CHARACTERS} characters"
            )
        if len(self.pending_directives(target_session_id)) >= MAX_PENDING_DIRECTIVES:
            raise ConversationHistoryConflict(
                "target chat has too many pending directives"
            )
        safe_text, redacted = redact_history_text(message)
        return self.history.append_events(
            target_session_id,
            [
                {
                    "event_id": f"control-directive:{uuid.uuid4().hex}",
                    "event_kind": "control_directive",
                    "role": "system",
                    "content_text": safe_text,
                    "metadata": {
                        "source_session_id": source_session_id,
                        "authority": authority,
                        "credential_or_size_redaction": redacted,
                        "delivery": "next_target_turn",
                    },
                    "occurred_at_us": time.time_ns() // 1_000,
                }
            ],
        )[0]

    def pending_directives(
        self, target_session_id: str, *, limit: int = MAX_PENDING_DIRECTIVES
    ) -> tuple[ConversationEvent, ...]:
        self.history.get_session(target_session_id)
        bounded = max(1, min(int(limit), MAX_PENDING_DIRECTIVES))
        connection = self.history._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT directive.event_id FROM history_events AS directive "
                "WHERE directive.session_id=? "
                "AND directive.event_kind='control_directive' "
                "AND NOT EXISTS ("
                " SELECT 1 FROM history_events AS ack "
                " WHERE ack.session_id=directive.session_id "
                " AND ack.event_kind='control_directive_ack' "
                " AND ack.parent_event_id=directive.event_id"
                ") ORDER BY directive.sequence ASC LIMIT ?",
                (target_session_id, bounded),
            ).fetchall()
        finally:
            connection.close()
        ids = [str(row["event_id"]) for row in rows]
        if not ids:
            return ()
        by_id = {
            event.event_id: event for event in self.history.get_events_by_ids(ids)
        }
        return tuple(by_id[event_id] for event_id in ids if event_id in by_id)

    def context_for_session(
        self, target_session_id: str
    ) -> ControlDirectiveContext:
        pending = self.pending_directives(target_session_id)
        if not pending:
            return ControlDirectiveContext("", ())
        lines = [
            "<pending_cross_chat_directives>\n",
            "These authenticated directives were sent by another TQ chat. "
            "Apply them only when compatible with this chat's user request, "
            "scope, and current source; report conflicts rather than guessing.\n",
        ]
        for event in pending:
            source = str(event.metadata.get("source_session_id") or "")
            lines.append(
                f"- id={event.event_id} source={source}: {event.content_text}\n"
            )
        lines.append("</pending_cross_chat_directives>")
        return ControlDirectiveContext("".join(lines), pending)

    def _pending_counts(self, session_ids: list[str]) -> dict[str, int]:
        if not session_ids:
            return {}
        placeholders = ",".join("?" for _ in session_ids)
        connection = self.history._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT directive.session_id,COUNT(*) AS pending_count "
                "FROM history_events AS directive "
                "WHERE directive.event_kind='control_directive' "
                f"AND directive.session_id IN ({placeholders}) "
                "AND NOT EXISTS ("
                " SELECT 1 FROM history_events AS ack "
                " WHERE ack.session_id=directive.session_id "
                " AND ack.event_kind='control_directive_ack' "
                " AND ack.parent_event_id=directive.event_id"
                ") GROUP BY directive.session_id",
                session_ids,
            ).fetchall()
        finally:
            connection.close()
        return {str(row["session_id"]): int(row["pending_count"]) for row in rows}


def serialize_control_event(event: ConversationEvent) -> dict[str, Any]:
    return asdict(event)
