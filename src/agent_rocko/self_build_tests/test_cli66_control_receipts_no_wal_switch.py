"""CLI66: DurableControlReceiptStore._connection() never switches a store's journal mode.

The control receipt store only runs in DELETE journal mode. The start check (CLI59) refuses a saved
store in any other mode with reads only, but _connection() itself used to run
``PRAGMA journal_mode=DELETE`` whenever the mode it read was not DELETE. A store that another process
moved to WAL after the start check (between _preflight_existing() and the first connection inside
_initialize(), or at any later prepare()/complete()) was therefore silently rewritten.

_connection() now only reads the journal mode and raises ControlReceiptIntegrityError (a
ControlApplicationServiceError) with "DELETE journal mode" when it is not DELETE, leaving the file in
WAL mode. A brand-new file still starts in DELETE mode without any journal-mode write, and
open_control_receipt_store() turns the start-up race into a degraded controls.store_unavailable note
and None.

Fixtures are real SQLite files in a temporary directory. No network, no sleeps.
"""

from __future__ import annotations

import functools
import importlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import log_failure_note as note
from agent_rocko.operation_debug_log import OperationDebugLog

MODULE_NAME = "agent_rocko.control_application_services"
DATABASE_NAME = "control-receipts.sqlite3"
EVENT = "controls.store_unavailable"
MESSAGE = "DELETE journal mode"
CAPABILITY = "operations.control"
PRINCIPAL = "capsule/cli66-owner"
DIGEST = "a" * 64
CLASS_TEST_COUNT = 5
_REAL_CONNECT = sqlite3.connect


def _as_failure(test):
    """An unexpected error in the code under test is this regression's failure, never a test error."""

    @functools.wraps(test)
    def run(self):
        try:
            test(self)
        except (AssertionError, unittest.SkipTest):
            raise
        except Exception as exc:  # noqa: BLE001 - reported as the test's failure
            raise AssertionError(f"unexpected {type(exc).__name__}: {exc}") from exc

    return run


