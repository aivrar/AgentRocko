"""CLI59: a saved control receipt store that cannot be opened never stops Agent Rocko starting.

open_control_receipt_store (control_application_services.py) returns None for a control-receipts
store that fails to open, notes controls.store_unavailable (outcome "degraded", component "controls")
to the operation log it is given, and never deletes the store.

DurableControlReceiptStore._initialize() checks an existing non-empty store before any connection
that could write to it is opened: through an immutable read-only SQLite URI, or, when a -journal/-wal
file already exists, on a private copy. The checks are PRAGMA integrity_check(1) and PRAGMA
user_version: 0 only with an empty schema, CONTROL_RECEIPT_STORE_SCHEMA_VERSION only with a real
control_receipts table whose complete ordered PRAGMA table_xinfo column list (which includes generated
and hidden columns) is exact. A store that fails them stays byte-for-byte as saved and no
-wal/-shm/-journal file is created, not even transiently while a connection is open.

The store only runs in DELETE journal mode, so the same read-only check refuses a saved store in WAL
(or any other) journal mode, even an empty one with user_version 0: PRAGMA journal_mode on the check's
connection, plus the file header's format version bytes 18/19, because an immutable=1 connection reads
"delete" for a WAL-mode file. No writable journal-mode switch ever touches such a store. Absent or
0-byte stores are still created in DELETE mode, and a valid saved DELETE-mode store still opens.

A saved store that passes those checks gets its owner-only permissions next, still before any
connection that could write to it. When that POSIX chmod fails, the opener returns None and notes
the failure, and the store keeps its exact bytes: nothing that changes the store (the empty schema)
runs before every step that can refuse the open has passed.

The check takes no lock, so a receipt writer can commit while it runs. A journal that such a commit
removes between being found and being copied is a concurrent commit, not damage: the check is repeated
on a settled snapshot and a healthy store still opens.

With no store, build_control_application_service_bindings reports operations.control and
resources.control unavailable/degraded/blocked; a direct handler call fails with
controls.store_unavailable (503); through ApplicationServiceRegistry the shared preflight answers
capability.unavailable (503) and catalog(include_unavailable=False) omits both. cli.py opens the store
through open_control_receipt_store with composition.operation_log.

Fixtures are real SQLite files in a temporary directory. No network.
"""

from __future__ import annotations

import ast
import functools
import importlib
import os
import shutil
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from agent_rocko import log_failure_note as note
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

EVENT = "controls.store_unavailable"
COMPONENT = "controls"
CONTROL_IDS = ("operations.control", "resources.control")
SIDECARS = ("-wal", "-shm", "-journal")
DATABASE_NAME = "control-receipts.sqlite3"
PREFLIGHT_PREFIX = ".control-receipts-preflight-"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
MODULE_NAME = "agent_rocko.control_application_services"
HELPER_NAME = "open_control_receipt_store"
CLASS_NAME = "DurableControlReceiptStore"
OWNER = "cli59-instance"
CLASS_TEST_COUNT = 22
_REAL_CONNECT = sqlite3.connect
_REAL_COPYFILE = shutil.copyfile
_REAL_CHMOD = os.chmod

RECEIPTS_SQL = (
    "CREATE TABLE control_receipts ("
    "capability_id TEXT NOT NULL, principal_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,"
    "request_sha256 TEXT NOT NULL, state TEXT NOT NULL, receipt_json BLOB, receipt_sha256 TEXT,"
    "created_at_ns INTEGER NOT NULL, completed_at_ns INTEGER,"
    "PRIMARY KEY(capability_id, principal_id, idempotency_key)) WITHOUT ROWID;"
)


def _as_failure(test):
    """An unexpected error in the code under test is this regression's failure, never a test error."""

    @functools.wraps(test)
    def run(self):
        try:
            test(self)
        except AssertionError:
            raise
        except unittest.SkipTest:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as the test's failure
            raise AssertionError(f"unexpected {type(exc).__name__}: {exc}") from exc

    return run


def _vector(cpu, processes):
    return ResourceVector(cpu, cpu * 1024, processes, 0, 0, {})


def _context():
    return ApplicationServiceContext(
        request_id="cli59-" + uuid.uuid4().hex[:8],
        principal=ApplicationPrincipal.internal("capsule/cli59-owner", ()),
    )


