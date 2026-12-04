"""CLI60: a saved workspace experiment store that cannot be opened never stops Agent Rocko starting.

open_workspace_experiment_authority (workspace_experiments.py) returns None for a
workspace-experiments store that fails to open, notes workspaces.store_unavailable (outcome
"degraded", component "workspace-experiments") to the operation log it is given, and never deletes or
changes the store.

WorkspaceExperimentAuthority._initialize() checks an existing store before any connection that could
write to it is opened: through an immutable read-only SQLite URI, or, when a -journal/-wal file already
exists, on a private copy. The checks are PRAGMA integrity_check(1), that the three core tables are real
tables (not views) with their complete ordered PRAGMA table_xinfo columns, that any of the three later
tables present is checked the same way, and the saved store schema_version. A store that fails them
stays byte-for-byte as saved and no -wal/-shm/-journal file is created.

build_workspace_experiment_application_service_bindings(None) reports both workspaces capabilities
unavailable; a direct handler call fails with workspaces.store_unavailable (503); through
ApplicationServiceRegistry the shared preflight answers capability.unavailable (503).

cli.py starts the authority through open_workspace_experiment_authority and builds the workspace
native runner and reviewed Git publication only when it opened. Real SQLite files in a temporary
directory; no network.
"""

from __future__ import annotations

import ast
import functools
import importlib
import os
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
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore

EVENT = "workspaces.store_unavailable"
COMPONENT = "workspace-experiments"
WORKSPACE_IDS = ("workspaces.manage", "workspaces.read")
SIDECARS = ("-wal", "-shm", "-journal")
DATABASE_NAME = "workspace-experiments.sqlite3"
PREFLIGHT_PREFIX = ".workspace-experiments-preflight-"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
MODULE_NAME = "agent_rocko.workspace_experiments"
SERVICES_MODULE = "agent_rocko.workspace_experiment_application_services"
HELPER_NAME = "open_workspace_experiment_authority"
CLASS_NAME = "WorkspaceExperimentAuthority"
CLASS_TEST_COUNT = 25
OPTIONAL_TABLES = ("workspace_session_bindings", "workspace_session_releases", "workspace_command_runs")

META_SQL = (
    "CREATE TABLE workspace_experiment_meta("
    "singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
    "schema_version INTEGER NOT NULL,revision INTEGER NOT NULL) STRICT;"
)
SNAPSHOTS_SQL = (
    "CREATE TABLE workspace_experiment_snapshots("
    "snapshot_id TEXT PRIMARY KEY,snapshot_kind TEXT NOT NULL,"
    "snapshot_sha256 TEXT NOT NULL,base_checkpoint_id TEXT,"
    "created_by TEXT NOT NULL,created_at_ns INTEGER NOT NULL,"
    "manifest_json BLOB NOT NULL,manifest_sha256 TEXT NOT NULL,"
    "revision INTEGER NOT NULL,"
    "CHECK(snapshot_kind IN ('checkpoint','promotion_candidate'))) STRICT;"
)
REVIEWS_SQL = (
    "CREATE TABLE workspace_experiment_reviews("
    "review_id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL UNIQUE,"
    "reviewer_id TEXT NOT NULL,decision TEXT NOT NULL,"
    "reviewed_at_ns INTEGER NOT NULL,review_json BLOB NOT NULL,"
    "review_sha256 TEXT NOT NULL,revision INTEGER NOT NULL,"
    "FOREIGN KEY(candidate_id) REFERENCES workspace_experiment_snapshots(snapshot_id),"
    "CHECK(decision IN ('approved','rejected'))) STRICT;"
)
CORE_SQL = META_SQL + SNAPSHOTS_SQL + REVIEWS_SQL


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


def _context():
    return ApplicationServiceContext(
        request_id="cli60-" + uuid.uuid4().hex[:8],
        principal=ApplicationPrincipal.internal("capsule/cli60-owner", ()),
    )


