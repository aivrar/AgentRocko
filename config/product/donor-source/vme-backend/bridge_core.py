"""bridge_core — shared infrastructure for the video-maker-editor bridge.

Paths, logging, session auth, shell escape, the reference-only media registry,
Windows↔WSL path conversion, and a subprocess helper.
"""
from __future__ import annotations

import atexit
import json
import logging
import logging.handlers
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote

from bridge_reliability import (
    config_warnings,
    env_bool,
    env_int as _typed_env_int,
    env_path,
    env_string,
    install_redacting_filter,
    run_process,
)


# ── Paths (must be defined before logging so the log file lands right) ──
SCRIPT_DIR = Path(__file__).parent.resolve()
WEB_DIR = SCRIPT_DIR / "web"


def _development_data_root() -> Path:
    """Keep a no-environment development run outside the source checkout.

    Packaged launchers always provide ``VME_DATA_DIR``.  The adjacent sibling
    is intentionally used for source runs so large media stays on the same
    volume as the checkout while source, Git, and runtime ownership remain
    unambiguous. Existing source-local data is preserved as a migration backup;
    it is never moved or deleted as an import side effect.
    """

    return SCRIPT_DIR.parent / f"{SCRIPT_DIR.name}-data"


def _runtime_dir(env_name: str, default: Path) -> Path:
    return env_path(env_name, default)


def env_int(name: str, default: int, lo: int, hi: int) -> int:
    """Read an integer env var with fallback and inclusive clamping."""
    return _typed_env_int(name, default, lo, hi)


DEVELOPMENT_DATA_DIR = _development_data_root()
LEGACY_SOURCE_DATA_DIR = SCRIPT_DIR
DATA_DIR = _runtime_dir("VME_DATA_DIR", DEVELOPMENT_DATA_DIR)
CACHE_DIR = _runtime_dir("VME_CACHE_DIR", DATA_DIR / "cache")
EXPORTS_DIR = _runtime_dir("VME_EXPORTS_DIR", DATA_DIR / "exports")
MODELS_DIR = _runtime_dir("VME_MODELS_DIR", DATA_DIR / "models")
PROJECTS_DIR = _runtime_dir("VME_PROJECTS_DIR", DATA_DIR / "projects")
LOG_DIR = _runtime_dir("VME_LOG_DIR", DATA_DIR / "logs")
PYDEPS_ROOT = _runtime_dir("VME_PYDEPS_ROOT", DATA_DIR / "runtime" / "pydeps")
PORTABLE_MODE = bool(env_string("VME_PORTABLE_ROOT", "", max_length=32_000))
ALLOW_SYSTEM_RUNTIME = env_bool("VME_ALLOW_SYSTEM_RUNTIME", False)

