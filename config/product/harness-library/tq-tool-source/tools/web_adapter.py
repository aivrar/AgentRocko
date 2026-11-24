"""Quarantined, HAR-derived website adapters with browser fallback.

The browser stack can record real traffic, but captured traffic is evidence,
not trusted code.  This module converts a redacted HAR into a bounded adapter
manifest that starts in ``candidate`` state.  Candidate adapters can be listed,
inspected, and previewed, but cannot execute.  An operator/reviewer must assign
quality >= the admission floor and activate the manifest first.

Execution deliberately supports more than one transport:

* ``http``: bounded, SSRF-safe direct GET/HEAD for public endpoints;
* ``browser``: Browser V2/V1 session path for JS, cookies, or DOM workflows;
* ``auto``: direct HTTP when eligible, otherwise browser fallback.

No captured cookie, authorization header, request body, or response body is
stored in a manifest.  Page content is never interpreted as Python/JavaScript.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from agent.agent_tools import register_tool
from shared.system import SECRET_FILE_MODE, atomic_write_json


log = logging.getLogger("bridge.tools.web_adapter")

MANAGED_WEB_ADAPTER_VERSION = 1
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_STATUSES = frozenset({"candidate", "active", "rejected", "archived"})
_STATIC_SUFFIXES = frozenset({
    ".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf",
    ".mp3", ".mp4", ".webm", ".avi",
})
_SECRET_HEADER_NAMES = frozenset({
    "authorization", "cookie", "set-cookie", "proxy-authorization",
    "x-api-key", "x-api-token", "x-auth-token", "api-key",
    "x-amz-security-token", "x-csrf-token", "x-xsrf-token",
})
_SECRET_FIELD_TOKENS = frozenset({
    "auth", "authorization", "cookie", "password", "passwd", "passcode",
    "secret", "token", "api_key", "apikey", "csrf", "xsrf", "otp",
    "totp", "session", "sessionid", "credential", "signature",
    "private_key", "secret_key", "access_key", "client_key", "code",
})
_LOCK = threading.RLock()


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _coerce_bool(value: Any) -> bool:
    """Parse tool-call booleans without treating the string ``false`` as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"", "0", "false", "no", "off", "none", "null"}:
            return False
    return False


def _adapter_dir() -> Path:
    return Path(os.environ.get(
        "TQ_WEB_ADAPTER_DIR", "/var/lib/tq-bridge/web_adapters"))


def _har_dir() -> Path:
    return Path(os.environ.get(
        "TQ_G8_HAR_DIR", "/var/lib/tq-bridge/browser_har"))


def _codegen_dir() -> Path:
    return Path(os.environ.get(
        "TQ_G12_CODEGEN_DIR", "/var/lib/tq-bridge/browser_codegen"))


def _ensure_adapter_dir() -> Path:
    root = _adapter_dir()
    root.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            root.chmod(0o700)
        except OSError:
            pass
    return root


def _adapter_path(name: str) -> Path:
    return _ensure_adapter_dir() / f"{name}.json"


def _valid_name(name: str) -> bool:
    return bool(_NAME_RE.fullmatch(str(name or "")))


def _managed_file(path: str, root: Path, suffix: str) -> Path:
    if not path:
        raise ValueError("path is required")
    candidate = Path(path).resolve(strict=True)
    managed_root = root.resolve(strict=True)
    try:
        candidate.relative_to(managed_root)
    except ValueError as exc:
        raise ValueError(f"path is outside managed root {managed_root}") from exc
    if not candidate.is_file() or candidate.suffix.lower() != suffix:
        raise ValueError(f"expected an existing {suffix} file")
    return candidate


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_origin(value: str) -> str:
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("origin must be an absolute http(s) origin")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("origin must not contain embedded credentials")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("origin contains an invalid port") from exc
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), "", "", ""))


def _entry_origin(entry: dict) -> str:
    url = str((entry.get("request") or {}).get("url") or "")
    try:
        return _normalize_origin(url)
    except ValueError:
        return ""


