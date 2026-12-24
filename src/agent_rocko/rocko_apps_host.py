"""Self-contained Rocko Apps v1 host: registry, isolated SQLite, Canvas assets, GitHub, and invoke."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from typing import Any, Callable, Mapping
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .git_attribution_filter import strip_ai_contributor_trailers
from .rocko_apps_contracts import (
    APP_ID_PATTERN,
    DEFAULT_GITHUB_TOPIC,
    MAX_ARCHIVE_COMPRESSED_BYTES,
    PRIVATE_TOP_LEVEL_DIRS,
    RockoAppError,
    RockoAppManifest,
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
MAX_INVOKE_STDOUT_BYTES = 40_960
MAX_INVOKE_STDERR_BYTES = 16_384
DEFAULT_INVOKE_TIMEOUT_S = 30.0
DEFAULT_BACKGROUND_JOB_TIMEOUT_S = 3600.0
MAX_BACKGROUND_JOB_TIMEOUT_S = 86_400.0
MAX_CONCURRENT_APP_JOBS = 8
MAX_JOB_LOG_BYTES = 256 * 1024
PLAN_TTL_SECONDS = 900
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


def _init_app_sqlite(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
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
                error_json TEXT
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
    con = sqlite3.connect(str(db_path))
    try:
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
    finally:
        con.close()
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
) -> dict[str, Any]:
    if not db_path.is_file():
        _init_app_sqlite(db_path)
    encoded = json.dumps(_thaw_json_value(new_state), separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > 256 * 1024:
        raise RockoAppError("apps.too_large", "App state document exceeds 256 KiB limit", status=413)
    now_ns = time.time_ns()
    con = sqlite3.connect(str(db_path))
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
        con.execute(
            """
            INSERT INTO app_activity (revision, occurred_at_ns, actor_kind, actor_id, actor_label, tool, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (next_rev, now_ns, akind, aid, alabel, tool, summary[:240]),
        )
        con.commit()
    finally:
        con.close()
    return _read_app_state(db_path)