for _dir in (CACHE_DIR, EXPORTS_DIR, MODELS_DIR, PROJECTS_DIR, LOG_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


_LEGACY_DATA_NAMES = {
    "cache", "exports", "logs", "models", "projects", "runtime", "settings", "state",
}


def translate_legacy_data_path(path: str | Path) -> Path:
    """Prefer a verified migrated counterpart for a source-local data path.

    Project documents remain byte-for-byte migration artifacts. This read-time
    compatibility layer lets old absolute references adopt the split data root
    without rewriting the preserved source or silently changing project JSON.
    """

    candidate = Path(path)
    if DATA_DIR == SCRIPT_DIR:
        return candidate
    try:
        resolved = candidate.resolve()
        relative = resolved.relative_to(SCRIPT_DIR.resolve())
    except (OSError, ValueError):
        return candidate
    if not relative.parts:
        return candidate
    first = relative.parts[0].casefold()
    if first == "codex":
        migrated = (DATA_DIR / "legacy" / relative).resolve()
    elif first in _LEGACY_DATA_NAMES:
        migrated = (DATA_DIR / relative).resolve()
    else:
        return candidate
    return migrated if migrated.exists() else candidate


def runtime_python_tag() -> str:
    machine = platform.machine().lower().replace("amd64", "x86_64").replace(" ", "_")
    machine = machine or "unknown"
    os_tag = "win" if sys.platform.startswith("win") else (
        "mac" if sys.platform == "darwin" else "linux"
    )
    return f"{os_tag}-cp{sys.version_info.major}{sys.version_info.minor}-{machine}"


_PYDEPS_STATUS: dict = {
    "root": str(PYDEPS_ROOT),
    "expected_python_tag": runtime_python_tag(),
    "manifest": "missing",
    "manifest_python_tag": "",
    "manifest_schema": 0,
    "selected": [],
    "errors": [],
}


def _portable_pydeps_candidates(root: Path) -> list[Path]:
    if not root.is_dir():
        _PYDEPS_STATUS["errors"] = ["pydeps root is missing"] if PORTABLE_MODE else []
        return []
    candidates: list[Path] = []
    manifest = root / "pydeps_manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("manifest root must be an object")
            schema = int(data.get("schema") or 0)
            if schema not in {1, 2}:
                raise ValueError(f"unsupported schema {schema}")
            python_tag = str(data.get("python_tag") or "").strip()
            _PYDEPS_STATUS["manifest"] = str(manifest)
            _PYDEPS_STATUS["manifest_schema"] = schema
            _PYDEPS_STATUS["manifest_python_tag"] = python_tag
            expected = runtime_python_tag()
            if not python_tag:
                _PYDEPS_STATUS["errors"] = ["pydeps manifest has no python_tag"]
                return []
            if python_tag != expected:
                _PYDEPS_STATUS["errors"] = [
                    f"pydeps tag {python_tag!r} does not match runtime {expected!r}"
                ]
                return []
            candidates.append(root / python_tag)
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
            _PYDEPS_STATUS["manifest"] = str(manifest)
            _PYDEPS_STATUS["errors"] = [f"invalid pydeps manifest: {exc}"]
            return []
    else:
        # Development --target installs may place distributions directly in
        # the declared root. Packaged builds always carry a tagged manifest.
        candidates.append(root)
    # Do not add every child directory. A --target install places package
    # directories (for example pydantic/) directly under this root; adding
    # those children makes modules such as pydantic/typing.py shadow the
    # standard-library typing module. The manifest's platform directory and
    # the root itself are the only import roots.
    out: list[Path] = []
    seen: set[str] = set()
    for item in candidates:
        try:
            resolved = item.resolve()
        except OSError:
            continue
        key = str(resolved).casefold()
        if key not in seen and resolved.is_dir():
            out.append(resolved)
            seen.add(key)
    _PYDEPS_STATUS["selected"] = [str(path) for path in out]
    if candidates and not out:
        _PYDEPS_STATUS["errors"] = ["declared pydeps directory is missing"]
    return out


_DLL_DIRECTORY_HANDLES: list[object] = []
_DLL_DIRECTORY_PATHS: list[str] = []
_DLL_DIRECTORY_LOCK = threading.RLock()


def _register_dll_directory(path: Path) -> None:
    if os.name != "nt" or not hasattr(os, "add_dll_directory") or not path.is_dir():
        return
    text = str(path.resolve())
    key = text.casefold()
    with _DLL_DIRECTORY_LOCK:
        if any(existing.casefold() == key for existing in _DLL_DIRECTORY_PATHS):
            return
        try:
            handle = os.add_dll_directory(text)
        except OSError:
            return
        _DLL_DIRECTORY_HANDLES.append(handle)
        _DLL_DIRECTORY_PATHS.append(text)


def _native_dependency_dirs(path: Path) -> list[Path]:
    candidates = [
        path,
        path / "bin",
        path / "numpy.libs",
        path / "scipy.libs",
        path / "onnxruntime" / "capi",
    ]
    return [candidate for candidate in candidates if candidate.is_dir()]


def close_dll_directories() -> None:
    """Dispose retained Windows DLL search handles during orderly shutdown."""
    with _DLL_DIRECTORY_LOCK:
        handles = list(reversed(_DLL_DIRECTORY_HANDLES))
        _DLL_DIRECTORY_HANDLES.clear()
        _DLL_DIRECTORY_PATHS.clear()
    for handle in handles:
        try:
            handle.close()
        except Exception:
            pass


def _configure_portable_pydeps() -> list[str]:
    candidates = _portable_pydeps_candidates(PYDEPS_ROOT)
    added: list[str] = []
    for path in reversed(candidates):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)
            added.append(text)
        for native_dir in _native_dependency_dirs(path):
            _register_dll_directory(native_dir)
    if added:
        current = os.environ.get("PYTHONPATH", "")
        prefix = os.pathsep.join(reversed(added))
        os.environ["PYTHONPATH"] = prefix if PORTABLE_MODE or not current else (
            prefix + os.pathsep + current
        )
    elif PORTABLE_MODE:
        os.environ["PYTHONPATH"] = ""
    return list(reversed(added))


