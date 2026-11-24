"""Wave 11.G11 — Playwright trace export.

When ``TQ_G11_ENABLED=1``, the browser session worker calls
``ensure_tracing_started(page.context)`` after the page is created.
Tool ``browser_trace_export(session_id, label="")`` calls
``stop_and_save_trace(...)`` which dumps the in-memory trace as a
``.zip`` and immediately restarts tracing so the next export captures
a fresh window.

Public API:
  - ``ensure_tracing_started(context)`` — idempotent; respects
                                          TQ_G11_ENABLED.
  - ``stop_and_save_trace(context, session_id, label="")``
    — saves the zip, restarts tracing.
  - ``list_traces(session_id="")``       — operator visibility.
  - ``MANAGED_TRACES_VERSION``           — schema marker (== 1).

Camoufox returns a Browser when ``persist_profile_for=None``; the
browser session worker uses ``page.context`` after ``browser.new_page()``
to reach the BrowserContext that owns the tracing API. Tracing
overhead is non-trivial (≈10-15% memory + disk per browse-heavy
session) so default is OFF.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

log = logging.getLogger("bridge.tools.browser_tracing")

MANAGED_TRACES_VERSION = 1


# ── Env helpers ───────────────────────────────────────────────


def _enabled() -> bool:
    return os.environ.get("TQ_G11_ENABLED", "0") == "1"


def _traces_dir() -> Path:
    return Path(os.environ.get(
        "TQ_G11_TRACES_DIR", "/var/lib/tq-bridge/browser_traces"))


def _max_age_days() -> float:
    raw = os.environ.get("TQ_G11_TRACES_MAX_AGE_DAYS", "30")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 30.0


# ── Tracking state ────────────────────────────────────────────


# Module-level set of context ids we've already started tracing on
# (prevents double-start when the worker calls ensure_tracing_started
# twice). Keyed by id(context) — fine because the lifetime is bounded
# by the session worker thread.
_TRACED_CONTEXTS: "set[int]" = set()
_LOCK = threading.RLock()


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


def _ensure_traces_dir() -> Path:
    d = _traces_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _session_dir(session_id: str) -> Path:
    sub = _ensure_traces_dir() / session_id
    sub.mkdir(parents=True, exist_ok=True)
    return sub


def _validate_within_traces_root(path: Path) -> Path:
    root = Path(os.path.realpath(str(_ensure_traces_dir())))
    cand = Path(os.path.realpath(str(path)))
    try:
        cand.relative_to(root)
    except ValueError:
        raise ValueError(
            f"path is outside TQ_G11_TRACES_DIR ({root}): {path}")
    return cand


def _sweep_old_traces(session_dir: Path) -> int:
    max_age = _max_age_days()
    if max_age <= 0 or not session_dir.is_dir():
        return 0
    threshold = time.time() - (max_age * 86400.0)
    deleted = 0
    for f in session_dir.glob("*.zip"):
        try:
            if f.stat().st_mtime < threshold:
                f.unlink()
                deleted += 1
        except OSError as e:
            log.debug("G11 retention sweep skipped %s: %s", f, e)
    if deleted:
        log.info("G11 retention swept %d trace(s) from %s",
                 deleted, session_dir)
    return deleted


# ── Public API ────────────────────────────────────────────────


def ensure_tracing_started(context: Any) -> bool:
    """Start ``context.tracing`` once. Returns True if tracing is now
    active for this context (or was already active); False on no-op."""
    if not _enabled() or context is None:
        return False
    cid = id(context)
    with _LOCK:
        if cid in _TRACED_CONTEXTS:
            return True
        try:
            context.tracing.start(
                screenshots=True, snapshots=True, sources=False)
            _TRACED_CONTEXTS.add(cid)
        except Exception as e:
            log.warning("G11 tracing.start failed: %s", e)
            return False
    _emit_span("g11.trace_start", {
        "g11.context_id": cid,
    })
    return True


def stop_and_save_trace(context: Any, session_id: str,
                         label: str = "") -> Dict[str, Any]:
    """Stop tracing, save the zip, and restart tracing so the next
    window captures from now. Returns a dict with ``ok``, ``path``,
    ``bytes`` (or ``error``)."""
    t0 = time.time()
    if not _enabled():
        return {"ok": False,
                "error": "G11 disabled (TQ_G11_ENABLED=0)"}
    if context is None:
        return {"ok": False, "error": "no browser context"}
    safe_lbl = _safe_label(label)
    fname_base = (f"{_iso_timestamp()}__{safe_lbl}" if safe_lbl
                  else _iso_timestamp())
    out_path = _session_dir(session_id) / f"{fname_base}.zip"
    try:
        _validate_within_traces_root(out_path)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    cid = id(context)
    try:
        context.tracing.stop(path=str(out_path))
    except Exception as e:
        return {"ok": False, "error": f"tracing.stop failed: {e}"}
    # Best-effort restart so the NEXT export captures a fresh window.
    with _LOCK:
        try:
            context.tracing.start(
                screenshots=True, snapshots=True, sources=False)
            _TRACED_CONTEXTS.add(cid)
        except Exception as e:
            log.warning("G11 tracing restart failed: %s", e)
            _TRACED_CONTEXTS.discard(cid)
    # Opportunistic retention sweep.
    try:
        _sweep_old_traces(_session_dir(session_id))
    except Exception as e:
        log.debug("G11 sweep failed: %s", e)
    try:
        size = out_path.stat().st_size
    except OSError:
        size = 0
    elapsed_ms = int((time.time() - t0) * 1000)
    _emit_span("g11.trace_export", {
        "g11.session_id": session_id[:16],
        "g11.label": safe_lbl,
        "g11.path": str(out_path),
        "g11.bytes": size,
        "g11.elapsed_ms": elapsed_ms,
    })
    log.info("G11 trace_export sid=%s bytes=%d path=%s",
             session_id[:16], size, out_path)
    return {
        "ok": True,
        "path": str(out_path),
        "bytes": size,
        "elapsed_ms": elapsed_ms,
    }


def list_traces(session_id: str = "") -> List[Dict[str, Any]]:
    """Operator visibility: enumerate saved trace zips on disk."""
    out: List[Dict[str, Any]] = []
    root = _ensure_traces_dir()
    if session_id:
        roots = [root / session_id] if (root / session_id).is_dir() else []
    else:
        roots = [d for d in root.iterdir() if d.is_dir()]
    now = time.time()
    for sdir in roots:
        for f in sdir.glob("*.zip"):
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


# ── Test hooks ────────────────────────────────────────────────


def _reset_for_tests() -> None:
    with _LOCK:
        _TRACED_CONTEXTS.clear()