def _looks_secret_name(name: Any) -> bool:
    value = str(name or "").strip().lower().replace("-", "_")
    return any(token.replace("-", "_") in value
               for token in _SECRET_FIELD_TOKENS)


def _load_har(path: Path) -> list[dict]:
    max_bytes = _env_int(
        "TQ_WEB_ADAPTER_MAX_HAR_BYTES", 50 * 1024 * 1024,
        1024, 250 * 1024 * 1024)
    if path.stat().st_size > max_bytes:
        raise ValueError(f"HAR exceeds {max_bytes} byte derivation cap")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid HAR JSON: {exc}") from exc
    entries = ((payload.get("log") or {}).get("entries")
               if isinstance(payload, dict) else None)
    if not isinstance(entries, list):
        raise ValueError("HAR log.entries must be a list")
    cap = _env_int("TQ_WEB_ADAPTER_MAX_HAR_ENTRIES", 2000, 1, 10000)
    return [entry for entry in entries[:cap] if isinstance(entry, dict)]


def _classify_entry(entry: dict) -> str:
    request = entry.get("request") or {}
    response = entry.get("response") or {}
    url = str(request.get("url") or "")
    path = urlsplit(url).path.lower()
    mime = str((response.get("content") or {}).get("mimeType") or "").lower()
    if any(mime.startswith(prefix) for prefix in (
            "image/", "font/", "audio/", "video/")):
        return "static"
    if mime.startswith(("text/css", "application/javascript", "text/javascript")):
        return "static"
    if any(path.endswith(suffix) for suffix in _STATIC_SUFFIXES):
        return "static"
    if ("json" in mime or "/api/" in path or path.endswith("/graphql")
            or path.endswith(".json")):
        return "api"
    if "html" in mime or not mime:
        return "document"
    return "resource"


def _query_rows(request: dict) -> list[dict]:
    rows = request.get("queryString")
    if not isinstance(rows, list) or not rows:
        try:
            rows = [
                {"name": name, "value": value}
                for name, value in parse_qsl(
                    urlsplit(str(request.get("url") or "")).query,
                    keep_blank_values=True,
                )
            ]
        except Exception:
            rows = []
    output = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        value = str(row.get("value") or "")
        secret = _looks_secret_name(name) or value == "<redacted>"
        output.append({
            "name": name,
            "default": None if secret else value,
            "required": bool(secret),
            "secret": bool(secret),
        })
    return output


def _header_names(request: dict) -> list[str]:
    rows = request.get("headers")
    if not isinstance(rows, list):
        return []
    names = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip().lower()
        if name and name not in names:
            names.append(name)
    return names


def _operation_base_id(method: str, path: str) -> str:
    raw = f"{method.lower()}_{path.strip('/')}"
    value = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    return (value or method.lower())[:48]


def _derive_operations(entries: list[dict], origin: str) -> list[dict]:
    operations = []
    signatures = set()
    id_counts: Counter[str] = Counter()
    for entry in entries:
        if _entry_origin(entry) != origin:
            continue
        kind = _classify_entry(entry)
        if kind in {"static", "resource"}:
            continue
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        method = str(request.get("method") or "GET").upper()
        parsed = urlsplit(str(request.get("url") or ""))
        path = parsed.path or "/"
        query = _query_rows(request)
        signature = (method, path, tuple(row["name"] for row in query))
        if signature in signatures:
            continue
        signatures.add(signature)
        header_names = _header_names(request)
        cookies = request.get("cookies")
        auth_required = bool(isinstance(cookies, list) and cookies) or any(
            name in _SECRET_HEADER_NAMES for name in header_names)
        base_id = _operation_base_id(method, path)
        id_counts[base_id] += 1
        operation_id = (base_id if id_counts[base_id] == 1
                        else f"{base_id}_{id_counts[base_id]}")
        mime = str((response.get("content") or {}).get("mimeType") or "")
        direct_safe = method in {"GET", "HEAD"} and not auth_required
        operations.append({
            "id": operation_id,
            "kind": kind,
            "method": method,
            "path": path,
            "query": query,
            "response_mime": mime,
            "observed_status": int(response.get("status") or 0),
            "auth_required": auth_required,
            "direct_safe": direct_safe,
            "captured_header_names": header_names,
            "strategies": (
                ["http", "browser"] if direct_safe else ["browser"]
            ),
        })
    return operations


