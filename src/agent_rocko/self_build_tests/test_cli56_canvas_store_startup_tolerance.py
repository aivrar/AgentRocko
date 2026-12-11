"""CLI56: a saved Canvas store that cannot be opened never stops Agent Rocko from starting.

open_canvas_authority (canvas_authority.py) returns None for a Canvas store that fails to open, notes
canvases.store_unavailable (outcome "degraded", component "canvases") to the operation log it is given,
and never deletes the store. CanvasAuthority._initialize() reads PRAGMA user_version, the schema and
PRAGMA integrity_check(1) before PRAGMA journal_mode=WAL and PRAGMA synchronous=FULL, so a store that
fails one of those pre-recovery checks (not SQLite, an incomplete schema, an unsupported version, a
damaged page) stays byte-for-byte as saved, with no -wal/-shm/-journal file created and neither pragma
run. Byte preservation is claimed only for those pre-recovery validation failures: a store that passes
them is switched to WAL and may have outbox recovery batches committed before a later failure.

With no authority, the Canvas bindings report unavailable/degraded/blocked and refuse requests: a direct
handler call fails with canvases.store_unavailable (503); through ApplicationServiceRegistry the shared
preflight answers capability.unavailable (503), and catalog(include_unavailable=False) omits Canvas.
cli.py starts Canvas through open_canvas_authority with composition.operation_log and starts the
Canvas preview runtime only when an authority exists.

Fixtures are real SQLite files in a temporary directory. No network.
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
from agent_rocko.product_artifacts import ProductArtifactStore

EVENT = "canvases.store_unavailable"
CANVAS_IDS = ("canvases.manage", "canvases.read")
SIDECARS = ("-wal", "-shm", "-journal")
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"


def _as_failure(test):
    """An unexpected error in the code under test is this regression's failure, never a test error."""

    @functools.wraps(test)
    def run(self):
        try:
            test(self)
        except AssertionError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as the test's failure
            raise AssertionError(f"unexpected {type(exc).__name__}: {exc}") from exc

    return run


class _Log:
    """Records the rows note_failure writes."""

    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _authority_module():
    return importlib.import_module("agent_rocko.canvas_authority")


def _bindings(authority):
    module = importlib.import_module("agent_rocko.canvas_application_services")
    return module.build_canvas_application_service_bindings(authority)


def _context():
    return ApplicationServiceContext(
        request_id="cli56-" + uuid.uuid4().hex[:8],
        principal=ApplicationPrincipal.internal("capsule/cli56-owner", ()),
    )


