"""Wave 11.G12 — Session-scoped browser action journal + codegen.

Per-session ring of action records (LRU bounded by entry count).
Browser tool sites call ``record_action(session_id, action, args,
result_summary)`` after each successful operation; ``codegen_export(...)``
reads the journal and emits a deterministic replay script in
Playwright Python / Playwright JS / Gherkin (BDD).

Public API:
  - ``ActionRecord``                    — dataclass.
  - ``record_action(session_id, action, args, result_summary="",
                    page_url="")``      — best-effort; never raises.
  - ``get_journal(session_id)``         — list of ActionRecord.
  - ``clear_journal(session_id)``       — drop a session's buffer.
  - ``codegen_export(session_id, format="playwright_python", label="")``
    — emits script + saves under TQ_G12_CODEGEN_DIR.
  - ``list_codegen(session_id="")``     — operator visibility.
  - ``MANAGED_JOURNAL_VERSION``         — schema marker (== 1).

Env kill-switch ``TQ_G12_ENABLED=0`` makes ``record_action`` a no-op
and ``codegen_export`` returns a clear "disabled" error string.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

log = logging.getLogger("bridge.tools.browser_journal")

MANAGED_JOURNAL_VERSION = 1


# ── Env helpers ───────────────────────────────────────────────


def _enabled() -> bool:
    return os.environ.get("TQ_G12_ENABLED", "1") == "1"


def _codegen_dir() -> Path:
    return Path(os.environ.get(
        "TQ_G12_CODEGEN_DIR", "/var/lib/tq-bridge/browser_codegen"))


def _max_entries() -> int:
    raw = os.environ.get("TQ_G12_MAX_JOURNAL_ENTRIES", "500")
    try:
        return max(1, int(raw))
    except ValueError:
        return 500


# ── Record + registry ─────────────────────────────────────────


@dataclass
class ActionRecord:
    ts: float
    action: str
    args: Dict[str, Any]
    result_summary: str = ""
    page_url: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ts": self.ts,
            "action": self.action,
            "args": dict(self.args or {}),
            "result_summary": self.result_summary,
            "page_url": self.page_url,
        }


_JOURNALS: Dict[str, Deque[ActionRecord]] = {}
_LOCK = threading.RLock()


# ── Public API ────────────────────────────────────────────────


# B-30 (audit 2026-04-26): redact password-shaped form fills in the
# journal so the codegen export (Playwright replay script) does not
# carry verbatim passwords / 2FA codes / API keys typed by the user.
# Heuristic: the selector or name contains a "password"-class token, OR
# the args explicitly say the input type is password.
_REDACT_FIELD_TOKENS = (
    "password", "passwd", "passw", "passcode",
    "secret", "token", "api_key", "apikey", "api-key",
    "csrf", "verification_code", "otp", "totp", "2fa",
)


def _looks_secret_field(args: Dict[str, Any]) -> bool:
    sel = str(args.get("selector") or args.get("resolved_selector") or "").lower()
    name = str(args.get("name") or "").lower()
    field_type = str(args.get("type") or "").lower()
    if field_type == "password":
        return True
    haystack = sel + " " + name
    return any(t in haystack for t in _REDACT_FIELD_TOKENS)


def _redact_journal_args(action: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Return a redacted copy of ``args`` for password-shaped fills.
    Non-fill actions pass through unchanged."""
    if action != "fill":
        return args
    if not isinstance(args, dict):
        return args
    if not _looks_secret_field(args):
        return args
    out = dict(args)
    if "value" in out:
        out["value"] = "<redacted>"
    return out