class TestCli66ControlReceiptsNoWalSwitch(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.directory = self.root / "state" / "controls"
        self.directory.mkdir(parents=True, mode=0o700)
        self.database = self.directory / DATABASE_NAME
        self.module = importlib.import_module(MODULE_NAME)
        self.statements: list[str] = []
        with note._lock:
            # Each test expects its own note; the minute-long repeat guard is process-wide.
            note._places.clear()
            note._codes.clear()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------------

    def _traced(self):
        """Patch the module's sqlite3.connect so every statement it runs is recorded."""
        statements = self.statements

        def traced_connect(*args, **kwargs):
            connection = _REAL_CONNECT(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        return mock.patch.object(self.module.sqlite3, "connect", traced_connect)

    def _journal_writes(self) -> list[str]:
        return [s for s in self.statements if "journal_mode=" in s.replace(" ", "").lower()]

    def _journal_mode(self) -> str:
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            return str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        finally:
            connection.close()

    def _header_versions(self) -> bytes:
        return self.database.read_bytes()[18:20]

    def _switch_to_wal(self) -> None:
        """Another process moves the store to WAL mode through its own connection."""
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        finally:
            connection.close()
        self.assertEqual(self._header_versions(), b"\x02\x02")

    def _assert_still_wal(self) -> None:
        self.assertEqual(self._header_versions(), b"\x02\x02", "the WAL header was rewritten to DELETE")
        self.assertEqual(self._journal_mode(), "wal", "the store was switched out of WAL mode")

    def _prepare(self, store, key: str):
        return store.prepare(
            capability_id=CAPABILITY,
            principal_id=PRINCIPAL,
            idempotency_key=key,
            request_sha256=DIGEST,
            created_at_ns=1,
        )

    def _receipt(self, key: str):
        return self.module.DurableControlReceipt(
            capability_id=CAPABILITY,
            principal_id=PRINCIPAL,
            idempotency_key=key,
            request_sha256=DIGEST,
            action="cancel",
            target_kind="operation",
            target_id="operation-1",
            source_authority="cli66.source",
            outcome="accepted",
            result_state="cancelled",
            source_revision=1,
            recorded_at_ns=2,
        )

    def _assert_delete_mode_refusal(self, error: BaseException) -> None:
        self.assertIsInstance(error, self.module.ControlReceiptIntegrityError)
        self.assertIsInstance(error, self.module.ControlApplicationServiceError)
        self.assertIn(MESSAGE, str(error))

    def _racing_preflight(self, switched: list[bool]):
        original = self.module.DurableControlReceiptStore._preflight_existing
        test = self

        def preflight_then_switch(store) -> None:
            original(store)
            # The saved store passed the read-only start check; another process now moves it to WAL
            # before _initialize() opens its first store connection.
            test._switch_to_wal()
            switched.append(True)

        return preflight_then_switch

    # Tests --------------------------------------------------------------------------------------------

    def test_integrity_error_is_a_control_service_error(self) -> None:
        self.assertTrue(
            issubclass(self.module.ControlReceiptIntegrityError, self.module.ControlApplicationServiceError)
        )

    @_as_failure
    def test_fresh_store_opens_in_delete_mode_without_a_journal_mode_write(self) -> None:
        self.assertFalse(self.database.exists())
        with self._traced():
            store = self.module.DurableControlReceiptStore(self.database)
            self.assertIsNone(self._prepare(store, "cli66-fresh"))
            receipt = self._receipt("cli66-fresh")
            self.assertEqual(store.complete(receipt), receipt)
            self.assertEqual(self._prepare(store, "cli66-fresh"), receipt)
        self.assertIn("PRAGMA journal_mode", self.statements)
        self.assertEqual(self._journal_writes(), [], "a journal-mode switch was written")
        self.assertEqual(self._journal_mode(), "delete")
        self.assertEqual(self._header_versions(), b"\x01\x01")
        reopened = self.module.DurableControlReceiptStore(self.database)
        self.assertEqual(self._prepare(reopened, "cli66-fresh"), receipt)

    @_as_failure
    def test_store_switched_to_wal_after_start_is_refused_not_rewritten(self) -> None:
        store = self.module.DurableControlReceiptStore(self.database)
        receipt = self._receipt("cli66-runtime")
        self.assertIsNone(self._prepare(store, "cli66-runtime"))
        self.assertEqual(store.complete(receipt), receipt)
        self._switch_to_wal()
        with self._traced():
            with self.assertRaises(self.module.ControlApplicationServiceError) as raised:
                self._prepare(store, "cli66-runtime-next")
        self._assert_delete_mode_refusal(raised.exception)
        self.assertEqual(self._journal_writes(), [], "a journal-mode switch was written")
        self._assert_still_wal()
        with self.assertRaises(self.module.ControlReceiptIntegrityError):
            store.complete(receipt)
        self._assert_still_wal()
        # The saved receipt is still there, untouched by the refused connections.
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM control_receipts WHERE idempotency_key='cli66-runtime'"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)

    @_as_failure
    def test_wal_switch_between_preflight_and_first_connection_fails_initialization(self) -> None:
        self.module.DurableControlReceiptStore(self.database)
        self.assertGreater(self.database.stat().st_size, 0)
        self.assertEqual(self._journal_mode(), "delete")
        switched: list[bool] = []
        racing = self._racing_preflight(switched)

        class _RacingStore(self.module.DurableControlReceiptStore):
            def _preflight_existing(self) -> None:
                racing(self)

        with self._traced():
            with self.assertRaises(self.module.ControlApplicationServiceError) as raised:
                _RacingStore(self.database)
        self.assertEqual(switched, [True], "the start check did not run before the race")
        self._assert_delete_mode_refusal(raised.exception)
        self.assertEqual(self._journal_writes(), [], "a journal-mode switch was written")
        self._assert_still_wal()

    @_as_failure
    def test_open_helper_degrades_cleanly_on_the_start_race(self) -> None:
        self.module.DurableControlReceiptStore(self.database)
        log = OperationDebugLog(self.root / "logs")
        switched: list[bool] = []
        with mock.patch.object(
            self.module.DurableControlReceiptStore,
            "_preflight_existing",
            self._racing_preflight(switched),
        ):
            with self._traced():
                store = self.module.open_control_receipt_store(self.database, operation_log=log)
        self.assertEqual(switched, [True], "the start check did not run before the race")
        self.assertIsNone(store, "the store opened after being rewritten out of WAL mode")
        self.assertTrue(self.database.is_file(), "the store was deleted")
        self.assertEqual(self._journal_writes(), [], "a journal-mode switch was written")
        self._assert_still_wal()
        events = [dict(row) for row in log.tail(limit=50, event_type=EVENT)]
        self.assertEqual(len(events), 1, events)
        self.assertEqual(events[0].get("outcome"), "degraded", events[0])
        self.assertEqual(events[0].get("component"), "controls", events[0])
        self.assertEqual(events[0]["details"]["failure"]["code"], EVENT)


def test_cli66_control_receipts_no_wal_switch():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli66ControlReceiptsNoWalSwitch)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
