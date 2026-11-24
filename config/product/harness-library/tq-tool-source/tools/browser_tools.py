"""Stealth browser automation tools.

Each one-shot tool opens a fresh ephemeral Camoufox session (headful,
humanize, geoip, block_webrtc, BrowserForge fingerprint). Cookies and local
storage do NOT survive across separate one-shot calls — use the explicit
`browser_session_open` / `browser_session_close` lifecycle tools for
multi-step flows where state must persist. Previous per-site persistent
profiles were removed because they corrupted on SIGKILL mid-cleanup.

The tools are deliberately DOM-first:
  browser_browse       — goto + title + visible text + optional screenshot
  browser_screenshot   — stealth full-page capture (alternative to the plain
                         Chromium path in `tools/image_tools.py::screenshot`)
  browser_click        — click by CSS selector or visible text
  browser_fill_form    — fill {label: value} dict and optionally submit
  browser_extract_html — cleaned HTML (scripts/styles/comments stripped)
  browser_layout_inspect — bounded element boxes + computed layout fields

If the policy model (Qwen3.5-35B-A3B via `--mmproj`) can't reliably locate an
element via DOM or visible text, the agent should escalate to pixel-grounded
clicking via the vision path: screenshot → `describe_image` against a
UI-localizer model (Holo2-4B / Holo2-8B in Phase 3B.d). This fallback is
documented in the browser-agent profile, not hard-wired here.

Soft-dep on `camoufox` + `playwright`: tools import at module load time but
only instantiate a browser at call time, so `ImportError` surfaces as a clean
ERROR string rather than crashing the bridge.
"""
from __future__ import annotations

import atexit
import base64
import collections
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Tuple

import yaml

from agent.agent_tools import register_tool

log = logging.getLogger("bridge.tools.browser_tools")


# Per-bridge-run screenshot dir. All browser tools drop their PNGs here,
# so we can reap the whole thing on shutdown and sweep old entries.
# Phase 9.2: the sweep is now performed by the shared ``_shot_reaper``
# daemon instead of piggybacking on session-expiry.
from tools import _shot_reaper
from tools._browser_safe import safe_goto, UnsafeBrowserTarget  # noqa: F401


# ── Wave 0 C2: conditional registration gate ──────────────────
#
# Registering browser tools into the global registry when the stack is
# unusable (camoufox package missing, Firefox binary not fetched,
# playwright absent) creates a UX trap: the agent sees the tools in its
# manifest, tries to call one, gets a "camoufox not installed"
# ImportError at runtime, and wastes steps trying to recover. Better to
# not expose the tools at all in that state and surface the reason via
# the capability banner. ``_browser_stack_available()`` uses a lazy
# import of ``camoufox.pkgman`` only (no browser launch) so the check
# itself is cheap and side-effect-free.
def _browser_stack_available() -> bool:
    """True iff Camoufox + Playwright are usable right now.

    Cheap: imports camoufox.pkgman (pure Python, no subprocess) and
    checks that the patched Firefox binary exists on disk; also verifies
    the playwright package is importable. Returns False on any exception
    so a broken install degrades gracefully rather than crashing the
    bridge at module import time.
    """
    try:
        from camoufox.pkgman import launch_path  # type: ignore
        if not os.path.exists(launch_path()):
            return False
        import playwright  # noqa: F401
        return True
    except Exception:
        return False


_BROWSER_AVAILABLE = _browser_stack_available()


# ── Wave 7.G1: browser V2 feature flag + snapshot budgets ────────────────
#
# `browser_snapshot` (and future G2-G7 tools) only register when
# TQ_BROWSER_V2_ENABLED=1. Off by default during rollout so existing
# profiles see no manifest changes. Rollback = unset and restart.
_V2_ENABLED = os.environ.get("TQ_BROWSER_V2_ENABLED", "0") == "1"

# Snapshot output budgets. Two caps; first hit wins (see _render_ax_tree).
def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


_DEFAULT_SNAPSHOT_MAX_NODES = _env_int("TQ_BROWSER_SNAPSHOT_MAX_NODES", 500)
_SNAPSHOT_MIN_NODES = 50
_SNAPSHOT_HARD_MAX_NODES = 2000
# Numeric refs are namespaced by the active tab's navigation epoch. This keeps
# a ref from page A from silently resolving to an unrelated node that happened
# to receive the same DFS position on page B. The stride exceeds the hard node
# cap, so epochs cannot overlap.
_REF_EPOCH_STRIDE = _SNAPSHOT_HARD_MAX_NODES + 1
_DEFAULT_SNAPSHOT_MAX_OUT_BYTES = _env_int("TQ_BROWSER_SNAPSHOT_MAX_OUT_BYTES", 8192)
_SNAPSHOT_MIN_OUT_BYTES = 1024
_SNAPSHOT_HARD_MAX_OUT_BYTES = 32768
_SNAPSHOT_CANVAS_COVERAGE_THRESHOLD = _env_float(
    "TQ_BROWSER_SNAPSHOT_CANVAS_COVERAGE_THRESHOLD", 0.5)

# Wave 7.G2: primitive tool budgets.
_ACT_LLM_TIMEOUT = _env_int("TQ_BROWSER_ACT_LLM_TIMEOUT", 30)
_ACT_CLICK_TIMEOUT_MS = max(
    1000, min(30000, _env_int("TQ_BROWSER_ACT_CLICK_TIMEOUT_MS", 10000))
)
_EXTRACT_LLM_TIMEOUT = _env_int("TQ_BROWSER_EXTRACT_LLM_TIMEOUT", 45)
_OBSERVE_MAX_CANDIDATES_DEFAULT = _env_int("TQ_BROWSER_OBSERVE_MAX_CANDIDATES", 20)
_OBSERVE_MAX_CANDIDATES_FLOOR = 1
_OBSERVE_MAX_CANDIDATES_CEIL = 100
_LAYOUT_MAX_SELECTORS = 12
_LAYOUT_MAX_SELECTOR_CHARS = 256
_LAYOUT_DEFAULT_MATCHES = 2
_LAYOUT_MAX_MATCHES = 4
_ACT_STALE_REF_RETRY = max(0, min(3, _env_int("TQ_BROWSER_ACT_STALE_REF_RETRY", 1)))

if not _BROWSER_AVAILABLE:
    log.warning(
        "BROWSER stack unavailable — camoufox/playwright missing or "
        "Firefox binary not fetched. Browser tools will NOT register. "
        "To enable: run `bash /opt/app/setup.sh` or manually "
        "`python -m camoufox fetch && python -m playwright install chromium`."
    )
    try:
        from tools import mark_skipped  # pragma: no cover — circular-safe import
        mark_skipped(
            "tools.browser_tools",
            "Camoufox Firefox binary or Playwright package missing — "
            "browser_* tools not available until setup.sh runs successfully.",
        )
    except Exception as _e:  # pragma: no cover
        log.debug("BROWSER could not mark module as skipped: %s", _e)


def _maybe_register(*decorator_args, **decorator_kwargs):
    """Conditional ``@register_tool``.

    When the browser stack is available, behaves exactly like the real
    decorator. When not, returns the decorated function unchanged so
    (a) the module still imports cleanly, (b) internal helpers (e.g.
    ``tools/web_workflow.py``) that reference these function objects
    directly still work, but (c) the tool is NOT visible to the agent
    via the registry.
    """
    def wrap(fn):
        if _BROWSER_AVAILABLE:
            return register_tool(*decorator_args, **decorator_kwargs)(fn)
        return fn
    return wrap


def _maybe_register_v2(*decorator_args, **decorator_kwargs):
    """Wave 7 V2-gated ``@register_tool``.

    Like ``_maybe_register`` but also requires ``TQ_BROWSER_V2_ENABLED=1``.
    When the flag is off, the tool function is returned undecorated so it
    never enters the registry — agents see no manifest change until V2
    is explicitly enabled. Rollback = unset flag and restart bridge.
    """
    def wrap(fn):
        if not _BROWSER_AVAILABLE:
            return fn
        if not _V2_ENABLED:
            log.info("BROWSER V2: %s not registered (TQ_BROWSER_V2_ENABLED!=1)",
                     fn.__name__)
            return fn
        return register_tool(*decorator_args, **decorator_kwargs)(fn)
    return wrap

_SCREENSHOT_DIR = Path(tempfile.mkdtemp(prefix="tq_cam_shots_"))
# Phase 8.1: screenshot retention cap via env. 600s default keeps 10 min
# of screenshots (longer than _SESSION_TTL_SECONDS so the sweep doesn't
# race the session-expiry close). Env: TQ_BROWSER_SCREENSHOT_MAX_AGE.
_SCREENSHOT_MAX_AGE_SECONDS = float(
    os.environ.get("TQ_BROWSER_SCREENSHOT_MAX_AGE", "600"))

_shot_reaper.register_sweep_dir(_SCREENSHOT_DIR, _SCREENSHOT_MAX_AGE_SECONDS)


# Wave 7.G7 — per-bridge downloads directory. Mirrors _SCREENSHOT_DIR:
# tempfile-created at module import, registered with _shot_reaper for
# age-based sweep + atexit cleanup. Per-session subdirs are created
# lazily on first download (see _safe_download_path).
_DOWNLOADS_DIR = Path(tempfile.mkdtemp(prefix="tq_cam_downloads_"))
_DOWNLOADS_MAX_AGE_SECONDS = float(
    os.environ.get("TQ_BROWSER_DOWNLOAD_MAX_AGE", "600"))
_shot_reaper.register_sweep_dir(_DOWNLOADS_DIR, _DOWNLOADS_MAX_AGE_SECONDS)

# Wave 11.G10 — persistent on-disk YAML snapshots. Unlike _SCREENSHOT_DIR /
# _DOWNLOADS_DIR which are ephemeral tempdirs, this lives at a stable
# path so saved snapshots survive bridge restarts. Per-session subdirs
# are created lazily on first save. Retention sweep runs opportunistically
# on each save (no daemon thread).
_BROWSER_SNAPSHOTS_DIR = Path(os.environ.get(
    "TQ_BROWSER_SNAPSHOTS_DIR",
    "/var/lib/tq-bridge/browser_snapshots"))

_SNAPSHOT_LABEL_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")

# Wave 7.G7 — download caps. Per-file and aggregate-per-session limits
# bound disk usage; per-session count caps how many records the handler
# will track before refusing. Timeout default applies when the caller
# passes 0 / blank for browser_downloads_wait's timeout_ms.
_DOWNLOAD_MAX_BYTES = int(os.environ.get(
    "TQ_BROWSER_DOWNLOAD_MAX_BYTES", str(50 * 1024 * 1024)))
_DOWNLOAD_AGGREGATE_MAX_BYTES = int(os.environ.get(
    "TQ_BROWSER_DOWNLOAD_AGGREGATE_MAX_BYTES", str(500 * 1024 * 1024)))
_DOWNLOAD_MAX_PER_SESSION = int(os.environ.get(
    "TQ_BROWSER_DOWNLOAD_MAX_PER_SESSION", "100"))
_DOWNLOAD_WAIT_DEFAULT_TIMEOUT_MS = int(os.environ.get(
    "TQ_BROWSER_DOWNLOAD_WAIT_TIMEOUT_MS", "30000"))


_FILENAME_BAD_CHARS = re.compile(r"[/\\\x00]")


def _sanitize_download_filename(raw: str) -> str:
    """Defensive sanitization of webpage-supplied filename.

    Strips path separators + NUL bytes, refuses dot-prefix (hidden
    files / traversal attempts), and caps length at 200 characters
    preserving the extension when possible. Keeps unicode + spaces +
    hyphens + dots for legitimate filenames.
    """
    name = (raw or "").strip() or "download"
    name = _FILENAME_BAD_CHARS.sub("_", name)
    if name.startswith("."):
        name = "_" + name
    if len(name) > 200:
        base, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) < 20:
            name = base[:200 - len(ext) - 1] + "." + ext
        else:
            name = name[:200]
    return name


def _safe_download_path(session_id: str, suggested_filename: str) -> Path:
    """Resolve a session-scoped download path under _DOWNLOADS_DIR.

    Creates the per-session subdirectory on demand. Resolves filename
    collisions by appending a monotonic ``_<N>`` suffix before the
    extension. Final path is containment-checked via
    ``os.path.commonpath`` (same pattern as
    ``locate_element_in_screenshot``) to defeat symlink traversal.
    """
    sess_dir = _DOWNLOADS_DIR / session_id
    sess_dir.mkdir(parents=True, exist_ok=True)
    name = _sanitize_download_filename(suggested_filename)
    candidate = sess_dir / name
    counter = 1
    while candidate.exists():
        base, dot, ext = name.rpartition(".")
        if dot:
            candidate = sess_dir / f"{base}_{counter}.{ext}"
        else:
            candidate = sess_dir / f"{name}_{counter}"
        counter += 1
        if counter > 1000:
            raise RuntimeError(
                f"too many filename collisions for "
                f"{suggested_filename!r} under {sess_dir}")
    real = os.path.realpath(str(candidate))
    root = os.path.realpath(str(_DOWNLOADS_DIR))
    if os.path.commonpath([real, root]) != root:
        raise RuntimeError(
            f"download path escapes root: {candidate} not under {_DOWNLOADS_DIR}")
    return candidate


def _new_screenshot_path(tag: str = "shot") -> str:
    """Return a fresh path inside _SCREENSHOT_DIR. Does not create the file;
    the caller (page.screenshot) does that. Using an explicit path instead
    of tempfile.mkstemp avoids leaving zero-byte files behind when the
    screenshot call itself fails."""
    return str(_SCREENSHOT_DIR /
               f"{tag}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.png")


def _canvas_screenshot_path(session_id: str) -> str:
    """Return one stable, non-identifying Canvas image path per session.

    Reusing the path lets Canvas reload the current frame after each action
    instead of accumulating a trail of expired screenshot filenames. The
    digest also keeps model-supplied session text out of the filesystem path.
    """
    digest = hashlib.sha256(str(session_id or "").encode("utf-8")).hexdigest()[:16]
    return str(_SCREENSHOT_DIR / f"canvas_{digest}.png")


def _first_with_warn(locator, sel_desc: str):
    """Phase 7.5.7: return ``locator.first`` but log a WARNING if the
    underlying locator matches more than one element. Selecting
    ``.first`` on an ambiguous selector silently ignored 2+ matches
    before; operators now see the ambiguity in the bridge log and
    can pick a tighter selector.

    The count()/comparison is wrapped defensively because test stubs
    may return mock objects whose ``.count()`` yields another mock
    (not an int) — we'd rather skip the warning than 500 the caller
    over a diagnostic log line.
    """
    try:
        n = locator.count()
        if isinstance(n, int) and n > 1:
            log.warning(
                "BROWSER locator ambiguous sel=%r matched %d elements; using first",
                sel_desc, n,
            )
    except Exception:
        pass
    return locator.first


def _safe_screenshot(page, target_path: str, full_page: bool = True) -> None:
    """Phase 7.5.5: atomic screenshot. Write the PNG to a sibling
    tempfile then ``os.replace`` into the target path so a concurrent
    reader can never observe a partially-written file. On Windows
    ``os.replace`` is atomic for same-volume renames.

    Publish the completed capture to the recent-artifact scope here, at the
    trusted browser producer boundary. This happens before the browser tool
    returns and therefore before its ``ToolResultEvent`` can make the UI issue
    artifact inspect/fetch requests.
    """
    target = Path(target_path)
    # NamedTemporaryFile with delete=False returns an open handle we
    # immediately close so Playwright can write to the path.
    tf = tempfile.NamedTemporaryFile(
        prefix=".tmp_" + target.stem + "_",
        suffix=".png",
        dir=str(target.parent),
        delete=False,
    )
    tmp_path = tf.name
    tf.close()
    try:
        page.screenshot(path=tmp_path, full_page=full_page)
        os.replace(tmp_path, target_path)
        from tools.builtin import _remember_recent_agent_artifact_path
        _remember_recent_agent_artifact_path(target_path)
    except Exception:
        # If screenshot or rename failed, clean up the tempfile so we
        # don't leave .tmp_* debris in the shot dir.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _png_dimensions(path: str | Path) -> tuple[int, int]:
    """Read intrinsic PNG dimensions without an optional image library."""
    try:
        with Path(path).open("rb") as handle:
            header = handle.read(24)
        if (
            len(header) == 24
            and header[:8] == b"\x89PNG\r\n\x1a\n"
            and header[12:16] == b"IHDR"
        ):
            width = int.from_bytes(header[16:20], "big")
            height = int.from_bytes(header[20:24], "big")
            if width > 0 and height > 0:
                return width, height
    except (OSError, TypeError, ValueError):
        pass
    return 0, 0


def _sweep_expired_screenshots() -> None:
    """Phase 9.2: thin back-compat shim. The screenshot sweep is performed
    periodically by the shared ``_shot_reaper`` daemon; this helper still
    triggers a one-shot sweep for test harnesses that used to call it
    directly, and for any caller that wants to accelerate cleanup (e.g.
    after a large batch of screenshots). The daemon continues to tick on
    its own cadence regardless."""
    _shot_reaper.sweep_dir(_SCREENSHOT_DIR, _SCREENSHOT_MAX_AGE_SECONDS)


# Default per-call output caps. INTENTIONALLY conservative because small
# LLMs (8k–16k ctx) accumulate tool results in the ReAct history and
# overflow context fast. Large-context agents (Claude, GPT-4, Qwen-32k+)
# can override per-call via the `max_text_chars` and `max_links` kwargs
# on browser_browse, browser_fill_form, and browser_extract_html.
#
# Phase 8.1: env-overridable for agents that routinely run a larger model
# and want a higher default without passing kwargs on every call.
_DEFAULT_MAX_TEXT_CHARS = int(os.environ.get("TQ_BROWSER_DEFAULT_MAX_TEXT", "3000"))
_DEFAULT_MAX_LINKS = int(os.environ.get("TQ_BROWSER_DEFAULT_MAX_LINKS", "40"))
# Hard ceiling: even an agent with infinite context shouldn't pull more
# than this in a single tool call (saves us from dumping a 5 MB page text
# into a multi-megabyte chat history). Also env-overridable.
_HARD_MAX_TEXT_CHARS = int(os.environ.get("TQ_BROWSER_HARD_MAX_TEXT", "200000"))
_HARD_MAX_LINKS = int(os.environ.get("TQ_BROWSER_HARD_MAX_LINKS", "500"))

# Phase 7.5: page.goto's wait_until default. ``networkidle`` is frequently
# the wrong choice on modern sites — analytics beacons and long-poll
# sockets keep the network "busy" long after the content has rendered, so
# the call times out even though the DOM is ready. ``domcontentloaded``
# returns as soon as the parser is done and the agent can extract
# content; callers that genuinely need full network settle (SPA with
# lazy-loaded data) can override via env.
_DEFAULT_WAIT_UNTIL = os.environ.get("TQ_BROWSER_WAIT_UNTIL", "domcontentloaded")
_VALID_WAIT_UNTIL = ("load", "domcontentloaded", "networkidle", "commit")


def _format_error(tool: str, e: Exception) -> str:
    log.error("BROWSER %s failed: %s", tool, e, exc_info=True)
    return f"ERROR: {tool} failed: {e}"


def _managed_preview_private_allowed(url: str) -> bool:
    """Allow only an exact ready preview origin owned by this turn.

    Public browser navigation remains protected by ``check_url_safety``.  The
    one exception mirrors the native CLI browser bridge: a running managed
    operation may open the exact URL returned by its own bounded preview
    launcher. Normal application paths on that exact origin are allowed;
    arbitrary private hosts, ports, queries, and stale previews remain
    rejected.
    """
    if not str(url or "").strip():
        return False
    try:
        from agent.agent_context import get_browser_grant
        from remote_api.agent_runtimes import _is_owned_workspace_preview_url

        grant = get_browser_grant()
        return bool(
            grant is not None
            and getattr(grant, "browser_authorized", False)
            and _is_owned_workspace_preview_url(grant, str(url))
        )
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        return False


def _current_managed_browser_grant():
    """Return the request-local browser grant without making it mandatory."""
    try:
        from agent.agent_context import get_browser_grant

        grant = get_browser_grant()
        if grant is not None and getattr(grant, "browser_authorized", False):
            return grant
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return None


def _current_browser_lifecycle_grant():
    """Return any request-local grant for session ownership cleanup.

    Ordinary hosted chat turns intentionally do not receive delegated browser
    authority, but a profile may still expose TQ's direct browser tools. Those
    sessions must still be attached to the turn so the existing grant teardown
    can close them. This helper grants no browsing capability; it only records
    resources already opened by an authorized tool call.
    """
    try:
        from agent.agent_context import get_delegation_grant

        grant = get_delegation_grant()
        if grant is not None and not getattr(grant, "closed", False):
            return grant
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return None


def _track_managed_browser_session(session_id: str) -> None:
    """Attach a hosted-harness browser session to its managed turn."""
    grant = _current_browser_lifecycle_grant()
    if grant is None:
        return
    with grant.lock:
        grant.browser_session_ids.add(session_id)


def _track_shared_browser_session(session_id: str) -> bool:
    """Mark an auto-opened browser session as canvas-persistent for this grant."""
    grant = _current_browser_lifecycle_grant()
    if grant is None:
        return False
    with grant.lock:
        if session_id not in grant.browser_session_ids:
            return False
        canvas_sessions = getattr(grant, "browser_canvas_session_ids", None)
        if canvas_sessions is None:
            return False
        canvas_sessions.add(session_id)
        return True


def _associate_managed_preview_session(session_id: str, url: str) -> None:
    """Tie one managed session to the exact preview origin it is opening."""
    if not session_id or not url:
        return
    grant = _current_managed_browser_grant()
    if grant is None:
        return
    from remote_api.agent_runtimes import _owned_workspace_preview_id

    preview_id = _owned_workspace_preview_id(grant, url)
    if not preview_id:
        return
    with grant.lock:
        if session_id in grant.browser_session_ids:
            grant.browser_preview_sessions[session_id] = preview_id


def _forget_managed_browser_session(session_id: str) -> None:
    grant = _current_browser_lifecycle_grant()
    if grant is None:
        return
    with grant.lock:
        grant.browser_session_ids.discard(session_id)
        canvas_sessions = getattr(grant, "browser_canvas_session_ids", None)
        if canvas_sessions is not None:
            canvas_sessions.discard(session_id)
        grant.browser_preview_sessions.pop(session_id, None)


def clean_session_id(session_id: str) -> str:
    """Small LLMs occasionally append stray characters to session_ids
    (trailing comma+space is the most common glitch observed). Strip the
    usual suspects before looking up the session so the id matches."""
    if not session_id:
        return ""
    return session_id.strip().strip(",").strip()


def coerce_bool(value: Any, default: bool = True) -> bool:
    """Parse a tool-arg that should be a bool but may arrive as a string.

    JSON-correct bools pass through unchanged. String forms from small LLMs
    (``'false'``, ``'False'``, ``'0'``, ``'no'``, etc.) are normalized. The
    default applies to ``None`` or empty strings so omitted args keep their
    documented default.
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("", "null", "none"):
            return default
        if s in ("false", "0", "no", "n", "off"):
            return False
        if s in ("true", "1", "yes", "y", "on"):
            return True
        return default
    return default


_EXTRACT_LINKS_JS = (
    "(opts) => { "
    "  const maxLinks = typeof opts === 'number' ? opts "
    "    : Number((opts && opts.maxLinks) || 0); "
    "  const includeExternal = !!(opts && typeof opts === 'object' "
    "    && opts.includeExternal); "
    "  const out = []; const seen = new Set(); "
    "  const origin = location.origin; "
    "  for (const a of document.querySelectorAll('a[href]')) { "
    "    try { const u = new URL(a.getAttribute('href'), location.href); "
    "      const sameOrigin = u.origin === origin; "
    "      if (!sameOrigin) { "
    "        if (!includeExternal) continue; "
    "        if (u.protocol !== 'http:' && u.protocol !== 'https:') continue; "
    "      } "
    "      const href = sameOrigin ? (u.pathname + u.search) : u.href; "
    "      if (seen.has(href)) continue; seen.add(href); "
    "      const txt = (a.innerText || a.textContent || '').trim().replace(/\\s+/g,' ').slice(0,60); "
    "      if (!txt) continue; "
    "      out.push({text: txt, href: href}); "
    "      if (out.length >= maxLinks) break; "
    "    } catch (e) { continue; } "
    "  } return out; "
    "}"
)


def _safe_extract_links(
    page,
    max_links: int = _DEFAULT_MAX_LINKS,
    include_external_links: bool = False,
) -> list:
    """Run the link-extraction JS on a Playwright page, swallowing errors.
    Returns [] on any failure so callers can always include a `links` field.
    The JS-side cap matches max_links so we don't extract more than needed.
    Default export stays same-origin path+query. Opt-in adds off-origin
    http(s) hrefs as absolute URLs for callers such as web search."""
    try:
        result = page.evaluate(_EXTRACT_LINKS_JS, {
            "maxLinks": max_links,
            "includeExternal": bool(include_external_links),
        }) or []
    except Exception:
        return []
    # The link-extraction JS must return a list of link dicts. A malformed
    # evaluation result (e.g. body text or a scalar) must never leak into
    # the `links` field, so coerce non-lists to [].
    if not isinstance(result, list):
        return []
    return result[:max_links] if max_links > 0 else result


def _coerce_int(value: Any, default: int, lo: int, hi: int) -> int:
    """Parse an int kwarg that may arrive as a string from the agent's
    tool-call serializer. Clamps to [lo, hi] so a runaway LLM can't ask
    for a 10 MB text dump or a billion-link list."""
    try:
        n = int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        n = default
    if n < lo:
        n = lo
    if n > hi:
        n = hi
    return n


def _collapse_whitespace(text: str, max_chars: int) -> tuple[str, bool]:
    """Tighten page text: collapse runs of blank lines, trim per-line
    whitespace, then truncate to max_chars. Returns (text, truncated_flag).

    Page innerText from modern sites is bloated with empty lines from
    flex/grid layout — stripping those gets us 2–3× more content in the
    same char budget without losing information the agent needs.
    """
    if not text:
        return "", False
    lines_out: list[str] = []
    blank_run = 0
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            blank_run += 1
            if blank_run > 1:
                continue
            lines_out.append("")
        else:
            blank_run = 0
            lines_out.append(stripped)
    collapsed = "\n".join(lines_out)
    if len(collapsed) <= max_chars:
        return collapsed, False
    return collapsed[:max_chars], True


def _open_browser_session():
    """Import-safe entry into the Camoufox session context manager.
    Raises RuntimeError if Camoufox / playwright isn't installed.

    Always uses a fresh ephemeral profile. Per-site persistent profiles
    were removed because they corrupt when the bridge is killed
    mid-Camoufox-cleanup (SIGKILL), leaving tofu-box rendering. Re-enable
    when there's a profile-corruption recovery path."""
    from agent.browser_launcher import camoufox_browser
    return camoufox_browser(persist_profile_for=None)


# ─────────────────────────────────────────────────────────────────────
# Wave 7.G1: accessibility-tree snapshot
#
# `browser_snapshot` captures a compact ax-tree with injected numeric
# refs (data-tq-ref="N"). Agents chain follow-up actions (G2) by passing
# the ref; the locator resolves to [data-tq-ref="N"]. Refs survive
# in-page re-layout but are cleared on framenavigated.
# ─────────────────────────────────────────────────────────────────────

# Interactive ARIA roles that emit refs. Order matters only for readability.
_INTERACTIVE_ROLES = (
    "button", "link", "textbox", "checkbox", "radio", "combobox",
    "menuitem", "menuitemcheckbox", "menuitemradio", "tab", "switch",
    "slider", "searchbox", "option", "spinbutton",
)
_INTERACTIVE_ROLES_SET = frozenset(_INTERACTIVE_ROLES)

# ARIA landmarks — included for structural context.
_LANDMARK_ROLES = (
    "main", "navigation", "banner", "contentinfo", "complementary",
    "search", "form", "region",
)
_LANDMARK_ROLES_SET = frozenset(_LANDMARK_ROLES)


