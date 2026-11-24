"""Phase 3 image tools: read/encode images, describe them via vision models,
and scrape pages by screenshot+OCR rather than DOM parsing.

Four user-facing tools:
  image_validate(path)                — validate + return metadata (path, mime, bytes)
  read_image_as_base64(path)          — deprecated alias for image_validate
  describe_image(path, prompt)        — routes to a vision-capable fleet endpoint
  screenshot(url)                     — captures a full-page PNG (Camoufox → Chromium fallback)
  scrape_page_visual(url, prompt)     — screenshot + describe composition

`screenshot` delegates to Camoufox (stealth browser) when available, falling
back to plain Chromium via playwright. `describe_image` works today against
any llama.cpp vision model loaded via --mmproj (Step 3.4).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from agent.agent_tools import register_tool
from bridge_common import _windows_runtime_dir
from tools import _shot_reaper
from tools._browser_safe import safe_goto, UnsafeBrowserTarget  # noqa: F401

log = logging.getLogger("bridge.tools.image_tools")

# ── Screenshot temp file reaper ────────────────────────────
# All screenshots land in a dedicated temp dir that's reaped periodically
# (Phase 9.2: by the shared ``_shot_reaper`` daemon rather than a module-
# local one) and wiped on shutdown.
_SCREENSHOT_DIR = Path(tempfile.mkdtemp(prefix="tq_img_shots_"))
# Canvas-ready ComfyUI captures are bridge-owned image artifacts. Keep this
# allowance narrow to the one capture directory rather than broadening the
# general filesystem roots available to remote vision endpoints.
_COMFY_OUTPUT_DIR = (
    Path(__file__).resolve().parents[1] / ".codex_tmp" / "comfyui_outputs"
)
# Phase 8.1: max-age env-backed.  TQ_IMAGE_SCREENSHOT_MAX_AGE — seconds
# before sweep deletes a file.
_SCREENSHOT_MAX_AGE = float(
    os.environ.get("TQ_IMAGE_SCREENSHOT_MAX_AGE", "600"))
# Phase 9.2: deprecated alias maintained so operators and tests that probe
# this attribute still see the effective sweep cadence.
_IMAGE_REAPER_INTERVAL = _shot_reaper.INTERVAL_S

_shot_reaper.register_sweep_dir(_SCREENSHOT_DIR, _SCREENSHOT_MAX_AGE)


_MIME_BY_EXT = {
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif":  "image/gif",
    ".webp": "image/webp",
    ".bmp":  "image/bmp",
}

# Audit M-tools-1 (2026-04-20): magic-byte signatures so a file with
# a .png extension but arbitrary content (or a file without an
# extension) can't be forwarded to a vision endpoint as "safe image
# bytes". Callers (``describe_image``, ``locate_element_in_screenshot``)
# trust ``_read_image``'s return value and wrap the bytes in a base64
# data URL — an attacker who can point the tool at a file with a
# spoofed extension previously got local-file exfiltration for free.
#
# Signatures cover the first N bytes of each format — enough to
# distinguish format from e.g. a text file or PDF. WebP and BMP have
# short magic numbers so we check prefix only.
_MAGIC_SIGNATURES = {
    "image/png":  (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif":  (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),  # RIFF....WEBP — full check below
    "image/bmp":  (b"BM",),
}


def _matches_magic(data: bytes, mime: str) -> bool:
    """True iff ``data`` starts with a byte signature consistent with
    ``mime``. WebP has an extra 'WEBP' marker at offset 8 that the
    prefix check above doesn't cover — verify that here."""
    sigs = _MAGIC_SIGNATURES.get(mime, ())
    if not any(data.startswith(s) for s in sigs):
        return False
    if mime == "image/webp":
        # RIFF....WEBP
        return len(data) >= 12 and data[8:12] == b"WEBP"
    return True

# Phase 8.1: image-size guard env-backed. 20 MiB default catches large
# scan PDFs exported as PNGs. Env: TQ_IMAGE_MAX_BYTES.
_MAX_IMAGE_BYTES = int(
    os.environ.get("TQ_IMAGE_MAX_BYTES", str(20 * 1024 * 1024)))

