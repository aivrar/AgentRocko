"""CLI57: a saved inference-team adoption store that cannot be opened never stops Agent Rocko starting.

open_inference_team_adoption_authority (inference_team_adoption.py) returns None for an adoption store
that fails to open, notes models.team_adoption.store_unavailable (outcome "degraded", component
"models.team_adoption") to the operation log it is given, and never deletes or changes the store.

InferenceTeamAdoptionAuthority._initialize() checks an existing store before any connection that could
write to it is opened: through an immutable read-only SQLite URI, or, when a -journal/-wal file already
exists, on a private copy. The checks are PRAGMA integrity_check(1), that inference_team_adoptions is a
real table (not a view), and its complete ordered column list from PRAGMA table_xinfo (which, unlike
table_info, includes generated columns). A store that fails them stays byte-for-byte as saved and no
-wal/-shm/-journal file is created, not even transiently while a connection is open.

Sidecar discovery, the checks and initialization run under the cross-process lock that apply and
release hold for their writes, so startup waits for an in-flight adoption write and then opens the
healthy store instead of racing its rollback journal.

cli.py starts the authority through open_inference_team_adoption_authority with
composition.operation_log. Fixtures are real SQLite files in a temporary directory. No network.
"""

from __future__ import annotations

import ast
import functools
import importlib
import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import log_failure_note as note
from agent_rocko.operation_debug_log import OperationDebugLog

EVENT = "models.team_adoption.store_unavailable"
SIDECARS = ("-wal", "-shm", "-journal")
DATABASE_NAME = "team-adoptions.sqlite3"
LOCK_NAME = "team-adoptions.lock"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
MODULE_NAME = "agent_rocko.inference_team_adoption"
HELPER_NAME = "open_inference_team_adoption_authority"
CLASS_TEST_COUNT = 11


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


class _Fabric:
    """The inference-team graph plane, never reached while a store is opened."""

    def snapshot(self, *args, **kwargs):
        return {"capsules": [], "teams": []}

    def create_capsule(self, *args, **kwargs):
        raise AssertionError("create_capsule must not run at startup")

    def transition_capsule(self, *args, **kwargs):
        raise AssertionError("transition_capsule must not run at startup")

    def create_team(self, *args, **kwargs):
        raise AssertionError("create_team must not run at startup")

    def delete_team(self, *args, **kwargs):
        raise AssertionError("delete_team must not run at startup")


class TestCli57InferenceTeamAdoptionStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.directory = self.root / "inference-fleet"
        self.directory.mkdir(mode=0o700)
        self.database = self.directory / DATABASE_NAME
        self.log = OperationDebugLog(self.root / "logs")
        self.connects: list[object] = []
        self.open_listings: list[list[str]] = []
        with note._lock:
            # Each test expects its own note; the minute-long repeat guard is process-wide.
            note._places.clear()
            note._codes.clear()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------------

    def _sqlite(self, statements: str, *, journal_mode: str = "delete") -> None:
        connection = sqlite3.connect(self.database, isolation_level=None)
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
            return opener(self.directory, fabric=_Fabric(), operation_log=self.log)

    def _events(self) -> list:
        return [
            dict(row)
            for row in self.log.tail(limit=50, event_type=EVENT)
        ]

    def _assert_unavailable_and_untouched(self, *, extra_files: dict[str, bytes] | None = None) -> None:
        extra_files = extra_files or {}
        before = self.database.read_bytes()
        names_before = sorted(os.listdir(self.directory))
        authority = self._open()
        self.assertIsNone(authority)
        self.assertEqual(self.database.read_bytes(), before, "the saved adoption store was modified")
        for name, content in extra_files.items():
            self.assertEqual((self.directory / name).read_bytes(), content, f"{name} was modified")
        self.assertEqual(
            [name for name in self._sidecars() if name not in extra_files],
            [],
            "a -wal/-shm/-journal file was created",
        )
        # The only new entry allowed is the writers' lock file that startup now waits on.
        names_after = sorted(os.listdir(self.directory))
        self.assertEqual(
            [name for name in names_after if name != LOCK_NAME],
            [name for name in names_before if name != LOCK_NAME],
        )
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
        self.assertEqual(event.get("component"), "models.team_adoption", event)
        self.assertEqual(event.get("level"), "WARNING", event)
        self.assertEqual(event["details"]["failure"]["code"], EVENT)

    def _healthy_store(self):
        module = importlib.import_module(MODULE_NAME)
        authority = module.InferenceTeamAdoptionAuthority(self.directory, fabric=_Fabric())
        self.assertEqual(self._sidecars(), [])
        return authority

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite adoption store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_delete_mode_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_wal_mode_store_without_sidecars_is_left_untouched(self) -> None:
        self._sqlite(
            "CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');",
            journal_mode="wal",
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_damaged_page_store_is_left_untouched(self) -> None:
        self._healthy_store()
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name='inference_team_adoptions'"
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
    def test_view_named_like_the_table_is_rejected(self) -> None:
        self._sqlite(
            "CREATE VIEW inference_team_adoptions AS SELECT "
            "'a' AS adoption_id, 'k' AS apply_idempotency_key, x'00' AS record_json, 1 AS updated_at_ns;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_generated_extra_column_is_rejected(self) -> None:
        self._sqlite(
            "CREATE TABLE inference_team_adoptions("
            "adoption_id TEXT PRIMARY KEY, apply_idempotency_key TEXT NOT NULL UNIQUE, "
            "record_json BLOB NOT NULL, updated_at_ns INTEGER NOT NULL, "
            "shadow TEXT GENERATED ALWAYS AS (adoption_id || 'x') VIRTUAL);"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_store_with_existing_journal_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        journal = b"\x00" * 512
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(journal)
        self._assert_unavailable_and_untouched(extra_files={f"{DATABASE_NAME}-journal": journal})
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(".team-adoptions-preflight-")]
        self.assertEqual(leftovers, [])

    # Healthy stores keep working ----------------------------------------------------------------------

    @_as_failure
    def test_healthy_new_store_opens(self) -> None:
        module, _ = self._opener()
        authority = self._open()
        self.assertIsInstance(authority, module.InferenceTeamAdoptionAuthority)
        report = authority.integrity_check()
        self.assertEqual(report["adoption_count"], 0)
        self.assertTrue(report["clean"])
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.database.stat().st_mode), 0o600)

    @_as_failure
    def test_healthy_saved_store_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        before = self.database.read_bytes()
        authority = self._open()
        self.assertIsInstance(authority, module.InferenceTeamAdoptionAuthority)
        self.assertEqual(authority.integrity_check()["adoption_count"], 0)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(self._events(), [])

    @_as_failure
    def test_startup_waits_for_an_in_flight_adoption_write(self) -> None:
        if os.name == "nt":
            self.skipTest("the POSIX flock writer lock is coordinated here")
        module, opener = self._opener()
        writer = self._healthy_store()
        journal = self.directory / f"{DATABASE_NAME}-journal"
        outcome: dict[str, object] = {}
        entered = threading.Event()

        def start() -> None:
            entered.set()
            try:
                outcome["authority"] = opener(self.directory, fabric=_Fabric(), operation_log=self.log)
            except BaseException as exc:  # noqa: BLE001 - surfaced by the main thread
                outcome["error"] = exc

        thread = threading.Thread(target=start, name="cli57-startup", daemon=True)
        # Exactly what apply and release hold around their writes.
        with writer._process_lock():
            connection = sqlite3.connect(self.database, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "INSERT INTO inference_team_adoptions VALUES ('in-flight','in-flight-key',x'7b7d',1)"
                )
                connection.execute("DELETE FROM inference_team_adoptions WHERE adoption_id='in-flight'")
                self.assertTrue(journal.exists(), "the in-flight write has no rollback journal")
                thread.start()
                self.assertTrue(entered.wait(10))
                thread.join(0.5)
                self.assertTrue(
                    thread.is_alive(),
                    f"startup ran while an adoption write held the writers' lock: {outcome}",
                )
                # The writer commits; SQLite removes its journal while startup is still waiting.
                connection.execute("COMMIT")
            finally:
                connection.close()
            self.assertFalse(journal.exists())
        thread.join(30)
        self.assertFalse(thread.is_alive(), "startup never finished after the write committed")
        self.assertNotIn("error", outcome, outcome)
        authority = outcome.get("authority")
        self.assertIsInstance(authority, module.InferenceTeamAdoptionAuthority, self._events())
        report = authority.integrity_check()
        self.assertTrue(report["clean"], report)
        self.assertEqual(report["adoption_count"], 0)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    # cli.py wiring ------------------------------------------------------------------------------------

    def test_cli_starts_adoption_through_the_open_helper(self) -> None:
        source = CLI_PATH.read_bytes().decode("utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "inference_team_adoption" and node.level == 1:
                imported.update(alias.name for alias in node.names)
        self.assertIn("InferenceTeamAdoptionAuthority", imported)
        self.assertIn(HELPER_NAME, imported)
        calls = {"helper": [], "direct": 0}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == HELPER_NAME:
                    calls["helper"].append(node)
                elif node.func.id == "InferenceTeamAdoptionAuthority":
                    calls["direct"] += 1
        self.assertEqual(calls["direct"], 0, "cli.py still constructs InferenceTeamAdoptionAuthority directly")
        self.assertEqual(len(calls["helper"]), 1)
        keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in calls["helper"][0].keywords}
        self.assertEqual(keywords.get("operation_log"), "composition.operation_log")
        self.assertEqual(keywords.get("fabric"), "orchestrator_fabric")
        self.assertIn("routing_policy", keywords)
        self.assertEqual(
            ast.unparse(calls["helper"][0].args[0]), "composition.state_root / 'inference-fleet'"
        )


def test_cli57_inference_team_adoption_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli57InferenceTeamAdoptionStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
