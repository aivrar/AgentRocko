"""Bounded immutable workspace checkpoints, comparisons, and promotion reviews.

This is an Agent Rocko authority, not the donor runtime.  It keeps the useful
TQ experiment semantics while preserving AR's stricter boundaries: callers
select repository-relative paths, snapshots are content addressed, review is
independent and immutable, and this module never applies or publishes changes.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import mimetypes
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable

from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog, OperationDebugLogError
from .product_artifacts import ProductArtifactConflict, ProductArtifactReference, ProductArtifactStore


WORKSPACE_EXPERIMENT_SCHEMA_VERSION = 1
WORKSPACE_EXPERIMENT_STORE_SCHEMA_VERSION = 1
MAX_WORKSPACE_SELECTED_PATHS = 64
MAX_WORKSPACE_SNAPSHOT_FILES = 512
MAX_WORKSPACE_SCAN_DIRECTORIES = 1024
MAX_WORKSPACE_SCAN_ENTRIES = 8192
MAX_WORKSPACE_FILE_BYTES = 16 * 1024 * 1024
MAX_WORKSPACE_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_WORKSPACE_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_WORKSPACE_PAGE = 100
MAX_REVIEW_REASON_BYTES = 16 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x00000400)
_EXCLUDED_DIRECTORY_NAMES = frozenset({".git", ".recovery", "__pycache__"})
MAX_WORKSPACE_PATTERN_MATCHES = 64  # Source249: one name pattern's matches; past this name the folder instead.
_PATTERN_CHARS = frozenset("*?[")
# Source177: what a capture an agent starts leaves out, besides secret-looking files.
_AGENT_SKIPPED_DIRECTORY_NAMES = frozenset({
    "node_modules", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages",
    # Source179: credential folders, for captures from a folder the person listed.
    "AppData", ".ssh", ".codex", ".claude", ".aws", ".gnupg", ".azure", ".kube", ".docker"})
_LEFT_OUT_PATHS_SHOWN = 20


def _agent_capture(created_by: Any) -> bool:
    """Source177: an agent's capture (never the person's own) leaves out secrets and dependency folders."""
    return isinstance(created_by, str) and created_by.startswith("capsule/")


def _looks_secret(name: str) -> bool:
    from .mediated_tool_builtin import looks_secret  # The read tools' own rule; imported late (heavy module).
    return looks_secret(name)


class WorkspaceExperimentError(RuntimeError):
    """Base failure for managed workspace experiment operations."""


class WorkspaceExperimentCancellationError(WorkspaceExperimentError):
    """Cooperative snapshot cancellation before further filesystem work."""


class WorkspaceExperimentConflict(WorkspaceExperimentError):
    """Raised when an immutable or idempotent identity conflicts."""


class WorkspaceExperimentIntegrityError(WorkspaceExperimentError):
    """Raised when durable experiment state fails verification."""


def _canonical_bytes(value: Any, *, maximum: int = MAX_WORKSPACE_MANIFEST_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("workspace experiment value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise ValueError("workspace experiment value exceeds its byte bound")
    return encoded


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _identifier(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _relative_path(value: Any) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("selected paths must be nonempty text")
    if ":" in value or value.startswith(("/", "\\")):
        raise ValueError("selected paths must be relative to the workspace, without a drive or stream name")
    normalized = value.replace("\\", "/").strip("/")
    parts = tuple(part for part in normalized.split("/") if part and part != ".")
    if not parts and normalized == ".":
        return "."  # Source179: the whole folder; the file and byte bounds still hold.
    if not parts or ".." in parts or any(part in _EXCLUDED_DIRECTORY_NAMES for part in parts):
        raise ValueError("selected path is unsafe or belongs to excluded runtime state")
    return "/".join(parts)


_GIT_READ_SECONDS = 30


def _no_repository_above(root: Path) -> bool:
    """mode1 fix 2: True when no git repository can hold `root`: git finds one only through a `.git` entry in the folder
    or a folder above it (AR's git is given no GIT_DIR), so with none anywhere up the path no git call is needed. A
    `.git` found above a mount boundary that git itself would not cross only means git is asked, and answers None."""
    for folder in (root, *root.parents):
        if os.path.lexists(folder / ".git"):
            return False
    return True


def _git_read(command: list[str], env: dict[str, str], cancel_check) -> tuple[int, bytes] | None:
    """One git read that the scan's cancel ends at once (the child is killed and the scan's own cancellation raised);
    None past _GIT_READ_SECONDS (the child is killed)."""
    deadline = time.monotonic() + _GIT_READ_SECONDS
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env) as child:
        while True:
            try:
                out, _ = child.communicate(timeout=0.05)
                return child.returncode, out
            except subprocess.TimeoutExpired:
                cancelled = cancel_check is not None and cancel_check()
                if cancelled or time.monotonic() > deadline:
                    child.kill()
                    child.communicate()
                    if cancelled:
                        raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled") from None
                    return None


def _index_exec_bits(root: Path, cancel_check=None) -> dict[str, bool] | None:
    """mode1: None when the folder's exec bit is the truth (not in a git repo, or the repo's own core.filemode is true
    or not set: git's default). When the repo's own git says false (git sets that itself where the folder can't hold
    modes, as a Windows drive under /mnt, where every file reads as 777): each tracked path under `root`, relative to
    it, with its exec bit as the repo's index holds it. The distro's git reads only that one key of the repo's own
    config file (--local --no-includes: no included file is opened) and the index (no file is hashed, no filter, hook
    or fsmonitor runs); no system or user config. Anything git can't answer in time: None, the folder's bit as before."""
    git = shutil.which("git", path="/usr/bin:/bin") if os.name == "posix" else None
    if git is None or _no_repository_above(root):
        return None
    command = [git, "-C", str(root), "-c", "safe.directory=*", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false"]
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    try:
        value = _git_read([*command, "config", "--local", "--no-includes", "--bool", "--get", "core.filemode"], env,
                          cancel_check)
        if value is None or value[0] or value[1].strip() != b"false":
            return None
        listing = _git_read([*command, "ls-files", "-s", "-z"], env, cancel_check)
    except (OSError, subprocess.SubprocessError):
        return None
    if listing is None or listing[0]:
        return None
    modes: dict[str, bool] = {}
    for entry in filter(None, listing[1].split(b"\0")):
        meta, _, name = entry.partition(b"\t")
        modes.setdefault(os.fsdecode(name), meta.split(b" ", 1)[0] == b"100755")
    return modes


def _recorded_mode(metadata: os.stat_result, relative: str, exec_bits: dict[str, bool] | None) -> int:
    """mode1: the mode a snapshot records. With exec_bits (_index_exec_bits) only the exec bits follow the index (a
    path it doesn't hold is not executable, as git would add it there): the owner's always when executable (fix 1: a
    file the owner can't read is still executable), the others' where their read bits are; the rest is the folder's."""
    mode = stat.S_IMODE(metadata.st_mode)
    if exec_bits is None:
        return mode
    mode &= ~0o111
    return mode | 0o100 | ((mode & 0o044) >> 2) if exec_bits.get(relative, False) else mode


def _is_link_or_reparse(metadata: os.stat_result) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or bool(
        int(getattr(metadata, "st_file_attributes", 0) or 0) & _REPARSE_POINT
    )


def _stat_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        int(metadata.st_dev),
        int(metadata.st_ino),
        int(metadata.st_size),
        int(metadata.st_mtime_ns),
        int(metadata.st_ctime_ns),
    )


def _hash_file(
    path: Path, *, before: os.stat_result, cancel_check: Callable[[], bool] | None
) -> str:
    digest = hashlib.sha256()
    # A replacement FIFO must not block open; a replacement file must not
    # inherit the inspected file's identity or byte allowance.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        inspected_identity = _stat_identity(before)
        opened_identity = _stat_identity(opened)
        # Windows Python can expose creation time through stat() and change
        # time through fstat(). Compare their stable file/size/mtime fields;
        # same-API checks below and in _scan retain the full change timestamp.
        cross_api_matches = (opened_identity[:4] == inspected_identity[:4]
                             and (os.name == 'nt' or opened_identity[4] == inspected_identity[4]))
        if not stat.S_ISREG(opened.st_mode) or not cross_api_matches:
            raise WorkspaceExperimentConflict("workspace file changed before snapshot read")
        remaining = int(before.st_size)
        while True:
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled")
            chunk = stream.read(min(1024 * 1024, remaining + 1))
            if len(chunk) > remaining:
                raise WorkspaceExperimentConflict("workspace file grew during snapshot read")
            if not chunk:
                if remaining or _stat_identity(os.fstat(stream.fileno())) != opened_identity:
                    raise WorkspaceExperimentConflict("workspace file changed during snapshot read")
                return digest.hexdigest()
            remaining -= len(chunk)
            digest.update(chunk)


# The exact ordered columns each store table is created with (_initialize's
# CREATE TABLE statements; there are no ALTER TABLE upgrades).  The core
# tables exist in every saved store; the session and command-run tables were
# added later and are created when absent, so they are checked when present.
_WORKSPACE_CORE_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "workspace_experiment_meta": ("singleton", "schema_version", "revision"),
    "workspace_experiment_snapshots": (
        "snapshot_id",
        "snapshot_kind",
        "snapshot_sha256",
        "base_checkpoint_id",
        "created_by",
        "created_at_ns",
        "manifest_json",
        "manifest_sha256",
        "revision",
    ),
    "workspace_experiment_reviews": (
        "review_id",
        "candidate_id",
        "reviewer_id",
        "decision",
        "reviewed_at_ns",
        "review_json",
        "review_sha256",
        "revision",
    ),
}
_WORKSPACE_OPTIONAL_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "workspace_session_bindings": (
        "capsule_id",
        "experiment_id",
        "request_sha256",
        "receipt_sha256",
        "checkpoint_sha256",
        "created_by",
    ),
    "workspace_session_releases": ("capsule_id", "review_sha256", "release_json"),
    "workspace_command_runs": (
        "run_id",
        "experiment_id",
        "request_json",
        "result_json",
        "log_name",
    ),
}