# The JS walker. Takes one arg (opts dict) and returns a JSON-serializable
# result describing the ax-tree + viewport + canvas coverage. Self-invoking
# function; no string interpolation of opts (passed via page.evaluate arg).
_AX_SNAPSHOT_JS = r"""
(opts) => {
  const INTERACTIVE = new Set(opts.interactiveRoles || []);
  const LANDMARK = new Set(opts.landmarkRoles || []);
  const HEADING_TAGS = new Set(['H1','H2','H3','H4','H5','H6']);
  const TEXTBOX_INPUT_TYPES = new Set([
    'text','email','password','tel','url',
    'date','time','datetime-local','month','week']);
  const maxNodes = (opts.maxNodes && opts.maxNodes > 0) ? opts.maxNodes : 500;
  const includeText = !!opts.includeText;
  const includeIframes = !!opts.includeIframes;
  const refBase = Math.max(0, Number(opts.refBase) || 0);

  function implicitRole(el) {
    const tag = el.tagName;
    if (tag === 'BUTTON') return 'button';
    if (tag === 'A' && el.hasAttribute('href')) return 'link';
    if (tag === 'INPUT') {
      const t = ((el.getAttribute('type') || 'text')).toLowerCase();
      if (t === 'search') return 'searchbox';
      if (t === 'number') return 'spinbutton';
      if (TEXTBOX_INPUT_TYPES.has(t)) return 'textbox';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'submit' || t === 'button' || t === 'reset' || t === 'file') return 'button';
      if (t === 'range') return 'slider';
      return 'textbox';
    }
    if (tag === 'SELECT') return 'combobox';
    if (tag === 'TEXTAREA') return 'textbox';
    if (tag === 'MAIN') return 'main';
    if (tag === 'NAV') return 'navigation';
    if (tag === 'HEADER') return 'banner';
    if (tag === 'FOOTER') return 'contentinfo';
    if (tag === 'ASIDE') return 'complementary';
    if (tag === 'FORM') return 'form';
    if (HEADING_TAGS.has(tag)) return 'heading';
    return '';
  }

  function getRole(el) {
    try {
      const r = el.role;
      if (r && typeof r === 'string' && r.length > 0) return r.toLowerCase();
    } catch (e) {}
    const explicit = el.getAttribute && el.getAttribute('role');
    if (explicit) return explicit.toLowerCase();
    return implicitRole(el);
  }

  function getAccessibleName(el) {
    // WAI-ARIA precedence: labelledby > label > associated <label> >
    // wrapping <label> > placeholder > alt > text content.
    try {
      const lblBy = el.getAttribute('aria-labelledby');
      if (lblBy) {
        const names = [];
        const ids = lblBy.split(/\s+/);
        for (let i = 0; i < ids.length; i++) {
          const ref = document.getElementById(ids[i]);
          if (ref) {
            const t = (ref.textContent || '').trim().replace(/\s+/g, ' ');
            if (t) names.push(t);
          }
        }
        if (names.length) return names.join(' ').slice(0, 200);
      }
    } catch (e) {}
    try {
      const lbl = el.getAttribute('aria-label');
      if (lbl) {
        const t = lbl.trim();
        if (t) return t.slice(0, 200);
      }
    } catch (e) {}
    try {
      if (el.id) {
        const esc = (typeof CSS !== 'undefined' && CSS.escape) ?
                    CSS.escape(el.id) : el.id.replace(/"/g, '\\"');
        const lfor = document.querySelector('label[for="' + esc + '"]');
        if (lfor) {
          const t = (lfor.textContent || '').trim().replace(/\s+/g, ' ');
          if (t) return t.slice(0, 200);
        }
      }
    } catch (e) {}
    try {
      let p = el.parentElement;
      while (p && p !== document.body) {
        if (p.tagName === 'LABEL') {
          const t = (p.textContent || '').trim().replace(/\s+/g, ' ');
          if (t) return t.slice(0, 200);
          break;
        }
        p = p.parentElement;
      }
    } catch (e) {}
    try {
      const ph = el.getAttribute('placeholder');
      if (ph) {
        const t = ph.trim();
        if (t) return t.slice(0, 200);
      }
    } catch (e) {}
    try {
      const alt = el.getAttribute('alt');
      if (alt) {
        const t = alt.trim();
        if (t) return t.slice(0, 200);
      }
    } catch (e) {}
    const txt = (el.textContent || '').trim().replace(/\s+/g, ' ');
    return txt.slice(0, 200);
  }

  function isHidden(el) {
    try {
      if (el.getAttribute && el.getAttribute('aria-hidden') === 'true') return true;
      const cs = window.getComputedStyle(el);
      if (!cs) return false;
      if (cs.display === 'none') return true;
      if (cs.visibility === 'hidden') return true;
      // offsetParent null ⇒ hidden (except for body/html and fixed/sticky).
      if (el.offsetParent === null) {
        if (cs.position !== 'fixed' && cs.position !== 'sticky'
            && el.tagName !== 'BODY' && el.tagName !== 'HTML') {
          return true;
        }
      }
    } catch (e) {}
    return false;
  }

  function isTextLeafCandidate(el) {
    if (!includeText) return false;
    const tag = el.tagName;
    if (tag !== 'P' && tag !== 'LI' && tag !== 'DT'
        && tag !== 'DD' && tag !== 'BLOCKQUOTE') return false;
    // Only emit as text-leaf when it has no element children that would
    // themselves emit. Simple heuristic: no child elements at all.
    return !el.children || el.children.length === 0;
  }

  const nodes = [];
  let refCounter = refBase;
  let emittedRefCount = 0;
  let frameCounter = 0;
  let canvasArea = 0;
  let interactiveCount = 0;
  const viewportW = window.innerWidth || (document.documentElement && document.documentElement.clientWidth) || 0;
  const viewportH = window.innerHeight || (document.documentElement && document.documentElement.clientHeight) || 0;
  const viewportArea = Math.max(1, viewportW * viewportH);
  let truncated = false;

  function tagCanvasOrSvg(el) {
    const tag = el.tagName;
    if (tag !== 'CANVAS' && tag !== 'SVG') return;
    try {
      const r = el.getBoundingClientRect();
      if (r && r.width > 0 && r.height > 0) {
        canvasArea += r.width * r.height;
      }
    } catch (e) {}
  }

  function walk(el, emittedDepth, frameIdx) {
    if (truncated) return;
    if (nodes.length >= maxNodes) { truncated = true; return; }
    if (!el || el.nodeType !== 1) return;
    if (isHidden(el)) return;

    tagCanvasOrSvg(el);

    const tag = el.tagName;
    const role = getRole(el);
    let emit = false;
    let kind = '';
    if (role && INTERACTIVE.has(role)) {
      emit = true; kind = 'interactive'; interactiveCount++;
    } else if (role && LANDMARK.has(role)) {
      emit = true; kind = 'landmark';
    } else if (role === 'heading' || HEADING_TAGS.has(tag)) {
      emit = true; kind = 'heading';
    } else if (isTextLeafCandidate(el)) {
      emit = true; kind = 'text';
    }

    let nextDepth = emittedDepth;
    if (emit) {
      refCounter++;
      emittedRefCount++;
      try {
        el.setAttribute('data-tq-ref', String(refCounter));
      } catch (e) {}
      const name = getAccessibleName(el);
      const node = {
        ref: refCounter,
        role: role || tag.toLowerCase(),
        name: name,
        depth: emittedDepth,
        kind: kind
      };
      if (role === 'link') {
        try {
          const rawHref = el.getAttribute('href') || '';
          if (rawHref) node.href = new URL(rawHref, document.baseURI).href.slice(0, 500);
        } catch (e) {}
      }
      if (frameIdx > 0) node.frame = frameIdx;
      if (kind === 'text') node.text = name;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
        try {
          const inputType = tag === 'INPUT'
            ? ((el.getAttribute('type') || 'text')).toLowerCase() : '';
          if (inputType === 'checkbox' || inputType === 'radio') {
            node.checked = !!el.checked;
          } else {
            const v = el.value;
            if (v && String(v).length > 0) node.value = String(v).slice(0, 200);
          }
          if (el.disabled || el.getAttribute('aria-disabled') === 'true') {
            node.disabled = true;
          }
        } catch (e) {}
      }
      nodes.push(node);
      nextDepth = emittedDepth + 1;
    }

    // Children
    if (el.children) {
      for (let i = 0; i < el.children.length; i++) {
        walk(el.children[i], nextDepth, frameIdx);
        if (truncated) break;
      }
    }

    // Same-origin iframe descent (opt-in). Wave 7.G2: tag each iframe
    // with data-tq-iframe="N" matching the incremented frameIdx so
    // Python-side _resolve_ref can construct a Playwright frame_locator
    // for refs emitted inside this frame.
    if (includeIframes && tag === 'IFRAME') {
      let doc = null;
      try { doc = el.contentDocument; } catch (e) { doc = null; }
      if (doc && doc.body) {
        const childFrameIdx = ++frameCounter;
        try { el.setAttribute('data-tq-iframe', String(childFrameIdx)); } catch (e) {}
        try {
          walk(doc.body, nextDepth, childFrameIdx);
        } catch (e) {
          nodes.push({
            ref: 0, role: '_comment',
            name: 'frame error: ' + String(e).slice(0, 120),
            depth: nextDepth, kind: 'comment'
          });
        }
      } else {
        // Cross-origin frame — access denied.
        nodes.push({
          ref: 0, role: '_comment',
          name: 'cross-origin frame skipped: src=' +
                (el.getAttribute && (el.getAttribute('src') || '')).slice(0, 120),
          depth: nextDepth, kind: 'comment'
        });
      }
    }
  }

  try {
    if (document.body) walk(document.body, 0, 0);
  } catch (e) {
    return {
      nodes: [], viewportWidth: viewportW, viewportHeight: viewportH,
      canvasCoverage: 0, totalWalked: 0, truncated: false,
      interactiveCount: 0, error: String(e)
    };
  }

  return {
    nodes: nodes,
    viewportWidth: viewportW,
    viewportHeight: viewportH,
    canvasCoverage: Math.min(1, canvasArea / viewportArea),
    totalWalked: emittedRefCount,
    truncated: truncated,
    interactiveCount: interactiveCount
  };
}
"""


def _escape_name(name: str) -> str:
    """Escape double-quotes + backslashes for inclusion in a snapshot line."""
    if not name:
        return ""
    return name.replace("\\", "\\\\").replace('"', '\\"')


def _render_ax_tree(
    nodes: List[dict], include_text: bool = False,
    max_out_bytes: int = 8192,
) -> Tuple[str, bool, int]:
    """Render the JS ax-tree walker output as a flat indented text.

    Lines:
      ``[ref] role "name"``                   (interactive / landmark / heading)
      ``[ref] text "text content"``           (when include_text)
      ``# comment``                            (cross-origin frame skip, etc.)

    Uses a 2-space indent per emitted depth level. Frame refs display as
    ``F<idx>.<ref>`` when the node has a ``frame`` > 0.

    Returns ``(snapshot_text, truncated, emitted_count)``. ``truncated`` is
    True if ``max_out_bytes`` was reached before all nodes were emitted.
    """
    if not nodes:
        return "", False, 0
    lines: List[str] = []
    running_bytes = 0
    emitted = 0
    truncated = False
    for node in nodes:
        kind = node.get("kind", "")
        depth = int(node.get("depth", 0))
        indent = "  " * max(0, depth)
        if kind == "comment":
            line = indent + "# " + str(node.get("name", ""))
        else:
            frame = node.get("frame", 0) or 0
            ref = node.get("ref", 0)
            ref_label = f"F{frame}.{ref}" if frame > 0 else str(ref)
            role = str(node.get("role", ""))
            name = _escape_name(str(node.get("name", "")))
            if kind == "text":
                line = f'{indent}[{ref_label}] text "{name}"'
            else:
                if name:
                    line = f'{indent}[{ref_label}] {role} "{name}"'
                else:
                    line = f'{indent}[{ref_label}] {role}'
            val = node.get("value")
            if val:
                line = line + f' value="{_escape_name(str(val))}"'
            if "checked" in node:
                line = line + f' checked={str(bool(node.get("checked"))).lower()}'
            if node.get("disabled") is True:
                line = line + " disabled=true"
            href = node.get("href")
            if href:
                line = line + f' href="{_escape_name(str(href))}"'
        b = len(line.encode("utf-8")) + 1  # +1 for newline
        if running_bytes + b > max_out_bytes:
            truncated = True
            break
        lines.append(line)
        running_bytes += b
        if kind != "comment":
            emitted += 1
    return "\n".join(lines), truncated, emitted


def _compute_snapshot_hash(nodes: List[dict]) -> str:
    """sha256 over (ref, role, name, href) DFS tuples. Excludes volatile fields
    (``value``, timestamps, ``focused``, anything not in the tuple). The
    result is stable across pure value changes (typing into an input does
    not rehash) but changes when structure, roles, names, or link destinations
    change.

    Return format: ``sha256:<first 16 hex chars>``.
    """
    h = hashlib.sha256()
    for node in nodes or ():
        # Skip comments (cross-origin frame markers, errors) — they'd
        # destabilize the hash based on error-string formatting.
        if node.get("kind") == "comment":
            continue
        ref = int(node.get("ref", 0))
        role = str(node.get("role", ""))
        name = str(node.get("name", ""))
        href = str(node.get("href", ""))
        frame = int(node.get("frame", 0) or 0)
        h.update(
            f"{frame}\t{ref}\t{role}\t{name}\t{href}\n".encode("utf-8")
        )
    return "sha256:" + h.hexdigest()[:16]


def _detect_vision_hint(
    viewport_w: int, viewport_h: int,
    canvas_coverage: float, interactive_count: int,
) -> Tuple[bool, str]:
    """Heuristic decision on whether the ax-tree is too sparse to drive
    from DOM alone — suggests G4 will want to escalate to UI-TARS vision.

    Fires ``True`` only when BOTH conditions are met:
      1. canvas/svg covers >= TQ_BROWSER_SNAPSHOT_CANVAS_COVERAGE_THRESHOLD
         of the viewport, AND
      2. interactive node count < 3.

    This two-and avoids false positives on pages with SVG icons (high
    canvas_coverage) that are genuinely form-driven (high interactive).
    """
    if viewport_w <= 0 or viewport_h <= 0:
        # Headless pages with 0 viewport — not enough signal; be conservative.
        return False, ""
    coverage_pct = canvas_coverage * 100.0
    if canvas_coverage >= _SNAPSHOT_CANVAS_COVERAGE_THRESHOLD and interactive_count < 3:
        return True, (
            f"canvas/svg covers {coverage_pct:.0f}% of viewport; "
            f"only {interactive_count} interactive element(s) — "
            f"consider screenshot + ui_localization"
        )
    return False, ""


# ─────────────────────────────────────────────────────────────────────
# Persistent browser sessions
#
# Real-world multi-step flows (login, CSRF-protected forms, multi-page
# checkout) die if every tool call opens a fresh Camoufox, because each
# new browser starts with an empty cookie jar and a new server-side
# session. The fix is a module-level registry of long-lived sessions
# keyed by an opaque session_id. Any browser_* tool can accept an
# optional session_id and reuse the same Playwright page across calls.
#
# Lifecycle:
#   browser_session_open() → {session_id}
#   browser_browse(url=..., session_id=sid)     # loads in the live session
#   browser_fill_form(fields=..., session_id=sid)   # same cookie jar
#   browser_click(target="submit", session_id=sid)  # same CSRF token
#   browser_session_close(session_id=sid)       # explicit teardown
#
# Idle sessions auto-expire after _SESSION_TTL_SECONDS to prevent leaks
# if the agent forgets to call close. The sweeper runs lazily on every
# get_session call — no background thread.
#
# Thread affinity model: Playwright's sync API pins page/browser/context
# objects to the OS thread that created them. The bridge HTTP server is
# thread-pooled, so two requests on the same session_id from different
# requests can land on different threads — and Playwright raises a
# "thread switching" error. The fix is a dedicated worker thread per
# session that owns the browser/page exclusively. Tools dispatch work
# to the worker via a queue and wait for the result.
# ─────────────────────────────────────────────────────────────────────

# Phase 8.1: browser session caps via env.
#   TQ_BROWSER_SESSION_TTL   — idle expiry in seconds (default 300).
#   TQ_BROWSER_MAX_SESSIONS  — concurrent browser session cap
#                              (default 10). Each session owns a
#                              Camoufox process, so the cap bounds RSS.
_SESSION_TTL_SECONDS = float(os.environ.get("TQ_BROWSER_SESSION_TTL", "300"))
_MAX_SESSIONS = int(os.environ.get("TQ_BROWSER_MAX_SESSIONS", "10"))
# Wave 7.G6 — per-session tab cap. Each tab holds a Playwright Page
# (~1-2 MB) + its DOM state. The default keeps memory bounded for typical
# comparison-shopping / ref-lookup agents; operators can raise via env.
_MAX_TABS_PER_SESSION = int(os.environ.get("TQ_BROWSER_MAX_TABS_PER_SESSION", "8"))
_sessions_lock = threading.Lock()


@dataclass
class _BrowserSession:
    """A long-lived Camoufox session pinned to its own worker thread.

    The thread owns the playwright/browser/page objects exclusively. Tool
    calls submit a callable + the destination thread runs it on the page.

    ``browser_pids`` (Phase 12 / audit 2026-04-19): PIDs of browser
    processes this session launched. Populated during worker startup by
    diffing child-process set before vs after ``camoufox_browser()``.
    The orphan reaper uses this list to kill by PID instead of the old
    pattern of "SIGKILL any child whose name contains firefox/camoufox,"
    which could kill an unrelated browser from another session.

    ``pid_identities`` (Tier 6b / T6b-2): at launch time we record
    ``(pid, create_time, process_name)`` for each PID. PIDs get
    recycled — a PID the OS handed to this Camoufox process at open
    time may, seconds later, belong to a completely unrelated service.
    Before the orphan reaper kills, it verifies that psutil's
    current ``create_time`` and ``name`` still match what we recorded.
    Mismatch → skip the kill.
    """
    session_id: str
    thread: threading.Thread
    work_queue: queue.Queue
    shutdown_event: threading.Event
    created_at: float
    last_used: float
    browser_pids: List[int] = field(default_factory=list)
    pid_identities: List[tuple] = field(default_factory=list)
    # Wave 7.G1: session-scoped ax-tree ref registry.
    # Populated by browser_snapshot: {ref: {role, name, frame?}}.
    # Cleared by the page's framenavigated handler when the main frame
    # navigates. G2's browser_act consumes this to resolve ref → locator.
    ax_refs: Dict[int, dict] = field(default_factory=dict)
    # Shared worker-owned navigation epoch state. Numeric refs are based on
    # active_epoch so stale refs cannot collide after a page navigation.
    ref_state: Dict[str, int] = field(default_factory=lambda: {
        "counter": 0, "active_epoch": 0,
    })
    # Wave 7.G7: session-scoped download queue + arrival event.
    # The per-tab download handler puts records on downloads_q and
    # sets downloads_event. browser_downloads_wait drains + clears.
    # downloads_total_bytes tracks the aggregate-cap budget.
    # downloads_seen_count tracks lifetime records (success + refused).
    downloads_q: "queue.Queue" = field(default_factory=queue.Queue)
    downloads_event: threading.Event = field(default_factory=threading.Event)
    downloads_total_bytes: int = 0
    downloads_seen_count: int = 0


_SESSIONS: Dict[str, _BrowserSession] = {}
# Tier 6b (T6b-2): session IDs that have reserved a slot in _SESSIONS'
# ``_MAX_SESSIONS`` budget but whose ``_BrowserSession`` record has not
# yet been inserted (launch in progress). The cap check counts
# reservations so two concurrent opens can't both pass the cap check
# and then each insert past _MAX_SESSIONS. Cleared on successful
# insert OR on launch failure in the same lock acquisition.
_reserved_session_ids: set = set()

# Serializes the "snapshot children / launch browser / diff children" step
# so two concurrent _open_session() calls never claim each other's PIDs.
_browser_launch_lock = threading.Lock()
# Sessions whose worker thread couldn't be joined on close. They leak
# until the bridge exits; the atexit handler makes one more attempt.
_ORPHANED_SESSIONS: list = []

# Sentinel returned by the worker when its initialization failed before
# it could service any work. Stored on the session object so get_session
# can raise the original exception to the caller.
_INIT_FAILURE_KEY = "__init_failure__"


def _shutdown_all_browser_sessions() -> None:
    """atexit handler: close every tracked session and reap the screenshot
    dir. Best-effort — we're racing interpreter shutdown."""
    with _sessions_lock:
        sids = list(_SESSIONS.keys())
    for sid in sids:
        try:
            _close_session(sid)
        except Exception as e:
            log.warning("atexit close %s failed: %s", sid, e)
    # Give orphaned workers one more shutdown signal in case they were
    # stuck in a page.wait_for that has since resolved.
    # Tier 9 (T9-4 / L-res-2): snapshot under _sessions_lock so a
    # concurrent append from _close_session doesn't mutate the list
    # while we're iterating it. The shutdown signal itself doesn't
    # need the lock — the Event and Queue are internally thread-safe.
    with _sessions_lock:
        orphan_snapshot = list(_ORPHANED_SESSIONS)
        orphan_count = len(_ORPHANED_SESSIONS)
    for sess in orphan_snapshot:
        try:
            sess.shutdown_event.set()
            sess.work_queue.put(None)
        except Exception:
            pass
    # Phase 9.2: _shot_reaper registered an atexit rmtree for
    # _SCREENSHOT_DIR at import time, so we don't clean it up here.
    log.info("BROWSER atexit: closed %d session(s), orphans=%d",
             len(sids), orphan_count)


atexit.register(_shutdown_all_browser_sessions)


# Phase 7.5 / 8.4: orphan reaper. _ORPHANED_SESSIONS grows every time a
# worker thread couldn't be joined on close. The daemon below ticks
# every _ORPHAN_REAPER_INTERVAL and tries to SIGKILL the Camoufox
# child PID if it's still alive, then evicts the oldest entries past
# _ORPHAN_MAX_LIST. We verify via psutil that the PID is still a
# Camoufox/Chromium process before killing, so a reused PID doesn't
# get terminated by us.
#
# Phase 8.4 calibration:
# - Interval 60s is fine for steady state but lets a storm of closes
#   fill the list to overflow before the first tick. Operators running
#   many-session workflows should drop to ~15-30s. Env-exposed.
# - On overflow eviction (list > _ORPHAN_MAX_LIST), we now SIGKILL-then-
#   evict rather than silently dropping, so a storm can't leak PIDs.
# - Max-age 300s matches the observed browser-ready deadline for
#   heavy JS pages + Camoufox fingerprint warmup.
_ORPHAN_REAPER_INTERVAL = float(os.environ.get("TQ_BROWSER_ORPHAN_REAPER_INTERVAL", "60"))
_ORPHAN_MAX_LIST = int(os.environ.get("TQ_BROWSER_ORPHAN_MAX_LIST", "100"))
_ORPHAN_MAX_AGE = float(os.environ.get("TQ_BROWSER_ORPHAN_MAX_AGE", "300"))


def _try_kill_orphan(sess) -> bool:
    """SIGKILL the browser processes this session launched.

    (bug: kill-by-name could target unrelated browsers — audit 2026-04-19.
    Previously the reaper iterated our own children and killed the first
    one whose name contained firefox/camoufox/chromium. That worked when
    exactly one session existed, but with two or more concurrent sessions
    it was a coin flip which one got killed. Now each session records
    the PIDs it actually launched; the reaper only kills those.)"""
    try:
        import psutil
    except ImportError:
        return False
    pids = list(getattr(sess, "browser_pids", []) or [])
    if not pids:
        # No PIDs tracked — either psutil was unavailable at launch or the
        # diff returned empty. Skip the kill rather than fall back to the
        # old name-based heuristic, which could hit another session's
        # browser. The session's worker-thread ExitStack is still the
        # authoritative cleanup path; the reaper is defense-in-depth.
        log.debug("BROWSER_ORPHAN_REAPER no tracked PIDs for session %s "
                  "— skipping kill", getattr(sess, "session_id", "?"))
        return False
    # Tier 6b (T6b-2): PID recycling guard. Build a lookup of the
    # identities we recorded at launch; when a PID's current
    # (create_time, name) doesn't match, the OS has handed that
    # integer to a different process and we must NOT kill it.
    identity_by_pid = {}
    for ident in getattr(sess, "pid_identities", []) or ():
        if isinstance(ident, tuple) and len(ident) == 3:
            identity_by_pid[ident[0]] = (ident[1], ident[2])
    killed_any = False
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            name = (proc.name() or "").lower()
            expected = identity_by_pid.get(pid)
            if expected is not None:
                exp_create, exp_name = expected
                # create_time is microsecond-level on POSIX; allow a
                # tiny tolerance for float round-trip but otherwise
                # demand exact match.
                if abs(proc.create_time() - exp_create) > 1e-3 or name != exp_name:
                    log.warning(
                        "BROWSER_ORPHAN_REAPER pid=%d identity mismatch "
                        "(session=%s expected_name=%s expected_ctime=%.6f "
                        "got_name=%s got_ctime=%.6f) — refusing to kill",
                        pid, getattr(sess, "session_id", "?"),
                        exp_name, exp_create, name, proc.create_time(),
                    )
                    continue
            # psutil's proc.kill() is cross-platform (SIGKILL on POSIX,
            # TerminateProcess on Windows); signal.SIGKILL doesn't exist
            # on Windows and the previous implementation crashed here.
            proc.kill()
            log.warning("BROWSER_ORPHAN_REAPER killed %s pid=%d (session=%s)",
                        name, pid, getattr(sess, "session_id", "?"))
            killed_any = True
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as e:
            log.debug("BROWSER_ORPHAN_REAPER access denied pid=%d: %s", pid, e)
        except Exception as e:
            log.debug("BROWSER_ORPHAN_REAPER kill error pid=%d: %s", pid, e)
    return killed_any


_ORPHAN_REAPER_STOP = threading.Event()


def _orphan_reaper_loop():
    # B-55 (audit 2026-04-26): scan THEN sleep, not sleep THEN scan.
    # Old order delayed the first reap by a full interval; a freshly-
    # crashed Camoufox sat orphaned until the daemon woke up. Doing a
    # scan immediately on entry keeps the response time bounded by
    # whatever produced the orphan, not by daemon cadence.
    while not _ORPHAN_REAPER_STOP.is_set():
        try:
            with _sessions_lock:
                orphans = list(_ORPHANED_SESSIONS)
            now = time.time()
            for sess in orphans:
                age = now - sess.created_at
                if age > _ORPHAN_MAX_AGE:
                    _try_kill_orphan(sess)
                    with _sessions_lock:
                        try:
                            _ORPHANED_SESSIONS.remove(sess)
                        except ValueError:
                            pass
            # Cap list size — on overflow, attempt SIGKILL on the oldest
            # entries BEFORE dropping them from the list. Silent-drop was
            # the Phase 7 behavior; it leaked Camoufox PIDs under a storm
            # of session closures. The kill attempt is best-effort (psutil
            # optional, process may already be dead).
            with _sessions_lock:
                if len(_ORPHANED_SESSIONS) > _ORPHAN_MAX_LIST:
                    overflow = len(_ORPHANED_SESSIONS) - _ORPHAN_MAX_LIST
                    to_kill = _ORPHANED_SESSIONS[:overflow]
                    del _ORPHANED_SESSIONS[:overflow]
                else:
                    to_kill = []
            for sess in to_kill:
                _try_kill_orphan(sess)
            if to_kill:
                log.warning(
                    "BROWSER_ORPHAN_REAPER list overflow — killed+evicted %d oldest",
                    len(to_kill),
                )
        except Exception as e:
            log.debug("orphan reaper loop error: %s", e)
        # B-55: sleep AFTER the scan so the next iteration's interval
        # doesn't push reap latency past _ORPHAN_REAPER_INTERVAL on a
        # fresh boot.
        _ORPHAN_REAPER_STOP.wait(_ORPHAN_REAPER_INTERVAL)


_orphan_reaper_thread = threading.Thread(
    target=_orphan_reaper_loop,
    name="browser-orphan-reaper",
    daemon=True,
)
_orphan_reaper_thread.start()


def shutdown_orphan_reaper(timeout: float = 1.0) -> bool:
    """Stop the module-level orphan reaper for bounded process teardown."""
    _ORPHAN_REAPER_STOP.set()
    _orphan_reaper_thread.join(timeout=timeout)
    return not _orphan_reaper_thread.is_alive()


atexit.register(shutdown_orphan_reaper)


def _sweep_expired_sessions() -> None:
    """Drop sessions that have been idle longer than _SESSION_TTL_SECONDS.
    Also reaps old screenshots so disk usage stays bounded.

    Tier 6b (T6b-2): routes expiry through ``_close_session`` so the
    orphan-tracking path runs. Previously a hung worker on an expired
    session was silently dropped from ``_SESSIONS`` without landing in
    ``_ORPHANED_SESSIONS``, so the reaper never saw its Camoufox
    children and the PIDs leaked until bridge shutdown.
    """
    now = time.time()
    expired_sids = []
    with _sessions_lock:
        for sid in list(_SESSIONS.keys()):
            if now - _SESSIONS[sid].last_used > _SESSION_TTL_SECONDS:
                expired_sids.append((sid, now - _SESSIONS[sid].last_used))
    for sid, idle in expired_sids:
        log.info("BROWSER_SESSION expired+closing %s (idle %.0fs)", sid, idle)
        try:
            _close_session(sid)
        except Exception as e:
            log.warning("sweep close %s failed: %s", sid, e)
    _sweep_expired_screenshots()


# ─────────────────────────────────────────────────────────────────────
# Wave 7.G6 — Multi-tab state + operations
# ─────────────────────────────────────────────────────────────────────
# Extracted to module level (rather than inner-scoped in _open_session's
# worker) so they're directly unit-testable against fake Page objects.
# Mutation happens on _TabState instances; the state always lives inside
# one worker thread, so we don't need a lock here.

@dataclass
class _TabState:
    """Worker-owned tab registry for a single browser session."""
    browser: Any                               # camoufox Browser handle
    shared_ax_refs: Dict[int, dict]            # alias of session.ax_refs
    sid: str
    max_tabs: int = 8
    tabs: Dict[str, Any] = field(default_factory=dict)            # tab_id -> Page
    tab_ax_refs: Dict[str, Dict[int, dict]] = field(default_factory=dict)
    tab_order: List[str] = field(default_factory=list)            # MRU-first
    active_tab_id: str = ""
    tab_counter: int = 0
    ref_state: Dict[str, int] = field(default_factory=lambda: {
        "counter": 0, "active_epoch": 0,
    })
    tab_ref_epochs: Dict[str, int] = field(default_factory=dict)
    popup_events: List[dict] = field(default_factory=list)
    closing: bool = False
    live_frame_sequence: int = 0


def _alloc_tab_id(state: "_TabState") -> str:
    state.tab_counter += 1
    return f"t_{state.tab_counter}"


def _advance_tab_ref_epoch(state: "_TabState", tab_id: str) -> int:
    """Allocate a non-overlapping ref namespace after one tab navigates."""
    epoch = int(state.ref_state.get("counter", 0) or 0) + 1
    state.ref_state["counter"] = epoch
    state.tab_ref_epochs[tab_id] = epoch
    # Any saved refs for the navigated background tab are now stale.
    state.tab_ax_refs.pop(tab_id, None)
    if tab_id == state.active_tab_id:
        state.ref_state["active_epoch"] = epoch
        state.shared_ax_refs.clear()
    return epoch


def _activate_tab_ref_epoch(state: "_TabState", tab_id: str) -> int:
    epoch = int(state.tab_ref_epochs.get(tab_id, 0) or 0)
    if epoch <= 0:
        epoch = _advance_tab_ref_epoch(state, tab_id)
    state.ref_state["active_epoch"] = epoch
    return epoch


def _install_framenav(state: "_TabState", page: Any, this_tab_id: str) -> None:
    """Bind a framenavigated handler that clears shared_ax_refs iff the
    navigated frame is the page's main_frame AND this tab is active.

    Background tab navigations don't clobber the active tab's ax_refs.
    """
    def _on_nav(frame):
        try:
            if frame == page.main_frame:
                _advance_tab_ref_epoch(state, this_tab_id)
        except Exception:
            pass
    try:
        page.on("framenavigated", _on_nav)
    except Exception as _e:
        log.debug("BROWSER_SESSION %s framenav install failed for tab %s: %s",
                  state.sid, this_tab_id, _e)