PYDEPS_PATHS = _configure_portable_pydeps()
for _native_root in (DATA_DIR / "bin", DATA_DIR / "runtime" / "bin"):
    _register_dll_directory(_native_root)
atexit.register(close_dll_directories)


# ── Portable binary resolution ───────────────────────────────────────────
# The current WSL app can rely on PATH, but the Windows-portable build needs
# deterministic app-local binaries. Resolve bundled tools first, then PATH.
_BINARY_SEARCH_DIRS = (
    DATA_DIR / "bin",
    DATA_DIR / "runtime" / "bin",
    SCRIPT_DIR / "bin",
    SCRIPT_DIR / "runtime" / "bin",
    SCRIPT_DIR / "vendor" / "bin",
    SCRIPT_DIR / "ffmpeg" / "bin",
)
_BINARY_ENV_VARS = {
    "ffmpeg": ("VME_FFMPEG", "FFMPEG_BINARY"),
    "ffprobe": ("VME_FFPROBE", "FFPROBE_BINARY"),
}
_binary_lock = threading.Lock()
_binary_cache: dict[str, dict] = {}


def _binary_names(name: str) -> list[str]:
    base = Path(str(name or "")).name
    if not base:
        return []
    names = [base]
    if not base.lower().endswith(".exe"):
        if os.name == "nt":
            names.insert(0, f"{base}.exe")
        else:
            names.append(f"{base}.exe")
    out: list[str] = []
    for item in names:
        if item not in out:
            out.append(item)
    return out


def _resolve_candidate(raw: str, name: str) -> Path | None:
    value = str(raw or "").strip().strip('"').strip("'")
    if not value:
        return None
    path = Path(value)
    paths = [path]
    if not path.is_absolute():
        paths.append(SCRIPT_DIR / value)
    for item in paths:
        if item.is_file():
            return item.resolve()
        if not item.is_dir():
            continue
        for exe_name in _binary_names(name):
            candidate = item / exe_name
            if candidate.is_file():
                return candidate.resolve()
    if (not PORTABLE_MODE or ALLOW_SYSTEM_RUNTIME) and not any(
        sep in value for sep in ("/", "\\")
    ):
        found = shutil.which(value)
        if found:
            return Path(found).resolve()
    return None


def _resolve_binary_info_uncached(name: str) -> dict:
    tool = str(name or "").strip().lower()
    if not tool:
        return {
            "name": "",
            "command": "",
            "path": "",
            "source": "missing",
            "available": False,
            "search_dirs": [str(p) for p in _BINARY_SEARCH_DIRS],
        }

    for env_name in (*_BINARY_ENV_VARS.get(tool, ()), f"VME_{tool.upper()}"):
        candidate = _resolve_candidate(os.environ.get(env_name, ""), tool)
        if candidate is not None:
            path = str(candidate)
            return {
                "name": tool,
                "command": path,
                "path": path,
                "source": f"env:{env_name}",
                "available": True,
                "search_dirs": [str(p) for p in _BINARY_SEARCH_DIRS],
            }

    for root in _BINARY_SEARCH_DIRS:
        for exe_name in _binary_names(tool):
            candidate = root / exe_name
            if candidate.is_file():
                path = str(candidate.resolve())
                return {
                    "name": tool,
                    "command": path,
                    "path": path,
                    "source": "app-local",
                    "available": True,
                    "search_dirs": [str(p) for p in _BINARY_SEARCH_DIRS],
                }

    found = shutil.which(tool) if (not PORTABLE_MODE or ALLOW_SYSTEM_RUNTIME) else None
    if found:
        path = str(Path(found).resolve())
        return {
            "name": tool,
            "command": path,
            "path": path,
            "source": "path",
            "available": True,
            "search_dirs": [str(p) for p in _BINARY_SEARCH_DIRS],
        }

    return {
        "name": tool,
        "command": tool,
        "path": "",
        "source": "missing",
        "available": False,
        "search_dirs": [str(p) for p in _BINARY_SEARCH_DIRS],
    }


def resolve_binary_info(name: str, *, refresh: bool = False) -> dict:
    tool = str(name or "").strip().lower()
    with _binary_lock:
        if not refresh and tool in _binary_cache:
            return dict(_binary_cache[tool])
    info = _resolve_binary_info_uncached(tool)
    with _binary_lock:
        _binary_cache[tool] = dict(info)
    return dict(info)


