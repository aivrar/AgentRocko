"""Self-contained Rocko Apps v1 host: registry, isolated SQLite, Canvas assets, GitHub, and invoke."""
from __future__ import annotations

from dataclasses import dataclass, field
import base64
import errno
import hashlib
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .git_attribution_filter import strip_ai_contributor_trailers
from .process_identity import observe_process_identity
from .product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactIntegrityError,
    ProductArtifactStore,
)
from .rocko_apps_contracts import (
    APP_ID_PATTERN,
    DEFAULT_GITHUB_TOPIC,
    MAX_ARCHIVE_COMPRESSED_BYTES,
    PRINTABLE_CONTROL_PATTERN,
    PRIVATE_TOP_LEVEL_DIRS,
    WINDOWS_RESERVED_NAMES,
    RockoAppError,
    RockoAppManifest,
    RockoAppToolSpec,
    collect_distributable_files,
    compute_directory_digest,
    extract_safe_archive,
    load_manifest_file,
    parse_github_app_url,
    scan_distributable_files_for_secrets,
    validate_manifest_dict,
    validate_safe_relative_path,
    validate_tool_arguments,
)
from .rocko_apps_venv import RockoAppsRuntimeResolver

MAX_PUBLIC_ASSET_BYTES = 2 * 1024 * 1024
MAX_PROMOTE_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_INVOKE_STDOUT_BYTES = 40_960
MAX_INVOKE_STDERR_BYTES = 16_384
DEFAULT_INVOKE_TIMEOUT_S = 30.0
DEFAULT_BACKGROUND_JOB_TIMEOUT_S = 3600.0
MAX_BACKGROUND_JOB_TIMEOUT_S = 86_400.0
MAX_CONCURRENT_APP_JOBS = 8
MAX_JOB_LOG_BYTES = 256 * 1024
MAX_JOB_LINE_BYTES = 2 * 1024 * 1024
MAX_JOB_RESULT_BYTES = 1024 * 1024
PLAN_TTL_SECONDS = 900
_SQLITE_CONNECT_TIMEOUT_S = 30.0
_SQLITE_BUSY_TIMEOUT_MS = 30_000
_SQLITE_BUSY_RETRIES = 4
_SQLITE_BUSY_BACKOFF_S = 0.1
_BROKER_RELEASE_BUSY_RETRIES = 5
_BROKER_RELEASE_BUSY_BACKOFF_S = 0.15
_SAFE_MIME_TYPE_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,63}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,127}\Z"
)
_FORBIDDEN_PROMOTE_MIME_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/javascript",
        "application/javascript",
    }
)
_FORBIDDEN_PROMOTE_EXTENSIONS = (
    ".sqlite",
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".sqlite3-journal",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite-journal",
    ".db",
    ".db-wal",
    ".db-shm",
    ".db-journal",
    ".key",
    ".pem",
)
logger = logging.getLogger(__name__)
PROMOTABLE_ARTIFACT_MEDIA_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mid": "audio/midi",
    ".midi": "audio/midi",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".obj": "model/obj",
    ".stl": "model/stl",
    ".zip": "application/zip",
    ".json": "application/json",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
}
ALLOWED_ASSET_EXTENSIONS: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
}
ALLOWED_GITHUB_DOWNLOAD_HOSTS = frozenset(
    {"github.com", "api.github.com", "codeload.github.com"}
)
_BROKER_ADMIT_BUSY_RETRIES = 3
_BROKER_ADMIT_BUSY_BACKOFF_S = 0.2


def _tool_requires_gpu(
    manifest: RockoAppManifest,
    tool_spec: RockoAppToolSpec,
) -> bool:
    """Return True when invoking this specific tool needs a GPU lease.

    Apps that declare explicit per-tool ``"gpu.use"`` permissions only reserve
    a GPU for those tools, leaving read-only/CPU tools unblocked. Legacy
    manifests that set ``resources.gpu = true`` without declaring ``"gpu.use"``
    on any individual tool retain app-wide GPU reservation.
    """
    if "gpu.use" in tool_spec.permissions:
        return True
    if any("gpu.use" in t.permissions for t in manifest.tools):
        return False
    return bool(manifest.resources and manifest.resources.gpu)


class _AllowedHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_GITHUB_DOWNLOAD_HOSTS:
            raise RockoAppError(
                "apps.unsafe_source",
                f"Blocked redirect to untrusted host: {parsed.hostname}",
                status=400,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _bundled_apps_dir() -> Path:
    return Path(__file__).resolve().parent / "bundled_apps"


_HEAVY_RUNTIME_DIRS = frozenset({
    ".venv",
    "venv",
    "runtime",
    "node_modules",
    "__pycache__",
    ".git",
    "models",
    "cache",
})


def _valid_installed_size_bytes(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _dir_mtime_ns(path: Path) -> int | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode):
        return None
    return st.st_mtime_ns


def _directory_size_bytes(
    root: Path,
    *,
    exclude_dirs: frozenset[str] = frozenset(),
    max_entries: int | None = None,
) -> int:
    total = 0
    if not root.exists():
        return 0
    stack = [os.fspath(root)]
    seen = 0
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if max_entries is not None and seen >= max_entries:
                        return total
                    seen += 1
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in exclude_dirs:
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _connect_app_sqlite(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path), timeout=_SQLITE_CONNECT_TIMEOUT_S)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(f"PRAGMA busy_timeout={_SQLITE_BUSY_TIMEOUT_MS}")
    return con


def _is_sqlite_busy_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _normalize_tree_permissions(root: Path, *, _force_posix: bool = False) -> None:
    """Normalize app directory/file permissions (0o755 dirs, 0o755 programs, 0o644 other files, never 0o777).

    A file is a program when it lies under any ``bin`` directory or its owner could already run it. The app's
    top-level ``data`` directory holds user and runtime data (installed environments included) and is left alone.
    """
    if (os.name == "nt" and not _force_posix) or not root.exists():
        return
    try:
        st_root = os.lstat(root)
        if stat.S_ISDIR(st_root.st_mode) and not stat.S_ISLNK(st_root.st_mode):
            os.chmod(root, 0o755)
    except OSError:
        pass
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        cur_dir = Path(dirpath)
        if cur_dir == root and "data" in dirnames:
            dirnames.remove("data")
        in_bin = "bin" in cur_dir.relative_to(root).parts
        for dname in dirnames:
            dpath = cur_dir / dname
            try:
                st = os.lstat(dpath)
                if not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode):
                    os.chmod(dpath, 0o755)
            except OSError:
                pass
        for fname in filenames:
            fpath = cur_dir / fname
            try:
                st = os.lstat(fpath)
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    continue
                target_mode = 0o755 if in_bin or st.st_mode & stat.S_IXUSR else 0o644
                os.chmod(fpath, target_mode)
            except OSError:
                pass


def _read_linux_boot_id() -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        raw = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip().lower()
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", raw):
            return raw
    except (OSError, UnicodeDecodeError):
        pass
    return None


def _read_linux_proc_starttime(pid: int) -> str | None:
    if not sys.platform.startswith("linux") or pid <= 0:
        return None
    try:
        raw = (Path("/proc") / str(pid) / "stat").read_bytes()
    except OSError:
        return None
    boundary = raw.rfind(b") ")
    if boundary < 1:
        return None
    fields = raw[boundary + 2 :].split()
    if len(fields) <= 19 or not fields[19].isdigit():
        return None
    return fields[19].decode("ascii")


def _capture_pid_identity(pid: int) -> tuple[str | None, str | None, str | None]:
    """Return (pid_start_token, pid_starttime, pid_boot_id) for safe cross-restart PID matching."""
    token: str | None = None
    try:
        obs = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
        if obs.state == "running" and obs.process_start_token:
            token = obs.process_start_token
    except Exception:
        pass
    starttime = _read_linux_proc_starttime(pid)
    boot_id = _read_linux_boot_id()
    return token, starttime, boot_id


def _live_pid_matches_persisted(
    pid: int,
    *,
    pid_start_token: str | None,
    pid_starttime: str | None,
    pid_boot_id: str | None,
) -> bool:
    """Return True ONLY when live PID matches persisted process identity (never kill recycled PIDs)."""
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if not pid_start_token and not (pid_starttime and pid_boot_id):
        return False
    if os.name != "nt":
        try:
            if os.getpgid(pid) == os.getpgid(os.getpid()):
                return False
        except OSError:
            return False
    if sys.platform.startswith("linux") and (pid_starttime or pid_boot_id):
        live_boot = _read_linux_boot_id()
        live_start = _read_linux_proc_starttime(pid)
        if not pid_starttime or not pid_boot_id:
            return False
        if live_boot != pid_boot_id or live_start != pid_starttime:
            return False
        if pid_start_token:
            try:
                obs = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
                return obs.state == "running" and obs.process_start_token == pid_start_token
            except Exception:
                return False
        return True
    if pid_start_token:
        try:
            obs = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
            return obs.state == "running" and obs.process_start_token == pid_start_token
        except Exception:
            return False
    return False


def _init_app_sqlite(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = _connect_app_sqlite(db_path)
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS app_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                state_json TEXT NOT NULL,
                state_revision INTEGER NOT NULL DEFAULT 1,
                updated_at_ns INTEGER NOT NULL,
                last_actor_kind TEXT NOT NULL DEFAULT 'system',
                last_actor_id TEXT NOT NULL DEFAULT 'host',
                last_actor_label TEXT NOT NULL DEFAULT 'Host',
                last_tool TEXT NOT NULL DEFAULT ''
            )
            """
        )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS app_activity (
                revision INTEGER PRIMARY KEY,
                occurred_at_ns INTEGER NOT NULL,
                actor_kind TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                actor_label TEXT NOT NULL,
                tool TEXT NOT NULL,
                summary TEXT NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS app_jobs (
                job_id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                status TEXT NOT NULL,
                actor_json TEXT NOT NULL,
                progress_pct REAL NOT NULL DEFAULT 0.0,
                progress_message TEXT NOT NULL DEFAULT '',
                gpu_device TEXT,
                gpu_lease_id TEXT,
                timeout_seconds REAL NOT NULL,
                started_at_ns INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL,
                completed_at_ns INTEGER,
                result_json TEXT,
                error_json TEXT,
                pid INTEGER,
                pid_start_token TEXT,
                pid_starttime TEXT,
                pid_boot_id TEXT
            )
            """
        )
        row = con.execute("SELECT id FROM app_state WHERE id = 1").fetchone()
        if row is None:
            con.execute(
                """
                INSERT INTO app_state (
                    id, state_json, state_revision, updated_at_ns,
                    last_actor_kind, last_actor_id, last_actor_label, last_tool
                ) VALUES (1, '{}', 1, ?, 'system', 'host', 'Host', 'init')
                """,
                (time.time_ns(),),
            )
        con.commit()
    finally:
        con.close()


def _read_app_state(db_path: Path) -> dict[str, Any]:
    if not db_path.is_file():
        _init_app_sqlite(db_path)
    con = _connect_app_sqlite(db_path)
    try:
        con.execute("BEGIN")
        return _app_state_snapshot(con)
    finally:
        con.close()


def _app_state_snapshot(con: sqlite3.Connection) -> dict[str, Any]:
    row = con.execute(
        """
        SELECT state_json, state_revision, updated_at_ns,
               last_actor_kind, last_actor_id, last_actor_label, last_tool
        FROM app_state WHERE id = 1
        """
    ).fetchone()
    recent = con.execute(
        """
        SELECT revision, occurred_at_ns, actor_kind, actor_id, actor_label, tool, summary
        FROM app_activity ORDER BY revision DESC LIMIT 10
        """
    ).fetchall()
    if row is None:
        return {
            "state": {},
            "state_revision": 1,
            "updated_at_ns": 0,
            "last_actor": {"kind": "system", "id": "host", "label": "Host"},
            "last_tool": "",
            "recent_activity": [],
        }
    try:
        parsed_state = json.loads(row[0])
    except Exception:
        parsed_state = {}
    return {
        "state": parsed_state if isinstance(parsed_state, dict) else {},
        "state_revision": int(row[1]),
        "updated_at_ns": int(row[2]),
        "last_actor": {"kind": row[3], "id": row[4], "label": row[5]},
        "last_tool": row[6],
        "recent_activity": [
            {
                "revision": int(r[0]),
                "occurred_at_ns": int(r[1]),
                "actor": {"kind": r[2], "id": r[3], "label": r[4]},
                "tool": r[5],
                "summary": r[6],
            }
            for r in recent
        ],
    }


def _thaw_json_value(value: Any) -> Any:
    """Convert frozen MappingProxyType / tuple payloads from ApplicationServiceRegistry to JSON-native types."""
    if isinstance(value, Mapping):
        return {str(k): _thaw_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_json_value(item) for item in value]
    return value


def _mutate_app_state(
    db_path: Path,
    *,
    new_state: dict[str, Any],
    actor: Mapping[str, str],
    tool: str,
    summary: str,
    expected_revision: int | None = None,
    merge: bool = False,
) -> dict[str, Any]:
    if not db_path.is_file():
        _init_app_sqlite(db_path)
    now_ns = time.time_ns()
    con = _connect_app_sqlite(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT state_revision, state_json, last_actor_kind, last_actor_id, last_actor_label FROM app_state WHERE id = 1"
        ).fetchone()
        current_rev = int(row[0]) if row else 1
        if expected_revision is not None and current_rev != expected_revision:
            try:
                latest_state = json.loads(row[1]) if row else {}
            except Exception:
                latest_state = {}
            con.rollback()
            raise RockoAppError(
                "apps.revision_conflict",
                f"State revision changed ({current_rev} != {expected_revision})",
                status=409,
                details={
                    "current_revision": current_rev,
                    "latest_state": latest_state,
                    "actor": {
                        "kind": row[2] if row else "system",
                        "id": row[3] if row else "host",
                        "label": row[4] if row else "Host",
                    },
                },
            )
        if merge:
            try:
                current_state = json.loads(row[1]) if row else {}
            except ValueError:
                current_state = {}
            if isinstance(current_state, dict):
                new_state = {**current_state, **new_state}
        encoded = json.dumps(_thaw_json_value(new_state), separators=(",", ":"), ensure_ascii=False)
        if len(encoded.encode("utf-8")) > 256 * 1024:
            raise RockoAppError("apps.too_large", "App state document exceeds 256 KiB limit", status=413)
        next_rev = current_rev + 1
        akind = str(actor.get("kind") or "human")
        aid = str(actor.get("id") or "local")
        alabel = str(actor.get("label") or "You")
        con.execute(
            """
            UPDATE app_state
            SET state_json = ?, state_revision = ?, updated_at_ns = ?,
                last_actor_kind = ?, last_actor_id = ?, last_actor_label = ?, last_tool = ?
            WHERE id = 1
            """,
            (encoded, next_rev, now_ns, akind, aid, alabel, tool),
        )
        # Non-state calls also append activity. Allocate its sequence under the writer lock.
        con.execute(
            """
            INSERT INTO app_activity (revision, occurred_at_ns, actor_kind, actor_id, actor_label, tool, summary)
            VALUES (MAX(?, COALESCE((SELECT MAX(revision) FROM app_activity), 1) + 1), ?, ?, ?, ?, ?, ?)
            """,
            (next_rev, now_ns, akind, aid, alabel, tool, summary[:240]),
        )
        updated = _app_state_snapshot(con)
        con.commit()
        return updated
    finally:
        con.close()


