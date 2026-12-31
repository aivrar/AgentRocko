"""External account connectors (GitHub, Gmail, Outlook, Discord, Telegram, X).

Two capabilities keep account authorization operator-owned, as in the TQ donor:

* ``connectors.manage`` is first-party-UI only: provider registration, OAuth or
  token connection, policy, disconnect and audit.  Models never authorize
  accounts.
* ``connectors.invoke`` is model-callable: exact ``provider.operation`` actions
  whose read/write/destructive effect comes from the donor's authoritative
  effect table.  Each connection additionally enforces its own read/write
  policy (read-only by default), and AR's mediated catalog requires approval for
  every non-read action.

Tokens live only in AR's encrypted connector vault; SQLite holds safe metadata.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .connectors.core import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermissionError,
    ConnectorPolicyError,
    ConnectorStore,
    normalize_policy,
)
from .connectors.providers import CONNECTOR_TOOL_EFFECTS, GITHUB_TOOL_OPERATIONS, github_merge_flags
from .connectors.runtime import ConnectorManager
from .connectors.access_rules import ConnectorCaller, require_account_access
from .provider_credentials import ProviderCredentialAuthority
from .upstream_bugfix_contribution import (
    MODES as UPSTREAM_MODES,
    PREFERENCE_FIELDS as UPSTREAM_PREFERENCE_FIELDS,
    READ_PREFERENCES_ACTION,
    SET_PREFERENCES_ACTION,
    UpstreamContributionError,
    UpstreamPreferencesConflict,
    UpstreamContributionPreferencesStore,
    preference_action_fields,
    preference_change_needs_card,
    register_active_preferences_store,
)

CONNECTOR_OAUTH_CALLBACK_PATH = "/api/connectors/oauth/callback"
_VAULT_PROVIDER = "connector"
# Connector tokens are not bound to a model endpoint; ".invalid" is reserved
# (RFC 6761) so this vault label can never resolve or be mistaken for one.
_VAULT_BASE_URL = "https://connectors.invalid"
_MAX_ARGUMENTS = 32

# Donor tool-name prefix -> connector provider id.
_TOOL_PREFIX_PROVIDERS = {
    "gmail_": "gmail",
    "outlook_": "microsoft_mail",
    "discord_": "discord",
    "telegram_": "telegram",
    "x_": "x",
}
# AR's reviewed Git publication owns pushing local workspace changes; the
# donor's GitHub-API workspace publisher is intentionally not a second path.
_RETIRED_TOOLS = frozenset({"github_publish_workspace_changes"})


def _operations() -> dict[str, tuple[str, str, str, str]]:
    """action -> (provider, operation, effect, donor tool name)."""
    table: dict[str, tuple[str, str, str, str]] = {}
    for tool, (operation, effect) in GITHUB_TOOL_OPERATIONS.items():
        if tool not in _RETIRED_TOOLS:
            table[f"github.{operation}"] = ("github", operation, effect, tool)
    for tool, effect in CONNECTOR_TOOL_EFFECTS.items():
        for prefix, provider in _TOOL_PREFIX_PROVIDERS.items():
            if tool.startswith(prefix):
                operation = tool[len(prefix):]
                table[f"{provider}.{operation}"] = (provider, operation, effect, tool)
    return table


CONNECTOR_OPERATIONS = _operations()
# Community self-healing: AR settings actions (no provider call). Changing them
# to automatic PRs or another upstream needs the person's card unless the local app does it.
UPSTREAM_PREVIEW_ACTION = "upstream_contribution_preview"
UPSTREAM_BUG_PREVIEW_ACTION = "upstream_bug_report_preview"
UPSTREAM_READ_ACTIONS = frozenset({READ_PREFERENCES_ACTION, UPSTREAM_PREVIEW_ACTION, UPSTREAM_BUG_PREVIEW_ACTION})
UPSTREAM_EFFECT_ACTIONS = frozenset({
    SET_PREFERENCES_ACTION, "github.contribute_upstream_fix", "github.report_upstream_bug",
    "github.fork_repository", "github.sync_fork",
})
CONNECTOR_READ_ACTIONS = frozenset(
    {"accounts", "health", READ_PREFERENCES_ACTION, UPSTREAM_PREVIEW_ACTION, UPSTREAM_BUG_PREVIEW_ACTION}
    | {name for name, row in CONNECTOR_OPERATIONS.items() if row[2] == "read"}
)
# account_access changes which agent may use a connected account. It is an
# effect on connectors.invoke so it always carries the person's approval card
# (card-only even in Full auto, see task_execution_authorization).
ACCOUNT_ACCESS_ACTION = "account_access"
CONNECTOR_EFFECT_ACTIONS = frozenset(
    {ACCOUNT_ACCESS_ACTION, SET_PREFERENCES_ACTION}
    | {name for name, row in CONNECTOR_OPERATIONS.items() if row[2] in {"write", "destructive"}}
)
_ACCOUNT_ACCESS_FLAGS = ("allow_read", "allow_write", "allow_destructive")
_ACCOUNT_ACCESS_LISTS = ("github_repositories", "discord_channels", "telegram_chats", "email_recipients")
_GITHUB_STRICT_ARGUMENT_OPERATIONS = frozenset({
    "list_repositories", "create_repository", "update_repository", "delete_repository",
    "create_branch", "delete_branch", "create_or_update_file", "delete_file",
    "update_release", "delete_release", "upload_release_asset", "delete_release_asset",
})
_ACCOUNT_ACCESS_FIELDS = frozenset({
    "action", "connection_id", "expected_policy_sha256", "enable_for_self", *_ACCOUNT_ACCESS_FLAGS,
    *_ACCOUNT_ACCESS_LISTS, "allowed_tools", "allow_public_posts", "allow_all_repositories", "expires_at",
})
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class ConnectorVault:
    """Map donor secret references onto AR's encrypted credential authority."""

    def __init__(self, authority: ProviderCredentialAuthority) -> None:
        self._authority = authority

    @staticmethod
    def _reference(ref: str) -> str:
        # Donor refs look like "connector:<id>:access" / "connector-registration:<p>".
        nickname = str(ref or "").replace(":", ".")
        if not nickname or len(nickname) > 64:
            raise ConnectorError("Connector secret reference is invalid")
        return f"{_VAULT_PROVIDER}:{nickname}"

    def get(self, ref: str) -> str | None:
        return self._authority.get(self._reference(ref))

    def set(self, ref: str, value: str) -> None:
        provider, nickname = self._reference(ref).split(":", 1)
        self._authority.save(provider, nickname, value, base_url=_VAULT_BASE_URL)

    def delete(self, ref: str) -> bool:
        return self._authority.delete(self._reference(ref))