_DEFAULT_SCRAPE_PROMPT = (
    "You are reading a webpage screenshot. Extract all visible text verbatim, "
    "preserving headings, paragraphs, lists, and table structure. Do not "
    "summarize or paraphrase. If forms are visible, list each field label and "
    "its input type. If images have captions, include them."
)


def _detect_mime(path: str):
    return _MIME_BY_EXT.get(os.path.splitext(path)[1].lower())


def _read_image(path: str):
    """Validate + read an image file. Returns (bytes, mime, size).

    Audit M-tools-1 (2026-04-20) hardening:

    1. **Path containment.** ``realpath`` the argument and require it
       to sit under the shell-exec agent path allowlist. Stops a
       symlink-chain escape where the extension looks fine but the
       target is ``/etc/passwd``. Callers previously got ``isfile()``
       + extension-check only — a local-file exfiltration primitive
       whenever the vision endpoint was remote / logging.
    2. **Magic-byte check.** The extension determines the MIME the
       tool claims; the bytes determine what actually gets forwarded.
       A ``.jpg`` file containing a PDF was previously sent as
       ``image/jpeg`` with arbitrary body — vision models would
       either crash or leak remembered content from the prompt. Now
       the signature must match the declared MIME.

    Known scope limit: screenshots generated by ``browser_tools`` land
    in a tmp dir NOT under ``_ALLOWED_AGENT_PREFIXES``, so this check
    would reject them. ``locate_element_in_screenshot`` already has
    its own containment check at ``browser_tools.py:1392-1401`` and
    calls ``_read_image`` only after confirming the path is under
    ``_SCREENSHOT_DIR``. For the public ``describe_image`` / direct
    ``read_image_as_base64`` tools, the agent allowlist applies;
    the screenshot tmp dir is added to the allowlist via the
    ``allow_screenshot_dir`` opt-in below.
    """
    from tools.builtin import _coerce_agent_path

    source_path = _coerce_agent_path(str(path or ""))
    if not os.path.isfile(source_path):
        raise FileNotFoundError(f"Image not found: {path}")

    # Resolve symlinks + canonicalize BEFORE reading so a validated
    # "real path" is what downstream code sees. Accept a path that
    # resolves under either the agent-file allowlist (for user-
    # supplied images) or the screenshot dir (for browser-captured
    # images the vision tools routinely consume).
    real = os.path.realpath(source_path)
    if not _is_allowed_image_path(real) and not _is_recent_suite_artifact(real):
        raise PermissionError(
            f"Image path {path!r} resolves outside the allowed image "
            f"roots (agent allowlist + screenshot/upload dirs)."
        )

    mime = _detect_mime(real)
    if not mime:
        ext = os.path.splitext(real)[1]
        raise ValueError(f"Unsupported image extension: {ext!r}")
    size = os.path.getsize(real)
    if size > _MAX_IMAGE_BYTES:
        raise ValueError(
            f"Image too large: {size} bytes > {_MAX_IMAGE_BYTES} max"
        )
    with open(real, "rb") as f:
        data = f.read()

    # Magic-byte validation: content must actually be what the
    # extension claims. Zero-byte file → fails; mismatched magic
    # (e.g. a PDF with a .png extension) → fails; too-short file
    # (shorter than the minimum signature) → fails.
    if not _matches_magic(data, mime):
        raise ValueError(
            f"File {path!r} content does not match {mime} magic bytes — "
            f"refusing to forward to vision endpoint."
        )

    return data, mime, size


def _is_recent_suite_artifact(real_path: str) -> bool:
    """Allow one exact path already returned by a guarded suite endpoint.

    This is the cross-app handoff path for MediaBuddy/Omni/Video Maker
    artifacts. It intentionally does not allow a parent directory or an
    arbitrary E-drive path.
    """
    try:
        from tools.builtin import _validate_recent_agent_artifact_path

        return _validate_recent_agent_artifact_path(real_path) is not None
    except Exception:
        return False


