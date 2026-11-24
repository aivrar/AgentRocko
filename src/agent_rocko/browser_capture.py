"""Bounded browser evidence: HAR 1.2 and redacted Playwright trace archives.

Adapts TQ browser_har/browser_tracing export semantics to immutable AR artifacts.
No bodies, cookies, header values, DOM snapshots or screenshots enter exports.
Trace recording is explicitly enabled and ends on export or session close.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_CAPTURE_BYTES = 8 * 1024 * 1024
MAX_TRACE_ENTRIES = 20_000
REDACTED = "<redacted>"


def redacted_url(value: str) -> str:
    try:
        parsed = urlsplit(str(value)[:2048])
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return ""
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if parsed.port:
            host += f":{parsed.port}"
        query = urlencode([(key, REDACTED) for key, _ in parse_qsl(parsed.query, keep_blank_values=True)])
        return urlunsplit((parsed.scheme, host, parsed.path, query, ""))
    except ValueError:
        return ""


def har_entry(request, response=None) -> dict:
    """Only public timing/status fields are read; never request/response bodies."""
    timing = request.timing
    elapsed = max(0.0, float(timing.get("responseEnd", 0)))
    started = max(0.0, float(timing.get("startTime", 0))) / 1000
    return {
        "startedDateTime": datetime.fromtimestamp(started, timezone.utc).isoformat(),
        "time": elapsed,
        "request": {
            "method": str(request.method)[:16], "url": redacted_url(request.url),
            "httpVersion": "", "cookies": [], "headers": [], "queryString": [],
            "headersSize": -1, "bodySize": -1,
        },
        "response": {
            "status": int(response.status) if response is not None else 0, "statusText": "",
            "httpVersion": "", "cookies": [], "headers": [],
            "content": {"size": 0, "mimeType": "application/octet-stream"},
            "redirectURL": "", "headersSize": -1, "bodySize": -1,
        },
        "cache": {}, "timings": {"send": 0, "wait": elapsed, "receive": 0},
    }


def export_har(entries: Sequence[Mapping], dropped: int) -> bytes:
    data = {"log": {"version": "1.2", "creator": {"name": "Agent Rocko", "version": "1"},
                    "entries": list(entries), "_droppedEntries": dropped,
                    "comment": "Redacted: header values, cookies, bodies and URL query values omitted."}}
    content = json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode()
    if len(content) > MAX_CAPTURE_BYTES:
        raise ValueError("HAR exceeds the export size limit")
    return content


def redact_trace(path) -> bytes:
    """Keep Playwright timing/call structure while removing captured page data.

    Unknown records and fields are omitted, so changes in trace schema cannot
    silently introduce credential-bearing data. Resources are never copied.
    """
    safe_strings = {"type", "callId", "parentId", "pageId", "frameId", "class", "method", "apiName"}
    safe_numbers = {"version", "startTime", "endTime", "wallTime", "monotonicTime", "ordinal", "testIdAttributeName"}
    output = io.BytesIO()
    total = 0
    records = 0
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        members = [entry for entry in source.infolist() if entry.filename.endswith(".trace")]
        if not members or len(members) > 8:
            raise ValueError("Trace has no supported bounded event stream")
        for index, member in enumerate(members):
            total += member.file_size
            if total > MAX_CAPTURE_BYTES:
                raise ValueError("Trace exceeds the export size limit")
            lines = []
            for line in source.read(member).splitlines():
                records += 1
                if records > MAX_TRACE_ENTRIES:
                    raise ValueError("Trace has too many events")
                row = json.loads(line)
                if row.get("type") not in {"context-options", "before", "after", "input", "log"}:
                    continue
                clean = {key: value for key, value in row.items()
                         if (key in safe_numbers and isinstance(value, (int, float)))
                         or (key in safe_strings and isinstance(value, str)
                             and re.fullmatch(r"[A-Za-z0-9_.:@ /-]{1,160}", value))}
                if row.get("type") == "context-options":
                    clean.update({"browserName": "chromium", "options": {}, "platform": "redacted",
                                  "sdkLanguage": "python", "testIdAttributeName": "data-testid"})
                if row.get("type") == "before":
                    clean["params"] = {}
                    clean["beforeSnapshot"] = None
                if row.get("error"):
                    clean["error"] = {"message": "Browser action failed; details redacted"}
                if row.get("type") == "log":
                    clean["message"] = REDACTED
                lines.append(json.dumps(clean, separators=(",", ":")))
            target.writestr(f"{index}-trace.trace", "\n".join(lines))
        target.writestr("agent-rocko-redaction.json", json.dumps({
            "schema_version": 1, "redacted": True, "snapshots": False, "screenshots": False,
            "bodies": False, "parameters": False,
        }))
    return output.getvalue()