def _ensure_jobs_table(con: sqlite3.Connection) -> None:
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
            error_json TEXT
        )
        """
    )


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
    con = sqlite3.connect(str(db_path))
    try:
        _ensure_jobs_table(con)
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
    finally:
        con.close()
    assert row is not None
    return _job_row_to_dict(row)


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
        sets.append("result_json = ?")
        vals.append(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    if error is not None:
        sets.append("error_json = ?")
        vals.append(json.dumps(dict(error), separators=(",", ":"), ensure_ascii=False))
    vals.append(job_id)
    con = sqlite3.connect(str(db_path))
    try:
        _ensure_jobs_table(con)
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
    finally:
        con.close()
    return _job_row_to_dict(row) if row is not None else None


def _read_job_row(db_path: Path, job_id: str) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    con = sqlite3.connect(str(db_path))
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
    con = sqlite3.connect(str(db_path))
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


class RockoAppsHost:
    """Authoritative local host for Rocko Apps v1 under <AR_STATE_ROOT>/apps."""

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

    def _recover_interrupted_transactions(self) -> None:
        """Clean up abandoned staging/trash directories left by crashes."""
        for folder in (self._trash_root, self._staging_root):
            if folder.is_dir():
                for child in list(folder.iterdir()):
                    try:
                        if child.is_symlink() or child.is_file():
                            child.unlink(missing_ok=True)
                        elif child.is_dir():
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass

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
        existing = self._read_existing_install_receipt(app_dir)
        if existing is not None:
            return existing
        return {
            "schema_version": 1,
            "enabled": True,
            "revision": 1,
            "content_sha256": compute_directory_digest(app_dir),
            "installed_at_ns": 0,
        }

    def _write_install_receipt(self, app_dir: Path, receipt: Mapping[str, Any]) -> None:
        rocko_dir = app_dir / ".rocko"
        rocko_dir.mkdir(parents=True, exist_ok=True)
        (rocko_dir / "install.json").write_text(
            json.dumps(dict(receipt), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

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
        """Stage and validate a candidate app without running any app code."""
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
        """Atomically install a preflighted plan into <apps_root>/<app_id>."""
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
                    f"App '{plan.app_id}' is already installed; remove it first before reinstalling",
                    status=409,
                )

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
                # Provision isolated SQLite DB & runtime inside staging before atomic rename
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
                    "installed_size_bytes": _directory_size_bytes(plan.staging_dir),
                }
                self._write_install_receipt(plan.staging_dir, receipt)
                os.replace(plan.staging_dir, target)
                self._plans.pop(plan_id, None)
                self._invalidate_size_cache(plan.app_id)
            finally:
                tx_file.unlink(missing_ok=True)
            return self._summarize_installed_app(target, include_state=False)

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
            op_id = f"rm-{app_id}-{uuid.uuid4().hex[:10]}"
            trash_dir = self._trash_root / op_id
            os.replace(app_dir, trash_dir)
            self._invalidate_size_cache(app_id)
            shutil.rmtree(trash_dir, ignore_errors=False)
            return {
                "removed": True,
                "app_id": app_id,
                "deleted_data_bytes": data_bytes,
                "deleted_total_bytes": total_bytes,
                "shared_components_untouched": True,
            }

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
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "state": {"type": "object", "properties": {}, "additionalProperties": False}
                        },
                        "additionalProperties": False,
                    },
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
                (staging / "ui" / "app.js").write_text(_default_starter_js(app_id), encoding="utf-8")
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
                (staging / "ui" / "app.js").write_text(_default_starter_js(app_id), encoding="utf-8")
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
                current = _read_app_state(db_path)
                if "state" in args and isinstance(args["state"], Mapping):
                    merged = dict(args["state"])
                elif "patch" in args and isinstance(args["patch"], Mapping):
                    merged = {**current["state"], **args["patch"]}
                else:
                    merged = {**current["state"], **args}
                updated = _mutate_app_state(
                    db_path,
                    new_state=merged,
                    actor=actor_info,
                    tool=tool,
                    summary=f"{actor_info['label']} called {tool}",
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
            wants_gpu = bool(manifest.resources and manifest.resources.gpu) or ("gpu.use" in tool_spec.permissions)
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
            try:
                proc = subprocess.run(
                    cmd,
                    input=stdin_payload,
                    cwd=str(app_dir),
                    env=env,
                    capture_output=True,
                    timeout=max(1.0, min(60.0, float(timeout_seconds))),
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise RockoAppError(
                    "apps.timeout", f"App tool '{tool}' exceeded timeout", status=504
                ) from exc
            if len(proc.stdout) > MAX_INVOKE_STDOUT_BYTES:
                raise RockoAppError("apps.too_large", "App tool stdout exceeded 40 KiB limit", status=502)
            raw_lines = [ln for ln in proc.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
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
                    f"App tool '{tool}' returned no final protocol response (exit={proc.returncode})",
                    status=502,
                )
            if not final_resp.get("ok"):
                err = final_resp.get("error") or {}
                raise RockoAppError(
                    str(err.get("code") or "apps.tool_error"),
                    str(err.get("message") or "App tool failed"),
                    status=400,
                )
            state_info = _read_app_state(db_path)
            return {
                "ok": True,
                "app_id": app_id,
                "tool": tool,
                "job_id": job_id,
                "gpu_device": gpu_device,
                "actor": actor_info,
                "state_revision": state_info["state_revision"],
                "result": final_resp.get("result"),
                "recent_activity": state_info["recent_activity"],
            }
        finally:
            if gpu_lease_id:
                self._release_gpu_lease(gpu_lease_id)

    def _acquire_gpu_lease(
        self,
        app_id: str,
        job_id: str,
        min_vram_mb: int,
        preferred_device: str | None,
    ) -> dict[str, Any]:
        if self._gpu_lease_acquire is not None:
            lease = self._gpu_lease_acquire(app_id, job_id, int(min_vram_mb), preferred_device)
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
            except Exception:
                pass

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
            db_path = app_dir / "data" / "app.sqlite3"
            if not db_path.is_file():
                _init_app_sqlite(db_path)

        with self._jobs_lock:
            if len(self._active_jobs) >= MAX_CONCURRENT_APP_JOBS:
                raise RockoAppError(
                    "apps.busy",
                    f"Maximum concurrent app jobs ({MAX_CONCURRENT_APP_JOBS}) reached",
                    status=429,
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
            bool(manifest.resources and manifest.resources.gpu)
            or ("gpu.use" in tool_spec.permissions)
            or bool(gpu_device)
            or bool(gpu_vram_mb and int(gpu_vram_mb) > 0)
        )
        min_vram = int(
            gpu_vram_mb
            if gpu_vram_mb is not None
            else (manifest.resources.min_vram_mb if manifest.resources else 0)
        )
        job_id = f"job-{uuid.uuid4().hex[:12]}"

        reserved_device: str | None = None
        lease_id: str | None = None
        if wants_gpu:
            if "gpu.use" not in manifest.permissions:
                raise RockoAppError(
                    "apps.permission_denied",
                    f"App '{app_id}' must declare 'gpu.use' permission to reserve a GPU",
                    status=403,
                )
            lease = self._acquire_gpu_lease(app_id, job_id, min_vram, gpu_device)
            reserved_device = lease.get("device")
            lease_id = lease.get("lease_id")

        try:
            job_row = _create_job_row(
                db_path,
                job_id=job_id,
                tool=tool,
                actor=actor_info,
                gpu_device=reserved_device,
                gpu_lease_id=lease_id,
                timeout_seconds=effective_timeout,
            )
            handle = _RunningJobHandle(
                app_id=app_id,
                job_id=job_id,
                db_path=db_path,
                cancel_event=threading.Event(),
                gpu_lease_id=lease_id,
            )
            with self._jobs_lock:
                self._active_jobs[job_id] = handle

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
        except Exception:
            with self._jobs_lock:
                self._active_jobs.pop(job_id, None)
            if lease_id:
                self._release_gpu_lease(lease_id)
            raise

        def _worker() -> None:
            proc: subprocess.Popen[bytes] | None = None
            timed_out = False
            timer: threading.Timer | None = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=str(app_dir),
                    env=env,
                )
                handle.proc = proc

                def _on_timeout() -> None:
                    nonlocal timed_out
                    timed_out = True
                    try:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                    except Exception:
                        pass

                timer = threading.Timer(effective_timeout, _on_timeout)
                timer.daemon = True
                timer.start()

                assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
                try:
                    proc.stdin.write(stdin_payload)
                    proc.stdin.close()
                except BrokenPipeError:
                    pass

                final_resp: dict[str, Any] | None = None
                log_bytes = 0
                with log_path.open("wb") as log_fh:
                    for raw_line in proc.stdout:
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
                            _update_job_row(
                                db_path,
                                job_id,
                                progress_pct=parsed.get("percent", 0.0),
                                progress_message=str(parsed.get("message") or ""),
                            )
                        else:
                            final_resp = parsed
                    stderr_tail = proc.stderr.read(MAX_INVOKE_STDERR_BYTES)
                    if stderr_tail and log_bytes < MAX_JOB_LOG_BYTES:
                        log_fh.write(b"\n--- stderr ---\n")
                        log_fh.write(stderr_tail[: MAX_JOB_LOG_BYTES - log_bytes])
                proc.wait(timeout=10.0)

                if handle.cancel_event.is_set():
                    _update_job_row(
                        db_path,
                        job_id,
                        status="cancelled",
                        progress_message="Cancelled",
                        completed=True,
                        error={"code": "apps.cancelled", "message": "Job cancelled"},
                    )
                elif timed_out:
                    _update_job_row(
                        db_path,
                        job_id,
                        status="failed",
                        progress_message="Timed out",
                        completed=True,
                        error={"code": "apps.timeout", "message": f"Job exceeded {effective_timeout:.0f}s timeout"},
                    )
                elif final_resp is None:
                    _update_job_row(
                        db_path,
                        job_id,
                        status="failed",
                        progress_message="No final response",
                        completed=True,
                        error={
                            "code": "apps.protocol_error",
                            "message": f"App job exited ({proc.returncode}) without final response",
                        },
                    )
                elif not final_resp.get("ok"):
                    err = final_resp.get("error") or {}
                    _update_job_row(
                        db_path,
                        job_id,
                        status="failed",
                        progress_message=str(err.get("message") or "Job failed")[:240],
                        completed=True,
                        error={
                            "code": str(err.get("code") or "apps.tool_error"),
                            "message": str(err.get("message") or "Job failed"),
                        },
                    )
                else:
                    _update_job_row(
                        db_path,
                        job_id,
                        status="succeeded",
                        progress_pct=100.0,
                        progress_message="Completed",
                        completed=True,
                        result=final_resp.get("result"),
                        set_result=True,
                    )
            except Exception as exc:
                _update_job_row(
                    db_path,
                    job_id,
                    status="failed",
                    progress_message=str(exc)[:240],
                    completed=True,
                    error={"code": "apps.job_error", "message": str(exc)[:400]},
                )
            finally:
                if timer is not None:
                    timer.cancel()
                with self._jobs_lock:
                    self._active_jobs.pop(job_id, None)
                if lease_id:
                    self._release_gpu_lease(lease_id)

        thread = threading.Thread(target=_worker, name=f"rocko-app-{job_id}", daemon=True)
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
        with self._jobs_lock:
            handle = self._active_jobs.get(job_id)
        if handle is not None and handle.app_id == app_id:
            handle.cancel_event.set()
            proc = handle.proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                except Exception:
                    pass
            updated = _update_job_row(
                app_dir / "data" / "app.sqlite3",
                job_id,
                status="cancelled",
                progress_message="Cancelled",
                completed=True,
                error={"code": "apps.cancelled", "message": "Job cancelled"},
            )
            return {"ok": True, "app_id": app_id, "cancelled": True, "job": updated}
        existing = _read_job_row(app_dir / "data" / "app.sqlite3", job_id)
        if existing is None:
            raise RockoAppError("apps.not_found", f"Job '{job_id}' not found for '{app_id}'", status=404)
        return {"ok": True, "app_id": app_id, "cancelled": False, "job": existing}

    def read_public_asset(self, app_id: str, relative_path: str) -> tuple[bytes, str]:
        """Safely read an allowlisted static asset beneath apps/<app_id>/ui/."""
        app_dir = self._app_dir(app_id)
        if not (app_dir / "rocko-app.json").is_file():
            raise RockoAppError("apps.not_found", f"App '{app_id}' is not installed", status=404)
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
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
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
        visibility: str = "public",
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
                "visibility": "private" if visibility == "private" else "public",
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
        visibility: str = "public",
    ) -> dict[str, Any]:
        """Publish distributable app files via the configured GitHub publisher (blocks on secrets)."""
        preview = self.publish_preview(
            app_id=app_id,
            repo_name=repo_name,
            description=description,
            visibility=visibility,
        )
        if preview["publish_blocked"]:
            raise RockoAppError(
                "apps.secret_detected",
                "Publish blocked: potential secret found in distributable files",
                status=400,
                details={"secret_findings": preview["secret_findings"]},
            )
        app_dir = self._app_dir(app_id)
        files = collect_distributable_files(app_dir)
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


def _default_starter_js(app_id: str) -> str:
    return f"""const APP_ID = {json.dumps(app_id)};