def record_action(session_id: str, action: str,
                  args: Optional[Dict[str, Any]] = None,
                  result_summary: str = "",
                  page_url: str = "") -> None:
    """Append a record to the session journal. Best-effort: any
    exception is logged at debug and swallowed so a journaling glitch
    can NEVER break a browser tool.

    B-30: password-shaped form fill values are replaced with
    ``<redacted>`` BEFORE the record is appended so neither the
    in-memory journal nor any future codegen export carries the
    verbatim password. Operators who need raw values can opt out
    with ``TQ_BROWSER_JOURNAL_REDACT=0``.
    """
    if not _enabled() or not session_id:
        return
    try:
        raw_args = dict(args or {})
        if os.environ.get("TQ_BROWSER_JOURNAL_REDACT", "1").strip() != "0":
            raw_args = _redact_journal_args(str(action or ""), raw_args)
        rec = ActionRecord(
            ts=time.time(),
            action=str(action or ""),
            args=raw_args,
            result_summary=str(result_summary or "")[:200],
            page_url=str(page_url or ""),
        )
        with _LOCK:
            buf = _JOURNALS.get(session_id)
            if buf is None:
                buf = deque(maxlen=_max_entries())
                _JOURNALS[session_id] = buf
            buf.append(rec)
            size = len(buf)
        _emit_span("g12.action_record", {
            "g12.session_id": session_id[:16],
            "g12.action": rec.action,
            "g12.journal_size": size,
        })
    except Exception as e:
        log.debug("G12 record_action failed sid=%s: %s", session_id, e)


def get_journal(session_id: str) -> List[ActionRecord]:
    if not session_id:
        return []
    with _LOCK:
        buf = _JOURNALS.get(session_id)
        if buf is None:
            return []
        return list(buf)


def clear_journal(session_id: str) -> bool:
    if not session_id:
        return False
    with _LOCK:
        return _JOURNALS.pop(session_id, None) is not None


# ── Codegen formats ───────────────────────────────────────────


_FORMAT_EXT = {
    "playwright_python": "py",
    "playwright_js": "js",
    "gherkin": "feature",
}


def _py_repr(s: Any) -> str:
    """Python-safe literal repr (handles quotes, newlines, unicode)."""
    return repr(s if isinstance(s, str) else str(s))


def _js_repr(s: Any) -> str:
    """JS-safe literal via JSON encoding (escapes quotes + newlines)."""
    return json.dumps(s if isinstance(s, str) else str(s))


def _gherkin_quote(s: Any) -> str:
    """Gherkin-safe doubled-quote string."""
    return '"' + str(s).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _selector_from_args(args: Dict[str, Any]) -> str:
    """Pick the most replay-friendly selector from action args.

    Preference: explicit ``selector`` > ``resolved_selector`` > ``ref``
    fallback string ``"<ref=N>"`` for traceability when neither is set.
    """
    sel = args.get("selector") or args.get("resolved_selector")
    if sel:
        return str(sel)
    ref = args.get("ref")
    if ref is not None:
        return f"<ref={ref}>"
    return ""


def _target_description(args: Dict[str, Any]) -> str:
    """Human-readable target for Gherkin and unresolved comments."""
    role = str(args.get("role") or "")
    name = str(args.get("name") or "")
    if role and args.get("semantic_index") is not None:
        suffix = ""
        if int(args.get("semantic_count") or 0) > 1:
            suffix = f" at index {int(args['semantic_index'])}"
        return f"role {role!r} named {name!r}{suffix}"
    return _selector_from_args(args)


def _python_locator(args: Dict[str, Any]) -> str:
    """Return a Playwright Python Locator expression, or an empty string."""
    frame = str(args.get("frame_selector") or "")
    root = f"page.frame_locator({_py_repr(frame)})" if frame else "page"
    role = str(args.get("role") or "")
    if role and args.get("semantic_index") is not None:
        name = str(args.get("name") or "")
        expr = (
            f"{root}.get_by_role({_py_repr(role)}, "
            f"name={_py_repr(name)}, exact=True)"
        )
        if int(args.get("semantic_count") or 0) > 1:
            expr += f".nth({int(args['semantic_index'])})"
        return expr
    selector = _selector_from_args(args)
    if not selector or selector.startswith("<ref="):
        return ""
    return f"{root}.locator({_py_repr(selector)})"


def _js_locator(args: Dict[str, Any]) -> str:
    """Return a Playwright JavaScript Locator expression, or empty string."""
    frame = str(args.get("frame_selector") or "")
    root = f"page.frameLocator({_js_repr(frame)})" if frame else "page"
    role = str(args.get("role") or "")
    if role and args.get("semantic_index") is not None:
        name = str(args.get("name") or "")
        expr = (
            f"{root}.getByRole({_js_repr(role)}, "
            f"{{ name: {_js_repr(name)}, exact: true }})"
        )
        if int(args.get("semantic_count") or 0) > 1:
            expr += f".nth({int(args['semantic_index'])})"
        return expr
    selector = _selector_from_args(args)
    if not selector or selector.startswith("<ref="):
        return ""
    return f"{root}.locator({_js_repr(selector)})"


