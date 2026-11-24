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

from collections.abc import Mapping
from pathlib import Path
from typing import Any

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
)
from .connectors.providers import CONNECTOR_TOOL_EFFECTS, GITHUB_TOOL_OPERATIONS
from .connectors.runtime import ConnectorManager
from .connectors.access_rules import ConnectorCaller, require_account_access
from .provider_credentials import ProviderCredentialAuthority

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
CONNECTOR_READ_ACTIONS = frozenset(
    {"accounts", "health"} | {name for name, row in CONNECTOR_OPERATIONS.items() if row[2] == "read"}
)
CONNECTOR_EFFECT_ACTIONS = frozenset(
    name for name, row in CONNECTOR_OPERATIONS.items() if row[2] in {"write", "destructive"}
)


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
    return ConnectorManager(
        ConnectorStore(root / "connectors.sqlite3"),
        get_secret=vault.get,
        set_secret=vault.set,
        delete_secret=vault.delete,
        oauth_redirect_uri=f"{ingress_origin.rstrip('/')}{CONNECTOR_OAUTH_CALLBACK_PATH}",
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
        raise ApplicationServiceError(
            "connectors.invalid_request", f"Unsupported fields: {', '.join(sorted(extra))}"
        )


def _text(payload: Mapping[str, Any], name: str, *, required: bool = True, maximum: int = 4096) -> str:
    value = payload.get(name, "")
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ApplicationServiceError("connectors.invalid_request", f"{name} must be bounded text")
    return value.strip()


def _translate(error: Exception) -> ApplicationServiceError:
    if isinstance(error, ApplicationServiceError):
        return error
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


def accounts_summary(manager: ConnectorManager, provider: str = "", *, caller: ConnectorCaller) -> dict[str, Any]:
    """Donor connector_list_accounts semantics; never includes credentials."""
    connections = manager.store.list_connections(provider)
    all_connections = manager.store.list_connections(provider, include_superseded=True)
    def visible(row):
        try:
            require_account_access(row, caller)
            return True
        except ConnectorPolicyError:
            return False
    connections = [row for row in connections if visible(row)]
    all_connections = [row for row in all_connections if visible(row)]
    manifests = [row for row in manager.manifests() if not provider or row.get("provider") == provider]
    ready = sum(1 for row in connections if str(row.get("status") or "").lower() == "ready")
    return {
        "provider": provider,
        "connection_count": len(connections),
        "superseded_connection_count": max(0, len(all_connections) - len(connections)),
        "ready_count": ready,
        "automatic_selection_available": ready == 1,
        "provider_tools_available": ready > 0,
        "provider_configured": any(bool(row.get("configured")) for row in manifests),
        "action_required": "" if ready else (
            f"No ready {provider or 'external account'} connection is available. Open "
            "Settings -> Intelligence -> Accounts to connect one."
        ),
        "connections": connections,
        "providers": manifests,
    }


def build_connector_invoke_binding(manager: ConnectorManager) -> ApplicationServiceBinding:
    if not isinstance(manager, ConnectorManager):
        raise TypeError("manager must be a ConnectorManager")

    def handle(context: ApplicationServiceContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "accounts")
            caller = _caller(context)
            if action == "accounts":
                _fields(payload, {"action", "provider"})
                return accounts_summary(manager, _text(payload, "provider", required=False, maximum=64), caller=caller)
            if action == "health":
                _fields(payload, {"action", "connection_id"})
                connection_id = _text(payload, "connection_id", maximum=64)
                require_account_access(manager._connection(connection_id), caller)
                return manager.health(connection_id, caller=caller)
            row = CONNECTOR_OPERATIONS.get(action)
            if row is None:
                raise ApplicationServiceError("connectors.invalid_request", "Unknown connector action")
            _fields(payload, {"action", "connection_id", "arguments"})
            arguments = payload.get("arguments", {})
            if not isinstance(arguments, Mapping) or len(arguments) > _MAX_ARGUMENTS:
                raise ApplicationServiceError("connectors.invalid_request", "arguments must be a bounded object")
            provider, operation, effect, tool_name = row
            args = {key: value for key, value in arguments.items() if value is not None}
            connection_id = _text(payload, "connection_id", required=False, maximum=64)
            if connection_id:
                args["connection_id"] = connection_id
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
                    clear_secret=payload.get("clear_secret") is True, config=dict(config),
                )
            if action == "begin":
                _fields(payload, {"action", "provider", "scopes", "account_label"})
                scopes = payload.get("scopes")
                if scopes is not None and (not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)):
                    raise ApplicationServiceError("connectors.invalid_request", "scopes must be strings")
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
                scopes = payload.get("scopes")
                if scopes is not None and (not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)):
                    raise ApplicationServiceError("connectors.invalid_request", "scopes must be strings")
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
                return manager.set_policy(_text(payload, "connection_id", maximum=64), dict(policy),
                                          expected_policy_sha256=expected)
            if action == "health":
                _fields(payload, {"action", "connection_id"})
                return manager.health(_text(payload, "connection_id", maximum=64))
            if action == "disconnect":
                _fields(payload, {"action", "connection_id"})
                return manager.disconnect(_text(payload, "connection_id", maximum=64))
            raise ApplicationServiceError("connectors.invalid_request", "Unknown connector management action")
        except Exception as error:
            raise _translate(error) from error

    return ApplicationServiceBinding("connectors.manage", handle, lambda: _status("connectors.manage", manager))
