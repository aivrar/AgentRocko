"""Additive HTTP handlers for the versioned conversation/session graph.

These endpoints deliberately do not replace ``/api/agent/history`` or
``/api/agent/sessions`` yet. The existing transcript remains authoritative
until migration, backup/recovery, and served-UI parity have passed.
"""

from __future__ import annotations

import os
import threading
from dataclasses import asdict
from typing import Any, Callable, Mapping

from bridge_common import MEMORY_DIR

from .conversation_history import (
    ConversationHistoryConflict,
    ConversationHistoryError,
    ConversationHistoryStore,
    ConversationHistoryValidation,
)
from .conversation_sessions import ConversationSessionService


HISTORY_DATABASE_NAME = "conversation_history.db"
_store_lock = threading.Lock()
_store_instance: ConversationHistoryStore | None = None


def _history_store() -> ConversationHistoryStore:
    global _store_instance
    with _store_lock:
        if _store_instance is None:
            _store_instance = ConversationHistoryStore(
                os.path.join(MEMORY_DIR, HISTORY_DATABASE_NAME)
            )
        return _store_instance


def _session_service() -> ConversationSessionService:
    return ConversationSessionService(_history_store())


def _query_text(
    query: Mapping[str, list[str]],
    name: str,
    *,
    required: bool = False,
) -> str:
    values = query.get(name, [])
    value = values[0] if values else ""
    if not isinstance(value, str):
        raise ConversationHistoryValidation(f"{name} must be text")
    if required and not value.strip():
        raise ConversationHistoryValidation(f"missing query parameter: {name}")
    return value.strip()


def _query_many(query: Mapping[str, list[str]], name: str) -> list[str]:
    values = query.get(name, [])
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ConversationHistoryValidation(f"{name} must be repeated text values")
    return [value.strip() for value in values if value.strip()]


def _query_int(
    query: Mapping[str, list[str]],
    name: str,
    *,
    default: int | None = None,
) -> int | None:
    text = _query_text(query, name)
    if not text:
        return default
    try:
        return int(text)
    except ValueError as exc:
        raise ConversationHistoryValidation(f"{name} must be an integer") from exc


def _body_text(
    body: Mapping[str, Any],
    name: str,
    *,
    required: bool = False,
) -> str:
    value = body.get(name, "")
    if not isinstance(value, str):
        raise ConversationHistoryValidation(f"{name} must be text")
    if required and not value.strip():
        raise ConversationHistoryValidation(f"missing body field: {name}")
    return value.strip()


def _record(value: Any) -> dict[str, Any]:
    return asdict(value)


def _respond(
    handler: Any,
    operation: Callable[[], dict[str, Any]],
    *,
    conflict_status: int = 404,
) -> None:
    try:
        handler._json(operation())
    except ConversationHistoryValidation as exc:
        handler._json({"ok": False, "error": str(exc)}, 400)
    except ConversationHistoryConflict as exc:
        handler._json({"ok": False, "error": str(exc)}, conflict_status)
    except ConversationHistoryError as exc:
        handler._json({"ok": False, "error": str(exc)}, 500)


def handle_session_graph_status(handler: Any, path: str, query: Mapping[str, list[str]]) -> None:
    del path, query

    def operation() -> dict[str, Any]:
        health = _history_store().health()
        return {
            "ok": bool(health["ok"]),
            "authority": "verified_hybrid_per_session",
            "transcript_body_authority": "agent_memory.db",
            "session_graph_authority_requires_parity": True,
            "live_transcript_authority": False,
            "health": health,
        }

    _respond(handler, operation)