def _is_allowed_image_path(real_path: str) -> bool:
    """Return True if ``real_path`` (a ``realpath``-resolved absolute
    path) is under the shell-exec agent-file allowlist, the module's
    screenshot temp dir, or the bridge-owned upload dir for chat images.

    ``_ALLOWED_AGENT_PREFIXES`` covers the general user-image case
    (``/opt/app/…``, ``/opt/models/…``, ``/tmp/…``, ``/home/…``).
    The screenshot and upload dirs are added explicitly because they are
    runtime-owned paths that cannot be pre-enumerated in a static list.
    """
    from tools.builtin import _ALLOWED_AGENT_PREFIXES
    real_path_norm = real_path.replace("\\", "/")
    # Agent file allowlist.
    for prefix in _ALLOWED_AGENT_PREFIXES:
        if real_path_norm.startswith(prefix):
            return True
    # A managed helper may work in an operator-selected repository outside
    # TQ's static roots. The bridge sets this request-local context only after
    # validating the exact workspace; preserve the same containment boundary
    # for image reads instead of broadening the global path allowlist.
    try:
        from agent.agent_context import get_managed_workspace_root

        managed_root_raw = str(get_managed_workspace_root() or "").strip()
        managed_root = (
            os.path.realpath(managed_root_raw).replace("\\", "/")
            if managed_root_raw else ""
        )
        if managed_root and (
            real_path_norm == managed_root
            or real_path_norm.startswith(managed_root.rstrip("/") + "/")
        ):
            return True
    except (ImportError, OSError, RuntimeError, ValueError):
        pass
    # Screenshot dir — the tmp mkdtemp path this module owns. Forward
    # slashes in the comparison so Windows-style backslashes don't
    # silently mismatch the prefix string.
    shot_dir = str(_SCREENSHOT_DIR).replace("\\", "/")
    if real_path_norm.startswith(shot_dir.rstrip("/") + "/"):
        return True
    comfy_output_dir = os.path.realpath(_COMFY_OUTPUT_DIR).replace("\\", "/")
    if real_path_norm.startswith(comfy_output_dir.rstrip("/") + "/"):
        return True
    upload_dir = os.path.realpath(
        _windows_runtime_dir("uploads", "agent-chat")
    ).replace("\\", "/")
    if real_path_norm.startswith(upload_dir.rstrip("/") + "/"):
        return True
    return False


# ── Tool 1: image_validate (canonical) + read_image_as_base64 alias ─

@register_tool(
    "image_validate",
    "Validate a LOCAL image file and return its metadata "
    "(path, mime_type, bytes). Supports PNG, JPEG, GIF, WebP, BMP up to 20MB. "
    "Does NOT return raw base64 data — that would bloat the agent's "
    "context window with hundreds of KB of binary. Pass the returned path "
    "to describe_image or locate_element_in_screenshot; those tools "
    "materialize the data URL internally and send it as a proper "
    "multimodal content part.",
    category="vision",
)
def image_validate(path: str) -> str:
    """Validate an image file + return JSON metadata.

    Tier 9 (T9-1 / M-dead-1): renamed from ``read_image_as_base64``.
    The old name misled callers into expecting a base64 payload —
    returning one crashed the next model call because the agent
    loop re-injects tool outputs as plain text, and a 500–800 KB
    base64 PNG screenshot blew past any reasonable ctx window.
    """
    log.info("IMAGE_VALIDATE path=%s", path[:200])
    try:
        _raw, mime, size = _read_image(path)
    except (FileNotFoundError, ValueError, PermissionError) as e:
        # Audit M-tools-1 (2026-04-20): ``_read_image`` raises
        # ``PermissionError`` when the path resolves outside the
        # agent allowlist + screenshot dir. Fold it into the same
        # "ERROR:" string shape callers already handle.
        log.warning("image_validate failed: %s", e)
        return f"ERROR: {e}"
    return json.dumps({
        "path": path,
        "mime_type": mime,
        "bytes": size,
    })


