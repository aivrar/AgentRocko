"""Unified storage ownership, quota, cleanup, and reservation policy.

The editor has several independently useful caches and persistent surfaces.
This module gives them one accounting contract without treating user projects
or active/versioned assets as disposable cache:

* every surface has an owner, quota parent, reference rule, and cleanup rule;
* reservations are persisted before a render/generation starts and are shared
  across processes;
* cleanup is planned first, then identity checked under an exclusive guard;
* active paths, project references, current exports, and active asset versions
  are never selected by automatic cleanup;
* crash cleanup only touches old, app-owned names inside declared safe roots.

The policy is about local data integrity and bounded resource use. It is not a
hostile-input security boundary.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from bridge_core import (
    CACHE_DIR,
    DATA_DIR,
    EXPORTS_DIR,
    LOG_DIR,
    MODELS_DIR,
    PROJECTS_DIR,
    SCRIPT_DIR,
    list_refs,
    log,
    translate_legacy_data_path,
)
from bridge_reliability import atomic_write_json, env_float, env_int


SCHEMA = "vme.storage.v1"
PLAN_SCHEMA = "vme.storage-cleanup-plan.v1"
RESERVATION_SCHEMA = "vme.storage-reservation.v1"
WEBVIEW_MAINTENANCE_SCHEMA = "vme.webview-maintenance.v1"

SETTINGS_DIR = DATA_DIR / "settings"
STATE_DIR = DATA_DIR / "state"
EXTENSIONS_DIR = DATA_DIR / "extensions"
DOWNLOADS_DIR = DATA_DIR / "downloads"
RUNTIME_DIR = DATA_DIR / "runtime"
APP_DIR = DATA_DIR / "app"
BIN_DIR = DATA_DIR / "bin"
LICENSES_DIR = DATA_DIR / "licenses"
WEBVIEW_PROFILE_DIR = STATE_DIR / "webview2"
RESERVATIONS_DIR = STATE_DIR / "storage" / "reservations"
WEBVIEW_MAINTENANCE_PATH = STATE_DIR / "webview-maintenance.json"

for _directory in (SETTINGS_DIR, STATE_DIR, EXTENSIONS_DIR, DOWNLOADS_DIR, RESERVATIONS_DIR):
    _directory.mkdir(parents=True, exist_ok=True)


def _mb(name: str, default: int, minimum: int, maximum: int) -> int:
    return env_int(name, default, minimum, maximum) * 1024 * 1024


GLOBAL_QUOTA_BYTES = _mb("VME_STORAGE_GLOBAL_QUOTA_MB", 102_400, 1_024, 2_000_000)
MIN_FREE_BYTES = _mb("VME_STORAGE_MIN_FREE_MB", 1_024, 64, 1_048_576)
SCAN_MAX_FILES = env_int("VME_STORAGE_SCAN_MAX_FILES", 250_000, 1_000, 2_000_000)
PLAN_MAX_CANDIDATES = env_int("VME_STORAGE_PLAN_MAX_ITEMS", 20_000, 100, 100_000)
RESERVATION_MAX_MARKERS = env_int(
    "VME_STORAGE_RESERVATION_MAX_MARKERS", 4_096, 64, 100_000
)
PLAN_TTL_SECONDS = env_float("VME_STORAGE_PLAN_TTL_SECONDS", 300.0, 30.0, 3_600.0)
ORPHAN_MIN_AGE_SECONDS = env_float(
    "VME_STORAGE_ORPHAN_MIN_AGE_SECONDS", 3_600.0, 60.0, 30 * 24 * 3_600.0
)
CACHE_RETENTION_SECONDS = env_float(
    "VME_STORAGE_CACHE_RETENTION_DAYS", 30.0, 1.0, 365.0
) * 24.0 * 3_600.0
LOG_RETENTION_SECONDS = env_float(
    "VME_LOG_RETENTION_DAYS", 30.0, 1.0, 365.0
) * 24.0 * 3_600.0
PROJECT_TRASH_GLOBAL_BYTES = _mb(
    "VME_MEDIA_TRASH_GLOBAL_MB", 1_024, 64, 131_072
)

CATEGORY_QUOTAS = {
    "cache": _mb("VME_STORAGE_CACHE_QUOTA_MB", 10_240, 256, 1_000_000),
    "exports": _mb("VME_STORAGE_EXPORTS_QUOTA_MB", 51_200, 256, 2_000_000),
    "models": _mb("VME_STORAGE_MODELS_QUOTA_MB", 20_480, 256, 1_000_000),
    "projects": _mb("VME_STORAGE_PROJECTS_QUOTA_MB", 102_400, 256, 2_000_000),
    "logs": _mb("VME_STORAGE_LOGS_QUOTA_MB", 128, 8, 16_384),
    "settings": _mb("VME_STORAGE_SETTINGS_QUOTA_MB", 512, 16, 16_384),
    "state": _mb("VME_STORAGE_STATE_QUOTA_MB", 5_120, 64, 131_072),
    "extensions": _mb("VME_STORAGE_EXTENSIONS_QUOTA_MB", 20_480, 256, 1_000_000),
    "downloads": _mb("VME_STORAGE_DOWNLOADS_QUOTA_MB", 10_240, 64, 1_000_000),
    "legacy": _mb("VME_STORAGE_LEGACY_QUOTA_MB", 20_480, 64, 1_000_000),
}

CATEGORY_ROOTS = {
    "cache": CACHE_DIR,
    "exports": EXPORTS_DIR,
    "models": MODELS_DIR,
    "projects": PROJECTS_DIR,
    "logs": LOG_DIR,
    "settings": SETTINGS_DIR,
    "state": STATE_DIR,
    "extensions": EXTENSIONS_DIR,
    "downloads": DOWNLOADS_DIR,
    "legacy": DATA_DIR / "legacy",
}

_SAFE_WEBVIEW_CACHE_RELATIVE = (
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/Service Worker/CacheStorage",
    "Crashpad",
    "GrShaderCache",
    "ShaderCache",
)

_CLEANUP_KINDS = {
    "reproducible-cache",
    "generated-audio",
    "generated-ai",
    "tts",
    "render-orphans",
    "incomplete-installs",
    "project-trash",
    "logs",
    "exports",
    "webview-cache",
}
DEFAULT_SAFE_CLEANUP = {
    "reproducible-cache",
    "generated-audio",
    "generated-ai",
    "tts",
    "render-orphans",
    "incomplete-installs",
    "project-trash",
    "logs",
}


class StorageError(RuntimeError):
    pass


class StorageQuotaError(StorageError):
    pass


@dataclass(frozen=True)
class Surface:
    id: str
    title: str
    owner: str
    roots: tuple[Path, ...]
    category: str
    cleanup_policy: str
    reference_policy: str
    mutable: bool = True
    accounted_under: str = ""
    notes: str = ""


SURFACES = (
    Surface(
        "cache-reproducible", "Reproducible previews and analysis", "media tools",
        (CACHE_DIR / "thumbnails", CACHE_DIR / "waveforms", CACHE_DIR / "probes", CACHE_DIR / "beats"),
        "cache", "LRU/age; safe user cleanup", "rebuildable; live-path protected",
    ),
    Surface(
        "render-temporary", "Render text/filter/positioned work", "renderer", (CACHE_DIR,),
        "cache", "normal-path deletion; old owner-prefix crash sweep", "active render lease",
        accounted_under="cache",
        notes=(
            "render_text_*, render_filter_*, render_positioned_*; these are the "
            "owned render crash-file prefixes"
        ),
    ),
    Surface(
        "render-retry", "Render history and retry snapshots", "renderer",
        (CACHE_DIR / "render_retry", CACHE_DIR / "render_jobs.json"),
        "cache", "terminal history count/TTL cleanup", "retained render retry graph",
        accounted_under="cache",
        notes="Retry snapshots are removed with their bounded terminal job history.",
    ),
    Surface(
        "ai-rife-work", "AI upscale and RIFE work", "AI renderer", (CACHE_DIR / "ai_quality",),
        "cache", "normal-path deletion; old crash sweep", "active render lease",
        accounted_under="cache",
    ),
    Surface(
        "generated-audio", "Procedural generated audio", "audiogen", (CACHE_DIR / "generated",),
        "cache", "unreferenced LRU/age", "saved-project and live media references",
        accounted_under="cache",
    ),
    Surface(
        "generated-ai", "Generated AI images and videos", "AI media providers",
        (CACHE_DIR / "generated" / "ai",), "cache",
        "unreferenced LRU/age", "saved-project and live media references",
        accounted_under="cache",
        notes="Fallback storage for generated assets when no named project asset directory is available.",
    ),
    Surface(
        "tts-audio", "Generated TTS provider audio", "TTS providers", (CACHE_DIR / "generated" / "tts",),
        "cache", "TTS quota/count/age cleanup", "project/checkpoint/result/active-job graph",
        accounted_under="generated-audio",
    ),
    Surface(
        "tts-batches", "Persistent TTS batch checkpoints", "TTS workflow",
        (CACHE_DIR / "generated" / "tts-batches",), "cache",
        "terminal count/age/quota cleanup", "active/retry/result graph",
        accounted_under="generated-audio",
    ),
    Surface(
        "exports", "Rendered exports", "renderer", (EXPORTS_DIR,), "exports",
        "explicit confirmed cleanup only", "project/live-reference protected",
    ),
    Surface(
        "models", "Versioned quality models", "model acquisition", (MODELS_DIR,), "models",
        "validated bounded-version retention", "active pointer and project requirement",
    ),
    Surface(
        "extensions", "Optional Python/Codex/audio extensions", "optional acquisition",
        (EXTENSIONS_DIR,), "extensions", "validated bounded-version retention",
        "active/previous pointers and acquisition locks",
    ),
    Surface(
        "downloads", "Owned manual/download staging", "optional acquisition", (DOWNLOADS_DIR,),
        "downloads", "old incomplete owner artifacts only", "acquisition lock",
    ),
    Surface(
        "projects-media", "Projects and owned media", "project persistence", (PROJECTS_DIR,),
        "projects", "never automatic; project operations only", "always protected",
        notes=(
            "Includes bounded project.json.bak* recovery copies, drafts, media identity "
            "indexes, and atomic-write crash recovery files."
        ),
    ),
    Surface(
        "project-trash", "Recoverable project media trash", "project persistence", (PROJECTS_DIR,),
        "projects", "oldest-first per-project and global cap; explicit empty", "never a live source",
        accounted_under="projects",
    ),
    Surface(
        "settings", "User settings", "settings providers", (SETTINGS_DIR,), "settings",
        "backup-count/version policy only", "always protected",
        notes="Atomic-write *.bak* recovery copies are bounded by their owning settings writer.",
    ),
    Surface(
        "state", "Jobs, discovery, reservations, and window state", "bridge lifecycle", (STATE_DIR,),
        "state", "schema-specific retention", "active job/process identity",
        notes="Includes bounded state backups, recovery journals, and crash-recovery markers.",
    ),
    Surface(
        "webview-profile", "WebView2 browser profile", "Windows host", (WEBVIEW_PROFILE_DIR,),
        "state", "safe caches or explicit next-start full reset", "preferences/local storage preserved",
        accounted_under="state",
        notes="Crashpad is an explicitly owned WebView crash-diagnostics cache.",
    ),
    Surface(
        "logs", "Bridge/watchdog/stdio/bootstrap/job logs", "runtime diagnostics", (LOG_DIR,),
        "logs", "size/count rotation plus age/global retention", "current open logs protected",
        notes="Includes runtime crash/fault diagnostics; only closed rotated logs are age-cleaned.",
    ),
    Surface(
        "application-runtime", "Immutable app, runtime, binaries, and licenses", "Windows package",
        (APP_DIR, RUNTIME_DIR, BIN_DIR, LICENSES_DIR), "application",
        "release/update owns replacement", "always protected", mutable=False,
    ),
    Surface(
        "legacy-migrated-data", "Verified migrated legacy data", "migration",
        (DATA_DIR / "legacy",), "legacy",
        "preserve until explicit user disposition", "project references protected",
        mutable=False, notes="Includes legacy Codex-generated media used by older projects.",
    ),
    Surface(
        "legacy-source-data", "Preserved pre-split development data", "migration",
        tuple(SCRIPT_DIR / name for name in (
            "cache", "exports", "models", "projects", "logs", "settings", "state", "runtime", "codex"
        )),
        "legacy", "preserve until explicit verified migration disposition",
        "never deleted by storage API", mutable=False,
        notes="New development writes use the external data root.",
    ),
)


_CLEANUP_LOCK = threading.RLock()
_ACTIVE: dict[str, dict[str, Any]] = {}
_PLANS: dict[str, dict[str, Any]] = {}
_PLAN_LOCK = threading.RLock()
_USAGE_CACHE_LOCK = threading.RLock()
_USAGE_CACHE: dict[str, Any] = {"categories": {}, "global": None}


def _path_key(path: str | Path) -> str:
    try:
        value = str(Path(path).resolve())
    except (OSError, RuntimeError):
        value = str(path)
    return os.path.normcase(value).replace("\\", "/")


def _is_linklike(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def _inside(path: Path, root: Path) -> Path:
    # Prove lexical containment first, then reject any link/junction below the
    # declared root before resolving. Otherwise an internal link could resolve
    # to another in-root directory and turn deletion of the link into deletion
    # of its target. The declared root itself may intentionally be a mounted or
    # redirected data location and is therefore the trust anchor.
    lexical = Path(os.path.abspath(os.fspath(path)))
    lexical_base = Path(os.path.abspath(os.fspath(root)))
    try:
        lexical.relative_to(lexical_base)
    except ValueError as exc:
        raise StorageError(f"storage path escapes its declared root: {lexical}") from exc
    cursor = lexical
    while cursor != lexical_base:
        if _is_linklike(cursor):
            raise StorageError(f"storage path traverses a link or junction: {cursor}")
        if cursor == cursor.parent:
            raise StorageError(f"storage path has no declared-root ancestor: {lexical}")
        cursor = cursor.parent
    candidate = lexical.resolve()
    base = lexical_base.resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise StorageError(f"storage path escapes its declared root: {candidate}") from exc
    return candidate


class _WalkState:
    def __init__(self) -> None:
        self.visited = 0
        self.truncated = False
        self.errors: list[str] = []


def _bounded_walk(
    root: Path,
    state: _WalkState,
    *,
    max_entries: int = SCAN_MAX_FILES,
    recursive: bool = True,
) -> Iterator[tuple[Path, bool]]:
    """Yield bounded, non-link-following descendants as ``(path, is_dir)``."""

    if not root.is_dir():
        return
    stack = [root]
    while stack:
        if state.visited >= max_entries:
            state.truncated = True
            return
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if state.visited >= max_entries:
                        state.truncated = True
                        return
                    state.visited += 1
                    try:
                        is_junction = getattr(entry, "is_junction", None)
                        if entry.is_symlink() or bool(
                            callable(is_junction) and is_junction()
                        ):
                            continue
                        path = Path(entry.path)
                        # Python versions without DirEntry.is_junction still
                        # get an explicit Path-level reparse check.
                        if _is_linklike(path):
                            continue
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if is_dir and recursive:
                            stack.append(path)
                        yield path, is_dir
                    except OSError as exc:
                        if len(state.errors) < 20:
                            state.errors.append(f"{entry.path}: {exc}")
        except OSError as exc:
            if len(state.errors) < 20:
                state.errors.append(f"{directory}: {exc}")


WalkState = _WalkState
bounded_walk = _bounded_walk


def _tree_usage(root: Path, *, max_files: int = SCAN_MAX_FILES) -> dict[str, Any]:
    """Bounded, non-symlink-following tree accounting."""

    try:
        resolved = root.resolve()
    except OSError:
        resolved = root
    if not resolved.exists():
        return {
            "root": str(resolved), "bytes": 0, "files": 0, "directories": 0,
            "entries": 0,
            "newest_mtime_ns": 0, "oldest_mtime_ns": 0, "truncated": False,
            "errors": [],
        }
    files = 0
    directories = 0
    total = 0
    newest = 0
    oldest = 0
    state = _WalkState()
    for entry_path, is_dir in _bounded_walk(
        resolved, state, max_entries=max_files
    ):
        if is_dir:
            directories += 1
            continue
        try:
            if not entry_path.is_file():
                continue
            stat = entry_path.stat()
            files += 1
            total += int(stat.st_size)
            stamp = int(stat.st_mtime_ns)
            newest = max(newest, stamp)
            oldest = stamp if oldest == 0 else min(oldest, stamp)
        except OSError as exc:
            if len(state.errors) < 20:
                state.errors.append(f"{entry_path}: {exc}")
    return {
        "root": str(resolved),
        "bytes": total,
        "files": files,
        "directories": directories,
        "entries": state.visited,
        "newest_mtime_ns": newest,
        "oldest_mtime_ns": oldest,
        "truncated": state.truncated,
        "errors": state.errors,
    }


def _merge_usage(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    values = list(rows)
    return {
        "bytes": sum(int(row.get("bytes") or 0) for row in values),
        "files": sum(int(row.get("files") or 0) for row in values),
        "directories": sum(int(row.get("directories") or 0) for row in values),
        "entries": sum(
            int(row.get("entries") or (int(row.get("files") or 0) + int(row.get("directories") or 0)))
            for row in values
        ),
        "newest_mtime_ns": max((int(row.get("newest_mtime_ns") or 0) for row in values), default=0),
        "oldest_mtime_ns": min(
            (int(row.get("oldest_mtime_ns") or 0) for row in values if row.get("oldest_mtime_ns")),
            default=0,
        ),
        "truncated": any(bool(row.get("truncated")) for row in values),
        "errors": [error for row in values for error in (row.get("errors") or [])][:40],
    }


def _category_usage(category: str, *, fresh: bool = False) -> dict[str, Any]:
    if category not in CATEGORY_ROOTS:
        raise StorageError(f"unknown storage category: {category}")
    now = time.monotonic()
    with _USAGE_CACHE_LOCK:
        cached = (_USAGE_CACHE.get("categories") or {}).get(category)
        if (
            not fresh
            and isinstance(cached, dict)
            and now - float(cached.get("at") or 0) < 2.0
        ):
            return dict(cached.get("value") or {})
    usage = _tree_usage(CATEGORY_ROOTS[category])
    with _USAGE_CACHE_LOCK:
        _USAGE_CACHE.setdefault("categories", {})[category] = {
            "at": now,
            "value": dict(usage),
        }
    return usage


def _global_usage(*, fresh: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get("global")
        if (
            not fresh
            and isinstance(cached, dict)
            and now - float(cached.get("at") or 0) < 2.0
        ):
            return dict(cached.get("value") or {})
    # Environment overrides may place a category outside DATA_DIR or make one
    # declared root contain another. Scan only the minimal non-overlapping
    # roots so global accounting never double-counts a nested tree.
    candidates: dict[str, Path] = {}
    for root in (DATA_DIR, *CATEGORY_ROOTS.values()):
        candidates.setdefault(_path_key(root).rstrip("/"), root)
    roots: list[Path] = []
    root_keys: list[str] = []
    for key, root in sorted(candidates.items(), key=lambda row: (len(row[0]), row[0])):
        if any(key == parent or key.startswith(parent + "/") for parent in root_keys):
            continue
        roots.append(root)
        root_keys.append(key)
    usage = _merge_usage(_tree_usage(root) for root in roots)
    usage["roots"] = [str(root.resolve()) for root in roots]
    with _USAGE_CACHE_LOCK:
        _USAGE_CACHE["global"] = {"at": now, "value": dict(usage)}
    return usage


def invalidate_usage_cache() -> None:
    with _USAGE_CACHE_LOCK:
        _USAGE_CACHE.clear()
        _USAGE_CACHE.update({"categories": {}, "global": None})


def category_for_path(path: str | Path) -> str | None:
    """Return the most-specific quota category containing ``path``."""

    key = _path_key(path).rstrip("/")
    matches: list[tuple[int, str]] = []
    for category, root in CATEGORY_ROOTS.items():
        root_key = _path_key(root).rstrip("/")
        if key == root_key or key.startswith(root_key + "/"):
            matches.append((len(root_key), category))
    return max(matches, default=(0, ""))[1] or None


def _process_started() -> float:
    try:
        import psutil

        return float(psutil.Process(os.getpid()).create_time())
    except Exception:
        return 0.0


_THIS_PROCESS_STARTED = _process_started()


def _pid_matches(pid: Any, started: Any) -> bool:
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    try:
        import psutil

        process = psutil.Process(number)
        expected = float(started or 0)
        return process.is_running() and (not expected or abs(process.create_time() - expected) < 0.01)
    except ImportError:
        try:
            os.kill(number, 0)
            return True
        except OSError:
            return False
    except Exception:
        return False


def _read_marker(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > 64 * 1024:
            return {}
        with path.open("r", encoding="utf-8") as handle:
            encoded = handle.read(64 * 1024 + 1)
        if len(encoded) > 64 * 1024:
            return {}
        value = json.loads(encoded)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _reservation_rows(*, reap: bool = True) -> list[dict[str, Any]]:
    now = time.time()
    rows: list[dict[str, Any]] = []
    RESERVATIONS_DIR.mkdir(parents=True, exist_ok=True)
    walk = _WalkState()
    markers = [
        path
        for path, is_dir in _bounded_walk(
            RESERVATIONS_DIR,
            walk,
            max_entries=RESERVATION_MAX_MARKERS,
            recursive=False,
        )
        if not is_dir and path.suffix.casefold() == ".json"
    ]
    if walk.truncated:
        raise StorageError(
            "storage reservation marker scan reached its safety bound; "
            "inspect the reservation state directory before retrying"
        )
    if walk.errors:
        raise StorageError(
            "storage reservation marker scan is incomplete: " + walk.errors[0]
        )
    for marker in markers:
        value = _read_marker(marker)
        try:
            category = str(value.get("category") or "")
            target_text = str(value.get("target") or "").strip()
            byte_count = int(value.get("bytes") or 0)
            valid_target = bool(target_text) and category in CATEGORY_ROOTS
            if valid_target:
                _inside(Path(target_text), CATEGORY_ROOTS[category])
            live = (
                value.get("schema") == RESERVATION_SCHEMA
                and valid_target
                and byte_count >= 0
                and float(value.get("expires_at") or 0) > now
                and _pid_matches(value.get("pid"), value.get("process_started"))
            )
        except (OSError, TypeError, ValueError, StorageError):
            live = False
        if not live:
            if reap:
                with contextlib.suppress(OSError):
                    marker.unlink(missing_ok=True)
            continue
        value = dict(value)
        value["marker"] = str(marker)
        rows.append(value)
    return rows


def reservation_status() -> dict[str, Any]:
    rows = _reservation_rows()
    by_category: dict[str, int] = {}
    for row in rows:
        category = str(row.get("category") or "unknown")
        by_category[category] = by_category.get(category, 0) + int(row.get("bytes") or 0)
    return {
        "schema": RESERVATION_SCHEMA,
        "root": str(RESERVATIONS_DIR),
        "active": len(rows),
        "reserved_bytes": sum(int(row.get("bytes") or 0) for row in rows),
        "by_category": by_category,
        "reservations": [
            {
                "id": row.get("id"),
                "category": row.get("category"),
                "owner": row.get("owner"),
                "bytes": row.get("bytes"),
                "created_at": row.get("created_at"),
                "expires_at": row.get("expires_at"),
            }
            for row in rows[:128]
        ],
    }


class StorageReservation:
    def __init__(self, category: str, target: Path, size: int, owner: str) -> None:
        self.category = str(category)
        self.target = Path(target)
        self.size = max(0, int(size))
        self.owner = str(owner or "storage")[:160]
        self.id = uuid.uuid4().hex
        self.marker = RESERVATIONS_DIR / f"{self.id}.json"
        self._entered = False

    def acquire(self) -> "StorageReservation":
        if self._entered:
            return self
        _acquire_reservations((self,))
        return self

    def release(self) -> None:
        if not self._entered:
            return
        with contextlib.suppress(OSError):
            self.marker.unlink(missing_ok=True)
        self._entered = False
        invalidate_usage_cache()

    def __enter__(self) -> "StorageReservation":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.release()


class StorageReservationGroup:
    """Atomically acquire several category reservations with one usage scan.

    A render writes both temporary/cache data and a persistent export. Treating
    those as one transaction avoids scanning the entire application data tree
    once per category, while each allocation still has its own durable marker
    so existing crash recovery and cleanup coordination remain compatible.
    """

    def __init__(self, reservations: Iterable[StorageReservation]) -> None:
        self.reservations = tuple(reservations)
        if not self.reservations:
            raise ValueError("a storage reservation group cannot be empty")
        self._entered = False

    @property
    def size(self) -> int:
        return sum(reservation.size for reservation in self.reservations)

    def acquire(self) -> "StorageReservationGroup":
        if self._entered:
            return self
        _acquire_reservations(self.reservations)
        self._entered = True
        return self

    def release(self) -> None:
        if not self._entered:
            return
        changed = False
        for reservation in self.reservations:
            if not reservation._entered:
                continue
            with contextlib.suppress(OSError):
                reservation.marker.unlink(missing_ok=True)
            reservation._entered = False
            changed = True
        self._entered = False
        if changed:
            invalidate_usage_cache()

    def __enter__(self) -> "StorageReservationGroup":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.release()


def _validate_reservation(reservation: StorageReservation) -> None:
    if reservation.category not in CATEGORY_ROOTS:
        raise StorageError(f"unknown reservation category: {reservation.category}")
    try:
        _inside(reservation.target, CATEGORY_ROOTS[reservation.category])
    except StorageError as exc:
        raise StorageError(
            f"reservation target is outside the {reservation.category} storage root: "
            f"{reservation.target}"
        ) from exc


def _existing_parent(path: Path) -> Path:
    existing = path if path.is_dir() else path.parent
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    return existing


def _acquire_reservations(reservations: Iterable[StorageReservation]) -> None:
    items = tuple(reservations)
    if not items:
        raise ValueError("at least one storage reservation is required")
    if all(item._entered for item in items):
        return
    if any(item._entered for item in items):
        raise StorageError("cannot atomically acquire a partially entered reservation group")
    for item in items:
        _validate_reservation(item)
    actionable = tuple(item for item in items if item.size > 0)
    if not actionable:
        for item in items:
            item._entered = True
        return

    import bridge_acquisition

    lock_version = hashlib.sha256(_path_key(DATA_DIR).encode("utf-8")).hexdigest()[:24]
    with bridge_acquisition.asset_lock(
        "storage-quota", lock_version, timeout_seconds=30.0
    ):
        rows = _reservation_rows()
        requested_by_category: dict[str, int] = {}
        for item in actionable:
            requested_by_category[item.category] = (
                requested_by_category.get(item.category, 0) + item.size
            )

        global_usage = _global_usage(fresh=True)
        category_usage = {
            category: _category_usage(category, fresh=True)
            for category in requested_by_category
        }
        if (
            global_usage.get("truncated")
            or global_usage.get("errors")
            or any(
                usage.get("truncated") or usage.get("errors")
                for usage in category_usage.values()
            )
        ):
            raise StorageQuotaError(
                "storage accounting was incomplete; review Storage details and cleanup before retrying"
            )

        for category, requested in requested_by_category.items():
            already_reserved = sum(
                int(row.get("bytes") or 0)
                for row in rows
                if str(row.get("category") or "") == category
            )
            need = (
                int(category_usage[category].get("bytes") or 0)
                + already_reserved
                + requested
            )
            limit = int(CATEGORY_QUOTAS[category])
            if need > limit:
                raise StorageQuotaError(
                    f"{category} needs {need} bytes including reservations; "
                    f"category quota is {limit} bytes"
                )

        requested_total = sum(item.size for item in actionable)
        global_reserved = sum(int(row.get("bytes") or 0) for row in rows)
        global_need = int(global_usage.get("bytes") or 0) + global_reserved + requested_total
        if global_need > GLOBAL_QUOTA_BYTES:
            raise StorageQuotaError(
                f"application data needs {global_need} bytes including reservations; "
                f"global quota is {GLOBAL_QUOTA_BYTES} bytes"
            )

        requested_by_volume: dict[str, int] = {}
        volume_paths: dict[str, Path] = {}
        for item in actionable:
            existing = _existing_parent(item.target)
            anchor = _path_key(existing.anchor or existing)
            requested_by_volume[anchor] = requested_by_volume.get(anchor, 0) + item.size
            volume_paths.setdefault(anchor, existing)
        reserved_by_volume: dict[str, int] = {}
        for row in rows:
            anchor = _path_key(Path(str(row.get("target") or DATA_DIR)).anchor)
            reserved_by_volume[anchor] = (
                reserved_by_volume.get(anchor, 0) + int(row.get("bytes") or 0)
            )
        for anchor, requested in requested_by_volume.items():
            free = int(shutil.disk_usage(volume_paths[anchor]).free)
            if free - reserved_by_volume.get(anchor, 0) - requested < MIN_FREE_BYTES:
                owners = ", ".join(sorted({item.owner for item in actionable}))
                raise StorageQuotaError(
                    f"not enough free space for {owners}: need {requested} bytes plus "
                    f"the {MIN_FREE_BYTES}-byte recovery reserve"
                )

        now = time.time()
        written: list[Path] = []
        try:
            for item in actionable:
                atomic_write_json(
                    item.marker,
                    {
                        "schema": RESERVATION_SCHEMA,
                        "id": item.id,
                        "category": item.category,
                        "owner": item.owner,
                        "target": str(item.target.resolve()),
                        "bytes": item.size,
                        "pid": os.getpid(),
                        "process_started": _THIS_PROCESS_STARTED,
                        "created_at": now,
                        "expires_at": now + 24 * 3_600,
                    },
                    backup_count=0,
                    max_bytes=64 * 1024,
                )
                written.append(item.marker)
        except Exception:
            for marker in written:
                with contextlib.suppress(OSError):
                    marker.unlink(missing_ok=True)
            raise
    for item in items:
        item._entered = True


def reserve_storage(category: str, target: str | Path, size: int, *, owner: str) -> StorageReservation:
    return StorageReservation(category, Path(target), size, owner)


def reserve_storage_many(
    allocations: Iterable[tuple[str, str | Path, int]], *, owner: str
) -> StorageReservationGroup:
    reservations = (
        StorageReservation(category, Path(target), size, f"{owner}:{category}")
        for category, target, size in allocations
    )
    return StorageReservationGroup(reservations)


@contextmanager
def active_path_lease(owner: str, paths: Iterable[str | Path]) -> Iterator[str]:
    token = uuid.uuid4().hex
    resolved: list[str] = []
    for raw in paths:
        try:
            resolved.append(_path_key(Path(raw)))
        except (OSError, ValueError, TypeError):
            continue
    with _CLEANUP_LOCK:
        _ACTIVE[token] = {
            "owner": str(owner or "operation")[:160],
            "paths": sorted(set(resolved)),
            "started_at": time.time(),
            "thread": threading.current_thread().name,
        }
    try:
        yield token
    finally:
        with _CLEANUP_LOCK:
            _ACTIVE.pop(token, None)


@contextmanager
def reference_update_guard() -> Iterator[None]:
    """Serialize media-reference publication with cleanup snapshots."""

    with _CLEANUP_LOCK:
        yield


def active_path_status() -> dict[str, Any]:
    with _CLEANUP_LOCK:
        rows = [dict(value, id=token) for token, value in _ACTIVE.items()]
    return {"active": len(rows), "leases": rows[:128]}


def _path_overlaps_active(path: Path) -> bool:
    key = _path_key(path).rstrip("/")
    with _CLEANUP_LOCK:
        active = [item for row in _ACTIVE.values() for item in row.get("paths", [])]
    for item in active:
        other = str(item).rstrip("/")
        if key == other or key.startswith(other + "/") or other.startswith(key + "/"):
            return True
    return False


def path_is_active(path: str | Path) -> bool:
    """Public cleanup-coordination predicate for subsystem retention code."""

    candidate = Path(path)
    return _path_overlaps_active(candidate) or _path_overlaps_reservation(candidate)


def _path_overlaps_reservation(path: Path) -> bool:
    key = _path_key(path).rstrip("/")
    parent = _path_key(path.parent).rstrip("/")
    incomplete = path.suffix.casefold() in {".part", ".tmp"} or path.name == ".extracting"
    for row in _reservation_rows():
        target = _path_key(str(row.get("target") or "")).rstrip("/")
        if not target:
            continue
        if key == target or key.startswith(target + "/") or target.startswith(key + "/"):
            return True
        if incomplete and parent == _path_key(Path(target).parent).rstrip("/"):
            return True
    return False


def _collect_absolute_paths(value: Any, output: set[str], *, depth: int = 0) -> None:
    if depth > 20:
        return
    if isinstance(value, dict):
        for child in value.values():
            _collect_absolute_paths(child, output, depth=depth + 1)
        return
    if isinstance(value, list):
        for child in value:
            _collect_absolute_paths(child, output, depth=depth + 1)
        return
    if not isinstance(value, str) or not value or len(value) > 32_000:
        return
    candidate = Path(value)
    if not candidate.is_absolute():
        return
    with contextlib.suppress(OSError, RuntimeError):
        output.add(_path_key(candidate))
        migrated = translate_legacy_data_path(candidate)
        output.add(_path_key(migrated))


def referenced_paths_in_value(value: Any) -> list[str]:
    """Extract bounded absolute path references for operation leases."""

    paths: set[str] = set()
    _collect_absolute_paths(value, paths)
    return sorted(paths)


def reference_snapshot(extra_paths: Iterable[str | Path] = ()) -> dict[str, Any]:
    references: set[str] = set()
    errors: list[str] = []
    project_files: set[Path] = {PROJECTS_DIR / "current_project.json"}
    walk = _WalkState()
    drafts_root = PROJECTS_DIR / ".drafts"
    for path, is_dir in _bounded_walk(PROJECTS_DIR, walk):
        if is_dir:
            continue
        name = path.name.casefold()
        if path.parent == PROJECTS_DIR and (
            name.endswith(".json") or name.startswith("current_project.json.bak")
        ):
            project_files.add(path)
        elif name == "project.json" or name.startswith("project.json.bak"):
            project_files.add(path)
        elif path.parent == drafts_root and name.endswith(".json"):
            project_files.add(path)
    errors.extend(f"project scan: {error}" for error in walk.errors)
    if walk.truncated:
        errors.append(
            f"project scan reached the {SCAN_MAX_FILES}-entry safety bound"
        )
    for path in sorted(project_files, key=str):
        if not path.is_file():
            continue
        try:
            size = path.stat().st_size
            if size <= 0 or size > 64 * 1024 * 1024:
                raise ValueError(f"size {size} outside project reference scan bound")
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            _collect_absolute_paths(value, references)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"{path}: {exc}")
    for row in list_refs():
        path = str(row.get("path") or "") if isinstance(row, dict) else ""
        if path:
            references.add(_path_key(path))
            references.add(_path_key(translate_legacy_data_path(path)))
    for path in extra_paths:
        references.add(_path_key(path))
    return {
        "paths": references,
        "count": len(references),
        "errors": errors[:40],
        "deletion_blocked": bool(errors),
    }


def _is_referenced(path: Path, references: set[str]) -> bool:
    key = _path_key(path).rstrip("/")
    prefix = key + "/"
    return any(ref == key or ref.startswith(prefix) or key.startswith(ref.rstrip("/") + "/") for ref in references)


def _candidate(path: Path, root: Path, surface: str, reason: str) -> dict[str, Any] | None:
    try:
        resolved = _inside(path, root)
        if resolved == root.resolve() or resolved.is_symlink():
            return None
        stat = resolved.stat()
        if resolved.is_dir():
            usage = _tree_usage(resolved)
            if usage.get("truncated") or usage.get("errors"):
                return None
            return {
                "path": str(resolved), "root": str(root.resolve()), "kind": "directory",
                "bytes": int(usage["bytes"]), "files": int(usage["files"]),
                "newest_mtime_ns": int(usage["newest_mtime_ns"]),
                "mtime_ns": int(stat.st_mtime_ns), "surface": surface, "reason": reason,
            }
        if resolved.is_file():
            return {
                "path": str(resolved), "root": str(root.resolve()), "kind": "file",
                "bytes": int(stat.st_size), "files": 1,
                "newest_mtime_ns": int(stat.st_mtime_ns),
                "mtime_ns": int(stat.st_mtime_ns), "surface": surface, "reason": reason,
            }
    except (OSError, StorageError):
        return None
    return None


def _candidate_identity_matches(row: dict[str, Any]) -> bool:
    path = Path(str(row.get("path") or ""))
    root = Path(str(row.get("root") or ""))
    try:
        resolved = _inside(path, root)
        if resolved == root.resolve() or resolved.is_symlink():
            return False
        stat = resolved.stat()
        if int(stat.st_mtime_ns) != int(row.get("mtime_ns") or -1):
            return False
        if row.get("kind") == "directory":
            usage = _tree_usage(resolved)
            return (
                not usage.get("truncated")
                and not usage.get("errors")
                and int(usage.get("bytes") or 0) == int(row.get("bytes") or 0)
                and int(usage.get("files") or 0) == int(row.get("files") or 0)
                and int(usage.get("newest_mtime_ns") or 0) == int(row.get("newest_mtime_ns") or 0)
            )
        return resolved.is_file() and int(stat.st_size) == int(row.get("bytes") or -1)
    except (OSError, StorageError):
        return False


def _older_than(path: Path, seconds: float) -> bool:
    try:
        return path.stat().st_mtime < time.time() - max(0.0, seconds)
    except OSError:
        return False


def _mtime(path: Path) -> float:
    try:
        return float(path.stat().st_mtime)
    except OSError:
        return 0.0


def _append_candidate(rows: list[dict[str, Any]], path: Path, root: Path,
                      surface: str, reason: str) -> None:
    if (
        len(rows) >= PLAN_MAX_CANDIDATES
        or _path_overlaps_active(path)
        or _path_overlaps_reservation(path)
    ):
        return
    row = _candidate(path, root, surface, reason)
    if row is not None:
        rows.append(row)


def _trash_files(state: _WalkState | None = None) -> list[Path]:
    walk = state or _WalkState()
    return [
        path
        for path, is_dir in _bounded_walk(PROJECTS_DIR, walk)
        if not is_dir and ".trash" in path.parts
    ]


def _rotated_log(path: Path) -> bool:
    name = path.name.casefold()
    return bool(
        re.search(r"\.log(?:\.\d+|\.\d{8,}|\.old|\.bak)$", name)
        or name.endswith((".log.gz", ".log.zip"))
    )


def _reap_plans_locked() -> None:
    cutoff = time.time() - PLAN_TTL_SECONDS
    for plan_id, plan in list(_PLANS.items()):
        if float(plan.get("created_at") or 0) < cutoff:
            _PLANS.pop(plan_id, None)
    while len(_PLANS) > 16:
        oldest = min(_PLANS, key=lambda key: float(_PLANS[key].get("created_at") or 0))
        _PLANS.pop(oldest, None)


def _plan_generated_ai_cleanup(
    rows: list[dict[str, Any]],
    ref_paths: set[str],
    references: dict[str, Any],
    automatic: bool,
    warnings: list[str],
) -> _WalkState:
    root = CACHE_DIR / "generated" / "ai"
    walk = _WalkState()
    files = [
        path for path, is_dir in _bounded_walk(root, walk, recursive=False)
        if not is_dir
    ]
    total = 0
    for path in files:
        try:
            if path.exists():
                total += path.stat().st_size
        except OSError as exc:
            if len(walk.errors) < 20:
                walk.errors.append(f"{path}: {exc}")
    over = max(0, total - _mb("VME_CACHE_GENERATED_AI_MB", 8_192, 64, 524_288))
    selected_bytes = 0
    for path in sorted(files, key=_mtime):
        if _is_referenced(path, ref_paths):
            continue
        old = _older_than(path, CACHE_RETENTION_SECONDS)
        if automatic and not old and selected_bytes >= over:
            continue
        if references["deletion_blocked"]:
            warnings.append("generated AI cleanup blocked because a project reference file is unreadable")
            break
        before = len(rows)
        _append_candidate(
            rows, path, root, "generated-ai", "expired" if old else "generated-ai-quota"
        )
        if len(rows) > before:
            selected_bytes += int(rows[-1]["bytes"])
    return walk


def plan_cleanup(
    categories: Iterable[str] | None = None,
    *,
    automatic: bool = False,
    protected_paths: Iterable[str | Path] = (),
) -> dict[str, Any]:
    requested = DEFAULT_SAFE_CLEANUP if categories is None else categories
    selected = {str(value) for value in requested}
    unknown = selected - _CLEANUP_KINDS
    if unknown:
        raise StorageError("unknown cleanup categories: " + ", ".join(sorted(unknown)))
    references = reference_snapshot(protected_paths)
    ref_paths = set(references["paths"])
    rows: list[dict[str, Any]] = []
    special: list[str] = []
    warnings: list[str] = []
    scan_states: list[tuple[str, _WalkState]] = []
    now = time.time()
    reservations = reservation_status()
    global_over = max(
        0,
        int(_global_usage(fresh=True).get("bytes") or 0)
        + int(reservations.get("reserved_bytes") or 0)
        - GLOBAL_QUOTA_BYTES,
    )

    if "reproducible-cache" in selected:
        cache_over = max(
            global_over,
            max(
                0,
                int(_category_usage("cache", fresh=True)["bytes"])
                + int((reservations.get("by_category") or {}).get("cache") or 0)
                - CATEGORY_QUOTAS["cache"],
            ),
        )
        roots = [CACHE_DIR / name for name in ("thumbnails", "waveforms", "probes", "beats")]
        candidates: list[Path] = []
        for root in roots:
            if not root.exists():
                continue
            walk = _WalkState()
            scan_states.append((f"reproducible cache {root.name}", walk))
            candidates.extend(
                path for path, is_dir in _bounded_walk(root, walk) if not is_dir
            )
        candidates.sort(key=_mtime)
        selected_bytes = 0
        for path in candidates:
            old = _older_than(path, CACHE_RETENTION_SECONDS)
            if automatic and not old and selected_bytes >= cache_over:
                continue
            before = len(rows)
            _append_candidate(rows, path, next(root for root in roots if _path_key(path).startswith(_path_key(root).rstrip("/") + "/")),
                              "cache-reproducible", "expired" if old else "cache-quota")
            if len(rows) > before:
                selected_bytes += int(rows[-1]["bytes"])

    if "generated-audio" in selected:
        generated = CACHE_DIR / "generated"
        generated_walk = _WalkState()
        scan_states.append(("generated audio", generated_walk))
        direct_files = [
            path
            for path, is_dir in _bounded_walk(
                generated, generated_walk, recursive=False
            )
            if not is_dir
        ]
        total = 0
        for path in direct_files:
            try:
                if path.exists():
                    total += path.stat().st_size
            except OSError as exc:
                if len(generated_walk.errors) < 20:
                    generated_walk.errors.append(f"{path}: {exc}")
        surface_limit = _mb("VME_CACHE_GENERATED_BYTES", 512, 16, 131_072)
        over = max(0, total - surface_limit)
        selected_bytes = 0
        for path in sorted(direct_files, key=_mtime):
            if _is_referenced(path, ref_paths):
                continue
            old = _older_than(path, CACHE_RETENTION_SECONDS)
            if automatic and not old and selected_bytes >= over:
                continue
            if references["deletion_blocked"]:
                warnings.append("generated-audio cleanup blocked because a project reference file is unreadable")
                break
            before = len(rows)
            _append_candidate(rows, path, generated, "generated-audio", "expired" if old else "generated-audio-quota")
            if len(rows) > before:
                selected_bytes += int(rows[-1]["bytes"])

    if "generated-ai" in selected:
        ai_media_walk = _plan_generated_ai_cleanup(
            rows, ref_paths, references, automatic, warnings
        )
        scan_states.append(("generated AI media", ai_media_walk))

    if "tts" in selected:
        if references["deletion_blocked"]:
            warnings.append(
                "TTS cleanup blocked because a project reference file is unreadable"
            )
        else:
            try:
                import bridge_tts_workflow

                tts_audit = bridge_tts_workflow.audit_generated_tts_cache(
                    delete_unreferenced=False
                )
                if tts_audit.get("deletion_blocked"):
                    warnings.append(
                        "TTS cleanup blocked because its project or checkpoint reference scan is incomplete"
                    )
                else:
                    tts_roots = (
                        (
                            tts_audit.get("reclaimable") or [],
                            Path(str(tts_audit.get("audio_root") or CACHE_DIR)),
                            "tts-audio",
                        ),
                        (
                            tts_audit.get("reclaimable_batch_directories") or [],
                            Path(str(tts_audit.get("batch_root") or CACHE_DIR)),
                            "tts-batch",
                        ),
                    )
                    for tts_rows, root, surface in tts_roots:
                        for tts_row in tts_rows:
                            path = Path(str(tts_row.get("path") or ""))
                            if _is_referenced(path, ref_paths):
                                continue
                            _append_candidate(
                                rows,
                                path,
                                root,
                                surface,
                                str(tts_row.get("reason") or "tts-retention"),
                            )
            except Exception as exc:
                warnings.append(f"TTS cleanup audit failed safely: {str(exc)[:500]}")

    if "render-orphans" in selected:
        render_walk = _WalkState()
        scan_states.append(("render temporary", render_walk))
        for path, _is_dir in _bounded_walk(
            CACHE_DIR, render_walk, recursive=False
        ):
            if (
                re.match(r"^render_(?:text|filter|positioned)_", path.name)
                and _older_than(path, ORPHAN_MIN_AGE_SECONDS)
            ):
                _append_candidate(
                    rows, path, CACHE_DIR, "render-temporary", "crash-orphan"
                )
        ai_root = CACHE_DIR / "ai_quality"
        ai_walk = _WalkState()
        scan_states.append(("AI/RIFE work", ai_walk))
        for path, _is_dir in _bounded_walk(ai_root, ai_walk, recursive=False):
            if _older_than(path, ORPHAN_MIN_AGE_SECONDS):
                _append_candidate(
                    rows, path, ai_root, "ai-rife-work", "crash-orphan"
                )

    if "incomplete-installs" in selected:
        for root in (CACHE_DIR, MODELS_DIR, EXTENSIONS_DIR, DOWNLOADS_DIR):
            if not root.exists():
                continue
            walk = _WalkState()
            scan_states.append((f"incomplete installs {root.name}", walk))
            for path, is_dir in _bounded_walk(root, walk):
                reason = ""
                if not is_dir and path.suffix.casefold() == ".part":
                    reason = "old-part"
                elif is_dir and path.name == ".extracting":
                    reason = "old-extracting"
                elif path.parent.name == ".staging":
                    reason = "old-staging"
                if reason and _older_than(path, ORPHAN_MIN_AGE_SECONDS):
                    _append_candidate(
                        rows, path, root, "incomplete-install", reason
                    )

    if "project-trash" in selected:
        trash = []
        trash_walk = _WalkState()
        scan_states.append(("project trash", trash_walk))
        for path in _trash_files(trash_walk):
            try:
                stat = path.stat()
                trash.append((float(stat.st_mtime), int(stat.st_size), path))
            except OSError:
                continue
        trash.sort(key=lambda row: row[0])
        total = sum(row[1] for row in trash)
        over = max(0, total - PROJECT_TRASH_GLOBAL_BYTES)
        selected_bytes = 0
        for _trash_mtime, size, path in trash:
            if automatic and selected_bytes >= over:
                break
            before = len(rows)
            _append_candidate(rows, path, PROJECTS_DIR, "project-trash", "global-trash-quota" if automatic else "confirmed-empty-trash")
            if len(rows) > before:
                selected_bytes += size

    if "logs" in selected:
        log_usage = _category_usage("logs", fresh=True)
        over = max(0, int(log_usage["bytes"]) - CATEGORY_QUOTAS["logs"])
        log_walk = _WalkState()
        scan_states.append(("rotated logs", log_walk))
        candidates = [
            path for path, is_dir in _bounded_walk(LOG_DIR, log_walk)
            if not is_dir and _rotated_log(path)
        ]
        candidates.sort(key=_mtime)
        selected_bytes = 0
        for path in candidates:
            old = _older_than(path, LOG_RETENTION_SECONDS)
            if automatic and not old and selected_bytes >= over:
                continue
            before = len(rows)
            _append_candidate(rows, path, LOG_DIR, "logs", "expired" if old else "log-quota")
            if len(rows) > before:
                selected_bytes += int(rows[-1]["bytes"])

    if "exports" in selected:
        if automatic:
            warnings.append("exports are never selected by automatic cleanup")
        elif references["deletion_blocked"]:
            warnings.append("export cleanup blocked because a project reference file is unreadable")
        else:
            export_walk = _WalkState()
            scan_states.append(("exports", export_walk))
            for path, is_dir in _bounded_walk(EXPORTS_DIR, export_walk):
                if not is_dir and not _is_referenced(path, ref_paths):
                    _append_candidate(
                        rows, path, EXPORTS_DIR,
                        "exports", "explicit-unreferenced-export",
                    )

    if "webview-cache" in selected:
        special.append("webview-cache")

    for label, state in scan_states:
        warnings.extend(f"{label} scan: {error}" for error in state.errors)
        if state.truncated:
            warnings.append(
                f"{label} scan reached the {SCAN_MAX_FILES}-entry safety bound"
            )
    scan_incomplete = any(
        state.truncated or state.errors for _label, state in scan_states
    )
    truncated = len(rows) >= PLAN_MAX_CANDIDATES or scan_incomplete
    plan_id = "storage_" + uuid.uuid4().hex[:20]
    plan = {
        "schema": PLAN_SCHEMA,
        "id": plan_id,
        "created_at": now,
        "expires_at": now + PLAN_TTL_SECONDS,
        "automatic": bool(automatic),
        "categories": sorted(selected),
        "candidates": rows,
        "special_actions": sorted(set(special)),
        "candidate_count": len(rows),
        "reclaimable_bytes": sum(int(row.get("bytes") or 0) for row in rows),
        "truncated": truncated,
        "reference_count": int(references["count"]),
        "reference_errors": list(references["errors"]),
        "deletion_blocked": bool(truncated),
        "warnings": sorted(set(warnings)),
    }
    with _PLAN_LOCK:
        _reap_plans_locked()
        _PLANS[plan_id] = plan
    return {key: value for key, value in plan.items() if key != "candidates"} | {
        "preview": rows[:500]
    }


def _delete_candidate(
    row: dict[str, Any],
    references: set[str],
    reference_errors: bool,
    tts_reclaimable: set[str] | None,
) -> tuple[bool, str]:
    path = Path(str(row.get("path") or ""))
    surface = str(row.get("surface") or "")
    if _path_overlaps_active(path):
        return False, "active"
    if _path_overlaps_reservation(path):
        return False, "reserved"
    if surface in {"generated-audio", "generated-ai", "exports", "tts-audio", "tts-batch"}:
        if reference_errors:
            return False, "reference-scan-blocked"
        if _is_referenced(path, references):
            return False, "referenced"
    if surface in {"tts-audio", "tts-batch"}:
        if tts_reclaimable is None or _path_key(path) not in tts_reclaimable:
            return False, "tts-retention-or-reference-changed"
    if not _candidate_identity_matches(row):
        return False, "changed-since-plan"
    try:
        if row.get("kind") == "directory":
            shutil.rmtree(path)
        else:
            path.unlink()
        return True, "deleted"
    except OSError as exc:
        return False, str(exc)[:500]


def _run_special_actions(actions: Iterable[str]) -> dict[str, Any]:
    results: dict[str, Any] = {}
    if "webview-cache" in actions:
        results["webview-cache"] = schedule_webview_maintenance(
            "safe-cache", confirm=True
        )
    return results


def execute_cleanup(plan_id: str, *, confirm: bool = False, _automatic: bool = False) -> dict[str, Any]:
    if not confirm and not _automatic:
        raise StorageError("confirm=true is required to execute a storage cleanup plan")
    with _PLAN_LOCK:
        _reap_plans_locked()
        plan = _PLANS.pop(str(plan_id or ""), None)
    if not plan:
        raise StorageError("cleanup plan is missing or expired; create a new dry-run plan")
    if bool(plan.get("truncated")):
        raise StorageError("cleanup plan was truncated and cannot be executed safely")
    if bool(plan.get("automatic")) != bool(_automatic):
        raise StorageError("cleanup plan execution mode mismatch")
    deleted: list[str] = []
    skipped: list[dict[str, str]] = []
    import bridge_acquisition

    lock_version = hashlib.sha256(_path_key(DATA_DIR).encode("utf-8")).hexdigest()[:24]
    with bridge_acquisition.asset_lock(
        "storage-quota", lock_version, timeout_seconds=30.0
    ):
        with _CLEANUP_LOCK:
            # Re-read references only after closing the lease-registration
            # gate. Operations already in flight remain visible in _ACTIVE
            # until this block ends; new project/render/TTS/install leases
            # cannot slip between the reference snapshot and deletion.
            references = reference_snapshot()
            tts_reclaimable: set[str] | None = set()
            if any(
                str(row.get("surface") or "") in {"tts-audio", "tts-batch"}
                for row in plan.get("candidates") or []
            ):
                try:
                    import bridge_tts_workflow

                    tts_audit = bridge_tts_workflow.audit_generated_tts_cache(
                        delete_unreferenced=False
                    )
                    if tts_audit.get("deletion_blocked"):
                        tts_reclaimable = None
                    else:
                        for key in ("reclaimable", "reclaimable_batch_directories"):
                            for row in tts_audit.get(key) or []:
                                tts_reclaimable.add(
                                    _path_key(str(row.get("path") or ""))
                                )
                except Exception:
                    tts_reclaimable = None
            for row in plan.get("candidates") or []:
                ok, reason = _delete_candidate(
                    row,
                    set(references["paths"]),
                    bool(references["deletion_blocked"]),
                    tts_reclaimable,
                )
                if ok:
                    deleted.append(str(row.get("path") or ""))
                else:
                    skipped.append({"path": str(row.get("path") or ""), "reason": reason})
            special = _run_special_actions(plan.get("special_actions") or [])
    invalidate_usage_cache()
    result = {
        "ok": not any(
            isinstance(value, dict) and value.get("ok") is False
            for value in special.values()
        ),
        "schema": PLAN_SCHEMA,
        "plan_id": plan["id"],
        "deleted_count": len(deleted),
        "deleted_bytes": sum(
            int(row.get("bytes") or 0)
            for row in plan.get("candidates") or []
            if str(row.get("path") or "") in set(deleted)
        ),
        "deleted": deleted[:500],
        "skipped": skipped[:500],
        "special_actions": special,
        "completed_at": time.time(),
    }
    log.info(
        "storage cleanup plan=%s deleted=%d bytes=%d skipped=%d",
        plan["id"], result["deleted_count"], result["deleted_bytes"], len(skipped),
    )
    return result


def enforce_after_write(category: str, *, protected_paths: Iterable[str | Path] = ()) -> dict[str, Any]:
    if category not in CATEGORY_ROOTS:
        raise StorageError(f"unknown storage category: {category}")
    usage = _category_usage(category, fresh=True)
    global_usage = _global_usage(fresh=True)
    reservations = reservation_status()
    category_reserved = int(
        (reservations.get("by_category") or {}).get(category) or 0
    )
    global_reserved = int(reservations.get("reserved_bytes") or 0)
    if (
        int(usage.get("bytes") or 0) + category_reserved <= CATEGORY_QUOTAS[category]
        and int(global_usage.get("bytes") or 0) + global_reserved <= GLOBAL_QUOTA_BYTES
    ):
        return {
            "ok": True,
            "needed": False,
            "within_quota": True,
            "category": category,
            "category_over_bytes": 0,
            "global_over_bytes": 0,
        }
    categories = DEFAULT_SAFE_CLEANUP if category != "logs" else {"logs"}
    plan = plan_cleanup(categories, automatic=True, protected_paths=protected_paths)
    result = execute_cleanup(str(plan["id"]), _automatic=True)
    final_category = _category_usage(category, fresh=True)
    final_global = _global_usage(fresh=True)
    final_reservations = reservation_status()
    category_over = max(
        0,
        int(final_category.get("bytes") or 0)
        + int((final_reservations.get("by_category") or {}).get(category) or 0)
        - CATEGORY_QUOTAS[category],
    )
    global_over = max(
        0,
        int(final_global.get("bytes") or 0)
        + int(final_reservations.get("reserved_bytes") or 0)
        - GLOBAL_QUOTA_BYTES,
    )
    result["within_quota"] = category_over == 0 and global_over == 0
    result["category_over_bytes"] = category_over
    result["global_over_bytes"] = global_over
    result["ok"] = bool(result.get("ok")) and bool(result["within_quota"])
    result["needed"] = True
    result["category"] = category
    return result


def schedule_webview_maintenance(mode: str, *, confirm: bool = False) -> dict[str, Any]:
    safe_mode = str(mode or "safe-cache").strip().lower()
    if safe_mode not in {"safe-cache", "full-profile"}:
        raise StorageError("WebView maintenance mode must be safe-cache or full-profile")
    if not confirm:
        raise StorageError("confirm=true is required to schedule WebView profile maintenance")
    marker = {
        "schema": WEBVIEW_MAINTENANCE_SCHEMA,
        "mode": safe_mode,
        "profile_root": str(WEBVIEW_PROFILE_DIR.resolve()),
        "safe_cache_relative_paths": list(_SAFE_WEBVIEW_CACHE_RELATIVE),
        "requested_at": time.time(),
        "requested_by": "storage-api",
    }
    atomic_write_json(
        WEBVIEW_MAINTENANCE_PATH, marker, backup_count=0, max_bytes=64 * 1024
    )
    return {
        "ok": True,
        "scheduled": True,
        "mode": safe_mode,
        "restart_required": True,
        "marker": str(WEBVIEW_MAINTENANCE_PATH),
        "profile_root": str(WEBVIEW_PROFILE_DIR),
        "projects_root": str(PROJECTS_DIR),
        "procedure": (
            "Close the application normally and reopen it. The Windows host applies the "
            "requested profile maintenance before WebView2 starts; project data is outside "
            "the profile root and is never part of this action."
        ),
    }


def registry() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for surface in SURFACES:
        rows.append({
            "id": surface.id,
            "title": surface.title,
            "owner": surface.owner,
            "roots": [str(path.resolve()) for path in surface.roots],
            "category": surface.category,
            "category_quota_bytes": CATEGORY_QUOTAS.get(surface.category),
            "cleanup_policy": surface.cleanup_policy,
            "reference_policy": surface.reference_policy,
            "mutable": surface.mutable,
            "accounted_under": surface.accounted_under,
            "notes": surface.notes,
        })
    return rows


def _paths_usage(paths: Iterable[Path]) -> dict[str, Any]:
    """Account a bounded set of exact files/directories without root inflation."""

    rows: list[dict[str, Any]] = []
    remaining = SCAN_MAX_FILES
    truncated = False
    errors: list[str] = []
    try:
        for raw in paths:
            if remaining <= 0:
                truncated = True
                break
            try:
                if _is_linklike(raw):
                    continue
                path = raw.resolve()
                if path.is_dir():
                    row = _tree_usage(path, max_files=remaining)
                    rows.append(row)
                    remaining -= int(
                        row.get("entries")
                        or (int(row.get("files") or 0) + int(row.get("directories") or 0))
                    )
                    if row.get("truncated"):
                        truncated = True
                        break
                elif path.is_file():
                    stat = path.stat()
                    rows.append({
                        "root": str(path),
                        "bytes": int(stat.st_size),
                        "files": 1,
                        "directories": 0,
                        "entries": 1,
                        "newest_mtime_ns": int(stat.st_mtime_ns),
                        "oldest_mtime_ns": int(stat.st_mtime_ns),
                        "truncated": False,
                        "errors": [],
                    })
                    remaining -= 1
            except OSError as exc:
                if len(errors) < 20:
                    errors.append(f"{raw}: {exc}")
    except OSError as exc:
        errors.append(str(exc))
    usage = _merge_usage(rows)
    usage["truncated"] = bool(usage.get("truncated")) or truncated
    usage["errors"] = (list(usage.get("errors") or []) + errors)[:40]
    return usage


def _surface_usage(surface: Surface) -> dict[str, Any]:
    if surface.id == "render-temporary":
        walk = _WalkState()
        usage = _paths_usage(
            path
            for path, _is_dir in _bounded_walk(
                CACHE_DIR, walk, recursive=False
            )
            if re.match(r"^render_(?:text|filter|positioned)_", path.name)
        )
        usage["truncated"] = bool(usage.get("truncated")) or walk.truncated
        usage["errors"] = (
            list(usage.get("errors") or []) + walk.errors
        )[:40]
        return usage
    if surface.id == "project-trash":
        walk = _WalkState()
        usage = _paths_usage(
            path
            for path, is_dir in _bounded_walk(PROJECTS_DIR, walk)
            if is_dir and path.name == ".trash"
        )
        usage["truncated"] = bool(usage.get("truncated")) or walk.truncated
        usage["errors"] = (
            list(usage.get("errors") or []) + walk.errors
        )[:40]
        return usage
    category_root = CATEGORY_ROOTS.get(surface.category)
    if (
        category_root is not None
        and len(surface.roots) == 1
        and _path_key(surface.roots[0]) == _path_key(category_root)
    ):
        # snapshot() has just refreshed category accounting. Reuse it for
        # whole-category surfaces instead of walking the same potentially
        # large projects/models/logs tree a second time.
        return _category_usage(surface.category)
    roots = []
    for root in surface.roots:
        if surface.id == "legacy-source-data" and _path_key(root) in {
            _path_key(value) for value in CATEGORY_ROOTS.values()
        }:
            continue
        roots.append(root)
    return _paths_usage(roots)


def snapshot(*, include_surfaces: bool = True) -> dict[str, Any]:
    reservations = reservation_status()
    volumes: dict[str, dict[str, Any]] = {}

    def volume_snapshot(root: Path) -> dict[str, Any]:
        existing = _existing_parent(root)
        key = _path_key(existing.anchor or existing)
        if key not in volumes:
            try:
                disk = shutil.disk_usage(existing)
                volumes[key] = {
                    "id": key,
                    "root": str(existing.anchor or existing),
                    "total": int(disk.total),
                    "used": int(disk.used),
                    "free": int(disk.free),
                    "low_disk": int(disk.free) < MIN_FREE_BYTES,
                }
            except OSError as exc:
                volumes[key] = {
                    "id": key,
                    "root": str(existing.anchor or existing),
                    "total": 0,
                    "used": 0,
                    "free": 0,
                    "low_disk": True,
                    "error": str(exc)[:500],
                }
        return volumes[key]

    categories: dict[str, Any] = {}
    for name, root in CATEGORY_ROOTS.items():
        usage = _category_usage(name, fresh=True)
        reserved = int((reservations.get("by_category") or {}).get(name) or 0)
        quota = int(CATEGORY_QUOTAS[name])
        category_disk = volume_snapshot(root)
        categories[name] = {
            "root": str(root.resolve()),
            **usage,
            "volume_id": category_disk["id"],
            "disk_free_bytes": int(category_disk.get("free") or 0),
            "low_disk": bool(category_disk.get("low_disk")),
            "reserved_bytes": reserved,
            "quota_bytes": quota,
            "available_within_quota_bytes": max(0, quota - int(usage["bytes"]) - reserved),
            "over_quota_bytes": max(0, int(usage["bytes"]) + reserved - quota),
        }
    global_usage = _global_usage(fresh=True)
    disk_value = dict(volume_snapshot(DATA_DIR))
    surfaces = []
    if include_surfaces:
        registry_by_id = {row["id"]: row for row in registry()}
        for spec in SURFACES:
            row = dict(registry_by_id[spec.id])
            row["usage"] = _surface_usage(spec)
            surfaces.append(row)
    return {
        "schema": SCHEMA,
        "captured_at": time.time(),
        "data_root": str(DATA_DIR.resolve()),
        "source_root": str(SCRIPT_DIR.resolve()),
        "source_data_separated": _path_key(DATA_DIR) != _path_key(SCRIPT_DIR),
        "global": {
            **global_usage,
            "quota_bytes": GLOBAL_QUOTA_BYTES,
            "reserved_bytes": int(reservations["reserved_bytes"]),
            "available_within_quota_bytes": max(
                0,
                GLOBAL_QUOTA_BYTES
                - int(global_usage.get("bytes") or 0)
                - int(reservations["reserved_bytes"]),
            ),
            "over_quota_bytes": max(
                0,
                int(global_usage.get("bytes") or 0)
                + int(reservations["reserved_bytes"])
                - GLOBAL_QUOTA_BYTES,
            ),
        },
        "minimum_free_bytes": MIN_FREE_BYTES,
        "disk": disk_value,
        "low_disk": any(bool(value.get("low_disk")) for value in volumes.values()),
        "volumes": sorted(volumes.values(), key=lambda value: str(value["id"])),
        "categories": categories,
        "surfaces": surfaces,
        "reservations": reservations,
        "active_paths": active_path_status(),
        "webview_maintenance_pending": _read_marker(WEBVIEW_MAINTENANCE_PATH),
        "cleanup_categories": sorted(_CLEANUP_KINDS),
    }


def startup_maintenance() -> dict[str, Any]:
    """Age/ownership-aware crash cleanup; never broad-delete current data."""

    categories = {
        "reproducible-cache",
        "generated-audio",
        "generated-ai",
        "tts",
        "render-orphans",
        "incomplete-installs",
        "project-trash",
        "logs",
    }
    state_bytes = int(_category_usage("state", fresh=True).get("bytes") or 0)
    global_bytes = int(_global_usage(fresh=True).get("bytes") or 0)
    try:
        low_disk = int(shutil.disk_usage(DATA_DIR).free) < MIN_FREE_BYTES
    except OSError:
        low_disk = False
    pending_webview = _read_marker(WEBVIEW_MAINTENANCE_PATH)
    pending_webview_valid = (
        pending_webview.get("schema") == WEBVIEW_MAINTENANCE_SCHEMA
        and pending_webview.get("mode") in {"safe-cache", "full-profile"}
        and _path_key(str(pending_webview.get("profile_root") or ""))
        == _path_key(WEBVIEW_PROFILE_DIR)
    )
    if (
        not pending_webview_valid
        and (
            state_bytes > CATEGORY_QUOTAS["state"]
            or global_bytes > GLOBAL_QUOTA_BYTES
            or low_disk
        )
    ):
        # WebView writes outside Python reservation control. Under actual
        # pressure, schedule only its known reproducible caches; the Windows
        # host consumes this marker before WebView starts on the same launch.
        categories.add("webview-cache")
    plan = plan_cleanup(categories, automatic=True)
    result = execute_cleanup(str(plan["id"]), _automatic=True)
    result["plan"] = {
        "candidate_count": plan["candidate_count"],
        "reclaimable_bytes": plan["reclaimable_bytes"],
        "warnings": plan["warnings"],
    }
    return result


__all__ = [
    "CATEGORY_QUOTAS",
    "CATEGORY_ROOTS",
    "GLOBAL_QUOTA_BYTES",
    "MIN_FREE_BYTES",
    "PROJECT_TRASH_GLOBAL_BYTES",
    "StorageError",
    "StorageQuotaError",
    "StorageReservation",
    "StorageReservationGroup",
    "WalkState",
    "active_path_lease",
    "active_path_status",
    "bounded_walk",
    "category_for_path",
    "enforce_after_write",
    "execute_cleanup",
    "invalidate_usage_cache",
    "path_is_active",
    "plan_cleanup",
    "reference_update_guard",
    "reference_snapshot",
    "referenced_paths_in_value",
    "registry",
    "reservation_status",
    "reserve_storage",
    "reserve_storage_many",
    "schedule_webview_maintenance",
    "snapshot",
    "startup_maintenance",
]