def derive_adapter(*, name: str, har_path: str, description: str = "",
                   origin: str = "", codegen_path: str = "",
                   replace: bool = False) -> dict:
    name = str(name or "").strip().lower()
    if not _valid_name(name):
        return {"ok": False, "error": (
            "name must match ^[a-z][a-z0-9_]{1,48}$")}
    try:
        har_file = _managed_file(har_path, _har_dir(), ".har")
        entries = _load_har(har_file)
        origins = [_entry_origin(entry) for entry in entries]
        origins = [item for item in origins if item]
        selected_origin = _normalize_origin(origin) if origin else (
            origins[0] if origins else "")
        if not selected_origin:
            raise ValueError("HAR contains no absolute http(s) request")
        operations = _derive_operations(entries, selected_origin)
        if not operations:
            raise ValueError(
                "no same-origin document/API operations remained after filtering")
        codegen = None
        if codegen_path:
            codegen_file = _managed_file(codegen_path, _codegen_dir(), ".py")
            codegen = {
                "path": str(codegen_file),
                "sha256": _sha256_file(codegen_file),
            }
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    target = _adapter_path(name)
    with _LOCK:
        if target.exists() and not replace:
            return {"ok": False, "error": (
                f"adapter {name!r} already exists; pass replace=true to re-derive")}
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        manifest = {
            "schema_version": MANAGED_WEB_ADAPTER_VERSION,
            "name": name,
            "description": str(description or "")[:1000],
            "status": "candidate",
            "quality_score": None,
            "origin": selected_origin,
            "created_at": now,
            "reviewed_at": None,
            "source": {
                "kind": "redacted_har",
                "har_path": str(har_file),
                "har_sha256": _sha256_file(har_file),
                "entry_count": len(entries),
                "same_origin_entry_count": sum(
                    1 for item in origins if item == selected_origin),
                "codegen": codegen,
            },
            "operations": operations,
            "safety": {
                "captured_bodies_stored": False,
                "captured_header_values_stored": False,
                "captured_cookies_stored": False,
                "exact_origin_only": True,
                "direct_methods": ["GET", "HEAD"],
                "browser_fallback": "browser_browse/session",
            },
        }
        atomic_write_json(
            str(target), manifest, indent=2, sort_keys=True,
            mode=SECRET_FILE_MODE)
    direct_count = sum(1 for op in operations if op["direct_safe"])
    return {
        "ok": True,
        "name": name,
        "status": "candidate",
        "path": str(target),
        "origin": selected_origin,
        "operations": len(operations),
        "direct_http_operations": direct_count,
        "browser_fallback_operations": len(operations),
        "execution_blocked_until_review": True,
    }


def _load_adapter(name: str) -> dict:
    if not _valid_name(name):
        raise ValueError("invalid adapter name")
    path = _adapter_path(name)
    if not path.is_file():
        raise ValueError(f"adapter {name!r} not found")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid adapter manifest: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("name") != name:
        raise ValueError("adapter manifest identity mismatch")
    return payload


def list_adapters() -> list[dict]:
    root = _ensure_adapter_dir()
    output = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or not _valid_name(payload.get("name")):
                continue
            operations = list(payload.get("operations") or [])
            output.append({
                "name": payload["name"],
                "description": payload.get("description", ""),
                "status": payload.get("status", "candidate"),
                "quality_score": payload.get("quality_score"),
                "origin": payload.get("origin", ""),
                "operations": len(operations),
                "direct_http_operations": sum(
                    1 for op in operations
                    if isinstance(op, dict) and op.get("direct_safe")),
                "created_at": payload.get("created_at"),
                "reviewed_at": payload.get("reviewed_at"),
            })
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            continue
    return output


