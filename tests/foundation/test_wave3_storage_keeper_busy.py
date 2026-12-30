"""Wave 3 Track 1 regression tests: SQLite lock contention in storage_cleanup and storage_keeper.

Pure stdlib unittest suite (no pytest dependency). Imports the edited wave3_core_snapshot modules
directly and stubs only non-snapshot sibling modules that are absent in the isolated sandbox.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from dataclasses import dataclass
from pathlib import Path

SNAPSHOT_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_SRC = SNAPSHOT_ROOT / "src"
if str(SNAPSHOT_SRC) not in sys.path:
    sys.path.insert(0, str(SNAPSHOT_SRC))


def _install_missing_sandbox_stubs() -> None:
    """Install minimal, SQLite-backed sibling module stubs ONLY when absent from sys.path."""

    def missing(module_name: str) -> bool:
        if module_name in sys.modules:
            return False
        try:
            return importlib.util.find_spec(module_name) is None
        except (ModuleNotFoundError, ValueError):
            return True

    if missing("agent_rocko.harness_retention_preview"):
        mod = types.ModuleType("agent_rocko.harness_retention_preview")
        mod.DATABASE = re.compile(r"\.(sqlite3?|db)(-wal|-shm|-journal)?$", re.IGNORECASE)
        mod.LEFTOVERS = (("fence-probe-*", "fence probe leftover"),)
        mod.MOUNTINFO = Path("/nonexistent-wave3-mountinfo")

        def _mount_points(mountinfo):
            path = Path(mountinfo)
            if not path.is_file():
                return set()
            mounts = set()
            try:
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    fields = line.split()
                    if len(fields) >= 5:
                        mounts.add(os.path.realpath(fields[4]))
            except OSError:
                return set()
            return mounts

        mod._mount_points = _mount_points
        sys.modules["agent_rocko.harness_retention_preview"] = mod

    if missing("agent_rocko.application_services"):
        mod = types.ModuleType("agent_rocko.application_services")

        class ApplicationServiceError(Exception):
            def __init__(self, code: str, message: str, *, status: int = 400) -> None:
                super().__init__(message)
                self.code = code
                self.message = message
                self.status = status

        @dataclass(frozen=True)
        class ApplicationCapabilityStatus:
            capability_id: str
            availability: str
            readiness: str
            qualification: str
            enabled: bool
            reason: str | None = None

        @dataclass(frozen=True)
        class ApplicationServiceBinding:
            capability_id: str
            handler: object
            status: object
            actions: frozenset[str] = frozenset()

        mod.ApplicationServiceError = ApplicationServiceError
        mod.ApplicationCapabilityStatus = ApplicationCapabilityStatus
        mod.ApplicationServiceBinding = ApplicationServiceBinding
        sys.modules["agent_rocko.application_services"] = mod

    if missing("agent_rocko.disk_shrink"):
        mod = types.ModuleType("agent_rocko.disk_shrink")
        mod.delete_note = lambda *_args, **_kwargs: None
        mod.status = lambda **_kwargs: {"disks": {}}
        mod.request = lambda **_kwargs: {"accepted": False}
        sys.modules["agent_rocko.disk_shrink"] = mod

    if missing("agent_rocko.harness_settings"):
        mod = types.ModuleType("agent_rocko.harness_settings")

        def defaults() -> dict:
            return {
                "storage_keeper": True,
                "keep_media_days": 30,
                "keep_media_gb": None,
                "keep_work_days": 14,
                "keep_update_rollbacks": 2,
                "min_free_gb": 20,
            }

        class HarnessSettingsStore:
            """SQLite-backed settings store for deterministic lock-contention testing."""

            busy_timeout_ms = 20

            def __init__(self, state_root: Path | str) -> None:
                self.root = Path(state_root)
                self.db_path = self.root / "harness-settings.sqlite3"

            def _connect(self) -> sqlite3.Connection:
                conn = sqlite3.connect(self.db_path, timeout=self.busy_timeout_ms / 1000.0)
                conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
                return conn

            def snapshot(self) -> dict:
                if not self.db_path.exists():
                    return {"revision": 0, "settings": defaults()}
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT revision, payload FROM harness_settings WHERE id = 1"
                    ).fetchone()
                finally:
                    conn.close()
                if row is None:
                    return {"revision": 0, "settings": defaults()}
                return {"revision": int(row[0]), "settings": {**defaults(), **json.loads(row[1])}}

            def save(self, settings: dict, *, expected_revision: int = 0, **_kwargs) -> dict:
                self.root.mkdir(parents=True, exist_ok=True)
                conn = self._connect()
                try:
                    conn.execute("PRAGMA journal_mode=DELETE")
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS harness_settings "
                        "(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL)"
                    )
                    new_rev = expected_revision + 1
                    conn.execute(
                        "INSERT OR REPLACE INTO harness_settings (id, revision, payload) VALUES (1, ?, ?)",
                        (new_rev, json.dumps(settings, sort_keys=True)),
                    )
                    conn.commit()
                finally:
                    conn.close()
                return {"revision": new_rev, "settings": dict(settings)}

        mod.defaults = defaults
        mod.HarnessSettingsStore = HarnessSettingsStore
        sys.modules["agent_rocko.harness_settings"] = mod

    if missing("agent_rocko.workspace_copy_retirement"):
        mod = types.ModuleType("agent_rocko.workspace_copy_retirement")
        mod.copy_days_at = lambda _state_root: 14
        sys.modules["agent_rocko.workspace_copy_retirement"] = mod

    if missing("agent_rocko.product_artifacts"):
        mod = types.ModuleType("agent_rocko.product_artifacts")
        mod.GENERATION_KEEP_REASONS = (
            "imported",
            "references_over_bound",
            "no_generation_record",
            "pinned",
            "retained",
            "owner_active",
            "owner_unknown",
            "project",
            "canvas",
            "component",
            "system",
            "unknown_reference",
            "curated",
            "lineage_parent",
        )
        mod.IMPORT_MARK_OWNER = "agent-rocko.imported"
        mod.MAX_RELEASE_REFERENCES = 1024
        mod.IMPORTED_PRODUCERS = frozenset({"agent-rocko.vme.upload"})
        sys.modules["agent_rocko.product_artifacts"] = mod

    if missing("agent_rocko.job_document_store"):
        mod = types.ModuleType("agent_rocko.job_document_store")
        mod.MAX_JOB_DOCUMENT_ENUMERATION_PAGE = 200

        @dataclass(frozen=True)
        class _JobSnapshot:
            document_id: str
            document_schema: str
            document: dict
            updated_at_ns: int
            deleted: bool = False

        @dataclass(frozen=True)
        class _JobRow:
            document_id: str
            snapshot: _JobSnapshot | None
            cursor: str | None = None

        class DurableJobDocumentStore:
            """SQLite-backed job document store reading real rows from path."""

            busy_timeout_ms = 20

            def __init__(self, path: Path | str) -> None:
                self.path = Path(path)

            def _connect(self) -> sqlite3.Connection:
                conn = sqlite3.connect(self.path, timeout=self.busy_timeout_ms / 1000.0)
                conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
                return conn

            def write_document(
                self,
                document_id: str,
                document_schema: str,
                document: dict,
                *,
                updated_at_ns: int,
                deleted: bool = False,
            ) -> None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                conn = self._connect()
                try:
                    conn.execute("PRAGMA journal_mode=DELETE")
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS job_documents ("
                        "document_id TEXT PRIMARY KEY, "
                        "document_schema TEXT NOT NULL, "
                        "payload TEXT NOT NULL, "
                        "updated_at_ns INTEGER NOT NULL, "
                        "deleted INTEGER NOT NULL DEFAULT 0)"
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO job_documents "
                        "(document_id, document_schema, payload, updated_at_ns, deleted) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (document_id, document_schema, json.dumps(document), updated_at_ns, int(deleted)),
                    )
                    conn.commit()
                finally:
                    conn.close()

            def load(self, document_id: str, *, include_deleted: bool = False) -> _JobSnapshot:
                if not self.path.exists():
                    raise KeyError(document_id)
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT document_id, document_schema, payload, updated_at_ns, deleted "
                        "FROM job_documents WHERE document_id = ?",
                        (document_id,),
                    ).fetchone()
                finally:
                    conn.close()
                if row is None or (bool(row[4]) and not include_deleted):
                    raise KeyError(document_id)
                return _JobSnapshot(
                    document_id=row[0],
                    document_schema=row[1],
                    document=json.loads(row[2]),
                    updated_at_ns=int(row[3]),
                    deleted=bool(row[4]),
                )

            def enumerate_current_checked(
                self,
                *,
                after_document_id: str | None = None,
                document_schema: str,
                limit: int = 200,
            ) -> list[_JobRow]:
                conn = self._connect()
                try:
                    if after_document_id is None:
                        rows = conn.execute(
                            "SELECT document_id, document_schema, payload, updated_at_ns, deleted "
                            "FROM job_documents WHERE document_schema = ? AND deleted = 0 "
                            "ORDER BY document_id ASC LIMIT ?",
                            (document_schema, limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT document_id, document_schema, payload, updated_at_ns, deleted "
                            "FROM job_documents WHERE document_schema = ? AND deleted = 0 "
                            "AND document_id > ? ORDER BY document_id ASC LIMIT ?",
                            (document_schema, after_document_id, limit),
                        ).fetchall()
                finally:
                    conn.close()
                result = []
                for doc_id, schema, payload, updated_ns, deleted in rows:
                    snap = _JobSnapshot(
                        document_id=doc_id,
                        document_schema=schema,
                        document=json.loads(payload),
                        updated_at_ns=int(updated_ns),
                        deleted=bool(deleted),
                    )
                    result.append(_JobRow(document_id=doc_id, snapshot=snap, cursor=doc_id))
                return result

        mod.DurableJobDocumentStore = DurableJobDocumentStore
        sys.modules["agent_rocko.job_document_store"] = mod

    if missing("agent_rocko.vme_render_runtime"):
        mod = types.ModuleType("agent_rocko.vme_render_runtime")
        mod.VME_RENDER_OPERATION_SCHEMA = "agent-rocko.vme-render-operation"
        sys.modules["agent_rocko.vme_render_runtime"] = mod

    if missing("agent_rocko.model_call_watch"):
        mod = types.ModuleType("agent_rocko.model_call_watch")
        mod._log = None
        sys.modules["agent_rocko.model_call_watch"] = mod

    if missing("agent_rocko.log_failure_note"):
        mod = types.ModuleType("agent_rocko.log_failure_note")
        mod.note_failure = lambda *_args, **_kwargs: None
        sys.modules["agent_rocko.log_failure_note"] = mod


_install_missing_sandbox_stubs()

from agent_rocko import storage_application_services, storage_cleanup, storage_keeper  # noqa: E402
from agent_rocko.application_services import ApplicationServiceError  # noqa: E402
from agent_rocko.storage_application_services import KEEPER_LAST_RUN, LAST_RUN, StorageService  # noqa: E402
from agent_rocko.storage_keeper import (  # noqa: E402
    CATEGORIES,
    NEVER_AUTOMATIC,
    STEPS,
    STOP_JOIN_SECONDS,
    StorageKeeper,
)

DAY_NS = 86_400 * 1_000_000_000
OLD_NS = 40 * DAY_NS
GIB = 1024 ** 3


@dataclass(frozen=True)
class _ArtifactRef:
    reference_id: str
    artifact_id: str
    owner_kind: str
    owner_id: str
    role: str
    created_at_ns: int
    retain_until_ns: int | None = None


@dataclass(frozen=True)
class _ArtifactRecord:
    artifact_id: str
    sha256: str
    size_bytes: int


class _SqliteArtifactStore:
    """Real on-disk SQLite-backed artifact store (PRAGMA journal_mode=DELETE) implementing the
    exact ProductArtifactStore cleanup contract used by storage_cleanup."""

    def __init__(self, root: Path, *, busy_timeout_ms: int = 20) -> None:
        self.root = Path(root)
        self.temporary_root = self.root / "temporary"
        self.blobs_root = self.root / "blobs"
        self.db_path = self.root / "index.sqlite3"
        self.busy_timeout_ms = busy_timeout_ms
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs_root.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS artifacts ("
                "artifact_id TEXT PRIMARY KEY, "
                "sha256 TEXT NOT NULL, "
                "category TEXT NOT NULL, "
                "size_bytes INTEGER NOT NULL, "
                "created_at_ns INTEGER NOT NULL, "
                "imported INTEGER NOT NULL DEFAULT 0, "
                "curated INTEGER NOT NULL DEFAULT 0, "
                "lineage_parent INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS artifact_references ("
                "reference_id TEXT PRIMARY KEY, "
                "artifact_id TEXT NOT NULL, "
                "owner_kind TEXT NOT NULL, "
                "owner_id TEXT NOT NULL, "
                "role TEXT NOT NULL, "
                "created_at_ns INTEGER NOT NULL, "
                "retain_until_ns INTEGER)"
            )
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=self.busy_timeout_ms / 1000.0)
        conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        return conn

    def put_generated(
        self,
        content: bytes,
        *,
        category: str = "image",
        owner_kind: str = "operation",
        owner_id: str = "op-1",
        age_ns: int = OLD_NS,
        curated: bool = False,
    ) -> _ArtifactRecord:
        now_ns = time.time_ns()
        created_ns = now_ns - age_ns
        digest = hashlib.sha256(content).hexdigest()
        artifact_id = f"art-{digest[:16]}"
        (self.blobs_root / artifact_id).write_bytes(content)
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO artifacts "
                "(artifact_id, sha256, category, size_bytes, created_at_ns, imported, curated, lineage_parent) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, 0)",
                (artifact_id, digest, category, len(content), created_ns, int(curated)),
            )
            conn.execute(
                "INSERT OR REPLACE INTO artifact_references "
                "(reference_id, artifact_id, owner_kind, owner_id, role, created_at_ns, retain_until_ns) "
                "VALUES (?, ?, ?, ?, 'output', ?, NULL)",
                (f"ref:{owner_id}:{artifact_id}", artifact_id, owner_kind, owner_id, created_ns),
            )
            conn.commit()
        finally:
            conn.close()
        return _ArtifactRecord(artifact_id=artifact_id, sha256=digest, size_bytes=len(content))

    def put_upload(self, content: bytes, *, category: str = "image", age_ns: int = OLD_NS) -> _ArtifactRecord:
        created_ns = time.time_ns() - age_ns
        digest = hashlib.sha256(content).hexdigest()
        artifact_id = f"imp-{digest[:16]}"
        (self.blobs_root / artifact_id).write_bytes(content)
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO artifacts "
                "(artifact_id, sha256, category, size_bytes, created_at_ns, imported, curated, lineage_parent) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, 0)",
                (artifact_id, digest, category, len(content), created_ns),
            )
            conn.commit()
        finally:
            conn.close()
        return _ArtifactRecord(artifact_id=artifact_id, sha256=digest, size_bytes=len(content))

    def exists(self, artifact_id: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute("SELECT 1 FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
        finally:
            conn.close()
        return row is not None and (self.blobs_root / artifact_id).exists()

    @contextlib.contextmanager
    def generation_scan(self):
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT artifact_id, category, size_bytes, created_at_ns, imported, curated, lineage_parent "
                "FROM artifacts ORDER BY created_at_ns ASC, artifact_id ASC"
            ).fetchall()
            entries = []
            total_bytes = 0
            for artifact_id, category, size_bytes, created_ns, imported, curated, lineage_parent in rows:
                refs = conn.execute(
                    "SELECT owner_kind, owner_id, retain_until_ns FROM artifact_references "
                    "WHERE artifact_id = ? ORDER BY reference_id ASC",
                    (artifact_id,),
                ).fetchall()
                total_bytes += int(size_bytes)
                entries.append(
                    {
                        "artifact_id": artifact_id,
                        "category": category,
                        "size_bytes": int(size_bytes),
                        "created_at_ns": int(created_ns),
                        "imported": bool(imported),
                        "curated": bool(curated),
                        "lineage_parent": bool(lineage_parent),
                        "references": [(r[0], r[1], r[2]) for r in refs],
                    }
                )
            yield (1, len(entries), total_bytes, iter(entries))
        finally:
            conn.close()

    def references(self, artifact_id: str, *, limit: int = 1024) -> list[_ArtifactRef]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT reference_id, artifact_id, owner_kind, owner_id, role, created_at_ns, retain_until_ns "
                "FROM artifact_references WHERE artifact_id = ? LIMIT ?",
                (artifact_id, limit),
            ).fetchall()
        finally:
            conn.close()
        return [_ArtifactRef(*row) for row in rows]

    def release_finished_generation(self, artifact_id: str, *, owner_states: dict, confirmation: str) -> dict:
        if confirmation != f"release-finished:{artifact_id}":
            raise ValueError("bad confirmation")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT size_bytes, imported, curated, lineage_parent FROM artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return {"deleted": False, "reason": "missing", "reasons": ["missing"]}
            size_bytes, imported, curated, lineage_parent = row
            if imported or curated or lineage_parent:
                conn.rollback()
                return {"deleted": False, "reason": "protected", "reasons": ["protected"]}
            refs = conn.execute(
                "SELECT owner_kind, owner_id FROM artifact_references WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchall()
            if not refs:
                conn.rollback()
                return {"deleted": False, "reason": "no_generation_record", "reasons": ["no_generation_record"]}
            reasons = []
            for kind, owner_id in refs:
                if kind not in ("operation", "job"):
                    reasons.append(kind)
                else:
                    state = owner_states.get((kind, owner_id), "unknown")
                    if state != "ended":
                        reasons.append("owner_active" if state == "active" else "owner_unknown")
            if reasons:
                conn.rollback()
                return {"deleted": False, "reason": reasons[0], "reasons": reasons}
            conn.execute("DELETE FROM artifact_references WHERE artifact_id = ?", (artifact_id,))
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))
            conn.commit()
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise
        finally:
            conn.close()
        with contextlib.suppress(FileNotFoundError):
            (self.blobs_root / artifact_id).unlink()
        return {"deleted": True, "size_bytes": int(size_bytes)}

    def release_imported(self, artifact_id: str, *, confirmation: str) -> dict:
        if confirmation != f"release-imported:{artifact_id}":
            raise ValueError("bad confirmation")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT size_bytes, imported, curated, lineage_parent FROM artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            if row is None or not row[1]:
                conn.rollback()
                return {"deleted": False, "reason": "missing", "reasons": ["missing"]}
            conn.execute("DELETE FROM artifact_references WHERE artifact_id = ?", (artifact_id,))
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))
            conn.commit()
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise
        finally:
            conn.close()
        with contextlib.suppress(FileNotFoundError):
            (self.blobs_root / artifact_id).unlink()
        return {"deleted": True, "size_bytes": int(row[0])}


@contextlib.contextmanager
def _exclusive_sqlite_lock(db_path: Path):
    """Hold a real SQLite EXCLUSIVE file lock on db_path in DELETE journal mode."""
    conn = sqlite3.connect(db_path, timeout=1.0, isolation_level=None)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS _wave3_lock_probe (id INTEGER PRIMARY KEY)")
        conn.execute("BEGIN EXCLUSIVE")
        yield conn
    finally:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        conn.close()


class _Engine:
    """Real storage_cleanup engine with mountinfo pointed at a nonexistent path."""

    def __init__(self, root: Path) -> None:
        self.mountinfo = root.parent / "no-mountinfo"
        self.plans: list[tuple[tuple[str, ...], object]] = []
        self.on_plan = None

    def inventory(self, root, **options):
        return storage_cleanup.inventory(root, mountinfo=self.mountinfo, **options)

    def folder_size(self, root, category, **options):
        return storage_cleanup.folder_size(root, category, mountinfo=self.mountinfo, **options)

    def plan(self, root, categories, limits, **options):
        self.plans.append((tuple(categories), limits))
        if self.on_plan is not None:
            self.on_plan()
        return storage_cleanup.plan(root, categories, limits, mountinfo=self.mountinfo, **options)

    def apply(self, root, value, review, **options):
        return storage_cleanup.apply(root, value, review, mountinfo=self.mountinfo, **options)

    read_keep_settings = staticmethod(storage_cleanup.read_keep_settings)
    freed_since_shrink = staticmethod(storage_cleanup.freed_since_shrink)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> bool:
        self.slept.append(seconds)
        self.now += seconds
        return False


class _Log:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def emit(self, **row) -> None:
        self.rows.append(row)

    def events(self, event_type: str) -> list[dict]:
        return [row for row in self.rows if row.get("event_type") == event_type]


class WorkflowStatusBusyError(RuntimeError):
    """Representative wrapped orchestrator status busy error."""


class Wave3StorageKeeperBusyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wave3-storage-busy-")
        self.tmp_path = Path(self._tmp.name)
        self.state_root = self.tmp_path / "state"
        self.state_root.mkdir()
        self.mountinfo = self.tmp_path / "no-mountinfo"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_keeper(self, *, store=None, owner_state=None, working=None, free=1000 * GIB):
        if store is None:
            store = _SqliteArtifactStore(self.state_root / "artifacts")
        if owner_state is None:
            owner_state = lambda _kind, _owner: "ended"
        engine = _Engine(self.state_root)
        service = StorageService(self.state_root, store, owner_state, engine=engine)
        clock = _Clock()
        log = _Log()
        disk = {"free": free}
        keeper = StorageKeeper(
            service,
            working=working,
            clock=clock,
            sleep=clock.sleep,
            free_bytes=lambda: disk["free"],
            log=log,
        )
        return store, engine, service, keeper, clock, log, disk

    def test_01_imports_come_from_wave3_core_snapshot_and_preserve_keeper_contracts(self) -> None:
        for mod in (storage_keeper, storage_cleanup, storage_application_services):
            mod_path = Path(mod.__file__).resolve()
            self.assertTrue(
                mod_path.is_relative_to(SNAPSHOT_ROOT) or "site-packages" in str(mod_path),
                f"{mod.__name__} loaded from {mod_path}, outside {SNAPSHOT_ROOT}",
            )

        for category in storage_cleanup.CLEANABLE:
            self.assertNotEqual(category in CATEGORIES, category in NEVER_AUTOMATIC, category)
        self.assertEqual(set(CATEGORIES) | set(NEVER_AUTOMATIC), set(storage_cleanup.CLEANABLE))
        self.assertIn(storage_cleanup.IMPORTED, NEVER_AUTOMATIC)
        self.assertIn(storage_cleanup.JOB_COPIES, NEVER_AUTOMATIC)
        self.assertIn(storage_cleanup.RENDER_TEMPORARIES, NEVER_AUTOMATIC)
        self.assertEqual(set(NEVER_AUTOMATIC), set(storage_cleanup.CHOSEN_ONLY))
        self.assertEqual(STEPS[0], tuple(c for c in CATEGORIES if c in storage_cleanup.MEDIA))
        self.assertEqual(STOP_JOIN_SECONDS, 6.0)

    def test_02_is_sqlite_busy_classifies_busy_locked_and_wrapped_vs_non_busy_errors(self) -> None:
        probe_db = self.tmp_path / "probe.sqlite3"
        with _exclusive_sqlite_lock(probe_db):
            reader = sqlite3.connect(probe_db, timeout=0.01)
            try:
                reader.execute("PRAGMA busy_timeout=10")
                with self.assertRaises(sqlite3.OperationalError) as ctx:
                    reader.execute("SELECT * FROM _wave3_lock_probe").fetchall()
                real_busy = ctx.exception
            finally:
                reader.close()

        self.assertTrue(storage_cleanup.is_sqlite_busy(real_busy))
        self.assertTrue(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("database is locked")))
        self.assertTrue(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("database table is locked: artifacts")))
        self.assertTrue(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("database schema is locked: main")))
        self.assertTrue(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("SQLITE_BUSY: lock contention")))
        self.assertTrue(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("SQLITE_LOCKED")))

        ext_busy = sqlite3.OperationalError("recovery busy")
        ext_busy.sqlite_errorcode = sqlite3.SQLITE_BUSY | (1 << 8)
        self.assertTrue(storage_cleanup.is_sqlite_busy(ext_busy))

        try:
            raise RuntimeError("artifact scan wrapper") from real_busy
        except RuntimeError as wrapped_busy:
            self.assertTrue(storage_cleanup.is_sqlite_busy(wrapped_busy))

        self.assertTrue(storage_cleanup.is_sqlite_busy(WorkflowStatusBusyError("status read timed out on lock")))
        self.assertTrue(
            storage_cleanup.is_sqlite_busy(
                ApplicationServiceError("orchestrators.read.status_busy", "workflow status busy", status=503)
            )
        )

        # Non-busy OperationalError / DatabaseError cases MUST NOT be misclassified as lock busy.
        conn = sqlite3.connect(probe_db)
        try:
            with self.assertRaises(sqlite3.OperationalError) as missing_ctx:
                conn.execute('SELECT * FROM "database is locked"').fetchall()
            tricky_missing_table = missing_ctx.exception
        finally:
            conn.close()

        self.assertFalse(storage_cleanup.is_sqlite_busy(tricky_missing_table))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("no such table: artifacts")))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("no such column: owner_id")))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError('near "FROM": syntax error')))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("database disk image is malformed")))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.OperationalError("unable to open database file")))
        self.assertFalse(storage_cleanup.is_sqlite_busy(sqlite3.DatabaseError("file is not a database")))

        try:
            raise RuntimeError("database is locked wrapper text") from sqlite3.OperationalError("no such table: items")
        except RuntimeError as wrapped_non_busy:
            self.assertFalse(storage_cleanup.is_sqlite_busy(wrapped_non_busy))

    def test_03_real_locked_artifact_store_sqlite_db_defers_safely_in_inventory_plan_and_apply(self) -> None:
        store = _SqliteArtifactStore(self.state_root / "artifacts")
        old_media = store.put_generated(b"old-generated-image", owner_id="op-ended", age_ns=OLD_NS)
        upload = store.put_upload(b"user-uploaded-image", age_ns=OLD_NS)

        with _exclusive_sqlite_lock(store.db_path):
            inv = storage_cleanup.inventory(
                self.state_root,
                artifact_store=store,
                owner_state=lambda _k, _o: "ended",
                mountinfo=self.mountinfo,
            )
            self.assertFalse(inv["complete"])
            image_row = next(r for r in inv["categories"] if r["id"] == "media.image")
            self.assertFalse(image_row["size_complete"])
            self.assertEqual(image_row["would_free_count"], 0)
            self.assertIn("busy", image_row.get("note", ""))

            planned_while_locked = storage_cleanup.plan(
                self.state_root,
                list(storage_cleanup.MEDIA),
                None,
                artifact_store=store,
                owner_state=lambda _k, _o: "ended",
                mountinfo=self.mountinfo,
            )
            self.assertTrue(planned_while_locked["truncated"])
            self.assertEqual(planned_while_locked["total_count"], 0)
            self.assertEqual(planned_while_locked["items"], [])

        # Unlocked: plan selects the old finished media item.
        planned = storage_cleanup.plan(
            self.state_root,
            list(storage_cleanup.MEDIA),
            None,
            artifact_store=store,
            owner_state=lambda _k, _o: "ended",
            mountinfo=self.mountinfo,
        )
        self.assertEqual([item["id"] for item in planned["items"]], [old_media.artifact_id])

        # Re-lock right before apply(): must defer fail-closed without deleting or marking failed.
        with _exclusive_sqlite_lock(store.db_path):
            applied_locked = storage_cleanup.apply(
                self.state_root,
                planned,
                planned["review_sha256"],
                artifact_store=store,
                owner_state=lambda _k, _o: "ended",
                mountinfo=self.mountinfo,
            )
        self.assertEqual(applied_locked["freed_bytes"], 0)
        cat_stats = applied_locked["categories"]["media.image"]
        self.assertEqual(cat_stats["deleted"], 0)
        self.assertEqual(cat_stats["failed"], {})
        self.assertEqual(cat_stats["kept"], {"database_busy": 1})

        # Verify both artifacts are still intact in SQLite and on disk.
        self.assertTrue(store.exists(old_media.artifact_id))
        self.assertTrue(store.exists(upload.artifact_id))

    def test_04_real_locked_owner_and_render_sqlite_dbs_fail_closed_and_protect_items(self) -> None:
        store = _SqliteArtifactStore(self.state_root / "artifacts")
        media = store.put_generated(b"owned-by-op-1", owner_id="op-1", age_ns=OLD_NS)

        # Real SQLite DB backing an operation directory reader AND a creator production job store.
        owner_db = self.tmp_path / "operations.sqlite3"
        conn = sqlite3.connect(owner_db)
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("CREATE TABLE ops (owner_id TEXT PRIMARY KEY, state TEXT NOT NULL)")
            conn.execute("INSERT INTO ops (owner_id, state) VALUES ('op-1', 'completed')")
            conn.commit()
        finally:
            conn.close()

        @dataclass(frozen=True)
        class _ProjSnap:
            state: str
            failure: object = None

        class _SqliteDirectory:
            def snapshot(self, owner_id: str):
                c = sqlite3.connect(owner_db, timeout=0.02)
                try:
                    c.execute("PRAGMA busy_timeout=20")
                    row = c.execute("SELECT state FROM ops WHERE owner_id = ?", (owner_id,)).fetchone()
                finally:
                    c.close()
                return None if row is None else _ProjSnap(state=row[0])

        from agent_rocko.job_document_store import DurableJobDocumentStore
        from agent_rocko.vme_render_runtime import VME_RENDER_OPERATION_SCHEMA

        production_db = self.state_root / "jobs" / "creator-productions.sqlite3"
        production_store = DurableJobDocumentStore(production_db)
        if hasattr(production_store, "create"):
            production_store.create(
                "production:other",
                {"state": "completed"},
                document_schema="agent-rocko.creator-production",
                document_schema_version=1,
                command_id="w3-prod-seed-1",
                created_at_ns=time.time_ns() - OLD_NS,
            )
        else:
            production_store.write_document(
                "production:other",
                "agent-rocko.creator-production",
                {"state": "completed"},
                updated_at_ns=time.time_ns() - OLD_NS,
            )
        production_runtime = types.SimpleNamespace(store=production_store, _active=None)

        combined_owner_state = storage_cleanup.combine_owner_states(
            storage_cleanup.operation_directory_owner_state(_SqliteDirectory()),
            storage_cleanup.creator_production_owner_state(production_runtime),
        )

        # Also prepare real SQLite render records DB + temporary render files (one ended, one orphan).
        render_db = self.state_root / "jobs" / "vme-render-operations.sqlite3"
        render_store = DurableJobDocumentStore(render_db)
        ended_op = "render-ended-1"
        ended_sha = hashlib.sha256(ended_op.encode("utf-8")).hexdigest()
        orphan_sha = hashlib.sha256(b"render-orphan-1").hexdigest()
        if hasattr(render_store, "create"):
            render_store.create(
                f"vme-render:{ended_op}",
                {"operation_id": ended_op, "state": "completed", "execution_phase": None, "failure_code": None},
                document_schema=VME_RENDER_OPERATION_SCHEMA,
                document_schema_version=1,
                command_id="w3-render-seed-1",
                created_at_ns=time.time_ns() - OLD_NS,
            )
        else:
            render_store.write_document(
                f"vme-render:{ended_op}",
                VME_RENDER_OPERATION_SCHEMA,
                {"operation_id": ended_op, "state": "completed", "execution_phase": None, "failure_code": None},
                updated_at_ns=time.time_ns() - OLD_NS,
            )
        temp_dir = self.state_root / "artifacts" / "temporary"
        temp_dir.mkdir(parents=True, exist_ok=True)
        ended_mp4 = temp_dir / f"vme-render-{ended_sha}.mp4"
        orphan_mp4 = temp_dir / f"vme-render-{orphan_sha}.mp4"
        ended_mp4.write_bytes(b"ended-render-video")
        orphan_mp4.write_bytes(b"orphan-render-video")
        old_stamp = (time.time_ns() - OLD_NS) / 1e9
        os.utime(ended_mp4, (old_stamp, old_stamp))
        os.utime(orphan_mp4, (old_stamp, old_stamp))

        # 1. Even when _SqliteDirectory says "completed" ("ended"), locking creator-productions.sqlite3
        # MUST fail closed to "unknown" inside combine_owner_states so pinned productions cannot be deleted.
        with _exclusive_sqlite_lock(production_db):
            media_plan = storage_cleanup.plan(
                self.state_root,
                ["media.image"],
                None,
                artifact_store=store,
                owner_state=combined_owner_state,
                mountinfo=self.mountinfo,
            )
            self.assertEqual(media_plan["items"], [])
            self.assertEqual(media_plan["rows"][0]["protected"], {"owner_unknown": {"count": 1, "bytes": media.size_bytes}})

        # 2. Locking operations.sqlite3 directly also fails closed to owner_unknown.
        with _exclusive_sqlite_lock(owner_db):
            media_plan_2 = storage_cleanup.plan(
                self.state_root,
                ["media.image"],
                None,
                artifact_store=store,
                owner_state=combined_owner_state,
                mountinfo=self.mountinfo,
            )
            self.assertEqual(media_plan_2["items"], [])
            self.assertIn("owner_unknown", media_plan_2["rows"][0]["protected"])

        # 3. Locking vme-render-operations.sqlite3 protects BOTH ended and orphan render temporaries.
        with _exclusive_sqlite_lock(render_db):
            render_plan_locked = storage_cleanup.plan(
                self.state_root,
                [storage_cleanup.RENDER_TEMPORARIES],
                {"older_than_days": 1},
                artifact_store=store,
                mountinfo=self.mountinfo,
            )
            self.assertEqual(render_plan_locked["items"], [])
            self.assertEqual(render_plan_locked["rows"][0]["protected"]["owner_unreadable"]["count"], 2)

        # 4. Plan while unlocked, then lock owner_db and render_db during apply(): both stay protected on disk.
        unlocked_plan = storage_cleanup.plan(
            self.state_root,
            ["media.image", storage_cleanup.RENDER_TEMPORARIES],
            {"older_than_days": 1},
            artifact_store=store,
            owner_state=combined_owner_state,
            mountinfo=self.mountinfo,
        )
        self.assertEqual(unlocked_plan["total_count"], 3)

        with _exclusive_sqlite_lock(owner_db), _exclusive_sqlite_lock(render_db):
            applied = storage_cleanup.apply(
                self.state_root,
                unlocked_plan,
                unlocked_plan["review_sha256"],
                artifact_store=store,
                owner_state=combined_owner_state,
                mountinfo=self.mountinfo,
            )
        self.assertEqual(applied["freed_bytes"], 0)
        self.assertTrue(store.exists(media.artifact_id))
        self.assertTrue(ended_mp4.exists())
        self.assertTrue(orphan_mp4.exists())

    def test_05_keeper_defers_cleanly_on_sqlite_busy_from_working_and_succeeds_once_unlocked(self) -> None:
        status_db = self.tmp_path / "global.sqlite3"
        conn = sqlite3.connect(status_db)
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("CREATE TABLE leases (id INTEGER PRIMARY KEY, active INTEGER NOT NULL)")
            conn.commit()
        finally:
            conn.close()

        wrap_busy = {"enabled": False}

        def working() -> bool:
            c = sqlite3.connect(status_db, timeout=0.02)
            try:
                c.execute("PRAGMA busy_timeout=20")
                row = c.execute("SELECT COUNT(*) FROM leases WHERE active = 1").fetchone()
                return bool(row and row[0])
            except sqlite3.OperationalError:
                if wrap_busy["enabled"]:
                    raise WorkflowStatusBusyError("orchestrator status DB locked") from None
                raise
            finally:
                c.close()

        store, _engine, _service, keeper, clock, log, _disk = self._make_keeper(working=working)
        old_media = store.put_generated(b"old-finished-media", age_ns=OLD_NS)
        recent_media = store.put_generated(b"recent-finished-media", age_ns=DAY_NS)
        upload = store.put_upload(b"personal-upload", age_ns=OLD_NS)

        clock.now = 600.0
        with _exclusive_sqlite_lock(status_db):
            self.assertEqual(keeper.tick(), "yielded")
            self.assertEqual(log.events("storage.keeper.failed"), [])
            self.assertEqual(keeper.next_due, 600.0)
            self.assertTrue(store.exists(old_media.artifact_id))

            wrap_busy["enabled"] = True
            self.assertEqual(keeper.tick(), "yielded")
            self.assertEqual(log.events("storage.keeper.failed"), [])
            self.assertEqual(keeper.next_due, 600.0)
        wrap_busy["enabled"] = False

        # Mid-pass SQLITE_BUSY in working() (via _should_stop between leftover items) cuts short cleanly.
        leftover_a = self.state_root / "qa"
        leftover_b = self.state_root / "output"
        for folder in (leftover_a, leftover_b):
            folder.mkdir()
            (folder / "trace.txt").write_text("old leftover", encoding="utf-8")
            old_ts = (time.time_ns() - OLD_NS) / 1e9
            os.utime(folder / "trace.txt", (old_ts, old_ts))
            os.utime(folder, (old_ts, old_ts))

        mid_pass_lock = {"conn": None}
        orig_apply_leftover = storage_cleanup._apply_leftover

        def lock_during_first_leftover(*args, **kwargs):
            result = orig_apply_leftover(*args, **kwargs)
            if mid_pass_lock["conn"] is None:
                c = sqlite3.connect(status_db, timeout=1.0, isolation_level=None, check_same_thread=False)
                c.execute("BEGIN EXCLUSIVE")
                mid_pass_lock["conn"] = c
            return result

        storage_cleanup._apply_leftover = lock_during_first_leftover
        try:
            self.assertEqual(keeper.tick(), "yielded")
        finally:
            storage_cleanup._apply_leftover = orig_apply_leftover
            if mid_pass_lock["conn"] is not None:
                mid_pass_lock["conn"].execute("ROLLBACK")
                mid_pass_lock["conn"].close()

        self.assertEqual(log.events("storage.keeper.failed"), [])
        record = json.loads((self.state_root / LAST_RUN).read_text(encoding="utf-8"))
        self.assertTrue(record["cut_short"])
        self.assertEqual(record["cut_reason"], "database_busy")
        self.assertEqual(keeper.next_due, 600.0)

        # Once unlocked, the very next tick finishes remaining cleanup and advances next_due.
        self.assertEqual(keeper.tick(), "ran")
        self.assertEqual(log.events("storage.keeper.failed"), [])
        self.assertFalse(store.exists(old_media.artifact_id))
        self.assertTrue(store.exists(recent_media.artifact_id))
        self.assertTrue(store.exists(upload.artifact_id))
        if storage_cleanup.FD_REMOVAL:
            self.assertFalse(leftover_a.exists())
            self.assertFalse(leftover_b.exists())
        self.assertGreater(keeper.next_due, 600.0)

    def test_06_keeper_defers_cleanly_on_sqlite_busy_from_keeper_category_and_real_locked_store(self) -> None:
        store, _engine, service, keeper, clock, log, disk = self._make_keeper()
        old_media = store.put_generated(b"old-media-under-lock", age_ns=OLD_NS)

        # Case A: Real locked artifact store SQLite DB inside StorageService.keeper_category.
        clock.now = 600.0
        with _exclusive_sqlite_lock(store.db_path):
            self.assertEqual(keeper.tick(), "yielded")
        self.assertEqual(log.events("storage.keeper.failed"), [])
        self.assertEqual(keeper.next_due, 600.0)
        self.assertTrue(store.exists(old_media.artifact_id))
        record = json.loads((self.state_root / KEEPER_LAST_RUN).read_text(encoding="utf-8"))
        self.assertTrue(record["cut_short"])
        self.assertEqual(record["cut_reason"], "database_busy")

        # Case B: keeper_category directly raising SQLITE_BUSY / database table is locked.
        real_keeper_category = service.keeper_category
        busy_errors = iter(
            [
                sqlite3.OperationalError("database is locked"),
                sqlite3.OperationalError("database table is locked: artifacts"),
            ]
        )

        def flaky_keeper_category(*args, **kwargs):
            err = next(busy_errors, None)
            if err is not None:
                raise err
            return real_keeper_category(*args, **kwargs)

        service.keeper_category = flaky_keeper_category
        try:
            self.assertEqual(keeper.tick(), "yielded")
            self.assertEqual(keeper.tick(), "yielded")
            self.assertEqual(log.events("storage.keeper.failed"), [])
            self.assertEqual(keeper.next_due, 600.0)
            self.assertTrue(store.exists(old_media.artifact_id))

            # Third call is unlocked -> runs to completion and cleans old_media.
            self.assertEqual(keeper.tick(), "ran")
        finally:
            service.keeper_category = real_keeper_category

        self.assertEqual(log.events("storage.keeper.failed"), [])
        self.assertFalse(store.exists(old_media.artifact_id))
        scheduled_next_due = keeper.next_due
        self.assertGreater(scheduled_next_due, 600.0)

        # Case C: Low-disk early pass encountering SQLITE_BUSY does not consume low_disk_after,
        # and succeeds as soon as unlocked.
        second_old = store.put_generated(b"second-old-media-low-disk", age_ns=OLD_NS)
        disk["free"] = 5 * GIB
        clock.now = 600.0 + 3600.0
        with _exclusive_sqlite_lock(store.db_path):
            self.assertEqual(keeper.tick(), "yielded")
        self.assertTrue(store.exists(second_old.artifact_id))
        self.assertEqual(log.events("storage.keeper.failed"), [])

        self.assertEqual(keeper.tick(), "ran")
        self.assertFalse(store.exists(second_old.artifact_id))
        low_record = json.loads((self.state_root / LAST_RUN).read_text(encoding="utf-8"))
        self.assertEqual(low_record["trigger"], "disk_low")
        self.assertTrue(low_record["disk_low"])
        self.assertTrue(low_record["disk_low_words"].startswith("disk low, keep settings freed"))

    def test_07_keeper_respects_stop_event_immediately_under_sqlite_busy(self) -> None:
        status_db = self.tmp_path / "busy-stop.sqlite3"
        ticks = {"count": 0}

        def busy_working() -> bool:
            ticks["count"] += 1
            c = sqlite3.connect(status_db, timeout=0.01)
            try:
                c.execute("PRAGMA busy_timeout=10")
                c.execute("SELECT * FROM _wave3_lock_probe").fetchall()
            finally:
                c.close()
            return False

        store, _engine, service, _keeper, _clock, log, _disk = self._make_keeper()
        live_keeper = StorageKeeper(
            service,
            working=busy_working,
            first_delay=0.0,
            look=0.02,
            log=log,
        )
        with _exclusive_sqlite_lock(status_db):
            live_keeper.start()
            deadline = time.monotonic() + 2.0
            while ticks["count"] < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertGreaterEqual(ticks["count"], 1)
            started_stop = time.monotonic()
            stop_receipt = live_keeper.stop()
            elapsed = time.monotonic() - started_stop

        self.assertEqual(stop_receipt, {"storage_keeper_stopped": True})
        self.assertLess(elapsed, 1.5)
        self.assertEqual(log.events("storage.keeper.failed"), [])
        self.assertEqual(live_keeper.tick(), "stopped")
        self.assertEqual(service.stop(), {"storage_cleanup_stopped": True})
        self.assertTrue(store.db_path.exists())

    def test_08_non_busy_operational_error_is_not_misclassified_in_cleanup_or_keeper(self) -> None:
        store, _engine, service, keeper, clock, log, _disk = self._make_keeper()
        old_media = store.put_generated(b"media-before-corruption", age_ns=OLD_NS)
        planned = storage_cleanup.plan(
            self.state_root,
            ["media.image"],
            None,
            artifact_store=store,
            owner_state=lambda _k, _o: "ended",
            mountinfo=self.mountinfo,
        )

        # Drop the artifacts table so real SQLite queries raise non-busy OperationalError("no such table: artifacts").
        conn = sqlite3.connect(store.db_path)
        try:
            conn.execute("DROP TABLE artifacts")
            conn.commit()
        finally:
            conn.close()

        with self.assertRaises(sqlite3.OperationalError):
            storage_cleanup.plan(
                self.state_root,
                ["media.image"],
                None,
                artifact_store=store,
                owner_state=lambda _k, _o: "ended",
                mountinfo=self.mountinfo,
            )

        applied = storage_cleanup.apply(
            self.state_root,
            planned,
            planned["review_sha256"],
            artifact_store=store,
            owner_state=lambda _k, _o: "ended",
            mountinfo=self.mountinfo,
        )
        self.assertEqual(applied["categories"]["media.image"]["failed"], {"OperationalError": 1})
        self.assertEqual(applied["categories"]["media.image"]["kept"], {})
        self.assertTrue((store.blobs_root / old_media.artifact_id).exists())

        # Non-busy OperationalError from working() or keeper_category() must still raise and log storage.keeper.failed.
        clock.now = 600.0
        keeper.working = lambda: (_ for _ in ()).throw(sqlite3.OperationalError("no such table: leases"))
        with self.assertRaises(sqlite3.OperationalError):
            keeper.tick()

        # Verify _run() emits storage.keeper.failed for non-busy OperationalError.
        calls = {"n": 0}

        def sleep_once(_seconds: float) -> bool:
            calls["n"] += 1
            if calls["n"] > 1:
                keeper._stopping.set()
            return keeper._stopping.is_set()

        keeper._sleep = sleep_once
        keeper._run()
        failed_events = log.events("storage.keeper.failed")
        self.assertEqual(len(failed_events), 1)
        self.assertEqual(failed_events[0]["details"], {"error": "OperationalError"})

        # Same check when keeper_category raises non-busy OperationalError directly.
        keeper._stopping.clear()
        keeper.working = None
        service.keeper_category = lambda *_a, **_kw: (_ for _ in ()).throw(
            sqlite3.OperationalError("database disk image is malformed")
        )
        with self.assertRaises(sqlite3.OperationalError):
            keeper.tick()

    def test_09_locked_settings_sqlite_db_defers_keeper_without_skipping_full_day(self) -> None:
        from agent_rocko.harness_settings import HarnessSettingsStore, defaults

        settings_store = HarnessSettingsStore(self.state_root)
        snap = settings_store.snapshot()
        try:
            settings_store.save(
                {**defaults(), "keep_media_days": 30},
                expected_revision=snap["revision"],
                command_id="w3-settings-seed-1",
                actor_id="wave3-test",
            )
        except TypeError:
            settings_store.save({**defaults(), "keep_media_days": 30})
        store, _engine, _service, keeper, clock, log, _disk = self._make_keeper()
        old_media = store.put_generated(b"settings-lock-media", age_ns=OLD_NS)
        settings_db = (
            settings_store.store.database_path
            if hasattr(settings_store, "store") and hasattr(settings_store.store, "database_path")
            else self.state_root / "harness-settings.sqlite3"
        )

        clock.now = 600.0
        with _exclusive_sqlite_lock(settings_db):
            self.assertEqual(keeper.tick(), "yielded")
        self.assertEqual(log.events("storage.keeper.failed"), [])
        self.assertEqual(log.events("storage.keeper.skipped"), [])
        self.assertEqual(keeper.next_due, 600.0)
        self.assertTrue(store.exists(old_media.artifact_id))

        # Once settings DB unlocks, next tick runs and cleans old_media.
        self.assertEqual(keeper.tick(), "ran")
        self.assertFalse(store.exists(old_media.artifact_id))

        # Non-busy unreadable settings still return "unreadable" and emit storage.keeper.skipped.
        keeper._keep_settings = lambda: {"readable": False, "error": "OSError"}
        clock.now = keeper.next_due
        due_before = keeper.next_due
        self.assertEqual(keeper.tick(), "unreadable")
        self.assertEqual(len(log.events("storage.keeper.skipped")), 1)
        self.assertGreater(keeper.next_due, due_before)


if __name__ == "__main__":
    unittest.main()
