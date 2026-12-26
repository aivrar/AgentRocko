"""Durable connector metadata, policy, audit, and bounded HTTP primitives.

Transferred from the TQ Server donor (agent/connectors/core.py, SHA-256
563dd356d1448023d834a6f99ddea3146da38e32b44104a7db936137ca806913).  AR change:
the store path is explicit and AR-owned; there is no donor memory-directory or
environment fallback.
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable



MAX_HTTP_RESPONSE = 4 * 1024 * 1024
MAX_TOOL_ITEMS = 100

_CONNECTION_STATUS_PRIORITY = {
    "ready": 6,
    "degraded": 5,
    "reauthorize": 4,
    "authorizing": 3,
    "error": 2,
    "cancelled": 1,
}


class ConnectorError(RuntimeError):
    """Safe connector error suitable for bridge/tool responses."""


class ConnectorHTTPError(ConnectorError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class ConnectorAuthError(ConnectorError):
    pass


class ConnectorPermissionError(ConnectorError):
    """The credential is valid but cannot perform this provider operation."""


class ConnectorNotFoundError(ConnectorError):
    """The authenticated provider confirmed that one resource is absent."""


class ConnectorPolicyError(ConnectorError):
    pass


def utc_now() -> float:
    return time.time()


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def json_object(raw: str | None, default: dict | None = None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else dict(default or {})


def json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        value = []
    return value if isinstance(value, list) else []


@dataclass(frozen=True)
class ConnectorManifest:
    provider: str
    title: str
    auth_method: str
    default_scopes: tuple[str, ...]
    optional_scopes: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    documentation_url: str = ""
    api_hosts: tuple[str, ...] = ()
    token_hosts: tuple[str, ...] = ()
    tools: tuple[dict[str, Any], ...] = ()

    def public_dict(self) -> dict:
        return {
            "provider": self.provider,
            "title": self.title,
            "auth_method": self.auth_method,
            "default_scopes": list(self.default_scopes),
            "optional_scopes": list(self.optional_scopes),
            "capabilities": list(self.capabilities),
            "documentation_url": self.documentation_url,
            "tools": [dict(item) for item in self.tools],
        }


@dataclass
class AuthTokens:
    access_token: str
    refresh_token: str = ""
    expires_in: int | None = None
    refresh_expires_in: int | None = None
    scopes: list[str] = field(default_factory=list)
    token_type: str = "Bearer"


class ConnectorStore:
    """Small WAL-backed store containing no credential values."""

    def __init__(self, path: str | Path):
        if not path:
            raise ConnectorError("Connector store path is required")
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._init_lock = threading.Lock()
        self._initialized = False
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.path), timeout=10.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def initialize(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            with self._connect() as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS connector_registrations (
                      provider TEXT PRIMARY KEY,
                      client_id TEXT NOT NULL DEFAULT '',
                      tenant TEXT NOT NULL DEFAULT '',
                      secret_ref TEXT NOT NULL DEFAULT '',
                      config_json TEXT NOT NULL DEFAULT '{}',
                      updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS connector_connections (
                      id TEXT PRIMARY KEY,
                      provider TEXT NOT NULL,
                      account_label TEXT NOT NULL DEFAULT '',
                      external_subject TEXT NOT NULL DEFAULT '',
                      display_name TEXT NOT NULL DEFAULT '',
                      status TEXT NOT NULL,
                      auth_method TEXT NOT NULL,
                      access_ref TEXT NOT NULL,
                      refresh_ref TEXT NOT NULL DEFAULT '',
                      granted_scopes_json TEXT NOT NULL DEFAULT '[]',
                      policy_json TEXT NOT NULL DEFAULT '{}',
                      metadata_json TEXT NOT NULL DEFAULT '{}',
                      expires_at REAL,
                      refresh_expires_at REAL,
                      created_at REAL NOT NULL,
                      updated_at REAL NOT NULL,
                      last_health_at REAL,
                      last_error TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_connector_connections_provider
                      ON connector_connections(provider, status, updated_at DESC);
                    CREATE TABLE IF NOT EXISTS connector_audit (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      connection_id TEXT NOT NULL DEFAULT '',
                      provider TEXT NOT NULL,
                      operation TEXT NOT NULL,
                      tool_name TEXT NOT NULL DEFAULT '',
                      outcome TEXT NOT NULL,
                      latency_ms INTEGER NOT NULL DEFAULT 0,
                      http_status INTEGER,
                      created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_connector_audit_created
                      ON connector_audit(created_at DESC);
                    """
                )
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            self._initialized = True

    def save_registration(self, provider: str, client_id: str, tenant: str = "",
                          secret_ref: str = "", config: dict | None = None) -> dict:
        now = utc_now()
        with self._connect() as db:
            db.execute(
                """INSERT INTO connector_registrations
                   (provider,client_id,tenant,secret_ref,config_json,updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(provider) DO UPDATE SET
                     client_id=excluded.client_id, tenant=excluded.tenant,
                     secret_ref=excluded.secret_ref, config_json=excluded.config_json,
                     updated_at=excluded.updated_at""",
                (provider, client_id, tenant, secret_ref, compact_json(config or {}), now),
            )
        return self.get_registration(provider) or {}

    def get_registration(self, provider: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM connector_registrations WHERE provider=?", (provider,)
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["config"] = json_object(data.pop("config_json", "{}"))
        data["has_client_secret"] = bool(data.get("secret_ref"))
        data.pop("secret_ref", None)
        return data

    def registration_secret_ref(self, provider: str) -> str:
        with self._connect() as db:
            row = db.execute(
                "SELECT secret_ref FROM connector_registrations WHERE provider=?", (provider,)
            ).fetchone()
        return str(row[0]) if row else ""

    def create_connection(self, provider: str, auth_method: str,
                          scopes: list[str], policy: dict | None = None,
                          account_label: str = "") -> dict:
        connection_id = uuid.uuid4().hex
        now = utc_now()
        access_ref = f"connector:{connection_id}:access"
        refresh_ref = f"connector:{connection_id}:refresh"
        with self._connect() as db:
            db.execute(
                """INSERT INTO connector_connections
                   (id,provider,account_label,status,auth_method,access_ref,refresh_ref,
                    granted_scopes_json,policy_json,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (connection_id, provider, account_label, "authorizing", auth_method,
                 access_ref, refresh_ref, compact_json(scopes),
                 compact_json(policy or default_policy()), now, now),
            )
        return self.get_connection(connection_id, include_refs=True) or {}

    def update_connection(self, connection_id: str, **fields: Any) -> dict:
        allowed = {
            "account_label", "external_subject", "display_name", "status",
            "granted_scopes_json", "policy_json", "metadata_json", "expires_at",
            "refresh_expires_at", "last_health_at", "last_error",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get_connection(connection_id, include_refs=True) or {}
        updates["updated_at"] = utc_now()
        columns = ",".join(f"{key}=?" for key in updates)
        values = list(updates.values()) + [connection_id]
        with self._connect() as db:
            cur = db.execute(
                f"UPDATE connector_connections SET {columns} WHERE id=?", values
            )
            if cur.rowcount != 1:
                raise ConnectorError("Connection not found")
        return self.get_connection(connection_id, include_refs=True) or {}

    def get_connection(self, connection_id: str, include_refs: bool = False) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM connector_connections WHERE id=?", (connection_id,)
            ).fetchone()
        return self._connection_dict(row, include_refs) if row else None

    def update_policy(self, connection_id: str, change: Callable[[dict], dict]) -> dict:
        conflict = "Account permissions changed. Refresh accounts before saving your changes."
        with self._connect() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM connector_connections WHERE id=?", (connection_id,)).fetchone()
            if row is None:
                raise ConnectorError("Connection not found")
            policy = change(self._connection_dict(row, include_refs=False))
            try:
                cursor = db.execute(
                    "UPDATE connector_connections SET policy_json=?, updated_at=? WHERE id=? AND policy_json=? RETURNING *",
                    (compact_json(policy), utc_now(), connection_id, row["policy_json"]),
                )
                updated = cursor.fetchone()
                cursor.close()
            except sqlite3.OperationalError as error:
                # In WAL mode a different connection may commit after our read.
                # SQLite refuses to promote that stale snapshot into a writer.
                if getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY:
                    raise ConnectorError(conflict) from error
                raise
            if updated is None:
                raise ConnectorError(conflict)
            return self._connection_dict(updated, include_refs=False)

    def list_connections(self, provider: str = "", include_refs: bool = False,
                         include_superseded: bool = False) -> list[dict]:
        query = "SELECT * FROM connector_connections"
        args: tuple[Any, ...] = ()
        if provider:
            query += " WHERE provider=?"
            args = (provider,)
        query += " ORDER BY updated_at DESC"
        with self._connect() as db:
            rows = db.execute(query, args).fetchall()
        records = [self._connection_dict(row, include_refs) for row in rows]
        if include_superseded:
            return records

        # Reauthorization used to create a second durable record for the same
        # provider identity. Keep every credential record on disk, but expose
        # exactly one deterministic account to the UI and model tools. A
        # healthy connection always outranks a newer stale one.
        canonical: dict[tuple[str, str], dict] = {}
        unbound: list[dict] = []
        for record in records:
            subject = str(record.get("external_subject") or "").strip()
            provider_name = str(record.get("provider") or "").strip()
            if not subject or not provider_name:
                unbound.append(record)
                continue
            key = (provider_name, subject)
            current = canonical.get(key)
            candidate_rank = (
                _CONNECTION_STATUS_PRIORITY.get(str(record.get("status") or "").lower(), 0),
                float(record.get("updated_at") or 0),
                float(record.get("created_at") or 0),
                str(record.get("id") or ""),
            )
            current_rank = (
                _CONNECTION_STATUS_PRIORITY.get(str(current.get("status") or "").lower(), 0),
                float(current.get("updated_at") or 0),
                float(current.get("created_at") or 0),
                str(current.get("id") or ""),
            ) if current else None
            if current_rank is None or candidate_rank > current_rank:
                canonical[key] = record
        visible = [*canonical.values(), *unbound]
        return sorted(
            visible,
            key=lambda item: (float(item.get("updated_at") or 0), str(item.get("id") or "")),
            reverse=True,
        )

    def delete_connection(self, connection_id: str) -> dict | None:
        record = self.get_connection(connection_id, include_refs=True)
        if not record:
            return None
        with self._connect() as db:
            db.execute("DELETE FROM connector_connections WHERE id=?", (connection_id,))
        return record

    def _connection_dict(self, row: sqlite3.Row, include_refs: bool) -> dict:
        data = dict(row)
        data["granted_scopes"] = json_list(data.pop("granted_scopes_json", "[]"))
        data["policy"] = normalize_policy(json_object(data.pop("policy_json", "{}")))
        data["policy_sha256"] = hashlib.sha256(compact_json(data["policy"]).encode('utf-8')).hexdigest()
        data["metadata"] = json_object(data.pop("metadata_json", "{}"))
        if not include_refs:
            data.pop("access_ref", None)
            data.pop("refresh_ref", None)
        # refresh_ref is always a vault name; whether a refresh token was saved
        # is recorded in metadata when tokens are stored or refreshed.
        data["has_refresh_token"] = bool(data["metadata"].get("has_refresh_token"))
        return data

    def audit(self, provider: str, operation: str, outcome: str,
              connection_id: str = "", tool_name: str = "", latency_ms: int = 0,
              http_status: int | None = None) -> None:
        with self._connect() as db:
            db.execute(
                """INSERT INTO connector_audit
                   (connection_id,provider,operation,tool_name,outcome,latency_ms,http_status,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (connection_id, provider, operation[:80], tool_name[:120], outcome[:40],
                 max(0, int(latency_ms)), http_status, utc_now()),
            )
            # Bound durable audit growth without retaining request bodies.
            db.execute(
                "DELETE FROM connector_audit WHERE id NOT IN "
                "(SELECT id FROM connector_audit ORDER BY id DESC LIMIT 10000)"
            )

    def list_audit(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM connector_audit ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def integrity(self) -> str:
        with self._connect() as db:
            return str(db.execute("PRAGMA quick_check").fetchone()[0])


def default_policy() -> dict:
    return {
        "allow_read": True,
        "allow_write": False,
        "allow_destructive": False,
        "allowed_tools": [],
        "agent_access": {},
    }


def normalize_policy(value: Mapping[str, Any] | None) -> dict:
    from .access_rules import normalize_access_rules

    base = default_policy()
    value = {} if value is None else value
    # Application-service payloads arrive frozen (MappingProxyType / tuple).
    if not isinstance(value, Mapping) or set(value) - set(base):
        raise ConnectorPolicyError("Unsupported account policy fields")
    for key in ("allow_read", "allow_write", "allow_destructive"):
        if key in value:
            if type(value[key]) is not bool:
                raise ConnectorPolicyError(f"{key} must be true or false")
            base[key] = value[key]
    if not base["allow_write"]:
        base["allow_destructive"] = False
    tools = value.get("allowed_tools", [])
    if (not isinstance(tools, (list, tuple)) or len(tools) > 200
            or any(not isinstance(item, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,119}', item) for item in tools)):
        raise ConnectorPolicyError("Allowed tools must be a bounded list of connector tool names")
    base["allowed_tools"] = sorted(set(tools))
    base["agent_access"] = normalize_access_rules(value.get("agent_access", {}))
    return base


def enforce_policy(connection: dict, tool_name: str, effect: str) -> None:
    policy = normalize_policy(connection.get("policy"))
    allowed_tools = policy.get("allowed_tools") or []
    if allowed_tools and tool_name not in allowed_tools:
        raise ConnectorPolicyError(f"{tool_name} is not allowed for this connection")
    if effect == "destructive":
        if not policy.get("allow_write", False) or not policy.get(
                "allow_destructive", False):
            raise ConnectorPolicyError(
                "destructive actions require both write and destructive permission "
                "for this connection"
            )
        return
    flag = {"read": "allow_read", "write": "allow_write"}.get(effect)
    if not flag or not policy.get(flag, False):
        raise ConnectorPolicyError(f"{effect} actions are disabled for this connection")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BoundedHttpClient:
    """HTTPS-only allowlisted HTTP client that never forwards auth on redirects."""

    def __init__(self, allowed_hosts: tuple[str, ...], timeout: float = 30.0,
                 max_response: int = MAX_HTTP_RESPONSE,
                 opener: Any | None = None):
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.timeout = max(1.0, min(float(timeout), 60.0))
        self.max_response = max(1024, min(int(max_response), 16 * 1024 * 1024))
        self.opener = opener or urllib.request.build_opener(_NoRedirect())

    def request(self, method: str, url: str, *, headers: dict | None = None,
                json_body: dict | list | None = None,
                form_body: dict | None = None,
                raw_body: bytes | None = None,
                content_type: str | None = None) -> tuple[int, dict, dict]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in self.allowed_hosts:
            raise ConnectorError("Connector refused a non-HTTPS or unapproved provider URL")
        if parsed.username or parsed.password:
            raise ConnectorError("Connector refused URL user information")
        body = None
        req_headers = {"Accept": "application/json", "User-Agent": "TQ-Connector/1.0"}
        req_headers.update(headers or {})
        if json_body is not None:
            body = compact_json(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        elif form_body is not None:
            body = urllib.parse.urlencode(form_body).encode("utf-8")
            req_headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif raw_body is not None:
            body = raw_body
            req_headers["Content-Type"] = content_type or "application/octet-stream"
        request = urllib.request.Request(url, data=body, method=method.upper(), headers=req_headers)
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except (OSError, urllib.error.URLError) as exc:
            raise ConnectorError(f"Provider request failed: {exc}") from exc
        status = int(getattr(response, "status", getattr(response, "code", 0)) or 0)
        try:
            if 300 <= status < 400:
                raise ConnectorError("Provider redirect refused to protect credentials")
            try:
                raw = response.read(self.max_response + 1)
            except OSError as exc:
                raise ConnectorError(f"Provider response failed: {exc}") from exc
            if len(raw) > self.max_response:
                raise ConnectorError("Provider response exceeded the connector size limit")
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {"message": raw[:500].decode("utf-8", errors="replace")}
            if not isinstance(payload, dict):
                payload = {"items": payload}
            response_headers = {
                str(k).lower(): str(v) for k, v in (response.headers or {}).items()
            }
        finally:
            try:
                response.close()
            except Exception:
                pass
        if status < 200 or status >= 300:
            message = payload.get("message") or payload.get("error_description") or payload.get("error")
            safe_message = str(message or f"Provider returned HTTP {status}")
            if status == 401:
                raise ConnectorAuthError(safe_message)
            if status == 403:
                raise ConnectorPermissionError(safe_message)
            if status == 404:
                raise ConnectorNotFoundError(safe_message)
            raise ConnectorHTTPError(status, safe_message)
        return status, payload, response_headers

    def request_one_redirect_bytes(
        self,
        method: str,
        url: str,
        *,
        headers: dict | None = None,
        redirect_host_suffixes: tuple[str, ...],
    ) -> tuple[int, bytes, dict]:
        """Follow one explicit HTTPS redirect without forwarding credentials.

        This is intentionally separate from ``request``. Provider API calls
        continue to reject redirects; the only caller is a bounded download
        operation whose provider contract explicitly returns a signed URL.
        """

        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme != "https"
            or (parsed.hostname or "").lower() not in self.allowed_hosts
            or parsed.username
            or parsed.password
            or parsed.port not in {None, 443}
        ):
            raise ConnectorError(
                "Connector refused a non-HTTPS or unapproved provider URL"
            )
        request_headers = {
            "Accept": "application/json",
            "User-Agent": "TQ-Connector/1.0",
        }
        request_headers.update(headers or {})
        request = urllib.request.Request(
            url, method=method.upper(), headers=request_headers,
        )
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except (OSError, urllib.error.URLError) as exc:
            raise ConnectorError(f"Provider request failed: {exc}") from exc
        status = int(
            getattr(response, "status", getattr(response, "code", 0)) or 0
        )
        response_headers = {
            str(k).lower(): str(v) for k, v in (response.headers or {}).items()
        }
        try:
            if status != 302:
                raise ConnectorError(
                    f"Provider returned HTTP {status}; expected one download redirect"
                )
            location = response_headers.get("location", "").strip()
        finally:
            try:
                response.close()
            except Exception:
                pass

        redirected = urllib.parse.urlsplit(location)
        redirect_host = (redirected.hostname or "").lower()
        approved_suffixes = tuple(
            value.strip().lower().lstrip(".")
            for value in redirect_host_suffixes if value.strip()
        )
        approved_host = any(
            redirect_host == suffix or redirect_host.endswith("." + suffix)
            for suffix in approved_suffixes
        )
        if (
            redirected.scheme != "https"
            or not approved_host
            or redirected.username
            or redirected.password
            or redirected.port not in {None, 443}
        ):
            raise ConnectorError("Provider returned an unapproved download URL")

        # Deliberately construct a new request with no caller-provided headers.
        # In particular, Authorization never crosses the redirect boundary.
        download_request = urllib.request.Request(
            location,
            method="GET",
            headers={
                "Accept": "text/plain",
                "User-Agent": "TQ-Connector/1.0",
            },
        )
        try:
            download = self.opener.open(download_request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            download = exc
        except (OSError, urllib.error.URLError) as exc:
            raise ConnectorError(f"Provider download failed: {exc}") from exc
        download_status = int(
            getattr(download, "status", getattr(download, "code", 0)) or 0
        )
        try:
            if 300 <= download_status < 400:
                raise ConnectorError("Provider returned more than one redirect")
            try:
                raw = download.read(self.max_response + 1)
            except OSError as exc:
                raise ConnectorError(f"Provider download failed: {exc}") from exc
            if len(raw) > self.max_response:
                raise ConnectorError("Provider download exceeded the connector size limit")
            download_headers = {
                str(k).lower(): str(v)
                for k, v in (download.headers or {}).items()
            }
        finally:
            try:
                download.close()
            except Exception:
                pass
        if download_status < 200 or download_status >= 300:
            raise ConnectorError(f"Provider download returned HTTP {download_status}")
        return download_status, raw, download_headers