def _emit_python_actions(records: List[ActionRecord]) -> List[str]:
    lines: List[str] = []
    for r in records:
        a = r.action
        args = r.args or {}
        if a == "browse":
            url = args.get("url", "")
            lines.append(f"    page.goto({_py_repr(url)})")
        elif a in {"click", "fill", "select_option", "check", "uncheck",
                   "hover", "press"}:
            loc = _python_locator(args)
            if not loc:
                lines.append(
                    f"    # unresolved {a}: {_target_description(args)!r}")
                continue
            # Preserve compact Page methods for legacy CSS-only journal rows.
            semantic_or_frame = bool(
                args.get("semantic_index") is not None
                or args.get("frame_selector"))
            sel = _selector_from_args(args)
            target = loc if semantic_or_frame else "page"
            if a == "click":
                lines.append(
                    f"    {target}.click()" if semantic_or_frame
                    else f"    page.click({_py_repr(sel)})")
            elif a == "fill":
                value = args.get("value", "")
                lines.append(
                    f"    {target}.fill({_py_repr(value)})" if semantic_or_frame
                    else f"    page.fill({_py_repr(sel)}, {_py_repr(value)})")
            elif a == "select_option":
                option = args.get("option", "")
                lines.append(
                    f"    {target}.select_option({_py_repr(option)})"
                    if semantic_or_frame else
                    f"    page.select_option({_py_repr(sel)}, {_py_repr(option)})")
            elif a in {"check", "uncheck", "hover"}:
                lines.append(
                    f"    {target}.{a}()" if semantic_or_frame
                    else f"    page.{a}({_py_repr(sel)})")
            elif a == "press":
                key = args.get("key", "")
                lines.append(
                    f"    {target}.press({_py_repr(key)})" if semantic_or_frame
                    else f"    page.press({_py_repr(sel)}, {_py_repr(key)})")
        elif a == "vision_click":
            lines.append(
                f"    page.mouse.click({int(args.get('x') or 0)}, "
                f"{int(args.get('y') or 0)})  # visual coordinate fallback")
        elif a == "screenshot":
            path = args.get("path", "screenshot.png")
            lines.append(
                f"    page.screenshot(path={_py_repr(path)})")
        elif a == "act":
            instr = args.get("instruction", "")
            loc = _python_locator(args)
            if loc:
                lines.append(
                    f"    # act: {instr!r}")
                lines.append(f"    {loc}.click()")
            else:
                lines.append(
                    f"    # act (unresolved): {instr!r}")
        else:
            lines.append(f"    # {a}: {dict(args)!r}")
    return lines


def _emit_js_actions(records: List[ActionRecord]) -> List[str]:
    lines: List[str] = []
    for r in records:
        a = r.action
        args = r.args or {}
        if a == "browse":
            lines.append(
                f"  await page.goto({_js_repr(args.get('url', ''))});")
        elif a in {"click", "fill", "select_option", "check", "uncheck",
                   "hover", "press"}:
            loc = _js_locator(args)
            if not loc:
                lines.append(
                    f"  // unresolved {a}: {_target_description(args)}")
                continue
            semantic_or_frame = bool(
                args.get("semantic_index") is not None
                or args.get("frame_selector"))
            sel = _selector_from_args(args)
            target = loc if semantic_or_frame else "page"
            if a == "click":
                lines.append(
                    f"  await {target}.click();" if semantic_or_frame
                    else f"  await page.click({_js_repr(sel)});")
            elif a == "fill":
                value = args.get("value", "")
                lines.append(
                    f"  await {target}.fill({_js_repr(value)});"
                    if semantic_or_frame else
                    f"  await page.fill({_js_repr(sel)}, {_js_repr(value)});")
            elif a == "select_option":
                option = args.get("option", "")
                lines.append(
                    f"  await {target}.selectOption({_js_repr(option)});"
                    if semantic_or_frame else
                    f"  await page.selectOption({_js_repr(sel)}, {_js_repr(option)});")
            elif a in {"check", "uncheck", "hover"}:
                lines.append(
                    f"  await {target}.{a}();" if semantic_or_frame
                    else f"  await page.{a}({_js_repr(sel)});")
            elif a == "press":
                key = args.get("key", "")
                lines.append(
                    f"  await {target}.press({_js_repr(key)});"
                    if semantic_or_frame else
                    f"  await page.press({_js_repr(sel)}, {_js_repr(key)});")
        elif a == "vision_click":
            lines.append(
                f"  await page.mouse.click({int(args.get('x') or 0)}, "
                f"{int(args.get('y') or 0)}); // visual coordinate fallback")
        elif a == "screenshot":
            path = args.get("path", "screenshot.png")
            lines.append(
                f"  await page.screenshot({{ path: {_js_repr(path)} }});")
        elif a == "act":
            instr = args.get("instruction", "")
            loc = _js_locator(args)
            if loc:
                lines.append(f"  // act: {instr}")
                lines.append(f"  await {loc}.click();")
            else:
                lines.append(f"  // act (unresolved): {instr}")
        else:
            lines.append(f"  // {a}: {json.dumps(args)}")
    return lines


