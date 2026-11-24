"""Read-only creator-suite companion discovery and health helpers."""
from __future__ import annotations

import concurrent.futures
import copy
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from bridge_core import DATA_DIR
from bridge_reliability import env_float, env_path as typed_env_path, env_string


CATALOG_SCHEMA = "vme.creator_suite.companions"
CATALOG_VERSION = 2
DEFAULT_REGISTRY_PATHS = (
    DATA_DIR / "state" / "creator_suite_integrations.json",
)
APPHUB_REGISTRY_ENV = "VME_APPHUB_REGISTRY_DIR"
APPHUB_REGISTRY_SUFFIX = ("AppHub", "registry")
PROBE_TIMEOUT_SECONDS = env_float("VME_COMPANION_PROBE_TIMEOUT", 0.8, 0.1, 10.0)
MAX_PROBE_BYTES = 256 * 1024
MAX_COMPANION_PROBES = 16
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TOKEN_KEYS = {"token", "api_token", "access_token", "key", "api_key", "apikey", "authorization"}

BUILTIN_COMPANIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "tq_server",
        "name": "TQ Server",
        "base_url": "http://127.0.0.1:10090",
        "capabilities": ["llm", "models", "orchestration", "subagents"],
        "provider_id": "tq_server",
        "auth": {"header": "Authorization", "scheme": "Bearer", "credential_ref": "env:TQ_AUTH_TOKEN"},
    },
    {
        "id": "tts_server",
        "name": "TTS Server",
        "base_url": "http://127.0.0.1:8300",
        "ui_url": "http://127.0.0.1:9300",
        "capabilities": ["tts", "speech", "voice", "audio"],
        "provider_id": "tts_server",
    },
)


def _safe_text(value: Any, default: str = "", limit: int = 240) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    return text[:limit]


def _safe_id(value: Any, default: str = "", limit: int = 80) -> str:
    raw = _safe_text(value, default, limit)
    out = "".join(ch.lower() if ch.isalnum() else "_" for ch in raw)
    out = "_".join(part for part in out.split("_") if part)
    return out[:limit] or default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_credential_ref(value: Any) -> str:
    text = _safe_text(value, "", 96)
    if not text.lower().startswith("env:"):
        return ""
    name = text[4:].strip()
    if not name or len(name) > 80:
        return ""
    if not all(ch.isalnum() or ch == "_" for ch in name):
        return ""
    return f"env:{name}"


def _safe_capabilities(value: Any) -> list[str]:
    out: list[str] = []
    source = value if isinstance(value, list) else []
    for item in source[:32]:
        cap = _safe_id(item, "", 80)
        if cap and cap not in out:
            out.append(cap)
    return out


def _redact_url(url: Any) -> str:
    text = _safe_text(url, "", 1000)
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return "<bad-url>"
    if not parsed.query:
        return urllib.parse.urlunsplit(parsed)
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    safe_pairs = []
    for key, value in pairs:
        safe_pairs.append((key, "***" if key.lower() in TOKEN_KEYS else value))
    return urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(safe_pairs)))


def _redact_text(value: Any, secrets: tuple[str, ...] | list[str] = ()) -> str:
    text = _safe_text(value, "", 1000)
    for secret in secrets:
        if secret:
            text = text.replace(str(secret), "***")
    return text


