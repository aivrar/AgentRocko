"""Endpoint-contract discovery for the local creator suite.

The creative profiles should not carry hundreds of raw routes in their prompt.
This module builds a normalized catalog from each app's live OpenAPI document
when available and from its authoritative local source contract when stopped.
It performs no registration and no mutation, so tests and tools can share it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable


HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})

_PY_ROUTE_RE = re.compile(
    r"@(?:app|router)\.(get|post|put|patch|delete)\(\s*"
    r"(?:r|f|u|rf|fr)?[\"']([^\"']+)[\"']",
    re.IGNORECASE | re.MULTILINE,
)
_PY_API_ROUTE_RE = re.compile(
    r"@(?:app|router)\.api_route\(\s*"
    r"(?:r|f|u|rf|fr)?[\"']([^\"']+)[\"']"
    r"(?P<body>.{0,2000}?)\)\s*(?:async\s+)?def\s+",
    re.IGNORECASE | re.DOTALL,
)
_PY_API_ROUTE_METHOD_RE = re.compile(
    r"\bmethods\s*=\s*\[([^\]]*)\]", re.IGNORECASE | re.DOTALL,
)
_PY_QUOTED_METHOD_RE = re.compile(r"[\"'](GET|POST|PUT|PATCH|DELETE)[\"']", re.I)
_RUST_ROUTE_START_RE = re.compile(
    r"\.route\(\s*\"([^\"]+)\"\s*,",
    re.MULTILINE,
)
_RUST_METHOD_RE = re.compile(r"\b(get|post|put|patch|delete)\s*\(", re.I)
_TEMPLATE_FIELD_RE = re.compile(r"\{([^{}]+)\}")


def _route(method: str, path: str, *, source: str,
           operation_id: str = "", schema: dict[str, Any] | None = None,
           domain: str = "") -> dict[str, Any]:
    return {
        "method": str(method or "").upper(),
        "path": str(path or "").strip(),
        "source": str(source or ""),
        "operation_id": str(operation_id or ""),
        "domain": str(domain or ""),
        "schema": dict(schema or {}),
    }


def normalize_routes(routes: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return deterministic, de-duplicated HTTP route rows."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in routes or ():
        if not isinstance(raw, dict):
            continue
        method = str(raw.get("method") or "").upper()
        path = str(raw.get("path") or "").strip()
        if method not in HTTP_METHODS or not path.startswith("/"):
            continue
        key = (method, path)
        current = merged.get(key)
        row = _route(
            method,
            path,
            source=str(raw.get("source") or ""),
            operation_id=str(raw.get("operation_id") or raw.get("controller") or ""),
            schema=raw.get("schema") if isinstance(raw.get("schema"), dict) else {},
            domain=str(raw.get("domain") or ""),
        )
        if current is None:
            merged[key] = row
            continue
        # A live OpenAPI row is richer than an offline source scan. Preserve
        # its schema while retaining useful domain/controller metadata.
        if row["schema"] and not current.get("schema"):
            current["schema"] = row["schema"]
            current["source"] = row["source"]
        for field in ("operation_id", "domain"):
            if row.get(field) and not current.get(field):
                current[field] = row[field]
    return [merged[key] for key in sorted(merged, key=lambda item: (item[1], item[0]))]


def routes_from_openapi(document: dict[str, Any], *, source: str) -> list[dict[str, Any]]:
    """Normalize the paths section of an OpenAPI document."""
    paths = document.get("paths") if isinstance(document, dict) else None
    if not isinstance(paths, dict):
        return []
    rows: list[dict[str, Any]] = []
    for path, operations in paths.items():
        if not isinstance(operations, dict):
            continue
        for method, schema in operations.items():
            upper = str(method or "").upper()
            if upper not in HTTP_METHODS or not isinstance(schema, dict):
                continue
            tags = schema.get("tags") if isinstance(schema.get("tags"), list) else []
            rows.append(_route(
                upper,
                str(path),
                source=source,
                operation_id=str(schema.get("operationId") or ""),
                schema=schema,
                domain=str(tags[0]) if tags else "",
            ))
    return normalize_routes(rows)


def routes_from_python(paths: Iterable[Path], *, source: str) -> list[dict[str, Any]]:
    """Extract FastAPI decorator routes from authoritative Python source."""
    rows: list[dict[str, Any]] = []
    for path in paths:
        try:
            text = path.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        relative_source = f"{source}:{path.name}"
        for match in _PY_ROUTE_RE.finditer(text):
            rows.append(_route(
                match.group(1), match.group(2), source=relative_source,
            ))
        for match in _PY_API_ROUTE_RE.finditer(text):
            method_list = _PY_API_ROUTE_METHOD_RE.search(match.group("body"))
            if method_list is None:
                continue
            methods = {
                item.group(1).upper()
                for item in _PY_QUOTED_METHOD_RE.finditer(method_list.group(1))
            }
            for method in sorted(methods & HTTP_METHODS):
                rows.append(_route(method, match.group(1), source=relative_source))
    return normalize_routes(rows)


def routes_from_mediabuddy_rust(path: Path) -> list[dict[str, Any]]:
    """Extract Axum route/method chains from Media Buddy's API source."""
    try:
        text = path.read_text("utf-8", errors="ignore")
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for match in _RUST_ROUTE_START_RE.finditer(text):
        open_index = text.find("(", match.start(), match.end())
        block = _rust_parenthesized_call(text, open_index)
        methods = {item.group(1).upper() for item in _RUST_METHOD_RE.finditer(block)}
        for method in sorted(methods & HTTP_METHODS):
            rows.append(_route(
                method, match.group(1), source="source:api_server.rs",
            ))
    return normalize_routes(rows)