def build_connector_manager(state_root: str | Path, *, ingress_origin: str) -> ConnectorManager:
    root = Path(state_root) / "connectors"
    root.mkdir(parents=True, exist_ok=True)
    vault = ConnectorVault(ProviderCredentialAuthority(root / "vault"))
    preferences = UpstreamContributionPreferencesStore(Path(state_root))
    # The approval-card rules read the running app's preferences through this registration.
    register_active_preferences_store(preferences)
    return ConnectorManager(
        ConnectorStore(root / "connectors.sqlite3"),
        get_secret=vault.get,
        set_secret=vault.set,
        delete_secret=vault.delete,
        oauth_redirect_uri=f"{ingress_origin.rstrip('/')}{CONNECTOR_OAUTH_CALLBACK_PATH}",
        upstream_preferences=preferences,
    )


def _require_local_ui(context: ApplicationServiceContext) -> None:
    """Account authorization happens only in the local first-party app."""
    principal = context.principal
    if not (principal.authenticated and not principal.remote and principal.transport == "http"
            and principal.principal_id.startswith("first-party-ui:")):
        raise ApplicationServiceError(
            "connectors.local_ui_required", "Connect and manage accounts in the local Agent Rocko app.",
            status=403,
        )


def _caller(context: ApplicationServiceContext) -> ConnectorCaller:
    principal = context.principal
    if not principal.authenticated:
        raise ConnectorPolicyError("An authenticated account caller is required")
    local_ui = (not principal.remote and principal.transport == "http"
                and principal.principal_id.startswith("first-party-ui:"))
    # Public request/correlation IDs are not task authority. Only the internal
    # executor supplies a fenced mediated workload bound to the AR operation.
    operation_id = (context.operation_id if principal.transport == 'internal'
                    and context.mediated_workload_id is not None else None)
    return ConnectorCaller(principal.principal_id, operation_id, local_ui=local_ui)


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    extra = set(payload) - allowed
    if extra:
        hint = (
            ". Pass provider operation parameters inside 'arguments': {...} alongside 'action' and 'connection_id'."
            if "arguments" in allowed and "connection_id" in allowed else ""
        )
        raise ApplicationServiceError(
            "connectors.invalid_request", f"Unsupported fields: {', '.join(sorted(extra))}{hint}"
        )