def set_adapter_status(name: str, status: str, *,
                       quality_score: Optional[float] = None,
                       min_quality: Optional[float] = None) -> dict:
    """Operator/reviewer lifecycle primitive (not registered as an agent tool)."""
    requested = str(status or "").strip().lower()
    if requested not in _STATUSES:
        return {"ok": False, "error": f"status must be one of {sorted(_STATUSES)}"}
    try:
        floor = (_env_float("TQ_WEB_ADAPTER_MIN_QUALITY", 0.8, 0.0, 1.0)
                 if min_quality is None
                 else max(0.0, min(1.0, float(min_quality))))
    except (TypeError, ValueError):
        return {"ok": False, "error": "min_quality must be in [0,1]"}
    quality_override = None
    if quality_score is not None:
        try:
            quality_override = float(quality_score)
        except (TypeError, ValueError):
            return {"ok": False, "error": "quality_score must be in [0,1]"}
        if not 0.0 <= quality_override <= 1.0:
            return {"ok": False, "error": "quality_score must be in [0,1]"}
    try:
        with _LOCK:
            manifest = _load_adapter(name)
            if quality_score is None:
                quality = manifest.get("quality_score")
            else:
                quality = quality_override
            if quality is not None:
                try:
                    quality = float(quality)
                except (TypeError, ValueError):
                    return {"ok": False, "error": (
                        "stored quality_score is invalid; supply a value in [0,1]")}
                if not 0.0 <= quality <= 1.0:
                    return {"ok": False, "error": (
                        "quality_score must be in [0,1]")}
            if requested == "active" and (quality is None or quality < floor):
                return {"ok": False, "error": (
                    f"active adapters require quality_score >= {floor:.2f}")}
            manifest["status"] = requested
            manifest["quality_score"] = quality
            manifest["reviewed_at"] = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            atomic_write_json(
                str(_adapter_path(name)), manifest, indent=2, sort_keys=True,
                mode=SECRET_FILE_MODE)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "name": name, "status": requested,
            "quality_score": quality}


def _operation(manifest: dict, operation_id: str) -> dict:
    for row in manifest.get("operations") or []:
        if isinstance(row, dict) and row.get("id") == operation_id:
            return row
    raise ValueError(f"operation {operation_id!r} not found")


def _coerce_inputs(inputs: Dict[str, Any] | str | None) -> dict:
    if inputs in (None, ""):
        return {}
    if isinstance(inputs, str):
        try:
            inputs = json.loads(inputs)
        except json.JSONDecodeError as exc:
            raise ValueError(f"inputs must be a JSON object: {exc}") from exc
    if not isinstance(inputs, dict):
        raise ValueError("inputs must be an object")
    return dict(inputs)


def _build_url(manifest: dict, operation: dict, inputs: dict) -> tuple[str, str]:
    allowed = {str(row.get("name")) for row in operation.get("query") or []}
    unknown = sorted(set(inputs) - allowed)
    if unknown:
        raise ValueError(f"unknown input(s): {unknown}; allowed: {sorted(allowed)}")
    pairs = []
    display_pairs = []
    for row in operation.get("query") or []:
        name = str(row.get("name") or "")
        value = inputs.get(name, row.get("default"))
        if value is None:
            if row.get("required"):
                raise ValueError(f"missing required input {name!r}")
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            if not isinstance(item, (str, int, float, bool)):
                raise ValueError(f"input {name!r} must be scalar or a scalar list")
            text = str(item)
            pairs.append((name, text))
            display_pairs.append((name, "<redacted>" if row.get("secret") else text))
    origin = _normalize_origin(manifest.get("origin", ""))
    path = str(operation.get("path") or "/")
    url = origin + path + (("?" + urlencode(pairs, doseq=True)) if pairs else "")
    display_url = origin + path + (
        ("?" + urlencode(display_pairs, doseq=True)) if display_pairs else "")
    return url, display_url