def resolve_binary(name: str, *, refresh: bool = False) -> str:
    return str(resolve_binary_info(name, refresh=refresh).get("command") or name)


def ffmpeg_cmd() -> str:
    return resolve_binary("ffmpeg")


def ffprobe_cmd() -> str:
    return resolve_binary("ffprobe")


def media_binaries_status() -> dict:
    return {
        "ffmpeg": resolve_binary_info("ffmpeg"),
        "ffprobe": resolve_binary_info("ffprobe"),
    }


def portable_runtime_status() -> dict:
    """Describe deterministic runtime selection and machine-level conflicts."""
    declared_app = env_string("VME_APP_DIR", "", max_length=32_000)
    declared_python = env_string("VME_PYTHON", "", max_length=32_000)
    errors = list(_PYDEPS_STATUS.get("errors") or [])
    if PORTABLE_MODE and declared_app:
        try:
            if Path(declared_app).resolve() != SCRIPT_DIR:
                errors.append(f"VME_APP_DIR does not match loaded app: {declared_app}")
        except OSError as exc:
            errors.append(f"VME_APP_DIR is invalid: {exc}")
    if PORTABLE_MODE and declared_python:
        try:
            if Path(declared_python).resolve() != Path(sys.executable).resolve():
                errors.append(f"VME_PYTHON does not match interpreter: {declared_python}")
        except OSError as exc:
            errors.append(f"VME_PYTHON is invalid: {exc}")

    binaries = media_binaries_status()
    if PORTABLE_MODE and not ALLOW_SYSTEM_RUNTIME:
        for name, info in binaries.items():
            if info.get("source") == "path":
                errors.append(f"{name} resolved from host PATH")
            if not info.get("available"):
                errors.append(f"{name} is missing from declared portable assets")

    allowed_roots = [SCRIPT_DIR, DATA_DIR, Path(sys.base_prefix)]
    allowed_roots.extend(Path(item) for item in PYDEPS_PATHS)
    conflicts: list[str] = []
    if PORTABLE_MODE:
        for raw in sys.path:
            if not raw:
                continue
            try:
                candidate = Path(raw).resolve()
            except OSError:
                continue
            allowed = False
            for root in allowed_roots:
                try:
                    candidate.relative_to(root.resolve())
                    allowed = True
                    break
                except (OSError, ValueError):
                    continue
            if not allowed and str(candidate) not in conflicts:
                conflicts.append(str(candidate))
        if conflicts:
            errors.append("sys.path contains paths outside declared app/data/runtime roots")

    return {
        "portable": PORTABLE_MODE,
        "allow_system_runtime": ALLOW_SYSTEM_RUNTIME,
        "ok": not errors,
        "python_tag": runtime_python_tag(),
        "python_executable": str(Path(sys.executable).resolve()),
        "pydeps": dict(_PYDEPS_STATUS),
        "dll_directories": list(_DLL_DIRECTORY_PATHS),
        "binaries": binaries,
        "conflicting_sys_path": conflicts,
        "errors": errors,
    }


