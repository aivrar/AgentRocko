"""Cross-app local discovery registry.

Drop-in module for any local desktop app that wants to be findable by peer
apps on the same machine. Each app publishes a JSON file describing its
endpoints, auth, and PID into a shared OS-standard directory:

    Windows: %LOCALAPPDATA%\\AppHub\\registry\\
    macOS:   ~/Library/Application Support/AppHub/registry/
    Linux:   ~/.local/share/AppHub/registry/

If that location is not writable (e.g. sandboxed), the module falls back to
a per-app directory the caller supplies (typically the app's output/run/).

Public API:
    publish(name, *, endpoints, endpoint_roles=None, auth=None, app_dir=None,
            version=None, runtime=None, health=None, instance_id=None,
            extra=None, fallback_dir=None) -> Path
    unpublish(name, *, fallback_dir=None) -> bool
    read(name, *, fallback_dir=None, check_alive=True) -> dict | None
    list_peers(*, fallback_dir=None, check_alive=True) -> list[dict]
    registry_dir(*, fallback_dir=None) -> Path

A registry entry is considered stale when its PID is no longer running.
Stale entries are filtered out by default and unlinked opportunistically.

Schema v2 keeps the original flattened fields for older readers and adds
endpoint roles/runtime identity. Session tokens live in a separate
process-owned session file; the registry JSON only holds its relative path.

The schema written to each file:
    {
      "schema": "apphub.local-endpoint",
      "schema_version": 2,
      "instance_id": str,
      "name": str,                  # app identifier (filename stem)
      "version": str | None,
      "pid": int,
      "started_at": str,            # ISO 8601 UTC
      "app_dir": str | None,        # absolute path to the app install dir
      "endpoints": dict[str, str],  # named URLs (e.g. "api", "gateway")
      "auth": {                     # optional, omit for unauthenticated apps
        "header": str,              # HTTP header name to send
        "token_file": str
      } | null,
      "extra": dict | None          # any app-specific extension fields
    }
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "publish",
    "unpublish",
    "read",
    "list_peers",
    "wait_for_peer",
    "registry_dir",
    "RegistryError",
]

# Allowed app names: alphanumeric + underscore + hyphen + dot, must start
# with alphanum or underscore, length 1-64. Rejects path separators, control
# chars, leading dots, and Windows reserved patterns.
_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}$")
_INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$")
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class RegistryError(Exception):
    """Raised when the registry cannot be read or written."""


_WSL_LOCALAPPDATA_CACHE: Path | None = None
_WSL_LOCALAPPDATA_CHECKED = False


def _is_wsl() -> bool:
    """Return True when running inside a WSL/WSL2 Linux distro."""
    if sys.platform != "linux":
        return False
    try:
        with open("/proc/version", "r", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except (OSError, UnicodeDecodeError):
        return False


def _wsl_localappdata() -> Path | None:
    """Resolve the Windows host's %LOCALAPPDATA% as a /mnt/c/ path.

    Cached for the lifetime of the process. We invoke cmd.exe inside WSL
    because WSL exposes Windows drives at /mnt/<letter>/ and cmd.exe is
    always on PATH inside WSL2 distros."""
    global _WSL_LOCALAPPDATA_CACHE, _WSL_LOCALAPPDATA_CHECKED
    if _WSL_LOCALAPPDATA_CHECKED:
        return _WSL_LOCALAPPDATA_CACHE
    _WSL_LOCALAPPDATA_CHECKED = True
    try:
        import subprocess
        result = subprocess.run(
            ["cmd.exe", "/c", "echo %LOCALAPPDATA%"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return None
        win_path = result.stdout.strip().rstrip("\r\n")
        if not win_path or win_path == "%LOCALAPPDATA%":
            return None
        # C:\Users\foo\AppData\Local -> /mnt/c/Users/foo/AppData/Local
        if len(win_path) >= 2 and win_path[1] == ":":
            drive = win_path[0].lower()
            rest = win_path[2:].replace("\\", "/").lstrip("/")
            mnt = Path(f"/mnt/{drive}/{rest}")
            _WSL_LOCALAPPDATA_CACHE = mnt
            return mnt
    except (FileNotFoundError, OSError):
        pass
    except Exception:
        pass
    return None


def _system_registry_dir() -> Path | None:
    """Return the OS-standard registry dir, creating it if possible.

    Inside WSL we route to the Windows host's %LOCALAPPDATA%\\AppHub via
    /mnt/c/ so a Windows-side CLI and a WSL-side server can find each other.
    Falls back to the Linux XDG location if the Windows path is unreachable
    (peer apps still inside WSL can find each other that way)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            return None
        path = Path(base) / "AppHub" / "registry"
    elif _is_wsl():
        win_local = _wsl_localappdata()
        if win_local is not None:
            path = win_local / "AppHub" / "registry"
        else:
            xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
            path = Path(xdg) / "AppHub" / "registry"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "AppHub" / "registry"
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(xdg) / "AppHub" / "registry"

    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        return None


