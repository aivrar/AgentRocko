"""Single-source scoped MCP surface for native Codex and Grok turns.

The bridge mints one delegation packet per native turn.  Both native runtime
adapters must expose and report exactly the same tools from that packet; a
provider-specific copy of these groups previously let connector tools vanish
from Codex while remaining available to Grok.
"""

from __future__ import annotations

from typing import Any, Mapping


FLEET_TOOLS = (
    "fleet_status", "delegate_task", "delegate_tasks", "helper_result",
)
TEAM_CONTROL_TOOLS = (
    "fleet_team_catalog", "fleet_team_plan", "fleet_team_apply",
    "fleet_team_status", "fleet_team_release",
)
WORKSPACE_TOOLS = (
    "workspace_status", "workspace_refresh", "workspace_git_snapshot",
    "workspace_publication_manifest", "workspace_inventory",
    "workspace_search", "workspace_describe", "workspace_read",
)
OPERATION_TOOLS = (
    "operation_status", "operation_steering", "operation_update_checklist",
    "operation_append_checklist", "operation_accept_review_tasks",
    "operation_promote_advisory",
    "operation_update_contract", "operation_configure_review_policy",
    "operation_refine_checklist_item",
    "operation_transition",
    "operation_complete", "operation_git_publish", "operation_git_checkpoint",
)
BROWSER_TOOLS = (
    "workspace_preview_start", "workspace_preview_status",
    "workspace_preview_stop", "browser_health", "browser_snapshot",
    "browser_observe", "browser_act", "browser_screenshot", "browser_close",
)
VISION_TOOLS = ("describe_image",)

_SCOPE_KEYS = frozenset({
    "fleet_enabled", "workspace_enabled", "operation_enabled",
    "browser_enabled", "vision_enabled", "team_control_enabled", "system_enabled",
    "system_tools", "connector_enabled", "connector_tools",
})


def delegation_scope(delegation: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one server-minted scope while preserving legacy packets."""

    legacy_scope = not any(key in delegation for key in _SCOPE_KEYS)

    def names(key: str) -> tuple[str, ...]:
        raw = delegation.get(key)
        if not isinstance(raw, (list, tuple)):
            return ()
        return tuple(dict.fromkeys(
            str(name).strip() for name in raw if str(name).strip()
        ))

    system_tools = names("system_tools")
    connector_tools = names("connector_tools")
    return {
        "fleet_enabled": bool(delegation.get("fleet_enabled", legacy_scope)),
        "workspace_enabled": bool(
            delegation.get("workspace_enabled", legacy_scope)
        ),
        "operation_enabled": bool(
            delegation.get("operation_enabled", legacy_scope)
        ),
        "browser_enabled": bool(delegation.get("browser_enabled")),
        "vision_enabled": bool(delegation.get("vision_enabled")),
        "team_control_enabled": bool(
            delegation.get("team_control_enabled")
        ),
        "system_tools": (
            system_tools if delegation.get("system_enabled") else ()
        ),
        "connector_tools": (
            connector_tools if delegation.get("connector_enabled") else ()
        ),
    }


def scoped_tool_names(
    delegation: Mapping[str, Any] | None,
    *,
    require_transport: bool = True,
) -> tuple[str, ...]:
    """Return the exact, ordered TQ MCP manifest for one delegation packet."""

    if not isinstance(delegation, Mapping):
        return ()
    if require_transport and (
        not str(delegation.get("token") or "").strip()
        or not str(delegation.get("bridge_url") or "").strip()
    ):
        return ()
    scope = delegation_scope(delegation)
    tools: tuple[str, ...] = ()
    if scope["fleet_enabled"]:
        tools += FLEET_TOOLS
    if scope["team_control_enabled"]:
        tools += TEAM_CONTROL_TOOLS
    if scope["workspace_enabled"]:
        workspace_tools = WORKSPACE_TOOLS
        if delegation.get("workspace_refresh_enabled") is False:
            workspace_tools = tuple(
                name for name in workspace_tools
                if name != "workspace_refresh"
            )
        tools += workspace_tools
    if scope["operation_enabled"]:
        tools += OPERATION_TOOLS
    if scope["browser_enabled"]:
        tools += BROWSER_TOOLS
    if scope["vision_enabled"]:
        tools += VISION_TOOLS
    tools += tuple(scope["system_tools"])
    tools += tuple(scope["connector_tools"])
    return tuple(dict.fromkeys(tools))