def _safe_endpoints(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = _safe_id(key, "", 80)
        url = _redact_url(value)
        if name and url:
            out[name] = url
    return out


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.strip("[]").lower()
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return bool(socket.gethostbyname(host).startswith("127."))
    except OSError:
        return False


def _choose_endpoint(endpoints: dict[str, str], *names: str) -> str:
    for name in names:
        url = endpoints.get(name)
        if url and _is_loopback_url(url):
            return url
    for name in names:
        if endpoints.get(name):
            return endpoints[name]
    for key in sorted(endpoints):
        url = endpoints[key]
        if url and _is_loopback_url(url):
            return url
    return ""


def _auth_token_file(raw: Any, source: Path | None) -> str:
    if source is None or not isinstance(raw, dict):
        return ""
    value = _safe_text(raw.get("token_file"), "", 500)
    if not value:
        return ""
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = source.parent / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to((source.parent / ".sessions").resolve())
        if resolved.stat().st_size > 4096:
            return ""
        return resolved.read_text(encoding="utf-8").strip()[:500]
    except (OSError, UnicodeError, ValueError):
        return ""


def _normalize_auth(raw: Any, source: Path | None = None) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(raw, dict):
        return None, ""
    header = _safe_text(raw.get("header") or "Authorization", "", 80)
    scheme = _safe_text(raw.get("scheme"), "", 40)
    credential_ref = _safe_credential_ref(raw.get("credential_ref"))
    token = _safe_text(raw.get("token"), "", 500) or _auth_token_file(raw, source)
    auth: dict[str, Any] = {}
    if header:
        auth["header"] = header
    if scheme:
        auth["scheme"] = scheme
    if credential_ref:
        auth["credential_ref"] = credential_ref
    if raw.get("token_file"):
        auth["session_token_file"] = True
    auth["credential_present"] = bool(token or credential_ref)
    return auth, token


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in item.items():
        if str(key).startswith("_"):
            continue
        if isinstance(value, dict):
            out[key] = _public_item(value)
        elif isinstance(value, list):
            out[key] = [
                _public_item(v) if isinstance(v, dict) else v
                for v in value
            ]
        else:
            out[key] = value
    return out


def _normalize_companion(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = _safe_text(raw.get("name"), "", 120)
    comp_id = _safe_id(raw.get("id") or name, "", 80)
    if not comp_id or not name:
        return None
    auth, token = _normalize_auth(raw.get("auth"))
    item = {
        "id": comp_id,
        "name": name,
        "path": _safe_text(raw.get("path"), "", 500),
        "base_url": _redact_url(raw.get("base_url")),
        "ui_url": _redact_url(raw.get("ui_url")),
        "capabilities": _safe_capabilities(raw.get("capabilities")),
        "provider_id": _safe_id(raw.get("provider_id") or comp_id, comp_id, 80),
    }
    if auth:
        item["auth"] = auth
    if token:
        item["_auth_token"] = token
    return item


def _normalize_apphub_app(raw: Any, source: Path) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = _safe_text(raw.get("name"), "", 120)
    comp_id = _safe_id(raw.get("id") or name, "", 80)
    if not comp_id or not name:
        return None
    endpoints = _safe_endpoints(raw.get("endpoints"))
    auth, token = _normalize_auth(raw.get("auth"), source)
    extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
    capabilities = _safe_capabilities(raw.get("capabilities") or extra.get("capabilities"))
    item: dict[str, Any] = {
        "id": comp_id,
        "name": _safe_text(raw.get("title") or name.replace("_", " ").title(), name, 120),
        "version": _safe_text(raw.get("version"), "", 80),
        "path": _safe_text(raw.get("app_dir") or raw.get("path"), "", 500),
        "base_url": _choose_endpoint(endpoints, "localhost_api", "api", "bridge", "gateway", "web"),
        "ui_url": _choose_endpoint(endpoints, "localhost_web", "web", "api", "bridge"),
        "endpoints": endpoints,
        "endpoint_roles": copy.deepcopy(raw.get("endpoint_roles"))
        if isinstance(raw.get("endpoint_roles"), dict) else {},
        "runtime": copy.deepcopy(raw.get("runtime"))
        if isinstance(raw.get("runtime"), dict) else {},
        "capabilities": capabilities,
        "provider_id": comp_id,
        "pid": _safe_int(raw.get("pid")),
        "started_at": _safe_text(raw.get("started_at"), "", 80),
        "source": str(source),
        "source_kind": "apphub",
    }
    if auth:
        item["auth"] = auth
    if token:
        item["_auth_token"] = token
    return item


def _registry_paths() -> list[Path]:
    # Merge lower-precedence defaults first; later registries win by id.
    paths: list[Path] = list(DEFAULT_REGISTRY_PATHS)
    configured = env_string("VME_CREATOR_SUITE_REGISTRY", "", max_length=32_000)
    if configured:
        paths.append(typed_env_path("VME_CREATOR_SUITE_REGISTRY", DEFAULT_REGISTRY_PATHS[0]))
    out: list[Path] = []
    for path in paths:
        if path not in out:
            out.append(path)
    return out


def _apphub_registry_dirs() -> list[Path]:
    paths: list[Path] = []
    local_appdata = env_string("LOCALAPPDATA", "", max_length=32_000)
    if local_appdata:
        paths.append(typed_env_path("LOCALAPPDATA", DATA_DIR).joinpath(*APPHUB_REGISTRY_SUFFIX))
    # An explicit portable/test registry is authoritative over OS discovery.
    configured = env_string(APPHUB_REGISTRY_ENV, "", max_length=32_000)
    if configured:
        paths.append(typed_env_path(APPHUB_REGISTRY_ENV, DATA_DIR / "state"))
    out: list[Path] = []
    for path in paths:
        if path not in out:
            out.append(path)
    return out


def _read_registry(path: Path) -> tuple[list[dict[str, Any]], str]:
    if not path.is_file():
        return [], ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [], f"{path}: {exc}"
    apps = raw.get("apps") if isinstance(raw, dict) else None
    if not isinstance(apps, list):
        return [], f"{path}: missing apps list"
    companions = []
    for app in apps:
        item = _normalize_companion(app)
        if item:
            item["source"] = str(path)
            companions.append(item)
    return companions, ""


def _read_apphub_registry_dir(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    companions: list[dict[str, Any]] = []
    if not path.is_dir():
        return companions, warnings
    for file in sorted(path.glob("*.json"))[:64]:
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
        except Exception as exc:
            warnings.append(f"{file}: {_redact_text(exc)}")
            continue
        item = _normalize_apphub_app(raw, file)
        if item:
            companions.append(item)
    return companions, warnings


def _merge_companion(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
    for key, value in incoming.items():
        if key.startswith("_"):
            if value:
                existing[key] = value
            continue
        if value in ("", [], {}, None, 0) and key != "pid":
            continue
        if key == "capabilities":
            merged = list(existing.get("capabilities") or [])
            for cap in value if isinstance(value, list) else []:
                if cap not in merged:
                    merged.append(cap)
            existing[key] = merged
        elif key == "auth" and isinstance(value, dict):
            auth = dict(existing.get("auth") or {})
            auth.update(value)
            existing[key] = auth
        elif key == "endpoints" and isinstance(value, dict):
            endpoints = dict(existing.get("endpoints") or {})
            endpoints.update(value)
            existing[key] = endpoints
        else:
            existing[key] = value


def _probe_headers(item: dict[str, Any]) -> dict[str, str]:
    token = str(item.get("_auth_token") or "").strip()
    auth = item.get("auth") if isinstance(item.get("auth"), dict) else {}
    header = str(auth.get("header") or "").strip()
    if not token or not header:
        return {}
    if header.lower() == "authorization":
        scheme = str(auth.get("scheme") or "Bearer").strip() or "Bearer"
        return {header: f"{scheme} {token}"}
    return {header: token}


def _read_probe_json(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any] | None, str]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "VideoMakerEditor/companion-probe",
            **headers,
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        status = int(getattr(resp, "status", None) or resp.getcode())
        raw = resp.read(MAX_PROBE_BYTES + 1)
    if len(raw) > MAX_PROBE_BYTES:
        return status, None, "response too large"
    if not raw:
        return status, None, ""
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return status, None, "response was not JSON"
    return status, payload if isinstance(payload, dict) else {"value": payload}, ""


def _classify_error(exc: Exception, secret: str = "") -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if int(exc.code) in {401, 403}:
            return "auth_required"
        if int(exc.code) in {503, 504}:
            return "loading"
        return "error"
    if isinstance(exc, TimeoutError):
        return "unresponsive"
    reason = getattr(exc, "reason", None)
    text = _redact_text(reason if reason is not None else exc, [secret]).lower()
    if "timed out" in text or "timeout" in text:
        return "unresponsive"
    if "connection refused" in text or "actively refused" in text or "winerror 10061" in text:
        return "offline"
    return "error"


def _probe_companion(item: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    base_url = str(item.get("base_url") or "").rstrip("/")
    token = str(item.get("_auth_token") or "")
    if not base_url:
        return {"status": "unknown", "ok": False, "reason": "missing base_url", "elapsed_ms": 0}
    if not _is_loopback_url(base_url):
        return {
            "status": "skipped",
            "ok": False,
            "reason": "not a loopback endpoint",
            "base_url": _redact_url(base_url),
            "elapsed_ms": 0,
        }
    paths = ["/api/live", "/health"]
    require_all_paths = False
    if item.get("id") in {"local_llama_cpp", "llama_cpp", "tq_llama"}:
        paths = ["/health", "/props", "/v1/models"]
        require_all_paths = True
    headers = _probe_headers(item)
    errors: list[str] = []
    summary: dict[str, Any] = {}
    healthy_paths: list[str] = []
    timeout = max(0.1, PROBE_TIMEOUT_SECONDS)
    for path in paths:
        url = base_url + path
        try:
            status, payload, parse_warning = _read_probe_json(url, headers, timeout)
        except Exception as exc:
            errors.append(f"{path}: {_redact_text(exc, [token])}")
            last_status = _classify_error(exc, token)
            if last_status in {"auth_required", "loading"}:
                return {
                    "status": last_status,
                    "ok": False,
                    "path": path,
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    "error": _redact_text(exc, [token]),
                }
            continue
        if 200 <= status < 300:
            healthy_paths.append(path)
            if payload:
                for key in ("status", "ok", "app", "message", "model_alias", "modalities", "total_slots"):
                    if key in payload:
                        summary[key] = payload[key]
                if path == "/v1/models":
                    raw_models = payload.get("data") or payload.get("models")
                    if isinstance(raw_models, list):
                        summary["model_count"] = len(raw_models)
            if not require_all_paths:
                return {
                    "status": "ready",
                    "ok": True,
                    "path": path,
                    "http_status": status,
                    "summary": summary,
                    "warning": parse_warning,
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
            continue
        errors.append(f"{path}: HTTP {status}")
    if require_all_paths and healthy_paths:
        return {
            "status": "ready" if len(healthy_paths) == len(paths) else "partial",
            "ok": len(healthy_paths) == len(paths),
            "paths": healthy_paths,
            "summary": summary,
            "errors": errors[:4],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    elapsed = int((time.perf_counter() - started) * 1000)
    status = "offline"
    if any("timed out" in err.lower() or "timeout" in err.lower() for err in errors):
        status = "unresponsive"
    return {
        "status": status,
        "ok": False,
        "elapsed_ms": elapsed,
        "errors": errors[:4],
    }


def _probe_all(companions: list[dict[str, Any]]) -> None:
    targets = [item for item in companions if item.get("base_url")][:MAX_COMPANION_PROBES]
    if not targets:
        return
    workers = min(8, max(1, len(targets)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(_probe_companion, item): item for item in targets}
        for future in concurrent.futures.as_completed(future_map):
            item = future_map[future]
            try:
                item["health"] = future.result()
            except Exception as exc:
                item["health"] = {
                    "status": "error",
                    "ok": False,
                    "error": _redact_text(exc, [str(item.get("_auth_token") or "")]),
                }


def companion_catalog(probe_health: bool = True) -> dict[str, Any]:
    companions = [copy.deepcopy(item) for item in BUILTIN_COMPANIONS]
    warnings: list[str] = []
    seen = {item["id"] for item in companions}
    for path in _registry_paths():
        items, warning = _read_registry(path)
        if warning:
            warnings.append(warning)
            continue
        for item in items:
            if item["id"] in seen:
                for existing in companions:
                    if existing["id"] == item["id"]:
                        _merge_companion(existing, item)
                        break
                continue
            seen.add(item["id"])
            companions.append(item)
    for path in _apphub_registry_dirs():
        items, apphub_warnings = _read_apphub_registry_dir(path)
        warnings.extend(apphub_warnings)
        for item in items:
            if item["id"] in seen:
                for existing in companions:
                    if existing["id"] == item["id"]:
                        _merge_companion(existing, item)
                        break
                continue
            seen.add(item["id"])
            companions.append(item)
    if probe_health:
        _probe_all(companions)
    public = [_public_item(item) for item in companions]
    return {
        "schema": CATALOG_SCHEMA,
        "version": CATALOG_VERSION,
        "companions": public,
        "warnings": warnings,
        "discovery": {
            "apphub_registry_dirs": [str(path) for path in _apphub_registry_dirs()],
            "portable_registry_paths": [str(path) for path in _registry_paths()],
            "health_probe_enabled": bool(probe_health),
            "health_probe_timeout_seconds": PROBE_TIMEOUT_SECONDS,
            "health_probe_max": MAX_COMPANION_PROBES,
        },
        "policy": {
            "arbitrary_http": False,
            "registry_local_http_probe": True,
            "arbitrary_shell": False,
            "credential_values_returned": False,
            "credential_values_promptable": False,
        },
    }


def companion_base_url(companion_id: str) -> str:
    """Return the registry-resolved endpoint for one known companion.

    This intentionally performs no health probe. Callers use it only to resolve
    a configured/default endpoint; the normal provider probe still owns network
    readiness and authentication reporting.
    """
    wanted = _safe_id(companion_id, "", 80)
    if not wanted:
        return ""
    for item in companion_catalog(probe_health=False)["companions"]:
        if item.get("id") == wanted:
            return _safe_text(item.get("base_url"), "", 1000).rstrip("/")
    return ""


__all__ = ["companion_base_url", "companion_catalog"]