# Post-audit M-2: first-call-only deprecation warning. A batch caller
# invoking read_image_as_base64 in a loop used to emit a WARNING per
# call, drowning the bridge log. The first warning carries the signal
# (operators can find and migrate); subsequent calls log at DEBUG so
# log grep still finds them if needed.
_read_image_as_base64_warned = False


@register_tool(
    "read_image_as_base64",
    "[DEPRECATED — use image_validate] Alias kept for backward compatibility. "
    "Despite the name, does NOT return a base64 data URL; returns the same "
    "metadata JSON as image_validate. Emits a deprecation warning on first call.",
    category="vision",
)
def read_image_as_base64(path: str) -> str:
    """Deprecated alias for ``image_validate``.

    Tier 9 (T9-1 / M-dead-1): the name was misleading — the tool has
    returned metadata (not a base64 data URL) since the phase-4 rename
    that avoided the context-window blow-up. Profiles and custom
    callers still using the old name get a warning on first call so
    operators can migrate before this alias is removed in a future
    tier. Post-audit M-2: subsequent calls downgrade to DEBUG to avoid
    batch-loop log spam.
    """
    global _read_image_as_base64_warned
    if not _read_image_as_base64_warned:
        _read_image_as_base64_warned = True
        log.warning(
            "TOOL read_image_as_base64 is deprecated — use image_validate instead. "
            "The old name is kept as an alias only; it will be removed in a "
            "future release. Further invocations logged at DEBUG. path=%s",
            path[:200],
        )
    else:
        log.debug(
            "TOOL read_image_as_base64 (deprecated alias) path=%s",
            path[:200],
        )
    return image_validate(path)


# ── Tool 2: describe_image ──────────────────────────────────────

@register_tool(
    "describe_image",
    "Describe or extract text from a LOCAL image file using a vision-capable "
    "model. Routes to a fleet endpoint that advertises the 'vision' capability "
    "(e.g. a llama.cpp server started with --mmproj). The prompt is the "
    "instruction — 'extract all text verbatim', 'what objects appear?', "
    "'describe the chart', etc. Returns the model's response as plain text.",
    category="vision",
)
def describe_image(path: str, prompt: str = "Describe this image in detail.") -> str:
    log.info("DESCRIBE_IMAGE path=%s prompt_len=%d", path[:200], len(prompt))
    try:
        raw, mime, _size = _read_image(path)
    except (FileNotFoundError, ValueError, PermissionError) as e:
        # Audit M-tools-1 (2026-04-20): PermissionError added — see
        # note on read_image_as_base64 above.
        return f"ERROR: {e}"
    b64 = base64.b64encode(raw).decode("ascii")
    data_url = f"data:{mime};base64,{b64}"
    try:
        from agent.agent_router import ModelRouter, fleet
        router = ModelRouter(fleet)
        client = router.route(
            f"vision image analysis: {prompt[:100]}",
            required_capabilities=["vision"],
        )
    except Exception as e:
        log.error("describe_image routing failed: %s", e)
        return f"ERROR: vision routing failed: {e}"
    # Fold the system instruction into the user text instead of a separate
    # system message. vLLM 0.19.0 with some vision models (e.g. dots.ocr-1.5)
    # fails with "can only concatenate str (not 'list') to str" when a system
    # message (string content) is mixed with a multimodal user message (list
    # content). Inlining avoids this without changing behavior.
    # Append /no_think hint for Qwen3-family reasoning models.
    user_text = (
        "You are a vision assistant. Answer directly and concisely.\n\n"
        + prompt + "\n\n/no_think"
    )
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        },
    ]
    # max_tokens=4096: reasoning models can use a lot of budget on hidden
    # thinking. Smaller budgets often leave content empty.
    try:
        resp = client.chat(messages, temperature=0.3, max_tokens=4096)
    except Exception as e:
        log.error("describe_image chat failed: %s", e)
        return f"ERROR: vision model call failed: {e}"
    text = ((resp or {}).get("content") or "").strip()
    # Fallback: when the model dumps everything into reasoning_content
    # (Qwen3 reasoning mode, o1, Claude extended thinking), `content` is
    # empty. Use reasoning_content as the answer in that case.
    if not text:
        rc = ((resp or {}).get("reasoning_content") or "").strip()
        if rc:
            log.info("describe_image: content empty, using reasoning_content (%d chars)", len(rc))
            text = rc
    # Inline <think>...</think> wrapping (older format)
    if "<think>" in text and "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    return text if text else "(no content)"