def preview_adapter(name: str, operation_id: str,
                    inputs: Dict[str, Any] | str | None = None,
                    mode: str = "auto") -> dict:
    try:
        manifest = _load_adapter(name)
        operation = _operation(manifest, operation_id)
        resolved_inputs = _coerce_inputs(inputs)
        _url, display_url = _build_url(manifest, operation, resolved_inputs)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    requested_mode = str(mode or "auto").strip().lower()
    if requested_mode not in {"auto", "http", "browser"}:
        return {"ok": False, "error": "mode must be auto, http, or browser"}
    if requested_mode == "auto":
        strategy = "http" if operation.get("direct_safe") else "browser"
    else:
        strategy = requested_mode
    floor = _env_float("TQ_WEB_ADAPTER_MIN_QUALITY", 0.8, 0.0, 1.0)
    try:
        quality = float(manifest.get("quality_score"))
    except (TypeError, ValueError):
        quality = -1.0
    return {
        "ok": True,
        "name": name,
        "status": manifest.get("status", "candidate"),
        "operation": operation_id,
        "method": operation.get("method"),
        "url": display_url,
        "strategy": strategy,
        "auth_required": bool(operation.get("auth_required")),
        "direct_safe": bool(operation.get("direct_safe")),
        "execution_allowed": (
            manifest.get("status") == "active" and quality >= floor),
    }


def _http_request(url: str, operation: dict, max_chars: int) -> dict:
    from shared.url_safety import ssrf_safe_urlopen_following

    method = str(operation.get("method") or "GET").upper()
    mime = str(operation.get("response_mime") or "")
    accept = "application/json,text/plain,text/html,*/*;q=0.5"
    with ssrf_safe_urlopen_following(
            url, headers={"Accept": accept}, method=method, timeout=30) as response:
        byte_cap = min(max_chars * 8, _env_int(
            "TQ_WEB_ADAPTER_MAX_RESPONSE_BYTES", 2 * 1024 * 1024,
            1024, 32 * 1024 * 1024))
        raw = response.read(byte_cap + 1)
        truncated = len(raw) > byte_cap
        raw = raw[:byte_cap]
        content_type = str(response.headers.get("Content-Type", mime))
        text = raw.decode("utf-8", errors="replace")
        data: Any = text[:max_chars]
        if "json" in content_type.lower():
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                pass
        return {
            "ok": True,
            "strategy": "http",
            "status": int(getattr(response, "status", 200) or 200),
            "content_type": content_type,
            "data": data,
            "truncated": truncated or len(text) > max_chars,
        }


def run_adapter(name: str, operation_id: str,
                inputs: Dict[str, Any] | str | None = None,
                mode: str = "auto", session_id: str = "",
                max_chars: int = 20000) -> dict:
    try:
        manifest = _load_adapter(name)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    floor = _env_float("TQ_WEB_ADAPTER_MIN_QUALITY", 0.8, 0.0, 1.0)
    try:
        quality = float(manifest.get("quality_score"))
    except (TypeError, ValueError):
        quality = -1.0
    if manifest.get("status") != "active" or quality < floor:
        return {"ok": False, "error": (
            f"execution blocked: adapter {name!r} is quarantined as "
            f"{manifest.get('status', 'candidate')!r}; operator review with "
            f"quality >= {floor:.2f} is required")}
    try:
        operation = _operation(manifest, operation_id)
        resolved_inputs = _coerce_inputs(inputs)
        url, display_url = _build_url(manifest, operation, resolved_inputs)
        max_chars = max(100, min(100000, int(max_chars)))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    requested_mode = str(mode or "auto").strip().lower()
    if requested_mode not in {"auto", "http", "browser"}:
        return {"ok": False, "error": "mode must be auto, http, or browser"}
    method = str(operation.get("method") or "GET").upper()
    if requested_mode == "http" and not operation.get("direct_safe"):
        return {"ok": False, "error": (
            "direct HTTP is not approved for this operation; use an existing "
            "browser session or re-review the adapter")}
    strategy = requested_mode
    if strategy == "auto":
        strategy = "http" if operation.get("direct_safe") else "browser"
    if strategy == "http":
        try:
            result = _http_request(url, operation, max_chars)
            result.update({"name": name, "operation": operation_id,
                           "url": display_url})
            return result
        except (OSError, ValueError, urllib.error.URLError,
                urllib.error.HTTPError) as exc:
            if requested_mode == "http":
                return {"ok": False, "strategy": "http", "url": display_url,
                        "error": f"direct request failed: {exc}"}
            strategy = "browser"
            direct_error = f"{type(exc).__name__}: {exc}"
    else:
        direct_error = ""
    if strategy == "browser":
        if method not in {"GET", "HEAD"}:
            return {"ok": False, "strategy": "browser", "url": display_url,
                    "error": "captured non-idempotent requests are not replayed automatically"}
        if operation.get("auth_required") and not session_id:
            return {"ok": False, "strategy": "browser", "url": display_url,
                    "error": "this operation requires an existing authenticated browser session"}
        try:
            from tools.browser_tools import browser_browse
            raw = browser_browse(
                url=url, session_id=session_id, max_text_chars=max_chars,
                max_links=100)
            if raw.startswith("ERROR"):
                raise RuntimeError(raw)
            payload = json.loads(raw)
            result = {
                "ok": True,
                "strategy": "browser",
                "name": name,
                "operation": operation_id,
                "url": display_url,
                "browser": payload,
            }
            if direct_error:
                result["direct_error"] = direct_error[:500]
            return result
        except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "strategy": "browser", "url": display_url,
                    "error": f"browser fallback failed: {exc}"}
    return {"ok": False, "error": "no eligible adapter strategy"}


