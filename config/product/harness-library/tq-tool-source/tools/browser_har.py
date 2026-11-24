"""Wave 11.G8 — HAR export from G11 trace zips.

Reads a Playwright trace ``.zip`` (saved by ``browser_trace_export``)
and emits an HTTP Archive 1.2 JSON file. Trace zips contain
newline-delimited JSON inside ``trace.network`` — each line is a
request / response / requestfinished event keyed by an ``__id__``
field. We aggregate matching pairs into a single HAR entry with
timing, headers, and (when available) body.

Public API:
  - ``extract_har(trace_zip_path, out_path=None, label="")`` — emit
    HAR JSON; returns ``{ok, path, entries, error?}``.
  - ``list_har_files(session_id="")``                — operator visibility.
  - ``MANAGED_HAR_VERSION``                          — schema marker (== 1).

Design constraints:
  * **Read-only**: we never write to the trace zip; just read.
  * **Best-effort**: malformed zips return ``{"ok": False, "error": ...}``
    rather than raising.
  * **Trace-format drift tolerance**: if Playwright bumps internals,
    extraction degrades gracefully — we ignore unknown event types
    and emit whatever we can recognize.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from shared.system import SECRET_FILE_MODE, atomic_write_json

log = logging.getLogger("bridge.tools.browser_har")

MANAGED_HAR_VERSION = 1

_HAR_VERSION = "1.2"
_CREATOR_NAME = "tq-bridge"


# ── Env helpers ───────────────────────────────────────────────


def _enabled() -> bool:
    return os.environ.get("TQ_G8_ENABLED", "1") == "1"


def _har_dir() -> Path:
    return Path(os.environ.get(
        "TQ_G8_HAR_DIR", "/var/lib/tq-bridge/browser_har"))


def _max_age_days() -> float:
    raw = os.environ.get("TQ_G8_HAR_MAX_AGE_DAYS", "30")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 30.0


# ── Path helpers ──────────────────────────────────────────────


_LABEL_SAFE_RE = re.compile(r"[^A-Za-z0-9_\-]")


def _safe_label(label: str) -> str:
    if not label:
        return ""
    s = str(label).strip().replace(" ", "_")
    s = _LABEL_SAFE_RE.sub("", s)
    return s[:64]


def _iso_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S-%fZ")


def _ensure_har_dir() -> Path:
    d = _har_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _session_dir(session_id: str) -> Path:
    sub = _ensure_har_dir() / (session_id or "_unknown")
    sub.mkdir(parents=True, exist_ok=True)
    return sub


def _validate_within_har_root(path: Path) -> Path:
    root = Path(os.path.realpath(str(_ensure_har_dir())))
    cand = Path(os.path.realpath(str(path)))
    try:
        cand.relative_to(root)
    except ValueError:
        raise ValueError(
            f"path is outside TQ_G8_HAR_DIR ({root}): {path}")
    return cand


def _sweep_old_har(session_dir: Path) -> int:
    max_age = _max_age_days()
    if max_age <= 0 or not session_dir.is_dir():
        return 0
    threshold = time.time() - (max_age * 86400.0)
    deleted = 0
    for f in session_dir.glob("*.har"):
        try:
            if f.stat().st_mtime < threshold:
                f.unlink()
                deleted += 1
        except OSError as e:
            log.debug("G8 HAR sweep skipped %s: %s", f, e)
    if deleted:
        log.info("G8 HAR sweep removed %d file(s) from %s",
                 deleted, session_dir)
    return deleted


# ── Trace decoding ───────────────────────────────────────────


def _read_trace_network_events(zip_path: str) -> List[Dict[str, Any]]:
    """Yield each parsed JSON event from the trace zip's network
    streams. Playwright stores them in members named ``trace.network``,
    or sometimes ``network.trace``, depending on version. We accept
    any member that ends with ``.network`` or starts with ``trace.``.
    """
    events: List[Dict[str, Any]] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for name in zf.namelist():
                lower = name.lower()
                if not (lower.endswith(".network")
                        or lower.endswith("network.trace")
                        or "network" in lower and lower.endswith(".trace")):
                    continue
                try:
                    raw = zf.read(name)
                except Exception as e:
                    log.debug("G8 zip member %s read failed: %s",
                              name, e)
                    continue
                for line in raw.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        events.append(json.loads(line))
                    except json.JSONDecodeError:
                        # Trace format may include non-JSON lines in
                        # the future. Skip and continue.
                        continue
    except (zipfile.BadZipFile, OSError) as e:
        raise ValueError(f"trace zip not readable: {e}")
    return events


def _events_to_har_entries(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggregate request + response + requestfinished events into
    HAR-1.2 entries keyed by request id.

    Trace format (informally observed): each event is a dict with a
    ``method`` / ``type`` field naming the kind, plus a ``params``
    dict containing the per-request payload. The exact field names
    drift across Playwright minor versions, so we use forgiving
    fallbacks: ``params.requestId`` or top-level ``id`` for the key,
    headers as a list-of-{name,value} or dict, etc.
    """
    by_id: Dict[str, Dict[str, Any]] = {}
    direct_entries: List[Dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        # Current Playwright trace.network format (verified against the real
        # Camoufox runtime) stores one already-HAR-shaped resource snapshot per
        # line rather than separate request/response lifecycle events.
        if (str(ev.get("type") or "").lower() == "resource-snapshot"
                and isinstance(ev.get("snapshot"), dict)):
            direct = _resource_snapshot_to_har_entry(ev["snapshot"])
            if direct is not None:
                direct_entries.append(direct)
            continue
        params = ev.get("params") or {}
        req_id = (params.get("requestId")
                  or ev.get("requestId")
                  or ev.get("id")
                  or params.get("__id__"))
        if not req_id:
            continue
        kind = ev.get("type") or ev.get("method") or ""
        slot = by_id.setdefault(req_id, {
            "id": req_id,
            "request": {},
            "response": {},
            "timings": {},
            "started_at": params.get("timestamp") or ev.get("monotonicTime"),
        })
        kind_lc = kind.lower()
        if "request" in kind_lc and "finished" not in kind_lc:
            slot["request"] = {
                "method": params.get("method") or "GET",
                "url": params.get("url") or "",
                "headers": _normalize_headers(params.get("headers")),
                "post_data": params.get("postData") or "",
            }
            if not slot["started_at"]:
                slot["started_at"] = (params.get("timestamp")
                                      or ev.get("monotonicTime"))
        elif "response" in kind_lc and "finished" not in kind_lc:
            slot["response"] = {
                "status": int(params.get("status") or 0),
                "status_text": params.get("statusText") or "",
                "headers": _normalize_headers(params.get("headers")),
                "mime_type": params.get("mimeType") or "",
            }
        elif "finished" in kind_lc:
            slot["timings"]["finished_at"] = (
                params.get("timestamp")
                or ev.get("monotonicTime"))
    entries: List[Dict[str, Any]] = []
    for req_id, slot in by_id.items():
        req = slot.get("request") or {}
        resp = slot.get("response") or {}
        if not req.get("url"):
            continue
        started_dt = _to_iso(slot.get("started_at"))
        finished = slot.get("timings", {}).get("finished_at")
        elapsed_ms = 0
        try:
            if finished and slot.get("started_at"):
                elapsed_ms = max(0, int(
                    (float(finished) - float(slot["started_at"])) * 1000))
        except (TypeError, ValueError):
            elapsed_ms = 0
        entries.append({
            "startedDateTime": started_dt,
            "time": elapsed_ms,
            "request": {
                "method": req.get("method") or "GET",
                "url": _redact_url_query(req.get("url")),
                "httpVersion": "HTTP/1.1",
                "cookies": [],
                "headers": req.get("headers") or [],
                "queryString": [],
                "headersSize": -1,
                "bodySize": len(req.get("post_data") or ""),
                "postData": (
                    _normalize_post_data({
                        "mimeType": "application/x-www-form-urlencoded",
                        "text": req["post_data"],
                    })
                    if req.get("post_data") else None),
            },
            "response": {
                "status": resp.get("status") or 0,
                "statusText": resp.get("status_text") or "",
                "httpVersion": "HTTP/1.1",
                "cookies": [],
                "headers": resp.get("headers") or [],
                "content": {
                    "size": 0,
                    "mimeType": resp.get("mime_type") or "",
                },
                "redirectURL": "",
                "headersSize": -1,
                "bodySize": -1,
            },
            "cache": {},
            "timings": {
                "send": 0,
                "wait": elapsed_ms,
                "receive": 0,
            },
        })
    # Drop the postData=None entries to a HAR-spec-friendly shape.
    for e in entries:
        if e["request"].get("postData") is None:
            e["request"].pop("postData", None)
    return direct_entries + entries


# B-30 (audit 2026-04-26): redact secret-bearing headers in HAR exports.
#
# HAR files routinely contain Authorization, Cookie, Set-Cookie,
# X-API-Key headers — exactly the data an operator forgets the export
# carries. The previous code persisted them verbatim. Operators who
# legitimately need raw headers can opt in with
# ``TQ_BROWSER_HAR_REDACT=0``.
_HAR_REDACT_HEADER_NAMES = frozenset((
    "authorization", "cookie", "set-cookie", "proxy-authorization",
    "x-api-key", "x-api-token", "x-auth-token", "api-key",
    "x-amz-security-token", "x-csrf-token", "x-xsrf-token",
    "www-authenticate",
))

_HAR_SECRET_FIELD_TOKENS = frozenset((
    "authorization", "auth", "cookie", "password", "passwd", "passcode",
    "secret", "token", "api_key", "apikey", "api-key", "csrf", "xsrf",
    "verification_code", "otp", "totp", "2fa", "session", "sessionid",
    "credential", "signature", "private_key", "secret_key", "access_key",
    "client_key", "code",
))


def _har_redact_enabled() -> bool:
    return os.environ.get("TQ_BROWSER_HAR_REDACT", "1").strip() != "0"


def _normalize_headers(headers: Any) -> List[Dict[str, str]]:
    """Accept either a {name: value} dict or a list of
    {name, value} dicts; emit the HAR list shape.

    B-30: when redaction is on (default), values for secret-bearing
    headers (Authorization, Cookie, etc.) are replaced with
    ``<redacted>`` so the persisted HAR can be safely shared without
    leaking session credentials.
    """
    if not headers:
        return []
    redact = _har_redact_enabled()

    def _maybe_redact(name: str, value: str) -> str:
        if redact and (name.lower().strip() in _HAR_REDACT_HEADER_NAMES
                       or _looks_secret_name(name)):
            return "<redacted>"
        return value

    if isinstance(headers, dict):
        return [{"name": str(k), "value": _maybe_redact(str(k), str(v))}
                for k, v in headers.items()]
    if isinstance(headers, list):
        out = []
        for item in headers:
            if isinstance(item, dict):
                n = item.get("name") or item.get("key") or ""
                v = item.get("value") or ""
                out.append({"name": str(n),
                            "value": _maybe_redact(str(n), str(v))})
        return out
    return []


def _looks_secret_name(name: Any) -> bool:
    normalized = str(name or "").strip().lower().replace("-", "_")
    return any(
        token.replace("-", "_") in normalized
        for token in _HAR_SECRET_FIELD_TOKENS
    )


def _normalize_cookies(cookies: Any) -> List[Dict[str, Any]]:
    """Copy Playwright cookie rows, redacting every value by default."""
    if not isinstance(cookies, list):
        return []
    out: List[Dict[str, Any]] = []
    redact = _har_redact_enabled()
    for item in cookies:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        if redact and "value" in row:
            row["value"] = "<redacted>"
        out.append(row)
    return out


def _normalize_query_string(query: Any) -> List[Dict[str, str]]:
    if not isinstance(query, list):
        return []
    out: List[Dict[str, str]] = []
    redact = _har_redact_enabled()
    for item in query:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        value = str(item.get("value") or "")
        if redact and _looks_secret_name(name):
            value = "<redacted>"
        out.append({"name": name, "value": value})
    return out


def _normalize_post_data(post_data: Any) -> Optional[Dict[str, Any]]:
    """Return HAR post metadata without persisting captured body values.

    Request bodies routinely carry passwords, messages, form values, and
    uploaded content whose field names cannot be predicted reliably.  In the
    default redacted mode we therefore preserve only the MIME type and field
    names; every value and opaque body is replaced.  The explicit legacy
    ``TQ_BROWSER_HAR_REDACT=0`` opt-out retains the original shape.
    """
    if not isinstance(post_data, dict):
        return None
    if not _har_redact_enabled():
        return dict(post_data)
    out: Dict[str, Any] = {}
    if post_data.get("mimeType") is not None:
        out["mimeType"] = str(post_data.get("mimeType") or "")
    params = post_data.get("params")
    if isinstance(params, list):
        safe_params = []
        for item in params:
            if not isinstance(item, dict):
                continue
            safe = {"name": str(item.get("name") or ""),
                    "value": "<redacted>"}
            if item.get("contentType") is not None:
                safe["contentType"] = str(item.get("contentType") or "")
            safe_params.append(safe)
        if safe_params:
            out["params"] = safe_params
    if ("text" in post_data or "value" in post_data
            or any(key not in {"mimeType", "params"} for key in post_data)):
        out["text"] = "<redacted>"
    return out


def _normalize_response_content(content: Any) -> Dict[str, Any]:
    """Keep response metadata while dropping captured response bodies."""
    if not isinstance(content, dict):
        return {"size": 0, "mimeType": ""}
    if not _har_redact_enabled():
        return dict(content)
    out: Dict[str, Any] = {}
    for key in ("size", "mimeType", "compression", "encoding"):
        if key in content:
            out[key] = content[key]
    out.setdefault("size", 0)
    out.setdefault("mimeType", "")
    return out


def _redact_url_query(url: Any) -> str:
    text = str(url or "")
    if not _har_redact_enabled() or not text:
        return text
    try:
        parts = urlsplit(text)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        changed = False
        safe_pairs = []
        for name, value in pairs:
            if _looks_secret_name(name):
                value = "<redacted>"
                changed = True
            safe_pairs.append((name, value))
        strip_authority_secret = parts.username is not None or parts.password is not None
        strip_fragment = bool(parts.fragment)
        if not changed and not strip_authority_secret and not strip_fragment:
            return text
        hostname = parts.hostname or ""
        if ":" in hostname and not hostname.startswith("["):
            hostname = f"[{hostname}]"
        netloc = hostname
        try:
            if parts.port is not None:
                netloc += f":{parts.port}"
        except ValueError:
            netloc = parts.netloc.split("@")[-1]
        # URL fragments never reach the HTTP server and frequently contain
        # OAuth tokens or other client-side state, so omit them from captures.
        query = urlencode(safe_pairs, doseq=True) if changed else parts.query
        return urlunsplit((parts.scheme, netloc, parts.path,
                           query, ""))
    except Exception:
        return text


def _resource_snapshot_to_har_entry(snapshot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Convert Playwright's real ``resource-snapshot`` line to HAR 1.2."""
    request = snapshot.get("request") or {}
    response = snapshot.get("response") or {}
    if not isinstance(request, dict) or not request.get("url"):
        return None
    if not isinstance(response, dict):
        response = {}

    req_out: Dict[str, Any] = {
        "method": str(request.get("method") or "GET"),
        "url": _redact_url_query(request.get("url")),
        "httpVersion": str(request.get("httpVersion") or "HTTP/1.1"),
        "cookies": _normalize_cookies(request.get("cookies")),
        "headers": _normalize_headers(request.get("headers")),
        "queryString": _normalize_query_string(request.get("queryString")),
        "headersSize": int(request.get("headersSize") or -1),
        "bodySize": int(request.get("bodySize") or 0),
    }
    post_data = _normalize_post_data(request.get("postData"))
    if post_data is not None:
        req_out["postData"] = post_data

    content = response.get("content")
    resp_out: Dict[str, Any] = {
        "status": int(response.get("status") or 0),
        "statusText": str(response.get("statusText") or ""),
        "httpVersion": str(response.get("httpVersion") or "HTTP/1.1"),
        "cookies": _normalize_cookies(response.get("cookies")),
        "headers": _normalize_headers(response.get("headers")),
        "content": _normalize_response_content(content),
        "redirectURL": _redact_url_query(response.get("redirectURL")),
        "headersSize": int(response.get("headersSize") or -1),
        "bodySize": int(response.get("bodySize") or -1),
    }
    timings = snapshot.get("timings")
    entry: Dict[str, Any] = {
        "startedDateTime": str(
            snapshot.get("startedDateTime") or datetime.now(timezone.utc).isoformat()),
        "time": float(snapshot.get("time") or 0),
        "request": req_out,
        "response": resp_out,
        "cache": dict(snapshot.get("cache") or {}),
        "timings": dict(timings) if isinstance(timings, dict) else {
            "send": 0, "wait": 0, "receive": 0,
        },
    }
    if snapshot.get("pageref"):
        entry["pageref"] = str(snapshot["pageref"])
    if snapshot.get("serverIPAddress"):
        entry["serverIPAddress"] = str(snapshot["serverIPAddress"])
    if snapshot.get("_serverPort") is not None:
        entry["connection"] = str(snapshot["_serverPort"])
    return entry


def _to_iso(monotonic: Any) -> str:
    """Convert Playwright's monotonic-time float into an ISO 8601
    timestamp. Playwright's trace timestamps are seconds since some
    epoch; we re-anchor to the current wall clock so HAR viewers
    show realistic dates. (HAR spec only requires a parseable
    ISO 8601 string, not absolute accuracy.)"""
    return datetime.now(timezone.utc).isoformat()


# ── Public API ────────────────────────────────────────────────


def extract_har(trace_zip_path: str, out_path: Optional[str] = None,
                label: str = "") -> Dict[str, Any]:
    """Read a trace zip and emit a HAR-1.2 JSON file.

    Returns ``{"ok": bool, "path": <str>, "entries": <int>,
    "error": <str>?}``. Failures return ``ok=False`` instead of
    raising.
    """
    t0 = time.time()
    if not _enabled():
        return {"ok": False, "error": "G8 disabled (TQ_G8_ENABLED=0)"}
    if not trace_zip_path or not os.path.isfile(trace_zip_path):
        return {"ok": False,
                "error": f"trace zip not found: {trace_zip_path!r}"}
    try:
        events = _read_trace_network_events(trace_zip_path)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    har_entries = _events_to_har_entries(events)
    har = {
        "log": {
            "version": _HAR_VERSION,
            "creator": {
                "name": _CREATOR_NAME,
                "version": str(MANAGED_HAR_VERSION),
            },
            "browser": {
                "name": "Camoufox",
                "version": "patched-firefox",
            },
            "pages": [],
            "entries": har_entries,
        }
    }
    # Resolve output path. Default: derive session_id from parent
    # dir of the trace zip (matches G11 layout
    # <traces_dir>/<sid>/<ts>__<label>.zip).
    if out_path:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
    else:
        sid = ""
        try:
            sid = Path(trace_zip_path).parent.name
        except Exception:
            pass
        sub = _session_dir(sid)
        safe_lbl = _safe_label(label)
        fname = (f"{_iso_timestamp()}__{safe_lbl}.har" if safe_lbl
                 else f"{_iso_timestamp()}.har")
        target = sub / fname
    try:
        _validate_within_har_root(target)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        atomic_write_json(
            str(target), har, indent=2, mode=SECRET_FILE_MODE)
    except Exception as e:
        return {"ok": False, "error": f"write failed: {e}"}
    try:
        _sweep_old_har(target.parent)
    except Exception as e:
        log.debug("G8 HAR sweep failed: %s", e)
    elapsed_ms = int((time.time() - t0) * 1000)
    _emit_span("g8.har_extract", {
        "g8.trace": str(trace_zip_path)[-40:],
        "g8.entries": len(har_entries),
        "g8.path": str(target),
        "g8.elapsed_ms": elapsed_ms,
    })
    log.info("G8 har_extract entries=%d path=%s",
             len(har_entries), target)
    return {"ok": True, "path": str(target),
            "entries": len(har_entries),
            "elapsed_ms": elapsed_ms}


def list_har_files(session_id: str = "") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    root = _ensure_har_dir()
    if session_id:
        roots = [root / session_id] if (root / session_id).is_dir() else []
    else:
        roots = [d for d in root.iterdir() if d.is_dir()]
    now = time.time()
    for sdir in roots:
        for f in sdir.glob("*.har"):
            try:
                stat = f.stat()
            except OSError:
                continue
            out.append({
                "session_id": sdir.name,
                "path": str(f),
                "size_bytes": stat.st_size,
                "age_s": round(now - stat.st_mtime, 1),
                "filename": f.name,
            })
    out.sort(key=lambda d: d["age_s"])
    return out


# ── Telemetry ─────────────────────────────────────────────────


def _emit_span(name: str, attrs: Dict[str, Any]) -> None:
    try:
        from agent.agent_telemetry import Span
        with Span(name, attrs):
            pass
    except Exception:
        pass