class TestCli56CanvasStoreStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.directory = self.root / "canvases"
        self.directory.mkdir(mode=0o700)
        self.database = self.directory / "canvases.sqlite3"
        self.log = _Log()
        self.statements: list[str] = []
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
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            connection.executescript(statements)
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])

    def _sidecars(self) -> list[str]:
        return [name for name in sorted(os.listdir(self.directory)) if name.endswith(SIDECARS)]

    def _open(self, **kwargs):
        module = _authority_module()
        opener = getattr(module, "open_canvas_authority", None)
        self.assertTrue(callable(opener), "canvas_authority.open_canvas_authority is missing")
        real_connect = sqlite3.connect
        self.statements = []

        def traced_connect(*args, **connect_kwargs):
            connection = real_connect(*args, **connect_kwargs)
            connection.set_trace_callback(self.statements.append)
            return connection

        # Records every SQL statement the opener runs, so the order of the store's pragmas is observable.
        with mock.patch.object(module.sqlite3, "connect", traced_connect):
            return opener(self.database, operation_log=self.log, **kwargs)

    def _pragmas(self, name: str) -> list[str]:
        return [statement for statement in self.statements if name in statement.replace(" ", "").lower()]

    def _assert_unavailable_and_untouched(self, **kwargs) -> None:
        before = self.database.read_bytes()
        authority = self._open(**kwargs)
        self.assertIsNone(authority)
        self.assertEqual(self.database.read_bytes(), before, "the saved Canvas store was modified")
        self.assertEqual(self._sidecars(), [], "a -wal/-shm/-journal file was created")
        self.assertEqual(sorted(os.listdir(self.directory)), ["canvases.sqlite3"])
        self.assertTrue(self.statements, "the opener's SQLite statements were not observed")
        self.assertEqual(self._pragmas("journal_mode"), [], "journal_mode ran before validation rejected the store")
        self.assertEqual(self._pragmas("synchronous"), [], "synchronous ran before validation rejected the store")
        rows = [row for row in self.log.rows if row.get("event_type") == EVENT]
        self.assertEqual(len(rows), 1, self.log.rows)
        self.assertEqual(rows[0]["outcome"], "degraded")
        self.assertEqual(rows[0]["component"], "canvases")
        self.assertEqual(rows[0]["level"], "WARNING")
        self.assertEqual(rows[0]["details"]["failure"]["code"], EVENT)
        self.assertIn("Canvas store", rows[0]["message"])

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite Canvas store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incomplete_v1_delete_mode_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE canvases (canvas_id TEXT PRIMARY KEY); PRAGMA user_version=1;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unversioned_non_empty_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unsupported_version_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE canvases (canvas_id TEXT PRIMARY KEY); PRAGMA user_version=7;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_damaged_outbox_rootpage_is_left_untouched_on_artifact_startup(self) -> None:
        module = _authority_module()
        module.CanvasAuthority(self.database)  # A complete current store, then saved in DELETE mode.
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0],
                             module.CANVAS_STORE_SCHEMA_VERSION)
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name='canvas_artifact_outbox'"
            ).fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])
        with open(self.database, "r+b") as handle:
            handle.seek((rootpage - 1) * page_size)
            handle.write(b"\xff" * page_size)
        artifacts = ProductArtifactStore(self.root / "artifacts")
        self._assert_unavailable_and_untouched(artifact_store=artifacts)

    @_as_failure
    def test_healthy_store_opens(self) -> None:
        module = _authority_module()
        artifacts = ProductArtifactStore(self.root / "artifacts")
        authority = self._open(artifact_store=artifacts)
        self.assertIsInstance(authority, module.CanvasAuthority)
        reopened = self._open(artifact_store=artifacts)
        self.assertIsInstance(reopened, module.CanvasAuthority)
        self.assertTrue(self._pragmas("journal_mode=wal"), "a validated store was not switched to WAL")
        self.assertTrue(self._pragmas("synchronous=full"), "a validated store lost synchronous=FULL")
        connection = sqlite3.connect(self.database)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            connection.close()
        self.assertEqual([row for row in self.log.rows if row.get("event_type") == EVENT], [])
        self.assertIn("open_canvas_authority", module.__all__)

    # Bindings -----------------------------------------------------------------------------------------

    @_as_failure
    def test_bindings_reject_a_non_authority(self) -> None:
        with self.assertRaises(TypeError):
            _bindings(object())

    @_as_failure
    def test_direct_handlers_fail_closed_without_a_store(self) -> None:
        bindings = {binding.capability_id: binding for binding in _bindings(None)}
        self.assertEqual(sorted(bindings), list(CANVAS_IDS))
        for capability_id, payload in (("canvases.read", {"action": "capabilities"}),
                                       ("canvases.read", {"action": "directory"}),
                                       ("canvases.manage", {"action": "create_current", "name": "x",
                                                            "command_id": "cli56-command"})):
            status = bindings[capability_id].status_provider()
            self.assertEqual((status.capability_id, status.availability, status.lifecycle_state,
                              status.confidence_grade, status.accepts_requests),
                             (capability_id, "unavailable", "degraded", "blocked", False))
            self.assertIn("Canvas store", status.reason)
            with self.assertRaises(ApplicationServiceError) as raised:
                bindings[capability_id].handler(_context(), payload)
            self.assertEqual(raised.exception.code, EVENT)
            self.assertEqual(raised.exception.status, 503)

    @_as_failure
    def test_registry_answers_capability_unavailable(self) -> None:
        registry = build_application_service_registry(_bindings(None))
        for capability_id, payload in (("canvases.read", {"action": "capabilities"}),
                                       ("canvases.read", {"action": "directory"}),
                                       ("canvases.manage", {"action": "directory"})):
            result = registry.invoke(capability_id, _context(), payload)
            self.assertEqual(result.error_code, "capability.unavailable")
            self.assertEqual(result.status, 503)
            self.assertIsNone(result.result)

    @_as_failure
    def test_registry_catalog_reports_canvas_unavailable(self) -> None:
        registry = build_application_service_registry(_bindings(None))
        available = {entry["capability_id"] for entry in registry.catalog(include_unavailable=False)["capabilities"]}
        for capability_id in CANVAS_IDS:
            self.assertNotIn(capability_id, available)
        everything = {entry["capability_id"]: entry["status"]
                      for entry in registry.catalog(include_unavailable=True)["capabilities"]}
        for capability_id in CANVAS_IDS:
            status = everything[capability_id]
            self.assertEqual((status["availability"], status["lifecycle_state"],
                              status["confidence_grade"], status["accepts_requests"]),
                             ("unavailable", "degraded", "blocked", False))

    # Startup wiring -----------------------------------------------------------------------------------

    def test_cli_opens_canvas_through_the_tolerant_opener(self) -> None:
        raw = CLI_PATH.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "cli.py line endings changed")
        tree = ast.parse(raw.decode("utf-8"))
        imported = {alias.name for node in ast.walk(tree)
                    if isinstance(node, ast.ImportFrom) and node.module == "canvas_authority" and node.level == 1
                    for alias in node.names}
        self.assertTrue({"CanvasAuthority", "open_canvas_authority"} <= imported, imported)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertEqual([call for call in calls if call.func.id == "CanvasAuthority"], [])
        openers = [call for call in calls if call.func.id == "open_canvas_authority"]
        self.assertEqual(len(openers), 1)
        keywords = {keyword.arg: keyword.value for keyword in openers[0].keywords}
        self.assertIn("operation_log", keywords)
        self.assertEqual(ast.unparse(keywords["operation_log"]), "composition.operation_log")
        guarded = [statement for statement in ast.walk(tree) if isinstance(statement, ast.If)
                   and any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                           and node.func.id == "CanvasPreviewRuntime"
                           for child in statement.body for node in ast.walk(child))]
        self.assertTrue(guarded, "CanvasPreviewRuntime is not started under a guard")
        self.assertEqual(ast.unparse(guarded[-1].test),
                         "canvas_authority is not None and browser_control_runtime is not None")


def test_cli56_canvas_store_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli56CanvasStoreStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == 11, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