@register_tool(
    "web_adapter_derive",
    "Derive a generic, review-only website adapter from a redacted HAR created "
    "by browser_har_export. Extracts same-origin document/API operations, "
    "variable query inputs, auth requirements, and HTTP/browser strategies. "
    "The adapter is quarantined as candidate and cannot execute until an "
    "operator reviews and activates it. Page traffic is parsed as data, never "
    "as code. Optional codegen_path must be a managed Playwright Python export.",
    category="web_workflow",
    parallel_safe=False,
)
def web_adapter_derive(name: str, har_path: str, description: str = "",
                       origin: str = "", codegen_path: str = "",
                       replace: bool = False) -> str:
    return json.dumps(derive_adapter(
        name=name, har_path=har_path, description=description,
        origin=origin, codegen_path=codegen_path,
        replace=_coerce_bool(replace)))


@register_tool(
    "web_adapter_list",
    "List HAR-derived website adapters and their quarantine/review status, "
    "origin, operation count, and available direct-HTTP operation count.",
    category="web_workflow",
)
def web_adapter_list() -> str:
    rows = list_adapters()
    return json.dumps({"ok": True, "count": len(rows), "adapters": rows})


@register_tool(
    "web_adapter_get",
    "Inspect one HAR-derived website adapter manifest. Returns structural "
    "operations and safety metadata; captured secret values/bodies are absent.",
    category="web_workflow",
)
def web_adapter_get(name: str) -> str:
    try:
        return json.dumps({"ok": True, "adapter": _load_adapter(name)})
    except (OSError, ValueError) as exc:
        return json.dumps({"ok": False, "error": str(exc)})


@register_tool(
    "web_adapter_preview",
    "Resolve a website adapter operation and inputs without sending a request. "
    "Works for quarantined candidates so reviewers can inspect the exact "
    "redacted URL, selected HTTP/browser strategy, and auth requirement.",
    category="web_workflow",
)
def web_adapter_preview(name: str, operation_id: str,
                        inputs: Dict[str, Any] | str = "",
                        mode: str = "auto") -> str:
    return json.dumps(preview_adapter(name, operation_id, inputs, mode))


@register_tool(
    "web_adapter_run",
    "Run one ACTIVE, quality-approved website adapter operation. mode=auto "
    "prefers bounded SSRF-safe direct HTTP for public GET/HEAD operations and "
    "uses browser browsing/session fallback for JS or authenticated flows. "
    "Candidate/rejected adapters and non-idempotent captured requests are "
    "blocked. Pass session_id for an authenticated browser workflow.",
    category="web_workflow",
    parallel_safe=False,
)
def web_adapter_run(name: str, operation_id: str,
                    inputs: Dict[str, Any] | str = "", mode: str = "auto",
                    session_id: str = "", max_chars: int = 20000) -> str:
    return json.dumps(run_adapter(
        name, operation_id, inputs, mode, session_id, max_chars))