def _emit_gherkin_actions(records: List[ActionRecord]) -> List[str]:
    lines: List[str] = []
    for i, r in enumerate(records):
        kw = "Given" if i == 0 else "And"
        a = r.action
        args = r.args or {}
        if a == "browse":
            lines.append(f"  {kw} I open {_gherkin_quote(args.get('url', ''))}")
        elif a == "click":
            lines.append(
                f"  When I click {_gherkin_quote(_target_description(args))}")
        elif a == "fill":
            sel = _target_description(args)
            val = args.get("value", "")
            lines.append(
                f"  When I fill {_gherkin_quote(sel)} with "
                f"{_gherkin_quote(val)}")
        elif a == "select_option":
            lines.append(
                f"  When I select {_gherkin_quote(args.get('option', ''))} in "
                f"{_gherkin_quote(_target_description(args))}")
        elif a in {"check", "uncheck", "hover"}:
            lines.append(
                f"  When I {a} {_gherkin_quote(_target_description(args))}")
        elif a == "press":
            lines.append(
                f"  When I press {_gherkin_quote(args.get('key', ''))} on "
                f"{_gherkin_quote(_target_description(args))}")
        elif a == "vision_click":
            coords = f"{args.get('x')},{args.get('y')}"
            lines.append(
                f"  When I click visual coordinates "
                f"{_gherkin_quote(coords)}")
        elif a == "screenshot":
            lines.append(
                f"  When I take a screenshot named "
                f"{_gherkin_quote(args.get('path', 'screenshot'))}")
        elif a == "act":
            instr = args.get("instruction", "")
            sel = _target_description(args)
            if sel:
                lines.append(
                    f"  When I act {_gherkin_quote(instr)} on "
                    f"{_gherkin_quote(sel)}")
            else:
                lines.append(
                    f"  When I act {_gherkin_quote(instr)}")
        else:
            lines.append(f"  # {a}: {json.dumps(args)}")
    return lines


def _build_python_script(session_id: str,
                         records: List[ActionRecord]) -> str:
    body = "\n".join(_emit_python_actions(records))
    return (
        f"# Wave 11.G12 codegen — session {session_id}\n"
        f"# Recorded {len(records)} action(s) at "
        f"{datetime.now(timezone.utc).isoformat()}\n"
        f"from playwright.sync_api import sync_playwright\n"
        f"\n"
        f"with sync_playwright() as p:\n"
        f"    browser = p.chromium.launch()\n"
        f"    page = browser.new_page()\n"
        f"{body}\n"
        f"    browser.close()\n"
    )


def _build_js_script(session_id: str,
                     records: List[ActionRecord]) -> str:
    body = "\n".join(_emit_js_actions(records))
    return (
        f"// Wave 11.G12 codegen — session {session_id}\n"
        f"// Recorded {len(records)} action(s) at "
        f"{datetime.now(timezone.utc).isoformat()}\n"
        f"import {{ chromium }} from 'playwright';\n"
        f"\n"
        f"(async () => {{\n"
        f"  const browser = await chromium.launch();\n"
        f"  const page = await browser.newPage();\n"
        f"{body}\n"
        f"  await browser.close();\n"
        f"}})();\n"
    )


def _build_gherkin_script(session_id: str,
                          records: List[ActionRecord]) -> str:
    body = "\n".join(_emit_gherkin_actions(records))
    return (
        f"# Wave 11.G12 codegen — session {session_id}\n"
        f"Feature: Recorded browser session\n"
        f"\n"
        f"  Scenario: Replay {len(records)} recorded action(s)\n"
        f"{body}\n"
    )


