"""Bounded schema suggestions after a durable, effect-free input rejection."""
import json
from collections.abc import Mapping, Collection

from .mediated_tool_contracts import MediatedToolReceipt


SOURCE_TOOL = "application.orchestrators.manage"
SOURCE_VERSION = "1.2.0"
SOURCE_VERSIONS = frozenset({SOURCE_VERSION, "1.3.0", "1.4.0", "1.5.0", "1.6.0", "1.6.1", "1.7.0", "1.7.1"})
_TARGETS = {
    "create": "application.orchestrators.create",
    "create_workflow": "application.orchestrators.create_workflow",
}


def corrective_tool_id(
    tool_id: str, tool_version: str, arguments: Mapping,
    receipt: MediatedToolReceipt, available: Collection[str],
) -> str | None:
    """Select from trusted names, never from tool output or error-message text.

    The caller supplies a receipt verified by the executor and its routed catalog.
    This suggests a schema only; the typed call still needs ordinary authorization.
    """
    if (tool_id != SOURCE_TOOL or tool_version not in SOURCE_VERSIONS
            or receipt.decision != "deny" or receipt.error_code != "invalid_arguments"
            or receipt.status != "failed" or receipt.prepared_event_hash is not None
            or receipt.approval_id is not None):
        return None
    if tool_version in {"1.6.1", "1.7.1"}:
        from .structured_application_inputs import legacy_arguments
        try:
            arguments = legacy_arguments(arguments, limit=4096)
        except (TypeError, ValueError):
            return None
    raw = arguments.get("payload_json")
    if not isinstance(raw, str) or len(raw) > 64 * 1024:
        return None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    action = payload.get("action") if isinstance(payload, dict) else None
    target = _TARGETS.get(action) if isinstance(action, str) else None
    if tool_version == "1.4.0" and action == "run_workflow":
        target = "application.orchestrators.run_workflow"
    return target if target in available else None