# ── Tool 3: screenshot (soft-dep on playwright) ────────────────

def _screenshot_fn(url: str) -> str:
    """Capture a full-page screenshot. Prefers Camoufox (stealth) when
    available, falls back to plain Chromium via playwright. Returns JSON
    {path, url} on success or an ERROR string.

    All screenshots land in _SCREENSHOT_DIR so the reaper can clean them."""
    import uuid
    out_path = str(_SCREENSHOT_DIR /
                   f"shot_{int(time.time()*1000)}_{uuid.uuid4().hex[:8]}.png")

    # Try Camoufox first (stealth — handles bot detection)
    try:
        from agent.browser_launcher import camoufox_browser
        with camoufox_browser(persist_profile_for=None) as browser:
            page = browser.new_page()
            safe_goto(page, url, wait_until="networkidle", timeout=30000)
            page.screenshot(path=out_path, full_page=True)
            return json.dumps({"path": out_path, "url": url})
    except ImportError:
        pass  # Camoufox not installed — fall through to Chromium
    except Exception as e:
        log.debug("Camoufox screenshot failed, trying Chromium: %s", e)

    # Fallback: plain Chromium via playwright
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return (
            "ERROR: screenshot requires 'camoufox' or 'playwright'. "
            "Install during Phase 3B preflight, or pass a local image "
            "path directly to describe_image."
        )
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(
                    viewport={"width": 1280, "height": 900},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0 Safari/537.36"
                    ),
                )
                page = context.new_page()
                safe_goto(page, url, wait_until="networkidle", timeout=30000)
                page.screenshot(path=out_path, full_page=True)
            finally:
                browser.close()
    except Exception as e:
        log.error("screenshot failed url=%s: %s", url[:100], e)
        try:
            os.unlink(out_path)
        except OSError:
            pass
        return f"ERROR: screenshot failed: {e}"
    return json.dumps({"path": out_path, "url": url})


@register_tool(
    "screenshot",
    "Capture a full-page screenshot of a URL and save it to a temp PNG. "
    "Returns JSON with the file path. Requires the 'playwright' package "
    "(installed during Phase 3B preflight). Use this tool's output as input "
    "to describe_image, or call scrape_page_visual to do both in one step.",
    category="vision",
)
def screenshot(url: str) -> str:
    log.info("SCREENSHOT url=%s", url[:200])
    return _screenshot_fn(url)


# ── Tool 4: scrape_page_visual ─────────────────────────────────

@register_tool(
    "scrape_page_visual",
    "Screenshot a URL and OCR it with a vision model in a single call. "
    "This is the 'screenshot-based scraping' pipeline — avoids DOM parsing "
    "entirely. Good for JS-heavy SPAs, anti-scraping sites, and pages where "
    "the visual layout matters more than the HTML. Returns the extracted text.",
    category="vision",
)
def scrape_page_visual(url: str, prompt: str = _DEFAULT_SCRAPE_PROMPT) -> str:
    log.info("SCRAPE_PAGE_VISUAL url=%s", url[:200])
    shot = _screenshot_fn(url)
    if shot.startswith("ERROR"):
        return shot
    try:
        data = json.loads(shot)
    except json.JSONDecodeError:
        return f"ERROR: screenshot returned non-JSON: {shot[:200]}"
    path = data.get("path")
    if not path:
        return f"ERROR: screenshot returned no path: {shot[:200]}"
    try:
        return describe_image(path, prompt=prompt)
    finally:
        try:
            if os.path.exists(path):
                os.unlink(path)
        except OSError:
            pass