_BUILDERS = {
    "playwright_python": _build_python_script,
    "playwright_js": _build_js_script,
    "gherkin": _build_gherkin_script,
}


# ── Path helpers (mirror G10) ─────────────────────────────────


_LABEL_SAFE_RE = re.compile(r"[^A-Za-z0-9_\-]")


def _safe_label(label: str) -> str:
    if not label:
        return ""
    s = str(label).strip().replace(" ", "_")
    s = _LABEL_SAFE_RE.sub("", s)
    return s[:64]


def _iso_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S-%fZ")


def _ensure_codegen_dir() -> Path:
    d = _codegen_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _session_dir(session_id: str) -> Path:
    sub = _ensure_codegen_dir() / session_id
    sub.mkdir(parents=True, exist_ok=True)
    return sub


def _validate_within_codegen_root(path: Path) -> Path:
    root = Path(os.path.realpath(str(_ensure_codegen_dir())))
    cand = Path(os.path.realpath(str(path)))
    try:
        cand.relative_to(root)
    except ValueError:
        raise ValueError(
            f"path is outside TQ_G12_CODEGEN_DIR ({root}): {path}")
    return cand


# ── Public: codegen_export + list_codegen ─────────────────────


def codegen_export(session_id: str, format: str = "playwright_python",
                   label: str = "") -> Dict[str, Any]:
    """Emit the journal as a script and save it. Returns a dict with
    ``ok``, ``path``, ``format``, ``lines`` (or ``error`` on failure).
    """
    t0 = time.time()
    if not _enabled():
        return {"ok": False, "error": "G12 disabled (TQ_G12_ENABLED=0)"}
    fmt = (format or "playwright_python").strip()
    if fmt not in _BUILDERS:
        return {"ok": False,
                "error": f"unknown format {fmt!r}; "
                         f"expected one of {sorted(_BUILDERS)}"}
    records = get_journal(session_id)
    if not records:
        return {"ok": False, "error": "no actions recorded"}
    builder = _BUILDERS[fmt]
    script = builder(session_id, records)
    safe_lbl = _safe_label(label)
    fname_base = f"{_iso_timestamp()}__{safe_lbl}" if safe_lbl else _iso_timestamp()
    ext = _FORMAT_EXT[fmt]
    out_path = _session_dir(session_id) / f"{fname_base}.{ext}"
    try:
        # Path-traversal guard mirrors G10.
        _validate_within_codegen_root(out_path)
        out_path.write_text(script, encoding="utf-8")
    except Exception as e:
        return {"ok": False, "error": f"write failed: {e}"}
    n_lines = script.count("\n")
    _emit_span("g12.codegen_export", {
        "g12.session_id": session_id[:16],
        "g12.format": fmt,
        "g12.lines": n_lines,
        "g12.elapsed_ms": int((time.time() - t0) * 1000),
    })
    log.info("G12 codegen_export sid=%s fmt=%s lines=%d path=%s",
             session_id[:16], fmt, n_lines, out_path)
    return {
        "ok": True,
        "path": str(out_path),
        "format": fmt,
        "lines": n_lines,
        "actions": len(records),
    }


def list_codegen(session_id: str = "") -> List[Dict[str, Any]]:
    """Operator visibility: enumerate emitted scripts on disk."""
    out: List[Dict[str, Any]] = []
    root = _ensure_codegen_dir()
    if session_id:
        roots = [root / session_id] if (root / session_id).is_dir() else []
    else:
        roots = [d for d in root.iterdir() if d.is_dir()]
    now = time.time()
    for sdir in roots:
        for f in sdir.iterdir():
            if not f.is_file():
                continue
            try:
                stat = f.stat()
            except OSError:
                continue
            ext = f.suffix.lstrip(".")
            fmt = next(
                (k for k, v in _FORMAT_EXT.items() if v == ext),
                ext or "")
            out.append({
                "session_id": sdir.name,
                "path": str(f),
                "format": fmt,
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


# ── Test hook ─────────────────────────────────────────────────


def _reset_for_tests() -> None:
    """Clear all in-memory journals. Tests only."""
    with _LOCK:
        _JOURNALS.clear()