def handle_session_graph_authority(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    """Report the verified authority split for one canonical chat."""

    del path

    def operation() -> dict[str, Any]:
        from agent.agent_memory import MEMORY_DB
        from .conversation_authority import ConversationAuthorityService

        authority = ConversationAuthorityService(
            MEMORY_DB, _history_store()
        ).assess(_query_text(query, "session_id", required=True))
        return {"ok": True, "authority": authority.to_dict()}

    _respond(handler, operation, conflict_status=409)


def handle_session_graph_authority_advance(
    handler: Any,
    path: str,
    query: Mapping[str, list[str]],
    body: Mapping[str, Any] | None = None,
) -> None:
    """Boundedly advance canonical mirroring, then prove or reject parity."""

    del path, query
    payload: Mapping[str, Any] = body if isinstance(body, Mapping) else {}

    def operation() -> dict[str, Any]:
        from agent.agent_memory import MEMORY_DB
        from .conversation_authority import ConversationAuthorityService

        batch_size = payload.get("batch_size", 500)
        max_batches = payload.get("max_batches", 8)
        if isinstance(batch_size, bool) or not isinstance(batch_size, int):
            raise ConversationHistoryValidation("batch_size must be an integer")
        if isinstance(max_batches, bool) or not isinstance(max_batches, int):
            raise ConversationHistoryValidation("max_batches must be an integer")
        batch_size = max(1, min(batch_size, 500))
        max_batches = max(1, min(max_batches, 32))
        authority = ConversationAuthorityService(
            MEMORY_DB, _history_store()
        ).advance_and_assess(
            _body_text(payload, "session_id", required=True),
            batch_size=batch_size,
            max_batches=max_batches,
        )
        return {"ok": True, "authority": authority.to_dict()}

    _respond(handler, operation, conflict_status=409)


def handle_session_graph_sessions(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        sessions = _history_store().list_sessions(
            limit=_query_int(query, "limit", default=100),
            before_updated_at_us=_query_int(query, "before_updated_at_us"),
            before_session_id=_query_text(query, "before_session_id"),
            workspace_id=_query_text(query, "workspace_id"),
        )
        next_cursor = None
        if sessions:
            last = sessions[-1]
            next_cursor = {
                "before_updated_at_us": last.updated_at_us,
                "before_session_id": last.session_id,
            }
        return {
            "ok": True,
            "sessions": [_record(session) for session in sessions],
            "next_cursor": next_cursor,
            "live_transcript_authority": False,
        }

    _respond(handler, operation)


def handle_session_graph_events(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        session_id = _query_text(query, "session_id", required=True)
        events = _history_store().get_events(
            session_id,
            limit=_query_int(query, "limit", default=100),
            before_sequence=_query_int(query, "before_sequence"),
            after_sequence=_query_int(query, "after_sequence"),
            event_kinds=_query_many(query, "event_kind"),
        )
        return {
            "ok": True,
            "session_id": session_id,
            "events": [_record(event) for event in events],
            "oldest_sequence": events[0].sequence if events else None,
            "newest_sequence": events[-1].sequence if events else None,
        }

    _respond(handler, operation)


def handle_session_graph_search(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        results = _history_store().search_events(
            _query_text(query, "q", required=True),
            limit=_query_int(query, "limit", default=50),
            session_id=_query_text(query, "session_id"),
            event_kinds=_query_many(query, "event_kind"),
            roles=_query_many(query, "role"),
            occurred_from_us=_query_int(query, "occurred_from_us"),
            occurred_to_us=_query_int(query, "occurred_to_us"),
        )
        return {"ok": True, "results": results, "count": len(results)}

    _respond(handler, operation)


def handle_session_graph_lineage(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        session_id = _query_text(query, "session_id", required=True)
        lineage = _history_store().lineage(session_id)
        return {
            "ok": True,
            "session_id": session_id,
            "lineage": [_record(session) for session in lineage],
        }

    _respond(handler, operation)


def handle_session_graph_children(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        session_id = _query_text(query, "session_id", required=True)
        children = _history_store().children(
            session_id,
            limit=_query_int(query, "limit", default=100),
            after_created_at_us=_query_int(query, "after_created_at_us"),
            after_session_id=_query_text(query, "after_session_id"),
        )
        next_cursor = None
        if children:
            last = children[-1]
            next_cursor = {
                "after_created_at_us": last.created_at_us,
                "after_session_id": last.session_id,
            }
        return {
            "ok": True,
            "session_id": session_id,
            "children": [_record(child) for child in children],
            "next_cursor": next_cursor,
        }

    _respond(handler, operation)


def handle_session_graph_context(
    handler: Any, path: str, query: Mapping[str, list[str]]
) -> None:
    del path

    def operation() -> dict[str, Any]:
        projection = _session_service().project_context(
            _query_text(query, "session_id", required=True),
            max_events=_query_int(query, "max_events", default=200),
            max_characters=_query_int(query, "max_characters", default=262_144),
        )
        return {"ok": True, "projection": _record(projection)}

    _respond(handler, operation)


def handle_session_graph_create(
    handler: Any,
    path: str,
    query: Mapping[str, list[str]],
    body: Mapping[str, Any] | None = None,
) -> None:
    del path, query
    payload: Mapping[str, Any] = body if isinstance(body, Mapping) else {}

    def operation() -> dict[str, Any]:
        action = _body_text(payload, "action", required=True)
        service = _session_service()
        session_id = _body_text(payload, "session_id")
        title = _body_text(payload, "title")
        if action in {"fresh", "sterile"}:
            metadata = payload.get("metadata", {})
            if not isinstance(metadata, Mapping):
                raise ConversationHistoryValidation("metadata must be an object")
            session = service.fresh_chat(
                sterile=action == "sterile",
                title=title,
                workspace_id=_body_text(payload, "workspace_id"),
                branch_id=_body_text(payload, "branch_id"),
                metadata=dict(metadata),
                session_id=session_id,
            )
        elif action == "fork_conversation":
            session = service.fork_conversation(
                _body_text(payload, "parent_session_id", required=True),
                _body_text(payload, "fork_event_id", required=True),
                title=title,
                current_workspace_id=_body_text(payload, "workspace_id"),
                current_branch_id=_body_text(payload, "branch_id"),
                session_id=session_id,
            )
        elif action == "fork_experiment":
            session = service.fork_experiment(
                _body_text(payload, "parent_session_id", required=True),
                _body_text(payload, "fork_event_id", required=True),
                historical_workspace_id=_body_text(
                    payload, "historical_workspace_id", required=True
                ),
                workspace_checkpoint_id=_body_text(
                    payload, "workspace_checkpoint_id", required=True
                ),
                experiment_branch_id=_body_text(
                    payload, "experiment_branch_id", required=True
                ),
                title=title,
                session_id=session_id,
            )
        elif action == "resume_summary":
            session = service.resume_from_summary(
                _body_text(payload, "parent_session_id", required=True),
                _body_text(payload, "summary_event_id", required=True),
                title=title,
                workspace_id=_body_text(payload, "workspace_id"),
                branch_id=_body_text(payload, "branch_id"),
                session_id=session_id,
            )
        else:
            raise ConversationHistoryValidation(f"unsupported session action: {action}")
        return {
            "ok": True,
            "session": _record(session),
            "live_transcript_authority": False,
        }

    _respond(handler, operation, conflict_status=409)
