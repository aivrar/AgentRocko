"""Durable production composition for exact reviewed Git publication plans."""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from .log_failure_note import note_failure
from .mediated_backend_tools import MediatedBackendToolCatalog
from .mediated_git_publication import (
    MAX_REVIEWED_GIT_PUBLICATION_FILES,
    MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
    MediatedGitPublicationRunner,
    ReviewedGitPublication,
    ReviewedGitPublicationCatalog,
)
from .operation_debug_log import OperationDebugLog, OperationDebugLogError
from .resource_contracts import ResourceVector
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner
from .workspace_experiments import WorkspaceExperimentAuthority


GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION = 1
GIT_PUBLICATION_AUTHORITY_STORE_SCHEMA_VERSION = 1
MAX_GIT_PUBLICATION_RECORD_BYTES = 256 * 1024
MAX_GIT_PUBLICATION_PAGE = 32
_GIT_OBJECT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class GitPublicationAuthorityError(RuntimeError):
    """Base error for the reviewed publication-plan authority."""


class GitPublicationAuthorityConflict(GitPublicationAuthorityError):
    """Raised when a durable publication identity conflicts."""


class GitPublicationAuthorityIntegrityError(GitPublicationAuthorityError):
    """Raised when stored publication-plan state fails verification."""


def _canonical_bytes(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("Git publication value must be finite JSON") from exc
    if len(encoded) > MAX_GIT_PUBLICATION_RECORD_BYTES:
        raise ValueError("Git publication value exceeds its byte bound")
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


def _bounded_text(value: Any, field: str, *, maximum: int, allow_empty: bool = False) -> str:
    if (
        not isinstance(value, str)
        or (not allow_empty and not value.strip())
        or "\x00" in value
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError(f"{field} is invalid or exceeds its byte bound")
    return value


_GIT_PUBLICATION_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "git_publication_meta": ("singleton", "schema_version", "revision"),
    "git_publication_drafts": (
        "draft_id",
        "candidate_id",
        "created_by",
        "created_at_ns",
        "draft_json",
        "draft_sha256",
        "revision",
    ),
    "git_publication_plans": (
        "publication_id",
        "draft_id",
        "reviewed_by",
        "reviewed_at_ns",
        "plan_json",
        "plan_sha256",
        "revision",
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


def _preflight_git_publication_database(connection: sqlite3.Connection) -> None:
    """Read-only integrity and schema checks for an existing Git publication store."""
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        objects = connection.execute("SELECT type,name,sql FROM sqlite_master").fetchall()
        integrity = [
            tuple(row) for row in connection.execute("PRAGMA integrity_check(1)").fetchall()
        ]
        if integrity != [("ok",)]:
            raise GitPublicationAuthorityIntegrityError(
                "Git publication store failed its integrity check"
            )
        if not objects:
            return
        for table, expected in _GIT_PUBLICATION_TABLE_COLUMNS.items():
            matches = [row for row in objects if row[1] == table]
            if (
                len(matches) != 1
                or matches[0][0] != "table"
                or not isinstance(matches[0][2], str)
                or not matches[0][2].lstrip().upper().startswith("CREATE TABLE")
            ):
                raise GitPublicationAuthorityIntegrityError(
                    "Git publication store schema is incompatible"
                )
            # table_xinfo, unlike table_info, also lists generated and hidden
            # columns, so the complete ordered column list is compared.
            columns = connection.execute(f"PRAGMA table_xinfo({table})").fetchall()
            if tuple(row[1] for row in columns) != expected or any(
                row[6] != 0 for row in columns
            ):
                raise GitPublicationAuthorityIntegrityError(
                    "Git publication store schema is incompatible"
                )
        row = connection.execute(
            "SELECT schema_version FROM git_publication_meta WHERE singleton=1"
        ).fetchone()
        if row is not None and row[0] != GIT_PUBLICATION_AUTHORITY_STORE_SCHEMA_VERSION:
            raise GitPublicationAuthorityIntegrityError(
                "Git publication store schema is unsupported"
            )
    except sqlite3.DatabaseError as error:
        raise GitPublicationAuthorityIntegrityError(
            "Git publication store could not be read"
        ) from error


def _preflight_check_file(target: str | Path, *, uri: bool) -> None:
    try:
        connection = sqlite3.connect(target, uri=uri, isolation_level=None)
    except sqlite3.DatabaseError as error:
        raise GitPublicationAuthorityIntegrityError(
            "Git publication store could not be read"
        ) from error
    try:
        _preflight_git_publication_database(connection)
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


def _resource_vector() -> ResourceVector:
    return ResourceVector(
        cpu_millicores=250,
        ram_bytes=128 * 1024 * 1024,
        process_slots=1,
        io_read_bytes_per_second=16 * 1024 * 1024,
        io_write_bytes_per_second=16 * 1024 * 1024,
        network_receive_bytes_per_second=4 * 1024 * 1024,
        network_send_bytes_per_second=4 * 1024 * 1024,
        vram_bytes_by_device={},
        provider_slots_by_provider={},
    )


class ReviewedGitPublicationAuthority:
    """Prepare then independently review plans consumed by the mediated runner."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        repository_root: str | Path,
        workspace_experiments: WorkspaceExperimentAuthority,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        root = Path(os.path.abspath(os.fspath(repository_root)))
        if root.is_symlink() or not root.is_dir():
            raise ValueError("publication repository_root must be a real directory")
        self.repository_root = root.resolve(strict=True)
        git_root = self.repository_root / ".git"
        if git_root.is_symlink() or not git_root.is_dir():
            raise ValueError("publication repository must contain a real .git directory")
        self.git_root = git_root
        if not isinstance(workspace_experiments, WorkspaceExperimentAuthority):
            raise TypeError("workspace_experiments must be WorkspaceExperimentAuthority")
        if workspace_experiments.workspace_root != self.repository_root:
            raise ValueError("publication and workspace experiment roots must match")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.workspace_experiments = workspace_experiments
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self._catalog_lock = threading.Lock()
        self._cached_catalog: tuple[int, MediatedBackendToolCatalog | None] | None = None
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        if self.database_path.parent.is_symlink() or not self.database_path.parent.is_dir():
            raise ValueError("publication state root must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ValueError("publication database must be a regular file")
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

        These reads take no lock, so a publication writer may commit while
        they run: a journal can vanish before it is copied, or pages change
        under the check.  A snapshot is therefore judged only when the store
        files were unchanged across the whole attempt; otherwise the check is
        repeated briefly, as a writer's own busy timeout would wait.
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
        raise GitPublicationAuthorityError(
            "Git publication store kept changing while it was checked at start"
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
        failure: GitPublicationAuthorityIntegrityError | None = None
        try:
            if not sidecars:
                _preflight_check_file(
                    self.database_path.as_uri() + "?mode=ro&immutable=1", uri=True
                )
            else:
                with tempfile.TemporaryDirectory(
                    prefix=".git-publications-preflight-", dir=self.database_path.parent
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
        except GitPublicationAuthorityIntegrityError as error:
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
                "CREATE TABLE IF NOT EXISTS git_publication_meta("
                "singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
                "schema_version INTEGER NOT NULL,revision INTEGER NOT NULL) STRICT"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS git_publication_drafts("
                "draft_id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL,"
                "created_by TEXT NOT NULL,created_at_ns INTEGER NOT NULL,"
                "draft_json BLOB NOT NULL,draft_sha256 TEXT NOT NULL,"
                "revision INTEGER NOT NULL) STRICT"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS git_publication_plans("
                "publication_id TEXT PRIMARY KEY,draft_id TEXT NOT NULL UNIQUE,"
                "reviewed_by TEXT NOT NULL,reviewed_at_ns INTEGER NOT NULL,"
                "plan_json BLOB NOT NULL,plan_sha256 TEXT NOT NULL,"
                "revision INTEGER NOT NULL,"
                "FOREIGN KEY(draft_id) REFERENCES git_publication_drafts(draft_id)) STRICT"
            )
            row = connection.execute(
                "SELECT schema_version FROM git_publication_meta WHERE singleton=1"
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO git_publication_meta(singleton,schema_version,revision) VALUES(1,?,0)",
                    (GIT_PUBLICATION_AUTHORITY_STORE_SCHEMA_VERSION,),
                )
            elif int(row["schema_version"]) != GIT_PUBLICATION_AUTHORITY_STORE_SCHEMA_VERSION:
                raise GitPublicationAuthorityIntegrityError(
                    "Git publication store schema is unsupported"
                )
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _revision(self, connection: sqlite3.Connection) -> int:
        return int(connection.execute(
            "SELECT revision FROM git_publication_meta WHERE singleton=1"
        ).fetchone()[0])

    def _next_revision(self, connection: sqlite3.Connection) -> int:
        revision = self._revision(connection) + 1
        connection.execute(
            "UPDATE git_publication_meta SET revision=? WHERE singleton=1", (revision,)
        )
        return revision

    def _head(self) -> tuple[str, str]:
        head_path = self.git_root / "HEAD"
        if head_path.is_symlink() or not head_path.is_file() or head_path.stat().st_size > 4096:
            raise GitPublicationAuthorityIntegrityError("Git HEAD is unavailable")
        text = head_path.read_text(encoding="ascii").strip()
        if not text.startswith("ref: refs/heads/"):
            raise GitPublicationAuthorityError(
                "reviewed publication requires a checked-out local branch"
            )
        ref = text.removeprefix("ref: ")
        branch = ref.removeprefix("refs/heads/")
        value = None
        loose = self.git_root / Path(*ref.split("/"))
        if loose.is_file() and not loose.is_symlink():
            value = loose.read_text(encoding="ascii").strip().casefold()
        else:
            packed = self.git_root / "packed-refs"
            if packed.is_file() and not packed.is_symlink():
                if packed.stat().st_size > 16 * 1024 * 1024:
                    raise GitPublicationAuthorityIntegrityError("packed Git refs exceed bound")
                for line in packed.read_text(encoding="ascii").splitlines():
                    if line.startswith(("#", "^")):
                        continue
                    fields = line.split(" ", 1)
                    if len(fields) == 2 and fields[1] == ref:
                        value = fields[0].casefold()
                        break
        if value is None or _GIT_OBJECT.fullmatch(value) is None:
            raise GitPublicationAuthorityIntegrityError("current Git HEAD ref is invalid")
        return branch, value

    def _remote_url(self, remote: str) -> str:
        remote = _identifier(remote, "remote", maximum=128)
        config_path = self.git_root / "config"
        if config_path.is_symlink() or not config_path.is_file() or config_path.stat().st_size > 1024 * 1024:
            raise GitPublicationAuthorityIntegrityError("Git config is unavailable")
        # git repeats keys (fetch, pushurl) and allows a key without "=".
        parser = configparser.RawConfigParser(
            interpolation=None, strict=False, allow_no_value=True
        )
        try:
            parser.read_string(config_path.read_text(encoding="utf-8"))
            value = parser.get(f'remote "{remote}"', "url")
        except (configparser.Error, KeyError, UnicodeError) as exc:
            raise GitPublicationAuthorityError("reviewed Git remote is not configured") from exc
        if value is None:
            raise GitPublicationAuthorityError("reviewed Git remote is not configured")
        # ReviewedGitPublication performs the canonical URL and credential checks.
        return _bounded_text(value, "remote_url", maximum=4096)

    def prepare(
        self,
        *,
        candidate_id: str,
        candidate_review_id: str,
        remote: str,
        commit_subject: str,
        commit_body: str,
        created_by: str,
    ) -> dict[str, Any]:
        actor = _identifier(created_by, "created_by")
        candidate = self.workspace_experiments.get_snapshot(candidate_id)
        if candidate["snapshot_kind"] != "promotion_candidate":
            raise ValueError("publication requires an immutable promotion candidate")
        candidate_review = self.workspace_experiments.get_review(candidate_review_id)
        if (
            candidate_review["candidate_id"] != candidate["snapshot_id"]
            or candidate_review["decision"] != "approved"
        ):
            raise ValueError("publication candidate lacks its exact approved review")
        comparison = self.workspace_experiments.compare_snapshots(
            candidate["base_checkpoint_id"], candidate["snapshot_id"]
        )
        if comparison["deleted"]:
            raise ValueError("reviewed Git publication does not support deleted paths")
        files = tuple(sorted(set(
            comparison["added"] + comparison["modified"] + comparison["mode_changed"]
        )))
        if not files or len(files) > MAX_REVIEWED_GIT_PUBLICATION_FILES:
            raise ValueError("publication changed-file set is empty or exceeds its bound")
        by_path = {item["path"]: item for item in candidate["files"]}
        file_sha256 = {path: by_path[path]["sha256"] for path in files}
        branch, base_head = self._head()
        remote_name = _identifier(remote, "remote", maximum=128)
        remote_url = self._remote_url(remote_name)
        subject = _bounded_text(commit_subject, "commit_subject", maximum=256)
        if "\n" in subject or "\r" in subject:
            raise ValueError("commit_subject must be one line")
        body = _bounded_text(commit_body, "commit_body", maximum=4096, allow_empty=True)
        basis = {
            "schema_version": GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION,
            "candidate_id": candidate["snapshot_id"],
            "candidate_sha256": candidate["snapshot_sha256"],
            "candidate_review_id": candidate_review["review_id"],
            "candidate_review_sha256": candidate_review["review_sha256"],
            "comparison_sha256": comparison["comparison_sha256"],
            "repository_root": str(self.repository_root),
            "base_head": base_head,
            "branch": branch,
            "remote": remote_name,
            "remote_url": remote_url,
            "files": list(files),
            "file_sha256": file_sha256,
            "commit_subject": subject,
            "commit_body": body,
            "required_resources": _resource_vector().as_dict(),
            "timeout_seconds": 300.0,
            "created_by": actor,
        }
        draft_sha256 = _sha256(_canonical_bytes(basis))
        draft_id = f"git-publication-draft:{draft_sha256}"
        created_at_ns = max(int(self.clock_ns()), 1)
        draft = {
            **basis,
            "draft_id": draft_id,
            "draft_sha256": draft_sha256,
            "created_at_ns": created_at_ns,
            "publication_performed": False,
        }
        result = self._safe_draft(draft)
        raw = _canonical_bytes(draft)
        connection = self._connect()
        created = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM git_publication_drafts WHERE draft_id=?", (draft_id,)
            ).fetchone()
            if existing is not None:
                result = self._safe_draft(self._decode(existing, "draft"))
            else:
                revision = self._next_revision(connection)
                connection.execute(
                    "INSERT INTO git_publication_drafts("
                    "draft_id,candidate_id,created_by,created_at_ns,draft_json,draft_sha256,revision) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (draft_id, candidate_id, actor, created_at_ns, raw, _sha256(raw), revision),
                )
                created = True
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        result["created"] = created
        self._emit("publication.plan.prepared", actor, {"draft_id": draft_id, "created": created})
        return result

    @staticmethod
    def _decode(row: sqlite3.Row, kind: str) -> dict[str, Any]:
        column = f"{kind}_json"
        digest_column = f"{kind}_sha256"
        raw = bytes(row[column])
        if _sha256(raw) != row[digest_column]:
            raise GitPublicationAuthorityIntegrityError(f"Git publication {kind} hash mismatch")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise GitPublicationAuthorityIntegrityError(f"Git publication {kind} is invalid")
        return value

    @staticmethod
    def _safe_draft(value: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(value)
        result["remote_url"] = ReviewedGitPublication(
            MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
            "projection",
            "1.0.0",
            result["repository_root"],
            result["base_head"],
            result["branch"],
            result["remote"],
            result["remote_url"],
            tuple(result["files"]),
            result["file_sha256"],
            result["commit_subject"],
            result["commit_body"],
            ResourceVector.from_dict(result["required_resources"]),
            result["timeout_seconds"],
        ).as_dict()["remote_url"]
        return result

    def get_draft(self, draft_id: str, *, safe: bool = True) -> dict[str, Any]:
        selected = _identifier(draft_id, "draft_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM git_publication_drafts WHERE draft_id=?", (selected,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError("Git publication draft was not found")
        value = self._decode(row, "draft")
        return self._safe_draft(value) if safe else value

    def review(
        self,
        draft_id: str,
        *,
        publication_id: str,
        expected_draft_sha256: str,
        reviewed_by: str,
    ) -> dict[str, Any]:
        draft = self.get_draft(draft_id, safe=False)
        if draft["draft_sha256"] != expected_draft_sha256:
            raise GitPublicationAuthorityConflict("publication draft identity changed before review")
        reviewer = _identifier(reviewed_by, "reviewed_by")
        if reviewer == draft["created_by"]:
            raise ValueError("Git publication reviewer must be independent from draft author")
        selected_id = _identifier(publication_id, "publication_id")
        plan = ReviewedGitPublication(
            MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
            selected_id,
            "1.0.0",
            draft["repository_root"],
            draft["base_head"],
            draft["branch"],
            draft["remote"],
            draft["remote_url"],
            tuple(draft["files"]),
            draft["file_sha256"],
            draft["commit_subject"],
            draft["commit_body"],
            ResourceVector.from_dict(draft["required_resources"]),
            draft["timeout_seconds"],
        )
        reviewed_at_ns = max(int(self.clock_ns()), 1)
        record = {
            "schema_version": GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION,
            "publication_id": selected_id,
            "publication_sha256": plan.sha256,
            "draft_id": draft["draft_id"],
            "draft_sha256": draft["draft_sha256"],
            "reviewed_by": reviewer,
            "reviewed_at_ns": reviewed_at_ns,
            "plan": {
                "schema_version": plan.schema_version,
                "publication_id": plan.publication_id,
                "version": plan.version,
                "repository_root": plan.repository_root,
                "base_head": plan.base_head,
                "branch": plan.branch,
                "remote": plan.remote,
                "remote_url": draft["remote_url"],
                "files": list(plan.files),
                "file_sha256": dict(plan.file_sha256),
                "commit_subject": plan.commit_subject,
                "commit_body": plan.commit_body,
                "required_resources": plan.required_resources.as_dict(),
                "timeout_seconds": plan.timeout_seconds,
            },
            "publication_performed": False,
        }
        raw = _canonical_bytes(record)
        connection = self._connect()
        created = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM git_publication_plans WHERE publication_id=? OR draft_id=?",
                (selected_id, draft_id),
            ).fetchone()
            if existing is not None:
                observed = self._decode(existing, "plan")
                comparable = dict(observed)
                comparable.pop("reviewed_at_ns", None)
                proposed = dict(record)
                proposed.pop("reviewed_at_ns", None)
                if comparable != proposed:
                    raise GitPublicationAuthorityConflict(
                        "publication ID or draft already has another reviewed plan"
                    )
                record = observed
            else:
                count = connection.execute(
                    "SELECT COUNT(*) FROM git_publication_plans"
                ).fetchone()[0]
                if count >= MAX_GIT_PUBLICATION_PAGE:
                    raise GitPublicationAuthorityConflict(
                        "reviewed publication catalog reached its capacity limit"
                    )
                revision = self._next_revision(connection)
                connection.execute(
                    "INSERT INTO git_publication_plans("
                    "publication_id,draft_id,reviewed_by,reviewed_at_ns,plan_json,plan_sha256,revision) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (selected_id, draft_id, reviewer, reviewed_at_ns, raw, _sha256(raw), revision),
                )
                created = True
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        with self._catalog_lock:
            self._cached_catalog = None
        result = self._safe_plan_record(record)
        result["created"] = created
        self._emit(
            "publication.plan.reviewed",
            reviewer,
            {"publication_id": selected_id, "created": created},
        )
        return result

    @staticmethod
    def _plan_from_record(record: Mapping[str, Any]) -> ReviewedGitPublication:
        value = record["plan"]
        plan = ReviewedGitPublication(
            value["schema_version"],
            value["publication_id"],
            value["version"],
            value["repository_root"],
            value["base_head"],
            value["branch"],
            value["remote"],
            value["remote_url"],
            tuple(value["files"]),
            value["file_sha256"],
            value["commit_subject"],
            value["commit_body"],
            ResourceVector.from_dict(value["required_resources"]),
            value["timeout_seconds"],
        )
        if plan.sha256 != record["publication_sha256"]:
            raise GitPublicationAuthorityIntegrityError("reviewed publication plan hash mismatch")
        return plan

    @classmethod
    def _safe_plan_record(cls, record: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(record)
        result["plan"] = cls._plan_from_record(record).as_dict()
        return result

    def get_plan(self, publication_id: str, *, safe: bool = True) -> dict[str, Any]:
        selected = _identifier(publication_id, "publication_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM git_publication_plans WHERE publication_id=?", (selected,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError("reviewed Git publication plan was not found")
        value = self._decode(row, "plan")
        self._plan_from_record(value)
        return self._safe_plan_record(value) if safe else value

    def catalog(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            revision = self._revision(connection)
            rows = connection.execute(
                "SELECT * FROM git_publication_plans ORDER BY publication_id LIMIT ?",
                (MAX_GIT_PUBLICATION_PAGE + 1,),
            ).fetchall()
        finally:
            connection.close()
        if len(rows) > MAX_GIT_PUBLICATION_PAGE:
            raise GitPublicationAuthorityIntegrityError("reviewed publication catalog exceeds bound")
        records = [self._decode(row, "plan") for row in rows]
        plans = [self._plan_from_record(record) for record in records]
        return {
            "schema_version": GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION,
            "revision": revision,
            "plan_count": len(plans),
            "plans": [plan.as_dict() for plan in plans],
            "model_supplied_git_arguments": False,
            "generic_shell_available": False,
        }

    def backend_catalog(
        self,
        native_runner: ResourceGovernedNativeProcessRunner,
        git_executable: str | Path,
    ) -> MediatedBackendToolCatalog | None:
        if not isinstance(native_runner, ResourceGovernedNativeProcessRunner):
            raise TypeError("native_runner must be ResourceGovernedNativeProcessRunner")
        connection = self._connect()
        try:
            revision = self._revision(connection)
            rows = connection.execute(
                "SELECT * FROM git_publication_plans ORDER BY publication_id LIMIT ?",
                (MAX_GIT_PUBLICATION_PAGE + 1,),
            ).fetchall()
        finally:
            connection.close()
        if len(rows) > MAX_GIT_PUBLICATION_PAGE:
            raise GitPublicationAuthorityIntegrityError("reviewed publication catalog exceeds bound")
        with self._catalog_lock:
            if self._cached_catalog is not None and self._cached_catalog[0] == revision:
                return self._cached_catalog[1]
            if not rows:
                catalog = None
            else:
                records = [self._decode(row, "plan") for row in rows]
                plans = [self._plan_from_record(record) for record in records]
                runner = MediatedGitPublicationRunner(
                    native_runner,
                    ReviewedGitPublicationCatalog(plans),
                    git_executable,
                    operation_log=self.operation_log,
                )
                catalog = MediatedBackendToolCatalog(
                    runner.backend_bindings(), operation_log=self.operation_log
                )
            self._cached_catalog = (revision, catalog)
            return catalog

    def integrity_check(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise GitPublicationAuthorityIntegrityError("SQLite integrity check failed")
            drafts = connection.execute("SELECT * FROM git_publication_drafts").fetchall()
            plans = connection.execute("SELECT * FROM git_publication_plans").fetchall()
            for row in drafts:
                self._decode(row, "draft")
            for row in plans:
                self._plan_from_record(self._decode(row, "plan"))
            return {
                "schema_version": GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION,
                "status": "ok",
                "draft_count": len(drafts),
                "plan_count": len(plans),
            }
        finally:
            connection.close()

    def _emit(self, event_type: str, actor_id: str, details: Mapping[str, Any]) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level="INFO",
                event_type=event_type,
                component="git-publication-authority",
                message="Changed an exact reviewed Git publication plan.",
                correlation={"actor_id": actor_id},
                details=dict(details),
                outcome="completed",
                durable=True,
            )
        except OperationDebugLogError:
            return


def open_git_publication_authority(
    database_path: str | Path,
    *,
    repository_root: str | Path,
    workspace_experiments: WorkspaceExperimentAuthority,
    operation_log: OperationDebugLog | None = None,
    **kwargs: Any,
) -> ReviewedGitPublicationAuthority | None:
    """The serve start's Git publication authority, or None when its store cannot be opened.

    None is what the application services already read as "reviewed Git
    publication is unavailable" (the same path as a source root without
    .git); the reason goes to the failure log, the saved store is left
    untouched, and the rest of AR starts.
    """
    try:
        return ReviewedGitPublicationAuthority(
            database_path,
            repository_root=repository_root,
            workspace_experiments=workspace_experiments,
            operation_log=operation_log,
            **kwargs,
        )
    except Exception as exc:
        note_failure(
            "git_publication.store_unavailable",
            "The saved Git publication store could not be opened at start; reviewed Git "
            "publication is unavailable until the store is repaired or removed.",
            component="git-publication-authority",
            error=exc,
            code="git_publication.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


__all__ = [
    "GIT_PUBLICATION_AUTHORITY_SCHEMA_VERSION",
    "GitPublicationAuthorityConflict",
    "GitPublicationAuthorityError",
    "GitPublicationAuthorityIntegrityError",
    "ReviewedGitPublicationAuthority",
    "open_git_publication_authority",
]