def _install_download_handler(state: "_TabState", page: Any,
                               this_tab_id: str) -> None:
    """Install a Playwright download listener on one tab's page.

    **NO active-tab guard** — unlike ``_install_framenav``, the
    download handler records *every* download regardless of whether
    this tab is active. Background-tab downloads are legitimate (an
    agent may open a download in a background tab and switch back
    later); silently dropping them would be a correctness bug.

    The handler runs on the worker thread (Playwright serializes
    event dispatch within a BrowserContext). It:
      1. Looks up the live ``_BrowserSession`` for ``state.sid``.
      2. Enforces per-session count cap + aggregate-bytes cap.
      3. Saves the file via ``download.save_as(path)`` to a
         session-scoped subdir under ``_DOWNLOADS_DIR``.
      4. Enforces per-download size cap (post-save — Playwright
         doesn't expose size until the file is materialized).
      5. Puts a record on ``sess.downloads_q`` and sets
         ``sess.downloads_event`` (in that order — the tool's wait
         loop drains the queue AFTER observing a set event, so put
         must happen first).
    """
    def _on_download(download):
        record = {
            "tab_id": this_tab_id,
            "filename": None,
            "path": None,
            "url": None,
            "size_bytes": 0,
            "received_at": time.time(),
            "status": "pending",
        }
        try:
            record["filename"] = str(
                getattr(download, "suggested_filename", None) or "download")
        except Exception:
            record["filename"] = "download"
        try:
            record["url"] = str(getattr(download, "url", None) or "")
        except Exception:
            record["url"] = ""
        try:
            with _sessions_lock:
                sess = _SESSIONS.get(state.sid)
            if sess is None:
                # Session already torn down; drop silently.
                return
            if sess.downloads_seen_count >= _DOWNLOAD_MAX_PER_SESSION:
                try:
                    download.delete()
                except Exception:
                    pass
                record["status"] = "refused_count_cap"
                record["error"] = (
                    f"session reached max downloads "
                    f"({_DOWNLOAD_MAX_PER_SESSION})")
            else:
                sess.downloads_seen_count += 1
                if sess.downloads_total_bytes >= _DOWNLOAD_AGGREGATE_MAX_BYTES:
                    try:
                        download.delete()
                    except Exception:
                        pass
                    record["status"] = "refused_aggregate_cap"
                    record["error"] = (
                        f"session exceeded aggregate cap "
                        f"({_DOWNLOAD_AGGREGATE_MAX_BYTES} bytes)")
                else:
                    try:
                        dest = _safe_download_path(
                            state.sid, record["filename"] or "download")
                        download.save_as(str(dest))
                        try:
                            size = dest.stat().st_size
                        except Exception:
                            size = 0
                        if size > _DOWNLOAD_MAX_BYTES:
                            try:
                                dest.unlink()
                            except Exception:
                                pass
                            record["status"] = "refused_size_cap"
                            record["error"] = (
                                f"download {size} bytes exceeded per-file cap "
                                f"({_DOWNLOAD_MAX_BYTES})")
                        else:
                            sess.downloads_total_bytes += size
                            record["path"] = str(dest)
                            record["size_bytes"] = size
                            record["status"] = "success"
                            # The resolved filename (post-sanitize + de-dupe)
                            # is what the agent should use.
                            record["filename"] = dest.name
                    except Exception as e:
                        record["status"] = "failed"
                        record["error"] = f"save_failed: {e}"
            # Put first, then set — so any waiter that sees the event
            # set is guaranteed to drain this record.
            try:
                sess.downloads_q.put_nowait(record)
            except queue.Full:
                # Default Queue() is unbounded in production; only tests
                # construct bounded queues. Drop quietly rather than
                # blocking the worker.
                pass
            sess.downloads_event.set()
        except Exception as e:
            log.warning("BROWSER_DOWNLOAD handler error session=%s tab=%s: %s",
                        state.sid, this_tab_id, e)
    try:
        page.on("download", _on_download)
    except Exception as _e:
        log.debug("BROWSER_SESSION %s download handler install failed "
                  "for tab %s: %s", state.sid, this_tab_id, _e)


def _remove_tab_from_state(state: "_TabState", tab_id: str) -> bool:
    """Remove a closed page without leaving stale tab/ref entries."""
    if tab_id not in state.tabs:
        return False
    was_active = tab_id == state.active_tab_id
    state.tabs.pop(tab_id, None)
    state.tab_ax_refs.pop(tab_id, None)
    state.tab_ref_epochs.pop(tab_id, None)
    if tab_id in state.tab_order:
        state.tab_order.remove(tab_id)
    if was_active:
        state.shared_ax_refs.clear()
        if state.tab_order:
            promoted = state.tab_order[0]
            state.active_tab_id = promoted
            saved = state.tab_ax_refs.get(promoted)
            if saved:
                state.shared_ax_refs.update(saved)
            _activate_tab_ref_epoch(state, promoted)
            try:
                state.tabs[promoted].bring_to_front()
            except Exception:
                pass
        else:
            state.active_tab_id = ""
            state.ref_state["active_epoch"] = 0
    return True


def _record_popup_event(state: "_TabState", event: dict) -> None:
    state.popup_events.append(event)
    # Events are consumed by browser actions/tab-list calls. Keep a hard cap
    # so a noisy page cannot accumulate stale notices without bound.
    if len(state.popup_events) > 20:
        del state.popup_events[:-20]


def _install_close_handler(state: "_TabState", page: Any,
                           this_tab_id: str) -> None:
    def _on_close(*_args):
        if _remove_tab_from_state(state, this_tab_id):
            log.info("BROWSER_SESSION %s tab closed tab=%s remaining=%d",
                     state.sid, this_tab_id, len(state.tabs))
    try:
        page.on("close", _on_close)
    except Exception as exc:
        log.debug("BROWSER_SESSION %s close handler install failed "
                  "for tab %s: %s", state.sid, this_tab_id, exc)


def _register_popup_page(state: "_TabState", popup: Any,
                         opener_tab_id: str) -> dict:
    """Adopt a Playwright popup into the stable per-session tab registry."""
    if state.closing:
        try:
            popup.close()
        except Exception:
            pass
        return {"status": "ignored_session_closing"}
    for existing_id, existing_page in state.tabs.items():
        if existing_page is popup:
            return {"status": "already_registered", "tab_id": existing_id}
    if len(state.tabs) >= state.max_tabs:
        try:
            popup.close()
        except Exception:
            pass
        event = {
            "status": "refused_tab_cap",
            "opener_tab_id": opener_tab_id,
            "cap": state.max_tabs,
        }
        _record_popup_event(state, event)
        return event

    tab_id = _alloc_tab_id(state)
    if state.active_tab_id in state.tabs:
        state.tab_ax_refs[state.active_tab_id] = dict(state.shared_ax_refs)
    state.tabs[tab_id] = popup
    state.tab_order.insert(0, tab_id)
    state.active_tab_id = tab_id
    state.shared_ax_refs.clear()
    _advance_tab_ref_epoch(state, tab_id)
    _install_tab_handlers(state, popup, tab_id)
    _activate_tab_ref_epoch(state, tab_id)
    try:
        popup.bring_to_front()
    except Exception:
        pass
    try:
        popup_url = popup.url or ""
        popup_title = popup.title() or ""
    except Exception:
        popup_url, popup_title = "", ""
    event = {
        "status": "registered",
        "tab_id": tab_id,
        "opener_tab_id": opener_tab_id,
        "url": popup_url,
        "title": popup_title,
        "active_tab_id": state.active_tab_id,
    }
    _record_popup_event(state, event)
    log.info("BROWSER_SESSION %s popup registered opener=%s tab=%s url=%s",
             state.sid, opener_tab_id, tab_id, popup_url[:200])
    return event


def _install_popup_handler(state: "_TabState", page: Any,
                           this_tab_id: str) -> None:
    def _on_popup(popup):
        try:
            _register_popup_page(state, popup, this_tab_id)
        except Exception as exc:
            log.warning("BROWSER_SESSION %s popup registration failed "
                        "opener=%s: %s", state.sid, this_tab_id, exc)
    try:
        page.on("popup", _on_popup)
    except Exception as exc:
        log.debug("BROWSER_SESSION %s popup handler install failed "
                  "for tab %s: %s", state.sid, this_tab_id, exc)


def _install_tab_handlers(state: "_TabState", page: Any,
                          this_tab_id: str) -> None:
    _install_framenav(state, page, this_tab_id)
    _install_download_handler(state, page, this_tab_id)
    _install_popup_handler(state, page, this_tab_id)
    _install_close_handler(state, page, this_tab_id)


def _handle_tab_op(state: "_TabState", op: dict) -> dict:
    """Execute a tab operation against the shared state. Must run on the
    session's worker thread (the only thread allowed to touch Page objects)."""
    kind = op.get("kind")

    if kind == "list":
        out = []
        for tid in state.tab_order:
            p = state.tabs.get(tid)
            if p is None:
                continue
            try:
                out.append({"tab_id": tid,
                            "url": p.url or "",
                            "title": p.title() or ""})
            except Exception:
                out.append({"tab_id": tid, "url": "", "title": ""})
        popup_events = list(state.popup_events)
        state.popup_events.clear()
        return {
            "active_tab_id": state.active_tab_id,
            "tabs": out,
            "popup_events": popup_events,
        }

    if kind == "open":
        url = op.get("url") or ""
        allow_private = bool(op.get("allow_private", False))
        switch = bool(op.get("switch", True))
        if len(state.tabs) >= state.max_tabs:
            return {"error": "tab_cap_exceeded", "cap": state.max_tabs}
        new_tab_id = _alloc_tab_id(state)
        try:
            new_page = state.browser.new_page()
        except Exception as e:
            # Roll back the allocated tab_id — nothing to clean up since
            # tabs[] wasn't touched, but the counter already ticked; that
            # matches "monotonic + stable" IDs (used/skipped is fine).
            return {"error": f"new_page_failed: {e}"}
        state.tabs[new_tab_id] = new_page
        _advance_tab_ref_epoch(state, new_tab_id)
        _install_tab_handlers(state, new_page, new_tab_id)
        if url:
            try:
                safe_goto(
                    new_page, url, wait_until=_DEFAULT_WAIT_UNTIL,
                    timeout=30000,
                    allow_private=allow_private,
                )
            except Exception as e:
                log.debug("BROWSER_TAB_OPEN goto failed tab=%s url=%s: %s",
                          new_tab_id, url, e)
        if switch:
            if state.active_tab_id and state.active_tab_id in state.tabs:
                state.tab_ax_refs[state.active_tab_id] = dict(state.shared_ax_refs)
            state.tab_order.insert(0, new_tab_id)
            state.active_tab_id = new_tab_id
            state.shared_ax_refs.clear()
            _activate_tab_ref_epoch(state, new_tab_id)
        else:
            state.tab_order.append(new_tab_id)
        try:
            cur_url = new_page.url or ""
            cur_title = new_page.title() or ""
        except Exception:
            cur_url, cur_title = "", ""
        return {"tab_id": new_tab_id,
                "url": cur_url, "title": cur_title,
                "active_tab_id": state.active_tab_id}

    if kind == "switch":
        target = op.get("tab_id", "")
        if target not in state.tabs:
            return {"error": "tab_not_found", "tab_id": target}
        if target == state.active_tab_id:
            try:
                return {"active_tab_id": state.active_tab_id,
                        "url": state.tabs[target].url or "",
                        "title": state.tabs[target].title() or "",
                        "no_op": True}
            except Exception:
                return {"active_tab_id": state.active_tab_id,
                        "url": "", "title": "", "no_op": True}
        if state.active_tab_id in state.tabs:
            state.tab_ax_refs[state.active_tab_id] = dict(state.shared_ax_refs)
        state.active_tab_id = target
        if target in state.tab_order:
            state.tab_order.remove(target)
        state.tab_order.insert(0, target)
        state.shared_ax_refs.clear()
        saved = state.tab_ax_refs.get(target)
        if saved:
            state.shared_ax_refs.update(saved)
        _activate_tab_ref_epoch(state, target)
        try:
            state.tabs[target].bring_to_front()
        except Exception:
            pass
        try:
            return {"active_tab_id": state.active_tab_id,
                    "url": state.tabs[target].url or "",
                    "title": state.tabs[target].title() or ""}
        except Exception:
            return {"active_tab_id": state.active_tab_id,
                    "url": "", "title": ""}

    if kind == "close":
        target = op.get("tab_id", "")
        if target not in state.tabs:
            return {"error": "tab_not_found", "tab_id": target}
        if len(state.tabs) == 1:
            return {"error": "cannot_close_last_tab"}
        page_to_close = state.tabs[target]
        _remove_tab_from_state(state, target)
        try:
            page_to_close.close()
        except Exception:
            pass
        return {"closed": target,
                "active_tab_id": state.active_tab_id,
                "remaining": list(state.tab_order)}

    return {"error": f"unknown_tab_op: {kind}"}


_LIVE_BROWSER_FRAME_MAX_BYTES = 4 * 1024 * 1024
_LIVE_BROWSER_TEXT_MAX_CHARS = 256
_LIVE_BROWSER_WHEEL_MAX = 2000


def _live_browser_tabs(state: "_TabState") -> List[dict]:
    """Return bounded tab metadata without consuming popup audit events."""
    tabs = []
    for tab_id in state.tab_order[:state.max_tabs]:
        page = state.tabs.get(tab_id)
        if page is None:
            continue
        try:
            tabs.append({
                "tab_id": tab_id,
                "url": str(page.url or "")[:4096],
                "title": str(page.title() or "")[:512],
            })
        except Exception:
            tabs.append({"tab_id": tab_id, "url": "", "title": ""})
    return tabs


def _bounded_live_point(page: Any, op: dict) -> Tuple[float, float]:
    viewport = page.evaluate(
        "() => ({width: window.innerWidth || 0, height: window.innerHeight || 0})"
    ) or {}
    width = max(1.0, float(viewport.get("width") or 1))
    height = max(1.0, float(viewport.get("height") or 1))
    x = min(width - 1, max(0.0, float(op.get("x", 0))))
    y = min(height - 1, max(0.0, float(op.get("y", 0))))
    return x, y


def _handle_live_browser_op(state: "_TabState", op: dict) -> dict:
    """Run one Canvas live-view operation on the browser worker thread.

    Remote page HTML never leaves Playwright. Canvas receives only a bounded
    JPEG frame plus tab/address metadata, and input is applied to the same
    active Page object used by the agent's browser tools.
    """
    page = state.tabs.get(state.active_tab_id)
    if page is None:
        return {"error": "session_has_no_active_tab"}
    kind = str(op.get("kind") or "").strip().lower()

    if kind == "frame":
        image = page.screenshot(type="jpeg", quality=72, full_page=False)
        if not isinstance(image, (bytes, bytearray)):
            raise RuntimeError("live browser screenshot returned non-binary data")
        if len(image) > _LIVE_BROWSER_FRAME_MAX_BYTES:
            raise RuntimeError("live browser frame exceeded the 4 MiB limit")
        viewport = page.evaluate(
            "() => ({width: window.innerWidth || 0, height: window.innerHeight || 0})"
        ) or {}
        state.live_frame_sequence += 1
        return {
            "sequence": state.live_frame_sequence,
            "image_b64": base64.b64encode(bytes(image)).decode("ascii"),
            "content_type": "image/jpeg",
            "width": max(0, int(viewport.get("width") or 0)),
            "height": max(0, int(viewport.get("height") or 0)),
            "active_tab_id": state.active_tab_id,
            "url": str(page.url or "")[:4096],
            "title": str(page.title() or "")[:512],
            "tabs": _live_browser_tabs(state),
        }

    if kind == "navigate":
        url = str(op.get("url") or "").strip()
        if not url:
            return {"error": "url_required"}
        if "://" not in url:
            url = "https://" + url
        safe_goto(
            page, url, wait_until=_DEFAULT_WAIT_UNTIL, timeout=30000,
            allow_private=_managed_preview_private_allowed(url),
        )
    elif kind == "tab_select":
        result = _handle_tab_op(state, {
            "kind": "switch", "tab_id": str(op.get("tab_id") or ""),
        })
        if result.get("error"):
            return result
        page = state.tabs.get(state.active_tab_id)
    elif kind == "click":
        x, y = _bounded_live_point(page, op)
        button = str(op.get("button") or "left").lower()
        if button not in {"left", "middle", "right"}:
            return {"error": "invalid_mouse_button"}
        page.mouse.click(x, y, button=button)
    elif kind == "pointer":
        x, y = _bounded_live_point(page, op)
        action = str(op.get("action") or "move").lower()
        button = str(op.get("button") or "left").lower()
        if button not in {"left", "middle", "right"}:
            return {"error": "invalid_mouse_button"}
        if action == "move":
            page.mouse.move(x, y)
        elif action == "down":
            page.mouse.move(x, y)
            page.mouse.down(button=button)
        elif action == "up":
            page.mouse.move(x, y)
            page.mouse.up(button=button)
        else:
            return {"error": "invalid_pointer_action"}
    elif kind == "wheel":
        dx = max(-_LIVE_BROWSER_WHEEL_MAX, min(
            _LIVE_BROWSER_WHEEL_MAX, float(op.get("delta_x") or 0)))
        dy = max(-_LIVE_BROWSER_WHEEL_MAX, min(
            _LIVE_BROWSER_WHEEL_MAX, float(op.get("delta_y") or 0)))
        page.mouse.wheel(dx, dy)
    elif kind == "keyboard":
        action = str(op.get("action") or "press").lower()
        if action == "text":
            text = str(op.get("text") or "")[:_LIVE_BROWSER_TEXT_MAX_CHARS]
            if text:
                page.keyboard.insert_text(text)
        else:
            key = str(op.get("key") or "")[:64]
            if not key:
                return {"error": "key_required"}
            if action == "down":
                page.keyboard.down(key)
            elif action == "up":
                page.keyboard.up(key)
            elif action == "press":
                page.keyboard.press(key)
            else:
                return {"error": "invalid_keyboard_action"}
    else:
        return {"error": f"unknown_live_browser_op: {kind}"}

    return {
        "ok": True,
        "active_tab_id": state.active_tab_id,
        "url": str(getattr(page, "url", "") or "")[:4096],
        "tabs": _live_browser_tabs(state),
    }


