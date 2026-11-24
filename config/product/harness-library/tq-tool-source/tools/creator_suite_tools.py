"""Contract-driven technical tools for the local creator-suite APIs."""
from __future__ import annotations

import base64
import binascii
import hashlib
import http.client
import json
import mimetypes
import os
import re
import urllib.parse
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from agent.agent_errors import CODE_BLOCKED, CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools.creator_suite_contracts import (
    HTTP_METHODS,
    find_route,
    normalize_routes,
    offline_routes,
    routes_from_openapi,
    search_routes,
)
from tools.media_mesh_tools import (
    _auth_headers,
    _candidate_base_urls,
    _companion_instance_catalog,
    _http_request_json,
    _is_destructive,
    _json,
    _normalize_path,
    _redact,
    _resolve_app,
    _windows_companion_transport_candidates,
    _win_path_to_current_os,
)


_OPENAPI_PATHS = {
    "omni": ("/openapi.json",),
    "tts": ("/openapi.json",),
    "mediabuddy": ("/api/v1/openapi.json",),
    "video": ("/api/openapi.json",),
}

_TRANSFER_CHUNK_BYTES = 1024 * 1024
_TRANSFER_RESPONSE_BYTES = 2 * 1024 * 1024
_FORM_FIELD_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_CONTENT_TYPE_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}/"
    r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}$"
)
_ARTIFACT_PATH_KEYS = {
    "absolute_path", "canvas_path", "local_path", "output", "path",
    "resolved_path", "saved_to",
}
_CANVAS_CAPTURE_DIR = (
    Path(__file__).resolve().parents[1] / ".codex_tmp" / "creator_suite_canvas"
)
_DATA_IMAGE_RE = re.compile(
    r"^data:(image/(?:jpeg|png|webp|gif));base64,([A-Za-z0-9+/=\r\n]+)$",
    re.IGNORECASE,
)
_DATA_IMAGE_MAX_ENCODED = 24 * 1024 * 1024
_DATA_IMAGE_SUFFIXES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _bounded_timeout(value: float, maximum: float = 900.0) -> float:
    try:
        return max(1.0, min(float(value), maximum))
    except (TypeError, ValueError):
        return 30.0


def _app_root(app: dict[str, Any]) -> Path:
    raw = str(app.get("path") or "").strip()
    if not raw:
        return Path("__missing_creator_suite_root__")
    return _win_path_to_current_os(raw).expanduser()


def _materialize_data_image(value: str) -> Path | None:
    """Turn a bounded trusted-app image data URL into a Canvas artifact."""
    match = _DATA_IMAGE_RE.fullmatch(value.strip())
    if match is None:
        return None
    mime = match.group(1).lower()
    encoded = "".join(match.group(2).split())
    if not encoded or len(encoded) > _DATA_IMAGE_MAX_ENCODED:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None
    signatures = {
        "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
        "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(raw) >= 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
        "image/gif": raw.startswith((b"GIF87a", b"GIF89a")),
    }
    if not raw or not signatures.get(mime, False):
        return None
    digest = hashlib.sha256(raw).hexdigest()[:24]
    destination = _CANVAS_CAPTURE_DIR / f"creator_image_{digest}{_DATA_IMAGE_SUFFIXES[mime]}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        temporary = destination.parent / f".{destination.name}.part-{uuid.uuid4().hex}"
        try:
            temporary.write_bytes(raw)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    return destination


