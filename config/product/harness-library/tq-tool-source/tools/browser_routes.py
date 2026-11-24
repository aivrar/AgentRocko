"""Wave 11.G8 — Network interception (per-session route blocks).

Per-session set of URL patterns the agent has registered. The session
worker calls ``page.context.route(pattern, lambda r: r.abort())`` for
each registered block at session creation, and the route tools
submit closures into the session work_queue for mid-session changes.

Public API:
  - ``register_block(session_id, pattern)``      — submit a URL glob.
  - ``register_unblock(session_id, pattern)``    — remove one.
  - ``list_blocks(session_id)``                  — enumerate.
  - ``apply_blocks_to_context(session_id, ctx)`` — install all
    currently-registered blocks on a freshly-created BrowserContext.
  - ``MANAGED_ROUTES_VERSION``                   — schema marker (== 1).

Env kill-switch ``TQ_G8_ENABLED=0`` makes ``register_block`` a no-op
and ``apply_blocks_to_context`` skip the install.

Pattern format: Playwright glob (``**/ads/**``). Operators wanting
regex pass ``re:<python_regex>`` — the install helper compiles it
to a ``re.compile`` predicate.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Dict, List

log = logging.getLogger("bridge.tools.browser_routes")

MANAGED_ROUTES_VERSION = 1


# ── Env helpers ───────────────────────────────────────────────


def _enabled() -> bool:
    return os.environ.get("TQ_G8_ENABLED", "1") == "1"


def _max_per_session() -> int:
    raw = os.environ.get("TQ_G8_MAX_BLOCKS_PER_SESSION", "50")
    try:
        return max(1, int(raw))
    except ValueError:
        return 50


# ── Registry ──────────────────────────────────────────────────


# {session_id: [pattern_str, ...]}.  Order-preserving list (not set)
# so operators can rely on registration order in tooling.
_BLOCKS: Dict[str, List[str]] = {}
_LOCK = threading.RLock()


def register_block(session_id: str, pattern: str) -> Dict[str, Any]:
    """Add a block pattern to the session. Returns shape:
    ``{"ok": bool, "patterns": [...], "error": "..."}``"""
    if not _enabled():
        return {"ok": False, "error": "G8 disabled (TQ_G8_ENABLED=0)"}
    if not session_id:
        return {"ok": False, "error": "missing session_id"}
    if not pattern:
        return {"ok": False, "error": "missing pattern"}
    with _LOCK:
        cur = _BLOCKS.setdefault(session_id, [])
        if pattern in cur:
            return {"ok": True, "patterns": list(cur),
                    "noop": True, "reason": "already-registered"}
        if len(cur) >= _max_per_session():
            return {"ok": False,
                    "error": (f"per-session block cap "
                              f"({_max_per_session()}) reached; "
                              "unregister stale patterns first")}
        cur.append(pattern)
        snapshot = list(cur)
    _emit_span("g8.route_block", {
        "g8.session_id": session_id[:16],
        "g8.pattern": pattern[:120],
        "g8.total_blocks": len(snapshot),
    })
    log.info("G8 register_block sid=%s pattern=%s total=%d",
             session_id[:16], pattern[:120], len(snapshot))
    return {"ok": True, "patterns": snapshot}


def register_unblock(session_id: str, pattern: str) -> Dict[str, Any]:
    if not session_id or not pattern:
        return {"ok": False, "error": "missing session_id or pattern"}
    with _LOCK:
        cur = _BLOCKS.get(session_id, [])
        if pattern not in cur:
            return {"ok": False, "error": "pattern not registered"}
        cur.remove(pattern)
        snapshot = list(cur)
    log.info("G8 unregister_block sid=%s pattern=%s remaining=%d",
             session_id[:16], pattern[:120], len(snapshot))
    return {"ok": True, "patterns": snapshot}


def list_blocks(session_id: str) -> List[str]:
    if not session_id:
        return []
    with _LOCK:
        return list(_BLOCKS.get(session_id, []))


def _compile_pattern(pattern: str):
    """Translate a stored pattern into a Playwright-route argument.

    Plain string → glob (Playwright's default behavior on str inputs).
    ``re:<expr>`` prefix → compiled regex predicate.
    """
    if pattern.startswith("re:"):
        try:
            rx = re.compile(pattern[3:])
            return rx
        except re.error as e:
            log.warning("G8 invalid regex %r: %s", pattern, e)
            return None
    return pattern


def apply_blocks_to_context(session_id: str, context: Any) -> int:
    """Install all currently-registered blocks on the given Playwright
    BrowserContext. Returns the number of patterns installed.

    Best-effort: failures on individual patterns are logged and skipped.
    """
    if not _enabled() or context is None or not session_id:
        return 0
    with _LOCK:
        patterns = list(_BLOCKS.get(session_id, []))
    installed = 0
    for pat in patterns:
        compiled = _compile_pattern(pat)
        if compiled is None:
            continue
        try:
            context.route(compiled, _abort_handler)
            installed += 1
        except Exception as e:
            log.warning("G8 context.route(%r) failed: %s",
                        pat, e)
    if installed:
        log.info("G8 applied %d block(s) to session=%s context",
                 installed, session_id[:16])
    return installed


def install_block_on_page(page: Any, pattern: str) -> bool:
    """Install a single block on a live page's context. Used by the
    mid-session ``browser_route_block`` tool which submits this as
    a closure to the session worker."""
    if page is None or not pattern:
        return False
    compiled = _compile_pattern(pattern)
    if compiled is None:
        return False
    try:
        page.context.route(compiled, _abort_handler)
        return True
    except Exception as e:
        log.warning("G8 install_block_on_page(%r) failed: %s",
                    pattern, e)
        return False


def uninstall_block_on_page(page: Any, pattern: str) -> bool:
    if page is None or not pattern:
        return False
    compiled = _compile_pattern(pattern)
    if compiled is None:
        return False
    try:
        page.context.unroute(compiled)
        return True
    except Exception as e:
        log.warning("G8 unroute(%r) failed: %s", pattern, e)
        return False


def _abort_handler(route, *args, **kwargs):
    """Default abort handler — Playwright's route.abort() with the
    'failed' reason maps to ERR_FAILED in Chromium. Tools that want
    a different error code can install their own handler instead."""
    try:
        route.abort()
    except Exception as e:
        log.debug("G8 route.abort failed: %s", e)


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
        _BLOCKS.clear()