def _popen_isolated_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _terminate_pid_group(pid: int, *, wait_proc: subprocess.Popen[bytes] | None = None, grace_s: float = 3.0) -> None:
    """Terminate an app tool process and its entire process group cleanly."""
    if os.name != "nt":
        try:
            pgid = os.getpgid(pid)
        except (ProcessLookupError, PermissionError, OSError):
            pgid = pid
        try:
            own_pgrp = os.getpgrp()
        except OSError:
            own_pgrp = -1
        can_killpg = pgid > 0 and pgid != own_pgrp
        if can_killpg:
            try:
                os.killpg(pgid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                if wait_proc is not None:
                    try:
                        wait_proc.terminate()
                    except Exception:
                        pass
        elif wait_proc is not None:
            try:
                wait_proc.terminate()
            except Exception:
                pass
        if wait_proc is not None:
            leader_exited = False
            try:
                wait_proc.wait(timeout=grace_s)
                leader_exited = True
            except subprocess.TimeoutExpired:
                pass
            if leader_exited and can_killpg:
                deadline = time.monotonic() + min(grace_s, 0.25)
                while time.monotonic() < deadline:
                    try:
                        os.killpg(pgid, 0)
                    except (ProcessLookupError, PermissionError, OSError):
                        break
                    time.sleep(0.05)
        elif can_killpg:
            deadline = time.monotonic() + min(grace_s, 1.5)
            while time.monotonic() < deadline:
                try:
                    os.killpg(pgid, 0)
                except (ProcessLookupError, PermissionError, OSError):
                    break
                time.sleep(0.05)
        if can_killpg:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                if wait_proc is not None:
                    try:
                        wait_proc.kill()
                    except Exception:
                        pass
        elif wait_proc is not None:
            try:
                wait_proc.kill()
            except Exception:
                pass
        if wait_proc is not None:
            try:
                wait_proc.wait(timeout=2.0)
            except Exception:
                pass
    else:
        if wait_proc is not None:
            try:
                wait_proc.terminate()
                try:
                    wait_proc.wait(timeout=grace_s)
                except subprocess.TimeoutExpired:
                    wait_proc.kill()
                    wait_proc.wait(timeout=2.0)
            except Exception:
                pass
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _extract_inner_tool_failure(result: Any) -> tuple[str, str] | None:
    """Return (code, message) if an app tool returned ok=False inside its payload."""
    if not isinstance(result, Mapping) or result.get("ok") is not False:
        return None
    err = result.get("error")
    if isinstance(err, Mapping):
        code = str(err.get("code") or "apps.tool_error")
        msg = str(err.get("message") or result.get("message") or "App tool returned ok=False")
        return code, msg[:500]
    if isinstance(err, str) and err.strip():
        return "apps.tool_error", err.strip()[:500]
    msg = str(result.get("message") or result.get("reason") or "App tool returned ok=False")
    return "apps.tool_error", msg[:500]


def _record_app_activity(
    db_path: Path,
    *,
    actor: Mapping[str, str],
    tool: str,
    summary: str,
) -> None:
    if not db_path.is_file():
        return
    now_ns = time.time_ns()
    con = _connect_app_sqlite(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT MAX(revision) FROM app_activity").fetchone()
        next_rev = (int(row[0]) if row and row[0] is not None else 1) + 1
        con.execute(
            """
            INSERT INTO app_activity (revision, occurred_at_ns, actor_kind, actor_id, actor_label, tool, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                next_rev,
                now_ns,
                str(actor.get("kind") or "human"),
                str(actor.get("id") or "local"),
                str(actor.get("label") or "You"),
                tool,
                summary[:240],
            ),
        )
        con.commit()
    except sqlite3.Error as exc:
        logger.warning("Failed to record Rocko App activity for %s: %s", tool, exc)
        try:
            con.rollback()
        except Exception:
            pass
    finally:
        con.close()


def _ensure_jobs_table(con: sqlite3.Connection) -> None:
    columns = {"pid": "INTEGER", "pid_start_token": "TEXT", "pid_starttime": "TEXT", "pid_boot_id": "TEXT"}
    existing = {row[1] for row in con.execute("PRAGMA table_info(app_jobs)")}
    if columns.keys() <= existing:
        return
    con.execute("BEGIN IMMEDIATE")
    with con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS app_jobs (
                job_id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                status TEXT NOT NULL,
                actor_json TEXT NOT NULL,
                progress_pct REAL NOT NULL DEFAULT 0.0,
                progress_message TEXT NOT NULL DEFAULT '',
                gpu_device TEXT,
                gpu_lease_id TEXT,
                timeout_seconds REAL NOT NULL,
                started_at_ns INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL,
                completed_at_ns INTEGER,
                result_json TEXT,
                error_json TEXT,
                pid INTEGER,
                pid_start_token TEXT,
                pid_starttime TEXT,
                pid_boot_id TEXT
            )
            """
        )
        # Another host may have upgraded the table while we waited for this lock.
        existing = {row[1] for row in con.execute("PRAGMA table_info(app_jobs)")}
        for name, sql_type in columns.items():
            if name not in existing:
                con.execute(f"ALTER TABLE app_jobs ADD COLUMN {name} {sql_type}")


def _job_row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    try:
        actor = json.loads(row[3]) if row[3] else {}
    except Exception:
        actor = {}
    try:
        result = json.loads(row[12]) if row[12] is not None else None
    except Exception:
        result = None
    try:
        error = json.loads(row[13]) if row[13] is not None else None
    except Exception:
        error = None
    return {
        "job_id": row[0],
        "tool": row[1],
        "status": row[2],
        "actor": actor,
        "progress_pct": float(row[4] or 0.0),
        "progress_message": str(row[5] or ""),
        "gpu_device": row[6],
        "gpu_lease_id": row[7],
        "timeout_seconds": float(row[8] or DEFAULT_BACKGROUND_JOB_TIMEOUT_S),
        "started_at_ns": int(row[9]),
        "updated_at_ns": int(row[10]),
        "completed_at_ns": int(row[11]) if row[11] is not None else None,
        "result": result,
        "error": error,
    }


def _create_job_row(
    db_path: Path,
    *,
    job_id: str,
    tool: str,
    actor: Mapping[str, str],
    gpu_device: str | None,
    gpu_lease_id: str | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    if not db_path.is_file():
        _init_app_sqlite(db_path)
    now_ns = time.time_ns()
    for attempt in range(_SQLITE_BUSY_RETRIES):
        con = _connect_app_sqlite(db_path)
        try:
            _ensure_jobs_table(con)
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                """
                INSERT INTO app_jobs (
                    job_id, tool, status, actor_json, progress_pct, progress_message,
                    gpu_device, gpu_lease_id, timeout_seconds, started_at_ns, updated_at_ns
                ) VALUES (?, ?, 'running', ?, 0.0, 'Starting...', ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    tool,
                    json.dumps(dict(actor), separators=(",", ":")),
                    gpu_device,
                    gpu_lease_id,
                    float(timeout_seconds),
                    now_ns,
                    now_ns,
                ),
            )
            con.commit()
            row = con.execute(
                """
                SELECT job_id, tool, status, actor_json, progress_pct, progress_message,
                       gpu_device, gpu_lease_id, timeout_seconds, started_at_ns, updated_at_ns,
                       completed_at_ns, result_json, error_json
                FROM app_jobs WHERE job_id = ?
                """,
                (job_id,),
            ).fetchone()
            assert row is not None
            return _job_row_to_dict(row)
        except sqlite3.OperationalError as exc:
            try:
                con.rollback()
            except Exception:
                pass
            if _is_sqlite_busy_error(exc) and attempt + 1 < _SQLITE_BUSY_RETRIES:
                time.sleep(_SQLITE_BUSY_BACKOFF_S * (attempt + 1))
                continue
            raise
        finally:
            con.close()
    raise sqlite3.OperationalError("database is locked")


def _update_job_row(
    db_path: Path,
    job_id: str,
    *,
    status: str | None = None,
    progress_pct: float | None = None,
    progress_message: str | None = None,
    completed: bool = False,
    result: Any = None,
    set_result: bool = False,
    error: Mapping[str, Any] | None = None,
    pid: int | None = None,
    pid_start_token: str | None = None,
    pid_starttime: str | None = None,
    pid_boot_id: str | None = None,
    only_active: bool = False,
) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    now_ns = time.time_ns()
    sets = ["updated_at_ns = ?"]
    vals: list[Any] = [now_ns]
    if status is not None:
        sets.append("status = ?")
        vals.append(status)
    if progress_pct is not None:
        sets.append("progress_pct = ?")
        vals.append(max(0.0, min(100.0, float(progress_pct))))
    if progress_message is not None:
        sets.append("progress_message = ?")
        vals.append(str(progress_message)[:240])
    if completed:
        sets.append("completed_at_ns = ?")
        vals.append(now_ns)
    if set_result:
        encoded_result = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        if len(encoded_result.encode("utf-8")) > MAX_JOB_RESULT_BYTES:
            encoded_result = json.dumps(
                {"truncated": True, "reason": "Job result exceeded 1 MiB limit"},
                separators=(",", ":"),
            )
        sets.append("result_json = ?")
        vals.append(encoded_result)
    if error is not None:
        sets.append("error_json = ?")
        vals.append(json.dumps(dict(error), separators=(",", ":"), ensure_ascii=False))
    if pid is not None:
        sets.append("pid = ?")
        vals.append(int(pid))
    if pid_start_token is not None:
        sets.append("pid_start_token = ?")
        vals.append(str(pid_start_token))
    if pid_starttime is not None:
        sets.append("pid_starttime = ?")
        vals.append(str(pid_starttime))
    if pid_boot_id is not None:
        sets.append("pid_boot_id = ?")
        vals.append(str(pid_boot_id))
    vals.append(job_id)
    for attempt in range(_SQLITE_BUSY_RETRIES):
        con = _connect_app_sqlite(db_path)
        try:
            _ensure_jobs_table(con)
            con.execute("BEGIN IMMEDIATE")
            if only_active:
                con.execute(
                    f"UPDATE app_jobs SET {', '.join(sets)} WHERE job_id = ? AND status IN ('queued', 'running')",
                    vals,
                )
            else:
                con.execute(f"UPDATE app_jobs SET {', '.join(sets)} WHERE job_id = ?", vals)
            con.commit()
            row = con.execute(
                """
                SELECT job_id, tool, status, actor_json, progress_pct, progress_message,
                       gpu_device, gpu_lease_id, timeout_seconds, started_at_ns, updated_at_ns,
                       completed_at_ns, result_json, error_json
                FROM app_jobs WHERE job_id = ?
                """,
                (job_id,),
            ).fetchone()
            return _job_row_to_dict(row) if row is not None else None
        except sqlite3.OperationalError as exc:
            try:
                con.rollback()
            except Exception:
                pass
            if _is_sqlite_busy_error(exc) and attempt + 1 < _SQLITE_BUSY_RETRIES:
                time.sleep(_SQLITE_BUSY_BACKOFF_S * (attempt + 1))
                continue
            raise
        finally:
            con.close()
    return None


def _read_job_row(db_path: Path, job_id: str) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    con = _connect_app_sqlite(db_path)
    try:
        _ensure_jobs_table(con)
        row = con.execute(
            """
            SELECT job_id, tool, status, actor_json, progress_pct, progress_message,
                   gpu_device, gpu_lease_id, timeout_seconds, started_at_ns, updated_at_ns,
                   completed_at_ns, result_json, error_json
            FROM app_jobs WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()
    finally:
        con.close()
    return _job_row_to_dict(row) if row is not None else None


def _list_job_rows(db_path: Path, limit: int = 25) -> list[dict[str, Any]]:
    if not db_path.is_file():
        return []
    safe_limit = max(1, min(100, int(limit)))
    con = _connect_app_sqlite(db_path)
    try:
        _ensure_jobs_table(con)
        rows = con.execute(
            """
            SELECT job_id, tool, status, actor_json, progress_pct, progress_message,
                   gpu_device, gpu_lease_id, timeout_seconds, started_at_ns, updated_at_ns,
                   completed_at_ns, result_json, error_json
            FROM app_jobs ORDER BY started_at_ns DESC LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    finally:
        con.close()
    return [_job_row_to_dict(r) for r in rows]


@dataclass
class _RunningJobHandle:
    app_id: str
    job_id: str
    db_path: Path
    cancel_event: threading.Event
    proc: subprocess.Popen[bytes] | None = None
    gpu_lease_id: str | None = None
    thread: threading.Thread | None = None
    proc_lock: threading.Lock = field(default_factory=threading.Lock)
    state_lock: threading.Lock = field(default_factory=threading.Lock)
    finalized: bool = False


@dataclass
class _StagedPlan:
    plan_id: str
    app_id: str
    principal_id: str
    source_kind: str
    source_label: str
    source_commit: str | None
    staging_dir: Path
    manifest: RockoAppManifest
    content_sha256: str
    download_bytes: int | None
    component_resolution: dict[str, Any]
    created_at: float
    expires_at: float


def _validate_promote_relative_path(raw_path: Any) -> tuple[str, tuple[str, ...]]:
    """Strictly validate that relative_path is a clean POSIX path beneath data/."""
    if not isinstance(raw_path, str) or not raw_path or len(raw_path) > 512:
        raise RockoAppError(
            "apps.invalid_request",
            "relative_path must be a non-empty bounded relative POSIX path under data/",
            status=400,
        )
    if "\x00" in raw_path or "\\" in raw_path or raw_path.startswith("/"):
        raise RockoAppError(
            "apps.invalid_request",
            "relative_path must be a clean relative POSIX path under data/",
            status=400,
        )
    if PRINTABLE_CONTROL_PATTERN.search(raw_path):
        raise RockoAppError(
            "apps.invalid_request",
            "relative_path contains disallowed control characters",
            status=400,
        )
    parts = raw_path.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise RockoAppError(
            "apps.invalid_request",
            "relative_path contains invalid path segments",
            status=400,
        )
    if ":" in parts[0]:
        raise RockoAppError(
            "apps.invalid_request",
            "relative_path must not contain a drive prefix",
            status=400,
        )
    for part in parts:
        stem = part.split(".", 1)[0].upper()
        if stem in WINDOWS_RESERVED_NAMES:
            raise RockoAppError(
                "apps.invalid_request",
                f"relative_path uses reserved filename: {part}",
                status=400,
            )
    if parts[0] != "data" or len(parts) < 2:
        raise RockoAppError(
            "apps.forbidden",
            "relative_path must point to a file inside the app's data/ directory",
            status=403,
        )
    if parts[1].lower() == "cache":
        raise RockoAppError(
            "apps.forbidden",
            "Internal data/cache/ files cannot be promoted as artifacts",
            status=403,
        )
    leaf_lower = parts[-1].lower()
    if (
        leaf_lower == ".env"
        or leaf_lower.startswith(".env.")
        or any(leaf_lower.endswith(ext) for ext in _FORBIDDEN_PROMOTE_EXTENSIONS)
    ):
        raise RockoAppError(
            "apps.forbidden",
            f"Private database or secret file cannot be promoted: {parts[-1]}",
            status=403,
        )
    return "/".join(parts), tuple(parts)


MAX_AUTO_PROMOTE_ARTIFACTS_PER_CALL = 32
MAX_AUTO_PROMOTE_SCAN_DEPTH = 8
MAX_AUTO_PROMOTE_SCAN_NODES = 512
MAX_AUTO_PROMOTE_FALLBACK_ENTRIES = 512
MAX_AUTO_PROMOTE_FALLBACK_HASH_BYTES = 64 * 1024 * 1024

_HEX_SHA256_RE = re.compile(r"\A(?:sha256:)?([0-9a-fA-F]{64})\Z")
_WINDOWS_DRIVE_PATH_RE = re.compile(r"\A[A-Za-z]:(?:/|\Z)")

_AUTO_PROMOTE_PRIMARY_PATH_KEYS = (
    "output_path",
    "export_path",
    "exported_path",
    "path",
    "file_path",
    "filepath",
    "relative_path",
    "rel_path",
    "artifact_path",
)
_AUTO_PROMOTE_PATH_KEYS = frozenset(
    {
        *_AUTO_PROMOTE_PRIMARY_PATH_KEYS,
        "render_path",
        "rendered_path",
        "bundle_path",
        "preview_path",
        "thumbnail_path",
        "audio_path",
        "video_path",
        "image_path",
        "model_path",
        "mesh_path",
        "archive_path",
        "data_path",
        "saved_path",
        "target_path",
        "dest_path",
        "destination_path",
        "local_path",
        "file",
        "filename",
        "output_file",
        "export_file",
    }
)
_AUTO_PROMOTE_STRING_LIST_KEYS = frozenset(
    {
        "paths",
        "output_paths",
        "file_paths",
        "export_paths",
        "relative_paths",
        "files",
        "exported_files",
        "output_files",
        "exports",
        "artifacts",
        "outputs",
        "renders",
        "assets",
        "stems",
        "frames",
        "bundles",
        "attachments",
    }
)
_AUTO_PROMOTE_SHA256_KEYS = (
    "sha256",
    "file_sha256",
    "content_sha256",
    "export_sha256",
    "output_sha256",
    "digest",
)
_AUTO_PROMOTE_SIZE_KEYS = (
    "size_bytes",
    "bytes",
    "file_size",
    "byte_length",
)
_AUTO_PROMOTE_NON_PATH_KEYS = frozenset(
    {
        *_AUTO_PROMOTE_SHA256_KEYS,
        "artifact_id",
        "media_type",
        "mime_type",
        "content_type",
        "title",
        "name",
        "label",
        "description",
        "format",
        "status",
        "message",
        "reason",
        "id",
        "job_id",
        "app_id",
        "tool",
        "producer",
    }
)


def _extract_hex_sha256(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = _HEX_SHA256_RE.fullmatch(value.strip())
    return match.group(1).lower() if match is not None else None


def _extract_node_sha256(node: Mapping[str, Any]) -> str | None:
    for key in _AUTO_PROMOTE_SHA256_KEYS:
        digest = _extract_hex_sha256(node.get(key))
        if digest is not None:
            return digest
    raw_aid = node.get("artifact_id")
    if isinstance(raw_aid, str) and raw_aid.strip().lower().startswith("sha256:"):
        return _extract_hex_sha256(raw_aid)
    return None


def _extract_node_size_bytes(node: Mapping[str, Any]) -> int | None:
    for key in _AUTO_PROMOTE_SIZE_KEYS:
        val = node.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return val
    return None


def _sanitize_auto_promote_media_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    base = value.split(";", 1)[0].strip()
    if not base or not _SAFE_MIME_TYPE_RE.fullmatch(base):
        return None
    lowered = base.lower()
    if lowered in _FORBIDDEN_PROMOTE_MIME_TYPES or lowered == "application/octet-stream":
        return None
    return base


def _sanitize_auto_promote_text(value: Any, *, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or PRINTABLE_CONTROL_PATTERN.search(cleaned):
        return None
    return cleaned[:max_len]


_AUTO_PROMOTE_ANCILLARY_PREFIXES = (
    "thumbnail",
    "thumb",
    "preview",
    "poster",
    "cover",
    "icon",
    "sidecar",
    "aux",
    "auxiliary",
    "waveform",
    "proxy",
    "log",
)


def _is_auto_promote_path_key(key_lower: str) -> bool:
    return key_lower in _AUTO_PROMOTE_PATH_KEYS or key_lower.endswith(("_path", "_file"))


def _is_auto_promote_ancillary_key(key_lower: str) -> bool:
    return key_lower in _AUTO_PROMOTE_ANCILLARY_PREFIXES or any(
        key_lower.startswith(f"{prefix}_") for prefix in _AUTO_PROMOTE_ANCILLARY_PREFIXES
    )


def _is_auto_promote_string_list_key(key_lower: str) -> bool:
    return key_lower in _AUTO_PROMOTE_STRING_LIST_KEYS or key_lower.endswith(
        ("_paths", "_files", "_artifacts", "_exports", "_outputs", "_renders")
    )


def _is_explicit_app_data_path(app_dir: Path, raw_app_dir: Path, raw_path: str) -> bool:
    """Return True when raw_path explicitly names a location beneath <app_dir>/data/."""
    if not raw_path or len(raw_path) > 1024:
        return False
    if raw_path.lower().startswith("file://"):
        return True
    norm = raw_path.replace("\\", "/")
    if norm.startswith("//?/"):
        norm = norm[4:]
    if norm.startswith(("data/", "./data/", f"/apps/{raw_app_dir.name}/data/")):
        return True
    for base_dir in (app_dir, raw_app_dir):
        base_posix = str(base_dir).replace("\\", "/")
        if base_posix.startswith("//?/"):
            base_posix = base_posix[4:]
        prefix = f"{base_posix.rstrip('/')}/data/"
        if norm.startswith(prefix):
            return True
        if (
            os.name == "nt" or _WINDOWS_DRIVE_PATH_RE.match(prefix)
        ) and norm[: len(prefix)].casefold() == prefix.casefold():
            return True
    return False


def _normalize_auto_promote_relative_path(
    app_dir: Path,
    raw_app_dir: Path,
    raw_path: Any,
) -> str | None:
    """Normalize an app-returned path inside <app_dir>/data/ to a clean 'data/<subpath>' POSIX path."""
    if not isinstance(raw_path, str) or not raw_path or len(raw_path) > 1024:
        return None
    if "\x00" in raw_path or PRINTABLE_CONTROL_PATTERN.search(raw_path):
        return None

    candidate = raw_path
    if "://" in candidate:
        if not candidate.lower().startswith("file://"):
            return None
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.netloc not in ("", "localhost"):
            return None
        candidate = urllib.parse.unquote(parsed.path or "")
        if re.match(r"\A/[A-Za-z]:/", candidate):
            candidate = candidate[1:]
        if not candidate or "\x00" in candidate or PRINTABLE_CONTROL_PATTERN.search(candidate):
            return None

    norm = candidate.replace("\\", "/")
    if norm.startswith("//?/"):
        norm = norm[4:]

    is_drive_or_colon_head = ":" in norm.split("/", 1)[0]
    if norm.startswith("/") or is_drive_or_colon_head:
        if not (norm.startswith("/") or _WINDOWS_DRIVE_PATH_RE.match(norm)):
            return None
        sub_after_data: str | None = None
        app_route_prefix = f"/apps/{raw_app_dir.name}/data/"
        if norm.startswith(app_route_prefix):
            sub_after_data = norm[len(app_route_prefix) :]
        else:
            data_prefixes: list[str] = []
            for base_dir in (app_dir, raw_app_dir):
                base_posix = str(base_dir).replace("\\", "/")
                if base_posix.startswith("//?/"):
                    base_posix = base_posix[4:]
                base_posix = base_posix.rstrip("/")
                prefix = f"{base_posix}/data/"
                if prefix not in data_prefixes:
                    data_prefixes.append(prefix)
            for prefix in data_prefixes:
                if norm.startswith(prefix):
                    sub_after_data = norm[len(prefix) :]
                    break
                if (
                    os.name == "nt" or _WINDOWS_DRIVE_PATH_RE.match(prefix)
                ) and norm[: len(prefix)].casefold() == prefix.casefold():
                    sub_after_data = norm[len(prefix) :]
                    break
        if not sub_after_data:
            return None
        parts = sub_after_data.split("/")
        if any(not p or p in {".", ".."} for p in parts):
            return None
        rel_candidate = "data/" + "/".join(parts)
    else:
        parts = norm.split("/")
        while parts and parts[0] == ".":
            parts.pop(0)
        if not parts or any(not p or p in {".", ".."} for p in parts):
            return None
        if parts[0] == "data":
            if len(parts) < 2:
                return None
            rel_candidate = "/".join(parts)
        else:
            rel_candidate = "data/" + "/".join(parts)

    try:
        rel_posix, _ = _validate_promote_relative_path(rel_candidate)
        return rel_posix
    except RockoAppError:
        return None


def _open_data_file_nofollow(
    data_root: Path, sub_parts: tuple[str, ...], rel_posix: str
) -> tuple[int, os.stat_result]:
    """Open <data_root>/<sub_parts> with O_NOFOLLOW (POSIX dir_fd walk) to prevent symlink TOCTOU."""
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_directory = getattr(os, "O_DIRECTORY", 0)
    o_binary = getattr(os, "O_BINARY", 0)

    cur = data_root
    leaf_lstat: os.stat_result | None = None
    for idx, segment in enumerate(sub_parts):
        cur = cur / segment
        try:
            seg_st = os.lstat(cur)
        except FileNotFoundError as exc:
            raise RockoAppError(
                "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
            ) from exc
        if _is_symlink_or_junction(cur, seg_st):
            raise RockoAppError(
                "apps.forbidden",
                f"Symbolic links are not allowed in artifact path: {rel_posix}",
                status=403,
            )
        if idx < len(sub_parts) - 1:
            if not stat.S_ISDIR(seg_st.st_mode):
                raise RockoAppError(
                    "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
                )
        else:
            if stat.S_ISDIR(seg_st.st_mode):
                raise RockoAppError(
                    "apps.invalid_request",
                    f"Artifact path is a directory, not a file: {rel_posix}",
                    status=400,
                )
            if not stat.S_ISREG(seg_st.st_mode):
                raise RockoAppError(
                    "apps.invalid_request",
                    f"Artifact path must be a regular file: {rel_posix}",
                    status=400,
                )
            leaf_lstat = seg_st

    assert leaf_lstat is not None
    if os.name != "nt" and o_nofollow and os.open in os.supports_dir_fd:
        dir_fd: int | None = None
        try:
            dir_fd = os.open(str(data_root), os.O_RDONLY | o_directory | o_nofollow)
            for segment in sub_parts[:-1]:
                next_fd = os.open(segment, os.O_RDONLY | o_directory | o_nofollow, dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = next_fd
            file_fd = os.open(sub_parts[-1], os.O_RDONLY | o_nofollow, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise RockoAppError(
                    "apps.forbidden",
                    f"Symbolic links are not allowed in artifact path: {rel_posix}",
                    status=403,
                ) from exc
            if exc.errno in (errno.ENOENT, errno.ENOTDIR):
                raise RockoAppError(
                    "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
                ) from exc
            if exc.errno == errno.EISDIR:
                raise RockoAppError(
                    "apps.invalid_request",
                    f"Artifact path is a directory, not a file: {rel_posix}",
                    status=400,
                ) from exc
            raise RockoAppError(
                "apps.forbidden", f"Unable to safely open artifact file: {rel_posix}", status=403
            ) from exc
        finally:
            if dir_fd is not None:
                os.close(dir_fd)
    else:
        try:
            file_fd = os.open(str(cur), os.O_RDONLY | o_binary | o_nofollow)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise RockoAppError(
                    "apps.forbidden",
                    f"Symbolic links are not allowed in artifact path: {rel_posix}",
                    status=403,
                ) from exc
            if exc.errno == errno.ENOENT:
                raise RockoAppError(
                    "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
                ) from exc
            raise RockoAppError(
                "apps.forbidden", f"Unable to safely open artifact file: {rel_posix}", status=403
            ) from exc

    try:
        fst = os.fstat(file_fd)
        if not stat.S_ISREG(fst.st_mode):
            raise RockoAppError(
                "apps.invalid_request",
                f"Artifact path must be a regular file: {rel_posix}",
                status=400,
            )
        if leaf_lstat.st_ino and fst.st_ino and (
            fst.st_ino != leaf_lstat.st_ino or fst.st_dev != leaf_lstat.st_dev
        ):
            raise RockoAppError(
                "apps.forbidden",
                f"Artifact file changed concurrently during open: {rel_posix}",
                status=403,
            )
        return file_fd, fst
    except Exception:
        os.close(file_fd)
        raise


def _is_symlink_or_junction(path: Path, st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if callable(is_junction):
        try:
            if is_junction(path):
                return True
        except OSError:
            pass
    return False


class RockoAppsHost:
    """Authoritative local host for Rocko Apps v1 under <AR_STATE_ROOT>/apps."""

    participant_id: str = "rocko-apps-host"

    def __init__(
        self,
        apps_root: Path,
        *,
        state_root: Path | None = None,
        component_state: Any | None = None,
        resolver: RockoAppsRuntimeResolver | None = None,
        bundled_root: Path | None = None,
        github_fetcher: Callable[[str], tuple[bytes, str, str | None]] | None = None,
        github_searcher: Callable[[str, int, int], dict[str, Any]] | None = None,
        github_publisher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        gpu_lease_acquire: Callable[[str, str, int, str | None], dict[str, Any]] | None = None,
        gpu_lease_release: Callable[[str], None] | None = None,
        artifact_store: ProductArtifactStore | None = None,
        auto_seed_manager: bool = False,
    ) -> None:
        self.apps_root = Path(apps_root).resolve()
        self.state_root = Path(state_root).resolve() if state_root is not None else self.apps_root.parent
        self.bundled_root = Path(bundled_root).resolve() if bundled_root is not None else _bundled_apps_dir()
        self.resolver = resolver or RockoAppsRuntimeResolver(
            state_root=self.state_root,
            component_state=component_state,
        )
        self._github_fetcher = github_fetcher
        self._github_searcher = github_searcher
        self._github_publisher = github_publisher
        self._gpu_lease_acquire = gpu_lease_acquire
        self._gpu_lease_release = gpu_lease_release
        self.artifact_store = artifact_store
        self._lock = threading.RLock()
        self._jobs_lock = threading.RLock()
        self._active_jobs: dict[str, _RunningJobHandle] = {}
        self._active_gpu_leases: dict[str, dict[str, Any]] = {}
        self._plans: dict[str, _StagedPlan] = {}
        self._total_size_cache: dict[str, tuple[int, int]] = {}
        self._data_size_cache: dict[str, tuple[int, int]] = {}
        self.apps_root.mkdir(parents=True, exist_ok=True)
        self._recover_interrupted_transactions()
        if auto_seed_manager:
            self.ensure_bundled_app_installed("rocko-app-manager")

    @property
    def _staging_root(self) -> Path:
        return self.apps_root / ".staging"

    @property
    def _trash_root(self) -> Path:
        return self.apps_root / ".trash"

    @property
    def _tx_root(self) -> Path:
        return self.apps_root / ".transactions"

    def _write_tx_journal(self, tx_file: Path, payload: Mapping[str, Any]) -> None:
        """Write and fsync a durable transaction journal atomically."""
        self._tx_root.mkdir(parents=True, exist_ok=True)
        tmp_path = self._tx_root / f".{tx_file.name}.{uuid.uuid4().hex[:8]}.tmp"
        encoded = (json.dumps(dict(payload), indent=2, sort_keys=True) + "\n").encode("utf-8")
        try:
            with tmp_path.open("wb") as fh:
                fh.write(encoded)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, tx_file)
            if os.name != "nt":
                dir_fd: int | None = None
                try:
                    dir_fd = os.open(str(self._tx_root), os.O_RDONLY)
                    os.fsync(dir_fd)
                except OSError:
                    pass
                finally:
                    if dir_fd is not None:
                        os.close(dir_fd)
        except BaseException:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _recover_update_journal(self, tx_file: Path) -> set[Path]:
        """Replay/roll back an incomplete update journal before sweeping .staging/.trash."""
        protected: set[Path] = set()
        try:
            if tx_file.is_symlink() or not tx_file.is_file() or tx_file.suffix != ".json":
                return protected
            raw = tx_file.read_bytes()
            if len(raw) > 64 * 1024:
                return protected
            tx = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            logger.warning("Skipping unreadable transaction journal %s: %s", tx_file, exc)
            return protected
        if not isinstance(tx, dict) or tx.get("operation") != "update":
            return protected

        app_id = tx.get("app_id")
        raw_target = tx.get("target")
        raw_staging = tx.get("staging_dir")
        raw_backup = tx.get("backup_dir")
        if not all(isinstance(v, str) and v for v in (app_id, raw_target, raw_staging, raw_backup)):
            return protected
        try:
            expected_target = self._app_dir(app_id)
        except RockoAppError:
            return protected

        target = Path(raw_target).resolve()
        staging_dir = Path(raw_staging).resolve()
        backup_dir = Path(raw_backup).resolve()
        staging_root = self._staging_root.resolve()
        trash_root = self._trash_root.resolve()
        if target != expected_target or staging_dir.parent != staging_root or backup_dir.parent != trash_root:
            logger.warning("Refusing out-of-bounds update journal %s", tx_file)
            return protected
        if any(p.is_symlink() for p in (target, staging_dir, backup_dir)):
            logger.warning("Refusing symlink path in update journal %s", tx_file)
            return protected

        # Step 1: If target was moved to backup_dir and staging was not installed yet, restore target.
        if backup_dir.is_dir() and not target.exists():
            try:
                os.replace(backup_dir, target)
            except OSError as exc:
                logger.warning("Failed to restore %s -> %s from update journal %s: %s", backup_dir, target, tx_file, exc)
                protected.update({backup_dir, staging_dir, tx_file.resolve()})
                return protected

        # Step 2: If user data/ was moved into staging_dir/data and target/data is absent, restore it.
        staged_data = staging_dir / "data"
        target_data = target / "data"
        if target.is_dir() and not target_data.exists() and staged_data.is_dir() and not staged_data.is_symlink():
            try:
                os.replace(staged_data, target_data)
            except OSError as exc:
                logger.warning(
                    "Failed to restore %s -> %s from update journal %s: %s",
                    staged_data,
                    target_data,
                    tx_file,
                    exc,
                )
                protected.update({staging_dir, tx_file.resolve()})
                return protected
        return protected

    def _recover_interrupted_transactions(self) -> None:
        """Roll back incomplete update journals, sweep abandoned staging/trash/tx files, and reconcile orphaned jobs."""
        protected_paths: set[Path] = set()
        if self._tx_root.is_dir():
            for tx_file in sorted(self._tx_root.iterdir(), key=lambda p: p.name):
                protected_paths.update(self._recover_update_journal(tx_file))
        for folder in (self._trash_root, self._staging_root, self._tx_root):
            if folder.is_dir():
                for child in list(folder.iterdir()):
                    # Preserve user-requested data backups in .trash/preserved-*
                    if folder == self._trash_root and child.name.startswith("preserved-"):
                        continue
                    try:
                        if child.resolve() in protected_paths:
                            continue
                    except OSError:
                        pass
                    try:
                        if child.is_symlink() or child.is_file():
                            child.unlink(missing_ok=True)
                        elif child.is_dir():
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass
        # Reconcile orphaned running/queued jobs left in per-app SQLite DBs across restarts (APP-6)
        if self.apps_root.is_dir():
            now_ns = time.time_ns()
            for child in list(self.apps_root.iterdir()):
                if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
                    continue
                db_path = child / "data" / "app.sqlite3"
                if not db_path.is_file():
                    continue
                con = None
                try:
                    con = _connect_app_sqlite(db_path)
                    _ensure_jobs_table(con)
                    rows = con.execute(
                        """
                        SELECT job_id, pid, pid_start_token, pid_starttime, pid_boot_id, gpu_lease_id
                        FROM app_jobs
                        WHERE status IN ('queued', 'running')
                        """
                    ).fetchall()
                    for jid, pid, start_token, starttime, boot_id, gpu_lease_id in rows:
                        if isinstance(pid, int) and _live_pid_matches_persisted(
                            pid,
                            pid_start_token=start_token,
                            pid_starttime=starttime,
                            pid_boot_id=boot_id,
                        ):
                            _terminate_pid_group(pid, wait_proc=None, grace_s=1.0)
                        if gpu_lease_id:
                            self._release_gpu_lease(str(gpu_lease_id))
                        con.execute(
                            """
                            UPDATE app_jobs
                            SET status = 'interrupted', progress_message = 'Interrupted by restart',
                                updated_at_ns = ?, completed_at_ns = ?, error_json = ?
                            WHERE job_id = ?
                            """,
                            (
                                now_ns,
                                now_ns,
                                json.dumps(
                                    {
                                        "code": "apps.interrupted",
                                        "message": "App job was interrupted by an Agent Rocko restart",
                                    },
                                    separators=(",", ":"),
                                ),
                                jid,
                            ),
                        )
                    if rows:
                        con.commit()
                except Exception as exc:
                    logger.warning("Failed to recover interrupted jobs in %s: %s", db_path, exc)
                finally:
                    if con is not None:
                        con.close()

    def shutdown(self, *, timeout_s: float = 5.0) -> dict[str, Any]:
        """Cleanly cancel/terminate active background app jobs and release all GPU leases."""
        with self._jobs_lock:
            handles = list(self._active_jobs.values())
        stopped_jobs = 0
        for handle in handles:
            handle.cancel_event.set()
            with handle.proc_lock:
                proc = handle.proc
                if proc is not None and (os.name != "nt" or proc.poll() is None):
                    _terminate_pid_group(proc.pid, wait_proc=None, grace_s=min(2.0, max(0.5, timeout_s / 2.0)))
            stopped_jobs += 1
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        for handle in handles:
            thread = handle.thread
            if thread is not None and thread.is_alive():
                remaining = max(0.0, deadline - time.monotonic())
                thread.join(timeout=remaining)
            with handle.state_lock:
                if handle.finalized:
                    continue
                try:
                    _update_job_row(
                        handle.db_path,
                        handle.job_id,
                        status="interrupted",
                        progress_message="Stopped during shutdown",
                        completed=True,
                        error={"code": "apps.interrupted", "message": "App job stopped during Agent Rocko shutdown"},
                        only_active=True,
                    )
                    handle.finalized = True
                except sqlite3.Error as exc:
                    logger.warning("Failed to persist shutdown status for job %s: %s", handle.job_id, exc)
        with self._jobs_lock:
            remaining_leases = list(self._active_gpu_leases.keys())
            self._active_jobs.clear()
        released_leases = 0
        for lease_id in remaining_leases:
            self._release_gpu_lease(lease_id)
            released_leases += 1
        return {
            "status": "stopped",
            "stopped_jobs": stopped_jobs,
            "released_gpu_leases": released_leases,
        }

    def stop(self) -> Mapping[str, Any]:
        """DistroShutdownParticipant entrypoint."""
        return self.shutdown()

    def close(self) -> None:
        """Close the host and release active jobs and GPU leases."""
        self.shutdown()

    def _app_dir(self, app_id: str) -> Path:
        if not isinstance(app_id, str) or not APP_ID_PATTERN.fullmatch(app_id):
            raise RockoAppError("apps.invalid_request", f"Invalid app_id: {app_id!r}")
        target = (self.apps_root / app_id).resolve()
        if target.parent != self.apps_root:
            raise RockoAppError("apps.invalid_request", "app_id escapes apps root")
        return target

    def _read_existing_install_receipt(self, app_dir: Path) -> dict[str, Any] | None:
        p = app_dir / ".rocko" / "install.json"
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return None

    def _read_install_receipt(self, app_dir: Path) -> dict[str, Any]:
        p = app_dir / ".rocko" / "install.json"
        existing = self._read_existing_install_receipt(app_dir)
        if existing is not None:
            return existing
        # Fail closed (disabled) if an install.json exists on disk but is corrupted (APP-13)
        corrupt = p.is_file()
        return {
            "schema_version": 1,
            "enabled": not corrupt,
            "revision": 1,
            "content_sha256": compute_directory_digest(app_dir),
            "installed_at_ns": 0,
        }

    def _write_install_receipt(self, app_dir: Path, receipt: Mapping[str, Any]) -> None:
        rocko_dir = app_dir / ".rocko"
        rocko_dir.mkdir(parents=True, exist_ok=True)
        target = rocko_dir / "install.json"
        tmp = rocko_dir / f".install.json.tmp.{uuid.uuid4().hex[:10]}"
        tmp.write_text(
            json.dumps(dict(receipt), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        os.replace(tmp, target)

    def _invalidate_size_cache(self, app_id: str) -> None:
        with self._lock:
            self._total_size_cache.pop(app_id, None)
            self._data_size_cache.pop(app_id, None)

    def _cached_data_size_bytes(self, app_id: str, data_dir: Path) -> int:
        mtime_ns = _dir_mtime_ns(data_dir)
        if mtime_ns is None:
            with self._lock:
                self._data_size_cache.pop(app_id, None)
            return 0
        with self._lock:
            cached = self._data_size_cache.get(app_id)
            if cached is not None and cached[0] == mtime_ns:
                return cached[1]
        size = _directory_size_bytes(
            data_dir,
            exclude_dirs=_HEAVY_RUNTIME_DIRS,
            max_entries=2000,
        )
        with self._lock:
            self._data_size_cache[app_id] = (mtime_ns, size)
        return size

    def _cached_total_size_bytes(
        self,
        app_id: str,
        app_dir: Path,
        existing_receipt: dict[str, Any] | None,
    ) -> int:
        recorded = (
            _valid_installed_size_bytes(existing_receipt.get("installed_size_bytes"))
            if existing_receipt is not None
            else None
        )
        if recorded is not None:
            return recorded
        try:
            mtime_ns: int | None = os.lstat(app_dir).st_mtime_ns
        except OSError:
            mtime_ns = None
        if mtime_ns is not None:
            with self._lock:
                cached = self._total_size_cache.get(app_id)
                if cached is not None and cached[0] == mtime_ns:
                    return cached[1]
        size = _directory_size_bytes(
            app_dir,
            exclude_dirs=_HEAVY_RUNTIME_DIRS,
            max_entries=2000,
        )
        if existing_receipt is not None:
            updated = dict(existing_receipt)
            updated["installed_size_bytes"] = size
            try:
                self._write_install_receipt(app_dir, updated)
            except OSError:
                pass
        try:
            post_mtime_ns: int | None = os.lstat(app_dir).st_mtime_ns
        except OSError:
            post_mtime_ns = mtime_ns
        if post_mtime_ns is not None:
            with self._lock:
                self._total_size_cache[app_id] = (post_mtime_ns, size)
        return size

    def _summarize_installed_app(
        self, app_dir: Path, *, include_state: bool = False
    ) -> dict[str, Any]:
        manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_dir.name)
        existing_receipt = self._read_existing_install_receipt(app_dir)
        receipt = (
            existing_receipt
            if existing_receipt is not None
            else self._read_install_receipt(app_dir)
        )
        comp_res = self.resolver.resolve_components(manifest, include_site_paths=False).as_dict()
        data_dir = app_dir / "data"
        pre_data_mtime_ns = _dir_mtime_ns(data_dir)
        cached_data_size: int | None = None
        if pre_data_mtime_ns is not None:
            with self._lock:
                cached = self._data_size_cache.get(manifest.app_id)
                if cached is not None and cached[0] == pre_data_mtime_ns:
                    cached_data_size = cached[1]
        db_path = data_dir / "app.sqlite3"
        state_info = _read_app_state(db_path) if (include_state or db_path.is_file()) else None
        if cached_data_size is not None:
            post_data_mtime_ns = _dir_mtime_ns(data_dir)
            if post_data_mtime_ns is not None:
                with self._lock:
                    self._data_size_cache[manifest.app_id] = (
                        post_data_mtime_ns,
                        cached_data_size,
                    )
                data_size_bytes = cached_data_size
            else:
                with self._lock:
                    self._data_size_cache.pop(manifest.app_id, None)
                data_size_bytes = 0
        else:
            data_size_bytes = self._cached_data_size_bytes(manifest.app_id, data_dir)
        status = (
            "disabled"
            if not receipt.get("enabled", True)
            else ("needs_component" if comp_res["missing_components"] else "ready")
        )
        summary: dict[str, Any] = {
            "app_id": manifest.app_id,
            "name": manifest.name,
            "title": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "tier": manifest.tier,
            "isolate_from_shared": manifest.isolate_from_shared,
            "uses_rocko_components": list(manifest.uses_rocko_components),
            "permissions": list(manifest.permissions),
            "source": manifest.source.as_dict(),
            "enabled": bool(receipt.get("enabled", True)),
            "revision": int(receipt.get("revision", 1)),
            "content_sha256": str(receipt.get("content_sha256") or ""),
            "status": status,
            "missing_components": comp_res["missing_components"],
            "installed_components": comp_res["installed_components"],
            "venv_present": (app_dir / ".venv").is_dir(),
            "data_size_bytes": data_size_bytes,
            "total_size_bytes": self._cached_total_size_bytes(
                manifest.app_id, app_dir, existing_receipt
            ),
            "launch_url": f"/apps/{manifest.app_id}/",
            "ui_entrypoint": manifest.ui_entrypoint,
            "tools": [t.as_dict() for t in manifest.tools],
            "state_revision": state_info["state_revision"] if state_info else 1,
            "last_actor": state_info["last_actor"] if state_info else None,
            "last_tool": state_info["last_tool"] if state_info else "",
        }
        if include_state and state_info is not None:
            summary["state"] = state_info["state"]
            summary["recent_activity"] = state_info["recent_activity"]
            summary["updated_at_ns"] = state_info["updated_at_ns"]
        return summary

    def list_bundled_apps(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not self.bundled_root.is_dir():
            return items
        for child in sorted(self.bundled_root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            manifest_file = child / "rocko-app.json"
            if not manifest_file.is_file():
                continue
            try:
                manifest = load_manifest_file(manifest_file, expected_app_id=child.name)
            except RockoAppError:
                continue
            installed = (self.apps_root / manifest.app_id / "rocko-app.json").is_file()
            items.append(
                {
                    "app_id": manifest.app_id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "tier": manifest.tier,
                    "permissions": list(manifest.permissions),
                    "uses_rocko_components": list(manifest.uses_rocko_components),
                    "installed": installed,
                    "bundled": True,
                }
            )
        return items

    def list_apps(self) -> dict[str, Any]:
        with self._lock:
            apps: list[dict[str, Any]] = []
            if self.apps_root.is_dir():
                for child in sorted(self.apps_root.iterdir()):
                    if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
                        continue
                    if not (child / "rocko-app.json").is_file():
                        continue
                    try:
                        apps.append(self._summarize_installed_app(child, include_state=False))
                    except RockoAppError:
                        apps.append(
                            {
                                "app_id": child.name,
                                "name": child.name,
                                "title": child.name,
                                "status": "error",
                                "enabled": False,
                                "revision": 0,
                                "error": "Invalid rocko-app.json manifest",
                            }
                        )
            return {
                "apps_root": str(self.apps_root),
                "apps": apps,
                "bundled_apps": self.list_bundled_apps(),
                "next_cursor": None,
            }

    def get_app(self, app_id: str, *, since_revision: int | None = None) -> dict[str, Any]:
        with self._lock:
            app_dir = self._app_dir(app_id)
            if not (app_dir / "rocko-app.json").is_file():
                raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
            detail = self._summarize_installed_app(app_dir, include_state=True)
            if since_revision is not None and detail["state_revision"] <= since_revision:
                detail["unchanged"] = True
            else:
                detail["unchanged"] = False
            return detail

    def ensure_bundled_app_installed(self, app_id: str) -> dict[str, Any] | None:
        """Install a bundled starter app if it exists and is not yet installed."""
        bundled_dir = self.bundled_root / app_id
        if not (bundled_dir / "rocko-app.json").is_file():
            return None
        with self._lock:
            target = self._app_dir(app_id)
            if (target / "rocko-app.json").is_file():
                return self._summarize_installed_app(target, include_state=False)
            plan = self.preflight(source_kind="bundled", bundled_app_id=app_id, principal_id="system")
            return self.install(plan_id=plan["plan_id"], principal_id="system")

    def _prune_expired_plans(self) -> None:
        now = time.time()
        expired = [pid for pid, plan in self._plans.items() if plan.expires_at <= now]
        for pid in expired:
            plan = self._plans.pop(pid, None)
            if plan is not None and plan.staging_dir.exists():
                shutil.rmtree(plan.staging_dir, ignore_errors=True)

    def _copy_distributable_tree(self, src_dir: Path, dst_dir: Path) -> int:
        dst_dir.mkdir(parents=True, exist_ok=True)
        total = 0
        for rel_posix, raw in collect_distributable_files(src_dir):
            out = dst_dir / rel_posix
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw)
            total += len(raw)
        _normalize_tree_permissions(dst_dir)
        return total

    def _default_github_fetch(
        self, repo_url: str, ref: str | None
    ) -> tuple[bytes, str, str]:
        owner, repo, parsed_ref = parse_github_app_url(repo_url, ref_override=ref)
        opener = urllib.request.build_opener(_AllowedHostRedirectHandler())
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Agent-Rocko-Apps/1",
        }
        # 1. Resolve ref -> exact 40-char commit SHA
        ref_query = parsed_ref
        if not ref_query:
            meta_req = urllib.request.Request(
                f"https://api.github.com/repos/{owner}/{repo}", headers=headers
            )
            with opener.open(meta_req, timeout=20) as resp:
                meta = json.loads(resp.read(1024 * 1024).decode("utf-8"))
                ref_query = str(meta.get("default_branch") or "main")
        commit_req = urllib.request.Request(
            f"https://api.github.com/repos/{owner}/{repo}/commits/{urllib.parse.quote(ref_query, safe='')}",
            headers=headers,
        )
        with opener.open(commit_req, timeout=20) as resp:
            commit_data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
            sha = str(commit_data.get("sha") or "").lower()
        if len(sha) != 40:
            raise RockoAppError("apps.unsafe_source", "Could not resolve commit SHA from GitHub")
        # 2. Download exact-SHA tarball with streaming ceiling
        tar_url = f"https://api.github.com/repos/{owner}/{repo}/tarball/{sha}"
        tar_req = urllib.request.Request(tar_url, headers=headers)
        buf = bytearray()
        with opener.open(tar_req, timeout=60) as resp:
            while True:
                chunk = resp.read(65_536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_ARCHIVE_COMPRESSED_BYTES:
                    raise RockoAppError(
                        "apps.too_large",
                        "Repository archive exceeds 50 MiB limit",
                        status=413,
                    )
        return bytes(buf), f"{owner}/{repo}", sha

    def preflight(
        self,
        *,
        source_kind: str,
        principal_id: str,
        bundled_app_id: str | None = None,
        local_path: str | None = None,
        repo_url: str | None = None,
        ref: str | None = None,
    ) -> dict[str, Any]:
        """Stage and validate a candidate app without running any app code or holding host lock across network I/O."""
        with self._lock:
            self._prune_expired_plans()
            op_id = f"plan-{uuid.uuid4().hex[:16]}"
            staging_dir = self._staging_root / op_id
            staging_dir.mkdir(parents=True, exist_ok=True)
        download_bytes: int | None = None
        source_commit: str | None = None
        source_label = ""
        try:
            if source_kind == "bundled":
                if not bundled_app_id or not APP_ID_PATTERN.fullmatch(bundled_app_id):
                    raise RockoAppError("apps.invalid_request", "Valid bundled app_id is required")
                src = self.bundled_root / bundled_app_id
                if not (src / "rocko-app.json").is_file():
                    raise RockoAppError(
                        "apps.not_found", f"Bundled app '{bundled_app_id}' not found", status=404
                    )
                download_bytes = self._copy_distributable_tree(src, staging_dir)
                source_label = f"bundled:{bundled_app_id}"
            elif source_kind == "local":
                if not local_path:
                    raise RockoAppError("apps.invalid_request", "local_path is required")
                src = Path(local_path).resolve()
                if not (src / "rocko-app.json").is_file():
                    raise RockoAppError(
                        "apps.invalid_manifest", "No rocko-app.json found in local_path"
                    )
                download_bytes = self._copy_distributable_tree(src, staging_dir)
                source_label = str(src)
            elif source_kind == "github":
                if not repo_url:
                    raise RockoAppError("apps.invalid_request", "repo_url is required")
                parse_github_app_url(repo_url, ref_override=ref)
                if self._github_fetcher is not None:
                    archive_bytes, slug, sha = self._github_fetcher(repo_url)
                    source_label = slug
                    source_commit = sha
                else:
                    try:
                        archive_bytes, slug, sha = self._default_github_fetch(repo_url, ref)
                    except RockoAppError:
                        raise
                    except urllib.error.HTTPError as exc:
                        raise RockoAppError(
                            "apps.github_error",
                            f"GitHub request failed with HTTP {exc.code}",
                            status=502 if exc.code >= 500 else 400,
                        ) from exc
                    except Exception as exc:
                        raise RockoAppError(
                            "apps.github_error", f"Could not fetch GitHub repository: {exc}", status=502
                        ) from exc
                    source_label = slug
                    source_commit = sha
                download_bytes = len(archive_bytes)
                extract_safe_archive(archive_bytes, staging_dir, kind="tar.gz")
                _normalize_tree_permissions(staging_dir)
            else:
                raise RockoAppError("apps.invalid_request", f"Unsupported source_kind: {source_kind}")

            manifest = load_manifest_file(staging_dir / "rocko-app.json")
            ui_target = (staging_dir / manifest.ui_entrypoint).resolve()
            if staging_dir.resolve() not in ui_target.parents or not ui_target.is_file():
                raise RockoAppError(
                    "apps.invalid_manifest",
                    f"Declared UI entrypoint '{manifest.ui_entrypoint}' is missing",
                )
            if manifest.python is not None:
                py_target = (staging_dir / manifest.python.entrypoint).resolve()
                if staging_dir.resolve() not in py_target.parents or not py_target.is_file():
                    raise RockoAppError(
                        "apps.invalid_manifest",
                        f"Declared Python entrypoint '{manifest.python.entrypoint}' is missing",
                    )
            digest = compute_directory_digest(staging_dir)
            comp_res = self.resolver.resolve_components(manifest, include_site_paths=False).as_dict()
            now = time.time()
            plan = _StagedPlan(
                plan_id=op_id,
                app_id=manifest.app_id,
                principal_id=principal_id,
                source_kind=source_kind,
                source_label=source_label,
                source_commit=source_commit,
                staging_dir=staging_dir,
                manifest=manifest,
                content_sha256=digest,
                download_bytes=download_bytes,
                component_resolution=comp_res,
                created_at=now,
                expires_at=now + PLAN_TTL_SECONDS,
            )
            with self._lock:
                self._plans[op_id] = plan
                already_installed = (self.apps_root / manifest.app_id / "rocko-app.json").is_file()
            return {
                "plan_id": op_id,
                "app_id": manifest.app_id,
                "name": manifest.name,
                "version": manifest.version,
                "description": manifest.description,
                "schema_version": manifest.schema_version,
                "tier": manifest.tier,
                "isolate_from_shared": manifest.isolate_from_shared,
                "permissions": list(manifest.permissions),
                "uses_rocko_components": list(manifest.uses_rocko_components),
                "installed_components": comp_res["installed_components"],
                "missing_components": comp_res["missing_components"],
                "python_requirements": (
                    list(manifest.python.requirements) if manifest.python else []
                ),
                "tools": [t.as_dict() for t in manifest.tools],
                "source_kind": source_kind,
                "source_label": source_label,
                "source_commit": source_commit,
                "content_sha256": digest,
                "download_bytes": download_bytes,
                "already_installed": already_installed,
                "expires_at": int(plan.expires_at),
            }
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

    def install(
        self,
        *,
        plan_id: str,
        principal_id: str,
        install_packages: bool = True,
    ) -> dict[str, Any]:
        """Atomically install a preflighted plan into <apps_root>/<app_id> without holding host lock during pip."""
        with self._lock:
            self._prune_expired_plans()
            plan = self._plans.get(plan_id)
            if plan is None:
                raise RockoAppError(
                    "apps.conflict", "Install plan was not found or has expired; run preflight again", status=409
                )
            if plan.principal_id != principal_id:
                raise RockoAppError("apps.forbidden", "Install plan belongs to another principal", status=403)
            target = self._app_dir(plan.app_id)
            if target.exists():
                raise RockoAppError(
                    "apps.conflict",
                    f"App '{plan.app_id}' is already installed; use update to keep data or remove first",
                    status=409,
                )
            self._plans.pop(plan_id, None)

        self._tx_root.mkdir(parents=True, exist_ok=True)
        tx_file = self._tx_root / f"{plan.plan_id}.json"
        tx_file.write_text(
            json.dumps(
                {
                    "operation": "install",
                    "plan_id": plan.plan_id,
                    "app_id": plan.app_id,
                    "content_sha256": plan.content_sha256,
                    "started_at_ns": time.time_ns(),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        try:
            # Provision isolated SQLite DB & runtime OUTSIDE self._lock (APP-8)
            _init_app_sqlite(plan.staging_dir / "data" / "app.sqlite3")
            runtime_lock = self.resolver.provision_runtime(
                plan.staging_dir, plan.manifest, install_packages=install_packages
            )
            receipt = {
                "schema_version": 1,
                "app_id": plan.app_id,
                "version": plan.manifest.version,
                "revision": 1,
                "enabled": True,
                "content_sha256": plan.content_sha256,
                "source_kind": plan.source_kind,
                "source_label": plan.source_label,
                "source_commit": plan.source_commit,
                "installed_by": principal_id,
                "installed_at_ns": time.time_ns(),
                "runtime_tier": plan.manifest.tier,
                "venv_created": bool(runtime_lock.get("venv_created")),
                "installed_size_bytes": _directory_size_bytes(
                    plan.staging_dir,
                    exclude_dirs=_HEAVY_RUNTIME_DIRS,
                    max_entries=2000,
                ),
            }
            self._write_install_receipt(plan.staging_dir, receipt)
            _normalize_tree_permissions(plan.staging_dir)
            with self._lock:
                if target.exists():
                    raise RockoAppError(
                        "apps.conflict",
                        f"App '{plan.app_id}' was installed concurrently; run preflight again",
                        status=409,
                    )
                os.replace(plan.staging_dir, target)
                self._invalidate_size_cache(plan.app_id)
                return self._summarize_installed_app(target, include_state=False)
        except Exception:
            shutil.rmtree(plan.staging_dir, ignore_errors=True)
            raise
        finally:
            tx_file.unlink(missing_ok=True)

    def update(
        self,
        *,
        plan_id: str,
        principal_id: str,
        install_packages: bool = True,
    ) -> dict[str, Any]:
        """Update an installed app in place while preserving its isolated data/ directory with rollback (APP-7)."""
        with self._lock:
            self._prune_expired_plans()
            plan = self._plans.get(plan_id)
            if plan is None:
                raise RockoAppError(
                    "apps.conflict", "Update plan was not found or has expired; run preflight again", status=409
                )
            if plan.principal_id != principal_id:
                raise RockoAppError("apps.forbidden", "Update plan belongs to another principal", status=403)
            target = self._app_dir(plan.app_id)
            if not (target / "rocko-app.json").is_file():
                raise RockoAppError(
                    "apps.not_found", f"App '{plan.app_id}' is not installed", status=404
                )
            with self._jobs_lock:
                running = [j.job_id for j in self._active_jobs.values() if j.app_id == plan.app_id]
            if running:
                raise RockoAppError(
                    "apps.conflict",
                    f"Cannot update '{plan.app_id}' while background job(s) are active: {', '.join(running)}",
                    status=409,
                )
            old_receipt = self._read_install_receipt(target)
            old_revision = int(old_receipt.get("revision", 1))
            self._plans.pop(plan_id, None)

        backup_dir = self._trash_root / f"upd-backup-{plan.app_id}-{uuid.uuid4().hex[:10]}"
        tx_file = self._tx_root / f"{plan.plan_id}.json"
        swapped = False
        data_moved = False
        journal_written = False
        old_data = target / "data"
        staged_data = plan.staging_dir / "data"

        def _write_update_journal(phase: str) -> None:
            nonlocal journal_written
            self._write_tx_journal(
                tx_file,
                {
                    "schema_version": 1,
                    "operation": "update",
                    "plan_id": plan.plan_id,
                    "app_id": plan.app_id,
                    "staging_dir": str(plan.staging_dir),
                    "backup_dir": str(backup_dir),
                    "target": str(target),
                    "phase": phase,
                    "updated_at_ns": time.time_ns(),
                },
            )
            journal_written = True

        def _rollback_update() -> None:
            nonlocal journal_written
            if swapped and backup_dir.is_dir() and not target.exists():
                try:
                    os.replace(backup_dir, target)
                except OSError:
                    pass
            if data_moved and staged_data.is_dir():
                try:
                    if target.is_dir() and not (target / "data").exists():
                        os.replace(staged_data, target / "data")
                    elif not swapped:
                        os.replace(staged_data, old_data)
                except OSError:
                    pass
            rollback_incomplete = (
                (swapped and backup_dir.is_dir() and not target.exists())
                or (data_moved and staged_data.is_dir() and not (target / "data").exists())
            )
            if journal_written and not rollback_incomplete:
                tx_file.unlink(missing_ok=True)
                journal_written = False

        try:
            # Provision runtime outside self._lock
            runtime_lock = self.resolver.provision_runtime(
                plan.staging_dir, plan.manifest, install_packages=install_packages
            )
            self._trash_root.mkdir(parents=True, exist_ok=True)
            # Drop packaged data/ (if any) and normalize staged code/venv BEFORE the lock.
            # User data/ is not present yet, so this walk cannot freeze other apps.
            if staged_data.exists():
                shutil.rmtree(staged_data)
            _normalize_tree_permissions(plan.staging_dir)
            installed_size_bytes = _directory_size_bytes(
                plan.staging_dir,
                exclude_dirs=_HEAVY_RUNTIME_DIRS,
                max_entries=2000,
            )
            with self._lock:
                try:
                    if not (target.exists() and (target / "rocko-app.json").is_file()):
                        raise RockoAppError(
                            "apps.not_found",
                            f"App '{plan.app_id}' was removed during update preparation; run preflight again",
                            status=404,
                        )
                    current_receipt = self._read_install_receipt(target)
                    current_revision = int(current_receipt.get("revision", 1))
                    if current_revision != old_revision:
                        raise RockoAppError(
                            "apps.conflict",
                            f"App '{plan.app_id}' changed concurrently during update "
                            f"(revision {current_revision} != {old_revision}); run preflight again",
                            status=409,
                        )
                    with self._jobs_lock:
                        running_now = [j.job_id for j in self._active_jobs.values() if j.app_id == plan.app_id]
                    if running_now:
                        raise RockoAppError(
                            "apps.conflict",
                            f"Cannot update '{plan.app_id}' while background job(s) are active: {', '.join(running_now)}",
                            status=409,
                        )
                    receipt = {
                        "schema_version": 1,
                        "app_id": plan.app_id,
                        "version": plan.manifest.version,
                        "revision": old_revision + 1,
                        "enabled": bool(current_receipt.get("enabled", True)),
                        "content_sha256": plan.content_sha256,
                        "source_kind": plan.source_kind,
                        "source_label": plan.source_label,
                        "source_commit": plan.source_commit,
                        "installed_by": principal_id,
                        "installed_at_ns": int(current_receipt.get("installed_at_ns") or time.time_ns()),
                        "updated_at_ns": time.time_ns(),
                        "runtime_tier": plan.manifest.tier,
                        "venv_created": bool(runtime_lock.get("venv_created")),
                        "installed_size_bytes": installed_size_bytes,
                    }
                    self._write_install_receipt(plan.staging_dir, receipt)
                    _normalize_tree_permissions(plan.staging_dir / ".rocko")
                    if staged_data.exists():
                        shutil.rmtree(staged_data)
                    _write_update_journal("moving_data")
                    if old_data.is_dir():
                        try:
                            os.replace(old_data, staged_data)
                            data_moved = True
                        except OSError as exc:
                            if getattr(exc, "errno", None) != errno.EXDEV:
                                raise
                            shutil.copytree(old_data, staged_data, symlinks=True)
                    else:
                        _init_app_sqlite(staged_data / "app.sqlite3")
                    _write_update_journal("swapping_target")
                    os.replace(target, backup_dir)
                    swapped = True
                    _write_update_journal("installing_staged")
                    os.replace(plan.staging_dir, target)
                    tx_file.unlink(missing_ok=True)
                    journal_written = False
                    self._invalidate_size_cache(plan.app_id)
                except Exception:
                    # Restore data/ before this `with` releases the lock. Otherwise
                    # get_app/invoke/_init_app_sqlite can mkdir an empty target/data
                    # and rollback will refuse to replace the real tree onto it.
                    _rollback_update()
                    raise
            shutil.rmtree(backup_dir, ignore_errors=True)
            with self._lock:
                return self._summarize_installed_app(target, include_state=False)
        except Exception:
            _rollback_update()
            # Never rmtree staging while it still holds the only copy of user data/.
            if not (data_moved and staged_data.is_dir()):
                shutil.rmtree(plan.staging_dir, ignore_errors=True)
            raise

    def enable(
        self,
        *,
        app_id: str,
        enabled: bool,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            app_dir = self._app_dir(app_id)
            if not (app_dir / "rocko-app.json").is_file():
                raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
            receipt = self._read_install_receipt(app_dir)
            current_rev = int(receipt.get("revision", 1))
            if expected_revision is not None and current_rev != expected_revision:
                raise RockoAppError(
                    "apps.conflict",
                    f"App revision mismatch ({current_rev} != {expected_revision})",
                    status=409,
                )
            receipt["enabled"] = bool(enabled)
            receipt["revision"] = current_rev + 1
            self._write_install_receipt(app_dir, receipt)
            self._invalidate_size_cache(app_id)
            return self._summarize_installed_app(app_dir, include_state=False)

    def remove(
        self,
        *,
        app_id: str,
        expected_revision: int | None = None,
        keep_data: bool = False,
    ) -> dict[str, Any]:
        """Atomically move apps/<app_id>/ into .trash and delete it cleanly. Never touches shared components."""
        with self._lock:
            app_dir = self._app_dir(app_id)
            if not app_dir.is_dir():
                raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
            with self._jobs_lock:
                running_for_app = [
                    j.job_id for j in self._active_jobs.values() if j.app_id == app_id
                ]
            if running_for_app:
                raise RockoAppError(
                    "apps.conflict",
                    f"Cannot remove '{app_id}' while background job(s) are active: {', '.join(running_for_app)}",
                    status=409,
                )
            receipt = self._read_install_receipt(app_dir)
            current_rev = int(receipt.get("revision", 1))
            if expected_revision is not None and current_rev != expected_revision:
                raise RockoAppError(
                    "apps.conflict",
                    f"App revision mismatch ({current_rev} != {expected_revision})",
                    status=409,
                )
            data_bytes = _directory_size_bytes(
                app_dir / "data",
                exclude_dirs=_HEAVY_RUNTIME_DIRS,
                max_entries=2000,
            )
            recorded_total = _valid_installed_size_bytes(receipt.get("installed_size_bytes"))
            total_bytes = (
                recorded_total
                if recorded_total is not None
                else _directory_size_bytes(
                    app_dir,
                    exclude_dirs=_HEAVY_RUNTIME_DIRS,
                    max_entries=2000,
                )
            )
            self._trash_root.mkdir(parents=True, exist_ok=True)
            preserved_data_path: str | None = None
            if keep_data and (app_dir / "data").is_dir():
                preserved = self._trash_root / f"preserved-{app_id}-{uuid.uuid4().hex[:8]}"
                shutil.copytree(app_dir / "data", preserved, symlinks=True)
                preserved_data_path = str(preserved)
            op_id = f"rm-{app_id}-{uuid.uuid4().hex[:10]}"
            trash_dir = self._trash_root / op_id
            os.replace(app_dir, trash_dir)
            self._invalidate_size_cache(app_id)
            shutil.rmtree(trash_dir, ignore_errors=False)
            out: dict[str, Any] = {
                "removed": True,
                "app_id": app_id,
                "deleted_data_bytes": 0 if preserved_data_path else data_bytes,
                "deleted_total_bytes": total_bytes,
                "shared_components_untouched": True,
            }
            if preserved_data_path:
                out["preserved_data_path"] = preserved_data_path
            return out

    def scaffold_app(
        self,
        *,
        app_id: str,
        name: str,
        description: str = "A custom Rocko App.",
        tier: int = 0,
        uses_rocko_components: list[str] | None = None,
        python_requirements: list[str] | None = None,
        isolate_from_shared: bool = False,
        principal_id: str = "local",
    ) -> dict[str, Any]:
        """Create a ready-to-run local starter Rocko App under apps/<app_id>/."""
        if not APP_ID_PATTERN.fullmatch(app_id):
            raise RockoAppError("apps.invalid_request", "app_id must match ^[a-z0-9][a-z0-9-]{1,63}$")
        if tier not in (0, 1, 2):
            raise RockoAppError("apps.invalid_request", "tier must be 0, 1, or 2")
        comps = list(uses_rocko_components or [])
        reqs = list(python_requirements or [])
        perms = ["data.read", "data.write"]
        if comps:
            perms.append("component.use")
        manifest_obj: dict[str, Any] = {
            "schema_version": 1,
            "app_id": app_id,
            "name": name.strip() or app_id,
            "version": "0.1.0",
            "description": description.strip() or "A custom Rocko App.",
            "tier": tier,
            "uses_rocko_components": comps,
            "isolate_from_shared": bool(isolate_from_shared),
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": perms,
            "tools": [
                {
                    "name": "get_state",
                    "description": "Read the app's persisted JSON state.",
                    "handler": "state.get",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.read"],
                },
                {
                    "name": "save_state",
                    "description": "Update the app's persisted JSON state.",
                    "handler": "state.put",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.write"],
                },
            ],
            "source": {"kind": "local"},
        }
        if tier in (1, 2):
            manifest_obj["python"] = {
                "version": "3.14.7",
                "entrypoint": "src/main.py",
                "requirements": reqs,
            }
            manifest_obj["tools"].append(
                {
                    "name": "run_action",
                    "description": "Execute a custom Python tool inside the isolated app runtime.",
                    "handler": "python",
                    "input_schema": {
                        "type": "object",
                        "properties": {"payload": {"type": "string", "maxLength": 4000}},
                        "additionalProperties": False,
                    },
                    "output_schema": {
                        "type": "object",
                        "properties": {"echo": {"type": "string"}},
                        "additionalProperties": False,
                    },
                    "permissions": ["data.read"],
                }
            )
        validate_manifest_dict(manifest_obj, expected_app_id=app_id)
        with self._lock:
            staging = self._staging_root / f"scaffold-{uuid.uuid4().hex[:12]}"
            staging.mkdir(parents=True, exist_ok=True)
            try:
                (staging / "rocko-app.json").write_text(
                    json.dumps(manifest_obj, indent=2) + "\n", encoding="utf-8"
                )
                (staging / "ui").mkdir(parents=True, exist_ok=True)
                (staging / "ui" / "index.html").write_text(
                    _default_starter_html(app_id, name.strip() or app_id), encoding="utf-8"
                )
                (staging / "ui" / "app.js").write_text(
                    _default_starter_js(app_id, save_tool="save_state"), encoding="utf-8"
                )
                if tier in (1, 2):
                    (staging / "src").mkdir(parents=True, exist_ok=True)
                    (staging / "src" / "main.py").write_text(_default_starter_py(), encoding="utf-8")
                (staging / "README.md").write_text(
                    f"# {name.strip() or app_id}\n\n{description.strip()}\n", encoding="utf-8"
                )
                plan = self.preflight(
                    source_kind="local", local_path=str(staging), principal_id=principal_id
                )
                return self.install(
                    plan_id=plan["plan_id"],
                    principal_id=principal_id,
                    install_packages=False,
                )
            finally:
                shutil.rmtree(staging, ignore_errors=True)

    def wrap_github_repo(
        self,
        *,
        app_id: str,
        name: str,
        repo_url: str,
        upstream_commit: str | None = None,
        isolate_from_shared: bool = True,
        python_requirements: list[str] | None = None,
        principal_id: str = "local",
    ) -> dict[str, Any]:
        """Create an isolated Rocko App wrapper around an external GitHub repository."""
        owner, repo, _ref = parse_github_app_url(repo_url)
        slug = f"{owner}/{repo}"
        commit = (upstream_commit or ("0" * 40)).lower()
        if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
            raise RockoAppError("apps.invalid_request", "upstream_commit must be 40 hex chars")
        reqs = list(python_requirements or [])
        tier = 2 if reqs else 0
        manifest_obj: dict[str, Any] = {
            "schema_version": 1,
            "app_id": app_id,
            "name": name.strip() or repo,
            "version": "0.1.0",
            "description": f"Isolated Rocko App wrapper for {slug}.",
            "tier": tier,
            "uses_rocko_components": [],
            "isolate_from_shared": bool(isolate_from_shared) if tier == 2 else False,
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["data.read", "data.write"],
            "tools": [
                {
                    "name": "get_wrapper_state",
                    "description": "Read wrapper configuration and saved job notes.",
                    "handler": "state.get",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.read"],
                },
                {
                    "name": "save_wrapper_state",
                    "description": "Save wrapper configuration and job notes.",
                    "handler": "state.put",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.write"],
                },
            ],
            "source": {
                "kind": "wrapped",
                "upstream_repository": slug,
                "upstream_commit": commit,
            },
        }
        if tier == 2:
            manifest_obj["python"] = {
                "version": "3.14.7",
                "entrypoint": "src/main.py",
                "requirements": reqs,
            }
        validate_manifest_dict(manifest_obj, expected_app_id=app_id)
        with self._lock:
            staging = self._staging_root / f"wrap-{uuid.uuid4().hex[:12]}"
            staging.mkdir(parents=True, exist_ok=True)
            try:
                (staging / "rocko-app.json").write_text(
                    json.dumps(manifest_obj, indent=2) + "\n", encoding="utf-8"
                )
                (staging / "ui").mkdir(parents=True, exist_ok=True)
                (staging / "ui" / "index.html").write_text(
                    _default_starter_html(app_id, f"{name.strip() or repo} (Wrapped)"),
                    encoding="utf-8",
                )
                (staging / "ui" / "app.js").write_text(
                    _default_starter_js(app_id, save_tool="save_wrapper_state"), encoding="utf-8"
                )
                (staging / "upstream").mkdir(parents=True, exist_ok=True)
                (staging / "upstream" / "UPSTREAM.json").write_text(
                    json.dumps({"repository": slug, "commit": commit, "url": f"https://github.com/{slug}"}, indent=2)
                    + "\n",
                    encoding="utf-8",
                )
                if tier == 2:
                    (staging / "src").mkdir(parents=True, exist_ok=True)
                    (staging / "src" / "main.py").write_text(_default_starter_py(), encoding="utf-8")
                plan = self.preflight(
                    source_kind="local", local_path=str(staging), principal_id=principal_id
                )
                return self.install(
                    plan_id=plan["plan_id"],
                    principal_id=principal_id,
                    install_packages=False,
                )
            finally:
                shutil.rmtree(staging, ignore_errors=True)

    def invoke(
        self,
        *,
        app_id: str,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        actor: Mapping[str, str] | None = None,
        expected_revision: int | None = None,
        timeout_seconds: float = DEFAULT_INVOKE_TIMEOUT_S,
    ) -> dict[str, Any]:
        """Single shared execution path for Canvas UI and Rocko/sub-orq/worker agents."""
        if arguments is not None and not isinstance(arguments, Mapping):
            raise RockoAppError("apps.invalid_request", "arguments must be a JSON object", status=400)
        args = _thaw_json_value(arguments) if isinstance(arguments, Mapping) else {}
        actor_info = {
            "kind": str((actor or {}).get("kind") or "human"),
            "id": str((actor or {}).get("id") or "local"),
            "label": str((actor or {}).get("label") or "You"),
        }
        with self._lock:
            app_dir = self._app_dir(app_id)
            if not (app_dir / "rocko-app.json").is_file():
                raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
            receipt = self._read_install_receipt(app_dir)
            if not receipt.get("enabled", True):
                raise RockoAppError("apps.conflict", f"App '{app_id}' is disabled", status=409)
            manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_id)
            tool_spec = manifest.tool_by_name(tool)
            if tool_spec is None:
                raise RockoAppError("apps.not_found", f"Tool '{tool}' is not declared by '{app_id}'", status=404)
            # Empty state.put schemas allow arbitrary patches from scaffolded apps.
            if tool_spec.handler in ("state.get", "state.delete") or (
                tool_spec.handler == "state.put" and tool_spec.input_schema.get("properties")
            ):
                validate_tool_arguments(tool_spec.input_schema, args)
            db_path = app_dir / "data" / "app.sqlite3"
            if not db_path.is_file():
                _init_app_sqlite(db_path)

            if tool_spec.handler == "state.get":
                state_info = _read_app_state(db_path)
                return {
                    "ok": True,
                    "app_id": app_id,
                    "tool": tool,
                    "actor": actor_info,
                    "state_revision": state_info["state_revision"],
                    "result": state_info["state"],
                    "recent_activity": state_info["recent_activity"],
                }

            if tool_spec.handler == "state.put":
                replacement = args.get("state")
                patch = args.get("patch")
                replace_state = isinstance(replacement, Mapping)
                state = replacement if replace_state else patch if isinstance(patch, Mapping) else args
                updated = _mutate_app_state(
                    db_path,
                    new_state=state,
                    actor=actor_info,
                    tool=tool,
                    summary=f"{actor_info['label']} called {tool}",
                    expected_revision=expected_revision,
                    merge=not replace_state,
                )
                return {
                    "ok": True,
                    "app_id": app_id,
                    "tool": tool,
                    "actor": actor_info,
                    "state_revision": updated["state_revision"],
                    "result": updated["state"],
                    "recent_activity": updated["recent_activity"],
                }

            if tool_spec.handler == "state.delete":
                updated = _mutate_app_state(
                    db_path,
                    new_state={},
                    actor=actor_info,
                    tool=tool,
                    summary=f"{actor_info['label']} cleared state via {tool}",
                    expected_revision=expected_revision,
                )
                return {
                    "ok": True,
                    "app_id": app_id,
                    "tool": tool,
                    "actor": actor_info,
                    "state_revision": updated["state_revision"],
                    "result": updated["state"],
                    "recent_activity": updated["recent_activity"],
                }

            # Python handler (Tiers 1 & 2) — prepare under lock, then execute WITHOUT holding self._lock
            validated_args = validate_tool_arguments(tool_spec.input_schema, args)
            comp_res = self.resolver.resolve_components(manifest, include_site_paths=False)
            if comp_res.missing:
                raise RockoAppError(
                    "apps.missing_components",
                    "Install required Rocko components before running this app",
                    status=409,
                    details={"missing_components": list(comp_res.missing)},
                )
            wants_gpu = _tool_requires_gpu(manifest, tool_spec)
            min_vram_mb = int(manifest.resources.min_vram_mb) if manifest.resources else 0
            job_id = f"job-{uuid.uuid4().hex[:12]}"

        gpu_device: str | None = None
        gpu_lease_id: str | None = None
        if wants_gpu:
            if "gpu.use" not in manifest.permissions:
                raise RockoAppError(
                    "apps.permission_denied",
                    f"App '{app_id}' must declare 'gpu.use' permission to reserve a GPU",
                    status=403,
                )
            lease = self._acquire_gpu_lease(app_id, job_id, min_vram_mb, None)
            gpu_device = lease.get("device")
            gpu_lease_id = lease.get("lease_id")

        try:
            cmd, env = self.resolver.build_python_launch(
                app_dir,
                manifest,
                db_path=db_path,
                job_id=job_id,
                read_only=tool_spec.read_only,
                gpu_device=gpu_device,
                gpu_lease_id=gpu_lease_id,
            )
            stdin_payload = (
                json.dumps(
                    {"protocol": 1, "job_id": job_id, "tool": tool, "arguments": validated_args},
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
            effective_sync_timeout = max(1.0, min(60.0, float(timeout_seconds)))
            proc_p = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(app_dir),
                env=env,
                **_popen_isolated_kwargs(),
            )
            try:
                stdout_bytes, _stderr_bytes = proc_p.communicate(
                    input=stdin_payload, timeout=effective_sync_timeout
                )
            except subprocess.TimeoutExpired as exc:
                _terminate_pid_group(proc_p.pid, wait_proc=proc_p, grace_s=2.0)
                raise RockoAppError(
                    "apps.timeout", f"App tool '{tool}' exceeded timeout", status=504
                ) from exc
            except Exception:
                if os.name != "nt" or proc_p.poll() is None:
                    _terminate_pid_group(proc_p.pid, wait_proc=proc_p, grace_s=2.0)
                raise
            finally:
                for pipe in (proc_p.stdin, proc_p.stdout, proc_p.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except Exception:
                            pass
            if len(stdout_bytes) > MAX_INVOKE_STDOUT_BYTES:
                raise RockoAppError("apps.too_large", "App tool stdout exceeded 40 KiB limit", status=502)
            raw_lines = [ln for ln in stdout_bytes.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            final_resp: dict[str, Any] | None = None
            for ln in raw_lines:
                try:
                    parsed = json.loads(ln)
                except json.JSONDecodeError as exc:
                    raise RockoAppError("apps.protocol_error", "App tool returned invalid JSON", status=502) from exc
                if not isinstance(parsed, dict) or parsed.get("protocol") != 1 or parsed.get("job_id") != job_id:
                    raise RockoAppError("apps.protocol_error", "App tool response header mismatch", status=502)
                if parsed.get("type") == "progress":
                    continue
                if final_resp is not None:
                    raise RockoAppError(
                        "apps.protocol_error",
                        f"App tool '{tool}' returned multiple final responses",
                        status=502,
                    )
                final_resp = parsed
            if final_resp is None:
                raise RockoAppError(
                    "apps.protocol_error",
                    f"App tool '{tool}' returned no final protocol response (exit={proc_p.returncode})",
                    status=502,
                )
            if not final_resp.get("ok"):
                err = final_resp.get("error") or {}
                raise RockoAppError(
                    str(err.get("code") or "apps.tool_error"),
                    str(err.get("message") or "App tool failed"),
                    status=400,
                )
            inner_result = final_resp.get("result")
            inner_fail = _extract_inner_tool_failure(inner_result)
            if inner_fail is not None:
                raise RockoAppError(inner_fail[0], inner_fail[1], status=400)
            promoted_artifacts = self._auto_promote_tool_artifacts(
                app_id=app_id,
                app_dir=app_dir,
                result=inner_result,
                operation_id=job_id,
            )
            _record_app_activity(
                db_path,
                actor=actor_info,
                tool=tool,
                summary=f"Invoked Python tool '{tool}'",
            )
            state_info = _read_app_state(db_path)
            response: dict[str, Any] = {
                "ok": True,
                "app_id": app_id,
                "tool": tool,
                "job_id": job_id,
                "gpu_device": gpu_device,
                "actor": actor_info,
                "state_revision": state_info["state_revision"],
                "result": inner_result,
                "recent_activity": state_info["recent_activity"],
            }
            if promoted_artifacts:
                response["promoted_artifacts"] = promoted_artifacts
            return response
        finally:
            if gpu_lease_id:
                self._release_gpu_lease(gpu_lease_id)

    def _acquire_gpu_lease(
        self,
        app_id: str,
        job_id: str,
        min_vram_mb: int,
        preferred_device: str | None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if self._gpu_lease_acquire is not None:
            acquire_fn = self._gpu_lease_acquire
            lease: Any
            try:
                sig = inspect.signature(acquire_fn)
                accepts_timeout = (
                    "timeout_seconds" in sig.parameters
                    or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in sig.parameters.values()
                    )
                )
            except (TypeError, ValueError):
                accepts_timeout = False
            if accepts_timeout:
                lease = acquire_fn(
                    app_id,
                    job_id,
                    int(min_vram_mb),
                    preferred_device,
                    timeout_seconds=timeout_seconds,
                )
            else:
                lease = acquire_fn(app_id, job_id, int(min_vram_mb), preferred_device)
            if not isinstance(lease, Mapping) or not lease.get("lease_id"):
                raise RockoAppError(
                    "apps.gpu_unavailable",
                    f"Unable to reserve GPU for app '{app_id}'",
                    status=409,
                )
            lease_dict = {
                "lease_id": str(lease["lease_id"]),
                "device": str(lease.get("device") or preferred_device or "cuda:0"),
                "app_id": app_id,
                "job_id": job_id,
                "min_vram_mb": int(min_vram_mb),
            }
            with self._jobs_lock:
                self._active_gpu_leases[lease_dict["lease_id"]] = lease_dict
            return lease_dict
        lease_id = f"app-gpu-{uuid.uuid4().hex[:12]}"
        device = str(preferred_device or "cuda:0")
        lease_dict = {
            "lease_id": lease_id,
            "device": device,
            "app_id": app_id,
            "job_id": job_id,
            "min_vram_mb": int(min_vram_mb),
        }
        with self._jobs_lock:
            self._active_gpu_leases[lease_id] = lease_dict
        return lease_dict

    def _release_gpu_lease(self, lease_id: str) -> None:
        with self._jobs_lock:
            self._active_gpu_leases.pop(lease_id, None)
        if self._gpu_lease_release is not None:
            try:
                self._gpu_lease_release(lease_id)
            except Exception as exc:
                logger.warning("Failed to release GPU lease %s: %s", lease_id, exc)

    def start_job(
        self,
        *,
        app_id: str,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        actor: Mapping[str, str] | None = None,
        timeout_seconds: float | None = None,
        gpu_device: str | None = None,
        gpu_vram_mb: int | None = None,
    ) -> dict[str, Any]:
        """Launch a long-running Tier 1/2 Python tool as a concurrent background job with optional GPU lease."""
        if arguments is not None and not isinstance(arguments, Mapping):
            raise RockoAppError("apps.invalid_request", "arguments must be a JSON object", status=400)
        args = _thaw_json_value(arguments) if isinstance(arguments, Mapping) else {}
        actor_info = {
            "kind": str((actor or {}).get("kind") or "human"),
            "id": str((actor or {}).get("id") or "local"),
            "label": str((actor or {}).get("label") or "You"),
        }
        with self._lock:
            app_dir = self._app_dir(app_id)
            if not (app_dir / "rocko-app.json").is_file():
                raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
            receipt = self._read_install_receipt(app_dir)
            if not receipt.get("enabled", True):
                raise RockoAppError("apps.conflict", f"App '{app_id}' is disabled", status=409)
            manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_id)
            tool_spec = manifest.tool_by_name(tool)
            if tool_spec is None:
                raise RockoAppError("apps.not_found", f"Tool '{tool}' is not declared by '{app_id}'", status=404)
            if tool_spec.handler != "python":
                raise RockoAppError(
                    "apps.invalid_request",
                    f"Background jobs require a python handler (tool '{tool}' uses '{tool_spec.handler}')",
                    status=400,
                )
            validated_args = validate_tool_arguments(tool_spec.input_schema, args)
            comp_res = self.resolver.resolve_components(manifest, include_site_paths=False)
            if comp_res.missing:
                raise RockoAppError(
                    "apps.missing_components",
                    "Install required Rocko components before running this app",
                    status=409,
                    details={"missing_components": list(comp_res.missing)},
                )
            max_allowed_s = float(
                manifest.resources.max_timeout_seconds
                if manifest.resources is not None
                else DEFAULT_BACKGROUND_JOB_TIMEOUT_S
            )
            effective_timeout = (
                max_allowed_s
                if timeout_seconds is None
                else max(1.0, min(MAX_BACKGROUND_JOB_TIMEOUT_S, min(max_allowed_s, float(timeout_seconds))))
            )
            wants_gpu = (
                _tool_requires_gpu(manifest, tool_spec)
                or bool(gpu_device)
                or bool(gpu_vram_mb and int(gpu_vram_mb) > 0)
            )
            if wants_gpu and "gpu.use" not in manifest.permissions:
                raise RockoAppError(
                    "apps.permission_denied",
                    f"App '{app_id}' must declare 'gpu.use' permission to reserve a GPU",
                    status=403,
                )
            manifest_min_vram = int(manifest.resources.min_vram_mb) if manifest.resources else 0
            min_vram = max(manifest_min_vram, int(gpu_vram_mb)) if gpu_vram_mb is not None else manifest_min_vram
            db_path = app_dir / "data" / "app.sqlite3"
            if not db_path.is_file():
                _init_app_sqlite(db_path)
            job_id = f"job-{uuid.uuid4().hex[:12]}"
            handle = _RunningJobHandle(
                app_id=app_id,
                job_id=job_id,
                db_path=db_path,
                cancel_event=threading.Event(),
                gpu_lease_id=None,
            )
            # Reserve the concurrent job slot while still holding self._lock
            # (strict lock order: self._lock -> self._jobs_lock, matching update/remove)
            # so a concurrent remove()/update() cannot race between validation and slot reservation.
            with self._jobs_lock:
                if len(self._active_jobs) >= MAX_CONCURRENT_APP_JOBS:
                    raise RockoAppError(
                        "apps.busy",
                        f"Maximum concurrent app jobs ({MAX_CONCURRENT_APP_JOBS}) reached",
                        status=429,
                    )
                self._active_jobs[job_id] = handle

        reserved_device: str | None = None
        lease_id: str | None = None
        job_row_created = False
        try:
            if wants_gpu:
                lease = self._acquire_gpu_lease(
                    app_id,
                    job_id,
                    min_vram,
                    gpu_device,
                    timeout_seconds=effective_timeout,
                )
                reserved_device = lease.get("device")
                lease_id = lease.get("lease_id")
                with self._jobs_lock:
                    handle.gpu_lease_id = lease_id

            job_row = _create_job_row(
                db_path,
                job_id=job_id,
                tool=tool,
                actor=actor_info,
                gpu_device=reserved_device,
                gpu_lease_id=lease_id,
                timeout_seconds=effective_timeout,
            )
            job_row_created = True

            cmd, env = self.resolver.build_python_launch(
                app_dir,
                manifest,
                db_path=db_path,
                job_id=job_id,
                read_only=tool_spec.read_only,
                gpu_device=reserved_device,
                gpu_lease_id=lease_id,
            )
            stdin_payload = (
                json.dumps(
                    {"protocol": 1, "job_id": job_id, "tool": tool, "arguments": validated_args},
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
            log_path = app_dir / ".rocko" / "logs" / f"{job_id}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            if job_row_created:
                try:
                    _update_job_row(
                        db_path,
                        job_id,
                        status="failed",
                        progress_message=(str(exc) or "Job launch setup failed")[:240],
                        completed=True,
                        error={
                            "code": exc.code if isinstance(exc, RockoAppError) else "apps.launch_failed",
                            "message": (
                                exc.message if isinstance(exc, RockoAppError) else (str(exc) or "Job launch setup failed")
                            )[:400],
                        },
                        only_active=True,
                    )
                except Exception as db_exc:
                    logger.warning("Failed to mark aborted job %s as failed: %s", job_id, db_exc)
            with self._jobs_lock:
                self._active_jobs.pop(job_id, None)
            if lease_id:
                self._release_gpu_lease(lease_id)
            raise

        def _worker() -> None:
            proc: subprocess.Popen[bytes] | None = None
            timed_out = False
            timer: threading.Timer | None = None
            stderr_buf = bytearray()
            stderr_thread: threading.Thread | None = None

            def _finalize_job(
                *,
                status: str,
                progress_message: str,
                progress_pct: float | None = None,
                result: Any = None,
                set_result: bool = False,
                error: Mapping[str, Any] | None = None,
                cancelled_message: str = "Job cancelled",
            ) -> None:
                with handle.state_lock:
                    if handle.cancel_event.is_set():
                        if not handle.finalized:
                            _update_job_row(
                                db_path,
                                job_id,
                                status="cancelled",
                                progress_message="Cancelled",
                                completed=True,
                                error={"code": "apps.cancelled", "message": cancelled_message},
                            )
                            handle.finalized = True
                        return
                    if handle.finalized:
                        return
                    _update_job_row(
                        db_path,
                        job_id,
                        status=status,
                        progress_pct=progress_pct,
                        progress_message=progress_message,
                        completed=True,
                        result=result,
                        set_result=set_result,
                        error=error,
                    )
                    handle.finalized = True

            try:
                if handle.cancel_event.is_set():
                    _finalize_job(
                        status="cancelled",
                        progress_message="Cancelled",
                        error={"code": "apps.cancelled", "message": "Job cancelled before start"},
                        cancelled_message="Job cancelled before start",
                    )
                    return

                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=str(app_dir),
                    env=env,
                    **_popen_isolated_kwargs(),
                )
                with handle.proc_lock:
                    handle.proc = proc
                start_token, starttime, boot_id = _capture_pid_identity(proc.pid)
                _update_job_row(
                    db_path,
                    job_id,
                    pid=proc.pid,
                    pid_start_token=start_token,
                    pid_starttime=starttime,
                    pid_boot_id=boot_id,
                )

                # Early cancel check right after spawn (APP-14)
                if handle.cancel_event.is_set():
                    _terminate_pid_group(proc.pid, wait_proc=proc, grace_s=2.0)
                    _finalize_job(
                        status="cancelled",
                        progress_message="Cancelled",
                        error={"code": "apps.cancelled", "message": "Job cancelled"},
                    )
                    return

                def _drain_stderr(stream: Any) -> None:
                    try:
                        while True:
                            chunk = stream.read(4096)
                            if not chunk:
                                break
                            remaining = MAX_INVOKE_STDERR_BYTES - len(stderr_buf)
                            if remaining > 0:
                                stderr_buf.extend(chunk[:remaining])
                    except Exception:
                        pass

                assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
                stderr_thread = threading.Thread(
                    target=_drain_stderr, args=(proc.stderr,), name=f"rocko-app-err-{job_id}", daemon=True
                )
                stderr_thread.start()

                def _on_timeout() -> None:
                    nonlocal timed_out
                    timed_out = True
                    with handle.proc_lock:
                        p = handle.proc
                        if p is not None and (os.name != "nt" or p.poll() is None):
                            _terminate_pid_group(p.pid, wait_proc=None, grace_s=3.0)

                timer = threading.Timer(effective_timeout, _on_timeout)
                timer.daemon = True
                timer.start()

                try:
                    proc.stdin.write(stdin_payload)
                except BrokenPipeError:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass

                final_resp: dict[str, Any] | None = None
                log_bytes = 0
                with log_path.open("wb") as log_fh:
                    while True:
                        raw_line = proc.stdout.readline(MAX_JOB_LINE_BYTES + 1)
                        if not raw_line:
                            break
                        if len(raw_line) > MAX_JOB_LINE_BYTES:
                            _terminate_pid_group(proc.pid, wait_proc=proc, grace_s=2.0)
                            raise RockoAppError(
                                "apps.too_large",
                                "App job stdout line exceeded 2 MiB limit",
                                status=502,
                            )
                        if log_bytes < MAX_JOB_LOG_BYTES:
                            chunk = raw_line[: MAX_JOB_LOG_BYTES - log_bytes]
                            log_fh.write(chunk)
                            log_bytes += len(chunk)
                        text = raw_line.decode("utf-8", errors="replace").strip()
                        if not text:
                            continue
                        try:
                            parsed = json.loads(text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(parsed, dict) or parsed.get("protocol") != 1 or parsed.get("job_id") != job_id:
                            continue
                        if parsed.get("type") == "progress":
                            if not handle.cancel_event.is_set() and not handle.finalized:
                                try:
                                    _update_job_row(
                                        db_path,
                                        job_id,
                                        progress_pct=parsed.get("percent", 0.0),
                                        progress_message=str(parsed.get("message") or ""),
                                    )
                                except sqlite3.OperationalError as prog_exc:
                                    logger.warning(
                                        "Transient SQLite lock updating progress for job %s: %s",
                                        job_id,
                                        prog_exc,
                                    )
                        else:
                            final_resp = parsed
                    if stderr_thread is not None:
                        stderr_thread.join(timeout=5.0)
                    if stderr_buf and log_bytes < MAX_JOB_LOG_BYTES:
                        log_fh.write(b"\n--- stderr ---\n")
                        log_fh.write(bytes(stderr_buf[: MAX_JOB_LOG_BYTES - log_bytes]))
                try:
                    proc.wait(timeout=10.0)
                except subprocess.TimeoutExpired:
                    _terminate_pid_group(proc.pid, wait_proc=proc, grace_s=2.0)

                inner_result = final_resp.get("result") if isinstance(final_resp, Mapping) else None
                inner_fail = _extract_inner_tool_failure(inner_result) if final_resp and final_resp.get("ok") else None

                if handle.cancel_event.is_set():
                    _finalize_job(
                        status="cancelled",
                        progress_message="Cancelled",
                        error={"code": "apps.cancelled", "message": "Job cancelled"},
                    )
                elif timed_out:
                    _finalize_job(
                        status="failed",
                        progress_message="Timed out",
                        error={"code": "apps.timeout", "message": f"Job exceeded {effective_timeout:.0f}s timeout"},
                    )
                elif final_resp is None:
                    _finalize_job(
                        status="failed",
                        progress_message="No final response",
                        error={
                            "code": "apps.protocol_error",
                            "message": f"App job exited ({proc.returncode}) without final response",
                        },
                    )
                elif not final_resp.get("ok"):
                    err = final_resp.get("error") or {}
                    _finalize_job(
                        status="failed",
                        progress_message=str(err.get("message") or "Job failed")[:240],
                        error={
                            "code": str(err.get("code") or "apps.tool_error"),
                            "message": str(err.get("message") or "Job failed"),
                        },
                    )
                elif inner_fail is not None:
                    _finalize_job(
                        status="failed",
                        progress_message=inner_fail[1][:240],
                        result=inner_result,
                        set_result=True,
                        error={"code": inner_fail[0], "message": inner_fail[1]},
                    )
                else:
                    self._auto_promote_tool_artifacts(
                        app_id=app_id,
                        app_dir=app_dir,
                        result=inner_result,
                        operation_id=job_id,
                        cancel_check=handle.cancel_event.is_set,
                    )
                    if handle.cancel_event.is_set():
                        _finalize_job(
                            status="cancelled",
                            progress_message="Cancelled",
                            error={"code": "apps.cancelled", "message": "Job cancelled"},
                        )
                    else:
                        _finalize_job(
                            status="succeeded",
                            progress_pct=100.0,
                            progress_message="Completed",
                            result=inner_result,
                            set_result=True,
                        )
            except Exception as exc:
                _finalize_job(
                    status="failed",
                    progress_message=str(exc)[:240],
                    error={"code": "apps.job_error", "message": str(exc)[:400]},
                )
            finally:
                if timer is not None:
                    timer.cancel()
                if proc is not None and (os.name != "nt" or proc.poll() is None):
                    _terminate_pid_group(proc.pid, wait_proc=proc, grace_s=2.0)
                if stderr_thread is not None:
                    stderr_thread.join(timeout=2.0)
                if proc is not None:
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        if pipe is not None:
                            try:
                                pipe.close()
                            except Exception:
                                pass
                with self._jobs_lock:
                    self._active_jobs.pop(job_id, None)
                if lease_id:
                    self._release_gpu_lease(lease_id)

        thread = threading.Thread(target=_worker, name=f"rocko-app-{job_id}", daemon=True)
        handle.thread = thread
        thread.start()
        return {"ok": True, "app_id": app_id, "job": job_row}

    def get_job(self, *, app_id: str, job_id: str) -> dict[str, Any]:
        app_dir = self._app_dir(app_id)
        if not (app_dir / "rocko-app.json").is_file():
            raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
        row = _read_job_row(app_dir / "data" / "app.sqlite3", job_id)
        if row is None:
            raise RockoAppError("apps.not_found", f"Job '{job_id}' not found for '{app_id}'", status=404)
        return {"ok": True, "app_id": app_id, "job": row}

    def list_jobs(self, *, app_id: str, limit: int = 25) -> dict[str, Any]:
        app_dir = self._app_dir(app_id)
        if not (app_dir / "rocko-app.json").is_file():
            raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
        jobs = _list_job_rows(app_dir / "data" / "app.sqlite3", limit=limit)
        with self._jobs_lock:
            active_leases = [
                dict(v) for v in self._active_gpu_leases.values() if v.get("app_id") == app_id
            ]
        return {"ok": True, "app_id": app_id, "jobs": jobs, "active_gpu_leases": active_leases}

    def cancel_job(self, *, app_id: str, job_id: str) -> dict[str, Any]:
        app_dir = self._app_dir(app_id)
        if not (app_dir / "rocko-app.json").is_file():
            raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
        db_path = app_dir / "data" / "app.sqlite3"
        with self._jobs_lock:
            handle = self._active_jobs.get(job_id)
        if handle is not None and handle.app_id == app_id:
            with handle.state_lock:
                already_finalized = handle.finalized
                if not already_finalized:
                    handle.cancel_event.set()
            if not already_finalized:
                with handle.proc_lock:
                    proc = handle.proc
                    if proc is not None and (os.name != "nt" or proc.poll() is None):
                        _terminate_pid_group(proc.pid, wait_proc=None, grace_s=3.0)
                with handle.state_lock:
                    if not handle.finalized:
                        updated = _update_job_row(
                            db_path,
                            job_id,
                            status="cancelled",
                            progress_message="Cancelled",
                            completed=True,
                            error={"code": "apps.cancelled", "message": "Job cancelled"},
                        )
                        handle.finalized = True
                    else:
                        updated = _read_job_row(db_path, job_id)
                return {"ok": True, "app_id": app_id, "cancelled": True, "job": updated}
        existing = _read_job_row(db_path, job_id)
        if existing is None:
            raise RockoAppError("apps.not_found", f"Job '{job_id}' not found for '{app_id}'", status=404)
        return {"ok": True, "app_id": app_id, "cancelled": False, "job": existing}

    def read_public_asset(self, app_id: str, relative_path: str) -> tuple[bytes, str]:
        """Safely read an allowlisted static asset beneath apps/<app_id>/ui/."""
        app_dir = self._app_dir(app_id)
        if not (app_dir / "rocko-app.json").is_file():
            raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
        receipt = self._read_install_receipt(app_dir)
        if not receipt.get("enabled", True):
            raise RockoAppError("apps.forbidden", f"App '{app_id}' is disabled", status=403)
        manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_id)
        ui_root = (app_dir / "ui").resolve()
        cleaned = (relative_path or "").lstrip("/")
        if not cleaned:
            target = (app_dir / manifest.ui_entrypoint).resolve()
        else:
            safe_rel = validate_safe_relative_path(cleaned, field="asset_path", max_len=256)
            target = (ui_root / safe_rel).resolve()
        if target != ui_root and ui_root not in target.parents:
            raise RockoAppError("apps.forbidden", "Asset path escapes ui/ root", status=403)
        if target.is_symlink() or not target.is_file():
            raise RockoAppError("apps.not_found", "App asset not found", status=404)
        ext = target.suffix.lower()
        mime = ALLOWED_ASSET_EXTENSIONS.get(ext)
        if mime is None:
            raise RockoAppError("apps.unsupported_media_type", f"Asset type '{ext}' is not allowlisted", status=415)
        size = target.stat().st_size
        if size > MAX_PUBLIC_ASSET_BYTES:
            raise RockoAppError("apps.too_large", "App asset exceeds 2 MiB limit", status=413)
        return target.read_bytes(), mime

    def promote_artifact(
        self,
        app_id: str,
        relative_path: str,
        *,
        media_type: str | None = None,
        title: str | None = None,
        description: str | None = None,
        operation_id: str | None = None,
        actor: Mapping[str, str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Promote a verified file from <app_dir>/data/ into Agent Rocko's ProductArtifactStore CAS."""
        if self.artifact_store is None:
            raise RockoAppError(
                "apps.artifact_store_unavailable",
                "Product artifact store is not configured for Rocko Apps host",
                status=503,
            )

        with self._lock:
            app_dir = self._app_dir(app_id)
            raw_app_dir = self.apps_root / app_id
            try:
                app_st = os.lstat(raw_app_dir)
            except FileNotFoundError as exc:
                raise RockoAppError(
                    "apps.not_found", f"App '{app_id}' is not installed", status=404
                ) from exc
            if _is_symlink_or_junction(raw_app_dir, app_st) or not stat.S_ISDIR(app_st.st_mode):
                raise RockoAppError(
                    "apps.forbidden", f"App directory '{app_id}' must be a real directory", status=403
                )
            if not (app_dir / "rocko-app.json").is_file():
                raise RockoAppError(
                    "apps.not_found", f"App '{app_id}' is not installed", status=404
                )
            receipt = self._read_install_receipt(app_dir)
            if not receipt.get("enabled", True):
                raise RockoAppError(
                    "apps.conflict", f"App '{app_id}' is disabled", status=409
                )

        rel_posix, parts = _validate_promote_relative_path(relative_path)

        data_root = app_dir / "data"
        try:
            data_st = os.lstat(data_root)
        except FileNotFoundError as exc:
            raise RockoAppError(
                "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
            ) from exc
        if _is_symlink_or_junction(data_root, data_st):
            raise RockoAppError(
                "apps.forbidden",
                f"Symbolic links are not allowed in artifact path: {rel_posix}",
                status=403,
            )
        if not stat.S_ISDIR(data_st.st_mode):
            raise RockoAppError(
                "apps.not_found", f"Artifact file not found: {rel_posix}", status=404
            )

        sub_parts = parts[1:]
        target = data_root.joinpath(*sub_parts)
        file_fd, leaf_st = _open_data_file_nofollow(data_root, sub_parts, rel_posix)
        try:
            resolved_data = data_root.resolve()
            resolved_target = target.resolve()
            if resolved_target == resolved_data or resolved_data not in resolved_target.parents:
                raise RockoAppError(
                    "apps.forbidden", "Artifact path escapes data/ root", status=403
                )

            if leaf_st.st_size <= 0:
                raise RockoAppError(
                    "apps.invalid_request",
                    f"Artifact file is empty (0 bytes): {rel_posix}",
                    status=400,
                )
            if leaf_st.st_size > MAX_PROMOTE_ARTIFACT_BYTES:
                raise RockoAppError(
                    "apps.too_large",
                    f"Artifact file exceeds {MAX_PROMOTE_ARTIFACT_BYTES} byte limit",
                    status=413,
                )

            if media_type is None or (isinstance(media_type, str) and not media_type.strip()):
                resolved_media_type = PROMOTABLE_ARTIFACT_MEDIA_TYPES.get(
                    target.suffix.lower(),
                    "application/octet-stream",
                )
            else:
                if not isinstance(media_type, str):
                    raise RockoAppError(
                        "apps.invalid_request", "media_type must be a MIME string", status=400
                    )
                cleaned_mt = media_type.strip()
                if (
                    not cleaned_mt
                    or not _SAFE_MIME_TYPE_RE.fullmatch(cleaned_mt)
                    or cleaned_mt.lower() in _FORBIDDEN_PROMOTE_MIME_TYPES
                ):
                    raise RockoAppError(
                        "apps.invalid_request",
                        "media_type must be a valid safe MIME type",
                        status=400,
                    )
                resolved_media_type = cleaned_mt

            clean_title: str | None = None
            if title is not None:
                if not isinstance(title, str):
                    raise RockoAppError(
                        "apps.invalid_request", "title must be a string", status=400
                    )
                t = title.strip()
                if t:
                    if len(t) > 240 or PRINTABLE_CONTROL_PATTERN.search(t):
                        raise RockoAppError(
                            "apps.invalid_request",
                            "title must be printable text up to 240 characters",
                            status=400,
                        )
                    clean_title = t

            clean_description: str | None = None
            if description is not None:
                if not isinstance(description, str):
                    raise RockoAppError(
                        "apps.invalid_request", "description must be a string", status=400
                    )
                d = description.strip()
                if d:
                    if len(d) > 1000 or PRINTABLE_CONTROL_PATTERN.search(d):
                        raise RockoAppError(
                            "apps.invalid_request",
                            "description must be printable text up to 1000 characters",
                            status=400,
                        )
                    clean_description = d

            clean_operation_id: str | None = None
            if operation_id is not None:
                if not isinstance(operation_id, str):
                    raise RockoAppError(
                        "apps.invalid_request", "operation_id must be a string", status=400
                    )
                op = operation_id.strip()
                if op:
                    clean_operation_id = op

            metadata: dict[str, Any] = {
                "filename": target.name,
                "app_id": app_id,
                "relative_path": rel_posix,
            }
            if clean_title is not None:
                metadata["title"] = clean_title
            if clean_description is not None:
                metadata["description"] = clean_description

            def _open_pinned_stream() -> Any:
                dup_fd = os.dup(file_fd)
                os.lseek(dup_fd, 0, os.SEEK_SET)
                return os.fdopen(dup_fd, "rb")

            if cancel_check is not None and cancel_check():
                raise RockoAppError(
                    "apps.cancelled", "Artifact promotion cancelled", status=499
                )

            producer = f"rocko-app:{app_id}"
            try:
                put_stream = getattr(self.artifact_store, "_put_stream", None)
                if callable(put_stream):
                    manifest, created = put_stream(
                        stream_factory=_open_pinned_stream,
                        expected_size=leaf_st.st_size,
                        media_type=resolved_media_type,
                        producer=producer,
                        operation_id=clean_operation_id,
                        job_id=None,
                        parent_artifact_ids=(),
                        provenance=None,
                        metadata=metadata,
                        created_at_ns=None,
                        cancel_check=cancel_check,
                        expected_sha256=None,
                        expected_size_bytes=None,
                    )
                else:
                    manifest, created = self.artifact_store.ensure_file(
                        target,
                        media_type=resolved_media_type,
                        producer=producer,
                        operation_id=clean_operation_id,
                        metadata=metadata,
                    )
                if cancel_check is not None and cancel_check():
                    raise RockoAppError(
                        "apps.cancelled", "Artifact promotion cancelled", status=499
                    )
                verified = self.artifact_store.verify(manifest.artifact_id)
            except RockoAppError:
                raise
            except ProductArtifactConflict as exc:
                if cancel_check is not None and cancel_check():
                    raise RockoAppError(
                        "apps.cancelled", "Artifact promotion cancelled", status=499
                    ) from exc
                if "already exists" not in str(exc):
                    raise RockoAppError("apps.conflict", str(exc), status=409) from exc
                hasher = hashlib.sha256()
                with _open_pinned_stream() as fh:
                    while chunk := fh.read(1024 * 1024):
                        hasher.update(chunk)
                existing_id = f"sha256:{hasher.hexdigest()}"
                try:
                    verified = self.artifact_store.verify(existing_id)
                except Exception as verify_exc:
                    raise RockoAppError("apps.conflict", str(exc), status=409) from verify_exc
                created = False
            except ProductArtifactIntegrityError as exc:
                if cancel_check is not None and cancel_check():
                    raise RockoAppError(
                        "apps.cancelled", "Artifact promotion cancelled", status=499
                    ) from exc
                raise RockoAppError(
                    "apps.artifact_integrity_error", str(exc), status=500
                ) from exc
            except ProductArtifactError as exc:
                if cancel_check is not None and cancel_check():
                    raise RockoAppError(
                        "apps.cancelled", "Artifact promotion cancelled", status=499
                    ) from exc
                raise RockoAppError("apps.artifact_error", str(exc), status=500) from exc
            except (ValueError, TypeError) as exc:
                raise RockoAppError("apps.invalid_request", str(exc), status=400) from exc
            except Exception as exc:
                if cancel_check is not None and cancel_check():
                    raise RockoAppError(
                        "apps.cancelled", "Artifact promotion cancelled", status=499
                    ) from exc
                raise
        finally:
            os.close(file_fd)

        if actor is not None:
            actor_info = {
                "kind": str(actor.get("kind") or "human"),
                "id": str(actor.get("id") or "local"),
                "label": str(actor.get("label") or "You"),
            }
            _record_app_activity(
                app_dir / "data" / "app.sqlite3",
                actor=actor_info,
                tool="promote_artifact",
                summary=f"Promoted {rel_posix} to CAS ({verified.artifact_id[:19]}...)",
            )

        return {
            "ok": True,
            "app_id": app_id,
            "relative_path": rel_posix,
            "artifact_id": verified.artifact_id,
            "created": bool(created),
            "media_type": verified.media_type,
            "size_bytes": verified.size_bytes,
            "producer": verified.producer,
        }

    def _sha256_promotable_data_file(
        self,
        *,
        app_dir: Path,
        raw_app_dir: Path,
        rel_posix: str,
        cancel_check: Callable[[], bool] | None = None,
    ) -> str | None:
        """Safely compute SHA-256 of a candidate data/ file using O_NOFOLLOW without modifying CAS."""
        try:
            app_st = os.lstat(raw_app_dir)
            if _is_symlink_or_junction(raw_app_dir, app_st) or not stat.S_ISDIR(app_st.st_mode):
                return None
            data_root = app_dir / "data"
            data_st = os.lstat(data_root)
            if _is_symlink_or_junction(data_root, data_st) or not stat.S_ISDIR(data_st.st_mode):
                return None
            _, parts = _validate_promote_relative_path(rel_posix)
            sub_parts = parts[1:]
            fd, leaf_st = _open_data_file_nofollow(data_root, sub_parts, rel_posix)
        except (RockoAppError, OSError):
            return None

        fh = None
        try:
            if leaf_st.st_size <= 0 or leaf_st.st_size > MAX_PROMOTE_ARTIFACT_BYTES:
                return None
            hasher = hashlib.sha256()
            fh = os.fdopen(fd, "rb")
            with fh:
                while chunk := fh.read(256 * 1024):
                    if cancel_check is not None and cancel_check():
                        return None
                    hasher.update(chunk)
            return hasher.hexdigest()
        except OSError:
            return None
        finally:
            if fh is None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _auto_promote_tool_artifacts(
        self,
        *,
        app_id: str,
        app_dir: Path,
        result: Any,
        operation_id: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[dict[str, Any]]:
        """Automatically promote exported files under <app_dir>/data/ referenced by a tool result into CAS."""
        if self.artifact_store is None or result is None:
            return []
        if cancel_check is not None and cancel_check():
            return []

        raw_app_dir = self.apps_root / app_id
        promoted_list: list[dict[str, Any]] = []
        promoted_by_rel_path: dict[str, dict[str, Any]] = {}
        promoted_by_artifact_id: dict[str, dict[str, Any]] = {}
        failed_rel_paths: set[str] = set()
        unresolved_digests: list[
            tuple[str, int | None, str | None, Mapping[str, Any], str | None, str | None, str | None]
        ] = []
        nodes_visited = 0

        def _try_promote(
            rel_posix: str,
            *,
            media_type: str | None = None,
            title: str | None = None,
            description: str | None = None,
        ) -> dict[str, Any] | None:
            if cancel_check is not None and cancel_check():
                return None
            existing = promoted_by_rel_path.get(rel_posix)
            if existing is not None:
                return existing
            if rel_posix in failed_rel_paths:
                return None
            if len(promoted_list) >= MAX_AUTO_PROMOTE_ARTIFACTS_PER_CALL:
                return None
            promote_kwargs: dict[str, Any] = {
                "media_type": media_type,
                "title": title,
                "description": description,
                "operation_id": operation_id,
                "actor": None,
            }
            if cancel_check is not None:
                promote_kwargs["cancel_check"] = cancel_check
            try:
                receipt = self.promote_artifact(
                    app_id,
                    rel_posix,
                    **promote_kwargs,
                )
            except (RockoAppError, OSError) as exc:
                if cancel_check is not None and cancel_check():
                    return None
                failed_rel_paths.add(rel_posix)
                if isinstance(exc, RockoAppError) and exc.code in ("apps.forbidden", "apps.too_large"):
                    logger.warning(
                        "Skipped auto-promoting %s for app %s (%s): %s",
                        rel_posix,
                        app_id,
                        exc.code,
                        exc.message,
                    )
                return None
            promoted_by_rel_path[rel_posix] = receipt
            promoted_by_artifact_id[str(receipt["artifact_id"])] = receipt
            promoted_list.append(receipt)
            return receipt

        def _normalize_candidate_pairs(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
            normalized: list[tuple[str, str]] = []
            for k_low, raw_val in pairs:
                rel_p = _normalize_auto_promote_relative_path(app_dir, raw_app_dir, raw_val)
                if rel_p is not None:
                    normalized.append((k_low, rel_p))
            return normalized

        def _disambiguate_by_media_type(rels: list[str], mt_hint: str | None) -> str | None:
            if len(rels) == 1:
                return rels[0]
            if len(rels) > 1 and mt_hint is not None:
                mt_lower = mt_hint.lower()
                exact = [
                    r
                    for r in rels
                    if PROMOTABLE_ARTIFACT_MEDIA_TYPES.get(Path(r).suffix.lower()) == mt_lower
                ]
                if len(exact) == 1:
                    return exact[0]
                compatible = [
                    r
                    for r in rels
                    if PROMOTABLE_ARTIFACT_MEDIA_TYPES.get(Path(r).suffix.lower())
                    in (None, mt_lower)
                ]
                if len(compatible) == 1:
                    return compatible[0]
            return None

        def _walk(node: Any, depth: int, *, in_collection: bool = False) -> None:
            nonlocal nodes_visited
            if (
                (cancel_check is not None and cancel_check())
                or depth > MAX_AUTO_PROMOTE_SCAN_DEPTH
                or nodes_visited >= MAX_AUTO_PROMOTE_SCAN_NODES
            ):
                return
            nodes_visited += 1

            if isinstance(node, str):
                if depth == 0 or in_collection or _is_explicit_app_data_path(app_dir, raw_app_dir, node):
                    rel_posix = _normalize_auto_promote_relative_path(app_dir, raw_app_dir, node)
                    if rel_posix is not None:
                        _try_promote(rel_posix)
                return

            if isinstance(node, (list, tuple)):
                for item in node:
                    if (cancel_check is not None and cancel_check()) or nodes_visited >= MAX_AUTO_PROMOTE_SCAN_NODES:
                        break
                    if isinstance(item, str):
                        if depth == 0 or in_collection or _is_explicit_app_data_path(app_dir, raw_app_dir, item):
                            rel_posix = _normalize_auto_promote_relative_path(app_dir, raw_app_dir, item)
                            if rel_posix is not None:
                                _try_promote(rel_posix)
                    elif isinstance(item, (Mapping, list, tuple)):
                        _walk(item, depth + 1, in_collection=in_collection)
                return

            if not isinstance(node, Mapping):
                return

            reported_sha = _extract_node_sha256(node)
            reported_size = _extract_node_size_bytes(node)
            node_media_type = _sanitize_auto_promote_media_type(
                node.get("media_type") or node.get("mime_type") or node.get("content_type")
            )
            node_title = _sanitize_auto_promote_text(
                node.get("title") or node.get("label"),
                max_len=240,
            )
            node_desc = _sanitize_auto_promote_text(node.get("description"), max_len=1000)
            has_node_meta = (
                node_media_type is not None or node_title is not None or node_desc is not None
            )

            has_primary_field = False
            primary_candidates: list[tuple[str, str]] = []
            secondary_path_candidates: list[tuple[str, str]] = []
            ancillary_candidates: list[tuple[str, str]] = []
            collection_candidates: list[tuple[str, str]] = []
            bare_filename_candidates: list[tuple[str, str]] = []
            digest_sibling_candidates: list[tuple[str, str]] = []
            filename_hint: str | None = None

            for raw_key, val in node.items():
                key = str(raw_key)
                kl = key.lower()
                if kl in _AUTO_PROMOTE_PRIMARY_PATH_KEYS:
                    has_primary_field = True
                if isinstance(val, str):
                    if kl in ("filename", "file", "name") and val and len(val) <= 255:
                        base_name = val.replace("\\", "/").rsplit("/", 1)[-1]
                        if base_name and filename_hint is None:
                            filename_hint = base_name
                    if kl in _AUTO_PROMOTE_PRIMARY_PATH_KEYS:
                        primary_candidates.append((kl, val))
                    elif kl in ("filename", "file"):
                        if "/" in val or "\\" in val:
                            secondary_path_candidates.append((kl, val))
                        else:
                            bare_filename_candidates.append((kl, val))
                    elif _is_auto_promote_ancillary_key(kl):
                        ancillary_candidates.append((kl, val))
                    elif _is_auto_promote_path_key(kl):
                        secondary_path_candidates.append((kl, val))
                    elif not in_collection and _is_explicit_app_data_path(app_dir, raw_app_dir, val):
                        ancillary_candidates.append((kl, val))
                    elif in_collection and kl not in _AUTO_PROMOTE_NON_PATH_KEYS:
                        collection_candidates.append((kl, val))
                    elif reported_sha is not None and kl not in _AUTO_PROMOTE_NON_PATH_KEYS:
                        digest_sibling_candidates.append((kl, val))
                elif isinstance(val, (list, tuple)) and _is_auto_promote_string_list_key(kl):
                    for elem in val:
                        if isinstance(elem, str):
                            collection_candidates.append((kl, elem))

            norm_primary = _normalize_candidate_pairs(primary_candidates)
            norm_secondary_path = _normalize_candidate_pairs(secondary_path_candidates)
            norm_ancillary = _normalize_candidate_pairs(ancillary_candidates)
            norm_collection = _normalize_candidate_pairs(collection_candidates)
            norm_digest_sibling = _normalize_candidate_pairs(digest_sibling_candidates)
            all_norm = [
                *norm_primary,
                *norm_secondary_path,
                *norm_ancillary,
                *norm_collection,
                *norm_digest_sibling,
            ]

            described_rel_posix: str | None = None
            if has_node_meta and all_norm:
                if reported_sha is not None:
                    expected_aid = f"sha256:{reported_sha}"
                    seen_checked: set[str] = set()
                    for _kl, rel_p in all_norm:
                        if rel_p in seen_checked:
                            continue
                        seen_checked.add(rel_p)
                        existing_rec = promoted_by_rel_path.get(rel_p)
                        if existing_rec is not None:
                            if existing_rec.get("artifact_id") == expected_aid:
                                described_rel_posix = rel_p
                                break
                            continue
                        cand_sha = self._sha256_promotable_data_file(
                            app_dir=app_dir,
                            raw_app_dir=raw_app_dir,
                            rel_posix=rel_p,
                            cancel_check=cancel_check,
                        )
                        if cand_sha == reported_sha:
                            described_rel_posix = rel_p
                            break
                else:
                    distinct_primary = list(dict.fromkeys(r for _k, r in norm_primary))
                    if distinct_primary:
                        described_rel_posix = _disambiguate_by_media_type(
                            distinct_primary, node_media_type
                        )
                    elif not has_primary_field:
                        distinct_secondary = list(
                            dict.fromkeys(r for _k, r in norm_secondary_path)
                        )
                        if distinct_secondary:
                            described_rel_posix = _disambiguate_by_media_type(
                                distinct_secondary, node_media_type
                            )
                        elif not norm_collection:
                            distinct_ancillary = list(
                                dict.fromkeys(r for _k, r in norm_ancillary)
                            )
                            if len(distinct_ancillary) == 1:
                                r_anc = distinct_ancillary[0]
                                known_mt = PROMOTABLE_ARTIFACT_MEDIA_TYPES.get(
                                    Path(r_anc).suffix.lower()
                                )
                                if (
                                    node_media_type is None
                                    or known_mt is None
                                    or known_mt == node_media_type.lower()
                                ):
                                    described_rel_posix = r_anc

            node_receipts: list[tuple[str, dict[str, Any]]] = []
            for kl, rel_posix in all_norm:
                if cancel_check is not None and cancel_check():
                    return
                if filename_hint is None:
                    filename_hint = rel_posix.rsplit("/", 1)[-1]
                is_described = described_rel_posix is not None and rel_posix == described_rel_posix
                receipt = _try_promote(
                    rel_posix,
                    media_type=node_media_type if is_described else None,
                    title=node_title if is_described else None,
                    description=node_desc if is_described else None,
                )
                if receipt is not None:
                    node_receipts.append((kl, receipt))

            if not node_receipts and reported_sha is None and bare_filename_candidates:
                norm_bare = _normalize_candidate_pairs(bare_filename_candidates)
                distinct_bare = list(dict.fromkeys(r for _k, r in norm_bare))
                bare_described = (
                    _disambiguate_by_media_type(distinct_bare, node_media_type)
                    if (has_node_meta and not has_primary_field)
                    else None
                )
                for kl, rel_posix in norm_bare:
                    if cancel_check is not None and cancel_check():
                        return
                    is_described = bare_described is not None and rel_posix == bare_described
                    receipt = _try_promote(
                        rel_posix,
                        media_type=node_media_type if is_described else None,
                        title=node_title if is_described else None,
                        description=node_desc if is_described else None,
                    )
                    if receipt is not None:
                        node_receipts.append((kl, receipt))

            if reported_sha is not None:
                expected_aid = f"sha256:{reported_sha}"
                matched_receipt = next(
                    (rec for _k, rec in node_receipts if rec.get("artifact_id") == expected_aid),
                    None,
                )
                if matched_receipt is None:
                    matched_receipt = promoted_by_artifact_id.get(expected_aid)
                if matched_receipt is not None:
                    if isinstance(node, dict) and not node.get("artifact_id"):
                        node["artifact_id"] = expected_aid
                else:
                    unresolved_digests.append(
                        (
                            reported_sha,
                            reported_size,
                            filename_hint,
                            node,
                            node_media_type,
                            node_title,
                            node_desc,
                        )
                    )
            elif node_receipts and isinstance(node, dict):
                distinct_receipts: list[dict[str, Any]] = []
                seen_aids: set[str] = set()
                for _kl, rec in node_receipts:
                    aid = str(rec["artifact_id"])
                    if aid not in seen_aids:
                        seen_aids.add(aid)
                        distinct_receipts.append(rec)
                if len(distinct_receipts) == 1:
                    if not node.get("artifact_id"):
                        node["artifact_id"] = distinct_receipts[0]["artifact_id"]
                else:
                    primary_distinct: list[dict[str, Any]] = []
                    seen_primary: set[str] = set()
                    for kl, rec in node_receipts:
                        if kl in _AUTO_PROMOTE_PRIMARY_PATH_KEYS:
                            aid = str(rec["artifact_id"])
                            if aid not in seen_primary:
                                seen_primary.add(aid)
                                primary_distinct.append(rec)
                    if len(primary_distinct) == 1:
                        if not node.get("artifact_id"):
                            node["artifact_id"] = primary_distinct[0]["artifact_id"]
                    elif "artifact_ids" not in node:
                        node["artifact_ids"] = [rec["artifact_id"] for rec in distinct_receipts]

            for raw_key, val in node.items():
                if (cancel_check is not None and cancel_check()) or nodes_visited >= MAX_AUTO_PROMOTE_SCAN_NODES:
                    break
                if isinstance(val, (Mapping, list, tuple)):
                    child_in_collection = _is_auto_promote_string_list_key(str(raw_key).lower())
                    _walk(val, depth + 1, in_collection=child_in_collection)

        _walk(result, 0)

        if (
            (cancel_check is None or not cancel_check())
            and unresolved_digests
            and len(promoted_list) < MAX_AUTO_PROMOTE_ARTIFACTS_PER_CALL
        ):
            pending_by_sha: dict[
                str,
                list[tuple[int | None, str | None, Mapping[str, Any], str | None, str | None, str | None]],
            ] = {}
            for sha, sz, fn_hint, node, mt, ttl, dsc in unresolved_digests:
                aid = f"sha256:{sha}"
                if aid in promoted_by_artifact_id:
                    if isinstance(node, dict) and not node.get("artifact_id"):
                        node["artifact_id"] = aid
                    continue
                if self._artifact_exists_in_store(aid):
                    if isinstance(node, dict) and not node.get("artifact_id"):
                        node["artifact_id"] = aid
                    continue
                pending_by_sha.setdefault(sha, []).append((sz, fn_hint, node, mt, ttl, dsc))

            if pending_by_sha:
                self._fallback_promote_by_digests(
                    app_id=app_id,
                    app_dir=app_dir,
                    raw_app_dir=raw_app_dir,
                    pending_by_sha=pending_by_sha,
                    try_promote=_try_promote,
                    skip_rel_paths=set(promoted_by_rel_path) | failed_rel_paths,
                    cancel_check=cancel_check,
                )

        return promoted_list

    def _artifact_exists_in_store(self, artifact_id: str) -> bool:
        if self.artifact_store is None:
            return False
        try:
            get_fn = getattr(self.artifact_store, "get", None)
            if callable(get_fn) and get_fn(artifact_id) is None:
                return False
            self.artifact_store.verify(artifact_id)
            return True
        except Exception:
            return False

    def _fallback_promote_by_digests(
        self,
        *,
        app_id: str,
        app_dir: Path,
        raw_app_dir: Path,
        pending_by_sha: dict[
            str,
            list[tuple[int | None, str | None, Mapping[str, Any], str | None, str | None, str | None]],
        ],
        try_promote: Callable[..., dict[str, Any] | None],
        skip_rel_paths: set[str],
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Bounded O_NOFOLLOW scan of <app_dir>/data/ for reported SHA-256 digests without explicit paths."""
        if cancel_check is not None and cancel_check():
            return
        try:
            app_st = os.lstat(raw_app_dir)
            if _is_symlink_or_junction(raw_app_dir, app_st) or not stat.S_ISDIR(app_st.st_mode):
                return
            data_root = app_dir / "data"
            data_st = os.lstat(data_root)
            if _is_symlink_or_junction(data_root, data_st) or not stat.S_ISDIR(data_st.st_mode):
                return
        except OSError:
            return

        wanted_sizes = {
            sz
            for items in pending_by_sha.values()
            for sz, _fn, _n, _mt, _t, _d in items
            if sz is not None
        }
        wanted_names = {
            fn
            for items in pending_by_sha.values()
            for _sz, fn, _n, _mt, _t, _d in items
            if fn
        }

        candidates: list[tuple[tuple[int, int, int], str, tuple[str, ...], int]] = []
        stack: list[tuple[Path, tuple[str, ...]]] = [(data_root, ())]
        seen_entries = 0

        while stack and seen_entries < MAX_AUTO_PROMOTE_FALLBACK_ENTRIES:
            if cancel_check is not None and cancel_check():
                return
            cur_dir, rel_parts = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    for entry in it:
                        if seen_entries >= MAX_AUTO_PROMOTE_FALLBACK_ENTRIES:
                            break
                        seen_entries += 1
                        name = entry.name
                        if not name or name in {".", ".."}:
                            continue
                        try:
                            est = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        entry_path = cur_dir / name
                        if _is_symlink_or_junction(entry_path, est):
                            continue
                        next_parts = (*rel_parts, name)
                        if stat.S_ISDIR(est.st_mode):
                            if len(next_parts) == 1 and name.lower() == "cache":
                                continue
                            if name in _HEAVY_RUNTIME_DIRS:
                                continue
                            stack.append((entry_path, next_parts))
                        elif stat.S_ISREG(est.st_mode):
                            if est.st_size <= 0 or est.st_size > MAX_PROMOTE_ARTIFACT_BYTES:
                                continue
                            rel_posix = "data/" + "/".join(next_parts)
                            if rel_posix in skip_rel_paths:
                                continue
                            try:
                                _validate_promote_relative_path(rel_posix)
                            except RockoAppError:
                                continue
                            size_rank = 1 if est.st_size in wanted_sizes else 0
                            name_rank = 1 if name in wanted_names else 0
                            priority = (size_rank, name_rank, int(est.st_mtime_ns))
                            candidates.append((priority, rel_posix, next_parts, int(est.st_size)))
            except OSError:
                continue

        if not candidates:
            return

        candidates.sort(key=lambda item: item[0], reverse=True)
        remaining_shas = set(pending_by_sha)
        hashed_bytes = 0

        for _prio, rel_posix, sub_parts, file_size in candidates:
            if not remaining_shas or (cancel_check is not None and cancel_check()):
                break
            if hashed_bytes + file_size > MAX_AUTO_PROMOTE_FALLBACK_HASH_BYTES:
                continue
            try:
                fd, _fst = _open_data_file_nofollow(data_root, sub_parts, rel_posix)
            except RockoAppError:
                continue
            hasher = hashlib.sha256()
            read_ok = False
            fh = None
            try:
                fh = os.fdopen(fd, "rb")
                with fh:
                    while chunk := fh.read(256 * 1024):
                        if cancel_check is not None and cancel_check():
                            return
                        hasher.update(chunk)
                        hashed_bytes += len(chunk)
                read_ok = True
            except OSError:
                if fh is None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                read_ok = False
            if not read_ok:
                continue
            digest = hasher.hexdigest()
            if digest not in remaining_shas:
                continue
            waiters = pending_by_sha[digest]
            mt0 = next((mt for _s, _f, _n, mt, _t, _d in waiters if mt is not None), None)
            ttl0 = next((ttl for _s, _f, _n, _m, ttl, _d in waiters if ttl is not None), None)
            dsc0 = next((dsc for _s, _f, _n, _m, _t, dsc in waiters if dsc is not None), None)
            receipt = try_promote(
                rel_posix,
                media_type=mt0,
                title=ttl0,
                description=dsc0,
            )
            if receipt is not None:
                for _sz, _fn, waiter_node, _mt, _ttl, _dsc in waiters:
                    if isinstance(waiter_node, dict) and not waiter_node.get("artifact_id"):
                        waiter_node["artifact_id"] = receipt["artifact_id"]
                remaining_shas.discard(digest)

    def search_github_apps(
        self,
        *,
        query: str = "",
        topic: str = DEFAULT_GITHUB_TOPIC,
        page: int = 1,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search GitHub repositories tagged with topic:agent-rocko-app (untrusted metadata)."""
        cleaned_query = str(query or "").strip()[:200]
        cleaned_topic = str(topic or DEFAULT_GITHUB_TOPIC).strip().lower()
        if not cleaned_topic or not APP_ID_PATTERN.fullmatch(cleaned_topic):
            cleaned_topic = DEFAULT_GITHUB_TOPIC
        safe_page = max(1, min(100, int(page)))
        safe_limit = max(1, min(50, int(limit)))
        if self._github_searcher is not None:
            res = self._github_searcher(cleaned_query, safe_page, safe_limit)
            if res is not None:
                return res
        q_expr = f"topic:{cleaned_topic}" + (f" {cleaned_query}" if cleaned_query else "")
        params = urllib.parse.urlencode(
            {"q": q_expr, "sort": "updated", "order": "desc", "per_page": safe_limit, "page": safe_page}
        )
        req = urllib.request.Request(
            f"https://api.github.com/search/repositories?{params}",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "Agent-Rocko-Apps/1",
            },
        )
        opener = urllib.request.build_opener(_AllowedHostRedirectHandler())
        try:
            with opener.open(req, timeout=15) as resp:
                data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            raise RockoAppError(
                "apps.github_rate_limited" if exc.code in (403, 429) else "apps.github_error",
                f"GitHub search failed with HTTP {exc.code}",
                status=429 if exc.code in (403, 429) else 502,
                details={"retry_after": retry_after} if retry_after else None,
            ) from exc
        except Exception as exc:
            raise RockoAppError("apps.github_error", f"GitHub search failed: {exc}", status=502) from exc
        raw_items = data.get("items") if isinstance(data, Mapping) else []
        filtered: list[dict[str, Any]] = []
        for item in raw_items or []:
            if not isinstance(item, Mapping):
                continue
            topics = [str(t).lower() for t in (item.get("topics") or [])]
            if cleaned_topic not in topics:
                continue
            filtered.append(
                {
                    "full_name": item.get("full_name"),
                    "description": item.get("description") or "",
                    "html_url": item.get("html_url"),
                    "default_branch": item.get("default_branch") or "main",
                    "topics": topics,
                    "stars": int(item.get("stargazers_count") or 0),
                    "license": (item.get("license") or {}).get("spdx_id")
                    if isinstance(item.get("license"), Mapping)
                    else None,
                    "updated_at": item.get("updated_at"),
                    "archived": bool(item.get("archived")),
                }
            )
        return {
            "untrusted": True,
            "topic": cleaned_topic,
            "query": cleaned_query,
            "items": filtered[:safe_limit],
            "total_count": int(data.get("total_count", len(filtered))) if isinstance(data, Mapping) else len(filtered),
            "incomplete_results": bool(data.get("incomplete_results")) if isinstance(data, Mapping) else False,
            "page": safe_page,
            "has_next_page": len(filtered) >= safe_limit,
        }

    def publish_preview(
        self,
        *,
        app_id: str,
        repo_name: str | None = None,
        description: str | None = None,
        visibility: str = "private",
    ) -> dict[str, Any]:
        """Collect distributable files, scan for secrets, and preview a GitHub publish."""
        with self._lock:
            app_dir = self._app_dir(app_id)
            manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_id)
            files = collect_distributable_files(app_dir)
            secret_findings = scan_distributable_files_for_secrets(files)
            clean_repo = (repo_name or app_id).strip()
            clean_desc = strip_ai_contributor_trailers(
                (description if description is not None else manifest.description) or manifest.name
            ).strip()
            commit_msg = strip_ai_contributor_trailers(
                f"Publish Rocko App {manifest.name} v{manifest.version}"
            ).strip()
            return {
                "app_id": manifest.app_id,
                "name": manifest.name,
                "version": manifest.version,
                "repo_name": clean_repo,
                "description": clean_desc,
                "visibility": "public" if visibility == "public" else "private",
                "topic": DEFAULT_GITHUB_TOPIC,
                "commit_message": commit_msg,
                "files": [{"path": p, "bytes": len(b)} for p, b in files],
                "excluded_private_dirs": sorted(PRIVATE_TOP_LEVEL_DIRS),
                "secret_findings": secret_findings,
                "publish_blocked": len(secret_findings) > 0,
                "attribution_clean": True,
            }

    def publish(
        self,
        *,
        app_id: str,
        repo_name: str | None = None,
        description: str | None = None,
        visibility: str = "private",
    ) -> dict[str, Any]:
        """Publish exact scanned distributable app files via the configured GitHub publisher (blocks on secrets)."""
        with self._lock:
            app_dir = self._app_dir(app_id)
            manifest = load_manifest_file(app_dir / "rocko-app.json", expected_app_id=app_id)
            files = collect_distributable_files(app_dir)
        secret_findings = scan_distributable_files_for_secrets(files)
        clean_repo = (repo_name or app_id).strip()
        clean_desc = strip_ai_contributor_trailers(
            (description if description is not None else manifest.description) or manifest.name
        ).strip()
        commit_msg = strip_ai_contributor_trailers(
            f"Publish Rocko App {manifest.name} v{manifest.version}"
        ).strip()
        preview = {
            "app_id": manifest.app_id,
            "name": manifest.name,
            "version": manifest.version,
            "repo_name": clean_repo,
            "description": clean_desc,
            "visibility": "public" if visibility == "public" else "private",
            "topic": DEFAULT_GITHUB_TOPIC,
            "commit_message": commit_msg,
            "files": [{"path": p, "bytes": len(b)} for p, b in files],
            "excluded_private_dirs": sorted(PRIVATE_TOP_LEVEL_DIRS),
            "secret_findings": secret_findings,
            "publish_blocked": len(secret_findings) > 0,
            "attribution_clean": True,
        }
        if preview["publish_blocked"]:
            raise RockoAppError(
                "apps.secret_detected",
                "Publish blocked: potential secret found in distributable files",
                status=400,
                details={"secret_findings": preview["secret_findings"]},
            )
        payload = {
            **preview,
            "file_contents": [
                {"path": p, "content_bytes": b} for p, b in files
            ],
        }
        if self._github_publisher is None:
            raise RockoAppError(
                "apps.github_not_connected",
                "Connect a GitHub account in Settings -> Connections before publishing apps",
                status=503,
            )
        receipt = self._github_publisher(payload)
        return {
            "published": True,
            "app_id": app_id,
            "topic": DEFAULT_GITHUB_TOPIC,
            "attribution_clean": True,
            **receipt,
        }


def _default_starter_html(app_id: str, title: str) -> str:
    safe_title = title.replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{safe_title}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #0f141d; color: #e8eef7; }}
    .card {{ background: #161d29; border: 1px solid #2a3548; border-radius: 10px; padding: 14px; max-width: 720px; }}
    h1 {{ font-size: 18px; margin: 0 0 8px; }}
    textarea {{ width: 100%; min-height: 120px; background: #0b1018; color: #e8eef7; border: 1px solid #2a3548; border-radius: 6px; padding: 8px; box-sizing: border-box; }}
    button {{ margin-top: 8px; background: #2f6feb; color: #fff; border: 0; border-radius: 6px; padding: 8px 14px; cursor: pointer; font-weight: 600; }}
    .meta {{ font-size: 12px; color: #96a5bc; margin-top: 8px; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{safe_title}</h1>
    <textarea id="note" placeholder="Shared notes editable by you and Rocko..."></textarea>
    <div><button id="save-btn" type="button">Save state</button></div>
    <div class="meta" id="status">Connecting to Rocko bridge...</div>
  </div>
  <script type="module" src="./app.js"></script>
</body>
</html>
"""


def _default_starter_js(app_id: str, *, save_tool: str = "save_state") -> str:
    return f"""const APP_ID = {json.dumps(app_id)};
let sessionNonce = null;
let hostOrigin = "*";
let stateRevision = 1;
const noteEl = document.getElementById("note");
const statusEl = document.getElementById("status");
const saveBtn = document.getElementById("save-btn");

window.addEventListener("message", (event) => {{
  if (event.source !== window.parent) return;
  const msg = event.data;
  if (!msg || msg.protocol !== "rocko-app-bridge" || msg.version !== 1 || msg.app_id !== APP_ID) return;
  if (msg.type === "host.init") {{
    if (typeof msg.session_nonce !== "string" || !msg.session_nonce) return;
    if (sessionNonce !== null && hostOrigin !== "*" && event.origin !== hostOrigin) return;
    sessionNonce = msg.session_nonce;
    hostOrigin =
      event.origin && event.origin !== "null"
        ? event.origin
        : typeof msg.host_origin === "string" && msg.host_origin
          ? msg.host_origin
          : "*";
    stateRevision = msg.state_revision || 1;
    noteEl.value = (msg.initial_state && msg.initial_state.note) || "";
    statusEl.textContent = `Connected · rev ${{stateRevision}}`;
    return;
  }}
  if (!sessionNonce || msg.session_nonce !== sessionNonce) return;
  if (hostOrigin !== "*" && event.origin !== hostOrigin) return;
  if (msg.type === "host.state.changed") {{
    stateRevision = msg.state_revision || stateRevision;
    if (msg.state && typeof msg.state.note === "string") noteEl.value = msg.state.note;
    const who = (msg.actor && msg.actor.label) || "Host";
    statusEl.textContent = `Updated by ${{who}} · rev ${{stateRevision}}`;
  }} else if (msg.type === "host.invoke.result") {{
    stateRevision = msg.state_revision || stateRevision;
    statusEl.textContent = `Saved · rev ${{stateRevision}}`;
  }} else if (msg.type === "host.invoke.error") {{
    statusEl.textContent = `Error: ${{msg.message || msg.code}}`;
  }}
}});

saveBtn.addEventListener("click", () => {{
  if (!sessionNonce) return;
  window.parent.postMessage({{
    protocol: "rocko-app-bridge",
    version: 1,
    type: "app.invoke",
    app_id: APP_ID,
    session_nonce: sessionNonce,
    request_id: `req-${{Date.now()}}`,
    tool: {json.dumps(save_tool)},
    arguments: {{ note: noteEl.value }},
    expected_revision: stateRevision,
  }}, hostOrigin);
}});

window.parent.postMessage({{ protocol: "rocko-app-bridge", version: 1, type: "app.ready", app_id: APP_ID }}, "*");
"""


def _default_starter_py() -> str:
    return """\"\"\"Starter isolated Python tool handler for a Rocko App.\"\"\"
from __future__ import annotations

def invoke(tool: str, arguments: dict, context: dict) -> dict:
    if tool == "run_action":
        return {"echo": str(arguments.get("payload", ""))}
    raise ValueError(f"Unsupported tool: {tool}")
"""


def _merge_repository_topics(repository: Mapping[str, Any] | None, required_topic: str) -> list[str]:
    merged: list[str] = []
    if isinstance(repository, Mapping) and isinstance(repository.get("topics"), (list, tuple)):
        for item in repository["topics"]:
            value = str(item or "").strip().lower()
            if value and value not in merged:
                merged.append(value)
    req = str(required_topic or "").strip().lower()
    if req and req not in merged:
        merged.append(req)
    return merged[:20]


def _publish_role_pack_tree(adapter, token, payload, *, owner, repo, repository):
    """Publish one exact pack tree, preserving the previous version as a Git tag."""
    from .connectors.providers import ConnectorNotFoundError

    headers = adapter._headers(token)
    slug = f"{owner}/{repo}"
    expected_repo = payload.get("expected_repository")
    expected_sha = payload.get("expected_commit_sha")
    if expected_repo and expected_repo.casefold() != slug.casefold():
        raise PermissionError("The connected GitHub account differs from the pack's publisher")
    if repository and not expected_repo:
        raise ValueError("That GitHub repository already exists. Choose a new repository name.")
    if expected_repo and not repository:
        raise ValueError("The previously published repository could not be found")
    private = payload["visibility"] == "private"
    args = {"owner": owner, "repo": repo}
    if not repository:
        repository = adapter.execute("create_repository", token, {
            **args, "private": private, "description": payload["description"][:350],
            "initialize": True,
        })
        payload["save_destination"](slug, None)
    if repository.get("private") is not private:
        raise PermissionError("GitHub repository visibility differs from the reviewed visibility")
    branch = str(repository.get("default_branch") or "main")
    base = adapter._repository_url(owner, repo)
    parent = adapter._branch_sha(headers, base, branch, attempts=1 if expected_sha else 3)
    if not expected_sha:
        payload["save_destination"](slug, parent)
    tag = "v" + payload["role_pack_version"]
    tag_url = f"{base}/git/ref/tags/{tag}"
    existing_tag = None
    try:
        _, existing_tag, _ = adapter.api.request("GET", tag_url, headers=headers)
    except ConnectorNotFoundError:
        pass
    if existing_tag and (not expected_sha or expected_sha == parent):
        raise ValueError("That GitHub version tag already exists")

    def post(path, value):
        _, result, _ = adapter.api.request("POST", base + path, headers=headers, json_body=value)
        return result

    def git_sha(reply):
        sha = reply.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("GitHub did not return a full commit or tree SHA")
        return sha

    paths = payload["file_contents"]
    tree = git_sha(post("/git/trees", {"tree": [
        {"path": item["path"], "mode": "100644", "type": "blob", "content": item["content_bytes"].decode()}
        for item in paths
    ]}))
    if expected_sha and parent != expected_sha:
        # Recover a request interrupted after the branch update, with the same reviewed tree.
        _, current, _ = adapter.api.request("GET", f"{base}/git/commits/{parent}", headers=headers)
        parents = current.get("parents") or []
        if (len(parents) != 1 or parents[0].get("sha") != expected_sha
                or (current.get("tree") or {}).get("sha") != tree
                or current.get("message") != payload["commit_message"]):
            raise ValueError("GitHub branch changed after the last pack publication")
        sha = parent
    else:
        sha = git_sha(post("/git/commits", {
            "message": strip_ai_contributor_trailers(payload["commit_message"]),
            "tree": tree, "parents": [parent],
        }))
        adapter.api.request("PATCH", f"{base}/git/refs/heads/{urllib.parse.quote(branch, safe='')}",
                            headers=headers, json_body={"sha": sha, "force": False})
    topics = _merge_repository_topics(repository, payload["topic"])
    adapter.execute("update_repository", token, {**args, "topics": topics})
    tagged = existing_tag or post("/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha})
    if (tagged.get("ref") != f"refs/tags/{tag}" or (tagged.get("object") or {}).get("sha") != sha):
        raise ValueError("GitHub did not confirm the pack version tag")
    return {"repository": slug, "commit_sha": sha, "tag": tag, "topics": topics}


def build_connector_github_publisher(
    connector_manager: Any,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build a GitHub app publisher backed by the user's connected GitHub account."""

    def _publish(payload: dict[str, Any]) -> dict[str, Any]:
        if connector_manager is None:
            raise RockoAppError(
                "apps.github_not_connected",
                "Connect a GitHub account in Settings -> Connections before publishing apps",
                status=503,
            )
        try:
            conn = connector_manager._select_connection("github", "")
            token = connector_manager._access_token(conn)
            adapter = connector_manager._adapter("github")
        except Exception as exc:
            raise RockoAppError(
                "apps.github_not_connected",
                f"No ready GitHub account is connected: {exc}",
                status=503,
            ) from exc

        identity = adapter.identity(token)
        meta_login = (identity.get("metadata") or {}).get("login") if isinstance(identity.get("metadata"), Mapping) else ""
        owner = str(
            identity.get("account_label")
            or meta_login
            or identity.get("login")
            or identity.get("account_id")
            or ""
        ).strip()
        if not owner:
            raise RockoAppError(
                "apps.github_error",
                "Could not determine authenticated GitHub username",
                status=502,
            )
        repo_name = str(payload.get("repo_name") or payload["app_id"]).strip()
        private = payload.get("visibility") == "private"
        description = strip_ai_contributor_trailers(
            str(payload.get("description") or "")
        ).strip()
        commit_message = strip_ai_contributor_trailers(
            str(payload.get("commit_message") or f"Publish Rocko App {repo_name}")
        ).strip()
        topic = str(payload.get("topic") or DEFAULT_GITHUB_TOPIC).strip().lower()

        if payload.get("role_pack_version"):
            owner = adapter._authenticated_login(adapter._headers(token))
        existing = adapter.execute("get_repository", token, {"owner": owner, "repo": repo_name})
        existing_repo = (
            existing.get("repository")
            if isinstance(existing.get("repository"), Mapping)
            else None
        )
        if payload.get("role_pack_version"):
            return _publish_role_pack_tree(adapter, token, payload, owner=owner, repo=repo_name,
                                           repository=existing_repo)
        if existing.get("found") is False or not existing_repo:
            created = adapter.execute(
                "create_repository",
                token,
                {
                    "owner": owner,
                    "repo": repo_name,
                    "private": private,
                    "description": description,
                    "initialize": True,
                },
            )
            repo_meta = created.get("repository") if isinstance(created.get("repository"), Mapping) else created
            if "private" in repo_meta and bool(repo_meta.get("private")) is not private:
                raise RockoAppError(
                    "apps.github_visibility_conflict",
                    f"Created repository {owner}/{repo_name} visibility does not match requested visibility={payload.get('visibility')!r}",
                    status=409,
                )
            default_branch = str(repo_meta.get("default_branch") or "main")
            html_url = str(repo_meta.get("html_url") or f"https://github.com/{owner}/{repo_name}")
        else:
            existing_private = existing_repo.get("private")
            if not isinstance(existing_private, bool) or existing_private is not private:
                raise RockoAppError(
                    "apps.github_visibility_conflict",
                    f"Existing GitHub repository {owner}/{repo_name} visibility (private={existing_private!r}) "
                    f"conflicts with requested visibility={payload.get('visibility')!r}",
                    status=409,
                )
            default_branch = str(existing_repo.get("default_branch") or "main")
            html_url = str(existing_repo.get("html_url") or f"https://github.com/{owner}/{repo_name}")

        prepared_entries: list[tuple[str, dict[str, Any]]] = []
        for entry in payload.get("file_contents") or []:
            rel_path = str(entry["path"])
            raw_bytes: bytes = entry["content_bytes"]
            file_args: dict[str, Any] = {
                "owner": owner,
                "repo": repo_name,
                "path": rel_path,
                "message": strip_ai_contributor_trailers(
                    f"{commit_message}: {rel_path}"
                ).strip(),
                "branch": default_branch,
            }
            try:
                text_content = raw_bytes.decode("utf-8")
                if len(raw_bytes) > 1 * 1024 * 1024:
                    raise RockoAppError(
                        "apps.too_large",
                        f"Text file '{rel_path}' exceeds GitHub 1 MiB publish limit",
                        status=413,
                    )
                file_args["content"] = text_content
            except UnicodeDecodeError:
                if len(raw_bytes) > 2 * 1024 * 1024:
                    raise RockoAppError(
                        "apps.too_large",
                        f"Binary file '{rel_path}' exceeds GitHub 2 MiB publish limit",
                        status=413,
                    )
                file_args["content_base64"] = base64.b64encode(raw_bytes).decode("ascii")
            prepared_entries.append((rel_path, file_args))

        last_sha = ""
        uploaded_paths: list[str] = []
        for rel_path, file_args in prepared_entries:
            res = adapter.execute("create_or_update_file", token, file_args)
            if res.get("commit_sha"):
                last_sha = str(res["commit_sha"])
            uploaded_paths.append(rel_path)

        merged_topics = _merge_repository_topics(existing_repo, topic)
        adapter.execute(
            "update_repository",
            token,
            {
                "owner": owner,
                "repo": repo_name,
                "description": description,
                "topics": merged_topics,
            },
        )
        return {
            "repository": f"{owner}/{repo_name}",
            "html_url": html_url,
            "default_branch": default_branch,
            "commit_sha": last_sha,
            "uploaded_files": uploaded_paths,
            "topics": merged_topics,
        }

    return _publish


def build_connector_role_pack_fetcher(connector_manager):
    """Resolve a private pack for the person with the connected account."""
    from .connectors.core import ConnectorError

    def fetch(url):
        owner, repo, ref = parse_github_app_url(url)
        try:
            connection = connector_manager._select_connection("github", "")
            token = connector_manager._access_token(connection)
            adapter = connector_manager._adapter("github")
            headers = adapter._headers(token)
            base = adapter._repository_url(owner, repo)
            ref = ref or adapter._default_branch(headers, base)
            _, commit, _ = adapter.api.request(
                "GET", f"{base}/commits/{urllib.parse.quote(ref, safe='')}", headers=headers,
            )
            sha = commit.get("sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise ValueError("GitHub did not resolve an exact pack commit")
            _, raw, _ = adapter.api.request_one_redirect_bytes(
                "GET", f"{base}/zipball/{sha}", headers=headers, redirect_host_suffixes=("codeload.github.com",),
            )
            return raw, f"{owner}/{repo}", sha
        except ConnectorError:
            return None

    return fetch


def build_connector_github_searcher(
    connector_manager: Any,
) -> Callable[..., dict[str, Any] | None]:
    """Search through the connected account when available, or return None for public fallback."""

    def _search(query: str, page: int, limit: int, *, topic: str = DEFAULT_GITHUB_TOPIC) -> dict[str, Any] | None:
        if connector_manager is not None:
            try:
                conn = connector_manager._select_connection("github", "")
                token = connector_manager._access_token(conn)
                adapter = connector_manager._adapter("github")
                res = adapter.execute(
                    "search_repositories",
                    token,
                    {
                        "topic": topic,
                        "query": query,
                        "page": page,
                        "limit": limit,
                    },
                )
                return {
                    "untrusted": True,
                    "topic": topic,
                    "query": query,
                    "items": list(res.get("results") or []),
                    "total_count": int(res.get("total_count") or 0),
                    "incomplete_results": bool(res.get("incomplete_results")),
                    "page": int(res.get("page") or page),
                    "has_next_page": bool(res.get("has_next_page")),
                }
            except Exception:
                return None
        return None

    return _search


def build_resource_broker_gpu_hooks(
    resource_broker: Any,
) -> tuple[Callable[[str, str, int, str | None], dict[str, Any]], Callable[[str], None]]:
    """Build GPU lease acquire/release hooks backed by Agent Rocko's GlobalResourceBroker when available (APP-3)."""
    lock = threading.RLock()
    active: dict[str, dict[str, Any]] = {}

    def _discover_gpus() -> list[dict[str, Any]]:
        if resource_broker is None:
            return []
        try:
            snap_fn = getattr(resource_broker, "snapshot", None) or getattr(resource_broker, "status", None)
            snap = snap_fn() if callable(snap_fn) else None
            if not isinstance(snap, Mapping):
                return []
            # 1. Legacy/test fake broker shape
            gpus = snap.get("gpus") or snap.get("devices")
            if isinstance(gpus, list) and gpus:
                return [dict(g) for g in gpus if isinstance(g, Mapping)]
            # 2. Production GlobalResourceBroker.snapshot() shape: budget.total.vram_bytes_by_device
            budget = snap.get("budget")
            total = budget.get("total") if isinstance(budget, Mapping) else None
            vram_map = total.get("vram_bytes_by_device") if isinstance(total, Mapping) else None
            if isinstance(vram_map, Mapping) and vram_map:
                used_by_dev: dict[str, int] = {}
                for lease_view in snap.get("active_leases") or ():
                    if not isinstance(lease_view, Mapping):
                        continue
                    rec = (lease_view.get("receipt") or {}).get("reservation_record") or {}
                    reserved = rec.get("reserved") or {}
                    rv = reserved.get("vram_bytes_by_device") or {}
                    if isinstance(rv, Mapping):
                        for dev, b in rv.items():
                            used_by_dev[str(dev)] = used_by_dev.get(str(dev), 0) + int(b or 0)
                discovered: list[dict[str, Any]] = []
                for dev_id, total_bytes in sorted(vram_map.items()):
                    tb = int(total_bytes or 0)
                    free_bytes = max(0, tb - used_by_dev.get(str(dev_id), 0))
                    discovered.append(
                        {
                            "id": str(dev_id),
                            "vram_total_mb": tb // (1024 * 1024),
                            "vram_free_mb": free_bytes // (1024 * 1024),
                        }
                    )
                return discovered
        except Exception:
            return []
        return []

    def _admit_broker_lease(
        app_id: str,
        job_id: str,
        device: str,
        min_vram_mb: int,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any] | None:
        admit_fn = getattr(resource_broker, "admit", None)
        if not callable(admit_fn):
            return None
        from .global_resource_broker import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
        from .resource_contracts import AdmissionClass, ResourceVector

        now_ns = max(time.time_ns(), 1)
        owner_id = f"rocko-app:{app_id}"
        op_id = f"rocko-app-{app_id}"
        vram_bytes = max(1, int(min_vram_mb)) * 1024 * 1024 if min_vram_mb > 0 else 1
        if timeout_seconds is not None and math.isfinite(float(timeout_seconds)) and float(timeout_seconds) > 0:
            lease_duration_s = max(
                60.0,
                min(MAX_BACKGROUND_JOB_TIMEOUT_S + 60.0, float(timeout_seconds) + 60.0),
            )
        else:
            lease_duration_s = DEFAULT_BACKGROUND_JOB_TIMEOUT_S
        req = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"rocko-app/{app_id}/{job_id}",
            operation_id=op_id,
            workload_id=job_id,
            workload_kind="tool",
            owner_instance_id=owner_id,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(
                cpu_millicores=250,
                ram_bytes=0,
                io_read_bytes_per_second=0,
                io_write_bytes_per_second=0,
                process_slots=1,
                vram_bytes_by_device={device: vram_bytes},
            ),
            submitted_at_ns=now_ns,
            lease_duration_ns=int(math.ceil(lease_duration_s)) * 1_000_000_000,
            priority=50,
            preemptible=True,
        )
        outcome: Any = None
        for attempt in range(_BROKER_ADMIT_BUSY_RETRIES):
            try:
                call_now_ns = max(time.time_ns(), req.submitted_at_ns) if attempt else now_ns
                outcome = admit_fn(req, now_ns=call_now_ns)
                break
            except sqlite3.OperationalError as exc:
                if not _is_sqlite_busy_error(exc):
                    raise
                if attempt + 1 < _BROKER_ADMIT_BUSY_RETRIES:
                    time.sleep(_BROKER_ADMIT_BUSY_BACKOFF_S * (attempt + 1))
                    continue
                raise RockoAppError(
                    "apps.gpu_unavailable",
                    f"GPU reservation broker is busy for app '{app_id}' on {device}; retry shortly",
                    status=409,
                ) from exc
        if not getattr(outcome, "admitted", False) or getattr(outcome, "receipt", None) is None:
            reason = getattr(outcome, "reason", None) or "broker refused GPU lease"
            lowered = str(reason).lower()
            is_non_vram = (
                "vram" not in lowered
                and "gpu" not in lowered
                and any(k in lowered for k in ("cpu_millicores", "ram_bytes", "process_slots", "io_"))
            )
            raise RockoAppError(
                "apps.resources_unavailable" if is_non_vram else "apps.gpu_unavailable",
                (
                    f"Host resource reservation refused for app '{app_id}' (device {device}): {reason}"
                    if is_non_vram
                    else f"GPU reservation refused for app '{app_id}' on {device}: {reason}"
                ),
                status=409,
            )
        receipt = outcome.receipt
        return {
            "broker_lease_id": str(receipt.lease_id),
            "broker_fencing_token": int(receipt.fencing_token),
            "broker_owner_instance_id": owner_id,
            "broker_operation_id": op_id,
        }

    def _acquire(
        app_id: str,
        job_id: str,
        min_vram_mb: int,
        preferred_device: str | None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        with lock:
            gpus = _discover_gpus()
            if resource_broker is not None and not gpus:
                raise RockoAppError(
                    "apps.gpu_unavailable",
                    f"No GPU is available in the host resource budget for app '{app_id}'",
                    status=409,
                )
            reserved_by_dev: dict[str, int] = {}
            for lease in active.values():
                if lease.get("broker_lease_id"):
                    continue  # Already accounted for in GlobalResourceBroker.snapshot()
                dev = str(lease.get("device") or "")
                reserved_by_dev[dev] = reserved_by_dev.get(dev, 0) + int(lease.get("min_vram_mb") or 0)
            resolved_preferred = preferred_device
            if gpus and preferred_device:
                exact_ids = {str(g.get("id") or f"cuda:{idx}") for idx, g in enumerate(gpus)}
                if preferred_device not in exact_ids:
                    alias_match = re.fullmatch(r"cuda:(\d+)", preferred_device.strip())
                    if alias_match:
                        alias_idx = int(alias_match.group(1))
                        if 0 <= alias_idx < len(gpus):
                            resolved_preferred = str(gpus[alias_idx].get("id") or f"cuda:{alias_idx}")
            chosen: str | None = resolved_preferred
            if gpus:
                candidates: list[tuple[int, str]] = []
                for idx, g in enumerate(gpus):
                    dev_id = str(g.get("id") or f"cuda:{idx}")
                    free_mb = int(g.get("vram_free_mb") or g.get("memory_free_mb") or 0)
                    effective_free = max(0, free_mb - reserved_by_dev.get(dev_id, 0))
                    if resolved_preferred and dev_id != resolved_preferred:
                        continue
                    if min_vram_mb > 0 and effective_free < min_vram_mb:
                        continue
                    candidates.append((effective_free, dev_id))
                if candidates:
                    candidates.sort(key=lambda item: item[0], reverse=True)
                    chosen = candidates[0][1]
                elif min_vram_mb > 0 or preferred_device:
                    raise RockoAppError(
                        "apps.gpu_unavailable",
                        f"No GPU has at least {min_vram_mb} MiB free VRAM available for app '{app_id}'",
                        status=409,
                    )
            device_id = chosen or "cuda:0"
            broker_meta = (
                _admit_broker_lease(
                    app_id,
                    job_id,
                    device_id,
                    min_vram_mb,
                    timeout_seconds=timeout_seconds,
                )
                if gpus
                else None
            )
            broker_lease_id = broker_meta["broker_lease_id"] if broker_meta else None
            lease_id = broker_lease_id or f"app-gpu-{uuid.uuid4().hex[:12]}"
            rec: dict[str, Any] = {
                "lease_id": lease_id,
                "broker_lease_id": broker_lease_id,
                "device": device_id,
                "app_id": app_id,
                "job_id": job_id,
                "min_vram_mb": int(min_vram_mb),
            }
            if broker_meta:
                rec.update(broker_meta)
            active[lease_id] = rec
            return rec

    def _release(lease_id: str) -> None:
        with lock:
            rec = active.pop(lease_id, None)
        broker_lid = rec.get("broker_lease_id") if isinstance(rec, Mapping) else None
        if broker_lid and callable(getattr(resource_broker, "release", None)):
            for attempt in range(_BROKER_RELEASE_BUSY_RETRIES):
                try:
                    resource_broker.release(
                        lease_id=broker_lid,
                        fencing_token=int(rec["broker_fencing_token"]),
                        owner_instance_id=str(rec["broker_owner_instance_id"]),
                        operation_id=str(rec["broker_operation_id"]),
                        now_ns=max(time.time_ns(), 1),
                        reason="rocko_app_job_finished",
                    )
                    return
                except sqlite3.OperationalError as exc:
                    if _is_sqlite_busy_error(exc) and attempt + 1 < _BROKER_RELEASE_BUSY_RETRIES:
                        time.sleep(_BROKER_RELEASE_BUSY_BACKOFF_S * (attempt + 1))
                        continue
                    logger.warning("Failed to release broker GPU lease %s: %s", broker_lid, exc)
                    return
                except Exception as exc:
                    logger.warning("Failed to release broker GPU lease %s: %s", broker_lid, exc)
                    return

    return _acquire, _release


__all__ = [
    "ALLOWED_ASSET_EXTENSIONS",
    "MAX_PROMOTE_ARTIFACT_BYTES",
    "MAX_PUBLIC_ASSET_BYTES",
    "PROMOTABLE_ARTIFACT_MEDIA_TYPES",
    "RockoAppsHost",
    "build_connector_github_publisher",
    "build_connector_github_searcher",
    "build_resource_broker_gpu_hooks",
]