class TestCli59ControlReceiptStoreStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.directory = self.root / "state" / "controls"
        self.directory.mkdir(parents=True, mode=0o700)
        self.database = self.directory / DATABASE_NAME
        self.log = OperationDebugLog(self.root / "logs")
        self.connects: list[object] = []
        self.open_listings: list[list[str]] = []
        self.statements: list[str] = []
        with note._lock:
            # Each test expects its own note; the minute-long repeat guard is process-wide.
            note._places.clear()
            note._codes.clear()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------------

    def _module(self):
        return importlib.import_module(MODULE_NAME)

    def _sqlite(self, statements: str, *, journal_mode: str = "delete") -> None:
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(
                connection.execute(f"PRAGMA journal_mode={journal_mode}").fetchone()[0], journal_mode
            )
            connection.executescript(statements)
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])

    def _sidecars(self) -> list[str]:
        return [name for name in sorted(os.listdir(self.directory)) if name.endswith(SIDECARS)]

    def _leftovers(self) -> list[str]:
        return [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]

    def _opener(self):
        module = self._module()
        opener = getattr(module, HELPER_NAME, None)
        self.assertIsNotNone(opener, f"{MODULE_NAME}.{HELPER_NAME} is missing")
        self.assertTrue(callable(opener))
        self.assertIn(HELPER_NAME, getattr(module, "__all__", ()))
        return module, opener

    def _open(self):
        module, opener = self._opener()
        directory = self.directory
        listings = self.open_listings
        statements = self.statements

        class _Watched(sqlite3.Connection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.set_trace_callback(statements.append)

            def close(self):
                # The directory while this connection is still open: SQLite removes a -wal/-shm it
                # created when the last connection closes, so only this listing can show one.
                listings.append(
                    [name for name in sorted(os.listdir(directory)) if name.endswith(SIDECARS)]
                )
                super().close()

        def watched_connect(database, *args, **kwargs):
            self.connects.append(database)
            kwargs.setdefault("factory", _Watched)
            return _REAL_CONNECT(database, *args, **kwargs)

        with mock.patch.object(module.sqlite3, "connect", watched_connect):
            return opener(self.database, operation_log=self.log)

    def _events(self) -> list:
        return [dict(row) for row in self.log.tail(limit=50, event_type=EVENT)]

    def _assert_one_degraded_event(self) -> None:
        events = self._events()
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.get("outcome"), "degraded", event)
        self.assertEqual(event.get("component"), COMPONENT, event)
        self.assertEqual(event.get("level"), "WARNING", event)
        self.assertEqual(event["details"]["failure"]["code"], EVENT)

    def _assert_no_store_connection_could_write(self) -> None:
        self.assertTrue(self.connects, "the opener's SQLite connections were not observed")
        for listing in self.open_listings:
            self.assertEqual(listing, [], "a sidecar existed while a store connection was open")
        for target in self.connects:
            self.assertIsInstance(target, str)
            self.assertIn("immutable=1", target, "the saved store was opened writable")
        for statement in self.statements:
            self.assertNotIn("journal_mode=", statement.replace(" ", "").lower())
            self.assertNotIn("BEGIN", statement.upper())

    def _assert_unavailable_and_untouched(self, *, extra_files: dict[str, bytes] | None = None) -> None:
        extra_files = extra_files or {}
        before = self.database.read_bytes()
        mode_before = self.database.stat().st_mode
        names_before = sorted(os.listdir(self.directory))
        store = self._open()
        self.assertIsNone(store)
        self.assertEqual(self.database.read_bytes(), before, "the saved control receipt store was modified")
        self.assertEqual(self.database.stat().st_mode, mode_before, "the saved store was chmodded")
        for name, content in extra_files.items():
            self.assertEqual((self.directory / name).read_bytes(), content, f"{name} was modified")
        self.assertEqual(
            [name for name in self._sidecars() if name not in extra_files],
            [],
            "a -wal/-shm/-journal file was created",
        )
        self.assertEqual(sorted(os.listdir(self.directory)), names_before)
        self.assertEqual(self._leftovers(), [])
        self.assertTrue(self.connects, "the opener's SQLite connections were not observed")
        if not extra_files:
            self._assert_no_store_connection_could_write()
        for statement in self.statements:
            self.assertNotIn("journal_mode=", statement.replace(" ", "").lower())
            self.assertNotIn("BEGIN", statement.upper())
        self._assert_one_degraded_event()

    def _healthy_store(self):
        store = getattr(self._module(), CLASS_NAME)(self.database)
        self.assertEqual(self._sidecars(), [])
        return store

    def _bindings(self, receipt_store):
        module = self._module()
        broker = GlobalResourceBroker(
            self.root / "resources.sqlite3",
            ResourceBudget(_vector(100_000, 1_000), _vector(1_000, 10), _vector(1_000, 10)),
        )
        adapters = (module.OperationControlAdapter("cli59.source", lambda context, operation_id: {}),)
        try:
            bindings = module.build_control_application_service_bindings(
                ProductOperationProjectionDirectory(),
                adapters,
                broker,
                owner_instance_id=OWNER,
                receipt_store=receipt_store,
            )
        except TypeError as exc:
            self.fail(f"build_control_application_service_bindings refused receipt_store={receipt_store!r}: {exc}")
        return {binding.capability_id: binding for binding in bindings}

    def _journal_mode(self) -> str:
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            return connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite control receipt store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unversioned_non_empty_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unversioned_wal_mode_store_without_sidecars_is_left_untouched(self) -> None:
        self._sqlite(
            "CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');",
            journal_mode="wal",
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unsupported_user_version_is_rejected(self) -> None:
        self._sqlite(RECEIPTS_SQL + "PRAGMA user_version=99;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_versioned_store_without_the_table_is_rejected(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); PRAGMA user_version=1;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_view_named_like_the_receipt_table_is_rejected(self) -> None:
        self._sqlite(
            "CREATE VIEW control_receipts AS SELECT 'c' AS capability_id, 'p' AS principal_id, "
            "'k' AS idempotency_key, 's' AS request_sha256, 'pending' AS state, NULL AS receipt_json, "
            "NULL AS receipt_sha256, 1 AS created_at_ns, NULL AS completed_at_ns; PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_generated_extra_column_is_rejected(self) -> None:
        self._sqlite(
            RECEIPTS_SQL.replace(
                "PRIMARY KEY", "shadow TEXT GENERATED ALWAYS AS (capability_id || 'x') VIRTUAL, PRIMARY KEY"
            )
            + "PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_damaged_page_store_is_left_untouched(self) -> None:
        self._healthy_store()
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name='control_receipts'"
            ).fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])
        with open(self.database, "r+b") as handle:
            handle.seek((rootpage - 1) * page_size)
            handle.write(b"\xff" * page_size)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_store_with_existing_journal_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        journal = b"\x00" * 512
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(journal)
        self._assert_unavailable_and_untouched(extra_files={f"{DATABASE_NAME}-journal": journal})

    @_as_failure
    def test_empty_wal_mode_store_is_rejected_and_left_untouched(self) -> None:
        # An empty (user_version 0, no schema) store saved in WAL mode: a writable open would switch
        # it to DELETE before the schema transaction that could still fail, so the read-only check
        # refuses it and its exact bytes, WAL journal mode and sidecar-free directory are kept.
        self._sqlite("", journal_mode="wal")
        self.assertGreater(self.database.stat().st_size, 0)
        self.assertEqual(self._sidecars(), [])
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02")
        self._assert_unavailable_and_untouched()
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02", "the WAL header was rewritten")

    @_as_failure
    def test_empty_wal_mode_store_with_a_wal_file_is_rejected_on_the_private_copy(self) -> None:
        # With a -wal file beside it the check runs on a private copy, whose ordinary read-only
        # connection itself reports "wal"; the saved store and its -wal file stay exactly as found.
        self._sqlite("", journal_mode="wal")
        wal = b""
        (self.directory / f"{DATABASE_NAME}-wal").write_bytes(wal)
        self._assert_unavailable_and_untouched(extra_files={f"{DATABASE_NAME}-wal": wal})
        self.assertNotIn(f"{DATABASE_NAME}-shm", os.listdir(self.directory))
        self.assertTrue(
            any(isinstance(target, Path) and PREFLIGHT_PREFIX in str(target) for target in self.connects),
            self.connects,
        )
        self.assertTrue(
            all(PREFLIGHT_PREFIX in str(target) for target in self.connects),
            "the saved store itself was opened",
        )

    @_as_failure
    def test_compatible_wal_mode_store_is_rejected_and_left_untouched(self) -> None:
        # A store with a valid schema and a saved receipt, but in WAL mode, is refused too: no
        # writable journal-mode switch touches it, and its receipt and WAL mode are kept.
        self._opener()
        self._round_trip(self._healthy_store(), "cli59-wal")
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])
        self._assert_unavailable_and_untouched()
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02", "the WAL header was rewritten")

    @_as_failure
    def test_chmod_failure_on_a_compatible_store_keeps_its_exact_bytes(self) -> None:
        # A compatible DELETE-mode store passes the check, but its owner-only chmod is refused. The
        # controls become unavailable and the saved store keeps its exact bytes, permissions and
        # journal mode: no connection that could write to it was opened first.
        if os.name == "nt":
            raise unittest.SkipTest("the owner-only chmod is POSIX only")
        module, _ = self._opener()
        receipt = self._round_trip(self._healthy_store(), "cli59-kept")
        self.assertEqual(self._sidecars(), [])
        _REAL_CHMOD(self.database, 0o640)
        before = self.database.read_bytes()
        names_before = sorted(os.listdir(self.directory))
        database = str(self.database)
        refused: list[str] = []

        def refuse_store_chmod(path, mode, *args, **kwargs):
            if str(path) == database:
                refused.append(oct(mode))
                raise PermissionError(13, "chmod refused for cli59", database)
            return _REAL_CHMOD(path, mode, *args, **kwargs)

        with mock.patch.object(module.os, "chmod", refuse_store_chmod):
            store = self._open()
        self.assertEqual(refused, [oct(0o600)], "the store's chmod was not the failing step")
        self.assertIsNone(store)
        self._assert_one_degraded_event()
        self.assertTrue(self.database.is_file(), "the store was deleted")
        self.assertEqual(self.database.read_bytes(), before, "a failed open modified the saved store")
        self.assertEqual(self.database.stat().st_mode & 0o777, 0o640)
        self.assertEqual(sorted(os.listdir(self.directory)), names_before)
        self.assertEqual(self._leftovers(), [])
        self._assert_no_store_connection_could_write()
        self.assertEqual(self._journal_mode(), "delete")
        self.assertEqual(self._sidecars(), [])
        # Once the permission problem is gone, the same store opens with its receipt intact.
        reopened = getattr(module, CLASS_NAME)(self.database)
        replay = reopened.prepare(
            capability_id="operations.control",
            principal_id="capsule/cli59-owner",
            idempotency_key="cli59-kept",
            request_sha256="a" * 64,
            created_at_ns=3,
        )
        self.assertEqual(replay, receipt, "a receipt saved before the failed open was lost")
        self.assertEqual(self._journal_mode(), "delete")
        self.assertEqual(self.database.stat().st_mode & 0o777, 0o600)

    # Healthy stores keep working ----------------------------------------------------------------------

    def _round_trip(self, store, key: str):
        module = self._module()
        digest = "a" * 64
        self.assertIsNone(
            store.prepare(
                capability_id="operations.control",
                principal_id="capsule/cli59-owner",
                idempotency_key=key,
                request_sha256=digest,
                created_at_ns=1,
            )
        )
        receipt = module.DurableControlReceipt(
            capability_id="operations.control",
            principal_id="capsule/cli59-owner",
            idempotency_key=key,
            request_sha256=digest,
            action="cancel",
            target_kind="operation",
            target_id="operation-1",
            source_authority="cli59.source",
            outcome="accepted",
            result_state="cancelled",
            source_revision=1,
            recorded_at_ns=2,
        )
        self.assertEqual(store.complete(receipt), receipt)
        return receipt

    @_as_failure
    def test_healthy_new_store_opens(self) -> None:
        module, _ = self._opener()
        store = self._open()
        self.assertIsInstance(store, getattr(module, CLASS_NAME))
        self._round_trip(store, "cli59-new")
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])
        if os.name != "nt":
            self.assertEqual(self.database.stat().st_mode & 0o777, 0o600)

    @_as_failure
    def test_healthy_saved_store_reopens_without_rewriting(self) -> None:
        module, _ = self._opener()
        receipt = self._round_trip(self._healthy_store(), "cli59-saved")
        before = self.database.read_bytes()
        store = self._open()
        self.assertIsInstance(store, getattr(module, CLASS_NAME))
        self.assertEqual(self.database.read_bytes(), before)
        # The saved store already reads DELETE, so no write-locking journal-mode switch was run.
        self.assertFalse(
            [s for s in self.statements if "journal_mode=" in s.replace(" ", "").lower()], self.statements
        )
        replay = store.prepare(
            capability_id="operations.control",
            principal_id="capsule/cli59-owner",
            idempotency_key="cli59-saved",
            request_sha256="a" * 64,
            created_at_ns=3,
        )
        self.assertEqual(replay, receipt)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_valid_delete_mode_store_passes_the_journal_mode_check_and_opens(self) -> None:
        module, _ = self._opener()
        first = getattr(module, CLASS_NAME)(self.database)
        receipt = self._round_trip(first, "cli59-delete")
        del first
        self.assertGreater(self.database.stat().st_size, 0)
        self.assertEqual(self._sidecars(), [])
        self.assertEqual(self.database.read_bytes()[18:20], b"\x01\x01")
        self.assertEqual(self._journal_mode(), "delete")
        store = self._open()
        self.assertIsInstance(store, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(self._events(), [])
        # The saved store was checked read-only first, and its journal mode was only read.
        self.assertIn("immutable=1", str(self.connects[0]))
        self.assertIn("PRAGMA journal_mode", self.statements)
        self.assertFalse(
            [s for s in self.statements if "journal_mode=" in s.replace(" ", "").lower()], self.statements
        )
        replay = store.prepare(
            capability_id="operations.control",
            principal_id="capsule/cli59-owner",
            idempotency_key="cli59-delete",
            request_sha256="a" * 64,
            created_at_ns=3,
        )
        self.assertEqual(replay, receipt)
        self._round_trip(store, "cli59-delete-after")
        self.assertEqual(self._journal_mode(), "delete")
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_healthy_saved_store_with_existing_journal_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        # A cold (zero-length) journal beside a healthy store is checked on a private copy.
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(b"")
        store = self._open()
        self.assertIsInstance(store, getattr(module, CLASS_NAME), self._events())
        self._round_trip(store, "cli59-journal")
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])

    @_as_failure
    def test_receipt_commit_between_journal_discovery_and_copy_keeps_store_available(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        journal = self.directory / f"{DATABASE_NAME}-journal"
        journal.write_bytes(b"")
        commits: list[bool] = []

        def copy_after_a_commit(source, destination, *args, **kwargs):
            # The preflight already found the journal; a receipt writer commits before the journal
            # copy opens it, and SQLite deletes the journal as that commit completes.
            if str(source).endswith("-journal") and not commits:
                writer = _REAL_CONNECT(self.database, timeout=5.0, isolation_level=None)
                try:
                    writer.execute("BEGIN IMMEDIATE")
                    writer.execute(
                        "INSERT INTO control_receipts(capability_id,principal_id,idempotency_key,"
                        "request_sha256,state,created_at_ns) VALUES(?,?,?,?,'pending',1)",
                        ("operations.control", "capsule/cli59-writer", "cli59-race", "b" * 64),
                    )
                    writer.execute("COMMIT")
                finally:
                    writer.close()
                commits.append(journal.exists())
            return _REAL_COPYFILE(source, destination, *args, **kwargs)

        with mock.patch.object(module.shutil, "copyfile", copy_after_a_commit):
            store = self._open()
        self.assertEqual(commits, [False], "the writer did not commit and remove the journal mid-check")
        self.assertIsInstance(store, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])
        self.assertEqual(self._leftovers(), [])
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM control_receipts WHERE idempotency_key='cli59-race'"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1, "the concurrent writer's commit was lost")
        self._round_trip(store, "cli59-after-race")

    # Bindings without a store -------------------------------------------------------------------------

    @_as_failure
    def test_bindings_without_a_store_are_unavailable(self) -> None:
        bindings = self._bindings(None)
        self.assertEqual(sorted(bindings), list(CONTROL_IDS))
        payloads = {
            "operations.control": {"action": "cancel", "operation_id": "operation-1", "idempotency_key": "k-1"},
            "resources.control": {
                "action": "release", "lease_id": "lease-1", "fencing_token": 1, "owner_instance_id": OWNER,
                "operation_id": "operation-1", "reason": "cli59", "idempotency_key": "k-2",
            },
        }
        for capability_id in CONTROL_IDS:
            status = bindings[capability_id].status_provider()
            self.assertEqual(
                (status.capability_id, status.availability, status.lifecycle_state,
                 status.confidence_grade, status.accepts_requests),
                (capability_id, "unavailable", "degraded", "blocked", False),
            )
            self.assertIn("control receipt store", status.reason)
            self.assertEqual(status.instance_ids, (OWNER,))
            with self.assertRaises(ApplicationServiceError) as raised:
                bindings[capability_id].handler(_context(), payloads[capability_id])
            self.assertEqual(raised.exception.code, EVENT)
            self.assertEqual(raised.exception.status, 503)

    @_as_failure
    def test_registry_answers_capability_unavailable_and_omits_controls(self) -> None:
        registry = build_application_service_registry(tuple(self._bindings(None).values()))
        for capability_id in CONTROL_IDS:
            result = registry.invoke(capability_id, _context(), {"action": "cancel"})
            self.assertEqual(result.error_code, "capability.unavailable")
            self.assertEqual(result.status, 503)
            self.assertIsNone(result.result)
        available = {entry["capability_id"] for entry in registry.catalog(include_unavailable=False)["capabilities"]}
        for capability_id in CONTROL_IDS:
            self.assertNotIn(capability_id, available)
        everything = {entry["capability_id"]: entry["status"]
                      for entry in registry.catalog(include_unavailable=True)["capabilities"]}
        for capability_id in CONTROL_IDS:
            status = everything[capability_id]
            self.assertEqual(
                (status["availability"], status["lifecycle_state"], status["confidence_grade"],
                 status["accepts_requests"]),
                ("unavailable", "degraded", "blocked", False),
            )

    @_as_failure
    def test_bindings_with_a_store_are_unchanged_and_invalid_stores_refused(self) -> None:
        module = self._module()
        bindings = self._bindings(self._healthy_store())
        self.assertEqual(bindings["operations.control"].actions, module.OPERATION_CONTROL_ACTIONS)
        self.assertEqual(bindings["resources.control"].actions, module.RESOURCE_CONTROL_ACTIONS)
        for capability_id in CONTROL_IDS:
            status = bindings[capability_id].status_provider()
            self.assertEqual(
                (status.availability, status.lifecycle_state, status.confidence_grade, status.accepts_requests),
                ("available", "ready", "qualified_with_limits", True),
            )
        with self.assertRaises(TypeError) as raised:
            module.build_control_application_service_bindings(
                ProductOperationProjectionDirectory(),
                (module.OperationControlAdapter("cli59.source", lambda context, operation_id: {}),),
                None,
                owner_instance_id=OWNER,
                receipt_store=object(),
            )
        self.assertEqual(str(raised.exception), "receipt_store must be a DurableControlReceiptStore or null")

    # cli.py wiring ------------------------------------------------------------------------------------

    def test_cli_opens_the_control_store_through_the_open_helper(self) -> None:
        raw = CLI_PATH.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "cli.py line endings changed")
        tree = ast.parse(raw.decode("utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == "control_application_services"
                and node.level == 1
            ):
                imported.update(alias.name for alias in node.names)
        self.assertIn(CLASS_NAME, imported)
        self.assertIn(HELPER_NAME, imported)
        helper_calls = []
        direct = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == HELPER_NAME:
                    helper_calls.append(node)
                elif node.func.id == CLASS_NAME:
                    direct += 1
        self.assertEqual(direct, 0, "cli.py still constructs DurableControlReceiptStore directly")
        self.assertEqual(len(helper_calls), 1)
        keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in helper_calls[0].keywords}
        self.assertEqual(keywords, {"operation_log": "composition.operation_log"})
        self.assertEqual(
            ast.unparse(helper_calls[0].args[0]),
            "composition.state_root / 'controls' / 'control-receipts.sqlite3'",
        )


def test_cli59_control_receipt_store_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli59ControlReceiptStoreStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