# A saved store whose files change while the start check reads them is being
# written by another connection; the check is repeated on a settled snapshot
# for about as long as the writers' own 5 s busy timeout would wait.
_PREFLIGHT_SIDECAR_SUFFIXES = ("-journal", "-wal")
_PREFLIGHT_SETTLE_SECONDS = 5.0
_PREFLIGHT_MAX_ATTEMPTS = 64
_PREFLIGHT_FIRST_DELAY_SECONDS = 0.005
_PREFLIGHT_MAX_DELAY_SECONDS = 0.1


# SQLite compares identifiers case-insensitively for ASCII letters only, so
# WORKSPACE_COMMAND_RUNS is the same table as workspace_command_runs (and
# CREATE TABLE IF NOT EXISTS would keep it); saved names are folded the same way.
_SQLITE_IDENTIFIER_FOLD = {code: code + 32 for code in range(ord("A"), ord("Z") + 1)}


def _sqlite_name_key(name: Any) -> Any:
    return name.translate(_SQLITE_IDENTIFIER_FOLD) if isinstance(name, str) else name


def _preflight_table(
    connection: sqlite3.Connection, objects: list[Any], table: str, expected: tuple[str, ...]
) -> None:
    matches = [row for row in objects if _sqlite_name_key(row[1]) == table]
    if (
        len(matches) != 1
        or matches[0][0] != "table"
        or not isinstance(matches[0][2], str)
        or not matches[0][2].lstrip().upper().startswith("CREATE TABLE")
    ):
        raise WorkspaceExperimentIntegrityError("workspace experiment store schema is incompatible")
    # table_xinfo, unlike table_info, also lists generated and hidden
    # columns, so the complete ordered column list is compared.
    columns = connection.execute(f"PRAGMA table_xinfo({table})").fetchall()
    if tuple(row[1] for row in columns) != expected or any(row[6] != 0 for row in columns):
        raise WorkspaceExperimentIntegrityError("workspace experiment store schema is incompatible")


def _preflight_workspace_experiment_database(connection: sqlite3.Connection) -> None:
    """Read-only integrity and schema checks for an existing workspace experiment store."""
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        objects = connection.execute("SELECT type,name,sql FROM sqlite_master").fetchall()
        integrity = [
            tuple(row) for row in connection.execute("PRAGMA integrity_check(1)").fetchall()
        ]
        if integrity != [("ok",)]:
            raise WorkspaceExperimentIntegrityError(
                "workspace experiment store failed its integrity check"
            )
        if not objects:
            return
        for table, expected in _WORKSPACE_CORE_TABLE_COLUMNS.items():
            _preflight_table(connection, objects, table, expected)
        present = {_sqlite_name_key(row[1]) for row in objects}
        for table, expected in _WORKSPACE_OPTIONAL_TABLE_COLUMNS.items():
            if table in present:
                _preflight_table(connection, objects, table, expected)
        row = connection.execute(
            "SELECT schema_version FROM workspace_experiment_meta WHERE singleton=1"
        ).fetchone()
        if row is not None and row[0] != WORKSPACE_EXPERIMENT_STORE_SCHEMA_VERSION:
            raise WorkspaceExperimentIntegrityError(
                "workspace experiment store schema is unsupported"
            )
    except sqlite3.DatabaseError as error:
        raise WorkspaceExperimentIntegrityError(
            "workspace experiment store could not be read"
        ) from error


def _preflight_check_file(target: str | Path, *, uri: bool) -> None:
    try:
        connection = sqlite3.connect(target, uri=uri, isolation_level=None)
    except sqlite3.DatabaseError as error:
        raise WorkspaceExperimentIntegrityError(
            "workspace experiment store could not be read"
        ) from error
    try:
        _preflight_workspace_experiment_database(connection)
    finally:
        connection.close()


