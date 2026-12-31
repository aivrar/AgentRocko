"""Connector lifecycle manager: registration, OAuth, refresh, policy, and calls.

Transferred from the TQ Server donor (agent/connectors/runtime.py, SHA-256
50a84327ce6aa2fa6984c558f1b6440a125319256d3163d17b7fe7b4c7fc5a1d).  AR changes:
secrets use AR's encrypted vault through injected functions; PKCE callbacks
arrive on AR's single ingress instead of a per-flow loopback listener; there
is no process-global manager.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import re
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable

from .core import (
    AuthTokens,
    ConnectorAuthError,
    ConnectorError,
    ConnectorPolicyError,
    ConnectorStore,
    compact_json,
    enforce_policy,
    normalize_policy,
    utc_now,
)
from .providers import GmailAdapter, GitHubAdapter, XAdapter, PROVIDERS
from .sdk import registered_connector_factories
from .access_rules import (
    ConnectorCaller, check_recipients, require_account_access, require_github_repository,
    scoped_arguments, scoped_read_result,
)

log = logging.getLogger("bridge.connectors")

_DEVICE_POLL_MAX_BACKOFF = 300.0


def _validate_https_oauth_url(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ConnectorAuthError(f"{label} must be an https:// URL")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2048 or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ConnectorAuthError(f"{label} must be a bounded https:// URL")
    parsed = urllib.parse.urlsplit(cleaned)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ConnectorAuthError(f"{label} must be a valid https:// URL")
    return cleaned


def _is_transient_timeout(exc: ConnectorError) -> bool:
    """Only the generic open/body-read wrappers around a timeout (core.py:509, 517)."""
    if type(exc) is not ConnectorError:
        return False
    cause = exc.__cause__
    return isinstance(cause, TimeoutError) or isinstance(
        getattr(cause, "reason", None), TimeoutError)


@dataclass
class PendingFlow:
    id: str
    provider: str
    connection_id: str
    created_at: float
    expires_at: float
    status: str = "waiting"
    authorization_url: str = ""
    verification_uri: str = ""
    user_code: str = ""
    error: str = ""
    state: str = ""
    verifier: str = ""
    redirect_uri: str = ""
    device_code: str = ""
    interval: float = 5.0
    requested_scopes: list[str] = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event)

    def public_dict(self) -> dict:
        return {
            "id": self.id,
            "provider": self.provider,
            "connection_id": self.connection_id,
            "status": self.status,
            "authorization_url": self.authorization_url,
            "verification_uri": self.verification_uri,
            "user_code": self.user_code,
            "expires_at": self.expires_at,
            "error": self.error,
        }


class ConnectorManager:
    """Owns connector state but delegates secrets to the configured vault."""

    def __init__(self, store: ConnectorStore, *,
                 get_secret: Callable[[str], str | None],
                 set_secret: Callable[[str, str], None],
                 delete_secret: Callable[[str], bool],
                 oauth_redirect_uri: str,
                 adapters: dict[str, Any] | None = None,
                 upstream_preferences: Any | None = None):
        if not isinstance(store, ConnectorStore):
            raise ConnectorError("An AR connector store is required")
        self.store = store
        self.oauth_redirect_uri = str(oauth_redirect_uri)
        self._get_secret = get_secret
        self._set_secret = set_secret
        self._delete_secret = delete_secret
        if adapters is None:
            factories = dict(PROVIDERS)
            factories.update(registered_connector_factories())
            adapters = {name: factory() for name, factory in factories.items()}
        self.adapters = adapters
        # Community self-healing preferences; a manager built without one keeps them beside its store.
        if upstream_preferences is None:
            from ..upstream_bugfix_contribution import UpstreamContributionPreferencesStore
            upstream_preferences = UpstreamContributionPreferencesStore(store.path.parent)
        self.upstream_preferences = upstream_preferences
        self._flows: dict[str, PendingFlow] = {}
        self._flow_lock = threading.RLock()
        self._closed = threading.Event()

    def manifests(self) -> list[dict]:
        rows = []
        for name, adapter in sorted(self.adapters.items()):
            item = adapter.manifest.public_dict()
            item["configured"] = (
                adapter.manifest.auth_method == "bot_token"
                or bool(self.store.get_registration(name))
            )
            rows.append(item)
        return rows

    def configure_provider(self, provider: str, client_id: str, *, tenant: str = "",
                           client_secret: str = "", clear_secret: bool = False,
                           config: dict | None = None) -> dict:
        adapter = self._adapter(provider)
        client_id = str(client_id or "").strip()
        if not client_id or len(client_id) > 512:
            raise ConnectorError("A valid OAuth client ID is required")
        if not isinstance(client_secret, str) or len(client_secret) > 8192:
            raise ConnectorError("A valid client secret is required")
        if config is not None and not isinstance(config, dict):
            raise ConnectorError("Connector config must be an object")
        safe_config = {}
        for key, value in (config or {}).items():
            safe_key = str(key)[:80]
            if (not isinstance(value, (str, int, float, bool, type(None)))
                    or isinstance(value, float) and not math.isfinite(value)):
                raise ConnectorError("Connector config values must be simple JSON scalars")
            if safe_key in {"authorization_endpoint", "token_endpoint", "api_base"}:
                # First-party endpoints are code-owned and cannot be redirected by UI data.
                continue
            if re.search(r"secret|token|password|authorization|cookie|credential", safe_key, re.I):
                raise ConnectorError("Connector config secrets must use the credential vault")
            safe_config[safe_key] = value[:2000] if isinstance(value, str) else value
        # The redirect is AR-owned (see oauth_redirect_uri), never UI data.
        safe_config.pop("redirect_uri", None)
        # Validate serialization before changing the existing secret.
        try:
            compact_json(safe_config)
        except ValueError as error:
            raise ConnectorError("Connector config values must be simple JSON scalars") from error
        current_ref = self.store.registration_secret_ref(provider)
        secret_ref = current_ref
        if client_secret:
            secret_ref = current_ref or f"connector-registration:{provider}:client-secret"
            self._set_secret(secret_ref, client_secret)
        elif clear_secret and current_ref:
            self._delete_secret(current_ref)
            secret_ref = ""
        record = self.store.save_registration(
            provider, client_id, tenant=str(tenant or "")[:128],
            secret_ref=secret_ref, config=safe_config,
        )
        self.store.audit(provider, "configure", "success")
        record["manifest"] = adapter.manifest.public_dict()
        return record

    def provider_status(self) -> dict:
        registrations = {name: self.store.get_registration(name) for name in self.adapters}
        connections = self.store.list_connections()
        all_connections = self.store.list_connections(include_superseded=True)
        with self._flow_lock:
            self._expire_flows_locked()
            flows = [flow.public_dict() for flow in self._flows.values()]
        return {
            "providers": self.manifests(),
            "registrations": {key: value for key, value in registrations.items() if value},
            "connections": connections,
            "superseded_connection_count": max(0, len(all_connections) - len(connections)),
            "flows": sorted(flows, key=lambda x: x["expires_at"], reverse=True),
            "vault_values_exposed": False,
            "database_integrity": self.store.integrity(),
        }

    def begin_authorization(self, provider: str, *, scopes: list[str] | None = None,
                            account_label: str = "") -> dict:
        adapter = self._adapter(provider)
        registration = self._registration(provider)
        requested_scopes = self._validated_scopes(adapter, scopes)
        connection = self.store.create_connection(
            provider, adapter.manifest.auth_method, requested_scopes,
            account_label=str(account_label or "")[:200],
        )
        flow = PendingFlow(
            id=secrets.token_urlsafe(24), provider=provider,
            connection_id=connection["id"], created_at=utc_now(),
            expires_at=utc_now() + 600, requested_scopes=requested_scopes,
        )
        try:
            if provider == "github":
                payload = adapter.begin_device_flow(registration["client_id"])
                flow.device_code = str(payload["device_code"])
                flow.user_code = str(payload["user_code"])
                flow.verification_uri = _validate_https_oauth_url(
                    payload.get("verification_uri"), "verification_uri"
                )
                flow.authorization_url = _validate_https_oauth_url(
                    payload.get("verification_uri_complete") or flow.verification_uri,
                    "authorization_url",
                )
                flow.expires_at = utc_now() + min(900, max(60, int(payload["expires_in"])))
                flow.interval = max(1.0, min(float(payload.get("interval") or 5), 30.0))
                with self._flow_lock:
                    self._flows[flow.id] = flow
                threading.Thread(target=self._poll_github, args=(flow.id,),
                                 daemon=True, name=f"connector-github-{flow.id[:6]}").start()
            else:
                self._begin_pkce(flow, registration, adapter)
                flow.authorization_url = _validate_https_oauth_url(
                    flow.authorization_url, "authorization_url"
                )
                with self._flow_lock:
                    self._flows[flow.id] = flow
            self.store.audit(provider, "authorize_begin", "waiting", connection["id"])
            return flow.public_dict()
        except Exception:
            self.store.update_connection(connection["id"], status="error",
                                         last_error="Authorization could not start")
            raise

    def flow_status(self, flow_id: str) -> dict:
        with self._flow_lock:
            self._expire_flows_locked()
            flow = self._flows.get(str(flow_id or ""))
            if not flow:
                raise ConnectorError("Authorization flow not found or expired")
            return flow.public_dict()

    def cancel_flow(self, flow_id: str) -> dict:
        with self._flow_lock:
            flow = self._flows.get(str(flow_id or ""))
            if not flow:
                raise ConnectorError("Authorization flow not found")
            if flow.status not in {"waiting", "exchanging"}:
                return flow.public_dict()
            flow.cancel.set()
            flow.status = "cancelled"
            flow.error = "Cancelled by user"
            flow.authorization_url = ""
            flow.verification_uri = ""
            flow.user_code = ""
            flow.device_code = ""
            flow.verifier = ""
            flow.state = ""
            flow.redirect_uri = ""
        if self.store.get_connection(flow.connection_id) is not None:
            self.store.update_connection(flow.connection_id, status="cancelled", last_error=flow.error)
        self.store.audit(flow.provider, "authorize_cancel", "cancelled", flow.connection_id)
        return flow.public_dict()

    def connect_with_token(self, provider: str, token: str, *, refresh_token: str = "",
                           scopes: list[str] | None = None, account_label: str = "") -> dict:
        """Operator-only token import; values are vaulted before validation."""
        adapter = self._adapter(provider)
        token = str(token or "").strip()
        refresh_token = str(refresh_token or "").strip()
        if not token:
            raise ConnectorError("Token is required")
        if len(token) > 8192 or len(refresh_token) > 8192:
            raise ConnectorError("Connector credential is too large")
        validated_scopes = self._validated_scopes(adapter, scopes)
        auth_method = (
            adapter.manifest.auth_method
            if adapter.manifest.auth_method == "bot_token"
            else "imported_token"
        )
        provisional = self.store.create_connection(provider, auth_method,
                                                   validated_scopes, account_label=account_label)
        provisional_id = str(provisional["id"])
        reused = False
        try:
            identity = adapter.identity(token)
            with self._flow_lock:
                connection = self._reuse_identity_connection(provisional, identity)
                reused = str(connection["id"]) != provisional_id
                previous_tokens = (
                    (
                        self._get_secret(connection["access_ref"]),
                        self._get_secret(connection["refresh_ref"]),
                    )
                    if reused
                    else None
                )
                self._save_tokens(connection, AuthTokens(token, refresh_token, scopes=validated_scopes))
                try:
                    return self._mark_ready(connection, identity, validated_scopes, bool(refresh_token))
                except Exception:
                    if previous_tokens is not None:
                        self._restore_tokens(connection, *previous_tokens)
                    raise
        except Exception:
            if not reused:
                self._delete_secret(provisional["access_ref"])
                self._delete_secret(provisional["refresh_ref"])
                if self.store.get_connection(provisional_id) is not None:
                    self.store.update_connection(provisional_id, status="error", last_error="Token validation failed")
            raise

    def set_policy(self, connection_id: str, policy: dict, *, expected_policy_sha256: str | None = None) -> dict:
        return self.update_policy(connection_id, lambda _current: policy,
                                  expected_policy_sha256=expected_policy_sha256)

    def update_policy(self, connection_id: str, change: Callable[[dict], dict], *,
                      expected_policy_sha256: str | None = None) -> dict:
        def checked_change(connection: dict) -> dict:
            if expected_policy_sha256 is not None:
                if not isinstance(expected_policy_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_policy_sha256):
                    raise ConnectorPolicyError('Expected account permission hash is invalid')
                if not hmac.compare_digest(expected_policy_sha256, connection['policy_sha256']):
                    raise ConnectorError('Account permissions changed. Refresh accounts before saving your changes.')
            return normalize_policy(change(connection["policy"]))

        with self._flow_lock:
            updated = self.store.update_policy(connection_id, checked_change)
            self.store.audit(updated["provider"], "policy_update", "success", connection_id)
        return updated

    def health(self, connection_id: str, *, caller: ConnectorCaller | None = None) -> dict:
        connection = self._connection(connection_id, include_refs=True)
        if caller is not None:
            require_account_access(connection, caller)
        started = time.monotonic()
        credentials = None
        try:
            token = self._access_token(connection)
            if caller is not None:
                require_account_access(self._connection(connection_id), caller)
            with self._flow_lock:
                connection = self._select_connection(connection["provider"], connection_id)
                credentials = (self._get_secret(connection["access_ref"]),
                               self._get_secret(connection["refresh_ref"]))
                if credentials[0] != token:
                    credentials = None
                    raise ConnectorAuthError("Connection credentials changed during health check")
            identity = self._adapter(connection["provider"]).identity(token)
            with self._flow_lock:
                connection = self._select_connection(connection["provider"], connection_id)
                if caller is not None:
                    require_account_access(connection, caller)
                if (self._get_secret(connection["access_ref"]),
                        self._get_secret(connection["refresh_ref"])) != credentials:
                    raise ConnectorAuthError("Connection credentials changed during health check")
                updated = self.store.update_connection(
                    connection_id, status="ready", last_health_at=utc_now(), last_error="",
                    display_name=str(identity.get("display_name") or connection.get("display_name") or "")[:300],
                    account_label=str(identity.get("account_label") or connection.get("account_label") or "")[:300],
                )
            self.store.audit(connection["provider"], "health", "success", connection_id,
                             latency_ms=int((time.monotonic() - started) * 1000))
            return {"ok": True, "connection": self._public_connection(updated)}
        except ConnectorPolicyError:
            raise
        except ConnectorError as exc:
            with self._flow_lock:
                current = self.store.get_connection(connection_id, include_refs=True)
                if current is None:
                    raise
                if caller is not None:
                    require_account_access(current, caller)
                if credentials is not None and (self._get_secret(current["access_ref"]),
                                                self._get_secret(current["refresh_ref"])) == credentials:
                    current = self.store.update_connection(connection_id, status="degraded", last_health_at=utc_now(),
                                                           last_error=str(exc)[:500])
            self.store.audit(connection["provider"], "health", "error", connection_id,
                             latency_ms=int((time.monotonic() - started) * 1000))
            return {"ok": False, "error": str(exc),
                    "connection": self._public_connection(current)}

    def disconnect(self, connection_id: str) -> dict:
        # End this account's pending sign-ins first: a later expiry pass,
        # callback or device poll must not touch (or revive) a deleted account.
        with self._flow_lock:
            connection = self._connection(connection_id, include_refs=True)
            for flow in self._flows.values():
                if flow.connection_id == connection["id"] and flow.status in {"waiting", "exchanging"}:
                    flow.cancel.set()
                    flow.status = "cancelled"
                    flow.error = "Account disconnected"
                    flow.authorization_url = ""
                    flow.verification_uri = ""
                    flow.user_code = ""
                    flow.device_code = ""
                    flow.verifier = ""
                    flow.state = ""
                    flow.redirect_uri = ""
            deleted_access = self._delete_secret(connection["access_ref"])
            deleted_refresh = self._delete_secret(connection["refresh_ref"])
            self.store.delete_connection(connection_id)
            self.store.audit(connection["provider"], "disconnect", "success", connection_id)
        return {
            "disconnected": True,
            "connection_id": connection_id,
            "local_credentials_deleted": bool(deleted_access or deleted_refresh),
            "remote_revocation": "Use the provider account security page to revoke the app grant when required.",
        }

    def upstream_contribution_preferences(self) -> dict:
        """Effective upstream-contribution preferences plus the shipped source revision."""
        store = self.upstream_preferences
        return {**store.load(), "source_revision": store.source_revision()}

    def _upstream_plan(self, args: dict, preferences: dict, caller: ConnectorCaller, *, preview: bool = False,
                       card_approved: bool = False) -> dict:
        from ..upstream_bugfix_contribution import (
            contribution_approval_preview, contribution_needs_card, prepare_contribution,
        )

        request = {key: value for key, value in args.items() if key != "connection_id"}
        if preferences.get("mode") == "off":
            return (contribution_approval_preview if preview else prepare_contribution)(request, preferences)
        if not preview and contribution_needs_card(preferences, args) and not (caller.local_ui or card_approved):
            raise ConnectorPolicyError(
                "Contributing this fix upstream needs the person's approval on its own card in the local Agent Rocko chat.")
        try:
            account = self._select_connection("github", args.get("connection_id") or preferences["account_id"],
                                              caller=caller)
        except ConnectorError:
            if not preview and args.get("expected_plan_hash"):
                raise ConnectorPolicyError("Stale upstream contribution plan. Review the GitHub account before approving again.") from None
            raise
        require_account_access(account, caller)
        effective = {**preferences, "account_id": account["id"]}
        if preview:
            return {**contribution_approval_preview(request, effective), "account_label": account.get("account_label", "")}
        return prepare_contribution(request, effective)

    def upstream_contribution_preview(self, args: dict, caller: ConnectorCaller) -> dict:
        return self._upstream_plan(args, self.upstream_contribution_preferences(), caller, preview=True)

    def _upstream_bug_plan(self, args: dict, preferences: dict, caller: ConnectorCaller, *, preview: bool = False,
                           card_approved: bool = False) -> dict:
        from ..upstream_bugfix_contribution import (
            bug_report_approval_preview, contribution_needs_card, prepare_bug_report,
        )

        request = {key: value for key, value in args.items() if key != "connection_id"}
        if not preview and contribution_needs_card(preferences, args) and not (caller.local_ui or card_approved):
            raise ConnectorPolicyError(
                "Reporting this bug upstream needs the person's approval on its own card in the local Agent Rocko chat.")
        account = self._select_connection("github", args.get("connection_id") or preferences["account_id"], caller=caller)
        require_account_access(account, caller)
        effective = {**preferences, "account_id": account["id"]}
        if preview:
            return {**bug_report_approval_preview(request, effective), "account_label": account.get("account_label", "")}
        return prepare_bug_report(request, effective)

    def upstream_bug_report_preview(self, args: dict, caller: ConnectorCaller) -> dict:
        return self._upstream_bug_plan(args, self.upstream_contribution_preferences(), caller, preview=True)

    def _require_discussion_dispatch_allowed(
        self, args: dict, caller: ConnectorCaller, *, card_approved: bool = False, operation: str = "comment_discussion"
    ) -> None:
        if caller.local_ui or card_approved:
            return
        from ..upstream_bugfix_contribution import discussion_needs_card

        label = (
            "Commenting on this GitHub Discussion"
            if operation == "comment_discussion"
            else "Updating this GitHub Issue"
            if operation == "update_issue"
            else "Commenting on this GitHub Issue"
        )
        try:
            preferences = self.upstream_contribution_preferences()
        except Exception as exc:
            raise ConnectorPolicyError(
                f"{label} needs the person's approval on its own card in the local Agent Rocko chat."
            ) from exc
        if discussion_needs_card(preferences, args):
            raise ConnectorPolicyError(
                f"{label} needs the person's approval on its own card in the local Agent Rocko chat."
            )

    def execute(self, provider: str, operation: str, args: dict, *, tool_name: str,
                effect: str, caller: ConnectorCaller, upstream_card_approved: bool = False) -> dict:
        upstream = provider == "github" and operation == "contribute_upstream_fix"
        upstream_bug = provider == "github" and operation == "report_upstream_bug"
        upstream_repo_write = provider == "github" and operation in {"comment_discussion", "comment_issue", "update_issue"}
        original_args = {key: value for key, value in args.items() if not ((upstream or upstream_bug) and key.startswith("_"))}
        connection_id = str(original_args.pop("connection_id", "") or "")
        plan_args = {**original_args, "connection_id": connection_id}
        if upstream:
            plan = self._upstream_plan(plan_args, self.upstream_contribution_preferences(), caller,
                                       card_approved=upstream_card_approved)
            connection_id = plan["account_id"]
            if any(row["action"] == "delete" for row in plan["files"]):
                effect = "destructive"
        elif upstream_bug:
            plan = self._upstream_bug_plan(plan_args, self.upstream_contribution_preferences(), caller,
                                           card_approved=upstream_card_approved)
            connection_id = plan["account_id"]
        elif upstream_repo_write:
            self._require_discussion_dispatch_allowed(
                original_args, caller, card_approved=upstream_card_approved, operation=operation
            )
        connection = self._admit_operation(provider, connection_id, tool_name, effect, caller)
        scoped_arguments(connection, caller, provider, operation, effect,
                         {**original_args, "upstream_repository": plan["upstream_repository"]} if (upstream or upstream_bug) else original_args)
        started = time.monotonic()
        token = self._access_token(connection)

        def dispatch(access_token):
            dispatch_args = original_args
            if upstream:
                # Resolve the original request again, without freezing its saved defaults at admission.
                current_plan = self._upstream_plan(plan_args, self.upstream_contribution_preferences(), caller,
                                                   card_approved=upstream_card_approved)
                if current_plan["plan_hash"] != plan["plan_hash"]:
                    raise ConnectorPolicyError("Stale upstream contribution plan. Review the current contribution before retrying.")
                dispatch_args = {**original_args, "upstream_repository": current_plan["upstream_repository"]}
            elif upstream_bug:
                current_plan = self._upstream_bug_plan(plan_args, self.upstream_contribution_preferences(), caller,
                                                       card_approved=upstream_card_approved)
                if current_plan["plan_hash"] != plan["plan_hash"]:
                    raise ConnectorPolicyError("Stale upstream bug report plan. Review the current report before retrying.")
                dispatch_args = {**original_args, "upstream_repository": current_plan["upstream_repository"]}
            elif upstream_repo_write:
                self._require_discussion_dispatch_allowed(
                    original_args, caller, card_approved=upstream_card_approved, operation=operation
                )
            current = self._admit_operation(provider, connection["id"], tool_name, effect, caller)
            clean_args = scoped_arguments(current, caller, provider, operation, effect, dispatch_args)
            if upstream or upstream_bug:
                clean_args["_upstream_plan"] = current_plan
            if provider == "github" and operation in {"fork_repository", "contribute_upstream_fix"}:
                rules = require_account_access(current, caller)
                clean_args["_require_destination"] = lambda owner, repo: require_github_repository(rules, owner, repo)
            if provider in {"gmail", "microsoft_mail"} and operation == "send_draft":
                # Never trust claimed recipients in model arguments or an old cache.
                recipients = self._adapter(provider).draft_recipients(access_token, clean_args.get("draft_id"))
                current = self._admit_operation(provider, connection["id"], tool_name, effect, caller)
                scoped_arguments(current, caller, provider, operation, effect, original_args)
                check_recipients(require_account_access(current, caller), recipients)
            result = self._adapter(provider).execute(operation, access_token, clean_args)
            if effect == 'read':
                current = self._admit_operation(provider, connection["id"], tool_name, effect, caller)
                scoped_arguments(current, caller, provider, operation, effect, original_args)
                result = scoped_read_result(require_account_access(current, caller), provider, operation, result)
            return result

        refreshed = False
        try:
            try:
                result = dispatch(token)
            except ConnectorAuthError:
                # One bounded refresh/retry. An implicit branch cannot safely be resolved again.
                if provider == "github" and operation in {"create_or_update_file", "delete_file"} and "branch" not in original_args:
                    raise
                if upstream:
                    raise  # A partly applied fork branch must not be replayed automatically.
                connection = self._admit_operation(provider, connection["id"], tool_name, effect, caller)
                token = self._refresh_connection(connection)
                refreshed = True
                result = dispatch(token)
        except ConnectorError:
            self.store.audit(provider, operation, "error", connection["id"], tool_name,
                             int((time.monotonic() - started) * 1000))
            raise
        partial = result.get("partial") is True
        outcome = "partial" if partial else "success_after_refresh" if refreshed else "success"
        self.store.audit(provider, operation, outcome, connection["id"], tool_name,
                         int((time.monotonic() - started) * 1000))
        response = {
            "ok": not partial, "provider": provider, "connection_id": connection["id"],
            "account": connection.get("account_label") or connection.get("display_name"),
            "effect": effect, "result": result,
        }
        if refreshed:
            response["refreshed"] = True
        return response

    def _admit_operation(self, provider: str, connection_id: str, tool_name: str, effect: str,
                         caller: ConnectorCaller) -> dict:
        # Admission is ordered against local revocation. An already admitted
        # remote call cannot be recalled; never hold this lock across network I/O.
        with self._flow_lock:
            connection = self._select_connection(provider, connection_id, caller=caller)
            require_account_access(connection, caller)
            enforce_policy(connection, tool_name, effect)
            return connection

    def close(self) -> None:
        self._closed.set()
        with self._flow_lock:
            flows = list(self._flows.values())
            for flow in flows:
                flow.cancel.set()
                flow.authorization_url = ""
                flow.verification_uri = ""
                flow.user_code = ""
                flow.device_code = ""
                flow.verifier = ""
                flow.state = ""
                flow.redirect_uri = ""

    def _adapter(self, provider: str):
        adapter = self.adapters.get(str(provider or ""))
        if not adapter:
            raise ConnectorError("Unsupported connector provider")
        return adapter

    def _registration(self, provider: str) -> dict:
        registration = self.store.get_registration(provider)
        if not registration:
            raise ConnectorError(f"Configure the {provider} OAuth client before connecting an account")
        return registration

    def _registration_secret(self, provider: str) -> str:
        ref = self.store.registration_secret_ref(provider)
        return str(self._get_secret(ref) or "") if ref else ""

    def _validated_scopes(self, adapter: Any, scopes: list[str] | None) -> list[str]:
        if scopes is not None and (
            isinstance(scopes, (str, bytes))
            or not isinstance(scopes, (list, tuple))
            or any(not isinstance(item, str) for item in scopes)
        ):
            raise ConnectorError("Scopes must be a list of strings")
        allowed = set(adapter.manifest.default_scopes) | set(adapter.manifest.optional_scopes)
        requested = list(scopes or adapter.manifest.default_scopes)
        if not requested:
            return []
        unknown = set(requested) - allowed
        if unknown:
            raise ConnectorError(f"Unsupported scopes requested: {', '.join(sorted(unknown))}")
        # Preserve stable provider-defined ordering and de-duplicate.
        return list(dict.fromkeys(str(item) for item in requested))

    def _begin_pkce(self, flow: PendingFlow, registration: dict, adapter: Any) -> None:
        # AR keeps one public ingress: the provider redirects to the fixed AR
        # callback route, which resolves the flow by its single-use state.
        flow.state = secrets.token_urlsafe(32)
        flow.verifier = secrets.token_urlsafe(72)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).decode().rstrip("=")
        flow.redirect_uri = self.oauth_redirect_uri
        common = {
            "client_id": registration["client_id"], "redirect_uri": flow.redirect_uri,
            "response_type": "code", "scope": " ".join(flow.requested_scopes),
            "state": flow.state, "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if flow.provider == "gmail":
            common.update({"access_type": "offline", "prompt": "consent"})
            flow.authorization_url = f"{GmailAdapter.AUTH}?{urllib.parse.urlencode(common)}"
        elif flow.provider == "microsoft_mail":
            tenant = adapter.tenant(registration)
            common["response_mode"] = "query"
            flow.authorization_url = (
                f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?"
                f"{urllib.parse.urlencode(common)}"
            )
        elif flow.provider == "x":
            flow.authorization_url = f"{XAdapter.AUTH}?{urllib.parse.urlencode(common)}"
        else:
            raise ConnectorError("PKCE is not available for this provider")

    def oauth_callback(self, state: str, code: str, error: str) -> bool:
        """Accept one provider redirect on AR's ingress; True when it was claimed."""
        state = str(state or "")
        # compare_digest raises on non-ASCII text; issued states are ASCII.
        if not state or len(state) > 256 or not state.isascii():
            return False
        with self._flow_lock:
            self._expire_flows_locked()
            flow = next(
                (item for item in self._flows.values()
                 if item.state and hmac.compare_digest(item.state, state)),
                None,
            )
        if flow is None or not self._claim_pkce(flow.id, state, str(code or ""), str(error or "")):
            return False
        threading.Thread(target=self._complete_pkce, args=(flow.id, str(code or "")), daemon=True,
                         name=f"connector-oauth-{flow.id[:6]}").start()
        return True

    def _complete_pkce(self, flow_id: str, code: str) -> None:
        with self._flow_lock:
            flow = self._flows.get(flow_id)
        if not flow or flow.status != "exchanging" or flow.cancel.is_set():
            return
        try:
            registration = self._registration(flow.provider)
            registration["requested_scopes"] = list(flow.requested_scopes)
            adapter = self._adapter(flow.provider)
            tokens = adapter.exchange_code(
                registration, code, flow.redirect_uri, flow.verifier,
                self._registration_secret(flow.provider),
            )
            self._complete_tokens(flow, tokens)
        except Exception as exc:
            log.warning("connector PKCE completion failed provider=%s: %s", flow.provider, exc)
            self._fail_flow(flow_id, str(exc))

    def _poll_github(self, flow_id: str) -> None:
        with self._flow_lock:
            flow = self._flows.get(flow_id)
        if not flow:
            return
        adapter: GitHubAdapter = self._adapter("github")
        registration = self._registration("github")
        interval = flow.interval
        while not self._closed.is_set() and not flow.cancel.wait(interval):
            if utc_now() >= flow.expires_at:
                self._fail_flow(flow_id, "Authorization expired")
                return
            try:
                payload = adapter.poll_device_flow(registration["client_id"], flow.device_code)
            except ConnectorError as exc:
                if not _is_transient_timeout(exc):
                    self._fail_flow(flow_id, str(exc))
                    return
                # Back off and retry; expires_at and the pre-poll check still bound the flow.
                interval = max(interval, min(interval * 2.0, _DEVICE_POLL_MAX_BACKOFF))
                log.warning("GitHub device poll timed out; retrying in %.0fs", interval)
                continue
            error = str(payload.get("error") or "")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                # RFC 8628 3.5: add 5s to the current delay; never cap or reduce it.
                interval += 5.0
                continue
            if error:
                self._fail_flow(flow_id, str(payload.get("error_description") or error))
                return
            try:
                self._complete_tokens(flow, AuthTokens(
                    access_token=str(payload.get("access_token") or ""),
                    refresh_token=str(payload.get("refresh_token") or ""),
                    expires_in=int(payload["expires_in"]) if payload.get("expires_in") else None,
                    refresh_expires_in=int(payload["refresh_token_expires_in"]) if payload.get("refresh_token_expires_in") else None,
                    scopes=flow.requested_scopes,
                    token_type=str(payload.get("token_type") or "bearer"),
                ))
            except Exception as exc:
                self._fail_flow(flow_id, str(exc))
            return

    def _complete_tokens(self, flow: PendingFlow, tokens: AuthTokens) -> None:
        if not tokens.access_token:
            raise ConnectorAuthError("Provider did not return an access token")
        with self._flow_lock:
            if flow.cancel.is_set() or flow.status == "cancelled":
                return
            provisional_id = flow.connection_id
        connection = self._connection(provisional_id, include_refs=True)
        identity = self._adapter(flow.provider).identity(tokens.access_token)
        with self._flow_lock:
            if flow.cancel.is_set() or flow.status == "cancelled":
                return
            connection = self._reuse_identity_connection(connection, identity)
            reused = str(connection["id"]) != str(provisional_id)
            previous_tokens = (
                (
                    self._get_secret(connection["access_ref"]),
                    self._get_secret(connection["refresh_ref"]),
                )
                if reused
                else None
            )
            self._save_tokens(connection, tokens)
            scopes = tokens.scopes or flow.requested_scopes
            try:
                self._mark_ready(connection, identity, scopes, bool(tokens.refresh_token), tokens)
            except Exception:
                if previous_tokens is not None:
                    self._restore_tokens(connection, *previous_tokens)
                raise
            flow.connection_id = str(connection["id"])
            flow.status = "complete"
            flow.authorization_url = ""
            flow.verification_uri = ""
            flow.user_code = ""
            flow.device_code = ""
            flow.verifier = ""
            flow.state = ""
            flow.redirect_uri = ""
            flow.cancel.set()
        self.store.audit(flow.provider, "authorize_complete", "success", flow.connection_id)

    def _reuse_identity_connection(self, provisional: dict, identity: dict) -> dict:
        """Reuse one account record when an operator rotates its credential."""
        subject = str(identity.get("external_subject") or "").strip()
        provider = str(provisional.get("provider") or "").strip()
        if not subject or not provider:
            return provisional
        existing = next((
            item for item in self.store.list_connections(provider, include_refs=True)
            if str(item.get("id") or "") != str(provisional.get("id") or "")
            and str(item.get("external_subject") or "").strip() == subject
        ), None)
        if not existing:
            return provisional
        # The provisional record has not received credential values yet. It is
        # safe to discard while preserving the established account ID, policy,
        # audit relationship, and vault references.
        self.store.delete_connection(str(provisional.get("id") or ""))
        return existing

    def _claim_pkce(self, flow_id: str, state: str, code: str, error: str) -> bool:
        """Atomically consume a one-time OAuth callback state."""
        with self._flow_lock:
            flow = self._flows.get(flow_id)
            if not flow or flow.status != "waiting" or flow.cancel.is_set():
                return False
            if error:
                self._fail_flow(flow_id, error)
                return False
            if not code or not hmac.compare_digest(str(state or ""), flow.state):
                self._fail_flow(flow_id, "OAuth state verification failed")
                return False
            flow.status = "exchanging"
            flow.state = ""
            return True

    def _mark_ready(self, connection: dict, identity: dict, scopes: list[str],
                    has_refresh: bool, tokens: AuthTokens | None = None) -> dict:
        now = utc_now()
        metadata = dict(identity.get("metadata") or {})
        metadata["has_refresh_token"] = bool(has_refresh)
        updated = self.store.update_connection(
            connection["id"], status="ready", last_error="", last_health_at=now,
            external_subject=str(identity.get("external_subject") or "")[:500],
            display_name=str(identity.get("display_name") or "")[:300],
            account_label=str(identity.get("account_label") or "")[:300],
            granted_scopes_json=compact_json(scopes), metadata_json=compact_json(metadata),
            expires_at=(now + tokens.expires_in) if tokens and tokens.expires_in else None,
            refresh_expires_at=(now + tokens.refresh_expires_in) if tokens and tokens.refresh_expires_in else None,
        )
        return self._public_connection(updated)

    def _restore_tokens(
        self, connection: dict, previous_access: str | None, previous_refresh: str | None
    ) -> None:
        for ref, value in (
            (connection["access_ref"], previous_access),
            (connection["refresh_ref"], previous_refresh),
        ):
            try:
                if value is None:
                    self._delete_secret(ref)
                else:
                    self._set_secret(ref, value)
            except Exception:
                pass

    def _save_tokens(self, connection: dict, tokens: AuthTokens) -> None:
        # A slow provider response must not recreate secrets after disconnect.
        with self._flow_lock:
            connection = self._connection(connection["id"], include_refs=True)
            previous_access = self._get_secret(connection["access_ref"])
            self._set_secret(connection["access_ref"], tokens.access_token)
            try:
                if tokens.refresh_token:
                    self._set_secret(connection["refresh_ref"], tokens.refresh_token)
                else:
                    self._delete_secret(connection["refresh_ref"])
            except Exception:
                if previous_access is None:
                    self._delete_secret(connection["access_ref"])
                else:
                    try:
                        self._set_secret(connection["access_ref"], previous_access)
                    except Exception:
                        pass
                raise

    def _fail_flow(self, flow_id: str, error: str) -> None:
        safe_error = str(error or "Authorization failed")[:500]
        with self._flow_lock:
            flow = self._flows.get(flow_id)
            if not flow or flow.status in {"complete", "cancelled"}:
                return
            flow.status = "error"
            flow.error = safe_error
            flow.authorization_url = ""
            flow.verification_uri = ""
            flow.user_code = ""
            flow.device_code = ""
            flow.verifier = ""
            flow.state = ""
            flow.redirect_uri = ""
            flow.cancel.set()
        if self.store.get_connection(flow.connection_id) is not None:
            self.store.update_connection(flow.connection_id, status="error", last_error=safe_error)
        self.store.audit(flow.provider, "authorize_complete", "error", flow.connection_id)

    def _expire_flows_locked(self) -> None:
        now = utc_now()
        for flow in self._flows.values():
            if flow.status == "waiting" and flow.expires_at <= now:
                flow.status = "expired"
                flow.error = "Authorization expired"
                # Do not retain short-lived authorization material after the
                # operator can no longer complete the flow. The public result
                # remains visible briefly so the UI can explain what happened.
                flow.authorization_url = ""
                flow.verification_uri = ""
                flow.user_code = ""
                flow.device_code = ""
                flow.verifier = ""
                flow.state = ""
                flow.redirect_uri = ""
                flow.cancel.set()
                if self.store.get_connection(flow.connection_id) is not None:
                    self.store.update_connection(flow.connection_id, status="error",
                                                 last_error=flow.error)
                self.store.audit(flow.provider, "authorize_expire", "error", flow.connection_id)
        # Completed/error records remain visible for a short result window.
        stale = [key for key, flow in self._flows.items() if flow.expires_at + 900 < now]
        for key in stale:
            self._flows.pop(key, None)

    def _connection(self, connection_id: str, include_refs: bool = False) -> dict:
        connection = self.store.get_connection(str(connection_id or ""), include_refs=include_refs)
        if not connection:
            raise ConnectorError("Connection not found")
        return connection

    def _select_connection(self, provider: str, connection_id: str, *, caller: ConnectorCaller | None = None) -> dict:
        if connection_id:
            connection = self._connection(connection_id, include_refs=True)
            if connection["provider"] != provider:
                raise ConnectorError("Connection belongs to a different provider")
        else:
            ready = [item for item in self.store.list_connections(provider, include_refs=True)
                     if item.get("status") == "ready"]
            if caller is not None:
                visible = []
                for item in ready:
                    try:
                        require_account_access(item, caller)
                    except ConnectorPolicyError:
                        continue
                    visible.append(item)
                ready = visible
            if len(ready) != 1:
                raise ConnectorError(
                    f"Specify connection_id; {len(ready)} ready {provider} connections are available"
                )
            connection = ready[0]
        if connection.get("status") not in {"ready", "degraded"}:
            raise ConnectorAuthError("Connection is not ready")
        return connection

    def _access_token(self, connection: dict) -> str:
        expires_at = connection.get("expires_at")
        if expires_at and float(expires_at) <= utc_now() + 60:
            return self._refresh_connection(connection)
        token = self._get_secret(connection["access_ref"])
        if not token:
            return self._refresh_connection(connection)
        return str(token)

    def _refresh_connection(self, connection: dict) -> str:
        with self._flow_lock:
            connection = self._select_connection(connection["provider"], connection["id"])
            refresh = self._get_secret(connection["refresh_ref"])
            access = self._get_secret(connection["access_ref"])
            if not refresh:
                self.store.update_connection(connection["id"], status="reauthorize",
                                             last_error="Refresh token is unavailable")
                raise ConnectorAuthError("Connection must be authorized again")
        provider = connection["provider"]
        registration = self._registration(provider)
        registration["requested_scopes"] = list(connection.get("granted_scopes") or [])
        try:
            tokens = self._adapter(provider).refresh(
                registration, str(refresh), self._registration_secret(provider)
            )
        except ConnectorError as exc:
            with self._flow_lock:
                current = self.store.get_connection(connection["id"], include_refs=True)
                if current and (self._get_secret(current["refresh_ref"]),
                                self._get_secret(current["access_ref"])) == (refresh, access):
                    self.store.update_connection(connection["id"], status="reauthorize",
                                                 last_error=str(exc)[:500])
                    self.store.audit(provider, "refresh", "error", connection["id"])
            raise ConnectorAuthError("Token refresh failed; authorize this account again") from exc
        with self._flow_lock:
            connection = self._connection(connection["id"], include_refs=True)
            # Another in-flight refresh may have failed first. Its local
            # reauthorization status does not revoke this captured credential.
            if connection["provider"] != provider or connection.get("status") not in {"ready", "degraded", "reauthorize"}:
                raise ConnectorAuthError("Connection is not ready")
            # Account reconnection preserves IDs and vault refs. Fence an older
            # refresh against the exact credentials it used, not those identities.
            if (self._get_secret(connection["refresh_ref"]),
                    self._get_secret(connection["access_ref"])) != (refresh, access):
                raise ConnectorAuthError("Connection credentials changed during refresh")
            self._save_tokens(connection, tokens)
            now = utc_now()
            metadata = dict(connection.get("metadata") or {})
            metadata["has_refresh_token"] = bool(tokens.refresh_token)
            self.store.update_connection(
                connection["id"], status="ready", last_error="",
                expires_at=(now + tokens.expires_in) if tokens.expires_in else None,
                refresh_expires_at=(now + tokens.refresh_expires_in) if tokens.refresh_expires_in else connection.get("refresh_expires_at"),
                metadata_json=compact_json(metadata),
                granted_scopes_json=compact_json(tokens.scopes or connection.get("granted_scopes") or []),
            )
            self.store.audit(provider, "refresh", "success", connection["id"])
            return tokens.access_token

    @staticmethod
    def _public_connection(connection: dict) -> dict:
        return {key: value for key, value in connection.items()
                if key not in {"access_ref", "refresh_ref"}}