def _remember_suite_artifacts(
    app: dict[str, Any], app_type: str, response: dict[str, Any],
    destination: Path | None = None,
) -> list[str]:
    """Register exact trusted-app outputs for the current Canvas session."""
    root = _app_root(app).resolve(strict=False)
    roots = [root]
    default_export_root = root
    if app_type == "video":
        default_export_root = Path(str(root) + "-data").resolve(strict=False)
        roots.append(default_export_root)
        roots.append(
            (root.parent / f"{root.name}-portable-test" / "VideoMakerEditor_Data")
            .resolve(strict=False)
        )
    values: list[str] = []
    data_images: list[Path] = []

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for child_key, child in value.items():
                walk(child, str(child_key))
        elif isinstance(value, list):
            for child in value:
                walk(child, key)
        elif isinstance(value, str):
            image_path = _materialize_data_image(value)
            if image_path is not None:
                data_images.append(image_path)
            elif key in _ARTIFACT_PATH_KEYS:
                values.append(value)

    walk(response)
    remembered: list[str] = []
    candidates: list[tuple[Path, bool]] = []
    if destination is not None:
        candidates.append((destination, True))
    candidates.extend((image_path, True) for image_path in data_images)
    for raw in values:
        text = raw.strip()
        if not text:
            continue
        if app_type == "video" and text.replace("\\", "/").startswith("/exports/"):
            candidates.append((default_export_root / text.lstrip("/"), False))
        else:
            candidates.append((_win_path_to_current_os(text).expanduser(), False))
    for candidate, explicit_destination in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved.is_file():
            continue
        if not explicit_destination and not any(
            resolved == allowed or resolved.is_relative_to(allowed)
            for allowed in roots
        ):
            continue
        normalized = str(resolved)
        if normalized in remembered:
            continue
        try:
            from tools.builtin import _remember_recent_agent_artifact_path
            _remember_recent_agent_artifact_path(normalized)
        except Exception:
            continue
        remembered.append(normalized)
        if len(remembered) >= 16:
            break
    return remembered