let sessionNonce = null;
let hostOrigin = "*";
let stateRevision = 1;
const noteEl = document.getElementById("note");
const statusEl = document.getElementById("status");
const saveBtn = document.getElementById("save-btn");

window.addEventListener("message", (event) => {{
  const msg = event.data;
  if (!msg || msg.protocol !== "rocko-app-bridge" || msg.version !== 1 || msg.app_id !== APP_ID) return;
  if (msg.type === "host.init") {{
    sessionNonce = msg.session_nonce;
    hostOrigin = msg.host_origin || "*";
    stateRevision = msg.state_revision || 1;
    noteEl.value = (msg.initial_state && msg.initial_state.note) || "";
    statusEl.textContent = `Connected · rev ${{stateRevision}}`;
  }} else if (msg.type === "host.state.changed") {{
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
    tool: "save_state",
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

        existing = adapter.execute("get_repository", token, {"owner": owner, "repo": repo_name})
        existing_repo = (
            existing.get("repository")
            if isinstance(existing.get("repository"), Mapping)
            else None
        )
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
            default_branch = str(repo_meta.get("default_branch") or "main")
            html_url = str(repo_meta.get("html_url") or f"https://github.com/{owner}/{repo_name}")
        else:
            default_branch = str(existing_repo.get("default_branch") or "main")
            html_url = str(existing_repo.get("html_url") or f"https://github.com/{owner}/{repo_name}")

        last_sha = ""
        uploaded_paths: list[str] = []
        for entry in payload.get("file_contents") or []:
            rel_path = str(entry["path"])
            raw_bytes: bytes = entry["content_bytes"]
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                continue
            res = adapter.execute(
                "create_or_update_file",
                token,
                {
                    "owner": owner,
                    "repo": repo_name,
                    "path": rel_path,
                    "content": text,
                    "message": strip_ai_contributor_trailers(
                        f"{commit_message}: {rel_path}"
                    ).strip(),
                    "branch": default_branch,
                },
            )
            if res.get("commit_sha"):
                last_sha = str(res["commit_sha"])
            uploaded_paths.append(rel_path)

        adapter.execute(
            "update_repository",
            token,
            {
                "owner": owner,
                "repo": repo_name,
                "description": description,
                "topics": [topic],
            },
        )
        return {
            "repository": f"{owner}/{repo_name}",
            "html_url": html_url,
            "default_branch": default_branch,
            "commit_sha": last_sha,
            "uploaded_files": uploaded_paths,
            "topics": [topic],
        }

    return _publish


def build_connector_github_searcher(
    connector_manager: Any,
) -> Callable[[str, int, int], dict[str, Any] | None]:
    """Search topic:agent-rocko-app via connected GitHub account when available, returning None for public fallback."""

    def _search(query: str, page: int, limit: int) -> dict[str, Any] | None:
        if connector_manager is not None:
            try:
                conn = connector_manager._select_connection("github", "")
                token = connector_manager._access_token(conn)
                adapter = connector_manager._adapter("github")
                res = adapter.execute(
                    "search_repositories",
                    token,
                    {
                        "topic": DEFAULT_GITHUB_TOPIC,
                        "query": query,
                        "page": page,
                        "limit": limit,
                    },
                )
                return {
                    "untrusted": True,
                    "topic": DEFAULT_GITHUB_TOPIC,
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
    """Build GPU lease acquire/release hooks backed by Agent Rocko's ResourceBroker when available."""
    lock = threading.RLock()
    active: dict[str, dict[str, Any]] = {}

    def _discover_gpus() -> list[dict[str, Any]]:
        if resource_broker is None:
            return []
        try:
            snap_fn = getattr(resource_broker, "snapshot", None) or getattr(resource_broker, "status", None)
            snap = snap_fn() if callable(snap_fn) else None
            if isinstance(snap, Mapping):
                gpus = snap.get("gpus") or snap.get("devices") or []
                if isinstance(gpus, list):
                    return [dict(g) for g in gpus if isinstance(g, Mapping)]
        except Exception:
            return []
        return []

    def _acquire(app_id: str, job_id: str, min_vram_mb: int, preferred_device: str | None) -> dict[str, Any]:
        with lock:
            gpus = _discover_gpus()
            reserved_by_dev: dict[str, int] = {}
            for lease in active.values():
                dev = str(lease.get("device") or "")
                reserved_by_dev[dev] = reserved_by_dev.get(dev, 0) + int(lease.get("min_vram_mb") or 0)
            chosen: str | None = preferred_device
            if gpus:
                candidates: list[tuple[int, str]] = []
                for idx, g in enumerate(gpus):
                    dev_id = str(g.get("id") or f"cuda:{idx}")
                    free_mb = int(g.get("vram_free_mb") or g.get("memory_free_mb") or 0)
                    effective_free = max(0, free_mb - reserved_by_dev.get(dev_id, 0))
                    if preferred_device and dev_id != preferred_device:
                        continue
                    if min_vram_mb > 0 and free_mb > 0 and effective_free < min_vram_mb:
                        continue
                    candidates.append((effective_free, dev_id))
                if candidates:
                    candidates.sort(key=lambda item: item[0], reverse=True)
                    chosen = candidates[0][1]
                elif min_vram_mb > 0:
                    raise RockoAppError(
                        "apps.gpu_unavailable",
                        f"No GPU has at least {min_vram_mb} MiB free VRAM available for app '{app_id}'",
                        status=409,
                    )
            lease_id = f"app-gpu-{uuid.uuid4().hex[:12]}"
            rec = {
                "lease_id": lease_id,
                "device": chosen or "cuda:0",
                "app_id": app_id,
                "job_id": job_id,
                "min_vram_mb": int(min_vram_mb),
            }
            active[lease_id] = rec
            return rec

    def _release(lease_id: str) -> None:
        with lock:
            active.pop(lease_id, None)

    return _acquire, _release


__all__ = [
    "ALLOWED_ASSET_EXTENSIONS",
    "MAX_PUBLIC_ASSET_BYTES",
    "RockoAppsHost",
    "build_connector_github_publisher",
    "build_connector_github_searcher",
    "build_resource_broker_gpu_hooks",
]