class TestCli60WorkspaceExperimentsStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "kept.txt").write_text("kept\n", encoding="utf-8")
        self.directory = self.root / "state" / "workspaces"
        self.directory.mkdir(parents=True)
        self.database = self.directory / DATABASE_NAME
        self.log = OperationDebugLog(self.root / "logs")
        self.artifacts = ProductArtifactStore(self.root / "artifacts")
        self.connects: list[object] = []
        self.open_listings: list[list[str]] = []
        with note._lock:
            # Each test expects its own note; the minute-long repeat guard is process-wide.
            note._places.clear()
            note._codes.clear()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------------

    def _sqlite(self, statements: str) -> None:
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            connection.executescript(statements)
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])

    def _sidecars(self) -> list[str]:
        return [name for name in sorted(os.listdir(self.directory)) if name.endswith(SIDECARS)]

    def _tables(self) -> set[str]:
        connection = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            connection.close()

    def _opener(self):
        module = importlib.import_module(MODULE_NAME)
        opener = getattr(module, HELPER_NAME, None)
        self.assertIsNotNone(opener, f"{MODULE_NAME}.{HELPER_NAME} is missing")
        self.assertTrue(callable(opener))
        self.assertIn(HELPER_NAME, getattr(module, "__all__", ()))
        return module, opener

    def _open(self):
        module, opener = self._opener()
        real_connect = sqlite3.connect
        directory = self.directory
        listings = self.open_listings

        class _Watched(sqlite3.Connection):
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
            return real_connect(database, *args, **kwargs)

        with mock.patch.object(module.sqlite3, "connect", watched_connect):
            return opener(
                self.database,
                workspace_root=self.workspace,
                artifact_store=self.artifacts,
                operation_log=self.log,
            )

    def _events(self) -> list:
        return [dict(row) for row in self.log.tail(limit=50, event_type=EVENT)]

    def _assert_unavailable_and_untouched(self, *, extra_files: dict[str, bytes] | None = None) -> None:
        extra_files = extra_files or {}
        before = self.database.read_bytes()
        names_before = sorted(os.listdir(self.directory))
        authority = self._open()
        self.assertIsNone(authority)
        self.assertEqual(self.database.read_bytes(), before, "the saved workspace experiment store was modified")
        for name, content in extra_files.items():
            self.assertEqual((self.directory / name).read_bytes(), content, f"{name} was modified")
        self.assertEqual(
            [name for name in self._sidecars() if name not in extra_files],
            [],
            "a -wal/-shm/-journal file was created",
        )
        self.assertEqual(sorted(os.listdir(self.directory)), names_before)
        self.assertTrue(self.connects, "the opener's SQLite connections were not observed")
        if not extra_files:
            for listing in self.open_listings:
                self.assertEqual(listing, [], "a sidecar existed while a store connection was open")
            for target in self.connects:
                self.assertIsInstance(target, str)
                self.assertIn("immutable=1", target, "the saved store was opened writable")
        events = self._events()
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.get("outcome"), "degraded", event)
        self.assertEqual(event.get("component"), COMPONENT, event)
        self.assertEqual(event["details"]["failure"]["code"], EVENT)

    def _healthy_store(self):
        module = importlib.import_module(MODULE_NAME)
        authority = getattr(module, CLASS_NAME)(
            self.database, workspace_root=self.workspace, artifact_store=self.artifacts
        )
        self.assertEqual(self._sidecars(), [])
        return authority

    def _bindings(self, authority):
        module = importlib.import_module(SERVICES_MODULE)
        try:
            return module.build_workspace_experiment_application_service_bindings(authority)
        except TypeError as exc:
            self.fail(f"bindings refused authority={authority!r}: {exc}")

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite workspace experiment store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unrelated_table_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_missing_core_table_is_rejected(self) -> None:
        self._sqlite(META_SQL + SNAPSHOTS_SQL + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_view_named_like_a_core_table_is_rejected(self) -> None:
        self._sqlite(
            META_SQL
            + SNAPSHOTS_SQL
            + "CREATE VIEW workspace_experiment_reviews AS SELECT 'r' AS review_id, 'c' AS candidate_id, "
            "'v' AS reviewer_id, 'approved' AS decision, 1 AS reviewed_at_ns, x'00' AS review_json, "
            "'s' AS review_sha256, 1 AS revision;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_generated_extra_column_is_rejected(self) -> None:
        self._sqlite(
            META_SQL
            + SNAPSHOTS_SQL
            + REVIEWS_SQL.replace(
                "FOREIGN KEY", "shadow TEXT GENERATED ALWAYS AS (review_id || 'x') VIRTUAL,FOREIGN KEY"
            ).replace(" STRICT;", ";")
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_optional_table_is_rejected(self) -> None:
        self._sqlite(
            CORE_SQL
            + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);"
            + "CREATE TABLE workspace_command_runs(run_id TEXT PRIMARY KEY,other TEXT) STRICT;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_upper_case_incompatible_optional_table_is_rejected(self) -> None:
        # SQLite table names are case-insensitive: CREATE TABLE IF NOT EXISTS workspace_command_runs
        # would keep this table, and command-history reads would then fail on experiment_id.
        self._sqlite(
            CORE_SQL
            + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);"
            + "CREATE TABLE WORKSPACE_COMMAND_RUNS(run_id TEXT PRIMARY KEY,other TEXT) STRICT;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_upper_case_incompatible_optional_table_with_existing_journal_is_left_untouched(self) -> None:
        self._sqlite(
            CORE_SQL
            + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);"
            + "CREATE TABLE WORKSPACE_COMMAND_RUNS(run_id TEXT PRIMARY KEY,other TEXT) STRICT;"
        )
        journal = b""
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(journal)
        self._assert_unavailable_and_untouched(extra_files={f"{DATABASE_NAME}-journal": journal})
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])

    @_as_failure
    def test_mixed_case_view_named_like_an_optional_table_is_rejected(self) -> None:
        self._sqlite(
            CORE_SQL
            + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);"
            + "CREATE VIEW Workspace_Session_Bindings AS SELECT 'c' AS capsule_id, 'e' AS experiment_id, "
            "'q' AS request_sha256, 'r' AS receipt_sha256, 'k' AS checkpoint_sha256, 'b' AS created_by;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_view_named_like_an_optional_table_is_rejected(self) -> None:
        self._sqlite(
            CORE_SQL
            + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);"
            + "CREATE VIEW workspace_session_releases AS SELECT 'c' AS capsule_id, 's' AS review_sha256, "
            "x'00' AS release_json;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unsupported_schema_version_is_rejected(self) -> None:
        self._sqlite(CORE_SQL + "INSERT INTO workspace_experiment_meta VALUES (1,99,0);")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_damaged_page_store_is_left_untouched(self) -> None:
        self._healthy_store()
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name='workspace_experiment_snapshots'"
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
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])

    # Healthy stores keep working ----------------------------------------------------------------------

    @_as_failure
    def test_healthy_new_store_opens(self) -> None:
        module, _ = self._opener()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME))
        self.assertTrue({"workspace_experiment_meta", *OPTIONAL_TABLES} <= self._tables())
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_empty_file_store_opens(self) -> None:
        module, _ = self._opener()
        self.database.write_bytes(b"")
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME))
        self.assertIn("workspace_experiment_reviews", self._tables())
        self.assertEqual(self._events(), [])

    @_as_failure
    def test_healthy_saved_store_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        before = self.database.read_bytes()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME))
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_core_only_store_is_upgraded(self) -> None:
        module, _ = self._opener()
        self._sqlite(CORE_SQL + "INSERT INTO workspace_experiment_meta VALUES (1,1,0);")
        self.assertFalse(set(OPTIONAL_TABLES) & self._tables())
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertTrue(set(OPTIONAL_TABLES) <= self._tables())
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_healthy_saved_store_with_existing_journal_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        # A cold (zero-length) journal beside a healthy store is checked on a private copy.
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(b"")
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(self._events(), [])
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])

    # Bindings -----------------------------------------------------------------------------------------

    @_as_failure
    def test_bindings_reject_a_non_authority(self) -> None:
        module = importlib.import_module(SERVICES_MODULE)
        with self.assertRaises(TypeError) as raised:
            module.build_workspace_experiment_application_service_bindings(object())
        self.assertEqual(str(raised.exception), "authority must be WorkspaceExperimentAuthority or null")

    @_as_failure
    def test_bindings_with_an_authority_stay_available(self) -> None:
        bindings = {binding.capability_id: binding for binding in self._bindings(self._healthy_store())}
        self.assertEqual(sorted(bindings), list(WORKSPACE_IDS))
        for capability_id in WORKSPACE_IDS:
            status = bindings[capability_id].status_provider()
            self.assertEqual((status.availability, status.lifecycle_state, status.confidence_grade,
                              status.accepts_requests), ("available", "ready", "verified", True))

    @_as_failure
    def test_direct_handlers_fail_closed_without_a_store(self) -> None:
        bindings = {binding.capability_id: binding for binding in self._bindings(None)}
        self.assertEqual(sorted(bindings), list(WORKSPACE_IDS))
        for capability_id, payload in (("workspaces.read", {"action": "experiments"}),
                                       ("workspaces.manage", {"action": "checkpoint_capture"})):
            status = bindings[capability_id].status_provider()
            self.assertEqual((status.capability_id, status.availability, status.lifecycle_state,
                              status.confidence_grade, status.accepts_requests),
                             (capability_id, "unavailable", "degraded", "blocked", False))
            self.assertIn("workspace experiment store", status.reason)
            with self.assertRaises(ApplicationServiceError) as raised:
                bindings[capability_id].handler(_context(), payload)
            self.assertEqual(raised.exception.code, EVENT)
            self.assertEqual(raised.exception.status, 503)

    @_as_failure
    def test_registry_answers_capability_unavailable(self) -> None:
        registry = build_application_service_registry(self._bindings(None))
        for capability_id in WORKSPACE_IDS:
            result = registry.invoke(capability_id, _context(), {"action": "experiments"})
            self.assertEqual(result.error_code, "capability.unavailable")
            self.assertEqual(result.status, 503)
            self.assertIsNone(result.result)

    @_as_failure
    def test_registry_catalog_reports_workspaces_unavailable(self) -> None:
        registry = build_application_service_registry(self._bindings(None))
        available = {entry["capability_id"] for entry in registry.catalog(include_unavailable=False)["capabilities"]}
        for capability_id in WORKSPACE_IDS:
            self.assertNotIn(capability_id, available)
        everything = {entry["capability_id"]: entry["status"]
                      for entry in registry.catalog(include_unavailable=True)["capabilities"]}
        for capability_id in WORKSPACE_IDS:
            status = everything[capability_id]
            self.assertEqual((status["availability"], status["lifecycle_state"],
                              status["confidence_grade"], status["accepts_requests"]),
                             ("unavailable", "degraded", "blocked", False))

    # cli.py wiring ------------------------------------------------------------------------------------

    @_as_failure
    def test_cli_opens_workspace_experiments_through_the_tolerant_opener(self) -> None:
        raw = CLI_PATH.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "cli.py line endings changed")
        tree = ast.parse(raw.decode("utf-8"))
        imported = {alias.name for node in ast.walk(tree)
                    if isinstance(node, ast.ImportFrom) and node.module == "workspace_experiments"
                    and node.level == 1 for alias in node.names}
        self.assertTrue({CLASS_NAME, HELPER_NAME} <= imported, imported)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertEqual([call for call in calls if call.func.id == CLASS_NAME], [],
                         "cli.py still constructs WorkspaceExperimentAuthority directly")
        openers = [call for call in calls if call.func.id == HELPER_NAME]
        self.assertEqual(len(openers), 1)
        keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in openers[0].keywords}
        self.assertEqual(keywords, {"workspace_root": "source_root", "artifact_store": "product_artifacts",
                                    "operation_log": "composition.operation_log"})
        self.assertEqual(ast.unparse(openers[0].args[0]),
                         "composition.state_root / 'workspaces' / 'workspace-experiments.sqlite3'")

    @_as_failure
    def test_cli_guards_dependents_on_workspace_experiments(self) -> None:
        tree = ast.parse(CLI_PATH.read_bytes().decode("utf-8"))
        expected = {
            "ResourceGovernedNativeProcessRunner":
                "workspace_experiments is not None and composition.resource_broker is not None",
            "open_git_publication_authority":
                "workspace_experiments is not None and source_git_root.is_dir() "
                "and (not source_git_root.is_symlink())",
        }
        for target, condition in expected.items():
            guards = []
            for statement in ast.walk(tree):
                if not isinstance(statement, ast.If):
                    continue
                for child in statement.body:
                    if (isinstance(child, ast.Assign) and isinstance(child.value, ast.Call)
                            and isinstance(child.value.func, ast.Name) and child.value.func.id == target
                            and any(isinstance(name, ast.Name) and name.id in
                                    ("workspace_native_runner", "git_publications") for name in child.targets)):
                        guards.append(ast.unparse(statement.test))
            self.assertEqual(guards, [condition], target)


def test_cli60_workspace_experiments_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli60WorkspaceExperimentsStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