# ── Shared media-probe concurrency cap ──────────────────────────
# Caps concurrent media-probe ffmpeg/ffprobe invocations (probe / thumbnail /
# waveform). Without it, dragging 50 clips into the timeline forks 50 ffmpeg
# subprocesses at once, exhausting fds and stalling the UI. Acquired INSIDE
# bridge_tools.probe_video/thumbnail_data_url/waveform_peaks so BOTH the direct
# media routes and the /api/tool/* routes share one limit (audit L9 — the cap
# used to live in bridge.py and the tool routes bypassed it).
MEDIA_PROBE_LIMIT = env_int(
    "VME_MEDIA_PROBE_JOBS",
    min(4, max(2, (os.cpu_count() or 4) // 2)),
    1,
    8,
)
MEDIA_PROBE_SEM = threading.BoundedSemaphore(MEDIA_PROBE_LIMIT)


# ── Logging ─────────────────────────────────────────────────────
# The linbox host captures the start command's stdout+stderr and parses
# some of it as JSON. Any text we emit there (especially lines starting
# with digits like timestamps) triggers "SyntaxError: Unexpected
# non-whitespace character after JSON". So all logs go to a file, not
# stdout/stderr. Tail `logs/bridge.log` to watch in real time.
LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(funcName)-18s | %(message)s"
LOG_FILE = LOG_DIR / "bridge.log"
LOG_MAX_BYTES = env_int("VME_BRIDGE_LOG_MAX_MB", 2, 1, 128) * 1024 * 1024
LOG_BACKUP_COUNT = env_int("VME_BRIDGE_LOG_BACKUPS", 5, 1, 32)
_log_handler = logging.handlers.RotatingFileHandler(
    str(LOG_FILE),
    maxBytes=LOG_MAX_BYTES,
    backupCount=LOG_BACKUP_COUNT,
    encoding="utf-8",
)
_log_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%H:%M:%S"))
install_redacting_filter(_log_handler)
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
log = logging.getLogger("vme")
log.setLevel(env_string(
    "VME_LOG",
    "INFO",
    choices={"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"},
).upper())
for _warning in config_warnings():
    log.warning("configuration fallback: %s", _warning)


# ── Distro identity ─────────────────────────────────────────────
# WSL exports WSL_DISTRO_NAME for processes running inside a distro.
# Fallback derives from the app folder name (linbox convention).
def distro_name() -> str:
    d = os.environ.get("WSL_DISTRO_NAME", "")
    if d:
        return d
    return f"linbox-{SCRIPT_DIR.name}"


_IS_WSL_CACHE: bool | None = None


def is_wsl() -> bool:
    """True when running inside a WSL distro — the single source of truth
    (read once from /proc/version). Consolidates the previously-divergent
    copies that gated on os.name vs sys.platform vs /proc/version. (Audit L34)"""
    global _IS_WSL_CACHE
    if _IS_WSL_CACHE is None:
        try:
            with open("/proc/version") as f:
                _IS_WSL_CACHE = "microsoft" in f.read().lower()
        except OSError:
            _IS_WSL_CACHE = False
    return _IS_WSL_CACHE


# ── Process cleanup ─────────────────────────────────────────────
def kill_child_processes():
    """SIGKILL every ffmpeg/ffprobe in this distro. Safe because the WSL
    distro is dedicated to this app — nothing else runs here.
    Called from /api/shutdown and the SIGTERM signal handler so ffmpeg is
    never left lingering after the bridge exits."""
    if os.name == "nt":
        # pkill/killall don't exist on native Windows — the loop below would
        # just raise FileNotFoundError twice and log noise on every shutdown.
        # Native Windows cleanup is process-owned; WSL/Linux builds continue
        # through the pkill fallback below.
        # (Audit L35)
        return
    for name in ("ffmpeg", "ffprobe"):
        try:
            subprocess.run(["pkill", "-9", "-f", name], timeout=3,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False)
        except FileNotFoundError:
            # pkill not present (rare) — fall back to killall
            try:
                subprocess.run(["killall", "-9", name], timeout=3,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=False)
            except Exception as e:
                log.warning("kill %s: no pkill/killall: %s", name, e)
        except Exception as e:
            log.warning("pkill %s failed: %s", name, e)


# ── Session auth ────────────────────────────────────────────────
SESSION_TOKEN = secrets.token_hex(16)

AUTH_EXEMPT_PATHS = {"/", "/api/live", "/style.css", "/favicon.ico"}
AUTH_EXEMPT_PREFIXES = ("/src/",)


def check_auth(path: str, headers, query: str = "") -> bool:
    if path in AUTH_EXEMPT_PATHS:
        return True
    for p in AUTH_EXEMPT_PREFIXES:
        if path.startswith(p):
            return True
    if headers.get("X-Bridge-Token", "") == SESSION_TOKEN:
        return True
    # <video>, <audio>, <a download>, and navigator.sendBeacon can't send
    # custom headers, so these URL-shaped requests accept the token via ?tok=.
    if query and (path.startswith("/media/") or path.startswith("/exports/")
                  or path == "/api/shutdown"):
        from urllib.parse import parse_qs
        qs = parse_qs(query)
        for v in qs.get("tok", []):
            if v == SESSION_TOKEN:
                return True
    return False


# ── Windows ↔ WSL path conversion ───────────────────────────────
_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
# Reverse mapping for native-Windows dev: a WSL-style /mnt/<drive>/rest path.
_WSL_MNT_RE = re.compile(r"^/mnt/([a-zA-Z])/(.*)$")


def to_wsl_path(p: str) -> str:
    """Translate a stored path to the CURRENT runtime's native form.

    On WSL: E:\\clips\\foo.mp4 → /mnt/e/clips/foo.mp4 (idempotent on WSL paths).
    On native Windows: the reverse — /mnt/e/clips/foo.mp4 → E:\\clips\\foo.mp4 —
    so a project saved inside the packaged WSL build still resolves its media
    when reopened in a native-Windows dev/test run, and vice-versa. (Audit M32)
    """
    if not p:
        return p
    if os.name == "nt":
        # Native-Windows dev/test run. Leave real Windows paths alone, but map
        # a WSL-style /mnt/<drive>/… BACK to a Windows drive path so WSL-saved
        # projects reopen here instead of every clip showing as missing.
        m = _WSL_MNT_RE.match(p)
        if m:
            return f"{m.group(1).upper()}:\\{m.group(2).replace('/', chr(92))}"
        return p
    s = p
    # UNC network paths (\\server\share\… and the extended \\?\UNC\… form) are
    # NOT mounted under /mnt inside WSL. The naive slash-swap below would turn
    # them into a //server/share path that silently doesn't exist ("media not
    # found"), so surface the problem instead of fabricating a dead path.
    if s.lower().startswith("\\\\?\\unc\\") or (
            s.startswith("\\\\") and not s.startswith("\\\\?\\")):
        log.warning("to_wsl_path: UNC/network path is not accessible from WSL: %s", p)
        return p
    # Strip the extended-length prefix (\\?\C:\…) so the drive matcher works.
    if s.startswith("\\\\?\\"):
        s = s[4:]
    m = _WIN_DRIVE_RE.match(s)
    if m:
        drive, rest = m.group(1).lower(), m.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return s.replace("\\", "/")


# ── Media reference registry ────────────────────────────────────
# reference-only import: we hold ref_id → absolute WSL path.
# nothing is copied; the user's original files are read in-place.
_refs_lock = threading.Lock()
_refs: dict[str, str] = {}          # ref_id → abs_path
_refs_meta: dict[str, dict] = {}    # ref_id → {filename, duration, width, height, codec, fps, added}
# Cap so a long edit session can't grow the registry without bound. Each
# entry is small (a path string + a meta dict) but a multi-day session that
# drags hundreds of clips would still accumulate. FIFO eviction by insertion
# order is fine — the frontend re-registers on demand if it needs a stale
# ref back.
_REF_CAP = env_int("VME_REF_CAP", 20_000, 100, 200_000)


def register_ref(path: str, meta: dict | None = None) -> str:
    """Register an absolute path, return a short opaque ref id."""
    ref_id = "ref_" + secrets.token_hex(6)
    storage = sys.modules.get("bridge_storage")
    guard_factory = getattr(storage, "reference_update_guard", None)

    def publish() -> None:
        with _refs_lock:
            if len(_refs) >= _REF_CAP:
                # dict iteration is insertion-ordered; drop the oldest 5%.
                drop_n = max(1, _REF_CAP // 20)
                for old in list(_refs.keys())[:drop_n]:
                    _refs.pop(old, None)
                    _refs_meta.pop(old, None)
            _refs[ref_id] = path
            if meta is not None:
                _refs_meta[ref_id] = dict(meta, added=time.time())

    if guard_factory is None:
        publish()
    else:
        with guard_factory():
            publish()
    return ref_id


def resolve_ref(ref_id: str) -> str | None:
    export_prefix = "vme://exports/"
    if ref_id.startswith(export_prefix):
        # Render responses expose a durable application reference. Resolve it
        # without requiring callers to re-register the app's own export, while
        # keeping the URI strictly filename-only and inside EXPORTS_DIR.
        filename = unquote(ref_id[len(export_prefix):]).strip()
        if not filename or filename in {".", ".."}:
            return None
        if "/" in filename or "\\" in filename or Path(filename).name != filename:
            return None
        candidate = (EXPORTS_DIR / filename).resolve()
        try:
            candidate.relative_to(EXPORTS_DIR.resolve())
        except (OSError, ValueError):
            return None
        return str(candidate) if candidate.is_file() else None
    with _refs_lock:
        path = _refs.get(ref_id)
        if path is not None:
            # LRU touch: move this ref to the most-recent end so register_ref's
            # FIFO eviction drops genuinely-cold refs, not one we're actively
            # using mid-session. (Audit L11)
            _refs[ref_id] = _refs.pop(ref_id)
            if ref_id in _refs_meta:
                _refs_meta[ref_id] = _refs_meta.pop(ref_id)
        return path


def unregister_ref(ref_id: str) -> dict:
    """Remove one media ref from the in-memory registry without deleting files."""
    with _refs_lock:
        path = _refs.pop(ref_id, None)
        meta = _refs_meta.pop(ref_id, None)
    return {
        "ref": ref_id,
        "removed": path is not None,
        "path": path or "",
        "meta": dict(meta) if meta else None,
    }


def list_refs() -> list[dict]:
    with _refs_lock:
        return [dict(_refs_meta.get(rid) or {}, ref=rid, path=path)
                for rid, path in _refs.items()]


# ── Subprocess helper ───────────────────────────────────────────
def run(cmd: list[str], timeout: float = 60, input_bytes: bytes | None = None):
    """Run a command through the shared bounded lifecycle contract.

    stdin is always /dev/null unless input_bytes is supplied. Without this,
    ffmpeg (and other tools that check stdin for interactive keystrokes) block
    forever when the bridge is launched via the linbox exe's WSL invocation
    because the stdin pipe chain never delivers EOF.
    """
    t0 = time.perf_counter()
    try:
        result = run_process(
            cmd,
            timeout=timeout,
            input_bytes=input_bytes,
            owner="bridge-command",
        )
        elapsed = (time.perf_counter() - t0) * 1000
        err = "timeout" if result.timed_out else result.stderr
        log.debug("run [%.0fms] rc=%d %s", elapsed, result.returncode,
                  " ".join(result.command)[:160])
        if result.returncode != 0:
            log.warning("run rc=%d stderr=%s", result.returncode, err[:300])
        return result.stdout, err, result.returncode
    except FileNotFoundError as e:
        log.error("run MISSING: %s", e)
        return "", str(e), -127


# ── ffmpeg probe (cached) ───────────────────────────────────────
# ffmpeg's first invocation per WSL session takes ~5-8s because the OS has
# to mmap all the codec libraries cold. Subsequent calls are ~100ms. We
# cache the result and let a background warmup thread populate the cache
# so the HTTP server can bind instantly at startup.
_ffmpeg_lock = threading.Lock()
_ffmpeg_cache: dict = {"checked": False, "version": ""}


def _probe_ffmpeg_once():
    """Run ffmpeg -version with a generous timeout and fill the cache."""
    out, _, rc = run([ffmpeg_cmd(), "-version"], timeout=30)
    version = ""
    if rc == 0 and out:
        first = out.splitlines()[0]
        if "ffmpeg version" in first:
            version = first
    with _ffmpeg_lock:
        _ffmpeg_cache["checked"] = True
        _ffmpeg_cache["version"] = version


def ffmpeg_version() -> str:
    with _ffmpeg_lock:
        if _ffmpeg_cache["checked"]:
            return _ffmpeg_cache["version"]
    _probe_ffmpeg_once()
    with _ffmpeg_lock:
        return _ffmpeg_cache["version"]


def ffmpeg_version_cached() -> str:
    """Return cached ffmpeg version without starting a subprocess."""
    with _ffmpeg_lock:
        return str(_ffmpeg_cache["version"] or "") if _ffmpeg_cache["checked"] else ""


def have_ffmpeg() -> bool:
    return bool(ffmpeg_version())


def have_ffmpeg_cached() -> bool:
    """Fast availability check for startup/status endpoints."""
    with _ffmpeg_lock:
        if _ffmpeg_cache["checked"]:
            return bool(_ffmpeg_cache["version"])
    return bool(resolve_binary_info("ffmpeg").get("available"))


def warm_ffmpeg_async():
    """Kick off the probe in a daemon thread; don't block startup."""
    threading.Thread(target=_probe_ffmpeg_once, daemon=True).start()


# ── Hardware acceleration detection ─────────────────────────────
# Enumerating ffmpeg encoders is cheap but not enough — h264_nvenc
# can be listed even when the NVIDIA runtime isn't present. We verify
# each candidate with a 1-frame nullsrc test encode.
_caps_lock = threading.Lock()
_caps_cache: dict | None = None

GPU_ENCODER_CANDIDATES = [
    ("h264_nvenc", "NVIDIA NVENC"),
    ("hevc_nvenc", "NVIDIA NVENC (HEVC)"),
    ("h264_qsv",   "Intel QuickSync"),
    ("h264_amf",   "AMD AMF"),
    ("h264_vaapi", "VAAPI"),
]

# Preference order for auto-selection
GPU_PRIORITY = ["h264_nvenc", "h264_qsv", "h264_amf", "h264_vaapi"]


def _list_ffmpeg_encoders() -> set[str]:
    out, _, rc = run([ffmpeg_cmd(), "-hide_banner", "-encoders"], timeout=15)
    if rc != 0:
        return set()
    encoders = set()
    for line in out.splitlines():
        s = line.strip()
        if not s or not s[0].isalpha():
            continue
        # format: " V..... libx264              H.264 / AVC / MPEG-4 AVC..."
        parts = s.split(None, 2)
        if len(parts) >= 2 and (parts[0].startswith("V") or parts[0].startswith("A")):
            encoders.add(parts[1])
    return encoders


def _test_encoder(encoder: str, timeout: float = 20) -> bool:
    """Return True if we can actually encode one frame with this encoder.

    NVENC refuses frames smaller than ~145x48; use 640x480 so the test
    exercises a realistic encode path without false-negative rejecting
    a working GPU."""
    cmd = [ffmpeg_cmd(), "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=c=black:s=640x480:d=0.1:r=30",
           "-frames:v", "1", "-c:v", encoder, "-f", "null", "-"]
    _, err, rc = run(cmd, timeout=timeout)
    if rc == 0:
        return True
    log.info("encoder %s not usable: %s", encoder, (err or "")[:160])
    return False


def _enumerate_nvidia_gpus() -> list[dict]:
    """Return [{index, name}] of NVIDIA GPUs visible via nvidia-smi.
    Empty list if nvidia-smi isn't present or no GPUs detected."""
    out, _, rc = run(["nvidia-smi", "-L"], timeout=5)
    if rc != 0 or not out:
        return []
    gpus = []
    for line in out.splitlines():
        m = re.match(r"GPU (\d+):\s+(.+?)\s+\(UUID", line.strip())
        if m:
            gpus.append({"index": int(m.group(1)), "name": m.group(2).strip()})
    return gpus


def _detect_caps_once():
    cpus = os.cpu_count() or 2
    # Leave headroom for system + our HTTP server + UI.
    # On 4-core boxes reserve 1; on bigger boxes reserve 2.
    reserve = 1 if cpus <= 4 else 2
    recommended_threads = max(1, cpus - reserve)

    encoders = _list_ffmpeg_encoders()
    gpu_encoders = {}
    for enc, label in GPU_ENCODER_CANDIDATES:
        if enc in encoders and _test_encoder(enc):
            gpu_encoders[enc] = label

    best_gpu = None
    for enc in GPU_PRIORITY:
        if enc in gpu_encoders:
            best_gpu = enc
            break

    nvidia_gpus = _enumerate_nvidia_gpus()
    caps = {
        "cpus": cpus,
        "recommended_threads": recommended_threads,
        "encoders": sorted(encoders),
        "gpu_encoders": gpu_encoders,         # {enc: label}
        "best_gpu_encoder": best_gpu,
        "has_gpu": best_gpu is not None,
        "nvidia_gpus": nvidia_gpus,           # [{index, name}]
    }
    log.info("detected caps: cpus=%d threads=%d gpu=%s encoders=%d nvidia=%s",
             cpus, recommended_threads, best_gpu or "none", len(encoders),
             [g["name"] for g in nvidia_gpus] or "none")
    return caps


def detect_caps() -> dict:
    """Detect CPU + GPU encoder capabilities. Cached."""
    global _caps_cache
    with _caps_lock:
        if _caps_cache is not None:
            return dict(_caps_cache)
    caps = _detect_caps_once()
    with _caps_lock:
        _caps_cache = caps
    return dict(caps)


def detect_caps_snapshot() -> dict:
    """Return cached caps, or a non-blocking conservative snapshot."""
    with _caps_lock:
        if _caps_cache is not None:
            caps = dict(_caps_cache)
            caps["detection_pending"] = False
            return caps
    cpus = os.cpu_count() or 2
    reserve = 1 if cpus <= 4 else 2
    return {
        "cpus": cpus,
        "recommended_threads": max(1, cpus - reserve),
        "encoders": [],
        "gpu_encoders": {},
        "best_gpu_encoder": None,
        "has_gpu": False,
        "nvidia_gpus": [],
        "detection_pending": True,
    }


def warm_caps_async():
    threading.Thread(target=detect_caps, daemon=True).start()
