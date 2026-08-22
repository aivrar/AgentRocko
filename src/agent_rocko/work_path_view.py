"""Thin view adapter over Agent Rocko work-path state.

This module deliberately avoids importing the (possibly still missing)
``work_path`` module or any concrete Agent Rocko model so the view stays a
thin adapter over whatever path state objects/dicts already exist or will
exist. It reads fields through duck-typed attribute/dict access and never
fabricates fields or conflates a receipt with a session.
"""

from __future__ import annotations

from typing import Any, Dict, List


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` from a mapping key or an object attribute."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _operation_status(path: Any) -> str:
    status = _field(path, "operation_status")
    if status is None:
        status = _field(path, "status")
    return str(status) if status is not None else "unknown"


def _is_complete(path: Any) -> bool:
    explicit = _field(path, "complete", None)
    # A work-path object has a ``complete(...)`` transition method.  Treat only
    # an explicit boolean data field as completion state; bound methods are not
    # state and must never make an in-progress path look complete.
    if isinstance(explicit, bool):
        return explicit
    return _operation_status(path) in {"complete", "completed", "done", "finished"}


def _serialize(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    for method_name in ("to_dict", "as_dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            return method()
    return value


def render(path: Any) -> Dict[str, Any]:
    """Render a work-path state object/dict into a presentation dict.

    Returns the session (never derived from a receipt), the operation status,
    the inspection paths, the assignment, the receipt ids only when the
    operation is complete, and whether the path can continue after reload.
    """
    session = _field(path, "session")
    if session is None:
        session = _field(path, "session_id")
    if session is None:
        chat = _field(path, "chat")
        session = _field(chat, "session") if chat is not None else None
    session = _serialize(session)

    status = _operation_status(path)

    inspection_paths = _field(path, "inspection_paths")
    if inspection_paths is None:
        inspection_paths = _field(path, "inspect_paths")
    if inspection_paths is None:
        inspection_paths = []

    assignment = _serialize(_field(path, "assignment"))

    complete = _is_complete(path)
    receipt_ids: List[Any] = []
    if complete:
        receipts = _field(path, "receipt_ids")
        if receipts:
            receipt_ids = list(receipts)
        else:
            receipt = _field(path, "completion_receipt")
            receipt_id = _field(receipt, "receipt_id")
            if receipt_id:
                receipt_ids = [receipt_id]
            else:
                verification = _field(path, "verification")
                verification_receipt = _field(verification, "receipt")
                receipt_id = _field(verification_receipt, "receipt_id")
                if receipt_id:
                    receipt_ids = [receipt_id]

    can_continue = _field(path, "can_continue_after_reload")
    if can_continue is None:
        can_continue = _field(path, "continue_after_reload")
    if can_continue is None:
        can_continue = status not in {"completed", "stopped", "cancelled"}
    can_continue = bool(can_continue)

    return {
        "session": session,
        "operation_status": status,
        "inspection_paths": list(inspection_paths),
        "assignment": assignment,
        "receipt_ids": receipt_ids if complete else None,
        "can_continue_after_reload": can_continue,
    }
