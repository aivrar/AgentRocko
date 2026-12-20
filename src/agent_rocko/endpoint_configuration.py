"""Typed, durable desired API routes; running executors are never mutated here."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import PurePosixPath
import re
import sqlite3
import stat
from urllib.parse import urlsplit

from .bounded_json import loads_bounded_json
from .log_failure_note import note_failure
from .model_provider import ModelRoute
from .provider_credentials import parse_credential_ref
from .settings_store_home import settings_store_path


MAX_ENDPOINT_ROUTES = 32
MAX_ENDPOINT_CONFIG_BYTES = 128 * 1024
MAX_ENDPOINT_CONFIG_COMMANDS = 1024
# A saved route's bounds: checked here, sent to the page in status["limits"] (endpoint_route_limits).
ROUTE_CONTEXT_TOKENS = (512, 2097152)
ROUTE_CAPACITY = (1, 64)
ROUTE_TIMEOUT_SECONDS = (0.1, 3600)
_FIELDS = {"route_ref", "provider_id", "endpoint", "model", "privacy", "context_tokens",
           "capacity", "credential_ref", "timeout_seconds", "transport", "usage_policy", "reasoning_effort", "max_output_tokens"}
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")


class EndpointConfigurationConflict(ValueError):
    """The expected revision or exact command identity differs from saved state."""


class EndpointConfigurationIntegrityError(RuntimeError):
    """Saved endpoint configuration is damaged or has an unsupported format."""


def normalize_endpoint_transport(transport, route):
    if (not isinstance(transport, dict) or set(transport) != {"kind", "windows_python"}
            or transport["kind"] != "windows_loopback"):
        raise ValueError("Endpoint transport must be an explicit Windows loopback bridge")
    parsed = urlsplit(route.endpoint)
    if (route.privacy != "local_only" or parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}):
        raise ValueError("The Windows bridge requires a local-only HTTP Windows loopback endpoint")
    executable = transport["windows_python"]
    if (not isinstance(executable, str) or not executable.startswith("/")
            or executable != executable.strip() or "\\" in executable
            or ".." in PurePosixPath(executable).parts
            or len(executable) > 4096 or not executable.lower().endswith(".exe")
            or any(ord(char) < 32 or ord(char) == 127 for char in executable)):
        raise ValueError("Windows Python must be an explicit absolute WSL executable path")
    # Do not probe the filesystem or import the SDK during settings validation.
    return {"kind": "windows_loopback", "windows_python": executable}


def endpoint_route_limits():
    """The bounds a saved route is checked against, as status sends them to the page."""
    return {"routes": MAX_ENDPOINT_ROUTES, "context_tokens": list(ROUTE_CONTEXT_TOKENS),
            "capacity": list(ROUTE_CAPACITY), "timeout_seconds": list(ROUTE_TIMEOUT_SECONDS)}


def normalize_endpoint_configurations(configurations, *, keep_null_output=False):
    if not isinstance(configurations, list) or len(configurations) > MAX_ENDPOINT_ROUTES:
        raise ValueError(f"Endpoint pool must be a list of at most {MAX_ENDPOINT_ROUTES} explicit routes")
    result = []
    seen = set()
    for config in configurations:
        if not isinstance(config, dict) or set(config) - _FIELDS:
            raise ValueError("Endpoint route contains unsupported fields")
        ref = config.get("route_ref")
        if not isinstance(ref, str) or not re.fullmatch(r"endpoint:[A-Za-z0-9][A-Za-z0-9._:/-]{0,190}", ref):
            raise ValueError("API pool route references must begin with endpoint:")
        if ref in seen:
            raise ValueError("Endpoint route references must be unique")
        seen.add(ref)
        route = ModelRoute(config.get("provider_id"), config.get("endpoint"),
                           config.get("model"), config.get("privacy"))
        context = config.get("context_tokens")
        capacity = config.get("capacity", 1)
        timeout = config.get("timeout_seconds", 120)
        if type(context) is not int or not ROUTE_CONTEXT_TOKENS[0] <= context <= ROUTE_CONTEXT_TOKENS[1]:
            raise ValueError("Each endpoint route needs an explicit bounded context length")
        if type(capacity) is not int or not ROUTE_CAPACITY[0] <= capacity <= ROUTE_CAPACITY[1]:
            raise ValueError(f"Endpoint route capacity must be between {ROUTE_CAPACITY[0]} and {ROUTE_CAPACITY[1]}")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not ROUTE_TIMEOUT_SECONDS[0] <= timeout <= ROUTE_TIMEOUT_SECONDS[1]):
            raise ValueError(f"Endpoint timeout must be between {ROUTE_TIMEOUT_SECONDS[0]} and "
                             f"{ROUTE_TIMEOUT_SECONDS[1]} seconds")
        reference = config.get("credential_ref")
        if reference is not None:
            provider, _ = parse_credential_ref(reference)
            if provider != route.provider_id:
                raise ValueError("Saved credential provider does not match the endpoint route")
        result.append({"route_ref": ref, "provider_id": route.provider_id,
                       "endpoint": route.endpoint, "model": route.model,
                       "privacy": route.privacy, "context_tokens": context,
                       "capacity": capacity, "credential_ref": reference,
                       "timeout_seconds": float(timeout)})
        output = config.get("max_output_tokens")
        if output is not None:
            if type(output) is not int or not 1 <= output <= 2**31 - 1:
                raise ValueError("Endpoint max_output_tokens must be a positive 32-bit integer or null")
            result[-1]["max_output_tokens"] = output
        elif keep_null_output and "max_output_tokens" in config:
            result[-1]["max_output_tokens"] = None
        if "usage_policy" in config:
            if config['usage_policy'] not in ('unknown', 'free_tier', 'trial', 'metered'):
                raise ValueError('Usage policy must be unknown, free_tier, trial or metered')
            result[-1]['usage_policy'] = config['usage_policy']
        if 'reasoning_effort' in config:
            effort = config['reasoning_effort']
            if route.provider_id in {'agent-rocko-local', 'lmstudio'}:
                raise ValueError('Endpoint reasoning_effort is not supported for local routes')
            if (route.provider_id == 'deepseek' and (route.privacy != 'remote_allowed'
                    or urlsplit(route.endpoint).scheme != 'https'
                    or urlsplit(route.endpoint).hostname != 'api.deepseek.com')):
                raise ValueError('DeepSeek reasoning_effort is only supported on its official API')
            if type(effort) is not str or effort not in {'none','low','high','max'}:
                raise ValueError('Endpoint reasoning_effort must be none, low, high or max')
            result[-1]['reasoning_effort'] = effort
        # Omitting this optional field preserves historical canonical bytes.
        if "transport" in config:
            result[-1]["transport"] = normalize_endpoint_transport(config["transport"], route)
    # Keep explicit file/catalog order stable; no implicit route priority policy.
    _encode(result)
    return result


_MAX_ENDPOINT_COMMAND_BYTES = MAX_ENDPOINT_CONFIG_BYTES + 1024
_MAX_ENDPOINT_RECEIPT_BYTES = MAX_ENDPOINT_CONFIG_BYTES + 1024


def _encode(value, *, max_bytes=MAX_ENDPOINT_CONFIG_BYTES):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(data) > max_bytes:
        raise ValueError("Endpoint configuration exceeds 128 KiB")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _forget_learned(rows, *, calibration_only=False):
    """Source332a review F5 (a way back up): a person's save of an endpoint forgets the windows and ceilings refusals
    taught on it, so a provider that raised its limit is used at the saved number again. It can't fail a save."""
    from .model_request_context import forget_learned
    for row in rows:
        try:
            route = ModelRoute(row["provider_id"], row["endpoint"], row["model"], row.get("privacy", "remote_allowed"))
            forget_learned(route, calibration_only=calibration_only)
        except Exception as noted:
            note_failure("endpoint_configuration.forget_learned_failed",
                         "A saved endpoint's learned limits could not be forgotten; the older learned limits stay in use.",
                         component="endpoint_configuration",
                         error=noted, code="learned_limits_not_forgotten",
                         correlation={"provider_id": row.get("provider_id") if isinstance(row, dict) else None})