def _rust_parenthesized_call(text: str, open_index: int) -> str:
    """Return exactly one Rust call, ignoring delimiters in strings/comments."""
    if open_index < 0 or open_index >= len(text) or text[open_index] != "(":
        return ""
    depth = 0
    quote = ""
    escaped = False
    line_comment = False
    block_comment = False
    index = open_index
    while index < len(text):
        char = text[index]
        next_char = text[index + 1] if index + 1 < len(text) else ""
        if line_comment:
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_comment:
            if char == "*" and next_char == "/":
                block_comment = False
                index += 2
            else:
                index += 1
            continue
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            index += 1
            continue
        if char == "/" and next_char == "/":
            line_comment = True
            index += 2
            continue
        if char == "/" and next_char == "*":
            block_comment = True
            index += 2
            continue
        if char in {'"', "'"}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index:index + 1]
        index += 1
    return text[open_index:]


def routes_from_vme_contract(path: Path) -> list[dict[str, Any]]:
    """Load Video Maker Editor's generated authoritative route contract."""
    try:
        document = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    routes = document.get("routes") if isinstance(document, dict) else None
    if not isinstance(routes, list):
        return []
    rows = []
    for item in routes:
        if not isinstance(item, dict):
            continue
        rows.append(_route(
            str(item.get("method") or ""),
            str(item.get("path") or ""),
            source="contract:http_routes.v1.json",
            operation_id=str(item.get("controller") or ""),
            domain=str(item.get("domain") or ""),
        ))
    return normalize_routes(rows)


def offline_routes(app_type: str, root: Path) -> list[dict[str, Any]]:
    """Load the best stopped-app route catalog from canonical source."""
    kind = str(app_type or "").strip().lower()
    if kind == "omni":
        server = root / "server"
        files = list((server / "routers").glob("*.py"))
        # Only the gateway routes are callable through Omni's published API.
        # ``omni_worker.py`` owns a separate internal process contract and must
        # not be advertised as if its relative paths existed on the gateway.
        files.append(server / "omni_comfy_server.py")
        return routes_from_python(files, source="source:omni")
    if kind == "tts":
        return routes_from_python(
            [root / "server" / "tts_api_server.py"], source="source:tts",
        )
    if kind == "mediabuddy":
        return routes_from_mediabuddy_rust(
            root / "src-tauri" / "src" / "api_server.rs",
        )
    if kind == "video":
        return routes_from_vme_contract(
            root / "contracts" / "generated" / "http_routes.v1.json",
        )
    return []


def route_matches(template: str, actual_path: str) -> bool:
    """Return whether an actual URL path matches one contract template."""
    template = str(template or "").split("?", 1)[0]
    actual = str(actual_path or "").split("?", 1)[0]
    if template == actual:
        return True
    cursor = 0
    parts: list[str] = ["^"]
    fields = list(_TEMPLATE_FIELD_RE.finditer(template))
    for index, match in enumerate(fields):
        parts.append(re.escape(template[cursor:match.start()]))
        field = match.group(1).split(":", 1)
        name = field[0].strip().lower()
        converter = field[1].strip().lower() if len(field) == 2 else ""
        final_field = index == len(fields) - 1 and match.end() == len(template)
        if final_field and (
            name in {"path", "file_path", "subpath"} or converter == "path"
        ):
            parts.append(r"[^?#]+")
        else:
            parts.append(r"[^/?#]+")
        cursor = match.end()
    parts.append(re.escape(template[cursor:]))
    parts.append("$")
    return re.match("".join(parts), actual) is not None


def find_route(routes: Iterable[dict[str, Any]], method: str,
               actual_path: str) -> dict[str, Any] | None:
    """Find the exact method/template contract for an actual request path."""
    wanted_method = str(method or "").upper()
    for row in routes or ():
        if str(row.get("method") or "").upper() != wanted_method:
            continue
        if route_matches(str(row.get("path") or ""), actual_path):
            return dict(row)
    return None


def search_routes(routes: Iterable[dict[str, Any]], query: str = "",
                  method: str = "", limit: int = 100) -> list[dict[str, Any]]:
    """Search a normalized catalog without returning oversized schemas."""
    words = [word for word in re.split(r"\s+", str(query or "").lower()) if word]
    wanted_method = str(method or "").upper()
    try:
        bounded_limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        bounded_limit = 100
    results: list[dict[str, Any]] = []
    for row in routes or ():
        if wanted_method and str(row.get("method") or "").upper() != wanted_method:
            continue
        haystack = " ".join(str(row.get(key) or "") for key in (
            "method", "path", "operation_id", "domain", "source",
        )).lower()
        if words and not all(word in haystack for word in words):
            continue
        item = {key: value for key, value in row.items() if key != "schema"}
        item["has_schema"] = bool(row.get("schema"))
        results.append(item)
        if len(results) >= bounded_limit:
            break
    return results


__all__ = [
    "HTTP_METHODS",
    "find_route",
    "normalize_routes",
    "offline_routes",
    "route_matches",
    "routes_from_mediabuddy_rust",
    "routes_from_openapi",
    "routes_from_python",
    "routes_from_vme_contract",
    "search_routes",
]