def _store_file_signature(database_path: Path) -> tuple[Any, ...]:
    """Identity, size and change times of the store and its rollback/WAL files.

    A missing file is None, so a journal that a committing writer removed
    shows up as a change, as does any page or WAL frame it wrote.
    """
    entries: list[Any] = []
    for suffix in ("", *_PREFLIGHT_SIDECAR_SUFFIXES):
        try:
            status = os.stat(f"{database_path}{suffix}")
        except FileNotFoundError:
            entries.append(None)
        else:
            entries.append(
                (status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)
            )
    return tuple(entries)


class WorkspaceExperimentAuthority:
    """Own content-addressed selected-path snapshots and independent reviews."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        workspace_root: str | Path,
        artifact_store: ProductArtifactStore,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        supplied_root = Path(os.path.abspath(os.fspath(workspace_root)))
        root_metadata = supplied_root.lstat()
        if _is_link_or_reparse(root_metadata) or not stat.S_ISDIR(root_metadata.st_mode):
            raise ValueError("workspace_root must be a real directory")
        self.workspace_root = supplied_root.resolve(strict=True)
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError(
                "workspace experiment operation_log must be OperationDebugLog or null"
            )
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.artifact_store = artifact_store
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        parent_metadata = self.database_path.parent.lstat()
        if _is_link_or_reparse(parent_metadata) or not stat.S_ISDIR(parent_metadata.st_mode):
            raise ValueError("workspace experiment state root must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            metadata = self.database_path.lstat()
            if _is_link_or_reparse(metadata) or not stat.S_ISREG(metadata.st_mode):
                raise ValueError("workspace experiment database must be a regular file")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        return connection

    def _preflight_existing(self) -> None:
        """Validate a saved store with reads that cannot change or add files.

        Without a rollback journal or WAL file, the saved store is opened
        through an immutable read-only URI: SQLite then takes no locks, runs
        no recovery and creates no -wal/-shm/-journal files.  When such a file
        exists, its recovery is run on a private copy instead, and the saved
        store and its sidecars are left exactly as found.

        These reads take no lock, so a writer may commit while they run; a
        snapshot is therefore judged only when the store files were unchanged
        across the whole attempt; otherwise the check is repeated briefly.
        """
        deadline = time.monotonic() + _PREFLIGHT_SETTLE_SECONDS
        delay = _PREFLIGHT_FIRST_DELAY_SECONDS
        for _attempt in range(_PREFLIGHT_MAX_ATTEMPTS):
            if self._preflight_attempt():
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(delay)
            delay = min(delay * 2, _PREFLIGHT_MAX_DELAY_SECONDS)
        raise WorkspaceExperimentError(
            "workspace experiment store kept changing while it was checked at start"
        )

    def _preflight_attempt(self) -> bool:
        """Check one snapshot; False when the store files changed meanwhile."""
        before = _store_file_signature(self.database_path)
        if before[0] is None or before[0][1] == 0:
            # Removed or emptied meanwhile: the normal initialization creates it.
            return _store_file_signature(self.database_path) == before
        sidecars = [
            suffix
            for suffix, entry in zip(_PREFLIGHT_SIDECAR_SUFFIXES, before[1:])
            if entry is not None
        ]
        failure: WorkspaceExperimentIntegrityError | None = None
        try:
            if not sidecars:
                _preflight_check_file(
                    self.database_path.as_uri() + "?mode=ro&immutable=1", uri=True
                )
            else:
                with tempfile.TemporaryDirectory(
                    prefix=".workspace-experiments-preflight-", dir=self.database_path.parent
                ) as directory:
                    copy = Path(directory) / self.database_path.name
                    try:
                        shutil.copyfile(self.database_path, copy)
                        for suffix in sidecars:
                            shutil.copyfile(
                                Path(f"{self.database_path}{suffix}"),
                                Path(f"{copy}{suffix}"),
                            )
                    except FileNotFoundError:
                        # A committing writer removed a file this attempt saw.
                        return False
                    _preflight_check_file(copy, uri=False)
        except WorkspaceExperimentIntegrityError as error:
            failure = error
        if _store_file_signature(self.database_path) != before:
            return False
        if failure is not None:
            raise failure
        return True

    def _initialize(self) -> None:
        # A saved store is checked before any connection that could write to
        # it is opened: a corrupt, damaged or incompatible store is left
        # byte-for-byte as saved, with no -wal/-shm/-journal files created.
        try:
            existing = self.database_path.stat().st_size > 0
        except FileNotFoundError:
            existing = False
        if existing:
            self._preflight_existing()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS workspace_experiment_meta("
                "singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
                "schema_version INTEGER NOT NULL,revision INTEGER NOT NULL) STRICT"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS workspace_experiment_snapshots("
                "snapshot_id TEXT PRIMARY KEY,snapshot_kind TEXT NOT NULL,"
                "snapshot_sha256 TEXT NOT NULL,base_checkpoint_id TEXT,"
                "created_by TEXT NOT NULL,created_at_ns INTEGER NOT NULL,"
                "manifest_json BLOB NOT NULL,manifest_sha256 TEXT NOT NULL,"
                "revision INTEGER NOT NULL,"
                "CHECK(snapshot_kind IN ('checkpoint','promotion_candidate'))) STRICT"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS workspace_experiment_reviews("
                "review_id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL UNIQUE,"
                "reviewer_id TEXT NOT NULL,decision TEXT NOT NULL,"
                "reviewed_at_ns INTEGER NOT NULL,review_json BLOB NOT NULL,"
                "review_sha256 TEXT NOT NULL,revision INTEGER NOT NULL,"
                "FOREIGN KEY(candidate_id) REFERENCES workspace_experiment_snapshots(snapshot_id),"
                "CHECK(decision IN ('approved','rejected'))) STRICT"
            )
            meta = connection.execute(
                "SELECT schema_version,revision FROM workspace_experiment_meta WHERE singleton=1"
            ).fetchone()
            if meta is None:
                connection.execute(
                    "INSERT INTO workspace_experiment_meta(singleton,schema_version,revision) VALUES(1,?,0)",
                    (WORKSPACE_EXPERIMENT_STORE_SCHEMA_VERSION,),
                )
            elif int(meta["schema_version"]) != WORKSPACE_EXPERIMENT_STORE_SCHEMA_VERSION:
                raise WorkspaceExperimentIntegrityError(
                    "workspace experiment store schema is unsupported"
                )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS workspace_session_bindings("
                "capsule_id TEXT PRIMARY KEY,experiment_id TEXT NOT NULL UNIQUE,"
                "request_sha256 TEXT NOT NULL,receipt_sha256 TEXT NOT NULL,"
                "checkpoint_sha256 TEXT NOT NULL,created_by TEXT NOT NULL) STRICT"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS workspace_session_releases("
                "capsule_id TEXT PRIMARY KEY,review_sha256 TEXT NOT NULL,"
                "release_json BLOB NOT NULL,"
                "FOREIGN KEY(capsule_id) REFERENCES workspace_session_bindings(capsule_id)) STRICT"
            )
            connection.execute(
                'CREATE TABLE IF NOT EXISTS workspace_command_runs('
                'run_id TEXT PRIMARY KEY,experiment_id TEXT NOT NULL,request_json BLOB NOT NULL,'
                'result_json BLOB,log_name TEXT) STRICT'
            )
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _selected_paths(self, values: Sequence[str]) -> tuple[str, ...]:
        if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
            raise TypeError("selected_paths must be an array")
        normalized = tuple(sorted(_relative_path(value) for value in values))
        if (
            not normalized
            or len(normalized) > MAX_WORKSPACE_SELECTED_PATHS
            or len(normalized) != len(set(normalized))
        ):
            raise ValueError("selected_paths must be bounded and unique")
        return normalized

    def _validate_target(self, relative: str) -> Path:
        current = self.workspace_root
        for part in relative.split("/"):
            current = current / part
            metadata = current.lstat()
            if _is_link_or_reparse(metadata):
                raise ValueError("workspace paths cannot contain links or reparse points")
        resolved = current.resolve(strict=True)
        if self.workspace_root != resolved and self.workspace_root not in resolved.parents:
            raise ValueError("workspace path escapes workspace_root")
        return current

    def _pattern_matches(self, selected_paths: tuple[str, ...], *, agent: bool,
                         left_out: list[str] | None, compare: bool = False) -> tuple[str, ...]:
        """Source249 (proof 5): a name pattern (*, ?, [...]) in the last part of a selected path picks the matching
        entries of that one folder, so "the files ending in _plan.md" needs no listing first. A match is treated as
        an entry of a selected folder is; no recursion; at most MAX_WORKSPACE_PATTERN_MATCHES per pattern.
        delfix1: in a compare (`compare`), a pattern whose folder or matches are gone picks nothing: its files
        were deleted, which the compare shows."""
        out: set[str] = set()
        for selected in selected_paths:
            parts = selected.split("/")
            if not _PATTERN_CHARS.intersection(selected):
                out.add(selected)
                continue
            if any(_PATTERN_CHARS.intersection(part) for part in parts[:-1]):
                raise ValueError(f"{selected}: a name pattern may only be in the last part of a path")
            parent = "/".join(parts[:-1])
            try:
                folder = self._validate_target(parent) if parent else self.workspace_root
            except FileNotFoundError:
                if compare:
                    continue
                raise KeyError(f"{parent} does not exist in this folder; capture only paths that exist") from None
            if not stat.S_ISDIR(folder.lstat().st_mode):
                raise ValueError(f"{parent} is not a folder, so {parts[-1]} can't match anything in it")
            matches = []
            with os.scandir(folder) as entries:
                for entry in entries:
                    if not fnmatch.fnmatchcase(entry.name, parts[-1]):
                        continue
                    child = folder / entry.name
                    metadata = child.lstat()
                    relative = child.relative_to(self.workspace_root).as_posix()
                    if stat.S_ISDIR(metadata.st_mode) and entry.name in _EXCLUDED_DIRECTORY_NAMES:
                        continue
                    if agent and (_looks_secret(entry.name) if stat.S_ISREG(metadata.st_mode) else
                                  stat.S_ISDIR(metadata.st_mode) and entry.name in _AGENT_SKIPPED_DIRECTORY_NAMES):
                        if left_out is not None:
                            left_out.append(relative)
                        continue
                    if _is_link_or_reparse(metadata):
                        raise ValueError(f"{relative} is a link or reparse point; a pattern can't take it")
                    matches.append(relative)
            if not matches:
                if compare:
                    continue
                raise KeyError(f"{selected} matched nothing in this folder; capture only paths that exist")
            if len(matches) > MAX_WORKSPACE_PATTERN_MATCHES:
                raise ValueError(f"{selected} matched {len(matches)} entries, more than {MAX_WORKSPACE_PATTERN_MATCHES}; "
                                 "name a narrower pattern, or the folder itself")
            out.update(matches)
        return tuple(sorted(out))

    def _candidate_files(
        self, selected_paths: tuple[str, ...], *, cancel_check: Callable[[], bool] | None,
        agent: bool = False, left_out: list[str] | None = None, compare: bool = False,
    ) -> tuple[Path, ...]:
        """delfix1: `compare` is only for comparing an existing checkpoint that held files. There a selected path
        that is gone, or a selection with nothing left, means its files were deleted: they are left out of the
        result (the compare lists them as deleted), never a refusal. Every capture keeps the refusals."""
        by_relative: dict[str, Path] = {}
        visited_directories: set[str] = set()
        observed_entries = 0

        def check_cancelled() -> None:
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled")

        selected_paths = self._pattern_matches(selected_paths, agent=agent, left_out=left_out, compare=compare)
        for selected in selected_paths:
            check_cancelled()
            try:
                target = self._validate_target(selected)
            except FileNotFoundError:
                if compare:
                    continue
                # Source195 (proof 1): a selected path that isn't there is the caller's mistake, not damaged state.
                raise KeyError(f"{selected} does not exist in this folder; capture only paths that exist") from None
            metadata = target.lstat()
            if agent and any(part in _AGENT_SKIPPED_DIRECTORY_NAMES for part in selected.split("/")):
                raise ValueError(f"{selected} is a dependency folder; an agent's copy leaves it out. Select the "
                                 "source paths instead.")
            if agent and stat.S_ISREG(metadata.st_mode) and _looks_secret(target.name):
                raise ValueError(f"{selected} looks like a secret; an agent's copy never takes it. Leave it out.")
            if stat.S_ISREG(metadata.st_mode):
                by_relative[target.relative_to(self.workspace_root).as_posix()] = target
                if len(by_relative) > MAX_WORKSPACE_SNAPSHOT_FILES:
                    raise ValueError("workspace snapshot exceeds its file bound")
                continue
            if not stat.S_ISDIR(metadata.st_mode):
                raise ValueError("selected path must be a regular file or directory")
            pending = [target]
            while pending:
                check_cancelled()
                directory_path = pending.pop()
                relative_directory = directory_path.relative_to(self.workspace_root).as_posix()
                if relative_directory in visited_directories:
                    continue
                if len(visited_directories) >= MAX_WORKSPACE_SCAN_DIRECTORIES:
                    raise ValueError("workspace snapshot exceeds its directory scan bound")
                visited_directories.add(relative_directory)
                self._validate_target(relative_directory)
                directory_metadata = directory_path.lstat()
                if not stat.S_ISDIR(directory_metadata.st_mode):
                    raise WorkspaceExperimentConflict("workspace directory changed during snapshot")
                # scandir streams entries; os.walk materializes an entire wide
                # directory before a caller can enforce a limit or cancellation.
                with os.scandir(directory_path) as entries:
                    for entry in entries:
                        check_cancelled()
                        observed_entries += 1
                        if observed_entries > MAX_WORKSPACE_SCAN_ENTRIES:
                            raise ValueError("workspace snapshot exceeds its entry scan bound")
                        child = directory_path / entry.name
                        child_metadata = child.lstat()
                        if stat.S_ISDIR(child_metadata.st_mode) and entry.name in _EXCLUDED_DIRECTORY_NAMES:
                            if agent and left_out is not None and entry.name == ".git":
                                left_out.append(child.relative_to(self.workspace_root).as_posix())  # Source179.
                            continue
                        if agent and (_looks_secret(entry.name) if stat.S_ISREG(child_metadata.st_mode) else
                                      stat.S_ISDIR(child_metadata.st_mode)
                                      and entry.name in _AGENT_SKIPPED_DIRECTORY_NAMES):
                            if left_out is not None:
                                left_out.append(child.relative_to(self.workspace_root).as_posix())
                            continue
                        if _is_link_or_reparse(child_metadata):
                            raise ValueError("workspace directory contains a link or reparse point")
                        if stat.S_ISDIR(child_metadata.st_mode):
                            pending.append(child)
                            continue
                        if not stat.S_ISREG(child_metadata.st_mode):
                            raise ValueError("workspace directory contains a special entry")
                        relative = child.relative_to(self.workspace_root).as_posix()
                        by_relative[relative] = child
                        if len(by_relative) > MAX_WORKSPACE_SNAPSHOT_FILES:
                            raise ValueError("workspace snapshot exceeds its file bound")
                if _stat_identity(directory_path.lstat()) != _stat_identity(directory_metadata):
                    raise WorkspaceExperimentConflict("workspace directory changed during snapshot")
        ordered = tuple(by_relative[key] for key in sorted(by_relative))
        if not ordered and not compare:
            raise ValueError("selected paths contain no regular files")
        return ordered

    def _scan(
        self,
        selected_paths: tuple[str, ...],
        *,
        store_artifacts: bool,
        owner_id: str | None,
        cancel_check: Callable[[], bool] | None,
        agent: bool = False,
        left_out: list[str] | None = None,
        compare: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        files: list[dict[str, Any]] = []
        total_bytes = 0
        exec_bits = _index_exec_bits(self.workspace_root, cancel_check)  # mode1
        for path in self._candidate_files(selected_paths, cancel_check=cancel_check, agent=agent, left_out=left_out,
                                          compare=compare):
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled")
            before = path.lstat()
            if _is_link_or_reparse(before) or not stat.S_ISREG(before.st_mode):
                raise ValueError("workspace file identity changed during snapshot")
            size = int(before.st_size)
            if size > MAX_WORKSPACE_FILE_BYTES:
                raise ValueError("workspace file exceeds its snapshot byte bound")
            total_bytes += size
            if total_bytes > MAX_WORKSPACE_SNAPSHOT_BYTES:
                raise ValueError("workspace snapshot exceeds its total byte bound")
            digest = _hash_file(path, before=before, cancel_check=cancel_check)
            after = path.lstat()
            if _stat_identity(before) != _stat_identity(after):
                raise WorkspaceExperimentConflict(
                    "workspace file changed while its snapshot was being captured"
                )
            artifact_id = None
            if store_artifacts and size:
                expected_id = "sha256:" + digest
                artifact = self.artifact_store.get(expected_id)
                if artifact is None:
                    try:
                        artifact = self.artifact_store.put_file(
                            path, media_type="application/octet-stream",
                            producer="agent-rocko.workspace-experiments",
                            provenance={"source": "managed-workspace-snapshot"},
                            # Path and ownership belong to the immutable snapshot
                            # and its references, not the shared content blob.
                            metadata={}, cancel_check=cancel_check,
                            expected_sha256=digest, expected_size_bytes=size,
                        )
                    except ProductArtifactConflict:
                        # Another importer may have published these same bytes
                        # with its own immutable provenance in the meantime.
                        if self.artifact_store.get(expected_id) is None:
                            raise
                artifact = self.artifact_store.verify(expected_id, cancel_check=cancel_check)
                if artifact.sha256 != digest or artifact.size_bytes != size:
                    raise WorkspaceExperimentIntegrityError("shared artifact differs from the captured file")
                artifact_id = artifact.artifact_id
            relative = path.relative_to(self.workspace_root).as_posix()
            files.append(
                {
                    "path": relative,
                    "size_bytes": size,
                    "sha256": digest,
                    "mode": _recorded_mode(before, relative, exec_bits),
                    "artifact_id": artifact_id,
                }
            )
        return files, total_bytes

    def _snapshot(
        self,
        *,
        kind: str,
        selected_paths: Sequence[str],
        created_by: str,
        base_checkpoint_id: str | None,
        cancel_check: Callable[[], bool] | None,
        _empty_project: bool = False,
    ) -> dict[str, Any]:
        actor = _identifier(created_by, "created_by")
        if _empty_project and (kind != "checkpoint" or selected_paths):
            raise ValueError("An empty project cannot capture existing source paths")
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled")
        selected = () if _empty_project else self._selected_paths(selected_paths)
        if kind == "checkpoint":
            if base_checkpoint_id is not None:
                raise ValueError("checkpoint cannot name a base checkpoint")
            prefix = "workspace-checkpoint"
            agent = _agent_capture(actor)
        elif kind == "promotion_candidate":
            base_checkpoint_id = _identifier(base_checkpoint_id, "base_checkpoint_id")
            base = self.get_snapshot(base_checkpoint_id)
            if base["snapshot_kind"] != "checkpoint":
                raise ValueError("promotion base must be a checkpoint")
            if tuple(base["selected_paths"]) != selected:
                raise ValueError("promotion paths must exactly match the base checkpoint")
            prefix = "workspace-candidate"
            agent = _agent_capture(base["created_by"])  # Source177: a write-back follows its checkpoint's rule.
        else:
            raise ValueError("snapshot kind is unsupported")

        # First scan establishes the exact identity.  Artifact import repeats
        # and verifies each nonempty file; a concurrent change fails closed.
        left_out: list[str] = []
        identity_files, total_bytes = ([], 0) if _empty_project else self._scan(
            selected,
            store_artifacts=False,
            owner_id=None,
            cancel_check=cancel_check,
            agent=agent,
            left_out=left_out,
        )
        identity = {
            "schema_version": WORKSPACE_EXPERIMENT_SCHEMA_VERSION,
            "snapshot_kind": kind,
            "workspace_id": "sha256:" + _sha256(str(self.workspace_root).encode("utf-8")),
            "base_checkpoint_id": base_checkpoint_id,
            "selected_paths": list(selected),
            "files": identity_files,
            "file_count": len(identity_files),
            "total_bytes": total_bytes,
            "created_by": actor,
        }
        identity_sha256 = _sha256(_canonical_bytes(identity))
        snapshot_id = f"{prefix}:{identity_sha256}"
        stored_files, stored_total = ([], 0) if _empty_project else self._scan(
            selected,
            store_artifacts=True,
            owner_id=snapshot_id,
            cancel_check=cancel_check,
            agent=agent,
        )
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("workspace snapshot was cancelled")
        if (
            stored_total != total_bytes
            or [dict(item, artifact_id=None) for item in stored_files] != identity_files
        ):
            raise WorkspaceExperimentConflict(
                "workspace changed between identity and artifact capture"
            )
        created_at_ns = max(int(self.clock_ns()), 1)
        manifest = {
            **identity,
            "snapshot_id": snapshot_id,
            "snapshot_sha256": identity_sha256,
            "created_at_ns": created_at_ns,
            "files": stored_files,
            "content_restorable": True,
            "empty_files_require_no_blob": True,
        }
        manifest_bytes = _canonical_bytes(manifest)
        manifest_sha256 = _sha256(manifest_bytes)
        connection = self._connect()
        created = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT manifest_json FROM workspace_experiment_snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            ).fetchone()
            if existing is not None:
                observed = bytes(existing["manifest_json"])
                observed_value = json.loads(observed)
                # Creation time is intentionally not part of content identity.
                comparable = dict(observed_value)
                comparable.pop("created_at_ns", None)
                proposed = dict(manifest)
                proposed.pop("created_at_ns", None)
                if comparable != proposed:
                    raise WorkspaceExperimentConflict(
                        "snapshot identity already belongs to different immutable input"
                    )
                manifest = observed_value
            else:
                revision = int(
                    connection.execute(
                        "SELECT revision FROM workspace_experiment_meta WHERE singleton=1"
                    ).fetchone()[0]
                ) + 1
                connection.execute(
                    "UPDATE workspace_experiment_meta SET revision=? WHERE singleton=1",
                    (revision,),
                )
                connection.execute(
                    "INSERT INTO workspace_experiment_snapshots("
                    "snapshot_id,snapshot_kind,snapshot_sha256,base_checkpoint_id,"
                    "created_by,created_at_ns,manifest_json,manifest_sha256,revision) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        snapshot_id,
                        kind,
                        identity_sha256,
                        base_checkpoint_id,
                        actor,
                        created_at_ns,
                        manifest_bytes,
                        manifest_sha256,
                        revision,
                    ),
                )
                created = True
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

        # Retry completes references if a prior attempt stopped after the
        # snapshot commit. Use its original timestamp for exact idempotence.
        for index, item in enumerate(manifest["files"]):
            artifact_id = item["artifact_id"]
            if artifact_id is None:
                continue
            self.artifact_store.add_reference(
                ProductArtifactReference(
                    reference_id=f"workspace-snapshot:{identity_sha256}:{index}",
                    artifact_id=artifact_id,
                    owner_kind="system",
                    owner_id=snapshot_id,
                    purpose="workspace-snapshot",
                    created_at_ns=manifest["created_at_ns"],
                    retain_until_ns=None,
                )
            )
        result = dict(manifest)
        result["created"] = created
        if left_out:
            # Source177: outside the identity, so the snapshot id does not depend on it.
            result["left_out"] = {"count": len(left_out), "paths": sorted(left_out)[:_LEFT_OUT_PATHS_SHOWN],
                                  "reason": "secret-looking files and dependency folders stay out of an agent's copy"}
        self._emit(
            "workspace.experiment.snapshot",
            "Captured an immutable managed workspace snapshot.",
            actor,
            {"snapshot_id": snapshot_id, "snapshot_kind": kind, "created": created},
        )
        return result

    def create_empty_checkpoint(self, *, created_by, cancel_check=None):
        """Empty project baseline: no source scan, source content or file import."""
        return self._snapshot(kind="checkpoint", selected_paths=(),
            created_by=created_by, base_checkpoint_id=None,
            cancel_check=cancel_check, _empty_project=True)

    def capture_checkpoint(
        self,
        selected_paths: Sequence[str],
        *,
        created_by: str,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        return self._snapshot(
            kind="checkpoint",
            selected_paths=selected_paths,
            created_by=created_by,
            base_checkpoint_id=None,
            cancel_check=cancel_check,
        )

    def inspect_artifact_file(self, path: str, *, cancel_check=None) -> dict[str, Any]:
        """Review one real managed file without importing it or traversing a tree."""
        if (not isinstance(path, str) or len(path.encode("utf-8")) > 1024
                or ":" in path or path.startswith(("/", "\\"))):
            raise ValueError("Use a bounded workspace-relative file path")
        relative = _relative_path(path)
        if relative != path.replace("\\", "/"):
            raise ValueError("Workspace file path must be normalized")
        target = self._validate_target(relative)
        before = target.lstat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_WORKSPACE_FILE_BYTES:
            raise ValueError("Choose a nonempty regular workspace file up to 16 MiB")
        digest = _hash_file(target, before=before, cancel_check=cancel_check)
        if _stat_identity(before) != _stat_identity(target.lstat()):
            raise WorkspaceExperimentConflict("Workspace file changed during review")
        media_type = mimetypes.guess_type(relative)[0] or "application/octet-stream"
        if Path(relative).suffix.lower() in {".py", ".js", ".ts", ".json", ".md", ".yaml", ".yml"}:
            media_type = "text/plain"
        return {"path": relative, "sha256": digest, "artifact_id": "sha256:" + digest,
                "size_bytes": before.st_size, "media_type": media_type}

    def capture_artifact_file(self, path: str, *, expected_sha256: str, cancel_check=None):
        reviewed = self.inspect_artifact_file(path, cancel_check=cancel_check)
        if reviewed["sha256"] != expected_sha256:
            raise WorkspaceExperimentConflict("Workspace file changed since review; inspect it again")
        artifact = self.artifact_store.get(reviewed["artifact_id"])
        if artifact is None:
            try:
                artifact = self.artifact_store.put_file(
                    self._validate_target(reviewed["path"]), media_type=reviewed["media_type"],
                    producer="agent-rocko.workspace-attachment", provenance={"source": "managed-workspace-file"},
                    metadata={}, cancel_check=cancel_check, expected_sha256=expected_sha256,
                    expected_size_bytes=reviewed["size_bytes"],
                )
            except ProductArtifactConflict:
                if self.artifact_store.get(reviewed["artifact_id"]) is None:
                    raise
        verified = self.artifact_store.verify(reviewed["artifact_id"], cancel_check=cancel_check)
        # storage-engine rework 2: the file may match media saved by other work; record the person's copy.
        self.artifact_store.mark_imported(verified.artifact_id, producer="agent-rocko.workspace-attachment")
        return verified

    def prepare_promotion(
        self,
        checkpoint_id: str,
        *,
        created_by: str,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        checkpoint = self.get_snapshot(checkpoint_id)
        if checkpoint["snapshot_kind"] != "checkpoint":
            raise ValueError("promotion base must be a checkpoint")
        candidate = self._snapshot(
            kind="promotion_candidate",
            selected_paths=checkpoint["selected_paths"],
            created_by=created_by,
            base_checkpoint_id=checkpoint["snapshot_id"],
            cancel_check=cancel_check,
        )
        comparison = self.compare_snapshots(checkpoint["snapshot_id"], candidate["snapshot_id"])
        return {"candidate": candidate, "comparison": comparison, "promotion_performed": False}

    @staticmethod
    def _decode_snapshot(row: sqlite3.Row) -> dict[str, Any]:
        raw = bytes(row["manifest_json"])
        if _sha256(raw) != row["manifest_sha256"]:
            raise WorkspaceExperimentIntegrityError("snapshot manifest hash mismatch")
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or value.get("snapshot_id") != row["snapshot_id"]
            or value.get("snapshot_sha256") != row["snapshot_sha256"]
            or value.get("snapshot_kind") != row["snapshot_kind"]
        ):
            raise WorkspaceExperimentIntegrityError("snapshot columns disagree")
        return value

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        selected = _identifier(snapshot_id, "snapshot_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM workspace_experiment_snapshots WHERE snapshot_id=?",
                (selected,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError("workspace snapshot was not found")
        return self._decode_snapshot(row)

    @staticmethod
    def _comparison(
        checkpoint: Mapping[str, Any],
        observed_files: Sequence[Mapping[str, Any]],
        *,
        observed_snapshot_id: str | None,
    ) -> dict[str, Any]:
        baseline = {item["path"]: item for item in checkpoint["files"]}
        observed = {item["path"]: item for item in observed_files}
        added = sorted(set(observed) - set(baseline))
        deleted = sorted(set(baseline) - set(observed))
        modified = sorted(
            path
            for path in set(baseline) & set(observed)
            if (
                baseline[path]["sha256"],
                baseline[path]["size_bytes"],
            )
            != (observed[path]["sha256"], observed[path]["size_bytes"])
        )
        mode_changed = sorted(
            path
            for path in set(baseline) & set(observed)
            if baseline[path]["mode"] != observed[path]["mode"]
        )
        basis = {
            "schema_version": WORKSPACE_EXPERIMENT_SCHEMA_VERSION,
            "checkpoint_id": checkpoint["snapshot_id"],
            "checkpoint_sha256": checkpoint["snapshot_sha256"],
            "observed_snapshot_id": observed_snapshot_id,
            "observed_files_sha256": _sha256(_canonical_bytes(list(observed_files))),
            "added": added,
            "deleted": deleted,
            "modified": modified,
            "mode_changed": mode_changed,
            "unchanged_count": len(set(baseline) & set(observed)) - len(set(modified) | set(mode_changed)),
        }
        return {
            **basis,
            "comparison_sha256": _sha256(_canonical_bytes(basis)),
            "has_changes": bool(added or deleted or modified or mode_changed),
            "mutates_state": False,
        }

    def compare_checkpoint(
        self,
        checkpoint_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        checkpoint = self.get_snapshot(checkpoint_id)
        if checkpoint["snapshot_kind"] != "checkpoint":
            raise ValueError("comparison source must be a checkpoint")
        files, _total = self._scan(
            tuple(checkpoint["selected_paths"]),
            store_artifacts=False,
            owner_id=None,
            cancel_check=cancel_check,
            agent=_agent_capture(checkpoint["created_by"]),
            # delfix1: files deleted since the checkpoint show as deleted, even all of them. A checkpoint that never
            # held a file keeps today's refusal.
            compare=bool(checkpoint["files"]),
        )
        self.require_deleted_means_gone(checkpoint["files"], files)
        return self._comparison(checkpoint, files, observed_snapshot_id=None)

    def require_deleted_means_gone(self, checkpoint_files, observed_files) -> None:
        """delfix1 (Codex 1, the auditor's final rule): a checkpoint file the compare did not observe is "deleted"
        when nothing stands at its path, a parent of it is now a file, or a folder stands there (empty or full: its
        inner files show as added, and an empty folder hides no content), so a normal change never blocks a review.
        Only a link (also at a parent) or a special file there is refused, in plain words."""
        observed = {row["path"] for row in observed_files}
        for row in checkpoint_files:
            path = row["path"]
            if path in observed:
                continue
            current, parts = self.workspace_root, path.split("/")
            for index, part in enumerate(parts):
                current = current / part
                try:
                    metadata = current.lstat()
                except (FileNotFoundError, NotADirectoryError):
                    break  # Nothing at the path: deleted.
                if _is_link_or_reparse(metadata):
                    found = "a link"
                elif index < len(parts) - 1:
                    if stat.S_ISDIR(metadata.st_mode):
                        continue
                    break  # A file where a parent folder was: nothing at the path itself.
                elif stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode):
                    break  # A file the scan's own rules left out, or a folder in its place: deleted.
                else:
                    found = "a special file"
                raise ValueError(f"{path} is now {found} where the checkpoint held a file, so the compare can't "
                                 "count it as deleted. Remove it or put the file back, then compare again.")

    def compare_snapshots(self, checkpoint_id: str, candidate_id: str) -> dict[str, Any]:
        checkpoint = self.get_snapshot(checkpoint_id)
        candidate = self.get_snapshot(candidate_id)
        if checkpoint["snapshot_kind"] != "checkpoint":
            raise ValueError("comparison source must be a checkpoint")
        if (
            candidate["snapshot_kind"] != "promotion_candidate"
            or candidate["base_checkpoint_id"] != checkpoint["snapshot_id"]
        ):
            raise ValueError("candidate is not bound to the checkpoint")
        return self._comparison(
            checkpoint,
            candidate["files"],
            observed_snapshot_id=candidate["snapshot_id"],
        )

    def review_promotion(
        self,
        candidate_id: str,
        *,
        expected_candidate_sha256: str,
        expected_comparison_sha256: str,
        review_id: str,
        reviewer_id: str,
        decision: str,
        reason: str,
    ) -> dict[str, Any]:
        candidate = self.get_snapshot(candidate_id)
        if candidate["snapshot_kind"] != "promotion_candidate":
            raise ValueError("promotion review requires an immutable candidate")
        if expected_candidate_sha256 != candidate["snapshot_sha256"]:
            raise WorkspaceExperimentConflict("candidate identity changed before review")
        reviewer = _identifier(reviewer_id, "reviewer_id")
        if reviewer == candidate["created_by"]:
            raise ValueError("promotion reviewer must be independent from candidate author")
        selected_review_id = _identifier(review_id, "review_id")
        if decision not in {"approved", "rejected"}:
            raise ValueError("promotion decision must be approved or rejected")
        if (
            not isinstance(reason, str)
            or not reason.strip()
            or len(reason.encode("utf-8")) > MAX_REVIEW_REASON_BYTES
        ):
            raise ValueError("promotion review reason must be bounded nonempty text")
        comparison = self.compare_snapshots(candidate["base_checkpoint_id"], candidate_id)
        if comparison["comparison_sha256"] != expected_comparison_sha256:
            raise WorkspaceExperimentConflict("comparison identity changed before review")
        reviewed_at_ns = max(int(self.clock_ns()), 1)
        review = {
            "schema_version": WORKSPACE_EXPERIMENT_SCHEMA_VERSION,
            "review_id": selected_review_id,
            "candidate_id": candidate_id,
            "candidate_sha256": candidate["snapshot_sha256"],
            "checkpoint_id": candidate["base_checkpoint_id"],
            "comparison_sha256": comparison["comparison_sha256"],
            "reviewer_id": reviewer,
            "decision": decision,
            "reason": reason,
            "reviewed_at_ns": reviewed_at_ns,
            "promotion_performed": False,
        }
        review_bytes = _canonical_bytes(review)
        review_sha256 = _sha256(review_bytes)
        connection = self._connect()
        created = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM workspace_experiment_reviews WHERE review_id=? OR candidate_id=?",
                (selected_review_id, candidate_id),
            ).fetchone()
            if existing is not None:
                observed = bytes(existing["review_json"])
                if _sha256(observed) != existing["review_sha256"]:
                    raise WorkspaceExperimentIntegrityError("promotion review hash mismatch")
                observed_value = json.loads(observed)
                comparable = dict(observed_value)
                comparable.pop("reviewed_at_ns", None)
                proposed = dict(review)
                proposed.pop("reviewed_at_ns", None)
                if comparable != proposed:
                    raise WorkspaceExperimentConflict(
                        "review or candidate already has another immutable decision"
                    )
                review = observed_value
            else:
                revision = int(
                    connection.execute(
                        "SELECT revision FROM workspace_experiment_meta WHERE singleton=1"
                    ).fetchone()[0]
                ) + 1
                connection.execute(
                    "UPDATE workspace_experiment_meta SET revision=? WHERE singleton=1",
                    (revision,),
                )
                connection.execute(
                    "INSERT INTO workspace_experiment_reviews("
                    "review_id,candidate_id,reviewer_id,decision,reviewed_at_ns,"
                    "review_json,review_sha256,revision) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        selected_review_id,
                        candidate_id,
                        reviewer,
                        decision,
                        reviewed_at_ns,
                        review_bytes,
                        review_sha256,
                        revision,
                    ),
                )
                created = True
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        result = dict(review)
        result["review_sha256"] = _sha256(_canonical_bytes(review))
        result["created"] = created
        self._emit(
            "workspace.experiment.promotion_review",
            "Recorded an independent immutable workspace promotion review.",
            reviewer,
            {"candidate_id": candidate_id, "decision": decision, "created": created},
        )
        return result

    def get_review(self, review_id: str) -> dict[str, Any]:
        selected = _identifier(review_id, "review_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM workspace_experiment_reviews WHERE review_id=?",
                (selected,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError("workspace promotion review was not found")
        raw = bytes(row["review_json"])
        if _sha256(raw) != row["review_sha256"]:
            raise WorkspaceExperimentIntegrityError("promotion review hash mismatch")
        value = json.loads(raw)
        value["review_sha256"] = row["review_sha256"]
        return value

    def list_snapshots(self, *, after_snapshot_id: str | None = None, limit: int = 50) -> dict[str, Any]:
        if after_snapshot_id is not None:
            after_snapshot_id = _identifier(after_snapshot_id, "after_snapshot_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_WORKSPACE_PAGE:
            raise ValueError("limit is outside the workspace page bound")
        connection = self._connect()
        try:
            revision = int(connection.execute(
                "SELECT revision FROM workspace_experiment_meta WHERE singleton=1"
            ).fetchone()[0])
            rows = connection.execute(
                "SELECT * FROM workspace_experiment_snapshots WHERE snapshot_id>? "
                "ORDER BY snapshot_id COLLATE BINARY LIMIT ?",
                (after_snapshot_id or "", limit + 1),
            ).fetchall()
        finally:
            connection.close()
        selected = rows[:limit]
        has_more = len(rows) > limit
        return {
            "schema_version": WORKSPACE_EXPERIMENT_SCHEMA_VERSION,
            "revision": revision,
            "snapshots": [self._decode_snapshot(row) for row in selected],
            "has_more": has_more,
            "next_snapshot_id": selected[-1]["snapshot_id"] if has_more and selected else None,
        }

    def integrity_check(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise WorkspaceExperimentIntegrityError("SQLite integrity check failed")
            snapshots = connection.execute(
                "SELECT * FROM workspace_experiment_snapshots ORDER BY snapshot_id"
            ).fetchall()
            reviews = connection.execute(
                "SELECT * FROM workspace_experiment_reviews ORDER BY review_id"
            ).fetchall()
            for row in snapshots:
                self._decode_snapshot(row)
            for row in reviews:
                raw = bytes(row["review_json"])
                if _sha256(raw) != row["review_sha256"]:
                    raise WorkspaceExperimentIntegrityError("promotion review hash mismatch")
                value = json.loads(raw)
                if value.get("review_id") != row["review_id"] or value.get("candidate_id") != row["candidate_id"]:
                    raise WorkspaceExperimentIntegrityError("promotion review columns disagree")
            return {
                "schema_version": WORKSPACE_EXPERIMENT_SCHEMA_VERSION,
                "status": "ok",
                "snapshot_count": len(snapshots),
                "review_count": len(reviews),
            }
        finally:
            connection.close()

    def _emit(
        self,
        event_type: str,
        message: str,
        actor_id: str,
        details: Mapping[str, Any],
    ) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level="INFO",
                event_type=event_type,
                component="workspace-experiments",
                message=message,
                correlation={"actor_id": actor_id},
                details=dict(details),
                outcome="completed",
                durable=True,
            )
        except OperationDebugLogError:
            return


def open_workspace_experiment_authority(
    database_path: str | Path,
    *,
    workspace_root: str | Path,
    artifact_store: ProductArtifactStore,
    operation_log: OperationDebugLog | None = None,
    **kwargs: Any,
) -> WorkspaceExperimentAuthority | None:
    """The serve start's workspace experiment authority, or None when its store cannot be opened.

    None is what the application services read as "workspace experiments are
    unavailable" (and reviewed Git publication, which needs them, is not
    composed); the reason goes to the failure log, the saved store is left
    untouched, and the rest of AR starts.
    """
    try:
        return WorkspaceExperimentAuthority(
            database_path,
            workspace_root=workspace_root,
            artifact_store=artifact_store,
            operation_log=operation_log,
            **kwargs,
        )
    except Exception as exc:
        note_failure(
            "workspaces.store_unavailable",
            "The saved workspace experiment store could not be opened at start; workspace "
            "experiments are unavailable until the store is repaired or removed.",
            component="workspace-experiments",
            error=exc,
            code="workspaces.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


__all__ = [
    "MAX_WORKSPACE_FILE_BYTES",
    "MAX_WORKSPACE_PAGE",
    "MAX_WORKSPACE_SELECTED_PATHS",
    "MAX_WORKSPACE_SNAPSHOT_BYTES",
    "MAX_WORKSPACE_SNAPSHOT_FILES",
    "WORKSPACE_EXPERIMENT_SCHEMA_VERSION",
    "WorkspaceExperimentAuthority",
    "WorkspaceExperimentConflict",
    "WorkspaceExperimentError",
    "WorkspaceExperimentIntegrityError",
    "open_workspace_experiment_authority",
]