def _text(payload: Mapping[str, Any], name: str, *, required: bool = True, maximum: int = 4096) -> str:
    value = payload.get(name, "")
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ApplicationServiceError("connectors.invalid_request", f"{name} must be bounded text")
    return value.strip()


def _thaw_json(value: Any, max_depth: int = 32) -> Any:
    """Plain dict/list copies of a frozen application-service payload (MappingProxyType/tuple)."""
    if max_depth < 0:
        raise ApplicationServiceError("connectors.invalid_request", "Connector JSON is nested too deeply")
    if isinstance(value, Mapping):
        return {key: _thaw_json(item, max_depth - 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_json(item, max_depth - 1) for item in value]
    return value


def _scopes(payload: Mapping[str, Any]) -> list[str] | None:
    scopes = payload.get("scopes")
    if scopes is None:
        return None
    if not isinstance(scopes, (list, tuple)) or not all(isinstance(s, str) for s in scopes):
        raise ApplicationServiceError("connectors.invalid_request", "scopes must be strings")
    return list(scopes)


class AccountAccessRequest(NamedTuple):
    connection_id: str
    expected_policy_sha256: str
    enable_for_self: bool
    policy: dict[str, Any]
    agent_access: dict[str, Any]


def account_access_request(payload: Mapping[str, Any]) -> AccountAccessRequest:
    """Validate an account_access request completely, before any approval card is shown."""
    _fields(payload, set(_ACCOUNT_ACCESS_FIELDS))
    payload = _thaw_json(payload)
    connection_id = _text(payload, "connection_id", maximum=64)
    expected = payload.get("expected_policy_sha256")
    if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
        raise ApplicationServiceError(
            "connectors.invalid_request",
            "expected_policy_sha256 must be the account's current policy_sha256 from action accounts",
        )
    enable = payload.get("enable_for_self", True)
    if type(enable) is not bool:
        raise ApplicationServiceError("connectors.invalid_request", "enable_for_self must be true or false")
    policy = {name: payload[name] for name in (*_ACCOUNT_ACCESS_FLAGS, "allowed_tools") if name in payload}
    supplied = {name: payload[name] for name in (*_ACCOUNT_ACCESS_LISTS, "allow_public_posts",
                                                 "allow_all_repositories", "expires_at")
                if name in payload}
    try:
        checked = normalize_policy({**policy, "agent_access": supplied})
    except ConnectorPolicyError as error:
        raise ApplicationServiceError("connectors.invalid_request", str(error)) from error
    # The transaction normalizes flags after merging with the existing policy.
    if "allowed_tools" in policy:
        policy["allowed_tools"] = checked["allowed_tools"]
    return AccountAccessRequest(connection_id, expected, enable, policy,
                                {name: checked["agent_access"][name] for name in supplied})


def _account_stub(row: Mapping[str, Any], enabled: bool, *, mask_label: bool = False) -> dict[str, Any]:
    policy = row.get("policy") or {}
    label = row.get("account_label", "")
    if mask_label:
        label = re.sub(r"([^\s<>@,;])[^\s<>@,;]*(@[^\s<>@,;]+)", r"\1***\2", label)
    return {
        "id": row["id"],
        "provider": row["provider"],
        "account_label": label,
        "status": row.get("status", ""),
        "policy_sha256": row.get("policy_sha256", ""),
        "policy": {
            "allow_read": bool(policy.get("allow_read", True)),
            "allow_write": bool(policy.get("allow_write", False)),
            "allow_destructive": bool(policy.get("allow_destructive", False)),
            "agent_access_enabled": enabled,
        },
    }


def _account_view(row: Mapping[str, Any], caller: ConnectorCaller) -> dict[str, Any]:
    """Account details for a caller who can already use this connection."""
    access = dict(row["policy"]["agent_access"])
    if not caller.local_ui:
        access["principals"] = [caller.principal_id]
    view = _account_stub(row, True)
    view["policy"]["agent_access"] = access
    return view


def _can_request_account_access(context: ApplicationServiceContext) -> bool:
    principal = context.principal
    return (principal.authenticated and principal.transport == "internal" and not principal.remote
            and principal.principal_id.startswith("capsule/") and "connectors:invoke" in principal.scopes
            and context.mediated_workload_id is not None)


def _account_access(manager: ConnectorManager, context: ApplicationServiceContext,
                    caller: ConnectorCaller, payload: Mapping[str, Any]) -> dict[str, Any]:
    # Only the local app, or an internal mediated workload whose call the
    # executor holds for the person's exact approval card. Never remote/API.
    if not (caller.local_ui or _can_request_account_access(context)):
        raise ApplicationServiceError(
            "connectors.approval_required",
            "Account access changes need the person's approval in the local Agent Rocko chat.", status=403,
        )
    request = account_access_request(payload)

    def change(current: dict) -> dict:
        access = {**current["agent_access"], **request.agent_access}
        if not caller.local_ui:
            principals = set(access["principals"])
            if request.enable_for_self:
                principals.add(caller.principal_id)
            else:
                principals.discard(caller.principal_id)
            access["principals"] = sorted(principals)
        return {**current, **request.policy, "agent_access": access}

    updated = manager.update_policy(request.connection_id, change,
                                    expected_policy_sha256=request.expected_policy_sha256)
    if caller.local_ui:
        return _account_view(updated, caller)
    enabled = caller.principal_id in updated["policy"]["agent_access"]["principals"]
    result = _account_stub(updated, enabled, mask_label=True)
    result["policy"]["agent_access"] = {"principals": [caller.principal_id] if enabled else []}
    if enabled and updated["provider"] == "github":
        # The agent may see its own repository scope; never other principals or lists.
        result["policy"]["agent_access"]["allow_all_repositories"] = bool(
            updated["policy"]["agent_access"].get("allow_all_repositories", False))
    return result


def _card_approved(context: ApplicationServiceContext) -> bool:
    """An internal mediated call the person approved on its own card (not a Full auto task grant)."""
    return _can_request_account_access(context) and context.local_ui_approved and context.task_grant is None


def _upstream_preferences_view(manager: ConnectorManager, caller: ConnectorCaller,
                               preferences: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if preferences is None:
        preferences = manager.upstream_contribution_preferences()
    accounts = []
    for row in manager.store.list_connections("github"):
        try:
            require_account_access(row, caller)
        except ConnectorPolicyError:
            continue
        accounts.append({"id": row["id"], "account_label": row.get("account_label", ""),
                         "status": row.get("status", "")})
    ready = [row["id"] for row in accounts if str(row["status"]).lower() == "ready"]
    chosen = preferences["account_id"]
    if chosen:
        resolved, resolution = (chosen, "selected") if chosen in {row["id"] for row in accounts} else ("", "missing")
    else:
        resolved = ready[0] if len(ready) == 1 else ""
        resolution = "automatic" if resolved else ("ambiguous" if ready else "none")
    view = {
        "preferences": {name: preferences[name] for name in UPSTREAM_PREFERENCE_FIELDS},
        "revision": preferences["revision"],
        "defaults": manager.upstream_preferences.defaults(),
        "modes": list(UPSTREAM_MODES),
        "saved": bool(preferences.get("saved")),
        "source_revision": preferences.get("source_revision", ""),
        "github_accounts": accounts,
        "resolved_account_id": resolved,
        "account_resolution": resolution,
        "approval_rules": ("ask: every upstream pull request needs the person's card. auto_draft/auto_ready: "
                           "verified fixes still require GitHub write permission and task authorization. "
                           "An agent needs the person's card to enable automatic mode or change routing preferences, "
                           "and to change duplicate checks or evidence while automatic mode is active."),
    }
    if preferences.get("load_error"):
        view["load_error"] = preferences["load_error"]
    return view


def _set_upstream_preferences(manager: ConnectorManager, context: ApplicationServiceContext,
                              caller: ConnectorCaller, payload: Mapping[str, Any]) -> dict[str, Any]:
    fields = preference_action_fields(payload)
    if fields is None:
        raise ApplicationServiceError("connectors.invalid_request", "Pass preference fields either directly or in arguments")
    _fields(fields, {*UPSTREAM_PREFERENCE_FIELDS, "expected_revision"})
    expected = fields.pop("expected_revision", "")
    if not isinstance(expected, str) or (expected and not re.fullmatch(r"[0-9a-f]{64}", expected)):
        raise ApplicationServiceError("connectors.invalid_request", "expected_revision must be the saved preference revision")
    changes = _thaw_json(fields)
    if not changes:
        raise ApplicationServiceError("connectors.invalid_request", "Name at least one preference to change")
    def authorize(current, checked):
        if preference_change_needs_card(current, checked) and not (caller.local_ui or _card_approved(context)):
            raise ApplicationServiceError(
                "connectors.approval_required",
                "This upstream preference change needs the person's approval on its own card in the local Agent Rocko chat.",
                status=403,
            )
        if account := checked.get("account_id"):
            row = manager.store.get_connection(account)
            if row is None or row.get("provider") != "github":
                raise ApplicationServiceError("connectors.invalid_request", "account_id must be a connected GitHub account")
            require_account_access(row, caller)
    preferences = manager.upstream_preferences.save(changes, expected_revision=expected or None, authorize=authorize)
    manager.store.audit("github", "upstream_preferences_update", "success", "", "", 0)
    return _upstream_preferences_view(manager, caller, {**preferences, "source_revision": manager.upstream_preferences.source_revision()})


def _read_upstream_preferences(manager: ConnectorManager, caller: ConnectorCaller,
                               payload: Mapping[str, Any]) -> dict[str, Any]:
    if preference_action_fields(payload) != {}:
        raise ApplicationServiceError("connectors.invalid_request", "Reading upstream preferences takes no arguments")
    return _upstream_preferences_view(manager, caller)


def _preview_upstream_contribution(manager: ConnectorManager, caller: ConnectorCaller,
                                   payload: Mapping[str, Any]) -> dict[str, Any]:
    _fields(payload, {"action", "arguments", "connection_id"})
    arguments = payload.get("arguments", {})
    if not isinstance(arguments, Mapping) or len(arguments) > _MAX_ARGUMENTS:
        raise ApplicationServiceError("connectors.invalid_request", "arguments must be a bounded object")
    args = _thaw_json(arguments)
    connection_id = _text(payload, "connection_id", required=False, maximum=64)
    if connection_id:
        args["connection_id"] = connection_id
    return manager.upstream_contribution_preview(args, caller)


def _preview_upstream_bug_report(manager: ConnectorManager, caller: ConnectorCaller,
                                 payload: Mapping[str, Any]) -> dict[str, Any]:
    _fields(payload, {"action", "arguments", "connection_id"})
    arguments = payload.get("arguments", {})
    if not isinstance(arguments, Mapping) or len(arguments) > _MAX_ARGUMENTS:
        raise ApplicationServiceError("connectors.invalid_request", "arguments must be a bounded object")
    args = _thaw_json(arguments)
    connection_id = _text(payload, "connection_id", required=False, maximum=64)
    if connection_id:
        args["connection_id"] = connection_id
    return manager.upstream_bug_report_preview(args, caller)


def _translate(error: Exception) -> ApplicationServiceError:
    if isinstance(error, ApplicationServiceError):
        return error
    if isinstance(error, UpstreamContributionError):
        return ApplicationServiceError("connectors.invalid_request", str(error))
    if isinstance(error, UpstreamPreferencesConflict):
        return ApplicationServiceError("connectors.preferences_conflict", str(error), status=409)
    if isinstance(error, ConnectorPolicyError):
        return ApplicationServiceError("connectors.policy_denied", str(error), status=403)
    if isinstance(error, ConnectorPermissionError):
        return ApplicationServiceError("connectors.permission_denied", str(error), status=403)
    if isinstance(error, ConnectorAuthError):
        return ApplicationServiceError("connectors.reauthorize", str(error), status=401)
    if isinstance(error, ConnectorNotFoundError):
        return ApplicationServiceError("connectors.not_found", str(error), status=404)
    if isinstance(error, ConnectorError):
        return ApplicationServiceError("connectors.failed", str(error), status=409)
    return ApplicationServiceError("connectors.internal_failure", "Connector processing failed", status=500)


def _status(capability_id: str, manager: ConnectorManager) -> ApplicationCapabilityStatus:
    ready = sum(1 for row in manager.store.list_connections()
                if str(row.get("status") or "").lower() == "ready")
    return ApplicationCapabilityStatus(
        capability_id, "available", "ready", "qualified_with_limits", True,
        reason=(f"{ready} connected account(s); provider calls use each connection's own "
                "read/write policy and AR approval for writes"),
    )


def accounts_summary(manager: ConnectorManager, provider: str = "", *, caller: ConnectorCaller,
                     can_request_access: bool = False) -> dict[str, Any]:
    """Donor connector_list_accounts semantics; never includes credentials."""
    connections = manager.store.list_connections(provider)
    all_connections = manager.store.list_connections(provider, include_superseded=True)
    def visible(row):
        try:
            require_account_access(row, caller)
            return True
        except ConnectorPolicyError:
            return False
    # Ready accounts this agent could be given, so it can propose an approval card.
    visible_connections = [row for row in connections if visible(row)]
    visible_ids = {id(row) for row in visible_connections}
    available = [
        _account_stub(row, False, mask_label=True)
        for row in connections
        if str(row.get("status") or "").lower() == "ready"
        and id(row) not in visible_ids
    ] if can_request_access else []
    connections = visible_connections
    all_connections = [row for row in all_connections if visible(row)]
    manifests = [row for row in manager.manifests() if not provider or row.get("provider") == provider]
    ready = sum(1 for row in connections if str(row.get("status") or "").lower() == "ready")
    action_required = "" if ready else (
        f"No ready {provider or 'external account'} connection is available. Open "
        "Settings -> Intelligence -> Accounts to connect one."
    )
    if not ready and available:
        action_required = (
            f"{len(available)} connected account(s) are not enabled for you yet (available_without_access). "
            "If the person asks, propose the change with application.connectors.invoke.effects action account_access, the exact "
            "connection_id, expected_policy_sha256 copied from that entry, and enable_for_self true; they "
            "approve it on a card in chat. For GitHub, allow_all_repositories true (with github_repositories []) "
            "covers every repository on the account. They can also use Settings -> Intelligence -> Accounts."
        )
    summary = {
        "provider": provider,
        "connection_count": len(connections),
        "superseded_connection_count": max(0, len(all_connections) - len(connections)),
        "ready_count": ready,
        "automatic_selection_available": ready == 1,
        "provider_tools_available": ready > 0,
        "provider_configured": any(bool(row.get("configured")) for row in manifests),
        "action_required": action_required,
        "connections": connections,
        "providers": manifests,
    }
    if can_request_access:
        summary["available_without_access"] = available
    return summary


def build_connector_invoke_binding(manager: ConnectorManager) -> ApplicationServiceBinding:
    if not isinstance(manager, ConnectorManager):
        raise TypeError("manager must be a ConnectorManager")

    def handle(context: ApplicationServiceContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "accounts")
            caller = _caller(context)
            if action == "accounts":
                _fields(payload, {"action", "provider"})
                return accounts_summary(manager, _text(payload, "provider", required=False, maximum=64), caller=caller,
                                        can_request_access=_can_request_account_access(context))
            if action == "health":
                _fields(payload, {"action", "connection_id"})
                connection_id = _text(payload, "connection_id", maximum=64)
                require_account_access(manager._connection(connection_id), caller)
                return manager.health(connection_id, caller=caller)
            if action == ACCOUNT_ACCESS_ACTION:
                return _account_access(manager, context, caller, payload)
            if action == READ_PREFERENCES_ACTION:
                return _read_upstream_preferences(manager, caller, payload)
            if action == SET_PREFERENCES_ACTION:
                return _set_upstream_preferences(manager, context, caller, payload)
            if action == UPSTREAM_PREVIEW_ACTION:
                return _preview_upstream_contribution(manager, caller, payload)
            if action == UPSTREAM_BUG_PREVIEW_ACTION:
                return _preview_upstream_bug_report(manager, caller, payload)
            row = CONNECTOR_OPERATIONS.get(action)
            if row is None:
                raise ApplicationServiceError("connectors.invalid_request", "Unknown connector action")
            if action == "github.delete_repository" and not (
                caller.local_ui or (context.principal.transport == "internal" and context.mediated_workload_id is not None)
            ):
                raise ApplicationServiceError(
                    "connectors.approval_required",
                    "Repository deletion needs the person's approval in the local Agent Rocko chat.", status=403,
                )
            _fields(payload, {"action", "connection_id", "arguments"})
            arguments = payload.get("arguments", {})
            if not isinstance(arguments, Mapping) or len(arguments) > _MAX_ARGUMENTS:
                raise ApplicationServiceError("connectors.invalid_request", "arguments must be a bounded object")
            provider, operation, effect, tool_name = row
            args = _thaw_json(arguments)
            if provider == "github" and operation in {"merge_pull_request", "merge_pull_requests"}:
                # Validate before null filtering and any account token refresh.
                github_merge_flags(args)
            # These GitHub operations distinguish omitted fields from explicit JSON null.
            if provider != "github" or operation not in _GITHUB_STRICT_ARGUMENT_OPERATIONS:
                args = {key: value for key, value in args.items() if value is not None}
            connection_id = _text(payload, "connection_id", required=False, maximum=64)
            if connection_id:
                args["connection_id"] = connection_id
            if operation in {"contribute_upstream_fix", "report_upstream_bug"}:
                # Preferences are host state; a caller can never supply them.
                args = {key: value for key, value in args.items() if not key.startswith("_")}
                return manager.execute(provider, operation, args, tool_name=tool_name, effect=effect, caller=caller,
                                       upstream_card_approved=_card_approved(context))
            if provider == "github" and operation in {"comment_discussion", "comment_issue", "update_issue"}:
                return manager.execute(provider, operation, args, tool_name=tool_name, effect=effect, caller=caller,
                                       upstream_card_approved=_card_approved(context))
            return manager.execute(provider, operation, args, tool_name=tool_name, effect=effect, caller=caller)
        except Exception as error:  # translated to safe, typed service errors
            raise _translate(error) from error

    return ApplicationServiceBinding("connectors.invoke", handle, lambda: _status("connectors.invoke", manager))


def build_connector_manage_binding(manager: ConnectorManager) -> ApplicationServiceBinding:
    if not isinstance(manager, ConnectorManager):
        raise TypeError("manager must be a ConnectorManager")

    def handle(context: ApplicationServiceContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        _require_local_ui(context)
        try:
            action = payload.get("action", "status")
            if action == "status":
                _fields(payload, {"action"})
                status = manager.provider_status()
                status["oauth_redirect_uri"] = manager.oauth_redirect_uri
                return status
            if action == "audit":
                _fields(payload, {"action", "limit"})
                limit = payload.get("limit", 100)
                if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
                    raise ApplicationServiceError("connectors.invalid_request", "limit must be 1-500")
                return {"events": manager.store.list_audit(limit)}
            if action == "configure":
                _fields(payload, {"action", "provider", "client_id", "tenant", "client_secret", "clear_secret", "config"})
                config = payload.get("config", {})
                if not isinstance(config, Mapping):
                    raise ApplicationServiceError("connectors.invalid_request", "config must be an object")
                return manager.configure_provider(
                    _text(payload, "provider", maximum=64), _text(payload, "client_id", maximum=512),
                    tenant=_text(payload, "tenant", required=False, maximum=128),
                    client_secret=_text(payload, "client_secret", required=False),
                    clear_secret=payload.get("clear_secret") is True, config=_thaw_json(config),
                )
            if action == "begin":
                _fields(payload, {"action", "provider", "scopes", "account_label"})
                scopes = _scopes(payload)
                return manager.begin_authorization(
                    _text(payload, "provider", maximum=64), scopes=scopes,
                    account_label=_text(payload, "account_label", required=False, maximum=128),
                )
            if action == "flow":
                _fields(payload, {"action", "flow_id"})
                return manager.flow_status(_text(payload, "flow_id", maximum=64))
            if action == "cancel_flow":
                _fields(payload, {"action", "flow_id"})
                return manager.cancel_flow(_text(payload, "flow_id", maximum=64))
            if action == "connect_token":
                _fields(payload, {"action", "provider", "token", "refresh_token", "scopes", "account_label"})
                scopes = _scopes(payload)
                return manager.connect_with_token(
                    _text(payload, "provider", maximum=64), _text(payload, "token", maximum=8192),
                    refresh_token=_text(payload, "refresh_token", required=False, maximum=8192),
                    scopes=scopes, account_label=_text(payload, "account_label", required=False, maximum=128),
                )
            if action == "set_policy":
                _fields(payload, {"action", "connection_id", "policy", "expected_policy_sha256"})
                policy = payload.get("policy")
                if not isinstance(policy, Mapping):
                    raise ApplicationServiceError("connectors.invalid_request", "policy must be an object")
                expected = payload.get('expected_policy_sha256')
                if 'expected_policy_sha256' in payload and expected is None:
                    raise ConnectorPolicyError('Expected account permission hash must not be null')
                return manager.set_policy(_text(payload, "connection_id", maximum=64), _thaw_json(policy),
                                          expected_policy_sha256=expected)
            if action == "health":
                _fields(payload, {"action", "connection_id"})
                return manager.health(_text(payload, "connection_id", maximum=64))
            if action == READ_PREFERENCES_ACTION:
                return _read_upstream_preferences(manager, _caller(context), payload)
            if action == SET_PREFERENCES_ACTION:
                # The person's own Settings page: applies immediately.
                return _set_upstream_preferences(manager, context, _caller(context), payload)
            if action == UPSTREAM_PREVIEW_ACTION:
                return _preview_upstream_contribution(manager, _caller(context), payload)
            if action == UPSTREAM_BUG_PREVIEW_ACTION:
                return _preview_upstream_bug_report(manager, _caller(context), payload)
            if action == "disconnect":
                _fields(payload, {"action", "connection_id"})
                return manager.disconnect(_text(payload, "connection_id", maximum=64))
            raise ApplicationServiceError("connectors.invalid_request", "Unknown connector management action")
        except Exception as error:
            raise _translate(error) from error

    return ApplicationServiceBinding("connectors.manage", handle, lambda: _status("connectors.manage", manager))