def registry_dir(*, fallback_dir: str | os.PathLike | None = None) -> Path:
    """Return the active registry directory.

    An explicit ``VME_DISCOVERY_DIR`` wins so portable apps can keep registry
    and session-token writes on their own volume. Otherwise the OS-standard
    location is tried before ``fallback_dir``. Raises RegistryError if none
    can be created.
    """
    explicit = str(os.environ.get("VME_DISCOVERY_DIR") or "").strip()
    if explicit:
        target = Path(explicit)
        try:
            target.mkdir(parents=True, exist_ok=True)
            return target
        except OSError as exc:
            raise RegistryError(f"Cannot create explicit registry dir {target}: {exc}") from exc
    sysdir = _system_registry_dir()
    if sysdir is not None:
        return sysdir
    if fallback_dir is None:
        raise RegistryError("No writable registry dir; pass fallback_dir.")
    fb = Path(fallback_dir)
    try:
        fb.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise RegistryError(f"Cannot create fallback registry dir {fb}: {e}") from e
    return fb


def _safe_name(name: str) -> str:
    """Reject names that would escape the registry dir or collide on Windows."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise RegistryError(
            f"Invalid registry name: {name!r} "
            "(use alphanumeric, underscore, hyphen, dot; 1-64 chars; "
            "must start with alphanum or underscore)"
        )
    if name.upper() in _WINDOWS_RESERVED:
        raise RegistryError(f"Name conflicts with Windows reserved device: {name!r}")
    return name


def _registry_file(name: str, fallback_dir: str | os.PathLike | None) -> Path:
    return registry_dir(fallback_dir=fallback_dir) / f"{_safe_name(name)}.json"


def _sweep_stale_tmp(directory: Path) -> None:
    """Best-effort cleanup of orphan .tmp files from interrupted writes."""
    try:
        cutoff = time.time() - 3600  # 1h old
        for index, f in enumerate(directory.glob("*.tmp")):
            if index >= 4096:
                break
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _atomic_write_json(path: Path, payload: dict) -> None:
    """Write JSON atomically via temp file + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(value)
        os.replace(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _safe_instance_id(value: str | None) -> str:
    candidate = str(value or "").strip()
    if not candidate:
        return uuid.uuid4().hex
    if not _INSTANCE_RE.match(candidate):
        raise RegistryError(f"Invalid instance_id: {candidate!r}")
    return candidate


def _session_path(registry_file: Path, token_file: object) -> Path | None:
    value = str(token_file or "").strip()
    if not value:
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = registry_file.parent / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to((registry_file.parent / ".sessions").resolve())
    except (OSError, ValueError):
        return None
    return resolved


def _entry_token(data: dict, registry_file: Path) -> str:
    auth = data.get("auth") if isinstance(data.get("auth"), dict) else {}
    legacy = str(auth.get("token") or "")
    if legacy:
        return legacy
    session = _session_path(registry_file, auth.get("token_file"))
    if session is None:
        return ""
    try:
        return session.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _remove_entry_files(path: Path, data: dict | None = None) -> bool:
    payload = data if isinstance(data, dict) else {}
    auth = payload.get("auth") if isinstance(payload.get("auth"), dict) else {}
    session = _session_path(path, auth.get("token_file"))
    try:
        path.unlink()
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError:
        return False
    if session is not None:
        try:
            session.unlink()
        except (FileNotFoundError, OSError):
            pass
    return removed


def _sweep_stale_sessions(directory: Path) -> None:
    """Remove old session files no live registry entry references, bounded."""
    session_root = directory / ".sessions"
    if not session_root.is_dir():
        return
    referenced: set[str] = set()
    try:
        for index, entry in enumerate(directory.glob("*.json")):
            if index >= 256:
                break
            try:
                data = json.loads(entry.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            auth = data.get("auth") if isinstance(data, dict) and isinstance(data.get("auth"), dict) else {}
            session = _session_path(entry, auth.get("token_file"))
            if session is not None:
                referenced.add(str(session).casefold())
        cutoff = time.time() - 3600
        for index, session in enumerate(session_root.glob("*.token")):
            if index >= 4096:
                break
            try:
                if str(session.resolve()).casefold() not in referenced and session.stat().st_mtime < cutoff:
                    session.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    """Return True if PID is currently a live process."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            ERROR_ACCESS_DENIED = 5
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                err = ctypes.get_last_error() or kernel32.GetLastError()
                # ACCESS_DENIED means the PID exists but is owned by another
                # user / privileged process — treat as alive.
                if err == ERROR_ACCESS_DENIED:
                    return True
                # INVALID_PARAMETER (or other) generally means the PID is gone.
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return True  # query failed but process exists
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True  # if we can't tell, don't drop the entry
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # process exists, we just can't signal it
        except OSError:
            return True


def publish(
    name: str,
    *,
    endpoints: dict[str, str],
    endpoint_roles: dict | None = None,
    auth: dict | None = None,
    app_dir: str | os.PathLike | None = None,
    version: str | None = None,
    runtime: dict | None = None,
    health: dict | None = None,
    instance_id: str | None = None,
    extra: dict | None = None,
    fallback_dir: str | os.PathLike | None = None,
) -> Path:
    """Publish this app's registry entry. Returns the file path.

    Args:
        name: Stable app identifier (e.g. "tts_server", "orchestrator").
        endpoints: Named URLs the app exposes, e.g. {"api": "http://...", "gateway": "..."}.
        endpoint_roles: Schema-v2 primary/loopback/WSL/LAN role map.
        auth: Optional auth metadata. A token is moved to an ephemeral session
            file instead of being stored in the persistent registry JSON.
        app_dir: Filesystem path where the app is installed.
        version: App version string.
        extra: Any extra app-specific fields.
        fallback_dir: Where to write if %LOCALAPPDATA% is unavailable.
    """
    if not isinstance(endpoints, dict) or not endpoints:
        raise RegistryError("endpoints must be a non-empty dict")

    path = _registry_file(name, fallback_dir)
    instance = _safe_instance_id(instance_id)
    old_session: Path | None = None
    try:
        old_data = json.loads(path.read_text(encoding="utf-8"))
        old_auth = old_data.get("auth") if isinstance(old_data.get("auth"), dict) else {}
        old_session = _session_path(path, old_auth.get("token_file"))
    except (FileNotFoundError, OSError, json.JSONDecodeError, AttributeError):
        pass
    auth_payload = dict(auth) if auth else None
    new_session: Path | None = None
    if auth_payload:
        token = str(auth_payload.pop("token", "") or "")
        if token:
            relative = Path(".sessions") / (
                f"{_safe_name(name)}-{os.getpid()}-{instance}.token"
            )
            new_session = path.parent / relative
            _atomic_write_text(new_session, token)
            auth_payload["token_file"] = relative.as_posix()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "schema": "apphub.local-endpoint",
        "schema_version": 2,
        "instance_id": instance,
        "name": _safe_name(name),
        "version": version,
        "pid": os.getpid(),
        "started_at": now,
        "updated_at": now,
        "app_dir": str(Path(app_dir).resolve()) if app_dir else None,
        "endpoints": {str(k): str(v) for k, v in endpoints.items()},
        "endpoint_roles": dict(endpoint_roles) if endpoint_roles else None,
        "runtime": dict(runtime) if runtime else None,
        "health": dict(health) if health else None,
        "auth": auth_payload,
        "extra": dict(extra) if extra else None,
    }
    _sweep_stale_tmp(path.parent)
    _sweep_stale_sessions(path.parent)
    try:
        _atomic_write_json(path, payload)
    except Exception:
        if new_session is not None:
            try:
                new_session.unlink()
            except OSError:
                pass
        raise
    if old_session is not None and old_session != new_session:
        try:
            old_session.unlink()
        except OSError:
            pass
    try:
        if sys.platform != "win32":
            os.chmod(path, 0o600)  # local runtime metadata is process-owned
    except OSError:
        pass
    return path


def unpublish(
    name: str,
    *,
    fallback_dir: str | os.PathLike | None = None,
    expected_pid: int | None = None,
    expected_token: str | None = None,
    expected_instance_id: str | None = None,
) -> bool:
    """Remove this app's registry entry. Returns True if a file was removed.

    Expected identity fields protect against a stale instance erasing the
    registry entry that a newer instance already published.
    """
    try:
        path = _registry_file(name, fallback_dir)
    except RegistryError:
        return False
    try:
        data: dict = {}
        if expected_pid is not None or expected_token is not None or expected_instance_id is not None:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, OSError):
                return False
            if expected_pid is not None and data.get("pid") != expected_pid:
                return False
            if expected_instance_id is not None and data.get("instance_id") != expected_instance_id:
                return False
            if expected_token is not None:
                if _entry_token(data, path) != expected_token:
                    return False
        elif path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
        return _remove_entry_files(path, data)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _read_one(path: Path, *, check_alive: bool) -> dict | None:
    """Read one registry file. Returns None if missing, corrupt, or stale."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if check_alive and (not isinstance(pid, int) or not _pid_alive(pid)):
        # Stale entry — opportunistically clean it up but don't fail if we can't
        _remove_entry_files(path, data)
        return None
    # Annotate with the file path so callers can locate it
    data["_file"] = str(path)
    return data


def read(
    name: str,
    *,
    fallback_dir: str | os.PathLike | None = None,
    check_alive: bool = True,
) -> dict | None:
    """Read a single peer's registry entry by name.

    Returns the entry dict (with extra "_file" key for the source path), or
    None if the peer is not running / not registered.
    """
    try:
        path = _registry_file(name, fallback_dir)
    except RegistryError:
        return None
    return _read_one(path, check_alive=check_alive)


def list_peers(
    *,
    fallback_dir: str | os.PathLike | None = None,
    check_alive: bool = True,
) -> list[dict]:
    """List every live peer in the registry."""
    try:
        d = registry_dir(fallback_dir=fallback_dir)
    except RegistryError:
        return []
    _sweep_stale_sessions(d)
    peers: list[dict] = []
    for p in sorted(d.glob("*.json"))[:256]:
        entry = _read_one(p, check_alive=check_alive)
        if entry:
            peers.append(entry)
    return peers


# Convenience: a wait helper (kept tiny, no asyncio dependency)
def wait_for_peer(
    name: str,
    timeout: float = 30.0,
    interval: float = 0.5,
    *,
    fallback_dir: str | os.PathLike | None = None,
) -> dict | None:
    """Block until a peer with the given name appears or timeout elapses."""
    deadline = time.monotonic() + timeout
    while True:
        entry = read(name, fallback_dir=fallback_dir)
        if entry is not None:
            return entry
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)