def _live_openapi(app: dict[str, Any], app_type: str,
                  timeout_s: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    attempts: list[dict[str, Any]] = []
    candidates = _windows_companion_transport_candidates(
        _candidate_base_urls(app, app_type), app_type
    )
    for base in candidates:
        try:
            headers, auth_source = _auth_headers(
                app, app_type, base, timeout_s=min(timeout_s, 5.0),
            )
        except ToolError as exc:
            attempts.append({"base_url": base, "error": exc.message})
            continue
        for openapi_path in _OPENAPI_PATHS.get(app_type, ()):
            try:
                response = _http_request_json(
                    base,
                    "GET",
                    openapi_path,
                    headers=headers,
                    timeout_s=timeout_s,
                )
            except ToolError as exc:
                attempts.append({
                    "base_url": base,
                    "path": openapi_path,
                    "error": exc.message,
                })
                continue
            status = int(response.get("status") or 0)
            document = response.get("data")
            routes = routes_from_openapi(
                document if isinstance(document, dict) else {},
                source=f"live:{base}{openapi_path}",
            )
            attempts.append({
                "base_url": base,
                "path": openapi_path,
                "status": status,
                "route_count": len(routes),
                "auth_source": auth_source,
            })
            if 200 <= status < 300 and routes:
                return routes, {
                    "ok": True,
                    "base_url": base,
                    "openapi_path": openapi_path,
                    "auth_source": auth_source,
                    "attempts": attempts,
                }
    return [], {"ok": False, "attempts": attempts}


def _endpoint_catalog(app_name: str, *, live: bool = True,
                      timeout_s: float = 5.0) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    app = _resolve_app(app_name)
    app_type = str(app.get("app_type") or "")
    local_routes = offline_routes(app_type, _app_root(app))
    live_routes: list[dict[str, Any]] = []
    live_info: dict[str, Any] = {"ok": False, "skipped": not live, "attempts": []}
    if live:
        live_routes, live_info = _live_openapi(
            app, app_type, _bounded_timeout(timeout_s, 30.0),
        )
    # Put live routes first so their request/response schemas win normalization.
    routes = normalize_routes([*live_routes, *local_routes])
    metadata = {
        "app": str(app.get("name") or app_name),
        "app_type": app_type,
        "route_count": len(routes),
        "live_route_count": len(live_routes),
        "offline_route_count": len(local_routes),
        "live": _redact(live_info),
        "root": str(_app_root(app)),
    }
    return app, routes, metadata


def _json_object(raw: str, label: str) -> dict[str, Any]:
    if not str(raw or "").strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(CODE_VALIDATION, f"{label} must be valid JSON", {
            "error": str(exc),
        }) from exc
    if not isinstance(value, dict):
        raise ToolError(CODE_VALIDATION, f"{label} must decode to an object")
    return value


def _is_e_drive_path(path: Path) -> bool:
    text = str(path).replace("\\", "/")
    if os.name == "nt":
        return path.drive.upper() == "E:"
    return text == "/mnt/e" or text.startswith("/mnt/e/")


def _transfer_path(raw: str, *, source: bool, overwrite: bool = False) -> Path:
    label = "upload source" if source else "save destination"
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise ToolError(CODE_VALIDATION, f"{label} path is required")
    path = _win_path_to_current_os(text).expanduser()
    try:
        if source:
            if path.is_symlink():
                raise ToolError(CODE_BLOCKED, f"{label} may not be a symlink")
            resolved = path.resolve(strict=True)
            if not resolved.is_file():
                raise ToolError(CODE_VALIDATION, f"{label} is not a file", {
                    "path": str(resolved),
                })
        else:
            resolved = path.resolve(strict=False)
            parent = resolved.parent.resolve(strict=True)
            if not parent.is_dir():
                raise ToolError(CODE_VALIDATION, "save destination parent is not a directory")
            resolved = parent / resolved.name
            if resolved.exists() and not overwrite:
                raise ToolError(CODE_BLOCKED, "save destination exists; set overwrite=true", {
                    "path": str(resolved),
                })
    except ToolError:
        raise
    except OSError as exc:
        raise ToolError(CODE_VALIDATION, f"invalid {label} path", {
            "path": text, "error": str(exc),
        }) from exc
    if not _is_e_drive_path(resolved):
        raise ToolError(CODE_BLOCKED, f"{label} must stay on the E drive", {
            "path": str(resolved),
        })
    return resolved


def _form_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _multipart_spec(form: dict[str, Any], files: dict[str, Any]) -> tuple[str, list[tuple[bytes, Path | None]], int]:
    boundary = "----TQCreatorSuite" + uuid.uuid4().hex
    chunks: list[tuple[bytes, Path | None]] = []
    total = 0
    for name, value in form.items():
        field = str(name)
        if not _FORM_FIELD_RE.fullmatch(field):
            raise ToolError(CODE_VALIDATION, "invalid multipart form field", {"field": field})
        data = _form_text(value).encode("utf-8")
        prefix = (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{field}\"\r\n\r\n"
        ).encode("ascii")
        suffix = b"\r\n"
        chunks.extend(((prefix, None), (data, None), (suffix, None)))
        total += len(prefix) + len(data) + len(suffix)
    for name, raw in files.items():
        field = str(name)
        if not _FORM_FIELD_RE.fullmatch(field):
            raise ToolError(CODE_VALIDATION, "invalid multipart file field", {"field": field})
        metadata = raw if isinstance(raw, dict) else {"path": raw}
        if not isinstance(metadata, dict):
            raise ToolError(CODE_VALIDATION, "multipart file entries must be paths or objects")
        path = _transfer_path(str(metadata.get("path") or ""), source=True)
        filename = str(metadata.get("filename") or path.name).replace('"', "_")
        filename = filename.replace("\r", "_").replace("\n", "_")
        content_type = str(metadata.get("content_type") or "").strip()
        if not content_type:
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if not _CONTENT_TYPE_RE.fullmatch(content_type):
            raise ToolError(CODE_VALIDATION, "invalid multipart content type", {
                "field": field,
            })
        prefix = (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        suffix = b"\r\n"
        chunks.extend(((prefix, None), (b"", path), (suffix, None)))
        total += len(prefix) + path.stat().st_size + len(suffix)
    closing = f"--{boundary}--\r\n".encode("ascii")
    chunks.append((closing, None))
    total += len(closing)
    return boundary, chunks, total


def _parse_transfer_response(response: http.client.HTTPResponse, *, save_to: Path | None) -> dict[str, Any]:
    status = int(response.status or 0)
    content_type = str(response.getheader("Content-Type") or "")
    if save_to is not None and 200 <= status < 300:
        part = save_to.parent / f".{save_to.name}.tq-part-{uuid.uuid4().hex}"
        digest = hashlib.sha256()
        size = 0
        try:
            with part.open("xb") as handle:
                while True:
                    chunk = response.read(_TRANSFER_CHUNK_BYTES)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
            os.replace(part, save_to)
        except BaseException:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return {
            "status": status,
            "content_type": content_type,
            "data": {
                "saved_to": str(save_to),
                "bytes": size,
                "sha256": digest.hexdigest(),
            },
            "malformed_json": False,
            "truncated": False,
        }
    raw = response.read(_TRANSFER_RESPONSE_BYTES + 1)
    truncated = len(raw) > _TRANSFER_RESPONSE_BYTES
    raw = raw[:_TRANSFER_RESPONSE_BYTES]
    text = raw.decode("utf-8", errors="replace")
    malformed_json = False
    try:
        data: Any = json.loads(text)
    except json.JSONDecodeError:
        data = text
        malformed_json = "json" in content_type.lower()
    return {
        "status": status,
        "content_type": content_type,
        "data": data,
        "malformed_json": malformed_json,
        "truncated": truncated,
    }


def _http_request_transfer(base_url: str, method: str, path: str, *,
                           headers: dict[str, str], body: Any,
                           form: dict[str, Any], files: dict[str, Any],
                           save_to: Path | None, timeout_s: float) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(base_url.rstrip("/") + path)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolError(CODE_BLOCKED, "configured creator-suite endpoint is invalid")
    connection_type = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection = connection_type(parsed.hostname, port, timeout=timeout_s)
    request_headers = {
        "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
        "User-Agent": "TQ-CreatorSuite/1",
        **headers,
    }
    chunks: list[tuple[bytes, Path | None]] = []
    payload = b""
    if files or form:
        boundary, chunks, length = _multipart_spec(form, files)
        request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        request_headers["Content-Length"] = str(length)
    elif body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
        request_headers["Content-Length"] = str(len(payload))
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    try:
        connection.putrequest(method, target)
        for name, value in request_headers.items():
            connection.putheader(str(name), str(value))
        connection.endheaders()
        if chunks:
            for data, file_path in chunks:
                if file_path is None:
                    if data:
                        connection.send(data)
                    continue
                with file_path.open("rb") as handle:
                    while True:
                        block = handle.read(_TRANSFER_CHUNK_BYTES)
                        if not block:
                            break
                        connection.send(block)
        elif payload:
            connection.send(payload)
        response = connection.getresponse()
        return _parse_transfer_response(response, save_to=save_to)
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        raise ToolError(CODE_UPSTREAM, "creator-suite transfer failed", {
            "path": path, "error": str(exc),
        }, retryable=True) from exc
    finally:
        connection.close()


@register_tool(
    "creator_suite_endpoints",
    "List, search, inspect, or summarize the exact current API contract for "
    "Omni Studio, TTS Server, Media Buddy, or Video Maker Editor. Uses live "
    "OpenAPI when available and authoritative local contracts while stopped.",
    category="apps",
)
def creator_suite_endpoints(
    app_name: str,
    action: str = "search",
    query: str = "",
    method: str = "",
    path: str = "",
    live: bool = True,
    limit: int = 100,
    timeout_s: float = 5.0,
) -> str:
    """Discover endpoint contracts without advertising them all to the LLM."""
    _app, routes, metadata = _endpoint_catalog(
        app_name, live=bool(live), timeout_s=timeout_s,
    )
    selected_action = str(action or "search").strip().lower()
    if selected_action in {"list", "search"}:
        rows = search_routes(
            routes,
            query=query if selected_action == "search" else "",
            method=method,
            limit=limit,
        )
        return _json({
            "ok": True,
            "action": selected_action,
            **metadata,
            "returned": len(rows),
            "routes": rows,
        })
    if selected_action == "inspect":
        normalized_path = _normalize_path(path)
        path_only = urllib.parse.urlsplit(normalized_path).path
        matches = []
        for row in routes:
            if method and str(row.get("method") or "").upper() != str(method).upper():
                continue
            candidate = find_route([row], row.get("method", ""), path_only)
            if candidate:
                matches.append(candidate)
        if not matches:
            raise ToolError(
                CODE_VALIDATION,
                "endpoint is not present in the app contract",
                {"app_type": metadata["app_type"], "method": method, "path": path_only},
            )
        return _json({
            "ok": True,
            "action": selected_action,
            **metadata,
            "matches": matches[:20],
        })
    if selected_action == "coverage":
        method_counts = Counter(str(row.get("method") or "") for row in routes)
        domain_counts = Counter(str(row.get("domain") or "unclassified") for row in routes)
        source_counts = Counter(str(row.get("source") or "unknown") for row in routes)
        return _json({
            "ok": True,
            "action": selected_action,
            **metadata,
            "methods": dict(sorted(method_counts.items())),
            "domains": dict(sorted(domain_counts.items())),
            "sources": dict(sorted(source_counts.items())),
        })
    raise ToolError(
        CODE_VALIDATION,
        "unsupported endpoint-catalog action",
        {"action": action, "allowed": ["list", "search", "inspect", "coverage"]},
    )


@register_tool(
    "creator_suite_request",
    "Call one exact endpoint declared by a creator-suite app contract using "
    "JSON, multipart form/files, or a streamed E-drive download. The configured "
    "endpoint and authentication are resolved internally; local writes, "
    "mutations, overwrites, and destructive operations remain explicitly gated.",
    category="apps",
    parallel_safe=False,
)
def creator_suite_request(
    app_name: str,
    method: str,
    path: str,
    body_json: str = "",
    form_json: str = "",
    files_json: str = "",
    save_to: str = "",
    overwrite: bool = False,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    require_live_contract: bool = False,
    instance_id: str = "",
    timeout_s: float = 30.0,
) -> str:
    """Execute one contract route with host, transport, and policy gates."""
    request_method = str(method or "GET").strip().upper()
    if request_method not in HTTP_METHODS:
        raise ToolError(CODE_VALIDATION, "unsupported HTTP method", {"method": method})
    normalized_path = _normalize_path(path)
    path_only = urllib.parse.urlsplit(normalized_path).path
    # The repository contract is the authorization boundary for ordinary
    # calls.  Re-discovering live OpenAPI before every request makes a cheap
    # status call fan out across every stale endpoint candidate before the
    # actual request even begins.  Opt into that network work only when the
    # caller explicitly requires a live-published route.
    app, routes, metadata = _endpoint_catalog(
        app_name,
        live=bool(require_live_contract),
        timeout_s=min(_bounded_timeout(timeout_s), 10.0),
    )
    selector = str(instance_id or "").strip()
    contract = find_route(routes, request_method, path_only)
    if contract is None:
        raise ToolError(
            CODE_BLOCKED,
            "request is not declared by the app endpoint contract",
            {"app_type": metadata["app_type"], "method": request_method, "path": path_only},
        )
    if require_live_contract and not str(contract.get("source") or "").startswith("live:"):
        raise ToolError(
            CODE_BLOCKED,
            "endpoint was not confirmed by the running app's OpenAPI contract",
            {"method": request_method, "path": path_only, "source": contract.get("source")},
        )
    if (request_method != "GET" or str(save_to or "").strip()) and not allow_mutation:
        raise ToolError(
            CODE_BLOCKED,
            "mutating creator-suite calls require allow_mutation=true",
            {"method": request_method, "path": path_only},
        )
    if _is_destructive(request_method, normalized_path) and not allow_destructive:
        raise ToolError(
            CODE_BLOCKED,
            "destructive creator-suite calls require allow_destructive=true",
            {"method": request_method, "path": path_only},
        )

    body: Any = None
    if str(body_json or "").strip():
        try:
            body = json.loads(body_json)
        except json.JSONDecodeError as exc:
            raise ToolError(
                CODE_VALIDATION, "body_json must be valid JSON", {"error": str(exc)},
            ) from exc
        if not isinstance(body, (dict, list)):
            raise ToolError(CODE_VALIDATION, "body_json must decode to an object or array")
    form = _json_object(form_json, "form_json")
    files = _json_object(files_json, "files_json")
    if body is not None and (form or files):
        raise ToolError(CODE_VALIDATION, "body_json cannot be combined with multipart form/files")
    if files and request_method == "GET":
        raise ToolError(CODE_VALIDATION, "multipart file upload cannot use GET")
    destination = None
    if str(save_to or "").strip():
        destination = _transfer_path(save_to, source=False, overwrite=bool(overwrite))

    attempts: list[dict[str, Any]] = []
    bounded_timeout = _bounded_timeout(timeout_s)
    raw_candidates = (
        _candidate_base_urls(app, metadata["app_type"], selector)
        if selector else _candidate_base_urls(app, metadata["app_type"])
    )
    candidates = _windows_companion_transport_candidates(
        raw_candidates, metadata["app_type"]
    )
    if selector and not candidates:
        available = [
            item.get("instance_id")
            for item in _companion_instance_catalog(app, metadata["app_type"])
        ]
        raise ToolError(
            CODE_VALIDATION,
            "requested app instance is not discoverable",
            {"instance_id": selector, "available": available},
        )
    for base in candidates:
        try:
            headers, auth_source = _auth_headers(
                app, metadata["app_type"], base, timeout_s=min(bounded_timeout, 5.0),
            )
            if form or files or destination is not None:
                response = _http_request_transfer(
                    base,
                    request_method,
                    normalized_path,
                    headers=headers,
                    body=body,
                    form=form,
                    files=files,
                    save_to=destination,
                    timeout_s=bounded_timeout,
                )
            else:
                response = _http_request_json(
                    base,
                    request_method,
                    normalized_path,
                    headers=headers,
                    body=body,
                    timeout_s=bounded_timeout,
                )
        except ToolError as exc:
            attempts.append({"base_url": base, "error": exc.message})
            continue
        status = int(response.get("status") or 0)
        attempts.append({"base_url": base, "status": status})
        canvas_paths = _remember_suite_artifacts(
            app, metadata["app_type"], response, destination,
        ) if 200 <= status < 300 else []
        payload = {
            "ok": 200 <= status < 300,
            "app": metadata["app"],
            "app_type": metadata["app_type"],
            "instance_id": selector or "auto",
            "base_url": base,
            "method": request_method,
            "path": normalized_path,
            "contract": {key: value for key, value in contract.items() if key != "schema"},
            "auth": {"available": bool(headers), "source": auth_source},
            "attempts": attempts,
            "response": _redact(response),
        }
        if canvas_paths:
            payload["canvas_paths"] = canvas_paths
        return _json(payload)
    raise ToolError(
        CODE_UPSTREAM,
        "creator-suite request failed on every configured endpoint",
        {"app_type": metadata["app_type"], "method": request_method,
         "path": normalized_path, "attempts": attempts},
        retryable=True,
    )


__all__ = [
    "creator_suite_endpoints",
    "creator_suite_request",
]