def _open_session(
    viewport_width: int = 0,
    viewport_height: int = 0,
) -> _BrowserSession:
    """Open a new persistent Camoufox session.

    Spins up a dedicated worker thread that:
      1. Enters the camoufox_browser context manager + opens a page
      2. Loops on the work_queue, executing each (callable, result_queue)
         pair on the page object
      3. Tears down the browser when shutdown_event is set OR a None
         sentinel arrives on the queue

    Returns the _BrowserSession record once init has succeeded. If init
    fails, raises the original exception to the caller.
    """
    try:
        requested_width = int(viewport_width or 0)
        requested_height = int(viewport_height or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Browser viewport dimensions must be integers") from exc
    if bool(requested_width) != bool(requested_height):
        raise ValueError(
            "Browser viewport_width and viewport_height must be provided together"
        )
    if requested_width and not (
        320 <= requested_width <= 3840
        and 240 <= requested_height <= 2160
    ):
        raise ValueError(
            "Browser viewport must be between 320x240 and 3840x2160"
        )
    requested_viewport = (
        (requested_width, requested_height)
        if requested_width else (1920, 1080)
    )

    # Phase 7.5: the old cap-check did a no-op lock take, a release, a
    # sweep (which takes its own lock), then a second lock re-check.
    # Between the two lock acquisitions multiple creators could pass
    # the cap check and then all insert on line 415, blowing past
    # _MAX_SESSIONS. The new shape: sweep outside lock (best-effort),
    # then take the lock ONCE for the cap check — accepting that a
    # single-lock guard still allows small overshoot if N concurrent
    # creators all pass the check before any of them reserve the slot,
    # but the overshoot is bounded by the number of concurrent creators,
    # not unbounded by time.
    _sweep_expired_sessions()
    sid = "s_" + uuid.uuid4().hex[:12]
    # Tier 6b (T6b-2): atomic cap-check-and-reserve. The previous shape
    # released the lock between the cap check and the final insert,
    # allowing multiple concurrent creators to each pass the check
    # and then each insert a real session, blowing past _MAX_SESSIONS.
    # Reserving the id under the lock makes the budget load-bearing.
    with _sessions_lock:
        total = len(_SESSIONS) + len(_reserved_session_ids)
        if total >= _MAX_SESSIONS:
            raise RuntimeError(
                f"Too many open browser sessions ({total}/{_MAX_SESSIONS}). "
                f"Close unused sessions with browser_session_close first.")
        _reserved_session_ids.add(sid)
    # Post-audit H-3: single try/finally from the moment the reservation
    # is acquired so every failure path — including OS-level thread
    # creation failures BEFORE the prior try/except began — discards the
    # reservation. Previous shape left a window (reservation → Thread
    # start raises EAGAIN) where one slot leaked per failure, eventually
    # exhausting _MAX_SESSIONS without any live sessions.
    _reservation_transferred = False
    try:
        work_q: queue.Queue = queue.Queue()
        shutdown = threading.Event()
        ready = threading.Event()
        init_error: list = []  # mutable shared with worker for failure reporting

        # Snapshot child PIDs before launch so the diff after tells us which
        # processes THIS session spawned. Protected by a lock so two concurrent
        # opens don't cross-assign each other's Camoufox PIDs.
        pre_launch_pids: set = set()
        post_launch_pids: list = []
        # Tier 6b (T6b-2): per-PID identity tuple (pid, create_time, name).
        # Populated alongside post_launch_pids during the post-launch snapshot.
        # The reaper compares these before kill so a recycled PID isn't
        # mistaken for the original Camoufox child.
        post_launch_identities: list = []
        try:
            import psutil as _psutil_snap
            with _browser_launch_lock:
                try:
                    _current = _psutil_snap.Process()
                    pre_launch_pids = {c.pid for c in _current.children(recursive=True)}
                except Exception:
                    pre_launch_pids = set()
        except ImportError:
            pass

        # Wave 7.G1: shared ax-tree ref registry. Created outside the
        # worker so the post-init _BrowserSession record can share the
        # same dict object — the framenavigated handler below mutates
        # it in place from the worker thread; browser_snapshot populates
        # it from the tool closure (also on the worker thread).
        shared_ax_refs: Dict[int, dict] = {}
        shared_ref_state: Dict[str, int] = {
            "counter": 0,
            "active_epoch": 0,
        }

        def worker():
            from agent.browser_launcher import camoufox_browser
            stack = ExitStack()
            try:
                browser = stack.enter_context(camoufox_browser(
                    persist_profile_for=None,
                    viewport=requested_viewport,
                ))
                page = browser.new_page()
                if requested_width:
                    page.set_viewport_size({
                        "width": requested_width,
                        "height": requested_height,
                    })
            except Exception as e:
                init_error.append(e)
                ready.set()
                stack.close()
                return
            # Wave 7.G6 — tab registry. See module-level _TabState +
            # _handle_tab_op. The state always lives on the worker
            # thread; shared_ax_refs is aliased into the state so the
            # outer _BrowserSession.ax_refs reflects the active tab.
            tab_state = _TabState(
                browser=browser,
                shared_ax_refs=shared_ax_refs,
                sid=sid,
                max_tabs=_MAX_TABS_PER_SESSION,
                ref_state=shared_ref_state,
            )
            initial_tab_id = _alloc_tab_id(tab_state)
            tab_state.tabs[initial_tab_id] = page
            tab_state.tab_order.insert(0, initial_tab_id)
            tab_state.active_tab_id = initial_tab_id
            _advance_tab_ref_epoch(tab_state, initial_tab_id)
            _install_tab_handlers(tab_state, page, initial_tab_id)

            # Snapshot children added during launch to populate browser_pids.
            try:
                import psutil as _psutil_snap
                with _browser_launch_lock:
                    _current = _psutil_snap.Process()
                    now_pids = {c.pid for c in _current.children(recursive=True)}
                    new_pids = sorted(now_pids - pre_launch_pids)
                    post_launch_pids.extend(new_pids)
                    # Tier 6b (T6b-2): capture identity tuple for each PID.
                    for pid in new_pids:
                        try:
                            p = _psutil_snap.Process(pid)
                            post_launch_identities.append(
                                (pid, p.create_time(), (p.name() or "").lower()))
                        except Exception:
                            # Process vanished between the snapshot and the
                            # identity fetch — skip it; the reaper's None-
                            # identity handling will treat it as "unknown"
                            # and refuse to kill.
                            pass
            except Exception:
                pass
            # Wave 11.G8 — install any blocks registered for this
            # session via browser_route_block before the first
            # navigation. Best-effort; failures leave the session
            # running without blocks (the agent can re-register).
            try:
                from tools.browser_routes import apply_blocks_to_context
                apply_blocks_to_context(sid, page.context)
            except Exception as _e:
                log.warning("G8 apply_blocks_to_context failed: %s",
                            _e)
            # Wave 11.G9 — apply mobile/tablet device emulation if
            # TQ_BROWSER_MOBILE_DEVICE is set. Best-effort; failures
            # leave the session running without emulation.
            try:
                _device_name = os.environ.get(
                    "TQ_BROWSER_MOBILE_DEVICE", "").strip()
                if _device_name:
                    from tools.browser_mobile import (
                        get_device, apply_to_page,
                    )
                    descriptor = get_device(_device_name)
                    if descriptor:
                        apply_to_page(page, descriptor)
                        log.info("G9 BROWSER mobile emulation applied "
                                 "session=%s device=%s",
                                 sid, _device_name)
                    else:
                        log.warning("G9 unknown device %r — no "
                                    "emulation applied", _device_name)
            except Exception as _e:
                log.warning("G9 mobile emulation failed: %s", _e)
            # Wave 11.G11 — start tracing on the page's context if
            # TQ_G11_ENABLED=1. Best-effort; failures don't block
            # the session from coming up.
            try:
                from tools.browser_tracing import ensure_tracing_started
                ensure_tracing_started(page.context)
            except Exception as _e:
                log.warning("G11 ensure_tracing_started failed: %s", _e)
            ready.set()
            log.info("BROWSER_SESSION worker %s ready", sid)
            try:
                while not shutdown.is_set():
                    try:
                        item = work_q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if item is None:
                        break
                    # Wave 7.G6 queue polymorphism — dispatch by tuple
                    # shape. Legacy 2-tuple ``(fn, result_q)`` invokes
                    # the closure on the ACTIVE tab's page (so G1-G4
                    # tools remain unchanged). 3-tuple
                    # ``("tab_op", op_dict, result_q)`` runs
                    # ``_handle_tab_op`` inside the same worker thread.
                    if (isinstance(item, tuple) and len(item) == 2):
                        fn, result_q = item
                        active_page = tab_state.tabs.get(tab_state.active_tab_id)
                        if active_page is None:
                            result_q.put(("err",
                                RuntimeError("session has no active tab")))
                            continue
                        try:
                            result_q.put(("ok", fn(active_page)))
                        except Exception as exc:
                            result_q.put(("err", exc))
                        continue
                    if (isinstance(item, tuple) and len(item) == 3
                            and item[0] == "tab_op"):
                        _, op, result_q = item
                        try:
                            result_q.put(("ok", _handle_tab_op(tab_state, op)))
                        except Exception as exc:
                            result_q.put(("err", exc))
                        continue
                    if (isinstance(item, tuple) and len(item) == 3
                            and item[0] == "live_op"):
                        _, op, result_q = item
                        try:
                            result_q.put(("ok", _handle_live_browser_op(
                                tab_state, op)))
                        except Exception as exc:
                            result_q.put(("err", exc))
                        continue
                    # Unknown message shape — warn, drop.
                    log.warning("BROWSER_SESSION %s worker got unknown "
                                "queue item shape: %r", sid, type(item))
            finally:
                tab_state.closing = True
                try:
                    stack.close()
                except Exception as e:
                    log.warning("BROWSER_SESSION %s teardown error: %s", sid, e)
                log.info("BROWSER_SESSION worker %s exited", sid)

        t = threading.Thread(target=worker, name=f"bs-{sid}", daemon=True)
        t.start()
        if not ready.wait(timeout=60):
            # Worker never reached the ready event — likely camoufox
            # install is broken or browser binary missing. Signal
            # shutdown and try to wake the worker; if it doesn't
            # join within 2s we hand it to the orphan reaper.
            shutdown.set()
            try:
                work_q.put_nowait(None)
            except Exception:
                pass
            t.join(timeout=2)
            if t.is_alive():
                orphan = _BrowserSession(
                    session_id=sid, thread=t, work_queue=work_q,
                    shutdown_event=shutdown,
                    created_at=time.time(), last_used=time.time(),
                    browser_pids=list(post_launch_pids),
                    pid_identities=list(post_launch_identities),
                    ax_refs=shared_ax_refs,
                    ref_state=shared_ref_state,
                )
                with _sessions_lock:
                    _ORPHANED_SESSIONS.append(orphan)
            raise RuntimeError(
                f"browser session {sid} init timeout — worker never signaled ready")
        if init_error:
            raise init_error[0]

        now = time.time()
        sess = _BrowserSession(
            session_id=sid, thread=t, work_queue=work_q,
            shutdown_event=shutdown, created_at=now, last_used=now,
            browser_pids=list(post_launch_pids),
            pid_identities=list(post_launch_identities),
            ax_refs=shared_ax_refs,
            ref_state=shared_ref_state,
        )
        with _sessions_lock:
            # Transfer: reservation becomes a live session. Both
            # operations atomic under the same lock. After this block
            # the session is in _SESSIONS (counting against the cap);
            # _reserved_session_ids is out of the picture.
            _reserved_session_ids.discard(sid)
            _SESSIONS[sid] = sess
            _reservation_transferred = True
        log.info("BROWSER_SESSION opened %s", sid)
        return sess
    finally:
        if not _reservation_transferred:
            # Any failure path releases the reservation so the cap
            # budget stays accurate. set.discard is idempotent, so
            # double-discard under a concurrent transfer is harmless.
            with _sessions_lock:
                _reserved_session_ids.discard(sid)


def get_session(session_id: str) -> _BrowserSession:
    """Look up a live session by id. Raises KeyError if missing/expired.

    Phase 7.5: ``sess.last_used`` is now updated INSIDE the session
    lock. Previously the write happened after the lock was released,
    which meant the sweeper could observe a stale last_used and
    evict a freshly-touched session, or two concurrent get() calls
    could interleave writes."""
    _sweep_expired_sessions()
    now = time.time()
    with _sessions_lock:
        sess = _SESSIONS.get(session_id)
        if sess is None:
            raise KeyError(f"session not found or expired: {session_id}")
        sess.last_used = now
    return sess


def run_in_session(session_id: str, fn: Callable[[Any], Any],
                    timeout: float = 60.0) -> Any:
    """Submit a callable to the session's worker thread and wait for the
    result. The callable receives the live Playwright page as its only arg.

    Raises KeyError if the session doesn't exist, TimeoutError if the
    worker doesn't respond within `timeout` seconds, or whatever exception
    the callable raised on the worker thread.

    Closure-capture safety: the callable is queued to a worker thread.
    It must not close over mutable state that the caller might modify
    before the worker executes. Defensive-copy any dicts/lists you capture
    in the closure (see browser_fill_form's `fields = dict(fields)` copy).
    """
    sess = get_session(session_id)
    result_q: queue.Queue = queue.Queue(maxsize=1)
    sess.work_queue.put((fn, result_q))
    try:
        status, payload = result_q.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError(f"session {session_id} work timed out after {timeout}s")
    # (bug: last_used write outside _sessions_lock — self-audit 2026-04-19.
    # Phase 7.5 moved the write inside the lock in get_session; this
    # path was missed. Same race against the sweeper — a freshly-used
    # session could be evicted because its last_used float was partially
    # updated.)
    with _sessions_lock:
        sess.last_used = time.time()
    if status == "err":
        raise payload
    return payload


def _run_tab_op(session_id: str, op: dict, timeout: float = 30.0) -> dict:
    """Wave 7.G6: queue a tab operation onto the session's worker.

    Mirrors ``run_in_session`` but uses the 3-tuple queue format
    ``("tab_op", op_dict, result_q)`` which the worker dispatches to
    the inline ``_handle_tab_op`` routine. Returns the op's result dict.

    ``op`` carries a ``kind`` field ("open"/"list"/"switch"/"close") and
    any op-specific args (url, switch, tab_id).
    """
    sess = get_session(session_id)
    result_q: queue.Queue = queue.Queue(maxsize=1)
    sess.work_queue.put(("tab_op", op, result_q))
    try:
        status, payload = result_q.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError(
            f"session {session_id} tab op timed out after {timeout}s")
    with _sessions_lock:
        sess.last_used = time.time()
    if status == "err":
        raise payload
    return payload


def run_live_browser_op(session_id: str, op: dict,
                        timeout: float = 30.0) -> dict:
    """Serialize a Canvas frame/input operation with all agent page work."""
    session_id = clean_session_id(session_id)
    if not session_id:
        raise ValueError("browser session_id is required")
    sess = get_session(session_id)
    result_q: queue.Queue = queue.Queue(maxsize=1)
    sess.work_queue.put(("live_op", dict(op or {}), result_q))
    try:
        status, payload = result_q.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError(
            f"session {session_id} live browser op timed out after {timeout}s")
    with _sessions_lock:
        sess.last_used = time.time()
    if status == "err":
        raise payload
    return payload


def _consume_popup_state(session_id: str) -> dict:
    """Return current tabs plus one-shot popup events after an action."""
    try:
        return _run_tab_op(session_id, {"kind": "list"}, timeout=10.0)
    except Exception as exc:
        log.debug("BROWSER_SESSION %s popup-state read failed: %s",
                  session_id, exc)
        return {}


def _close_session(session_id: str) -> bool:
    with _sessions_lock:
        sess = _SESSIONS.pop(session_id, None)
    if sess is None:
        return False
    # Wave 7.G7: drop the session's download subdir immediately so disk
    # is released on explicit close. The reaper would eventually age-sweep
    # the parent _DOWNLOADS_DIR, but explicit cleanup is cheap + courteous.
    try:
        sess_dl_dir = _DOWNLOADS_DIR / session_id
        if sess_dl_dir.exists():
            shutil.rmtree(sess_dl_dir, ignore_errors=True)
    except Exception as e:
        log.debug("BROWSER_SESSION %s download dir cleanup failed: %s",
                  session_id, e)
    try:
        sess.shutdown_event.set()
        sess.work_queue.put(None)  # wake the worker so it exits the loop
        sess.thread.join(timeout=10)
        if sess.thread.is_alive():
            # Python has no safe way to kill a thread, so the worker plus
            # its Camoufox child process will keep running until the bridge
            # exits. Log loudly so operators can spot the pattern, and keep
            # a record on the module so the atexit handler can double-check.
            log.warning("BROWSER_SESSION %s worker hung past join(10s); "
                        "daemon thread will survive until bridge shutdown "
                        "(Camoufox child PID may leak until then)",
                        session_id)
            # Tier 9 (T9-4 / L-res-2): append under _sessions_lock. The
            # reaper loop iterates a snapshot under the same lock, and
            # the atexit handler reads it — unlocked mutations during
            # snapshot could drop the just-appended session.
            with _sessions_lock:
                _ORPHANED_SESSIONS.append(sess)
    except Exception as e:
        log.warning("session close %s failed: %s", session_id, e)
    return True


class _PageProxy:
    """Stand-in for a Playwright Page that marshals every method call to
    the session's worker thread. Tool bodies can call this exactly the
    same way they'd call a real Page — the proxy makes the cross-thread
    hop transparent.

    Limitation: methods on a Locator returned by this proxy must be
    chained inside a single closure passed to run_in_session. The proxy
    does NOT recursively wrap the Locator's own attribute access, because
    that would require shimming the entire Playwright surface. Tools that
    do `page.locator(...).fill(...)` chain inside a `_work(page)` closure
    instead of going through the proxy. The proxy handles direct page
    methods (goto, evaluate, screenshot, title, url, wait_for_load_state,
    wait_for_selector, wait_for_timeout) which cover most simple use.
    """
    def __init__(self, session: _BrowserSession):
        self._sess = session

    def __getattr__(self, name: str):
        sess = self._sess

        def _marshal(*args, **kwargs):
            return run_in_session(
                sess.session_id,
                lambda page: getattr(page, name)(*args, **kwargs))
        return _marshal

    @property
    def url(self):
        return run_in_session(
            self._sess.session_id, lambda page: page.url)


@contextmanager
def _page_context(session_id: str = "") -> Iterator[Any]:
    """Yield a Playwright Page (or thread-marshaling proxy in session mode).

    Session mode (session_id non-empty): yields a _PageProxy that marshals
    method calls to the session's worker thread. The page itself stays
    pinned to the worker thread for its lifetime, so Playwright's
    same-thread requirement is honored even when this function is called
    from a different HTTP handler thread.

    Ephemeral mode (session_id empty): opens a fresh Camoufox via
    _open_browser_session(), yields a new page on the calling thread,
    tears down on exit. This is the legacy path every tool used before
    sessions existed and is fine because everything happens in one thread.
    """
    if session_id:
        sess = get_session(session_id)
        try:
            yield _PageProxy(sess)
        finally:
            # Same lock discipline as run_in_session — self-audit 2026-04-19.
            with _sessions_lock:
                sess.last_used = time.time()
    else:
        with _open_browser_session() as browser:
            page = browser.new_page()
            yield page


# ── Tool 1: browser_browse ─────────────────────────────────────────

def _managed_browser_grant():
    from agent.agent_context import get_browser_grant

    grant = get_browser_grant()
    if grant is None:
        raise RuntimeError(
            "workspace preview requires an active managed-operation browser grant"
        )
    return grant


@_maybe_register(
    "workspace_preview_start",
    "Start one bounded development preview owned by the current managed turn. "
    "The script must already exist in package.json. Returns the exact ready "
    "loopback URL and preview_id. The first readiness wait is capped below the "
    "agent tool timeout; if ready=false, call workspace_preview_status with the "
    "same preview_id instead of starting another preview. Only the returned URL "
    "may bypass public-URL SSRF checks, and the preview is stopped automatically "
    "when the turn closes.",
    category="browser",
)
def workspace_preview_start(
    script: str = "dev",
    port: int = 3000,
    timeout_ms: int = 25000,
) -> str:
    try:
        from remote_api.agent_runtimes import _native_workspace_preview_start

        # SafeInterpreter's ordinary per-tool ceiling is 30 seconds.  Keep this
        # first wait below that boundary; cold development boots continue via
        # the owned status tool rather than leaking a timed-out worker thread
        # and tempting the model to launch a duplicate preview.
        bounded_timeout_ms = max(1000, min(int(timeout_ms), 25000))
        result = _native_workspace_preview_start(
            _managed_browser_grant(),
            {
                "script": script,
                "port": port,
                "timeout_ms": bounded_timeout_ms,
            },
        )
        return json.dumps(result, ensure_ascii=True, sort_keys=True)
    except Exception as exc:  # noqa: BLE001 - tools return bounded errors
        return _format_error("workspace_preview_start", exc)


@_maybe_register(
    "workspace_preview_status",
    "Wait up to 25 seconds for one preview owned by the current managed turn, "
    "then return its current state. Requires the exact preview_id returned by "
    "workspace_preview_start. If ready=false, call this at most twice; never "
    "call workspace_preview_start again for the same preview.",
    category="browser",
)
def workspace_preview_status(
    preview_id: str,
    wait_ms: int = 25000,
) -> str:
    try:
        from remote_api.agent_runtimes import _native_workspace_preview_status

        bounded_wait_ms = max(0, min(int(wait_ms), 25000))
        result = _native_workspace_preview_status(
            _managed_browser_grant(),
            {"preview_id": preview_id, "wait_ms": bounded_wait_ms},
        )
        return json.dumps(result, ensure_ascii=True, sort_keys=True)
    except Exception as exc:  # noqa: BLE001 - tools return bounded errors
        return _format_error("workspace_preview_status", exc)


@_maybe_register(
    "workspace_preview_stop",
    "Stop and clean up one preview owned by the current managed turn. Requires "
    "the exact preview_id returned by workspace_preview_start.",
    category="browser",
)
def workspace_preview_stop(preview_id: str) -> str:
    try:
        from remote_api.agent_runtimes import _native_workspace_preview_stop

        result = _native_workspace_preview_stop(
            _managed_browser_grant(), {"preview_id": preview_id},
        )
        return json.dumps(result, ensure_ascii=True, sort_keys=True)
    except Exception as exc:  # noqa: BLE001 - tools return bounded errors
        return _format_error("workspace_preview_stop", exc)


@_maybe_register(
    "browser_browse",
    "Open a URL in a stealth Camoufox browser, wait for document readiness, and "
    "return JSON with: final URL, page title, visible text, a compact "
    "same-origin `links` array of {text, href}, and a PNG screenshot "
    "path. Same-origin hrefs stay path+query. Set full_page=false for a "
    "faster viewport-only Canvas frame. Set "
    "include_external_links=true to also return off-origin http(s) hrefs "
    "as absolute URLs; the default remains same-origin only. Use this "
    "instead of web_fetch when the site needs JS rendering or has bot "
    "detection. IMPORTANT: when you need to navigate "
    "to a link you saw, ALWAYS pick the href from the `links` array — "
    "NEVER guess or fabricate URLs from the visible text. Knobs: "
    "wait_selector for a specific element; wait_ms for extra settle time "
    "after document readiness. max_text_chars (default 3000, up to 200000) and "
    "max_links (default 40, up to 500) let large-context agents pull more "
    "data per call without recompiling. session_id: pass an id from "
    "browser_session_open to reuse the same browser, cookie jar, and CSRF "
    "state — required for multi-step flows like login or form submission. "
    "For action-by-action automation, prefer browser_snapshot because it "
    "auto-opens a session and returns deterministic refs. If this tool already "
    "returned the desired link text, use browser_click with that exact text; "
    "do not pay for instruction-only browser_act planning.",
    category="browser",
)
def browser_browse(url: str = "", wait_selector: str = "",
                   wait_ms: int = 0, timeout_ms: int = 30000,
                   session_id: str = "",
                   max_text_chars: int = _DEFAULT_MAX_TEXT_CHARS,
                   max_links: int = _DEFAULT_MAX_LINKS,
                   include_external_links: bool = False,
                   full_page: bool = True) -> str:
    max_text_chars = _coerce_int(max_text_chars,
                                 _DEFAULT_MAX_TEXT_CHARS,
                                 0, _HARD_MAX_TEXT_CHARS)
    max_links = _coerce_int(max_links, _DEFAULT_MAX_LINKS,
                            0, _HARD_MAX_LINKS)
    include_external_links = coerce_bool(
        include_external_links, default=False)
    full_page = coerce_bool(full_page, default=True)
    # Coerce numeric kwargs: the agent's tool-call deserializer can hand us
    # strings like "8000" for int-typed params, and downstream comparisons
    # (`wait_ms > 0`) then crash with `'>' not supported between str and int`.
    try:
        wait_ms = int(wait_ms) if wait_ms else 0
    except (TypeError, ValueError):
        wait_ms = 0
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 30000
    except (TypeError, ValueError):
        timeout_ms = 30000
    session_id = clean_session_id(session_id)
    allow_private = _managed_preview_private_allowed(url)
    if session_id and allow_private:
        _associate_managed_preview_session(session_id, url)
    if not url and not session_id:
        return "ERROR: browser_browse requires either url or session_id"
    log.info(
        "BROWSER_BROWSE url=%s wait_sel=%r wait_ms=%d full=%s session=%s",
        url[:200], wait_selector, wait_ms, full_page, session_id or "-",
    )

    png = _new_screenshot_path("browse")

    # Phase 7.5.4: one closure that does goto + wait + title + url +
    # innerText + link-extract + screenshot in the worker thread. In
    # session mode this collapses 6+ cross-thread round-trips into one;
    # in ephemeral mode the function runs directly on the calling
    # thread. Either way, same code path.
    def _do_browse(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL, timeout=timeout_ms,
                allow_private=allow_private,
            )
        if wait_selector:
            page.wait_for_selector(wait_selector, timeout=timeout_ms)
        # Extra settle for pages that keep computing after document readiness
        # (CreepJS trust score, sannysoft fingerprint table, etc.).
        if wait_ms and wait_ms > 0:
            try:
                page.wait_for_timeout(min(wait_ms, 30000))
            except Exception as e:
                log.warning("browser_browse wait_for_timeout failed: %s", e)
        local_title = page.title() or ""
        local_final_url = page.url
        # Prefer body.innerText, fall back to documentElement for pages
        # that use framesets or that somehow land without a body.
        try:
            local_text = page.evaluate(
                "() => { const r = document.body || document.documentElement; "
                "return r ? (r.innerText || r.textContent || '') : ''; }"
            ) or ""
        except Exception as e:
            log.warning("browser_browse text extraction failed: %s", e)
            local_text = ""
        local_links = _safe_extract_links(
            page,
            max_links=max_links,
            include_external_links=include_external_links,
        )
        screenshot_path = png
        try:
            _safe_screenshot(page, screenshot_path, full_page=full_page)
        except Exception as e:
            log.warning("browser_browse screenshot failed: %s", e)
            try:
                os.unlink(screenshot_path)
            except OSError:
                pass
            screenshot_path = ""
        return {
            "title": local_title,
            "final_url": local_final_url,
            "text": local_text,
            "links": local_links,
            "screenshot_path": screenshot_path,
        }

    try:
        if session_id:
            payload = run_in_session(
                session_id, _do_browse,
                timeout=timeout_ms / 1000 + 10,
            )
        else:
            with _open_browser_session() as browser:
                payload = _do_browse(browser.new_page())
    except Exception as e:
        return _format_error("browser_browse", e)

    text, truncated = _collapse_whitespace(payload["text"], max_text_chars)
    # Wave 11.G12 — record this action for codegen replay.
    try:
        from tools.browser_journal import record_action
        record_action(session_id, "browse",
                      {"url": url or payload.get("final_url", "")},
                      result_summary=f"loaded {payload.get('title', '')[:80]}",
                      page_url=payload.get("final_url", ""))
    except Exception:
        pass
    from tools.web_search_providers import classify_browser_page_evidence
    page_evidence = classify_browser_page_evidence(
        url=payload["final_url"],
        title=payload["title"] or "",
        text=payload["text"] or "",
    )
    # Challenge/blocked pages publish only the typed evidence label; the
    # generic body text is suppressed so the agent acts on the normalized
    # state rather than scraping a bot-challenge interstitial.
    if page_evidence.get("state") in ("challenge", "blocked"):
        text = ""
    return json.dumps({
        "url": payload["final_url"],
        "title": payload["title"],
        "text": text,
        "truncated": truncated,
        "links": payload["links"],
        "screenshot_path": payload["screenshot_path"] or None,
        "screenshot_full_page": full_page,
        "session_id": session_id or None,
        "page_evidence": page_evidence,
    })


# ── Tool 2: browser_screenshot ─────────────────────────────────────

@_maybe_register(
    "browser_screenshot",
    "Stealth screenshot via Camoufox. Returns JSON with the PNG "
    "path. Use this instead of the plain-Chromium `screenshot` tool when "
    "the target site has bot detection. Pair with describe_image or a "
    "UI-localizer model for visual parsing; do not pass the PNG to read_file. "
    "Canvas renders the returned path directly. For a relevant-section Canvas "
    "capture, pass focus_text; the matching text is scrolled into view and "
    "a viewport screenshot is taken. session_id: pass an id from "
    "browser_session_open to screenshot within an existing session.",
    category="browser",
)
def browser_screenshot(url: str = "", full_page: bool = True,
                       timeout_ms: int = 30000, session_id: str = "",
                       focus_text: str = "") -> str:
    session_id = clean_session_id(session_id)
    allow_private = _managed_preview_private_allowed(url)
    if session_id and allow_private:
        _associate_managed_preview_session(session_id, url)
    full_page = coerce_bool(full_page, default=True)
    focus_text = str(focus_text or "").strip()[:300]
    if not url and not session_id:
        return "ERROR: browser_screenshot requires either url or session_id"
    # A focus target is meaningful only for a viewport capture. Make that
    # deterministic rather than expecting every model to also remember to
    # override the historical full-page default.
    capture_full_page = full_page and not focus_text
    log.info("BROWSER_SCREENSHOT url=%s full=%s session=%s focus=%r",
             url[:200], capture_full_page, session_id or "-", focus_text[:80])
    # Session screenshots are a live Canvas surface: successive calls replace
    # one file atomically, so the UI refreshes instead of retaining stale frame
    # paths. One-shot captures remain unique artifacts.
    png = (_canvas_screenshot_path(session_id) if session_id
           else _new_screenshot_path("shot"))

    # Phase 7.5.4: single-closure execution — goto + screenshot + read
    # page.url all inside one run_in_session hop when in session mode.
    def _do_shot(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL, timeout=timeout_ms,
                allow_private=allow_private,
            )
        focus_found = False
        focus_error = ""
        if focus_text:
            try:
                target = None
                # Prefer a visible section heading over navigation/TOC copies.
                # Documentation pages commonly keep a hidden duplicate menu in
                # the DOM; blindly selecting `.first` waits on that invisible
                # element and produces an irrelevant top-of-page screenshot.
                candidate_groups = []
                try:
                    candidate_groups.append(page.get_by_role(
                        "heading", name=focus_text, exact=False))
                except Exception:
                    pass
                try:
                    candidate_groups.append(page.get_by_text(
                        focus_text, exact=False))
                except Exception:
                    pass
                for candidates in candidate_groups:
                    try:
                        count = min(max(int(candidates.count()), 0), 25)
                    except Exception:
                        count = -1
                    if count < 0:
                        target = candidates.first
                        break
                    for index in range(count):
                        candidate = candidates.nth(index)
                        try:
                            if candidate.is_visible():
                                target = candidate
                                break
                        except Exception:
                            continue
                    if target is not None:
                        break
                if target is None:
                    raise RuntimeError(
                        f"no visible element matched focus_text={focus_text!r}"
                    )
                target.scroll_into_view_if_needed(
                    timeout=min(max(int(timeout_ms), 250), 5000),
                )
                focus_found = True
            except Exception as exc:
                # Evidence capture remains useful even when page wording has
                # drifted. Report the miss so callers never mistake a generic
                # viewport for a focused one.
                focus_error = str(exc)[:500]
        _safe_screenshot(page, png, full_page=capture_full_page)
        try:
            viewport = page.evaluate(
                "() => ({width: window.innerWidth || 0, "
                "height: window.innerHeight || 0, "
                "bodyText: (document.body && "
                "(document.body.innerText || document.body.textContent) || '')"
                ".slice(0, 4000)})"
            )
        except Exception as exc:
            # Viewport dimensions are presentation telemetry. A successful
            # screenshot remains valid when a page is closing, a test double
            # omits evaluate(), or the browser rejects this optional probe.
            log.debug("browser_screenshot viewport probe failed: %s", exc)
            viewport = {}
        page_text = ""
        if isinstance(viewport, dict):
            # Body text is classification input, not viewport telemetry.  Keep
            # it out of the public tool result, whose viewport contract is
            # limited to dimensions.
            page_text = str(viewport.pop("bodyText", "") or "")[:4000]
        try:
            page_title = page.title() or ""
        except Exception:
            page_title = ""
        return {
            "final_url": page.url,
            "title": page_title,
            "page_text": page_text,
            "focus_found": focus_found,
            "focus_error": focus_error,
            "viewport": viewport if isinstance(viewport, dict) else {},
        }

    try:
        if session_id:
            payload = run_in_session(
                session_id, _do_shot, timeout=timeout_ms / 1000 + 10,
            )
        else:
            with _open_browser_session() as browser:
                payload = _do_shot(browser.new_page())
    except Exception as e:
        try:
            os.unlink(png)
        except OSError:
            pass
        return _format_error("browser_screenshot", e)
    image_width, image_height = _png_dimensions(png)
    from tools.web_search_providers import classify_browser_page_evidence

    result = {"path": png, "canvas_path": png,
              "url": payload["final_url"],
              "session_id": session_id or None,
              "full_page": capture_full_page,
              "viewport": payload.get("viewport") or {},
              "image": {
                  "width": image_width,
                  "height": image_height,
              },
              "page_evidence": classify_browser_page_evidence(
                  url=payload["final_url"],
                  title=payload.get("title") or "",
                  text=payload.get("page_text") or "",
              )}
    if focus_text:
        result["focus_text"] = focus_text
        result["focus_found"] = bool(payload.get("focus_found"))
        if payload.get("focus_error"):
            result["focus_error"] = payload["focus_error"]
    return json.dumps(result)


# ── Tool 3: browser_click ──────────────────────────────────────────

@_maybe_register(
    "browser_click",
    "Click an element identified by a CSS selector or by visible text. "
    "`target` is either a CSS selector (if it starts with '.', '#', '[' or "
    "a tag name) or visible text to match case-insensitively. If `url` is "
    "given the page navigates there first; otherwise the current page "
    "(session mode) is used. Returns JSON with the URL and title after the "
    "click, plus a screenshot path. Popups are adopted as stable tabs and "
    "reported in popup_events/opened_tabs. session_id: pass an id from "
    "browser_session_open to click within an existing session (required "
    "for clicks that depend on prior form fills or CSRF state).",
    category="browser",
)
def browser_click(url: str = "", target: str = "", timeout_ms: int = 30000,
                  session_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    allow_private = _managed_preview_private_allowed(url)
    if session_id and allow_private:
        _associate_managed_preview_session(session_id, url)
    log.info("BROWSER_CLICK url=%s target=%r session=%s",
             url[:200], target[:80], session_id or "-")
    if not target:
        return "ERROR: browser_click requires a non-empty target"
    if not url and not session_id:
        return "ERROR: browser_click requires either url or session_id"
    png = _new_screenshot_path("click")

    # The actual click logic runs on whichever thread owns the page —
    # the calling thread for ephemeral mode, the worker thread for session
    # mode. Wrapping it in one closure means the locator chain
    # `page.locator(...).first.click(...)` doesn't cross a thread boundary.
    selector_like = (target.startswith(".") or target.startswith("#")
                     or target.startswith("[") or target.startswith("*")
                     or (target[0].isalpha() and any(c in target for c in "[.#>:")))

    def _do_click(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL, timeout=timeout_ms,
                allow_private=allow_private,
            )
        clicked = False
        if selector_like:
            try:
                _first_with_warn(page.locator(target), target).click(timeout=timeout_ms)
                clicked = True
            except Exception as e:
                log.debug("browser_click selector '%s' miss: %s", target, e)
        if not clicked:
            _first_with_warn(
                page.get_by_text(target, exact=False),
                f"text={target!r}",
            ).click(timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except Exception:
            pass  # not every click triggers a navigation
        try:
            _safe_screenshot(page, png, full_page=True)
        except Exception as e:
            log.warning("browser_click screenshot failed: %s", e)
        return {"url": page.url, "title": page.title() or ""}

    try:
        if session_id:
            result = run_in_session(session_id, _do_click,
                                     timeout=timeout_ms / 1000 + 10)
        else:
            with _open_browser_session() as browser:
                result = _do_click(browser.new_page())
    except Exception as e:
        try:
            os.unlink(png)
        except OSError:
            pass
        return _format_error("browser_click", e)
    popup_state = _consume_popup_state(session_id) if session_id else {}
    popup_events = popup_state.get("popup_events") or []
    opened_tabs = [
        event for event in popup_events
        if isinstance(event, dict) and event.get("status") == "registered"
    ]
    if opened_tabs:
        # The popup handler activates the new tab. Refresh the screenshot and
        # final URL from that active page so Canvas/result state cannot show
        # the opener while the next tool call targets the popup.
        def _capture_active(page):
            try:
                _safe_screenshot(page, png, full_page=True)
            except Exception as exc:
                log.warning("browser_click popup screenshot failed: %s", exc)
            return {"url": page.url, "title": page.title() or ""}
        try:
            result = run_in_session(
                session_id, _capture_active,
                timeout=timeout_ms / 1000 + 10,
            )
        except Exception as exc:
            log.debug("browser_click popup refresh failed: %s", exc)
    # Wave 11.G12 — record click for codegen replay.
    try:
        from tools.browser_journal import record_action
        record_action(session_id, "click",
                      {"selector": target},
                      result_summary=f"clicked {target[:80]}",
                      page_url=result.get("url", ""))
    except Exception:
        pass
    output = {
        "url": result["url"],
        "title": result["title"],
        "screenshot_path": png if os.path.exists(png) else None,
        "session_id": session_id or None,
    }
    if popup_state:
        output["active_tab_id"] = popup_state.get("active_tab_id")
    if popup_events:
        output["popup_events"] = popup_events
        output["opened_tabs"] = opened_tabs
    return json.dumps(output)


# ── Tool 4: browser_fill_form ──────────────────────────────────────

@_maybe_register(
    "browser_fill_form",
    "Fill a form with a {field_label_or_selector: value} mapping and "
    "optionally submit. Field keys may be CSS selectors (starting with "
    "'.', '#', '[') or visible labels. If `url` is given the page navigates "
    "there first; otherwise the current page (session mode) is used. "
    "Returns JSON with the URL and title after submit. Popups become stable "
    "active tabs and are reported in popup_events/opened_tabs. Never use this to "
    "solve CAPTCHAs — the browser-agent profile denies that path explicitly. "
    "session_id: pass an id from browser_session_open to fill within an "
    "existing session — REQUIRED for any form with a CSRF token or a "
    "session-bound cookie (e.g. most WordPress/Django/Rails contact forms), "
    "because a fresh browser per tool call won't have the matching token.",
    category="browser",
)
def browser_fill_form(fields: Dict[str, str] | str, url: str = "",
                      submit: bool = True, submit_target: str = "",
                      timeout_ms: int = 30000, session_id: str = "",
                      max_text_chars: int = _DEFAULT_MAX_TEXT_CHARS,
                      max_links: int = _DEFAULT_MAX_LINKS) -> str:
    session_id = clean_session_id(session_id)
    allow_private = _managed_preview_private_allowed(url)
    if session_id and allow_private:
        _associate_managed_preview_session(session_id, url)
    submit = coerce_bool(submit, default=True)
    max_text_chars = _coerce_int(max_text_chars,
                                 _DEFAULT_MAX_TEXT_CHARS,
                                 0, _HARD_MAX_TEXT_CHARS)
    max_links = _coerce_int(max_links, _DEFAULT_MAX_LINKS,
                            0, _HARD_MAX_LINKS)
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except json.JSONDecodeError:
            return "ERROR: browser_fill_form 'fields' must be a dict or JSON object"
    if not isinstance(fields, dict) or not fields:
        return "ERROR: browser_fill_form requires a non-empty fields dict"
    if not url and not session_id:
        return "ERROR: browser_fill_form requires either url or session_id"
    for key, value in fields.items():
        if not isinstance(value, (str, int, float, bool)):
            return f"ERROR: field {key!r} value must be scalar"
    log.info("BROWSER_FILL_FORM url=%s fields=%d submit=%s session=%s",
             url[:200], len(fields), submit, session_id or "-")

    # Defensive copy: the _do_form closure captures `fields` and runs on
    # the session's worker thread, so a caller that mutates the original
    # dict between queueing and execution would race the worker. Shallow
    # copy is enough — values are scalars.
    fields = dict(fields)
    png = _new_screenshot_path("form")
    submit_target_resolved = submit_target or "button[type=submit], input[type=submit]"

    # Whole flow runs inside one closure so locator chains never cross
    # threads. Returns a dict the outer caller serializes to JSON.
    def _do_form(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL, timeout=timeout_ms,
                allow_private=allow_private,
            )
        for k, v in fields.items():
            sel_like = k.startswith((".", "#", "["))
            if sel_like:
                locator = _first_with_warn(page.locator(k), k)
            else:
                locator = _first_with_warn(
                    page.get_by_label(k, exact=False),
                    f"label={k!r}",
                )
            # Phase 7.5: dispatch by input type. A simple .fill() fails on
            # <input type="checkbox"> ("input is not a text field") and
            # doesn't change state on <select>. We probe the element and
            # use the right Playwright method; on any shape we don't
            # know about we fall back to .fill() (old behavior).
            try:
                el_type = (locator.evaluate(
                    "el => (el.tagName === 'SELECT' ? 'select-one' "
                    ": (el.type || '').toLowerCase())"
                ) or "").strip()
            except Exception:
                el_type = ""
            if el_type == "checkbox":
                want = coerce_bool(v, default=True)
                if want:
                    locator.check(timeout=timeout_ms)
                else:
                    locator.uncheck(timeout=timeout_ms)
            elif el_type == "radio":
                locator.check(timeout=timeout_ms)
            elif el_type == "select-one" or el_type == "select-multiple":
                locator.select_option(str(v), timeout=timeout_ms)
            else:
                locator.fill(str(v), timeout=timeout_ms)
        if submit:
            _first_with_warn(
                page.locator(submit_target_resolved),
                submit_target_resolved,
            ).click(timeout=timeout_ms)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
            except Exception:
                pass  # not every submit triggers a full navigation
            # Some forms do AJAX submits that don't trigger a navigation;
            # let a flash-message DOM mutation land before we screenshot.
            try:
                page.wait_for_timeout(1500)
            except Exception as e:
                log.warning("browser_fill_form post-submit wait failed: %s", e)
        try:
            body_text = page.evaluate(
                "() => { const r = document.body || document.documentElement; "
                "return r ? (r.innerText || r.textContent || '') : ''; }"
            ) or ""
        except Exception as e:
            log.warning("browser_fill_form text extraction failed: %s", e)
            body_text = ""
        body_text, _ = _collapse_whitespace(body_text, max_text_chars)
        links_after = _safe_extract_links(page, max_links=max_links)
        try:
            _safe_screenshot(page, png, full_page=True)
        except Exception as e:
            log.warning("browser_fill_form screenshot failed: %s", e)
        return {
            "url": page.url,
            "title": page.title() or "",
            "text": body_text,
            "links": links_after,
        }

    try:
        if session_id:
            result = run_in_session(session_id, _do_form,
                                     timeout=timeout_ms / 1000 + 10)
        else:
            with _open_browser_session() as browser:
                result = _do_form(browser.new_page())
    except Exception as e:
        try:
            os.unlink(png)
        except OSError:
            pass
        return _format_error("browser_fill_form", e)
    popup_state = _consume_popup_state(session_id) if session_id else {}
    popup_events = popup_state.get("popup_events") or []
    opened_tabs = [
        event for event in popup_events
        if isinstance(event, dict) and event.get("status") == "registered"
    ]
    if opened_tabs:
        def _capture_active_form_result(page):
            try:
                body_text = page.evaluate(
                    "() => { const r = document.body || document.documentElement; "
                    "return r ? (r.innerText || r.textContent || '') : ''; }"
                ) or ""
            except Exception:
                body_text = ""
            body_text, _ = _collapse_whitespace(body_text, max_text_chars)
            links_after = _safe_extract_links(page, max_links=max_links)
            try:
                _safe_screenshot(page, png, full_page=True)
            except Exception as exc:
                log.warning("browser_fill_form popup screenshot failed: %s", exc)
            return {
                "url": page.url,
                "title": page.title() or "",
                "text": body_text,
                "links": links_after,
            }
        try:
            result = run_in_session(
                session_id, _capture_active_form_result,
                timeout=timeout_ms / 1000 + 10,
            )
        except Exception as exc:
            log.debug("browser_fill_form popup refresh failed: %s", exc)
    # Wave 11.G12 — record each filled field as a separate journal
    # entry so the codegen output mirrors a real user's keystrokes.
    try:
        from tools.browser_journal import record_action
        for sel, val in (fields or {}).items():
            record_action(session_id, "fill",
                          {"selector": sel, "value": val},
                          result_summary=f"filled {sel}",
                          page_url=result.get("url", ""))
    except Exception:
        pass
    output = {
        "url": result["url"],
        "title": result["title"],
        "submitted": submit,
        "text": result["text"],
        "links": result["links"],
        "screenshot_path": png if os.path.exists(png) else None,
        "session_id": session_id or None,
    }
    if popup_state:
        output["active_tab_id"] = popup_state.get("active_tab_id")
    if popup_events:
        output["popup_events"] = popup_events
        output["opened_tabs"] = opened_tabs
    return json.dumps(output)


# ── Session management tools ──────────────────────────────────────

@_maybe_register(
    "browser_session_open",
    "Open a turn-scoped Camoufox browser session that survives across "
    "multiple tool calls in the current turn. Returns JSON {session_id}. "
    "TQ closes the session automatically when the turn ends; Canvas "
    "artifacts remain available. Pass the id to "
    "browser_browse/browser_click/browser_fill_form/browser_screenshot/"
    "browser_extract_html via their session_id kwarg so cookies, CSRF "
    "tokens, and page state are preserved. Use this for multi-step flows that "
    "begin with browse/click/fill: login, CSRF-protected forms, checkout, "
    "dashboards. Do not call this before browser_snapshot; browser_snapshot "
    "auto-opens a session and returns its id. Close with "
    "browser_session_close when done so resources are released before the "
    "turn ends. Idle sessions also auto-expire after 5 minutes as a second "
    "safety net. For exact responsive "
    "qualification, provide viewport_width and viewport_height together.",
    category="browser",
)
def browser_session_open(
    viewport_width: int = 0,
    viewport_height: int = 0,
) -> str:
    try:
        sess = _open_session(viewport_width, viewport_height)
        try:
            _track_managed_browser_session(sess.session_id)
        except Exception:
            _close_session(sess.session_id)
            raise
    except Exception as e:
        return _format_error("browser_session_open", e)
    try:
        viewport = run_in_session(
            sess.session_id,
            lambda page: page.evaluate(
                "() => ({width: window.innerWidth || 0, height: window.innerHeight || 0})"
            ),
            timeout=5.0,
        )
    except Exception:
        viewport = {}
    return json.dumps({
        "session_id": sess.session_id,
        "created_at": sess.created_at,
        "ttl_seconds": _SESSION_TTL_SECONDS,
        "viewport": viewport if isinstance(viewport, dict) else {},
    })


@_maybe_register(
    "browser_session_close",
    "Close a turn-scoped browser session opened with browser_session_open. "
    "Frees the Camoufox process and its resources. Returns JSON "
    "{closed: bool}. Safe to call on an already-closed or unknown session "
    "(returns closed=false without erroring).",
    category="browser",
)
def browser_session_close(session_id: str) -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_session_close requires a session_id"
    _forget_managed_browser_session(session_id)
    closed = _close_session(session_id)
    return json.dumps({"closed": closed, "session_id": session_id})


@_maybe_register(
    "browser_session_list",
    "List currently active persistent browser sessions. Returns JSON with "
    "an array of {session_id, created_at, last_used, age_seconds, "
    "idle_seconds} entries. Useful for diagnosing session leaks or seeing "
    "which sessions the agent has forgotten to close.",
    category="browser",
)
def browser_session_list() -> str:
    _sweep_expired_sessions()
    now = time.time()
    with _sessions_lock:
        items = [
            {
                "session_id": s.session_id,
                "created_at": s.created_at,
                "last_used": s.last_used,
                "age_seconds": round(now - s.created_at, 1),
                "idle_seconds": round(now - s.last_used, 1),
            }
            for s in _SESSIONS.values()
        ]
    return json.dumps({"sessions": items, "count": len(items),
                       "ttl_seconds": _SESSION_TTL_SECONDS})


# ── Tool 5.5: browser_health_check ─────────────────────────────────

@_maybe_register(
    "browser_health_check",
    "Probe the stealth browser stack: confirms Camoufox is installed, the "
    "patched Firefox binary exists, and can launch and reach about:blank. "
    "Returns JSON with {ok, version, executable_path}. Call this BEFORE "
    "starting a long research session to fail fast on setup errors.",
    category="browser",
)
def browser_health_check() -> str:
    from agent.browser_launcher import get_camoufox_executable
    info: Dict[str, Any] = {"ok": False}
    try:
        info["executable_path"] = get_camoufox_executable()
    except Exception as e:
        info["error"] = f"binary missing: {e}"
        return json.dumps(info)
    try:
        from camoufox.pkgman import installed_verstr  # type: ignore
        info["version"] = installed_verstr()
    except Exception:
        info["version"] = "unknown"
    try:
        with _open_browser_session() as browser:
            page = browser.new_page()
            # Playwright creates a new page at about:blank. Navigating to the
            # same URL adds an unnecessary load wait and has timed out on an
            # otherwise healthy freshly launched Camoufox process.
            info["page_url"] = str(getattr(page, "url", "") or "about:blank")
            page.close()
    except Exception as e:
        info["error"] = f"launch failed: {e}"
        return json.dumps(info)
    info["ok"] = True
    return json.dumps(info)


# ── Tool 5.6: locate_element_in_screenshot (Holo2 / UI localizer) ──

import re as _re

_JSON_OBJECT_RE = _re.compile(r"\{[^{}]*\}", _re.DOTALL)

_DEFAULT_LOCATOR_PROMPT = (
    "You are a UI localization model. The image is a full-page screenshot "
    "that is exactly __WIDTH__ pixels wide and __HEIGHT__ pixels tall. Your "
    "job is to find the pixel coordinates of this element: __TARGET__.\n\n"
    "Respond with EXACTLY one line of valid JSON and nothing else. No prose, "
    "no markdown, no code fences, no explanation. The JSON must have three "
    "integer/float keys:\n"
    '  {"x": <int pixel from left edge>, "y": <int pixel from top edge>, "confidence": <0..1>}\n\n'
    'Example valid response: {"x": 640, "y": 480, "confidence": 0.9}\n'
    "If you cannot find the element, reply with exactly: "
    '{"x": -1, "y": -1, "confidence": 0.0}'
)


def _image_dimensions(path: str) -> tuple[int, int]:
    """Return (width, height) of a PNG/JPEG without importing PIL.
    Returns (0, 0) on failure so the caller can fall back to a generic prompt."""
    try:
        with open(path, "rb") as f:
            header = f.read(32)
        if header[:8] == b"\x89PNG\r\n\x1a\n" and len(header) >= 24:
            import struct
            w, h = struct.unpack(">II", header[16:24])
            return int(w), int(h)
        if header[:3] == b"\xff\xd8\xff":
            # JPEG: full-scan for SOF marker. Read the whole file lazily.
            with open(path, "rb") as f:
                data = f.read()
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6,
                              0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h = int.from_bytes(data[i + 5:i + 7], "big")
                    w = int.from_bytes(data[i + 7:i + 9], "big")
                    return int(w), int(h)
                seg_len = int.from_bytes(data[i + 2:i + 4], "big")
                i += 2 + seg_len
    except Exception as e:
        log.debug("image_dimensions probe failed for %s: %s", path, e)
    return 0, 0


def _extract_json_object(text: str) -> dict | None:
    """Best-effort: pull the first JSON object out of a model reply.
    Handles markdown fences, leading/trailing prose, and nested JSON in code blocks."""
    if not text:
        return None
    # Strip common markdown/prose prefixes aggressively
    stripped = text.strip()
    # Code fence with optional language tag
    if stripped.startswith("```"):
        stripped = stripped.split("```", 2)
        stripped = stripped[1] if len(stripped) > 1 else ""
        if stripped.startswith(("json", "JSON")):
            stripped = stripped[4:]
        stripped = stripped.strip()
        if stripped.endswith("```"):
            stripped = stripped[:-3].strip()
    # Direct parse
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Regex fallback: first {...} in the whole reply
    m = _JSON_OBJECT_RE.search(text)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


@_maybe_register(
    "locate_element_in_screenshot",
    "Ask a UI-localizer vision model (Holo2 or similar) for the pixel "
    "coordinates of a target element on a page screenshot. Routes to a "
    "fleet endpoint advertising the 'ui_localization' capability, falling "
    "back to any 'vision' endpoint if none is loaded. Returns JSON "
    "{x, y, confidence, model_url} or an ERROR. Use this ONLY when "
    "browser_click by selector and by text both fail. When the model "
    "cannot find the element it returns x=-1 y=-1 with confidence=0.",
    category="browser",
)
def locate_element_in_screenshot(screenshot_path: str, target: str) -> str:
    log.info("BROWSER_LOCATE path=%s target=%r", screenshot_path[:120], target[:100])
    if not os.path.isfile(screenshot_path):
        return f"ERROR: screenshot not found: {screenshot_path}"
    if not target:
        return "ERROR: target description is required"
    # (bug: arbitrary-file exfiltration via the vision model surface —
    # self-audit 2026-04-19. Any tool caller (including prompt-injected
    # agents) could pass ``/etc/passwd`` or ``memory/plugins.json`` and
    # have the file base64-encoded and sent to the upstream vision
    # model, which may cache/log the content. Containment: resolved
    # realpath must live under _SCREENSHOT_DIR. Symlinks are resolved
    # so an attacker can't chase a screenshot-looking symlink out of
    # the dir.)
    try:
        real = os.path.realpath(screenshot_path)
        root = os.path.realpath(str(_SCREENSHOT_DIR))
        # Use os.path.commonpath to avoid the prefix-match pitfall where
        # /tmp/foo vs /tmp/foobar both start with the same bytes.
        common = os.path.commonpath([real, root])
        if common != root:
            log.warning("BROWSER_LOCATE blocked path outside screenshot dir: %s",
                        screenshot_path)
            return (f"ERROR: screenshot_path must reside under the per-bridge "
                    f"screenshot directory; refusing to upload {screenshot_path}")
    except (ValueError, OSError) as e:
        log.warning("BROWSER_LOCATE path containment check failed: %s", e)
        return f"ERROR: invalid screenshot_path: {e}"

    # Audit 2026-04-21: read + validate the file BEFORE dispatching to the
    # router. Previously the router.route() call fired first, so a spoofed
    # file in the screenshot dir would only be rejected on machines where
    # a fleet endpoint happened to be up. Hoisting this up makes the
    # magic-byte check load-bearing for parity with ``_read_image``.
    try:
        import base64 as _b64
        with open(screenshot_path, "rb") as f:
            raw = f.read()
    except OSError as e:
        log.warning("BROWSER_LOCATE read failed: %s", e)
        return f"ERROR: cannot read screenshot file: {e}"
    mime = "image/png" if screenshot_path.lower().endswith(".png") else "image/jpeg"
    from tools.image_tools import _matches_magic as _img_matches_magic
    if not _img_matches_magic(raw, mime):
        log.warning("BROWSER_LOCATE magic-byte mismatch for %s (claimed %s)",
                    screenshot_path, mime)
        return (f"ERROR: screenshot file content does not match declared "
                f"{mime} format; refusing to forward to vision endpoint.")
    data_url = f"data:{mime};base64,{_b64.b64encode(raw).decode('ascii')}"

    try:
        from agent.agent_router import ModelRouter, fleet
        router = ModelRouter(fleet)
        # Prefer ui_localization; fall back to vision.
        try:
            client = router.route(
                f"ui localize: {target}",
                required_capabilities=["ui_localization"],
            )
        except Exception:
            client = router.route(
                f"vision locate: {target}",
                required_capabilities=["vision"],
            )
    except Exception as e:
        return _format_error("locate_element_in_screenshot", e)

    try:
        width, height = _image_dimensions(screenshot_path)
        if width > 0 and height > 0:
            prompt = (_DEFAULT_LOCATOR_PROMPT
                      .replace("__WIDTH__", str(width))
                      .replace("__HEIGHT__", str(height))
                      .replace("__TARGET__", target))
        else:
            # Unknown dimensions: drop the size hint rather than interpolating 0x0
            prompt = (_DEFAULT_LOCATOR_PROMPT
                      .replace("exactly __WIDTH__ pixels wide and __HEIGHT__ pixels tall. ", "")
                      .replace("__TARGET__", target))
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a precise UI localizer. Your sole output is a "
                    "single JSON object with integer pixel coordinates. Do "
                    "not deliberate visibly. Do not output reasoning. The "
                    "FIRST character of your reply must be '{' and the LAST "
                    "character must be '}'. Format exactly: "
                    '{"x": <int>, "y": <int>, "confidence": <float between 0 and 1>}'
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ]
        # max_tokens=4096: Qwen3.5 / o1 / Claude-style reasoning models
        # emit a long internal chain (often into a separate `reasoning_content`
        # field) before producing the JSON. With anything < ~2000 the model
        # finishes-by-length and `content` is empty.
        resp = client.chat(messages, temperature=0.0, max_tokens=4096)
    except Exception as e:
        return _format_error("locate_element_in_screenshot", e)

    text = ((resp or {}).get("content") or "").strip()
    # Reasoning models split their output into two fields: `content` (the
    # answer) and `reasoning_content` (the hidden chain-of-thought). When
    # the model uses up its token budget on reasoning, `content` is empty
    # but the JSON answer may be embedded inside `reasoning_content`. Fall
    # back to scraping the JSON object out of reasoning_content in that case.
    if not text:
        rc = ((resp or {}).get("reasoning_content") or "").strip()
        if rc:
            log.info("locate_element: content empty, scraping JSON from reasoning_content (%d chars)", len(rc))
            text = rc
    # Inline <think>...</think> wrapping (older model format)
    if "<think>" in text and "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    if not text:
        return (
            "ERROR: locator model returned an empty response. Likely causes: "
            "(1) the fleet endpoint has no ui_localization or vision capability, "
            "(2) the prompt+image exceeded the model's n_ctx, or "
            "(3) the model was interrupted. Try the describe_image tool on the "
            f"same screenshot_path={screenshot_path} with a manual prompt to "
            "sanity-check that the vision endpoint works at all."
        )

    coords = _extract_json_object(text)
    if not coords:
        return (
            f"ERROR: locator output had no JSON object. Raw reply (first 300 chars): "
            f"{text[:300]!r}"
        )
    if "x" not in coords or "y" not in coords:
        return f"ERROR: locator JSON missing x/y keys: {text[:200]}"
    try:
        x_val = int(float(coords["x"]))
        y_val = int(float(coords["y"]))
    except (TypeError, ValueError) as e:
        return f"ERROR: locator x/y not numeric: {e} (raw: {text[:200]})"
    conf_raw = coords.get("confidence", 0.0)
    try:
        confidence = float(conf_raw)
    except (TypeError, ValueError):
        confidence = 0.0
    return json.dumps({
        "x": x_val,
        "y": y_val,
        "confidence": confidence,
        "model_url": getattr(client, "base_url", "?"),
        "found": x_val >= 0 and y_val >= 0,
    })


# ── Tool 6: browser_extract_html ───────────────────────────────────

@_maybe_register(
    "browser_extract_html",
    "Fetch a URL in stealth mode and return cleaned HTML (scripts, styles, "
    "and noscript stripped). Falls back to documentElement when the page "
    "has no body (frameset / pre-DOM-ready). Use this when you need "
    "structured HTML instead of plain text — e.g. form fields, anchors, "
    "tables the policy model can reason about. Knob: wait_ms adds extra "
    "settle time after networkidle for pages that continue rendering. "
    "session_id: pass an id from browser_session_open to extract within an "
    "existing session — needed when the HTML you want is only visible after "
    "a prior click/fill, or when CSRF tokens must stay consistent.",
    category="browser",
)
def browser_extract_html(url: str = "", wait_ms: int = 0,
                         timeout_ms: int = 30000, session_id: str = "",
                         max_html_chars: int = 9_000) -> str:
    session_id = clean_session_id(session_id)
    try:
        wait_ms = int(wait_ms) if wait_ms else 0
    except (TypeError, ValueError):
        wait_ms = 0
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 30000
    except (TypeError, ValueError):
        timeout_ms = 30000
    max_html_chars = _coerce_int(max_html_chars, 9_000, 0, _HARD_MAX_TEXT_CHARS)
    if not url and not session_id:
        return "ERROR: browser_extract_html requires either url or session_id"
    log.info("BROWSER_EXTRACT_HTML url=%s wait_ms=%d session=%s",
             url[:200], wait_ms, session_id or "-")
    cleanup = (
        "() => {"
        "  const root = document.body || document.documentElement;"
        "  if (!root) return '';"
        "  const clone = root.cloneNode(true);"
        "  clone.querySelectorAll('script,style,noscript').forEach(n => n.remove());"
        "  return clone.outerHTML || '';"
        "}"
    )
    try:
        with _page_context(session_id) as page:
            if url:
                safe_goto(
                    page, url, wait_until=_DEFAULT_WAIT_UNTIL,
                    timeout=timeout_ms,
                    allow_private=_managed_preview_private_allowed(url),
                )
            if wait_ms and wait_ms > 0:
                try:
                    page.wait_for_timeout(min(wait_ms, 30000))
                except Exception as e:
                    log.warning("browser_extract_html wait_for_timeout failed: %s", e)
            html = page.evaluate(cleanup) or ""
            final_url = page.url
            title = page.title() or ""
    except Exception as e:
        return _format_error("browser_extract_html", e)
    truncated = len(html) > max_html_chars
    html = html[:max_html_chars]
    return json.dumps({
        "url": final_url,
        "title": title,
        "html": html,
        "truncated": truncated,
        "session_id": session_id or None,
    })


# ── Tool 7 (Wave 7.G1): browser_snapshot ──────────────────────────

@_maybe_register_v2(
    "browser_snapshot",
    "Capture an accessibility-tree snapshot of the current page. Returns "
    "interactive elements (buttons, links, inputs) + headings/landmarks "
    "with numeric refs tagged as data-tq-ref attrs in the live DOM. "
    "~6x cheaper in tokens than browser_browse on typical pages. Refs are "
    "session-scoped and valid until the page navigates. Use include_text=true "
    "to also emit visible text blocks (paragraphs, list items) for read-heavy "
    "pages. Use include_iframes=true to recurse same-origin child frames. "
    "When session_id is omitted, a new turn-scoped session is auto-opened and "
    "its id returned in the response — the agent should close it via "
    "browser_session_close when done; TQ also closes it at turn end. Never "
    "invent a session_id: omit it on "
    "the first call and reuse only the exact id returned. For subsequent "
    "actions against specific "
    "elements, pass ref=N (where N is the ref from the snapshot) to G2's "
    "browser_act / browser_extract / browser_observe.",
    category="browser",
)
def browser_snapshot(url: str = "", session_id: str = "",
                     include_text: bool = False,
                     include_iframes: bool = False,
                     max_nodes: int = _DEFAULT_SNAPSHOT_MAX_NODES,
                     max_out_bytes: int = _DEFAULT_SNAPSHOT_MAX_OUT_BYTES,
                     timeout_ms: int = 15000,
                     share_with_canvas: bool = False) -> str:
    session_id = clean_session_id(session_id)
    allow_private = _managed_preview_private_allowed(url)
    include_text = coerce_bool(include_text, default=False)
    include_iframes = coerce_bool(include_iframes, default=False)
    share_with_canvas = coerce_bool(share_with_canvas, default=False)
    max_nodes = _coerce_int(max_nodes, _DEFAULT_SNAPSHOT_MAX_NODES,
                            _SNAPSHOT_MIN_NODES, _SNAPSHOT_HARD_MAX_NODES)
    max_out_bytes = _coerce_int(max_out_bytes, _DEFAULT_SNAPSHOT_MAX_OUT_BYTES,
                                _SNAPSHOT_MIN_OUT_BYTES,
                                _SNAPSHOT_HARD_MAX_OUT_BYTES)
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 15000
    except (TypeError, ValueError):
        timeout_ms = 15000
    timeout_ms = max(1000, min(timeout_ms, 30000))
    # Session-mode only: refs are session-scoped and we install the
    # framenavigated handler at _open_session time. Auto-open on empty id.
    auto_opened = False
    if not session_id:
        try:
            new_sess = _open_session()
        except Exception as e:
            return _format_error("browser_snapshot", e)
        session_id = new_sess.session_id
        try:
            _track_managed_browser_session(session_id)
        except Exception as e:
            _close_session(session_id)
            return _format_error("browser_snapshot", e)
        auto_opened = True
    if session_id and allow_private:
        _associate_managed_preview_session(session_id, url)
    log.info("BROWSER_SNAPSHOT url=%s session=%s auto=%s include_text=%s "
             "include_iframes=%s max_nodes=%d max_bytes=%d",
             url[:200], session_id, auto_opened, include_text,
             include_iframes, max_nodes, max_out_bytes)
    try:
        sess = get_session(session_id)
    except KeyError as e:
        return _format_error("browser_snapshot", e)

    opts = {
        "includeText": include_text,
        "includeIframes": include_iframes,
        "maxNodes": max_nodes,
        "interactiveRoles": list(_INTERACTIVE_ROLES),
        "landmarkRoles": list(_LANDMARK_ROLES),
    }

    def _do_snapshot(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL,
                timeout=timeout_ms,
                allow_private=allow_private,
            )
        if include_iframes:
            # Main-frame DOMContentLoaded can precede a srcdoc/same-origin
            # child frame's body becoming available. Wait briefly for only
            # the frames we are allowed to traverse; cross-origin frames are
            # deliberately treated as ready and remain represented by a
            # bounded "skipped" comment in the walker.
            try:
                page.wait_for_function(
                    """() => Array.from(document.querySelectorAll('iframe')).every((f) => {
                      try {
                        const src = f.getAttribute('src') || '';
                        const sameOrigin = !src || new URL(src, document.baseURI).origin === location.origin;
                        if (!f.srcdoc && !sameOrigin) return true;
                        return !!(f.contentDocument && f.contentDocument.body);
                      } catch (_) { return true; }
                    })""",
                    timeout=min(2500, max(250, timeout_ms)),
                )
            except Exception:
                pass
        # page.evaluate returns the JSON-serializable object our JS
        # walker emits. If evaluate itself raises (network error, JS
        # syntax issue), it propagates out.
        eval_opts = dict(opts)
        ref_state = getattr(sess, "ref_state", {}) or {}
        epoch = max(0, int(ref_state.get("active_epoch", 0) or 0))
        eval_opts["refBase"] = epoch * _REF_EPOCH_STRIDE
        js_result = page.evaluate(_AX_SNAPSHOT_JS, eval_opts)
        # Accessibility-only interstitials can expose no nodes while their
        # outer document contains a small, deterministic challenge bootstrap.
        # Capture a private bounded classifier string; it is never returned as
        # snapshot content or charged to the model context.
        try:
            classification_text = page.evaluate(
                "() => (document.body && "
                "(document.body.innerText || document.body.textContent) || '')"
                ".slice(0, 4000)"
            ) or ""
        except Exception:
            classification_text = ""
        title = page.title() or ""
        final_url = page.url
        return js_result, title, final_url, str(classification_text)[:4000]

    try:
        payload, title, final_url, classification_text = run_in_session(
            session_id, _do_snapshot,
            timeout=timeout_ms / 1000 + 10,
        )
    except Exception as e:
        # An auto-opened session cannot be recovered by the caller because a
        # legacy ERROR string has no session_id. Release it immediately rather
        # than leaking a Camoufox process until the idle reaper runs. Explicit
        # sessions remain owned by their caller and are left intact.
        if auto_opened:
            _forget_managed_browser_session(session_id)
            _close_session(session_id)
        return _format_error("browser_snapshot", e)

    # Defensive shape-check — JS returned an unexpected type.
    if not isinstance(payload, dict):
        payload = {"nodes": [], "viewportWidth": 0, "viewportHeight": 0,
                   "canvasCoverage": 0, "truncated": False,
                   "interactiveCount": 0,
                   "error": f"js result type {type(payload).__name__}"}
    nodes = payload.get("nodes") or []
    vp_w = int(payload.get("viewportWidth", 0) or 0)
    vp_h = int(payload.get("viewportHeight", 0) or 0)
    canvas_coverage = float(payload.get("canvasCoverage", 0) or 0)
    interactive_count = int(payload.get("interactiveCount", 0) or 0)
    js_truncated = bool(payload.get("truncated", False))
    js_error = payload.get("error", "") or ""

    # Populate session ax_refs. Only non-comment nodes with ref > 0.
    new_refs: Dict[int, dict] = {}
    for n in nodes:
        if n.get("kind") == "comment":
            continue
        r = int(n.get("ref", 0) or 0)
        if r <= 0:
            continue
        new_refs[r] = {
            "role": str(n.get("role", "")),
            "name": str(n.get("name", "")),
        }
        if n.get("href"):
            new_refs[r]["href"] = str(n.get("href"))[:500]
        if "checked" in n:
            new_refs[r]["checked"] = bool(n.get("checked"))
        if n.get("disabled") is True:
            new_refs[r]["disabled"] = True
        frame = n.get("frame")
        if frame:
            new_refs[r]["frame"] = int(frame)
    # Replace in place so the session's shared dict object stays identity-
    # stable (the framenavigated handler mutates this exact object).
    sess.ax_refs.clear()
    sess.ax_refs.update(new_refs)

    snapshot_text, render_truncated, emitted_count = _render_ax_tree(
        nodes, include_text=include_text, max_out_bytes=max_out_bytes)
    snap_hash = _compute_snapshot_hash(nodes)
    vision_recommended, vision_reason = _detect_vision_hint(
        vp_w, vp_h, canvas_coverage, interactive_count)

    result = {
        "session_id": session_id,
        "url": final_url,
        "title": title,
        "snapshot": snapshot_text,
        "snapshot_hash": snap_hash,
        "node_count": emitted_count,
        "truncated": bool(render_truncated or js_truncated),
        "vision_recommended": vision_recommended,
        "vision_reason": vision_reason,
        "bytes_out": len(snapshot_text.encode("utf-8")),
        "viewport": {"width": vp_w, "height": vp_h},
    }
    from tools.web_search_providers import classify_browser_page_evidence

    result["page_evidence"] = classify_browser_page_evidence(
        url=final_url, title=title,
        text=classification_text or snapshot_text)
    # A snapshot with an explicit URL is also the Browser V2 navigation
    # primitive. Record only that case; observation-only snapshots must not
    # duplicate journal entries after every action.
    if url:
        try:
            from tools.browser_journal import record_action
            record_action(
                session_id,
                "browse",
                {"url": url},
                result_summary=f"loaded {title[:80]}",
                page_url=final_url,
            )
        except Exception:
            pass
    shared_with_canvas = False
    if share_with_canvas:
        shared_with_canvas = _track_shared_browser_session(session_id)
    if auto_opened:
        result["auto_opened_session"] = True
    result["shared_with_canvas"] = shared_with_canvas
    if js_error:
        result["js_error"] = js_error
    return json.dumps(result)


# ─────────────────────────────────────────────────────────────────────
# Wave 11.G10 — On-disk YAML snapshot persistence
#
# Two tools:
#   browser_snapshot_save(session_id, label="", url="")
#     Captures the current ax-tree snapshot of the session and writes
#     it to disk as YAML at:
#       <TQ_BROWSER_SNAPSHOTS_DIR>/<session_id>/<timestamp>__<label>.yaml
#
#   browser_snapshot_load(path="" | session_id="", label="")
#     Reads a saved YAML and returns the same shape browser_snapshot
#     returns, plus loaded_from. Read-only — does NOT restore the
#     live page.
#
# Path-safety: every load path is realpath-resolved and required to
# live under TQ_BROWSER_SNAPSHOTS_DIR. Retention: opportunistic sweep
# of files older than TQ_BROWSER_SNAPSHOTS_MAX_AGE_DAYS on each save.
# ─────────────────────────────────────────────────────────────────────


def _snapshots_dir() -> Path:
    """Return the configured snapshots root, creating it on demand."""
    _BROWSER_SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    return _BROWSER_SNAPSHOTS_DIR


def _session_snapshot_dir(session_id: str) -> Path:
    """Per-session subdirectory; created on demand."""
    sub = _snapshots_dir() / session_id
    sub.mkdir(parents=True, exist_ok=True)
    return sub


def _safe_label(label: str) -> str:
    """Sanitize an operator-supplied label for use in a filename.

    Strips anything that isn't alphanumeric, underscore, or hyphen.
    Whitespace is converted to underscore before stripping. Empty /
    None / all-stripped → empty string. Cap at 64 chars."""
    if not label:
        return ""
    s = str(label).strip().replace(" ", "_")
    s = _SNAPSHOT_LABEL_SAFE_RE.sub("", s)
    return s[:64]


def _iso_timestamp() -> str:
    """Filesystem-safe ISO-8601 UTC timestamp (replaces ':' with '-')."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S-%fZ")


def _validate_within_snapshots_root(path: Path) -> Path:
    """Realpath-resolve ``path`` and reject anything outside the
    snapshots root. Returns the resolved Path on success; raises
    ValueError on failure."""
    root_resolved = Path(os.path.realpath(str(_snapshots_dir())))
    candidate = Path(os.path.realpath(str(path)))
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        raise ValueError(
            f"path is outside TQ_BROWSER_SNAPSHOTS_DIR "
            f"({root_resolved}): {path}")
    return candidate


def _sweep_old_snapshots(session_dir: Path) -> int:
    """Delete YAML files in ``session_dir`` older than
    TQ_BROWSER_SNAPSHOTS_MAX_AGE_DAYS. Operator sets the env var to
    "0" to disable cleanup. Returns the number of files deleted."""
    try:
        max_age_days = float(
            os.environ.get("TQ_BROWSER_SNAPSHOTS_MAX_AGE_DAYS", "30"))
    except (TypeError, ValueError):
        max_age_days = 30.0
    if max_age_days <= 0 or not session_dir.is_dir():
        return 0
    threshold_s = time.time() - (max_age_days * 86400.0)
    deleted = 0
    for f in session_dir.glob("*.yaml"):
        try:
            if f.stat().st_mtime < threshold_s:
                f.unlink()
                deleted += 1
        except OSError as e:
            log.debug("snapshot retention sweep skipped %s: %s", f, e)
    if deleted:
        log.info("BROWSER_SNAPSHOTS retention swept %d file(s) "
                 "from %s", deleted, session_dir)
    return deleted


_REQUIRED_LOADED_FIELDS = (
    "session_id", "url", "title", "ax_tree", "saved_at",
)


@_maybe_register_v2(
    "browser_snapshot_save",
    "Save the current ax-tree snapshot of a browser session to disk "
    "as YAML. Captures URL, title, snapshot hash, and the ax-tree "
    "(refs + roles + names). Returns the path written. Operator-readable "
    "format; reload via browser_snapshot_load. Snapshots persist across "
    "bridge restarts under TQ_BROWSER_SNAPSHOTS_DIR. Provide an optional "
    "``label`` for human-friendly filename + recall by label later.",
    category="browser",
)
def browser_snapshot_save(session_id: str = "", label: str = "",
                          url: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return _format_error(
            "browser_snapshot_save",
            ValueError("session_id is required"))
    safe_label = _safe_label(label)
    try:
        # Reuse the existing snapshot tool to capture state.
        snap_json = browser_snapshot(
            url=url or "", session_id=session_id)
        snap = json.loads(snap_json)
        if isinstance(snap, dict) and snap.get("error"):
            return snap_json  # propagate the upstream error verbatim
        if not isinstance(snap, dict):
            return _format_error(
                "browser_snapshot_save",
                RuntimeError(f"unexpected snapshot shape: "
                             f"{type(snap).__name__}"))

        ts = _iso_timestamp()
        sess_dir = _session_snapshot_dir(session_id)
        # Opportunistic retention sweep BEFORE writing the new file
        # so disk pressure clears as the operator saves.
        try:
            _sweep_old_snapshots(sess_dir)
        except Exception as e:
            log.debug("retention sweep failed: %s", e)

        fname = f"{ts}__{safe_label}.yaml" if safe_label else f"{ts}.yaml"
        out_path = sess_dir / fname

        record = {
            "saved_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "session_id": snap.get("session_id", session_id),
            "url": snap.get("url", ""),
            "title": snap.get("title", ""),
            "snapshot_hash": snap.get("snapshot_hash", ""),
            "label": safe_label,
            "node_count": int(snap.get("node_count", 0) or 0),
            "ax_tree": snap.get("snapshot", ""),
        }
        try:
            with out_path.open("w", encoding="utf-8") as f:
                yaml.safe_dump(record, f, sort_keys=False,
                               allow_unicode=True)
        except OSError as e:
            return _format_error("browser_snapshot_save", e)

        result = {
            "path": str(out_path),
            "label": safe_label,
            "timestamp": record["saved_at"],
            "snapshot_hash": record["snapshot_hash"],
            "url": record["url"],
            "session_id": session_id,
        }
        log.info("BROWSER_SNAPSHOT_SAVE session=%s label=%s path=%s",
                 session_id, safe_label or "(none)", out_path)
        return json.dumps(result)
    except Exception as e:
        return _format_error("browser_snapshot_save", e)


@_maybe_register_v2(
    "browser_snapshot_load",
    "Read a previously-saved browser snapshot YAML and return its "
    "contents (URL, title, ax-tree, etc). DOES NOT restore the live "
    "page — this is read-only replay for reasoning over historical "
    "state. Two ways to reference: explicit ``path`` OR (session_id, "
    "label) which finds the newest matching file by mtime. Refs in "
    "the loaded ax-tree may NOT match the current live page; pass "
    "loaded refs to browser_act at your own risk.",
    category="browser",
)
def browser_snapshot_load(path: str = "", session_id: str = "",
                          label: str = "") -> str:
    try:
        if path:
            target = Path(path)
            try:
                resolved = _validate_within_snapshots_root(target)
            except ValueError as e:
                return _format_error("browser_snapshot_load", e)
            if not resolved.is_file():
                return _format_error(
                    "browser_snapshot_load",
                    FileNotFoundError(str(resolved)))
        else:
            session_id = clean_session_id(session_id)
            if not session_id:
                return _format_error(
                    "browser_snapshot_load",
                    ValueError("provide either 'path' or "
                               "'session_id' (with optional 'label')"))
            sess_dir = _snapshots_dir() / session_id
            if not sess_dir.is_dir():
                return _format_error(
                    "browser_snapshot_load",
                    FileNotFoundError(
                        f"no snapshots for session {session_id}"))
            safe_label = _safe_label(label)
            if safe_label:
                pattern = f"*{safe_label}*.yaml"
            else:
                pattern = "*.yaml"
            candidates = list(sess_dir.glob(pattern))
            if not candidates:
                return _format_error(
                    "browser_snapshot_load",
                    FileNotFoundError(
                        f"no matching snapshot in {sess_dir} "
                        f"(pattern={pattern})"))
            # Newest by mtime
            candidates.sort(key=lambda p: p.stat().st_mtime,
                            reverse=True)
            resolved = candidates[0]
            try:
                resolved = _validate_within_snapshots_root(resolved)
            except ValueError as e:
                return _format_error("browser_snapshot_load", e)

        try:
            with resolved.open("r", encoding="utf-8") as f:
                doc = yaml.safe_load(f)
        except (OSError, yaml.YAMLError) as e:
            return _format_error("browser_snapshot_load", e)

        if not isinstance(doc, dict):
            return _format_error(
                "browser_snapshot_load",
                ValueError(f"snapshot YAML is not a mapping: "
                           f"{type(doc).__name__}"))
        missing = [f for f in _REQUIRED_LOADED_FIELDS
                   if f not in doc]
        if missing:
            return _format_error(
                "browser_snapshot_load",
                ValueError(f"missing required fields: {missing}"))

        result = {
            "loaded_from": str(resolved),
            "session_id": doc.get("session_id", ""),
            "url": doc.get("url", ""),
            "title": doc.get("title", ""),
            "snapshot": doc.get("ax_tree", ""),
            "snapshot_hash": doc.get("snapshot_hash", ""),
            "saved_at": doc.get("saved_at", ""),
            "label": doc.get("label", ""),
            "node_count": int(doc.get("node_count", 0) or 0),
        }
        log.info("BROWSER_SNAPSHOT_LOAD path=%s url=%s",
                 resolved, result["url"])
        return json.dumps(result)
    except Exception as e:
        return _format_error("browser_snapshot_load", e)


# ─────────────────────────────────────────────────────────────────────
# Wave 7.G2: Stagehand primitives — browser_act, browser_extract, browser_observe
#
# Shared substrate: ref → locator resolver (frame-aware), action dispatch
# table, LLM planners for act + extract, role → action hint table.
# All three tools consume G1's session.ax_refs.
# ─────────────────────────────────────────────────────────────────────

# Role → default action hint used by browser_observe to suggest
# what an agent might do with each interactive candidate.
_ROLE_TO_ACTION_HINT = {
    "button": "click",
    "link": "click",
    "textbox": "fill",
    "searchbox": "fill",
    "combobox": "select_option",
    "checkbox": "check",
    "radio": "check",
    "menuitem": "click",
    "menuitemcheckbox": "check",
    "menuitemradio": "check",
    "tab": "click",
    "switch": "check",
    "slider": "fill",
    "option": "click",
    "spinbutton": "fill",
}


def _resolve_ref(sess, ref):
    """Look up a ref in the session's ax_refs registry.

    Returns the registry entry dict ({"role", "name", "frame"?}) or None
    if the ref isn't known. Callers build the Playwright locator via
    ``_locator_for_ref`` so frame-aware addressing is consistent.
    """
    if ref is None or sess is None:
        return None
    try:
        ref_int = int(ref)
    except (TypeError, ValueError):
        return None
    return sess.ax_refs.get(ref_int)


def _locator_for_ref(page, ref, ref_data):
    """Build a Playwright Locator for a given ref. If the ref's registry
    entry carries ``frame`` > 0, scope to that iframe via
    ``page.frame_locator('[data-tq-iframe="<N>"]')``. Otherwise operate
    on the main frame directly."""
    frame = 0
    try:
        frame = int(ref_data.get("frame", 0) or 0)
    except (TypeError, ValueError):
        frame = 0
    ref_sel = f'[data-tq-ref="{int(ref)}"]'
    if frame > 0:
        frame_sel = f'[data-tq-iframe="{frame}"]'
        return page.frame_locator(frame_sel).locator(ref_sel)
    return page.locator(ref_sel)


_JOURNAL_LOCATOR_META_JS = r"""
(el) => {
  const doc = el.ownerDocument;
  const esc = (value) => {
    const text = String(value || '');
    if (typeof CSS !== 'undefined' && CSS.escape) return CSS.escape(text);
    return text.replace(/[^A-Za-z0-9_-]/g, (c) => '\\' + c);
  };
  const attrSelector = (tag, attr, value) =>
    tag + '[' + attr + '=' + JSON.stringify(String(value)) + ']';
  const unique = (selector) => {
    try { return doc.querySelectorAll(selector).length === 1; }
    catch (_) { return false; }
  };

  let selector = '';
  let selectorKind = '';
  if (el.id) {
    const candidate = '#' + esc(el.id);
    if (unique(candidate)) {
      selector = candidate;
      selectorKind = 'id';
    }
  }
  if (!selector) {
    const tag = (el.tagName || '*').toLowerCase();
    for (const attr of ['data-testid', 'data-test', 'data-qa', 'name']) {
      const value = el.getAttribute && el.getAttribute(attr);
      if (!value) continue;
      const candidate = attrSelector(tag, attr, value);
      if (unique(candidate)) {
        selector = candidate;
        selectorKind = attr;
        break;
      }
    }
  }
  if (!selector) {
    const parts = [];
    let cur = el;
    for (let depth = 0; cur && cur.nodeType === 1 && depth < 10; depth++) {
      let part = (cur.tagName || '*').toLowerCase();
      if (cur.id) {
        part = '#' + esc(cur.id);
        parts.unshift(part);
        const candidate = parts.join(' > ');
        if (unique(candidate)) selector = candidate;
        break;
      }
      const parent = cur.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter(
          (node) => node.tagName === cur.tagName);
        if (siblings.length > 1) {
          part += ':nth-of-type(' + (siblings.indexOf(cur) + 1) + ')';
        }
      }
      parts.unshift(part);
      const candidate = parts.join(' > ');
      if (unique(candidate)) {
        selector = candidate;
        selectorKind = 'css_path';
        break;
      }
      cur = parent;
    }
  }
  return {
    selector: selector,
    selector_kind: selectorKind || (selector ? 'css_path' : ''),
    type: String((el.getAttribute && el.getAttribute('type')) || '').toLowerCase(),
    tag: String(el.tagName || '').toLowerCase()
  };
}
"""


def _journal_target_for_ref(page, ref, ref_data):
    """Return durable locator metadata for a successful Browser V2 action.

    ``data-tq-ref`` is intentionally session/transient state, so it cannot be
    emitted as the only selector in a replay script. Prefer a Playwright
    role/name locator, retaining its exact ordinal when names are duplicated,
    and also capture a stable-looking CSS fallback from the live DOM.
    """
    if ref_data is None:
        return {}
    role = str(ref_data.get("role", "") or "")
    name = str(ref_data.get("name", "") or "")
    out = {"ref": int(ref), "role": role, "name": name}
    frame = 0
    try:
        frame = int(ref_data.get("frame", 0) or 0)
    except (TypeError, ValueError):
        frame = 0

    root = page
    if frame > 0:
        transient_frame_selector = f'[data-tq-iframe="{frame}"]'
        frame_selector = transient_frame_selector
        try:
            frame_meta = page.locator(transient_frame_selector).evaluate(
                _JOURNAL_LOCATOR_META_JS)
            if isinstance(frame_meta, dict) and frame_meta.get("selector"):
                frame_selector = str(frame_meta["selector"])
        except Exception:
            pass
        out["frame_selector"] = frame_selector
        root = page.frame_locator(transient_frame_selector)

    target = _locator_for_ref(page, ref, ref_data)
    try:
        dom_meta = target.evaluate(_JOURNAL_LOCATOR_META_JS)
        if isinstance(dom_meta, dict):
            for key in ("selector", "selector_kind", "type", "tag"):
                if dom_meta.get(key):
                    out[key] = str(dom_meta[key])
    except Exception:
        pass

    # Validate the semantic locator against the exact element carrying this
    # ref. If duplicate accessible names exist, preserve the matching ordinal.
    if role:
        try:
            semantic = root.get_by_role(role, name=name, exact=True)
            count = min(int(semantic.count()), 100)
            for index in range(count):
                if semantic.nth(index).get_attribute("data-tq-ref") == str(int(ref)):
                    out["semantic_index"] = index
                    out["semantic_count"] = count
                    break
        except Exception:
            pass
    return out


# Action dispatch table: closed set of Playwright actions the agent can
# invoke via browser_act. Each entry's signature is
# (locator, args_dict, timeout_ms) -> None.
def _fill_and_commit(loc, args, timeout_ms):
    """Replace a field atomically, then emit the UI's commit event.

    Camoufox's humanized ``fill`` can append to numeric inputs, while a
    separate ``clear`` may dispatch an intermediate ``change`` that races an
    async form handler.  Select-all plus one replacement keystroke sequence
    mirrors a user edit without ever committing the temporary empty value.
    """
    loc.press("Control+A", timeout=timeout_ms)
    loc.press_sequentially(args["text"], delay=0, timeout=timeout_ms)
    loc.dispatch_event("change", timeout=min(timeout_ms, 3000))


_ACTION_DISPATCH = {
    "click": lambda loc, a, t: loc.click(timeout=t),
    "fill": _fill_and_commit,
    "select_option": lambda loc, a, t: loc.select_option(a["option"], timeout=t),
    "check": lambda loc, a, t: loc.check(timeout=t),
    "uncheck": lambda loc, a, t: loc.uncheck(timeout=t),
    "hover": lambda loc, a, t: loc.hover(timeout=t),
    "press": lambda loc, a, t: loc.press(a["key"], timeout=t),
    # Wave 7.G4 — pixel dispatch. The lambda is a placeholder; actual
    # dispatch is special-cased in _dispatch_action (no locator, uses
    # page.mouse.click directly).
    "vision_click": lambda loc, a, t: None,
}

# Required args per action. Missing → specific error from _dispatch_action.
_ACTION_REQUIRED_ARGS = {
    "fill": ["text"],
    "select_option": ["option"],
    "press": ["key"],
    "vision_click": ["x", "y"],
}

# Wave 7.G4 — actions the text-LLM planner is allowed to emit. Vision
# actions are reserved for the vision helper; leaking vision_click into
# the planner prompt would invite the text LLM to invent coordinates.
_TEXT_PLANNABLE_ACTIONS = frozenset({
    "click", "fill", "select_option", "check", "uncheck", "hover", "press",
})


def _dispatch_action(page, ref, ref_data, action, args, timeout_ms):
    """Execute an action against the element identified by ``ref``.

    Raises ValueError when the action is unknown or when required args
    are missing, BEFORE touching Playwright — callers get a clean shape
    mismatch error instead of a Playwright stacktrace.
    """
    if action not in _ACTION_DISPATCH:
        closed = sorted(_ACTION_DISPATCH.keys())
        raise ValueError(
            f"Unknown action {action!r}. Valid actions: {closed}")
    required = _ACTION_REQUIRED_ARGS.get(action, [])
    for field_name in required:
        if field_name not in args or args[field_name] in (None, ""):
            raise ValueError(
                f"Action {action!r} requires arg {field_name!r} "
                f"(received args: {sorted(args.keys())})")
    # Wave 7.G4: pixel-based dispatch bypasses the locator entirely.
    if action == "vision_click":
        try:
            x = int(args["x"])
            y = int(args["y"])
        except (TypeError, ValueError) as e:
            raise ValueError(f"vision_click x/y must be integers: {e}")
        page.mouse.click(x, y)
        return
    loc = _locator_for_ref(page, ref, ref_data)
    if action in {"click", "fill", "select_option", "check", "uncheck", "press"}:
        disabled = (ref_data or {}).get("disabled") is True
        if not disabled:
            try:
                disabled = loc.is_disabled(timeout=min(timeout_ms, 1000))
            except (AttributeError, TypeError):
                disabled = False
        if disabled is True:
            raise ValueError(
                f"Cannot {action} disabled control "
                f"{str((ref_data or {}).get('name') or ref)[:160]!r}"
            )
    if action == "click":
        # A real Playwright click already performs the visibility, stability,
        # hit-target, and enabled checks. Running a separate trial click first
        # duplicated that work and, on navigation-heavy sites such as BBC,
        # could time out even though the same link was valid. For a link with
        # a known destination, the snapshot/ref lookup has already selected an
        # exact anchor. Dispatch that anchor without repeating Playwright's
        # moving-target/actionability loop, then use the caller's explicit
        # bounded load-state wait. This avoids dynamic news pages continually
        # re-laying out a valid link until the click budget expires. Buttons
        # and form controls retain Playwright's normal safety checks.
        href = str((ref_data or {}).get("href") or "")
        if href.startswith(("http://", "https://")):
            # The snapshot already resolved an exact anchor and destination.
            # Follow that verified href through the same guarded navigation
            # path used by browser_browse. Patched Firefox can otherwise hang
            # inside Locator.click while a consent overlay or navigation wait
            # is active, then leave Canvas on the pre-click document. Buttons
            # and form controls still use real locator actions below.
            safe_goto(
                page,
                href,
                wait_until=_DEFAULT_WAIT_UNTIL,
                timeout=min(12000, max(3000, timeout_ms)),
                allow_private=_managed_preview_private_allowed(href),
            )
            return "verified_href"
        else:
            loc.click(timeout=min(timeout_ms, _ACT_CLICK_TIMEOUT_MS))
        return "locator_click"
    _ACTION_DISPATCH[action](loc, args, timeout_ms)


def _internal_snapshot(session_id, **kw):
    """Run ``browser_snapshot`` internally and parse its JSON response.

    Used by the G2 primitives when they need a fresh snapshot (initial
    plan, post-action hash, stale-ref retry). Raises RuntimeError with
    the ERROR string on failure.
    """
    out = browser_snapshot(session_id=session_id, **kw)
    if isinstance(out, str) and out.startswith("ERROR"):
        raise RuntimeError(out)
    return json.loads(out)


# Prompt templates — kept as module-level strings so tests can inspect
# them without constructing a tool invocation.

def _act_system_prompt():
    """Build the act-planner system prompt.

    Uses _TEXT_PLANNABLE_ACTIONS (not raw _ACTION_DISPATCH.keys()) so
    Wave 7.G4's vision_click action — which the text LLM cannot
    localize against an ax-tree — is never presented to the planner.
    """
    closed = sorted(_TEXT_PLANNABLE_ACTIONS)
    return (
        "You are a browser action planner. You receive an accessibility-tree "
        "snapshot of the current page (each interactive element tagged "
        "[N] role \"name\") and a user instruction. Output EXACTLY ONE "
        "JSON object naming the element ref and action to take.\n\n"
        f"Valid actions: {closed}\n"
        "For fill: include args.text. For select_option: include args.option. "
        "For press: include args.key.\n\n"
        "The FIRST character of your reply MUST be '{' and the LAST character "
        "MUST be '}'. Do not emit prose, reasoning, or markdown fences. "
        'Shape: {"ref": <int>, "action": "<one of the valid actions>", '
        '"args": {<action-specific fields>}}'
    )


def _extract_system_prompt(schema):
    """Build the extract system prompt with the user's schema embedded."""
    try:
        schema_str = json.dumps(schema, ensure_ascii=False) if schema else "{}"
    except (TypeError, ValueError):
        schema_str = "{}"
    return (
        "You are a page-content extractor. You receive an accessibility "
        "tree of a web page (interactive elements + text leaves) and an "
        "instruction. Produce a JSON object matching the requested schema.\n\n"
        f"Target schema: {schema_str}\n\n"
        "The FIRST character of your reply MUST be '{' and the LAST character "
        "MUST be '}'. Do not emit prose, reasoning, or markdown fences. "
        "If data for a schema field is missing, use null or an empty list "
        "as appropriate — do not invent values."
    )


def _observe_narrate_system_prompt():
    return (
        "You are a page-usage narrator. You receive a list of interactive "
        "elements from a web page, each as {ref, role, name, suggested_action}. "
        "Produce a JSON array where each item has {ref, description} and "
        "description is a single short sentence (<= 16 words) explaining "
        "what clicking/filling/etc that element does.\n\n"
        "The FIRST character of your reply MUST be '[' and the LAST character "
        "MUST be ']'. No prose, reasoning, or markdown fences."
    )


def _model_chat_json(messages, timeout_seconds, max_tokens=1024):
    """Route to the profile's active model and get a parsed-JSON-or-None
    response. Uses ModelClient._safe_json_loads to tolerate markdown
    fences, leading prose, trailing commas, and reasoning-model
    ``reasoning_content`` split.

    Returns either the parsed JSON (dict or list) or a dict
    ``{"error": "...", "raw": "<truncated>"}`` on unrecoverable failure.
    """
    try:
        from agent.agent_router import ModelRouter, fleet
        from agent.agent_model import ModelClient
    except Exception as e:
        return {"error": f"router_unavailable: {e}"}
    try:
        router = ModelRouter(fleet)
        # Reuse the profile's active model — no required_capabilities
        # filter. router.route() falls back to any available endpoint.
        client = router.route("browser_v2_plan")
        resp = client.chat(messages, temperature=0.0, max_tokens=max_tokens,
                           timeout=timeout_seconds)
    except Exception as e:
        return {"error": f"router_or_chat_failed: {e}"}
    text = ((resp or {}).get("content") or "").strip()
    if not text:
        # Some reasoning-model endpoints stash the answer in reasoning_content.
        text = ((resp or {}).get("reasoning_content") or "").strip()
    if not text:
        return {"error": "empty_response", "raw": ""}
    parsed = ModelClient._safe_json_loads(text)
    if parsed is None:
        return {"error": "unparseable", "raw": text[:400]}
    return parsed


def _plan_act_via_llm(instruction, snapshot_text, ax_refs):
    """Ask the model to pick a {ref, action, args} for a given instruction
    against a given snapshot. Returns the parsed plan or an error dict.

    The caller is responsible for validating the returned ref against
    the live ax_refs and re-planning on miss — this helper does NOT
    retry.
    """
    messages = [
        {"role": "system", "content": _act_system_prompt()},
        {
            "role": "user",
            "content": (
                f"Instruction: {instruction.strip()}\n\n"
                f"Snapshot:\n{snapshot_text}"
            ),
        },
    ]
    parsed = _model_chat_json(messages, _ACT_LLM_TIMEOUT, max_tokens=512)
    if not isinstance(parsed, dict):
        return {"error": "non_object_response",
                "raw": json.dumps(parsed)[:400] if parsed is not None else ""}
    if "error" in parsed and "ref" not in parsed:
        return parsed  # _model_chat_json error shape
    ref = parsed.get("ref")
    action = parsed.get("action")
    if not isinstance(ref, int) or not isinstance(action, str):
        return {"error": "missing_ref_or_action", "raw": json.dumps(parsed)[:400]}
    if action not in _ACTION_DISPATCH:
        return {"error": f"unknown_action:{action}",
                "raw": json.dumps(parsed)[:400]}
    args = parsed.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    return {"ref": ref, "action": action, "args": args}


def _plan_extract_via_llm(instruction, snapshot_text, schema):
    """Ask the model to return a schema-shaped JSON object extracted
    from the snapshot. Returns the parsed dict or an error dict."""
    messages = [
        {"role": "system", "content": _extract_system_prompt(schema)},
        {
            "role": "user",
            "content": (
                f"Instruction: {instruction.strip()}\n\n"
                f"Snapshot:\n{snapshot_text}"
            ),
        },
    ]
    parsed = _model_chat_json(messages, _EXTRACT_LLM_TIMEOUT, max_tokens=4096)
    if not isinstance(parsed, dict):
        return {"error": "non_object_response",
                "raw": json.dumps(parsed)[:400] if parsed is not None else ""}
    return parsed


# ─────────────────────────────────────────────────────────────────────
# Wave 7.G3 — Action cache
#
# Bounded in-memory LRU of LLM-planned browser_act invocations. Keyed on
# (snapshot_hash, normalized_instruction). Hit → skip the LLM, replay
# the stored {ref, action, args} after validating ref+role+name against
# the session's live ax_refs. Miss → plan + dispatch, then write.
# Drift or dispatch failure on hit → evict + one re-plan.
# ─────────────────────────────────────────────────────────────────────

_ACT_CACHE_ENABLED = os.environ.get("TQ_BROWSER_ACT_CACHE_ENABLED", "1") == "1"
_ACT_CACHE_MAX = _env_int("TQ_BROWSER_ACT_CACHE_MAX_ENTRIES", 500)
_ACT_CACHE_TTL_S = _env_float("TQ_BROWSER_ACT_CACHE_TTL_S", 900.0)


def _normalize_instruction(instruction: str) -> str:
    """Lowercase + whitespace-collapse. Different casings of the same
    instruction share one cache entry."""
    if not instruction:
        return ""
    return " ".join(instruction.strip().lower().split())


def _cache_key(snapshot_hash: str, instruction: str) -> str:
    """Short hex key derived from snapshot_hash + normalized instruction."""
    norm = _normalize_instruction(instruction)
    h = hashlib.sha256(f"{snapshot_hash}|{norm}".encode("utf-8"))
    return "act:" + h.hexdigest()[:16]


class _BrowserActionCache:
    """Bounded LRU cache for LLM-planned browser actions.

    Thread-safe via a single lock around the OrderedDict. Reads and
    writes are O(1); TTL expiry happens lazily on get(); LRU eviction
    happens on put() overflow.

    Entry shape (defensively copied on get):
        {ref, action, args, role_at_write, name_at_write,
         written_at, hit_count}
    """

    def __init__(self, max_entries: int = 500, ttl_s: float = 900.0):
        self._max = max(1, int(max_entries))
        self._ttl = max(1.0, float(ttl_s))
        self._lock = threading.Lock()
        self._d: "collections.OrderedDict[str, dict]" = collections.OrderedDict()
        self._stats = {
            "hits": 0, "misses": 0,
            "evictions_stale": 0, "evictions_lru": 0,
            "writes": 0,
        }

    def get(self, snapshot_hash: str, instruction: str):
        if not snapshot_hash or not instruction:
            return None
        key = _cache_key(snapshot_hash, instruction)
        now = time.time()
        with self._lock:
            entry = self._d.get(key)
            if entry is None:
                self._stats["misses"] += 1
                return None
            if now - entry["written_at"] > self._ttl:
                del self._d[key]
                self._stats["evictions_stale"] += 1
                self._stats["misses"] += 1
                return None
            self._d.move_to_end(key)
            self._stats["hits"] += 1
            entry["hit_count"] = entry.get("hit_count", 0) + 1
            return dict(entry)  # defensive copy

    def put(self, snapshot_hash: str, instruction: str,
            ref: int, action: str, args: dict,
            role_at_write: str = "", name_at_write: str = "") -> None:
        if not snapshot_hash or not instruction:
            return
        key = _cache_key(snapshot_hash, instruction)
        entry = {
            "ref": int(ref),
            "action": str(action),
            "args": dict(args or {}),
            "role_at_write": str(role_at_write or ""),
            "name_at_write": str(name_at_write or ""),
            "written_at": time.time(),
            "hit_count": 0,
        }
        with self._lock:
            self._d[key] = entry
            self._d.move_to_end(key)
            while len(self._d) > self._max:
                self._d.popitem(last=False)
                self._stats["evictions_lru"] += 1
            self._stats["writes"] += 1

    def evict(self, snapshot_hash: str, instruction: str) -> bool:
        if not snapshot_hash or not instruction:
            return False
        key = _cache_key(snapshot_hash, instruction)
        with self._lock:
            removed = self._d.pop(key, None)
            if removed is not None:
                self._stats["evictions_stale"] += 1
                return True
            return False

    def stats(self) -> dict:
        with self._lock:
            return dict(self._stats, size=len(self._d),
                        max_entries=self._max, ttl_s=self._ttl)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


# Module-level singleton. Shared across sessions (cache key includes
# snapshot_hash, which is per-page-state — different pages get different
# entries automatically).
_BROWSER_ACT_CACHE = _BrowserActionCache(
    max_entries=_ACT_CACHE_MAX, ttl_s=_ACT_CACHE_TTL_S)


# ─────────────────────────────────────────────────────────────────────
# Wave 7.G4 — Auto-vision escalation
# ─────────────────────────────────────────────────────────────────────
# When browser_snapshot's vision_recommended hint fires (canvas-heavy
# page with < 3 interactive refs) OR the text-LLM planner returns an
# error / invalid ref, browser_act escalates to a pixel-localization
# model (UI-TARS-1.5 / Holo2 — any endpoint with the ui_localization
# capability). The model sees a viewport screenshot + the instruction,
# returns (x, y, confidence), and we dispatch via page.mouse.click(x,y).

_VISION_ESCALATION_ENABLED = (
    os.environ.get("TQ_BROWSER_ACT_VISION_ESCALATION_ENABLED", "1") == "1")
_VISION_TIMEOUT_S = _env_float("TQ_BROWSER_ACT_VISION_TIMEOUT_S", 60.0)
_VISION_CONFIDENCE_THRESHOLD = _env_float(
    "TQ_BROWSER_ACT_VISION_CONFIDENCE_THRESHOLD", 0.5)


def _plan_act_via_vision(session_id: str, instruction: str,
                         timeout_s: float = 60.0) -> dict:
    """Escalate to a ui_localization model via viewport screenshot.

    Writes a viewport-only PNG (full_page=False so coords map 1:1 to
    mouse space) under _SCREENSHOT_DIR, delegates to the existing
    locate_element_in_screenshot tool for the multimodal round-trip,
    and parses back a plan dict:

        {"action": "vision_click",
         "args": {"x": int, "y": int},
         "confidence": float,
         "source": "vision"}

    Or on failure: {"error": "<reason>"}.
    """
    import tempfile as _tmp
    try:
        _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return {"error": f"screenshot_dir_unavailable: {e}"}
    try:
        fd, png_path = _tmp.mkstemp(prefix="vision_act_", suffix=".png",
                                    dir=str(_SCREENSHOT_DIR))
        os.close(fd)
    except Exception as e:
        return {"error": f"tempfile_failed: {e}"}
    try:
        # 1. Viewport-only screenshot via run_in_session closure.
        def _capture(page):
            _safe_screenshot(page, png_path, full_page=False)
            return None
        try:
            run_in_session(session_id, _capture, timeout=15)
        except Exception as e:
            return {"error": f"screenshot_failed: {e}"}

        # 2. Delegate to locate_element_in_screenshot — handles
        # magic-byte check, data-URL build, ui_localization routing,
        # JSON extraction with reasoning_content fallback.
        loc_out = locate_element_in_screenshot(
            screenshot_path=png_path, target=instruction)
        if isinstance(loc_out, str) and loc_out.startswith("ERROR"):
            return {"error": f"vision_locate_failed: {loc_out[:240]}"}
        try:
            loc = json.loads(loc_out)
        except Exception as e:
            return {"error": f"vision_response_unparseable: {e}"}
        if not loc.get("found"):
            return {"error": "vision_target_not_found"}
        try:
            x = int(loc["x"])
            y = int(loc["y"])
        except (KeyError, TypeError, ValueError) as e:
            return {"error": f"vision_coords_invalid: {e}"}
        try:
            conf = float(loc.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        return {
            "action": "vision_click",
            "args": {"x": x, "y": y},
            "confidence": conf,
            "source": "vision",
        }
    finally:
        try:
            os.remove(png_path)
        except Exception:
            pass


# ── Tool 8 (Wave 7.G2): browser_act ──────────────────────────

@_maybe_register_v2(
    "browser_act",
    "Take a browser action. TWO modes: "
    "(a) LLM-driven — pass instruction only; the tool snapshots the page "
    "and asks a model to pick the ref + action. This is slower and is a "
    "fallback only when no deterministic ref is available. "
    "(b) Deterministic — pass ref + action explicitly; skips the model. "
    "Valid actions: click, fill, select_option, check, uncheck, hover, press. "
    "fill requires text; select_option requires option; press requires key. "
    "Requires a session_id from browser_snapshot (or auto-opened). If exact "
    "link text came from browser_browse, call browser_click instead of using "
    "instruction mode. "
    "Returns the action taken + post-action snapshot_hash so the agent can "
    "detect whether the page changed. Popup pages become stable active tabs "
    "and are returned in popup_events/opened_tabs. On stale refs the tool re-snapshots "
    "once and retries. Canvas/WebGL pages or cases where no ax-tree ref "
    "matches the instruction auto-escalate to pixel-localization (G4); the "
    "return carries plan_source=\"vision\" + vision_confidence + vision_coords. "
    "Set canvas_view=true to atomically capture the post-action viewport and "
    "return canvas_path so the user can watch meaningful automation states in "
    "the app Canvas.",
    category="browser",
    parallel_safe=False,
)
def browser_act(instruction: str = "", ref: int = 0, action: str = "",
                text: str = "", option: str = "", key: str = "",
                session_id: str = "",
                timeout_ms: int = 30000,
                canvas_view: bool = False) -> str:
    session_id = clean_session_id(session_id)
    canvas_view = coerce_bool(canvas_view, default=False)
    try:
        ref = int(ref) if ref not in (None, "") else 0
    except (TypeError, ValueError):
        ref = 0
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 30000
    except (TypeError, ValueError):
        timeout_ms = 30000
    action = (action or "").strip().lower()
    instruction = (instruction or "").strip()

    # Mode decision.
    deterministic = ref > 0 and action in _ACTION_DISPATCH
    if not deterministic and not instruction:
        return ("ERROR: browser_act requires either (instruction) for LLM mode "
                "or (ref + action) for deterministic mode.")

    # Auto-open session if needed.
    auto_opened = False
    if not session_id:
        try:
            new_sess = _open_session()
            try:
                _track_managed_browser_session(new_sess.session_id)
            except Exception:
                _close_session(new_sess.session_id)
                raise
        except Exception as e:
            return _format_error("browser_act", e)
        session_id = new_sess.session_id
        auto_opened = True

    try:
        sess = get_session(session_id)
    except KeyError as e:
        return _format_error("browser_act", e)

    # Build args dict from the convenience kwargs.
    args = {}
    if text:
        args["text"] = text
    if option:
        args["option"] = option
    if key:
        args["key"] = key

    log.info("BROWSER_ACT mode=%s session=%s ref=%d action=%s instr=%r",
             "det" if deterministic else "llm", session_id, ref, action,
             instruction[:80])

    stale_ref_retried = False
    plan_source = "deterministic" if deterministic else "llm"
    # Wave 7.G3 cache state. snap_hash is set in LLM mode only (used as
    # the cache key); cache_status starts "bypassed" and transitions to
    # "hit"/"miss"/"evicted_and_replan" in LLM mode, or
    # "bypassed_vision" on G4's vision escalation path.
    cache_status = "bypassed"
    cache_age_s = None
    snap_hash = ""
    # Wave 7.G4 vision state. Populated on the vision escalation path
    # and surfaced in the return JSON so agents can verify via
    # post_snapshot_hash when confidence is low.
    vision_confidence = None

    # LLM mode: snapshot → [cache lookup → validate+replay OR plan via LLM].
    if not deterministic:
        try:
            snap = _internal_snapshot(session_id,
                                      include_text=False,
                                      timeout_ms=max(timeout_ms, 15000))
        except RuntimeError as e:
            return _format_error("browser_act", e)
        snap_hash = snap.get("snapshot_hash", "") or ""

        # Cache lookup — hit path validates ref+role+name against the
        # current session's ax_refs; drift → evict + fall through to LLM.
        cached = None
        if _ACT_CACHE_ENABLED:
            cached = _BROWSER_ACT_CACHE.get(snap_hash, instruction)
        if cached is not None:
            live = _resolve_ref(sess, cached["ref"])
            if (live is not None
                    and live.get("role") == cached["role_at_write"]
                    and live.get("name") == cached["name_at_write"]):
                ref = int(cached["ref"])
                action = str(cached["action"])
                args = dict(cached["args"])
                cache_status = "hit"
                cache_age_s = max(0.0, time.time() - cached["written_at"])
            else:
                _BROWSER_ACT_CACHE.evict(snap_hash, instruction)
                cached = None

        if cached is None:
            # Wave 7.G4: two escalation triggers.
            #   (a) snapshot vision_recommended=True → skip text LLM,
            #       go straight to vision (canvas-dominant page).
            #   (b) text LLM returns error or invalid ref → fall
            #       through to vision as a second attempt.
            # Both gated by _VISION_ESCALATION_ENABLED.
            vision_hint = bool(snap.get("vision_recommended", False))
            plan = None
            vision_error = None

            if vision_hint and _VISION_ESCALATION_ENABLED:
                vplan = _plan_act_via_vision(session_id, instruction,
                                             _VISION_TIMEOUT_S)
                if "error" not in vplan:
                    plan = vplan
                    plan_source = "vision"
                    vision_confidence = vplan.get("confidence")
                else:
                    vision_error = vplan.get("error")

            if plan is None:
                text_plan = _plan_act_via_llm(
                    instruction, snap.get("snapshot", ""), sess.ax_refs)
                text_ok = ("error" not in text_plan and "ref" in text_plan)
                if text_ok:
                    plan = text_plan
                    # plan_source remains "llm"
                elif (_VISION_ESCALATION_ENABLED
                      and plan_source != "vision"
                      and not vision_hint):
                    # Text failed; haven't tried vision yet. Escalate.
                    vplan = _plan_act_via_vision(session_id, instruction,
                                                 _VISION_TIMEOUT_S)
                    if "error" not in vplan:
                        plan = vplan
                        plan_source = "vision"
                        vision_confidence = vplan.get("confidence")
                    else:
                        vision_error = vplan.get("error")
                        plan = text_plan
                else:
                    plan = text_plan

            # Reject plans that either have an explicit error OR name a
            # ref the text LLM hallucinated (not in the current ax_refs).
            # Without this check a bogus ref sails through and dies later
            # as `ref_not_found`, which looks like a stale-page issue
            # rather than a plan failure. Vision plans (vision_click)
            # bypass this — they don't use ax-tree refs.
            is_vision_plan = plan.get("action") == "vision_click"
            plan_ref_raw = plan.get("ref")
            plan_has_valid_ref = (
                isinstance(plan_ref_raw, (int, float))
                and int(plan_ref_raw) in sess.ax_refs
            )
            if not is_vision_plan and not plan_has_valid_ref:
                detail = plan.get("error") or (
                    f"text-planner emitted ref={plan_ref_raw} which is not "
                    f"present in session ax_refs ({sorted(sess.ax_refs.keys())[:10]})"
                )
                if vision_error:
                    detail = f"{detail} (vision escalation: {vision_error})"
                return json.dumps({
                    "error": "plan_failed",
                    "detail": detail,
                    "raw": plan.get("raw", "")[:400],
                    "session_id": session_id,
                    "cache_status": "miss",
                    "plan_source": plan_source,
                })

            if plan.get("action") == "vision_click":
                ref = 0
                action = "vision_click"
                args = dict(plan.get("args") or {})
                cache_status = "bypassed_vision"
            else:
                ref = int(plan["ref"])
                action = plan["action"]
                args = plan.get("args") or {}
                cache_status = "miss"

    # Resolve the ref (with stale-ref retry on miss).
    # Wave 7.G4: vision_click dispatches via page.mouse at raw coords,
    # so it has no ax-tree ref to resolve — skip the ref block entirely.
    if action == "vision_click":
        ref_data = None
    else:
        ref_data = _resolve_ref(sess, ref)
        retries_left = _ACT_STALE_REF_RETRY
        while ref_data is None and retries_left > 0:
            stale_ref_retried = True
            try:
                _internal_snapshot(session_id, include_text=False,
                                   timeout_ms=max(timeout_ms, 15000))
            except RuntimeError as e:
                return _format_error("browser_act", e)
            # In LLM mode, re-plan against the new snapshot because the
            # old plan's ref might not exist anymore.
            if not deterministic:
                try:
                    snap = _internal_snapshot(session_id,
                                              include_text=False,
                                              timeout_ms=max(timeout_ms, 15000))
                    plan = _plan_act_via_llm(instruction, snap.get("snapshot", ""),
                                             sess.ax_refs)
                    if "error" not in plan:
                        ref = int(plan["ref"])
                        action = plan["action"]
                        args = plan.get("args") or {}
                except Exception:
                    pass
            ref_data = _resolve_ref(sess, ref)
            retries_left -= 1

        if ref_data is None:
            return json.dumps({
                "error": "ref_not_found",
                "detail": f"ref {ref} not present in session ax_refs after "
                          f"{_ACT_STALE_REF_RETRY - retries_left} retry(ies). "
                          f"Page may have navigated; try a fresh browser_snapshot.",
                "ref": ref, "session_id": session_id,
            })

    # Validate action-required-args BEFORE we hit the worker thread —
    # clearer error surface than waiting for the dispatcher to raise.
    if action not in _ACTION_DISPATCH:
        closed = sorted(_ACTION_DISPATCH.keys())
        return json.dumps({
            "error": "unknown_action",
            "detail": f"{action!r} not in valid actions: {closed}",
            "session_id": session_id,
        })
    required = _ACTION_REQUIRED_ARGS.get(action, [])
    for field_name in required:
        if field_name not in args or args[field_name] in (None, ""):
            return json.dumps({
                "error": "missing_required_arg",
                "detail": f"Action {action!r} requires arg {field_name!r}",
                "session_id": session_id,
            })

    # Dispatch on the worker thread. Defensive copy of args so the
    # worker doesn't race with caller mutation.
    _ref = ref
    _ref_data = dict(ref_data) if ref_data else {}
    _action = action
    _args = dict(args)
    _timeout = min(timeout_ms, 30000)

    def _do_act(page):
        journal_target = (
            _journal_target_for_ref(page, _ref, _ref_data)
            if _ref_data else {}
        )
        action_mode = _dispatch_action(
            page, _ref, _ref_data, _action, _args, _timeout,
        )
        # Allow navigation / state settle briefly; don't hang.
        try:
            page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
        canvas_path = ""
        canvas_error = ""
        if canvas_view:
            canvas_path = _canvas_screenshot_path(session_id)
            try:
                _safe_screenshot(page, canvas_path, full_page=False)
            except Exception as exc:
                # The action already succeeded. A presentation-only capture
                # failure must not turn it into an apparent action failure.
                canvas_path = ""
                canvas_error = f"{type(exc).__name__}: {exc}"[:300]
        payload = {
            "url": page.url,
            "title": page.title() or "",
            "journal_target": journal_target,
        }
        if action_mode:
            payload["action_mode"] = action_mode
        if canvas_path:
            payload["canvas_path"] = canvas_path
            try:
                viewport = page.evaluate(
                    "() => ({width: window.innerWidth || 0, "
                    "height: window.innerHeight || 0})"
                )
            except Exception:
                viewport = {}
            payload["viewport"] = (
                viewport if isinstance(viewport, dict) else {}
            )
        if canvas_error:
            payload["canvas_error"] = canvas_error
        return payload

    try:
        nav = run_in_session(session_id, _do_act,
                             timeout=timeout_ms / 1000 + 15)
    except Exception as e:
        # Wave 7.G3: if this was a cache-hit replay, evict + one re-plan.
        # Any other failure surfaces immediately.
        if cache_status == "hit" and _ACT_CACHE_ENABLED and not deterministic:
            log.info("BROWSER_ACT cache-hit dispatch failed (%s); evicting "
                     "+ re-planning via LLM", e)
            _BROWSER_ACT_CACHE.evict(snap_hash, instruction)
            plan = _plan_act_via_llm(instruction, snap.get("snapshot", ""),
                                     sess.ax_refs)
            if "error" in plan and "ref" not in plan:
                return json.dumps({
                    "error": "plan_failed_after_cache_evict",
                    "detail": plan.get("error"),
                    "raw": plan.get("raw", "")[:400],
                    "session_id": session_id,
                    "cache_status": "evicted_and_replan",
                })
            # Re-resolve + re-dispatch with the fresh plan.
            ref = int(plan["ref"])
            action = plan["action"]
            args = plan.get("args") or {}
            ref_data = _resolve_ref(sess, ref)
            if ref_data is None:
                return json.dumps({
                    "error": "ref_not_found_after_cache_evict",
                    "detail": f"re-plan returned ref {ref} which isn't "
                              f"in current ax_refs",
                    "ref": ref, "session_id": session_id,
                    "cache_status": "evicted_and_replan",
                })
            if action not in _ACTION_DISPATCH:
                return json.dumps({
                    "error": "unknown_action_after_cache_evict",
                    "detail": f"{action!r} not in valid actions",
                    "session_id": session_id,
                    "cache_status": "evicted_and_replan",
                })
            _ref = ref
            _ref_data = dict(ref_data)
            _action = action
            _args = dict(args)
            try:
                nav = run_in_session(session_id, _do_act,
                                     timeout=timeout_ms / 1000 + 15)
                cache_status = "evicted_and_replan"
                cache_age_s = None
            except Exception as e2:
                return _format_error("browser_act", e2)
        else:
            return json.dumps({
                "error": "action_failed",
                "detail": f"{type(e).__name__}: {e}"[:700],
                "session_id": session_id,
                "action": action,
                "ref": ref,
                "role": (ref_data or {}).get("role"),
                "name": (ref_data or {}).get("name"),
                "href": (ref_data or {}).get("href"),
                "retry_guidance": (
                    "Take at most one fresh snapshot and choose a different "
                    "visible target with a different name or href; do not "
                    "repeat this target."
                ),
            })

    popup_state = _consume_popup_state(session_id)
    popup_events = popup_state.get("popup_events") or []
    opened_tabs = [
        event for event in popup_events
        if isinstance(event, dict) and event.get("status") == "registered"
    ]
    if opened_tabs:
        active_tab_id = popup_state.get("active_tab_id")
        active_tab = next((
            item for item in (popup_state.get("tabs") or [])
            if isinstance(item, dict) and item.get("tab_id") == active_tab_id
        ), None)
        if active_tab:
            nav["url"] = active_tab.get("url", nav.get("url", ""))
            nav["title"] = active_tab.get("title", nav.get("title", ""))
        if canvas_view:
            try:
                refreshed = json.loads(browser_screenshot(
                    session_id=session_id,
                    full_page=False,
                    timeout_ms=timeout_ms,
                ))
                if refreshed.get("canvas_path"):
                    nav["canvas_path"] = refreshed["canvas_path"]
                if refreshed.get("url"):
                    nav["url"] = refreshed["url"]
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                log.debug("browser_act popup Canvas refresh failed: %s", exc)

    # Post-action snapshot for the agent's next decision.
    post_evidence = None
    try:
        post = _internal_snapshot(session_id, include_text=False,
                                  timeout_ms=max(timeout_ms, 15000))
        post_hash = post.get("snapshot_hash", "")
        if isinstance(post.get("page_evidence"), dict):
            post_evidence = dict(post["page_evidence"])
    except RuntimeError as e:
        post_hash = f"ERROR: {e}"

    # Wave 7.G3: write the successful plan to the cache on a fresh miss.
    # We write AFTER dispatch succeeds so hallucinated refs can't pollute
    # the cache (a ref the model invented but can't be dispatched to
    # never gets written). evicted_and_replan also writes — it's a fresh
    # successful plan from the re-planner.
    # Wave 7.G4: vision plans (cache_status == "bypassed_vision") are
    # never cached — value shape locked to ref+role+name and vision
    # plans carry coords instead.
    if (not deterministic and _ACT_CACHE_ENABLED
            and cache_status in ("miss", "evicted_and_replan")
            and snap_hash and ref_data is not None):
        # Use the CURRENT ref_data's role/name — post-navigation ref_data
        # might differ, but we want the pre-action state for drift checks.
        _BROWSER_ACT_CACHE.put(
            snap_hash, instruction,
            ref=ref, action=action, args=args,
            role_at_write=ref_data.get("role", ""),
            name_at_write=ref_data.get("name", ""),
        )

    result = {
        "session_id": session_id,
        "action_taken": action,
        "ref": ref if ref_data is not None else None,
        "role": ref_data.get("role", "") if ref_data else None,
        "name": ref_data.get("name", "") if ref_data else None,
        "url": nav.get("url", ""),
        "title": nav.get("title", ""),
        "post_snapshot_hash": post_hash,
        "stale_ref_retried": stale_ref_retried,
        "plan_source": plan_source,
        "cache_status": cache_status,
    }
    if cache_age_s is not None:
        result["cache_age_s"] = round(cache_age_s, 3)
    if plan_source == "vision":
        result["vision_confidence"] = (
            round(vision_confidence, 4) if vision_confidence is not None else None)
        result["vision_coords"] = {
            "x": args.get("x"), "y": args.get("y"),
        }
    if auto_opened:
        result["auto_opened_session"] = True
    if nav.get("canvas_path"):
        result["canvas_path"] = nav["canvas_path"]
        result["viewport"] = nav.get("viewport") or {}
        image_width, image_height = _png_dimensions(nav["canvas_path"])
        result["image"] = {
            "width": image_width,
            "height": image_height,
        }
    if nav.get("canvas_error"):
        result["canvas_error"] = nav["canvas_error"]
    if nav.get("action_mode"):
        result["action_mode"] = nav["action_mode"]
    if post_evidence:
        result["page_evidence"] = post_evidence
    if popup_state:
        result["active_tab_id"] = popup_state.get("active_tab_id")
    if popup_events:
        result["popup_events"] = popup_events
        result["opened_tabs"] = opened_tabs
    # Record the real action only after dispatch succeeds. Target metadata is
    # captured before dispatch because a click can navigate and detach it.
    try:
        from tools.browser_journal import record_action
        journal_args = dict(nav.get("journal_target") or {})
        if action == "fill":
            journal_args["value"] = args.get("text", "")
        elif action == "select_option":
            journal_args["option"] = args.get("option", "")
        elif action == "press":
            journal_args["key"] = args.get("key", "")
        elif action == "vision_click":
            journal_args.update({"x": args.get("x"), "y": args.get("y")})
        if instruction:
            journal_args["instruction"] = instruction
        record_action(
            session_id,
            action,
            journal_args,
            result_summary=f"{action} {journal_args.get('name', '')}".strip(),
            page_url=nav.get("url", ""),
        )
    except Exception:
        pass
    return json.dumps(result)


# ── Tool 9 (Wave 7.G2): browser_extract ──────────────────────

# Guarded file upload. Kept separate from browser_act so models cannot turn
# an ordinary fill/click instruction into an implicit local-data disclosure.
_UPLOAD_MAX_FILES = int(os.environ.get("TQ_BROWSER_UPLOAD_MAX_FILES", "10"))
_UPLOAD_MAX_FILE_BYTES = int(os.environ.get(
    "TQ_BROWSER_UPLOAD_MAX_FILE_BYTES", str(50 * 1024 * 1024)))
_UPLOAD_MAX_TOTAL_BYTES = int(os.environ.get(
    "TQ_BROWSER_UPLOAD_MAX_TOTAL_BYTES", str(100 * 1024 * 1024)))
_UPLOAD_SENSITIVE_SUFFIXES = frozenset((
    ".key", ".pem", ".p12", ".pfx", ".kdbx", ".ovpn",
))


def _coerce_upload_path_list(path: str, paths: Any) -> list[str]:
    raw_paths = []
    if path:
        raw_paths.append(str(path))
    if isinstance(paths, str):
        text = paths.strip()
        if text:
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"paths is not valid JSON: {exc}") from exc
                if not isinstance(parsed, list):
                    raise ValueError("paths JSON must be an array")
                raw_paths.extend(str(item) for item in parsed)
            else:
                raw_paths.append(text)
    elif isinstance(paths, (list, tuple)):
        raw_paths.extend(str(item) for item in paths)
    elif paths not in (None, ""):
        raise ValueError("paths must be a list, JSON array, or single path")
    return [item.strip() for item in raw_paths if item and item.strip()]


def _validate_upload_paths(path: str = "", paths: Any = None) -> list[dict]:
    from tools.builtin import _validate_agent_path

    requested = _coerce_upload_path_list(path, paths)
    if not requested:
        raise ValueError("provide path or paths")
    max_files = max(1, min(50, _UPLOAD_MAX_FILES))
    if len(requested) > max_files:
        raise ValueError(f"at most {max_files} files may be uploaded at once")

    validated = []
    seen = set()
    total_bytes = 0
    allow_sensitive = os.environ.get(
        "TQ_BROWSER_UPLOAD_ALLOW_SENSITIVE", "0").strip().lower() in {
            "1", "true", "yes", "on",
        }
    for requested_path in requested:
        resolved = _validate_agent_path(requested_path)
        if not resolved:
            raise ValueError(
                f"upload path is outside allowed roots or sensitive: "
                f"{requested_path}")
        resolved = os.path.realpath(resolved)
        if resolved in seen:
            continue
        if not os.path.isfile(resolved):
            raise ValueError(f"upload path is not a regular file: {requested_path}")
        name = os.path.basename(resolved)
        if (not allow_sensitive
                and name.lower().endswith(tuple(_UPLOAD_SENSITIVE_SUFFIXES))):
            raise ValueError(
                f"sensitive credential/key file type is blocked: {name}; "
                "set TQ_BROWSER_UPLOAD_ALLOW_SENSITIVE=1 only for an "
                "operator-approved exception")
        size = os.path.getsize(resolved)
        if size > _UPLOAD_MAX_FILE_BYTES:
            raise ValueError(
                f"upload file exceeds {_UPLOAD_MAX_FILE_BYTES:,} byte cap: "
                f"{name} ({size:,} bytes)")
        total_bytes += size
        if total_bytes > _UPLOAD_MAX_TOTAL_BYTES:
            raise ValueError(
                f"upload batch exceeds {_UPLOAD_MAX_TOTAL_BYTES:,} byte cap")
        seen.add(resolved)
        validated.append({"path": resolved, "name": name, "size_bytes": size})
    return validated


@_maybe_register_v2(
    "browser_upload",
    "Upload one or more existing local files into the active browser page. "
    "Target a file input by snapshot ref, CSS selector, visible label, or "
    "the default input[type=file]. Set trigger=true when the target is a "
    "button that opens a file chooser. This is an external data disclosure: "
    "confirmed must be true, and may be set only after the user explicitly "
    "authorizes the exact files and destination site. With confirmed=false "
    "the tool performs validation and returns a no-side-effect preview. "
    "Credential paths and key/certificate containers are blocked by default; "
    "file count and byte limits are configurable. Set canvas_view=true for a "
    "post-upload viewport while avoiding pages that display sensitive data.",
    category="browser",
    parallel_safe=False,
)
def browser_upload(session_id: str, path: str = "",
                   paths: List[str] | str | None = None,
                   ref: int = 0, selector: str = "", label: str = "",
                   trigger: bool = False, confirmed: bool = False,
                   timeout_ms: int = 30000,
                   canvas_view: bool = False) -> str:
    """Validate and, with explicit confirmation, upload local files."""
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_upload requires a persistent session_id"
    trigger = coerce_bool(trigger, default=False)
    confirmed = coerce_bool(confirmed, default=False)
    canvas_view = coerce_bool(canvas_view, default=False)
    try:
        ref = int(ref) if ref not in (None, "") else 0
    except (TypeError, ValueError):
        ref = 0
    try:
        timeout_ms = max(1000, min(120000, int(timeout_ms)))
    except (TypeError, ValueError):
        timeout_ms = 30000
    try:
        files = _validate_upload_paths(path=path, paths=paths)
    except (OSError, TypeError, ValueError) as exc:
        return _format_error("browser_upload", exc)

    target_summary = (
        f"ref:{ref}" if ref > 0 else
        f"selector:{selector}" if selector else
        f"label:{label}" if label else
        "selector:input[type=file]"
    )
    public_files = [
        {"name": item["name"], "size_bytes": item["size_bytes"]}
        for item in files
    ]
    try:
        sess = get_session(session_id)
        destination = run_in_session(
            session_id,
            lambda page: {"url": page.url, "title": page.title() or ""},
            timeout=10.0,
        )
    except Exception as exc:
        return _format_error("browser_upload", exc)
    if not confirmed:
        return json.dumps({
            "status": "confirmation_required",
            "side_effect_performed": False,
            "session_id": session_id,
            "target": target_summary,
            "trigger": trigger,
            "files": public_files,
            "total_bytes": sum(item["size_bytes"] for item in files),
            "destination": destination,
            "instruction": (
                "Ask the user to approve these exact filenames and the "
                "current destination site, then retry with confirmed=true."
            ),
        })

    ref_data = _resolve_ref(sess, ref) if ref > 0 else None
    if ref > 0 and ref_data is None:
        return json.dumps({
            "error": "ref_not_found",
            "ref": ref,
            "session_id": session_id,
            "hint": "Take a fresh browser_snapshot and retry with its ref.",
        })

    upload_paths = [item["path"] for item in files]

    def _do_upload(page):
        if ref_data is not None:
            locator = _locator_for_ref(page, ref, ref_data)
        elif selector:
            locator = _first_with_warn(page.locator(selector), selector)
        elif label:
            locator = _first_with_warn(
                page.get_by_label(label, exact=False), f"label={label!r}")
        else:
            locator = _first_with_warn(
                page.locator('input[type="file"]'), 'input[type="file"]')

        if trigger:
            with page.expect_file_chooser(timeout=timeout_ms) as chooser_info:
                locator.click(timeout=timeout_ms)
            chooser_info.value.set_files(upload_paths)
        else:
            locator.set_input_files(upload_paths, timeout=timeout_ms)
        try:
            page.wait_for_timeout(500)
        except Exception:
            pass
        result = {"url": page.url, "title": page.title() or ""}
        if canvas_view:
            canvas_path = _canvas_screenshot_path(session_id)
            try:
                _safe_screenshot(page, canvas_path, full_page=False)
                result["canvas_path"] = canvas_path
            except Exception as exc:
                result["canvas_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return result

    try:
        page_result = run_in_session(
            session_id, _do_upload, timeout=timeout_ms / 1000 + 15)
    except Exception as exc:
        return _format_error("browser_upload", exc)

    popup_state = _consume_popup_state(session_id)
    output = {
        "status": "uploaded",
        "side_effect_performed": True,
        "session_id": session_id,
        "target": target_summary,
        "trigger": trigger,
        "files": public_files,
        "total_bytes": sum(item["size_bytes"] for item in files),
        "url": page_result.get("url", ""),
        "title": page_result.get("title", ""),
        "active_tab_id": popup_state.get("active_tab_id"),
    }
    if page_result.get("canvas_path"):
        output["canvas_path"] = page_result["canvas_path"]
    if page_result.get("canvas_error"):
        output["canvas_error"] = page_result["canvas_error"]
    if popup_state.get("popup_events"):
        output["popup_events"] = popup_state["popup_events"]
    try:
        from tools.browser_journal import record_action
        record_action(
            session_id,
            "upload",
            {"target": target_summary,
             "filenames": [item["name"] for item in files]},
            result_summary=f"uploaded {len(files)} file(s)",
            page_url=output["url"],
        )
    except Exception:
        pass
    return json.dumps(output)


@_maybe_register_v2(
    "browser_extract",
    "Extract structured data from the current page. Takes instruction (what "
    "to extract) + schema (optional target shape, as a dict or JSON string). "
    "Under the hood: browser_snapshot with include_text=True → send the "
    "ax-tree + instruction + schema to the active model → parse JSON. "
    "Fails gracefully when the model output is unparseable. Prefer an explicit "
    "schema for consistent results. This tool is model-driven and should not "
    "be used to summarize public article prose; use web_fetch on the exact "
    "observed article URL for that faster deterministic path.",
    category="browser",
    parallel_safe=False,
)
def browser_extract(instruction: str, schema: Any = None,
                    session_id: str = "",
                    max_out_bytes: int = 0,
                    timeout_ms: int = 45000) -> str:
    instruction = (instruction or "").strip()
    if not instruction:
        return "ERROR: browser_extract requires a non-empty instruction"
    session_id = clean_session_id(session_id)
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 45000
    except (TypeError, ValueError):
        timeout_ms = 45000

    # Normalize schema: accept dict or JSON string.
    if isinstance(schema, str):
        try:
            schema = json.loads(schema) if schema.strip() else {}
        except json.JSONDecodeError:
            return f"ERROR: schema is not valid JSON: {schema[:200]!r}"
    if schema is None:
        schema = {}
    if not isinstance(schema, dict):
        return (f"ERROR: schema must be a dict or JSON-string "
                f"(got {type(schema).__name__})")

    auto_opened = False
    if not session_id:
        try:
            new_sess = _open_session()
        except Exception as e:
            return _format_error("browser_extract", e)
        session_id = new_sess.session_id
        auto_opened = True

    log.info("BROWSER_EXTRACT session=%s instr=%r schema_keys=%s",
             session_id, instruction[:80],
             sorted(schema.keys()) if schema else [])

    try:
        snap = _internal_snapshot(
            session_id,
            include_text=True,
            max_out_bytes=max_out_bytes,
            timeout_ms=max(timeout_ms, 15000),
        )
    except RuntimeError as e:
        return _format_error("browser_extract", e)

    plan = _plan_extract_via_llm(instruction, snap.get("snapshot", ""), schema)
    result = {
        "session_id": session_id,
        "url": snap.get("url", ""),
        "title": snap.get("title", ""),
        "snapshot_hash": snap.get("snapshot_hash", ""),
        "schema": schema,
    }
    if isinstance(plan, dict) and "error" in plan:
        result["error"] = plan.get("error")
        result["raw"] = plan.get("raw", "")[:400]
        result["data"] = None
    else:
        result["data"] = plan
    if auto_opened:
        result["auto_opened_session"] = True
    return json.dumps(result)


# ── Tool 10 (Wave 7.G2): browser_observe ─────────────────────

@_maybe_register_v2(
    "browser_observe",
    "Report what can be done on the current page. Returns a list of "
    "actionable candidates: [{ref, role, name, suggested_action}, ...]. "
    "Structural by default (fast, no LLM call). Pass narrate=true to ask "
    "the active model to describe each candidate in one sentence. "
    "Cap via max_candidates (default 20, up to 100).",
    category="browser",
    parallel_safe=False,
)
def browser_observe(session_id: str = "", url: str = "",
                    narrate: bool = False,
                    max_candidates: int = 0,
                    timeout_ms: int = 15000) -> str:
    session_id = clean_session_id(session_id)
    narrate = coerce_bool(narrate, default=False)
    # max_candidates=0 → use env-backed default; otherwise clamp into [floor, ceil].
    try:
        mc = int(max_candidates) if max_candidates not in (None, "") else 0
    except (TypeError, ValueError):
        mc = 0
    if mc <= 0:
        mc = _OBSERVE_MAX_CANDIDATES_DEFAULT
    max_candidates = max(_OBSERVE_MAX_CANDIDATES_FLOOR,
                         min(_OBSERVE_MAX_CANDIDATES_CEIL, mc))
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else 15000
    except (TypeError, ValueError):
        timeout_ms = 15000

    auto_opened = False
    if not session_id:
        try:
            new_sess = _open_session()
        except Exception as e:
            return _format_error("browser_observe", e)
        session_id = new_sess.session_id
        auto_opened = True

    log.info("BROWSER_OBSERVE session=%s narrate=%s max=%d",
             session_id, narrate, max_candidates)

    try:
        snap = _internal_snapshot(session_id,
                                  url=url,
                                  include_text=False,
                                  timeout_ms=timeout_ms)
    except RuntimeError as e:
        return _format_error("browser_observe", e)

    try:
        sess = get_session(session_id)
    except KeyError as e:
        return _format_error("browser_observe", e)

    # Build the candidates list from session.ax_refs, filtering to
    # interactive roles. Preserve ref ordering for stability.
    candidates = []
    for ref in sorted(sess.ax_refs.keys()):
        entry = sess.ax_refs[ref]
        role = entry.get("role", "")
        if role not in _INTERACTIVE_ROLES_SET:
            continue
        name = entry.get("name", "")
        frame = int(entry.get("frame", 0) or 0)
        cand = {
            "ref": ref,
            "role": role,
            "name": name,
            "suggested_action": _ROLE_TO_ACTION_HINT.get(role, "click"),
        }
        if frame > 0:
            cand["frame"] = frame
        candidates.append(cand)
        if len(candidates) >= max_candidates:
            break

    narrated = False
    if narrate and candidates:
        cand_payload = json.dumps(
            [{"ref": c["ref"], "role": c["role"], "name": c["name"],
              "suggested_action": c["suggested_action"]}
             for c in candidates],
            ensure_ascii=False,
        )
        messages = [
            {"role": "system", "content": _observe_narrate_system_prompt()},
            {"role": "user", "content": f"Candidates:\n{cand_payload}"},
        ]
        narration = _model_chat_json(messages, _ACT_LLM_TIMEOUT,
                                     max_tokens=2048)
        if isinstance(narration, list):
            desc_by_ref = {}
            for item in narration:
                if isinstance(item, dict) and "ref" in item and "description" in item:
                    try:
                        desc_by_ref[int(item["ref"])] = str(item["description"])[:200]
                    except (TypeError, ValueError):
                        continue
            if desc_by_ref:
                for c in candidates:
                    desc = desc_by_ref.get(c["ref"])
                    if desc:
                        c["description"] = desc
                narrated = True

    result = {
        "session_id": session_id,
        "url": snap.get("url", ""),
        "title": snap.get("title", ""),
        "snapshot_hash": snap.get("snapshot_hash", ""),
        "candidates": candidates,
        "count": len(candidates),
        "narrated": narrated,
    }
    if auto_opened:
        result["auto_opened_session"] = True
    return json.dumps(result)


def _normalize_layout_selectors(selectors: Any) -> List[str]:
    """Return a small, ordered set of CSS selectors for layout inspection."""
    if isinstance(selectors, str):
        raw = selectors.strip()
        if not raw:
            raise ValueError("selectors must not be empty")
        parsed: Any = None
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
        items = parsed if isinstance(parsed, list) else [raw]
    elif isinstance(selectors, (list, tuple)):
        items = list(selectors)
    else:
        raise ValueError("selectors must be a CSS selector or a list of selectors")

    if not items:
        raise ValueError("selectors must not be empty")
    if len(items) > _LAYOUT_MAX_SELECTORS:
        raise ValueError(
            f"selectors exceeds the {_LAYOUT_MAX_SELECTORS}-selector limit"
        )

    normalized: List[str] = []
    seen = set()
    for index, item in enumerate(items):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"selector {index} must be a non-empty string")
        selector = item.strip()
        if len(selector) > _LAYOUT_MAX_SELECTOR_CHARS:
            raise ValueError(
                f"selector {index} exceeds {_LAYOUT_MAX_SELECTOR_CHARS} characters"
            )
        if selector not in seen:
            normalized.append(selector)
            seen.add(selector)
    return normalized


_LAYOUT_INSPECT_JS = r"""(args) => {
  const styleKeys = [
    'display', 'position', 'boxSizing',
    'gridTemplateColumns', 'gridTemplateRows', 'gridColumn', 'gridRow',
    'width', 'minWidth', 'maxWidth', 'height', 'minHeight', 'maxHeight',
    'overflow', 'overflowX', 'overflowY', 'overflowWrap', 'wordBreak',
    'whiteSpace', 'fontSize', 'lineHeight', 'padding', 'margin', 'gap',
    'alignSelf', 'justifySelf'
  ];
  const round = (value) => Number.isFinite(value)
    ? Math.round(value * 100) / 100
    : null;
  const rectFor = (element) => {
    const rect = element.getBoundingClientRect();
    return {
      x: round(rect.x), y: round(rect.y), width: round(rect.width),
      height: round(rect.height), top: round(rect.top),
      right: round(rect.right), bottom: round(rect.bottom), left: round(rect.left)
    };
  };
  const describe = (element) => {
    const style = getComputedStyle(element);
    const computed = {};
    for (const key of styleKeys) computed[key] = style[key] || '';
    const rawClass = typeof element.className === 'string'
      ? element.className
      : (element.getAttribute('class') || '');
    const text = (element.innerText || element.textContent || '')
      .replace(/\s+/g, ' ').trim().slice(0, 160);
    return {
      tag: element.tagName.toLowerCase(),
      id: (element.id || '').slice(0, 160),
      class_name: rawClass.slice(0, 240),
      text,
      rect: rectFor(element),
      computed
    };
  };
  const results = [];
  for (const selector of args.selectors) {
    try {
      const matches = Array.from(document.querySelectorAll(selector));
      results.push({
        selector,
        match_count: matches.length,
        truncated: matches.length > args.maxMatches,
        elements: matches.slice(0, args.maxMatches).map(describe)
      });
    } catch (error) {
      results.push({
        selector,
        match_count: 0,
        truncated: false,
        elements: [],
        error: String(error && error.message ? error.message : error).slice(0, 240)
      });
    }
  }
  return {
    viewport: {
      width: window.innerWidth,
      height: window.innerHeight,
      device_scale_factor: window.devicePixelRatio || 1
    },
    results
  };
}"""


@_maybe_register_v2(
    "browser_layout_inspect",
    "Inspect bounded, read-only browser layout facts for CSS selectors. "
    "Returns viewport size plus element bounding boxes and a fixed subset of "
    "computed layout styles. Pass one CSS selector or a list (maximum 12); "
    "max_matches is capped at 4 per selector. This tool does not accept or "
    "execute caller-provided JavaScript. Use it before changing CSS when a "
    "screenshot reveals overlap, wrapping, clipping, or wasted space.",
    category="browser",
    parallel_safe=False,
)
def browser_layout_inspect(selectors: List[str], session_id: str = "",
                           url: str = "", timeout_ms: int = 15000,
                           max_matches: int = _LAYOUT_DEFAULT_MATCHES) -> str:
    try:
        requested_selectors = _normalize_layout_selectors(selectors)
    except ValueError as exc:
        return f"ERROR: browser_layout_inspect {exc}"
    session_id = clean_session_id(session_id)
    url = str(url or "").strip()
    if not session_id and not url:
        return "ERROR: browser_layout_inspect requires either url or session_id"
    timeout_ms = _coerce_int(timeout_ms, 15000, 1000, 60000)
    max_matches = _coerce_int(
        max_matches, _LAYOUT_DEFAULT_MATCHES, 1, _LAYOUT_MAX_MATCHES
    )
    allow_private = _managed_preview_private_allowed(url)
    if session_id and url and allow_private:
        _associate_managed_preview_session(session_id, url)

    eval_args = {
        "selectors": list(requested_selectors),
        "maxMatches": max_matches,
    }

    def _do_inspect(page):
        if url:
            safe_goto(
                page, url, wait_until=_DEFAULT_WAIT_UNTIL,
                timeout=timeout_ms, allow_private=allow_private,
            )
        payload = page.evaluate(_LAYOUT_INSPECT_JS, dict(eval_args))
        return payload, page.url, page.title() or ""

    try:
        if session_id:
            payload, final_url, title = run_in_session(
                session_id, _do_inspect, timeout=timeout_ms / 1000 + 10
            )
        else:
            with _page_context() as page:
                payload, final_url, title = _do_inspect(page)
    except Exception as exc:
        return _format_error("browser_layout_inspect", exc)

    if not isinstance(payload, dict):
        return _format_error(
            "browser_layout_inspect",
            RuntimeError(f"unexpected layout payload: {type(payload).__name__}"),
        )
    payload["url"] = final_url
    payload["title"] = title
    payload["session_id"] = session_id or None
    payload["selector_count"] = len(requested_selectors)
    payload["max_matches"] = max_matches
    return json.dumps(payload)


# ── Tool 11-14 (Wave 7.G6): browser_tab_* ────────────────────
# Multi-tab support. The worker thread owns a tab registry and an
# active-tab pointer; these four tools enqueue tab operations onto the
# same session work queue that carries G1-G4's page closures. Existing
# tools (browser_snapshot/act/extract/observe) target whichever tab is
# currently active without knowing tabs exist.

@_maybe_register_v2(
    "browser_tab_open",
    "Open a new tab in the session's browser. url is optional "
    "(blank → about:blank). switch (default True) makes the new tab "
    "active; set switch=False to open in background and keep the "
    "original tab active. Returns {session_id, tab_id, url, title, "
    "active_tab_id}. Refuses with {error: \"tab_cap_exceeded\"} if the "
    "session is at TQ_BROWSER_MAX_TABS_PER_SESSION.",
    category="browser",
    parallel_safe=False,
)
def browser_tab_open(session_id: str = "", url: str = "",
                      switch: bool = True) -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_tab_open requires a session_id from browser_snapshot"
    url = (url or "").strip()
    allow_private = _managed_preview_private_allowed(url)
    if allow_private:
        _associate_managed_preview_session(session_id, url)
    try:
        result = _run_tab_op(
            session_id,
            {"kind": "open", "url": url, "switch": bool(switch),
             "allow_private": allow_private},
            timeout=45.0,
        )
    except Exception as e:
        return _format_error("browser_tab_open", e)
    result["session_id"] = session_id
    return json.dumps(result)


@_maybe_register_v2(
    "browser_tab_list",
    "List all tabs in the session. Returns {session_id, active_tab_id, "
    "tabs: [{tab_id, url, title}, ...]} with tabs in MRU order (active "
    "tab first), plus one-shot popup_events since the previous action/list. "
    "Closed pages are removed from the registry automatically.",
    category="browser",
    parallel_safe=True,
)
def browser_tab_list(session_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_tab_list requires a session_id"
    try:
        result = _run_tab_op(session_id, {"kind": "list"}, timeout=10.0)
    except Exception as e:
        return _format_error("browser_tab_list", e)
    result["session_id"] = session_id
    return json.dumps(result)


@_maybe_register_v2(
    "browser_tab_switch",
    "Activate a different tab in the session. Clears the session's "
    "ax_refs — call browser_snapshot after switching if you need fresh "
    "refs for the new active tab. Returns {session_id, active_tab_id, "
    "url, title}, or {error: \"tab_not_found\"} on an unknown tab_id.",
    category="browser",
    parallel_safe=False,
)
def browser_tab_switch(session_id: str = "", tab_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_tab_switch requires a session_id"
    if not tab_id:
        return "ERROR: browser_tab_switch requires a tab_id"
    try:
        result = _run_tab_op(
            session_id,
            {"kind": "switch", "tab_id": tab_id},
            timeout=10.0,
        )
    except Exception as e:
        return _format_error("browser_tab_switch", e)
    result["session_id"] = session_id
    return json.dumps(result)


@_maybe_register_v2(
    "browser_tab_close",
    "Close a tab. Refuses with {error: \"cannot_close_last_tab\"} on "
    "the session's only remaining tab (use browser_session_close to "
    "end the whole session). When the closed tab was the active one, "
    "the most-recently-used remaining tab is promoted to active. "
    "Returns {session_id, closed, active_tab_id, remaining}.",
    category="browser",
    parallel_safe=False,
)
def browser_tab_close(session_id: str = "", tab_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_tab_close requires a session_id"
    if not tab_id:
        return "ERROR: browser_tab_close requires a tab_id"
    try:
        result = _run_tab_op(
            session_id,
            {"kind": "close", "tab_id": tab_id},
            timeout=15.0,
        )
    except Exception as e:
        return _format_error("browser_tab_close", e)
    result["session_id"] = session_id
    return json.dumps(result)


# ── Tool 15 (Wave 7.G7): browser_downloads_wait ──────────────
# Block until the session's per-session download queue has at least
# min_count records, then drain + return them. Downloads arrive via
# per-tab page.on("download", ...) listeners installed at tab open;
# the handler saves each file under _DOWNLOADS_DIR/{session_id}/ and
# enforces per-file / per-session size + count caps.

@_maybe_register_v2(
    "browser_downloads_wait",
    "Wait for at least min_count downloads to arrive on this session "
    "and drain them. Blocks up to timeout_ms ms (default 30000). "
    "Returns {session_id, downloads: [{tab_id, filename, path, url, "
    "size_bytes, received_at, status}], timed_out}. status is one of: "
    "success, refused_size_cap, refused_aggregate_cap, "
    "refused_count_cap, failed. Each call returns only records that "
    "arrived since the previous call (drain semantics). Files live "
    "under a per-bridge temp dir that's age-swept "
    "(TQ_BROWSER_DOWNLOAD_MAX_AGE seconds, default 600s). The session's "
    "own close also removes its download subdir immediately.",
    category="browser",
    parallel_safe=True,
)
def browser_downloads_wait(session_id: str = "",
                            timeout_ms: int = 0,
                            min_count: int = 1) -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_downloads_wait requires a session_id"
    try:
        timeout_ms = int(timeout_ms) if timeout_ms else _DOWNLOAD_WAIT_DEFAULT_TIMEOUT_MS
    except (TypeError, ValueError):
        timeout_ms = _DOWNLOAD_WAIT_DEFAULT_TIMEOUT_MS
    if timeout_ms < 0:
        timeout_ms = 0
    try:
        min_count = max(1, int(min_count) if min_count else 1)
    except (TypeError, ValueError):
        min_count = 1
    try:
        sess = get_session(session_id)
    except KeyError as e:
        return _format_error("browser_downloads_wait", e)

    deadline = time.time() + (timeout_ms / 1000.0)
    drained: list = []
    # Drain-loop: pull everything available, check min_count, block on
    # the event if we're still short. Event.wait returns True on set()
    # and False on timeout — either way we loop around to drain again.
    while len(drained) < min_count:
        while True:
            try:
                drained.append(sess.downloads_q.get_nowait())
            except queue.Empty:
                break
        if len(drained) >= min_count:
            break
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        # Clear BEFORE waiting so a set() that happens now counts.
        sess.downloads_event.clear()
        sess.downloads_event.wait(timeout=remaining)

    # If the queue is empty after draining, clear the event so the
    # next call's wait starts fresh. If more records arrived between
    # the drain and this check, leave event set — caller learns on
    # next wait.
    if sess.downloads_q.empty():
        sess.downloads_event.clear()

    with _sessions_lock:
        sess.last_used = time.time()
    return json.dumps({
        "session_id": session_id,
        "downloads": drained,
        "timed_out": len(drained) < min_count,
    })


# ── Wave 11.G13 — Pixel grounding tools ──────────────────────


@_maybe_register_v2(
    "browser_pixel_locate",
    "Wave 11.G13. Take a screenshot of the active session and ask "
    "a vision-routed model (Holo2 / UI-TARS / etc.) to locate the "
    "described UI element. Returns pixel coordinates or null. "
    "Requires TQ_G13_ENABLED=1 + a vision-capable endpoint in the "
    "fleet.",
    category="browser",
    parallel_safe=False,
)
def browser_pixel_locate(session_id: str = "",
                         target_description: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_pixel_locate requires a session_id"
    if not target_description:
        return "ERROR: browser_pixel_locate requires target_description"
    try:
        from agent.agent_pixel_grounding import locate_element
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return json.dumps(locate_element(session_id, target_description))


@_maybe_register_v2(
    "browser_pixel_click",
    "Wave 11.G13. Locate-then-click: take a screenshot, ask a "
    "vision model where the target is, click those pixel coords "
    "via the browser mouse, verify by reading the new URL. Use as "
    "fallback when browser_click / browser_act can't reach the "
    "element via DOM. Requires TQ_G13_ENABLED=1 + vision endpoint.",
    category="browser",
    parallel_safe=False,
)
def browser_pixel_click(session_id: str = "",
                        target_description: str = "",
                        wait_after_ms: int = 500) -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_pixel_click requires a session_id"
    if not target_description:
        return "ERROR: browser_pixel_click requires target_description"
    try:
        from agent.agent_pixel_grounding import pixel_click
    except Exception as e:
        return f"ERROR: import failed: {e}"
    try:
        wait_ms = max(0, int(wait_after_ms))
    except (TypeError, ValueError):
        wait_ms = 500
    return json.dumps(pixel_click(
        session_id, target_description, wait_after_ms=wait_ms))


# ── Wave 11.G8 — Network interception + HAR export tools ────


@_maybe_register_v2(
    "browser_route_block",
    "Wave 11.G8. Register a URL pattern (Playwright glob, e.g. "
    "`**/ads/**`, or `re:<python_regex>` for regex) that the session "
    "should abort. Useful for blocking ad/tracker domains or "
    "isolating a page from analytics during automation.",
    category="browser",
    parallel_safe=False,
)
def browser_route_block(session_id: str = "", pattern: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_route_block requires a session_id"
    if not pattern:
        return "ERROR: browser_route_block requires a pattern"
    try:
        from tools.browser_routes import (
            register_block, install_block_on_page,
        )
    except Exception as e:
        return f"ERROR: import failed: {e}"
    res = register_block(session_id, pattern)
    if not res.get("ok"):
        return json.dumps(res)
    # Install on the live page too (blocks already in the registry
    # land on the next page-load via apply_blocks_to_context, but a
    # mid-session add wants immediate effect).
    sess = get_session(session_id)
    if sess is None:
        return json.dumps(res)
    def _install(page):
        return install_block_on_page(page, pattern)

    try:
        run_in_session(session_id, _install, timeout=10.0)
    except Exception as e:
        log.warning("G8 install failed sid=%s: %s", session_id[:16], e)
    return json.dumps(res)


@_maybe_register_v2(
    "browser_route_unblock",
    "Wave 11.G8. Remove a previously-registered URL block from a "
    "session. Pass the same pattern string used in browser_route_block.",
    category="browser",
    parallel_safe=False,
)
def browser_route_unblock(session_id: str = "", pattern: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_route_unblock requires a session_id"
    if not pattern:
        return "ERROR: browser_route_unblock requires a pattern"
    try:
        from tools.browser_routes import (
            register_unblock, uninstall_block_on_page,
        )
    except Exception as e:
        return f"ERROR: import failed: {e}"
    res = register_unblock(session_id, pattern)
    sess = get_session(session_id)
    if sess is not None:
        def _uninstall(page):
            return uninstall_block_on_page(page, pattern)

        try:
            run_in_session(session_id, _uninstall, timeout=10.0)
        except Exception as e:
            log.warning("G8 uninstall failed sid=%s: %s", session_id[:16], e)
    return json.dumps(res)


@_maybe_register_v2(
    "browser_route_list",
    "Wave 11.G8. List active URL blocks for a session.",
    category="browser",
    parallel_safe=True,
)
def browser_route_list(session_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_route_list requires a session_id"
    try:
        from tools.browser_routes import list_blocks
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return json.dumps({
        "session_id": session_id,
        "patterns": list_blocks(session_id),
    })


@_maybe_register_v2(
    "browser_har_export",
    "Wave 11.G8. Read a Playwright trace zip (saved earlier by "
    "browser_trace_export) and emit an HTTP Archive 1.2 JSON file. "
    "Useful for opening the network archive in Chrome DevTools, "
    "Charles, Wireshark, or any other HAR-aware tool. Saved under "
    "TQ_G8_HAR_DIR.",
    category="browser",
    parallel_safe=True,
)
def browser_har_export(trace_zip_path: str = "", label: str = "") -> str:
    if not trace_zip_path:
        return "ERROR: browser_har_export requires trace_zip_path"
    try:
        from tools.browser_har import extract_har
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return json.dumps(extract_har(trace_zip_path, label=label))


# ── Wave 11.G9 — Mobile / device emulation tools ─────────────


@_maybe_register_v2(
    "browser_mobile_emulate",
    "Wave 11.G9. Apply a mobile / tablet device descriptor to an "
    "open browser session (UA + viewport + device-scale-factor + "
    "touch). Pass a device name from browser_mobile_devices(). "
    "The new descriptor takes effect for the NEXT navigation.",
    category="browser",
    parallel_safe=False,
)
def browser_mobile_emulate(session_id: str = "",
                            device: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_mobile_emulate requires a session_id"
    if not device:
        return "ERROR: browser_mobile_emulate requires a device name"
    try:
        from tools.browser_mobile import get_device, apply_to_page
    except Exception as e:
        return f"ERROR: import failed: {e}"
    descriptor = get_device(device)
    if descriptor is None:
        return (f"ERROR: unknown device {device!r}; call "
                "browser_mobile_devices for the supported list")
    sess = get_session(session_id)
    if sess is None:
        return f"ERROR: unknown session_id {session_id!r}"
    def _apply(page):
        return bool(apply_to_page(page, descriptor))

    try:
        ok = run_in_session(session_id, _apply, timeout=10.0)
    except TimeoutError:
        return "ERROR: browser_mobile_emulate timed out"
    except Exception as e:
        return f"ERROR: {e}"
    return json.dumps({
        "ok": bool(ok), "session_id": session_id, "device": device,
        "viewport": descriptor.get("viewport", {}),
    })


@_maybe_register_v2(
    "browser_mobile_devices",
    "Wave 11.G9. List supported mobile / tablet device names for "
    "browser_mobile_emulate. Each descriptor uses a Firefox-compatible "
    "UA (the bridge runs Camoufox, a patched Firefox, so Chrome-stamped "
    "UAs would fingerprint inconsistently).",
    category="browser",
    parallel_safe=True,
)
def browser_mobile_devices() -> str:
    try:
        from tools.browser_mobile import DEVICES, list_devices
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return json.dumps({
        "count": len(DEVICES),
        "devices": [
            {"name": n,
             "viewport": DEVICES[n].get("viewport", {}),
             "is_mobile": DEVICES[n].get("is_mobile", False),
             "has_touch": DEVICES[n].get("has_touch", False)}
            for n in list_devices()
        ],
    })


# ── Wave 11.G11 + G12 — Trace export & codegen recording ─────


@_maybe_register_v2(
    "browser_trace_export",
    "Wave 11.G11. Stop the current Playwright trace, save the .zip, "
    "and immediately restart tracing for the next window. The .zip "
    "can be opened with `playwright show-trace <file>` for full "
    "playback (screenshots, network, console, DOM). Requires "
    "TQ_G11_ENABLED=1 at session start; otherwise returns a clear "
    "disabled error.",
    category="browser",
    parallel_safe=False,
)
def browser_trace_export(session_id: str = "", label: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_trace_export requires a session_id"
    try:
        from tools.browser_tracing import stop_and_save_trace
    except Exception as e:
        return f"ERROR: import failed: {e}"
    # Submit work to the session's worker thread so we use the same
    # page.context that owns the live tracing state.
    sess = get_session(session_id)
    if sess is None:
        return f"ERROR: unknown session_id {session_id!r}"

    def _worker_call(page):
        return stop_and_save_trace(page.context, session_id, label)

    try:
        result = run_in_session(session_id, _worker_call, timeout=30.0)
    except TimeoutError:
        return "ERROR: browser_trace_export timed out"
    except Exception as e:
        return f"ERROR: {e}"
    return json.dumps(result)


@_maybe_register_v2(
    "browser_codegen_export",
    "Wave 11.G12. Emit the recorded action journal for a session as "
    "a runnable Playwright Python / JS / Gherkin script. Format must "
    "be one of: playwright_python, playwright_js, gherkin. Saved "
    "under TQ_G12_CODEGEN_DIR. Returns the saved path + line count. "
    "Deterministic translation; may need minor polish for edge cases.",
    category="browser",
    parallel_safe=True,
)
def browser_codegen_export(session_id: str = "",
                           format: str = "playwright_python",
                           label: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_codegen_export requires a session_id"
    try:
        from tools.browser_journal import codegen_export
    except Exception as e:
        return f"ERROR: import failed: {e}"
    result = codegen_export(session_id, format=format, label=label)
    return json.dumps(result)


@_maybe_register_v2(
    "browser_journal_clear",
    "Wave 11.G12. Drop the action journal for a session — useful "
    "before recording a fresh sequence. Returns whether a journal "
    "was cleared.",
    category="browser",
    parallel_safe=False,
)
def browser_journal_clear(session_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_journal_clear requires a session_id"
    try:
        from tools.browser_journal import clear_journal
    except Exception as e:
        return f"ERROR: import failed: {e}"
    cleared = clear_journal(session_id)
    return json.dumps({"ok": True, "cleared": bool(cleared)})


@_maybe_register_v2(
    "browser_journal_get",
    "Wave 11.G12. Return the current action journal for a session "
    "as JSON (operator visibility into what the agent did).",
    category="browser",
    parallel_safe=True,
)
def browser_journal_get(session_id: str = "") -> str:
    session_id = clean_session_id(session_id)
    if not session_id:
        return "ERROR: browser_journal_get requires a session_id"
    try:
        from tools.browser_journal import get_journal
    except Exception as e:
        return f"ERROR: import failed: {e}"
    records = get_journal(session_id)
    return json.dumps({
        "session_id": session_id,
        "count": len(records),
        "records": [r.to_dict() for r in records],
    })