class EndpointConfigurationStore:
    """One bounded pool document with revision CAS and durable exact retries."""

    def __init__(self, state_root):
        self.path = settings_store_path(state_root, "endpoints.sqlite3", saved_table="endpoint_commands")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not stat.S_ISDIR(self.path.parent.lstat().st_mode):
            raise EndpointConfigurationIntegrityError("Endpoint settings need a real directory")
        if self.path.exists() or self.path.is_symlink():
            if not stat.S_ISREG(self.path.lstat().st_mode):
                raise EndpointConfigurationIntegrityError("Endpoint settings need a regular database")
        with self._connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise EndpointConfigurationIntegrityError("Unsupported endpoint settings version")
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise EndpointConfigurationIntegrityError("Endpoint settings journal mode is unavailable")
            db.execute("BEGIN IMMEDIATE")
            # Recheck under the write transaction: two startup readers may
            # reach initialization together. Never repair/reset existing state.
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
                    raise EndpointConfigurationIntegrityError("Unversioned endpoint settings are not empty")
                db.execute("CREATE TABLE endpoint_configuration ("
                           "singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, "
                           "routes_json BLOB NOT NULL, routes_sha256 TEXT NOT NULL)")
                db.execute("CREATE TABLE endpoint_commands ("
                           "command_id TEXT PRIMARY KEY, command_sha256 TEXT NOT NULL, "
                           "response_json BLOB NOT NULL, response_sha256 TEXT NOT NULL)")
                data = _encode([])
                db.execute("INSERT INTO endpoint_configuration VALUES (1,0,?,?)", (data, _digest(data)))
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise EndpointConfigurationIntegrityError("Unsupported endpoint settings version")
            expected = {
                "endpoint_configuration": ("singleton", "revision", "routes_json", "routes_sha256"),
                "endpoint_commands": ("command_id", "command_sha256", "response_json", "response_sha256"),
            }
            for table, columns in expected.items():
                if tuple(row["name"] for row in db.execute(f"PRAGMA table_info({table})")) != columns:
                    raise EndpointConfigurationIntegrityError("Endpoint settings schema is invalid")
            self._snapshot(db)
            db.commit()
        if os.name != "nt":
            self.path.chmod(0o600)

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @staticmethod
    def _snapshot(db):
        rows = db.execute("SELECT * FROM endpoint_configuration LIMIT 2").fetchall()
        if len(rows) != 1 or rows[0]["singleton"] != 1:
            raise EndpointConfigurationIntegrityError("Endpoint settings document is missing or ambiguous")
        row = rows[0]
        if type(row["revision"]) is not int or not 0 <= row["revision"] < 2**63:
            raise EndpointConfigurationIntegrityError("Endpoint settings revision is invalid")
        data = row["routes_json"]
        try:
            if not isinstance(data, bytes) or len(data) > MAX_ENDPOINT_CONFIG_BYTES or _digest(data) != row["routes_sha256"]:
                raise ValueError("invalid digest")
            routes = normalize_endpoint_configurations(loads_bounded_json(data, max_bytes=MAX_ENDPOINT_CONFIG_BYTES))
            if _encode(routes) != data:
                raise ValueError("noncanonical routes")
        except (ValueError, TypeError) as exc:
            raise EndpointConfigurationIntegrityError("Endpoint settings failed integrity validation") from exc
        return {"schema_version": 1, "revision": row["revision"], "routes": routes,
                "routes_sha256": row["routes_sha256"]}

    @staticmethod
    def _edited_routes(drafts, saved):
        # An omitted editor field inherits the saved value. Explicit null clears it on normalization.
        limits = {row["route_ref"]: row["max_output_tokens"] for row in saved if "max_output_tokens" in row}
        return normalize_endpoint_configurations([
            {**({"max_output_tokens": limits[row["route_ref"]]} if row["route_ref"] in limits else {}), **row}
            for row in drafts])

    def snapshot(self):
        with self._connection() as db:
            return self._snapshot(db)

    def replace(self, configurations, *, expected_revision, command_id, actor_id, before_commit=None):
        return self._write("replace", normalize_endpoint_configurations(configurations, keep_null_output=True),
                           expected_revision=expected_revision, command_id=command_id,
                           actor_id=actor_id, before_commit=before_commit)

    def update(self, configuration, *, expected_revision, command_id, actor_id, before_commit=None):
        route = normalize_endpoint_configurations([configuration], keep_null_output=True)[0]
        return self._write("update", route, expected_revision=expected_revision,
                           command_id=command_id, actor_id=actor_id, before_commit=before_commit)

    def remove(self, route_ref, *, expected_revision, command_id, actor_id, before_commit=None):
        if not isinstance(route_ref, str) or not re.fullmatch(r"endpoint:[A-Za-z0-9][A-Za-z0-9._:/-]{0,190}", route_ref):
            raise ValueError("An exact endpoint route reference is required")
        return self._write("remove", route_ref, expected_revision=expected_revision,
                           command_id=command_id, actor_id=actor_id, before_commit=before_commit)

    def _write(self, action, value, *, expected_revision, command_id, actor_id, before_commit):
        if type(expected_revision) is not int or not 0 <= expected_revision < 2**63 - 1:
            raise ValueError("Expected revision must be a nonnegative bounded integer")
        for identity in (command_id, actor_id):
            if not isinstance(identity, str) or _IDENTITY.fullmatch(identity) is None:
                raise ValueError("Endpoint settings command and actor IDs must be bounded identifiers")
        command_hash = _digest(_encode({"action": action, "value": value, "expected_revision": expected_revision,
                                       "command_id": command_id, "actor_id": actor_id},
                                       max_bytes=_MAX_ENDPOINT_COMMAND_BYTES))
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._snapshot(db)
            saved = db.execute("SELECT * FROM endpoint_commands WHERE command_id=?", (command_id,)).fetchone()
            if saved is not None:
                if saved["command_sha256"] != command_hash:
                    raise EndpointConfigurationConflict("Endpoint settings command was already used for a different request")
                raw = saved["response_json"]
                if not isinstance(raw, bytes) or len(raw) > _MAX_ENDPOINT_RECEIPT_BYTES or _digest(raw) != saved["response_sha256"]:
                    raise EndpointConfigurationIntegrityError("Endpoint settings receipt failed integrity validation")
                try:
                    response = loads_bounded_json(raw, max_bytes=_MAX_ENDPOINT_RECEIPT_BYTES)
                    if not isinstance(response, dict):
                        raise ValueError("receipt must be an object")
                    routes = normalize_endpoint_configurations(response.get("routes"))
                except (TypeError, ValueError) as exc:
                    raise EndpointConfigurationIntegrityError("Endpoint settings receipt is invalid") from exc
                expected_response = {"schema_version": 1, "revision": expected_revision + 1,
                                     "routes": routes, "routes_sha256": _digest(_encode(routes))}
                if response != expected_response or response["revision"] > current["revision"]:
                    raise EndpointConfigurationIntegrityError("Endpoint settings receipt differs from its exact request")
                if ((action == "replace" and routes != self._edited_routes(value, routes))
                        or (action == "update" and self._edited_routes([value], routes)[0] not in routes)
                        or (action == "remove" and any(row["route_ref"] == value for row in routes))):
                    raise EndpointConfigurationIntegrityError("Endpoint settings receipt differs from its exact change")
                return response
            if current["revision"] != expected_revision:
                raise EndpointConfigurationConflict("Endpoint settings changed; refresh before saving")
            count = db.execute("SELECT COUNT(*) FROM endpoint_commands").fetchone()[0]
            if count >= MAX_ENDPOINT_CONFIG_COMMANDS:
                raise EndpointConfigurationConflict("Endpoint settings reached the saved-command limit")
            if action == "replace":
                routes = self._edited_routes(value, current["routes"])
            elif action == "update":
                value = self._edited_routes([value], current["routes"])[0]
                found = any(row["route_ref"] == value["route_ref"] for row in current["routes"])
                routes = [value if row["route_ref"] == value["route_ref"] else row for row in current["routes"]]
                if not found:
                    routes.append(value)
            else:
                routes = [row for row in current["routes"] if row["route_ref"] != value]
                if len(routes) == len(current["routes"]):
                    raise ValueError("The endpoint route is not saved")
            routes = normalize_endpoint_configurations(routes)
            data = _encode(routes)
            revision = expected_revision + 1
            response = {"schema_version": 1, "revision": revision, "routes": routes, "routes_sha256": _digest(data)}
            encoded_response = _encode(response, max_bytes=_MAX_ENDPOINT_RECEIPT_BYTES)
            db.execute("UPDATE endpoint_configuration SET revision=?, routes_json=?, routes_sha256=? WHERE singleton=1",
                       (revision, data, _digest(data)))
            db.execute("INSERT INTO endpoint_commands VALUES (?,?,?,?)",
                       (command_id, command_hash, encoded_response, _digest(encoded_response)))
            if before_commit is not None:
                before_commit(routes)
            db.commit()
            from .model_route_cooling import clear
            for provider_id in {row["provider_id"] for row in routes if row not in current["routes"]}:
                clear(provider_id)
            changed = [row for row in routes if row not in current["routes"]]
            _forget_learned(changed)
            if action != "remove":
                saved = routes if action == "replace" else [value]
                _forget_learned([row for row in saved if row not in changed], calibration_only=True)
            return response
