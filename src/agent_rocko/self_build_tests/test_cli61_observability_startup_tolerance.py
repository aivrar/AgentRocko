"""CLI61 (F8 P4): a saved observability store that cannot be opened never stops Agent Rocko starting.

open_observability_authority (observability.py) returns None for an observability.sqlite3 that fails to
open, notes observability.store_unavailable (outcome "degraded", component "observability") to the
operation log it is given, and never deletes or rewrites the store.

ObservabilityAuthority._initialize() checks an existing non-empty store before any connection that could
write to it (PRAGMA journal_mode=PERSIST, BEGIN IMMEDIATE, CREATE TABLE) is opened. Since Wave 5 (42cb0ba)
the place of that check depends on whether a sidecar is hot (_sidecar_is_hot):
- Cold: no -journal/-wal, an empty one, or a -journal whose whole 28-byte header is zero bytes (what PERSIST
  leaves after every clean commit). The saved store is read in place through ?mode=ro&immutable=1 without the
  whole-file quick_check; a clean, complete, supported store then also skips the schema/registration write
  transactions (no BEGIN IMMEDIATE, no journal_mode switch) at open.
- Hot: a non-empty -wal, or a -journal with any non-zero header byte (a real rollback journal starts with the
  magic d9 d5 05 f9 20 a1 63 d7) or shorter than its header. The store and its sidecars are copied into a
  private .observability-preflight-* directory, recovered there, and the copy is checked, PRAGMA
  quick_check(1) first, before any writable connection to the saved store is opened.
Either way the checks also cover the file header's format bytes 18/19 (1/1; a WAL-mode file reads 2/2 and is
refused even when empty), and PRAGMA user_version: 0 only with an empty schema; 1 or 2 only with real
observability_meta and observability_collectors tables whose complete ordered PRAGMA table_xinfo column
lists are exact. Every saved product table and index (observability_meta, observability_collectors,
observability_events and its indexes, observability_segments) must also match the SQL initialization
runs, apart from layout whitespace, so a missing event column or an added CHECK is refused before the
write path (an identity index may still be the earlier full index); triggers or unknown indexes on a
product table are refused. Created table/index names (and an index's ON table) compare with ASCII case
folded and simple quoting removed, as SQLite resolves them, so a compatible OBSERVABILITY_META still opens.
The collectors passed to the opener (collectors=product_observability_collectors() at serve start) are
checked in the same read-only pass, which reads every saved observability_collectors row (so a damaged
collector page is refused even on the cold path): a saved row whose definition_sha256 differs is an
ObservabilityConflict.
The opener registers them inside its own failure boundary. A store that fails any check stays
byte-for-byte as saved with no new -wal/-shm/-journal file, and the opener returns None.
_connection() only switches the journal mode when it does not already read PERSIST.

With no authority, build_observability_application_service_bindings reports observability.read
unavailable/degraded/blocked; its direct handlers fail with observability.store_unavailable (503);
through ApplicationServiceRegistry the shared preflight answers capability.unavailable (503) and
catalog(include_unavailable=False) omits observability.read, while resources.read stays available.
cli.py opens the store through open_observability_authority with the product collectors, and guards
everything that needs it.

Fixtures are real SQLite files in a temporary directory. A hot journal is either a real one (a transaction
spilled into the store file, captured before its rollback) or a truncated non-zero stub. No network.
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

EVENT = "observability.store_unavailable"
COMPONENT = "observability"
SIDECARS = ("-wal", "-shm", "-journal")
DATABASE_NAME = "observability.sqlite3"
PREFLIGHT_PREFIX = ".observability-preflight-"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
MODULE_NAME = "agent_rocko.observability"
HELPER_NAME = "open_observability_authority"
CLASS_NAME = "ObservabilityAuthority"
CLASS_TEST_COUNT = 36
_REAL_CONNECT = sqlite3.connect
JOURNAL_NAME = f"{DATABASE_NAME}-journal"
JOURNAL_HEADER_BYTES = 28
JOURNAL_MAGIC = b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7"
# A truncated rollback-journal header: shorter than 28 bytes and not all zero, so it is hot.
HOT_JOURNAL_STUB = JOURNAL_MAGIC[:4]
# What PERSIST leaves after a clean commit: a journal whose header (and here the rest) is zero bytes.
COLD_JOURNAL = b"\x00" * 512

META_SQL = (
    "CREATE TABLE observability_meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
    "generation TEXT NOT NULL, created_at_ns INTEGER NOT NULL);"
)
COLLECTORS_SQL = (
    "CREATE TABLE observability_collectors (collector_id TEXT PRIMARY KEY, definition_sha256 TEXT NOT NULL, "
    "definition_json BLOB NOT NULL, state TEXT NOT NULL, freshness TEXT NOT NULL, completeness TEXT NOT NULL, "
    "last_attempt_ns INTEGER, last_success_ns INTEGER, coverage_start_ns INTEGER, coverage_end_ns INTEGER, "
    "watermark TEXT, accepted_events INTEGER NOT NULL, dropped_events INTEGER NOT NULL, "
    "rejected_events INTEGER NOT NULL, error_code TEXT, updated_at_ns INTEGER NOT NULL);"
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


def _context():
    return ApplicationServiceContext(
        request_id="cli61-" + uuid.uuid4().hex[:8],
        principal=ApplicationPrincipal.internal("capsule/cli61-owner", ()),
    )


class TestCli61ObservabilityStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.directory = self.root / "state" / "observability"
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

    def _drop_cold_journal(self) -> None:
        # A PERSIST-mode store keeps a zeroed (cold) rollback journal; removing it loses nothing.
        journal = self.directory / f"{DATABASE_NAME}-journal"
        if journal.exists():
            self.assertEqual(journal.read_bytes()[:28].strip(b"\x00"), b"", "the journal is hot")
            journal.unlink()
        self.assertEqual(self._sidecars(), [])

    def _crash_with_hot_journal(self) -> bytes:
        """Leave the store as a writer killed mid-transaction would: changed pages and a hot journal.

        A real transaction is made to spill into the store file (SQLite first journals and syncs the
        original pages); both files are captured then, the transaction is rolled back, and the captured
        store and journal are written back. Returns the hot journal's bytes.
        """
        journal = self.directory / JOURNAL_NAME
        saved = self.database.read_bytes()
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=PERSIST").fetchone()[0], "persist")
            connection.execute("PRAGMA cache_size=1")
            connection.execute("PRAGMA cache_spill=1")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("CREATE TABLE cli61_crashed (value BLOB)")
            connection.execute(
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200) "
                "INSERT INTO cli61_crashed SELECT randomblob(2000) FROM n"
            )
            crashed_store = self.database.read_bytes()
            crashed_journal = journal.read_bytes()
            connection.execute("ROLLBACK")
        finally:
            connection.close()
        self.assertEqual(self.database.read_bytes(), saved, "the fixture's rollback did not restore the store")
        self.assertNotEqual(crashed_store, saved, "the crashed transaction never reached the store file")
        self.assertEqual(crashed_journal[:8], JOURNAL_MAGIC, "the fixture must leave a hot journal")
        self.database.write_bytes(crashed_store)
        journal.write_bytes(crashed_journal)
        return crashed_journal

    def _damage_root_page(self, table: str) -> None:
        connection = _REAL_CONNECT(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()
        self.assertGreater(rootpage, 1)
        with open(self.database, "r+b") as handle:
            handle.seek((rootpage - 1) * page_size)
            handle.write(b"\xff" * page_size)

    def _edit_saved_schema(self, statements: str) -> None:
        # Changes a healthy saved store the way an older or foreign writer might, then leaves no sidecar.
        self._opener()
        self._healthy_store()
        self._drop_cold_journal()
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            connection.executescript(statements)
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])

    def _opener(self):
        module = self._module()
        opener = getattr(module, HELPER_NAME, None)
        self.assertIsNotNone(opener, f"{MODULE_NAME}.{HELPER_NAME} is missing")
        self.assertTrue(callable(opener))
        self.assertIn(HELPER_NAME, getattr(module, "__all__", ()))
        return module, opener

    def _open(self, **kwargs):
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
            if database == ":memory:":
                # The product's private in-memory reference schema touches no file.
                return _REAL_CONNECT(database, *args, **kwargs)
            self.connects.append(database)
            kwargs.setdefault("factory", _Watched)
            return _REAL_CONNECT(database, *args, **kwargs)

        with mock.patch.object(module.sqlite3, "connect", watched_connect):
            return opener(self.database, operation_log=self.log, **kwargs)

    def _start(self, **kwargs):
        """The serve start's order in cli.py: open with the product collectors, then record their states."""
        module = self._module()
        authority = self._open(collectors=module.product_observability_collectors(), **kwargs)
        if authority is not None:
            module.record_product_observability_collector_states(
                authority, host_resources_available=True, global_broker_available=False
            )
        return authority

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

    def _assert_unavailable_and_untouched(
        self,
        *,
        extra_files: dict[str, bytes] | None = None,
        expect_copy: bool | None = None,
        startup: bool = False,
        **open_kwargs,
    ) -> None:
        """The opener returns None and leaves every file as saved.

        expect_copy says where the check must have run: True on a private .observability-preflight-
        copy (a hot sidecar; PRAGMA quick_check(1) ran there), False in place through an immutable
        read-only URI (no sidecar or only a cold one; no whole-file check). It defaults to whether
        sidecar files were given, so a test with a cold journal passes expect_copy=False.
        """
        extra_files = extra_files or {}
        if expect_copy is None:
            expect_copy = bool(extra_files)
        before = self.database.read_bytes()
        mode_before = self.database.stat().st_mode
        names_before = sorted(os.listdir(self.directory))
        sidecars_before = self._sidecars()
        authority = self._start(**open_kwargs) if startup else self._open(**open_kwargs)
        self.assertIsNone(authority)
        self.assertTrue(self.database.is_file(), "the saved observability store was deleted")
        self.assertEqual(self.database.read_bytes(), before, "the saved observability store was modified")
        self.assertEqual(self.database.stat().st_mode, mode_before, "the saved store was chmodded")
        for name, content in extra_files.items():
            self.assertEqual((self.directory / name).read_bytes(), content, f"{name} was modified")
        self.assertEqual(self._sidecars(), sidecars_before, "a -wal/-shm/-journal file was created")
        self.assertEqual(sorted(os.listdir(self.directory)), names_before)
        self.assertEqual(self._leftovers(), [])
        self.assertTrue(self.connects, "the opener's SQLite connections were not observed")
        for listing in self.open_listings:
            self.assertEqual(listing, sidecars_before, "a sidecar existed while a store connection was open")
        if not expect_copy:
            for target in self.connects:
                self.assertIsInstance(target, str)
                self.assertIn("immutable=1", target, "the saved store was opened writable")
                self.assertNotIn(PREFLIGHT_PREFIX, target, "a cold store was copied")
            self.assertFalse(
                any("quick_check" in statement for statement in self.statements),
                "a cold store ran the whole-file check",
            )
        else:
            for target in self.connects:
                self.assertIn(PREFLIGHT_PREFIX, str(target), "the saved store itself was opened")
                self.assertNotIn("immutable=1", str(target))
            self.assertIn("PRAGMA quick_check(1)", self.statements, "the hot copy was not fully checked")
        for statement in self.statements:
            self.assertNotIn("journal_mode=", statement.replace(" ", "").lower())
            self.assertNotIn("BEGIN", statement.upper())
            self.assertNotIn("CREATE", statement.upper())
            self.assertNotIn("INSERT", statement.upper())
        self._assert_one_degraded_event()

    def _healthy_store(self, **kwargs):
        return getattr(self._module(), CLASS_NAME)(self.database, **kwargs)

    def _user_version(self) -> int:
        connection = _REAL_CONNECT(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])
        finally:
            connection.close()

    def _bindings(self, authority, **kwargs):
        module = self._module()
        try:
            bindings = module.build_observability_application_service_bindings(authority, **kwargs)
        except TypeError as exc:
            self.fail(f"build_observability_application_service_bindings refused authority={authority!r}: {exc}")
        return {binding.capability_id: binding for binding in bindings}

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite observability store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_empty_wal_mode_store_is_rejected_and_left_untouched(self) -> None:
        self._sqlite("", journal_mode="wal")
        self.assertGreater(self.database.stat().st_size, 0)
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02")
        self._assert_unavailable_and_untouched()
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02", "the WAL header was rewritten")

    @_as_failure
    def test_populated_wal_mode_store_is_rejected_and_left_untouched(self) -> None:
        self._opener()
        generation = self._healthy_store().generation()
        self._drop_cold_journal()
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02")
        self._assert_unavailable_and_untouched()
        self.assertEqual(self.database.read_bytes()[18:20], b"\x02\x02", "the WAL header was rewritten")
        connection = _REAL_CONNECT(self.database.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            kept = connection.execute("SELECT generation FROM observability_meta").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(kept, generation)

    @_as_failure
    def test_unversioned_non_empty_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unversioned_store_raises_the_unversioned_error(self) -> None:
        module = self._module()
        self._sqlite("CREATE TABLE unrelated (value TEXT);")
        with self.assertRaises(module.ObservabilityError) as raised:
            self._healthy_store()
        self.assertEqual(str(raised.exception), "observability database holds unversioned data")
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_unsupported_user_version_is_rejected(self) -> None:
        self._sqlite(META_SQL + COLLECTORS_SQL + "PRAGMA user_version=99;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_versioned_store_without_the_tables_is_rejected(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); PRAGMA user_version=1;")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_view_named_like_the_meta_table_is_rejected(self) -> None:
        self._sqlite(
            "CREATE VIEW observability_meta AS SELECT 1 AS singleton, 'g' AS generation, 1 AS created_at_ns;"
            + COLLECTORS_SQL
            + "PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_generated_extra_column_is_rejected(self) -> None:
        self._sqlite(
            META_SQL
            + COLLECTORS_SQL.replace(
                "updated_at_ns INTEGER NOT NULL)",
                "updated_at_ns INTEGER NOT NULL, shadow TEXT GENERATED ALWAYS AS (collector_id || 'x') VIRTUAL)",
            )
            + "PRAGMA user_version=2;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_upper_case_table_names_are_folded_and_checked(self) -> None:
        # SQLite folds ASCII case, so OBSERVABILITY_META is the meta table; its wrong columns are refused.
        self._sqlite(
            "CREATE TABLE OBSERVABILITY_META (singleton INTEGER PRIMARY KEY, other TEXT);"
            + COLLECTORS_SQL
            + "PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_upper_case_and_quoted_compatible_table_names_open(self) -> None:
        # Same columns and constraints; only the saved names' case and quoting differ.
        module, _ = self._opener()
        self._sqlite(
            META_SQL.replace("CREATE TABLE observability_meta", "CREATE TABLE OBSERVABILITY_META")
            + COLLECTORS_SQL.replace(
                "CREATE TABLE observability_collectors", 'CREATE TABLE "Observability_Collectors"'
            )
            + "PRAGMA user_version=1;"
        )
        authority = self._start()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertIn(module.APPLICATION_AUDIT_COLLECTOR_ID, {row["collector_id"] for row in authority.collectors()})
        self.assertEqual(self._events(), [])
        # The now-populated store, still holding the upper-case names, opens again.
        self.connects.clear()
        again = self._start()
        self.assertIsInstance(again, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(again.generation(), authority.generation())
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])

    @_as_failure
    def test_saved_collector_with_a_changed_definition_is_refused_before_any_write(self) -> None:
        module, _ = self._opener()
        first = self._healthy_store()
        module.register_product_observability_collectors(
            first, host_resources_available=True, global_broker_available=False
        )
        del first
        self._drop_cold_journal()
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            changed = connection.execute(
                "UPDATE observability_collectors SET definition_sha256=? WHERE collector_id=?",
                ("0" * 64, module.APPLICATION_AUDIT_COLLECTOR_ID),
            ).rowcount
        finally:
            connection.close()
        self.assertEqual(changed, 1)
        self.assertEqual(self._sidecars(), [])
        saved = self.database.read_bytes()
        self._assert_unavailable_and_untouched(collectors=module.product_observability_collectors())
        # The constructor's read-only check is what refuses it, still before any write.
        with self.assertRaises(module.ObservabilityConflict):
            getattr(module, CLASS_NAME)(self.database, collectors=module.product_observability_collectors())
        self.assertEqual(self.database.read_bytes(), saved)
        self.assertEqual(self._sidecars(), [])
        self.assertEqual(self._leftovers(), [])
        # Without collectors the store still opens as before.
        self.assertIsInstance(self._healthy_store(), getattr(module, CLASS_NAME))

    @_as_failure
    def test_event_table_missing_columns_is_rejected_before_the_write_path(self) -> None:
        # Intact meta/collectors tables, but an events table initialization would only fail on mid-way.
        self._sqlite(
            META_SQL
            + COLLECTORS_SQL
            + "CREATE TABLE observability_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
            "occurred_at_ns INTEGER NOT NULL); PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_event_table_missing_columns_with_journal_is_rejected_on_the_copy(self) -> None:
        # A hot journal (a real interrupted transaction): recovered and checked on the private copy only.
        self._sqlite(
            META_SQL
            + COLLECTORS_SQL
            + "CREATE TABLE observability_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
            "occurred_at_ns INTEGER NOT NULL); PRAGMA user_version=1;"
        )
        journal = self._crash_with_hot_journal()
        self._assert_unavailable_and_untouched(extra_files={JOURNAL_NAME: journal}, expect_copy=True)

    @_as_failure
    def test_event_table_missing_columns_with_cold_journal_is_rejected_in_place(self) -> None:
        # A zeroed PERSIST journal holds nothing to recover: the immutable in-place check refuses the store.
        self._sqlite(
            META_SQL
            + COLLECTORS_SQL
            + "CREATE TABLE observability_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
            "occurred_at_ns INTEGER NOT NULL); PRAGMA user_version=1;"
        )
        (self.directory / JOURNAL_NAME).write_bytes(COLD_JOURNAL)
        self._assert_unavailable_and_untouched(extra_files={JOURNAL_NAME: COLD_JOURNAL}, expect_copy=False)

    @_as_failure
    def test_collector_check_constraint_is_rejected_before_collector_registration(self) -> None:
        # An empty collector table with the exact ordered columns plus a CHECK registration would violate.
        self._sqlite(
            META_SQL
            + COLLECTORS_SQL.replace(
                "accepted_events INTEGER NOT NULL,", "accepted_events INTEGER NOT NULL CHECK(accepted_events > 0),"
            )
            + "PRAGMA user_version=1;"
        )
        self._assert_unavailable_and_untouched(startup=True)

    @_as_failure
    def test_trigger_on_a_product_table_is_rejected(self) -> None:
        self._edit_saved_schema(
            "CREATE TRIGGER refuse_collectors BEFORE INSERT ON observability_collectors "
            "BEGIN SELECT RAISE(ABORT, 'no'); END;"
        )
        self._assert_unavailable_and_untouched(startup=True)

    @_as_failure
    def test_unknown_unique_index_on_a_product_table_is_rejected(self) -> None:
        self._edit_saved_schema("CREATE UNIQUE INDEX collectors_by_state ON observability_collectors(state);")
        self._assert_unavailable_and_untouched(startup=True)

    @_as_failure
    def test_damaged_page_store_is_left_untouched(self) -> None:
        # A clean store skips the whole-file check, but the serve start's collector check reads each saved
        # product collector row, so a damaged observability_collectors page is still refused in place.
        module, _ = self._opener()
        first = self._healthy_store()
        module.register_product_observability_collectors(
            first, host_resources_available=True, global_broker_available=False
        )
        first.close()
        del first
        self._drop_cold_journal()
        self._damage_root_page("observability_collectors")
        self.assertEqual(self._sidecars(), [])
        self._assert_unavailable_and_untouched(startup=True, expect_copy=False)

    @_as_failure
    def test_damaged_data_page_with_hot_journal_is_rejected_by_quick_check(self) -> None:
        # With a hot journal the copy gets PRAGMA quick_check(1), which finds a damaged event page even
        # when no collectors are checked.
        module, _ = self._opener()
        authority = self._healthy_store()
        authority.append(
            module.ObservabilityEvent(
                schema_version=1, event_id="cli61-damaged", occurred_at_ns=10, observed_at_ns=10,
                domain="metering", event_type="model.usage", source_id="cli61-collector",
                source_cursor="cli61-damaged", identities={"request_id": "cli61"}, dimensions={},
                measures={}, outcome="completed", confidence="verified",
                redaction_policy="agent-rocko.content-free-observability/1",
            )
        )
        authority.close()
        del authority
        self._drop_cold_journal()
        self._damage_root_page("observability_events")
        (self.directory / JOURNAL_NAME).write_bytes(HOT_JOURNAL_STUB)
        self._assert_unavailable_and_untouched(extra_files={JOURNAL_NAME: HOT_JOURNAL_STUB}, expect_copy=True)

    @_as_failure
    def test_incompatible_store_with_existing_journal_is_left_untouched(self) -> None:
        # A hot journal: only the private copy is opened; the saved store and its journal stay as saved.
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        journal = self._crash_with_hot_journal()
        self._assert_unavailable_and_untouched(extra_files={JOURNAL_NAME: journal}, expect_copy=True)

    @_as_failure
    def test_incompatible_store_with_cold_journal_is_rejected_in_place(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        (self.directory / JOURNAL_NAME).write_bytes(COLD_JOURNAL)
        self._assert_unavailable_and_untouched(extra_files={JOURNAL_NAME: COLD_JOURNAL}, expect_copy=False)

    # Healthy stores keep working ----------------------------------------------------------------------

    @_as_failure
    def test_healthy_new_store_opens(self) -> None:
        module, _ = self._opener()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertTrue(authority.generation().startswith("obs-gen-"))
        self.assertEqual(self._user_version(), module.OBSERVABILITY_STORE_SCHEMA_VERSION)
        self.assertEqual(self.database.read_bytes()[18:20], b"\x01\x01")
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])
        if os.name != "nt":
            self.assertEqual(self.database.stat().st_mode & 0o777, 0o600)

    @_as_failure
    def test_zero_byte_store_is_initialized(self) -> None:
        module, _ = self._opener()
        self.database.write_bytes(b"")
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(self._user_version(), module.OBSERVABILITY_STORE_SCHEMA_VERSION)
        self.assertEqual(self._events(), [])

    @_as_failure
    def test_healthy_v1_store_reopens_with_its_journal(self) -> None:
        module, _ = self._opener()
        first = self._healthy_store()
        generation = first.generation()
        first.close()
        del first
        # The PERSIST journal stays beside the store, zeroed (cold) after the clean commit.
        journal = (self.directory / JOURNAL_NAME).read_bytes()
        self.assertIn(JOURNAL_NAME, self._sidecars())
        self.assertFalse(any(journal[:JOURNAL_HEADER_BYTES]), "the clean PERSIST journal is hot")
        saved = self.database.read_bytes()
        authority = self._open()
        connects, statements = list(self.connects), list(self.statements)
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        # Opened in place through the immutable URI: no copy, no whole-file check, and no schema or
        # registration write for a clean, complete store, so the store and journal are as saved.
        self.assertTrue(connects, "the opener's SQLite connections were not observed")
        for target in connects:
            self.assertIn("immutable=1", str(target))
            self.assertNotIn(PREFLIGHT_PREFIX, str(target))
        self.assertFalse(any("quick_check" in s or "integrity_check" in s for s in statements), statements)
        self.assertNotIn("BEGIN IMMEDIATE", statements)
        self.assertFalse(any("journal_mode" in s.lower() for s in statements), statements)
        self.assertEqual(self.database.read_bytes(), saved)
        self.assertEqual((self.directory / JOURNAL_NAME).read_bytes(), journal)
        self.assertEqual(authority.generation(), generation)
        self.assertEqual(self._user_version(), module.OBSERVABILITY_STORE_SCHEMA_VERSION)
        self.assertIsInstance(authority.storage(), dict)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])

    @_as_failure
    def test_healthy_v1_store_with_hot_journal_reopens_via_preflight_copy(self) -> None:
        module, _ = self._opener()
        first = self._healthy_store()
        generation = first.generation()
        first.close()
        del first
        self._crash_with_hot_journal()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        # Recovery and every check ran on a private copy first ...
        self.assertIn(PREFLIGHT_PREFIX, str(self.connects[0]), self.connects)
        self.assertNotIn("immutable=1", str(self.connects[0]))
        self.assertIn("PRAGMA quick_check(1)", self.statements)
        checked = self.statements.index("PRAGMA quick_check(1)")
        # ... before the writable connection read the journal mode, switched it to PERSIST (a
        # per-connection rollback setting) and ran the schema transaction.
        self.assertIn("PRAGMA journal_mode", self.statements)
        self.assertIn("BEGIN IMMEDIATE", self.statements)
        switches = [i for i, s in enumerate(self.statements) if "journal_mode=" in s.replace(" ", "").lower()]
        self.assertTrue(switches)
        self.assertLess(checked, self.statements.index("PRAGMA journal_mode"))
        self.assertLess(self.statements.index("PRAGMA journal_mode"), switches[0])
        self.assertLess(checked, switches[0])
        self.assertLess(switches[0], self.statements.index("BEGIN IMMEDIATE"))
        # The interrupted transaction was rolled back on the saved store, which keeps its identity.
        self.assertEqual(authority.generation(), generation)
        self.assertEqual(self._user_version(), module.OBSERVABILITY_STORE_SCHEMA_VERSION)
        self.assertIsInstance(authority.storage(), dict)
        connection = _REAL_CONNECT(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        finally:
            connection.close()
        self.assertNotIn("cli61_crashed", names)
        journal = self.directory / JOURNAL_NAME
        if journal.exists():
            self.assertFalse(any(journal.read_bytes()[:JOURNAL_HEADER_BYTES]), "the journal is still hot")
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])

    @_as_failure
    def test_healthy_v1_store_without_journal_reopens_through_the_immutable_check(self) -> None:
        module, _ = self._opener()
        generation = self._healthy_store().generation()
        self._drop_cold_journal()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(authority.generation(), generation)
        self.assertIn("immutable=1", str(self.connects[0]))
        self.assertEqual(self._events(), [])

    @_as_failure
    def test_healthy_v2_segmented_store_reopens(self) -> None:
        module, _ = self._opener()
        first = self._healthy_store(max_segments=4)
        generation = first.generation()
        with first._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            tables = first._segments.attach_existing(connection)
            first._segments.create_next(connection, tables, 1)
            connection.execute("COMMIT")
        del first
        self.assertEqual(self._user_version(), module.SEGMENTED_STORE_VERSION)
        authority = self._open(max_segments=4)
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(authority.generation(), generation)
        self.assertEqual(self._user_version(), module.SEGMENTED_STORE_VERSION)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._leftovers(), [])

    @_as_failure
    def test_healthy_store_start_registers_the_product_collectors(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        authority = self._start()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        registered = {row["collector_id"] for row in authority.collectors()}
        self.assertIn(module.APPLICATION_AUDIT_COLLECTOR_ID, registered)
        self.assertEqual(self._events(), [])
        # A second start over the now-populated store registers the same feeds again.
        self.connects.clear()
        again = self._start()
        self.assertIsInstance(again, getattr(module, CLASS_NAME), self._events())
        self.assertEqual({row["collector_id"] for row in again.collectors()}, registered)

    @_as_failure
    def test_reformatted_but_equal_schema_and_legacy_full_index_still_open(self) -> None:
        # Layout whitespace is not schema; an identity index may be the earlier full index startup keeps.
        self._edit_saved_schema(
            "DROP INDEX observability_events_request_id;"
            "CREATE INDEX observability_events_request_id ON observability_events(request_id,sequence);"
            "DROP INDEX observability_events_time;"
            "CREATE INDEX   observability_events_time\n ON observability_events ( occurred_at_ns , sequence );"
            "CREATE TABLE unrelated_notes (value TEXT);"
        )
        module = self._module()
        authority = self._start()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(self._events(), [])

    # Bindings without an authority --------------------------------------------------------------------

    @_as_failure
    def test_bindings_without_an_authority_degrade_observability_only(self) -> None:
        bindings = self._bindings(None, operation_log=self.log, state_directory=self.directory)
        self.assertEqual(sorted(bindings), ["observability.read", "resources.read"])
        status = bindings["observability.read"].status_provider()
        self.assertEqual(
            (status.capability_id, status.availability, status.lifecycle_state,
             status.confidence_grade, status.accepts_requests),
            ("observability.read", "unavailable", "degraded", "blocked", False),
        )
        self.assertIn("observability store", status.reason)
        for payload in ({"action": "snapshot"}, {"action": "capabilities"}, {"action": "events"}):
            with self.assertRaises(ApplicationServiceError) as raised:
                bindings["observability.read"].handler(_context(), payload)
            self.assertEqual(raised.exception.code, EVENT)
            self.assertEqual(raised.exception.status, 503)
        with self.assertRaises(ApplicationServiceError) as raised:
            bindings["observability.read"].stream_handler(_context(), {}, lambda event: True)
        self.assertEqual(raised.exception.code, EVENT)
        self.assertEqual(raised.exception.status, 503)
        resources = bindings["resources.read"]
        status = resources.status_provider()
        self.assertEqual(
            (status.availability, status.lifecycle_state, status.accepts_requests), ("available", "ready", True)
        )
        capabilities = resources.handler(_context(), {"action": "capabilities"})
        self.assertTrue(capabilities["read_only"])
        host = resources.handler(_context(), {"action": "host"})
        self.assertIsInstance(host["state_filesystem_free_bytes"], int)
        snapshot = resources.handler(_context(), {"action": "snapshot"})
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertIsInstance(snapshot["host"]["state_filesystem_free_bytes"], int)
        events = resources.handler(_context(), {"action": "events"})
        self.assertEqual(events["state"], "unavailable")

    @_as_failure
    def test_resources_host_without_any_state_directory_reports_no_free_bytes(self) -> None:
        bindings = self._bindings(None)
        host = bindings["resources.read"].handler(_context(), {"action": "host"})
        self.assertIsNone(host["state_filesystem_free_bytes"])
        self.assertEqual(host["state"], "unavailable")

    @_as_failure
    def test_registry_answers_capability_unavailable_and_keeps_resources(self) -> None:
        registry = build_application_service_registry(
            tuple(self._bindings(None, state_directory=self.directory).values())
        )
        result = registry.invoke("observability.read", _context(), {"action": "snapshot"})
        self.assertEqual(result.error_code, "capability.unavailable")
        self.assertEqual(result.status, 503)
        self.assertIsNone(result.result)
        available = {
            entry["capability_id"] for entry in registry.catalog(include_unavailable=False)["capabilities"]
        }
        self.assertNotIn("observability.read", available)
        self.assertIn("resources.read", available)
        everything = {entry["capability_id"]: entry["status"]
                      for entry in registry.catalog(include_unavailable=True)["capabilities"]}
        status = everything["observability.read"]
        self.assertEqual(
            (status["availability"], status["lifecycle_state"], status["confidence_grade"],
             status["accepts_requests"]),
            ("unavailable", "degraded", "blocked", False),
        )
        self.assertEqual(everything["resources.read"]["availability"], "available")

    @_as_failure
    def test_bindings_with_an_authority_are_unchanged_and_invalid_authorities_refused(self) -> None:
        module = self._module()
        authority = self._healthy_store()
        bindings = self._bindings(authority)
        for capability_id in ("observability.read", "resources.read"):
            status = bindings[capability_id].status_provider()
            self.assertEqual(
                (status.availability, status.lifecycle_state, status.confidence_grade, status.accepts_requests),
                ("available", "ready", "qualified_with_limits", True),
            )
        snapshot = bindings["observability.read"].handler(_context(), {"action": "snapshot"})
        self.assertEqual(snapshot["generation"], authority.generation())
        host = bindings["resources.read"].handler(_context(), {"action": "host"})
        self.assertIsInstance(host["state_filesystem_free_bytes"], int)
        with self.assertRaises(TypeError) as raised:
            module.build_observability_application_service_bindings(object())
        self.assertEqual(str(raised.exception), "authority must be an ObservabilityAuthority or null")

    # cli.py wiring ------------------------------------------------------------------------------------

    @_as_failure
    def test_combined_audit_sink_without_observability_still_logs(self) -> None:
        from agent_rocko import cli

        try:
            sink = cli._combined_application_service_audit_sink(self.log, None)
        except AttributeError as exc:
            self.fail(f"the audit sink requires an observability authority: {exc}")
        with mock.patch.object(cli.logger, "error") as logged_error:
            sink({
                "event_type": "capability.invoke.completed",
                "capability_id": "settings.write",
                "request_id": "cli61-audit",
                "transport": "internal",
                "remote": False,
            })
        self.assertFalse(logged_error.called, logged_error.call_args_list)
        rows = [dict(row) for row in self.log.tail(limit=20, event_type="capability.invoke.completed")]
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["correlation"]["request_id"], "cli61-audit")

    def test_cli_opens_the_observability_store_through_the_open_helper(self) -> None:
        raw = CLI_PATH.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "cli.py line endings changed")
        tree = ast.parse(raw.decode("utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

        def guarded(node) -> bool:
            while node in parents:
                node = parents[node]
                if isinstance(node, ast.If) and ast.unparse(node.test) == "observability_authority is not None":
                    return True
            return False

        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "observability" and node.level == 1:
                imported.update(alias.name for alias in node.names)
        self.assertIn(CLASS_NAME, imported)
        self.assertIn(HELPER_NAME, imported)
        calls: dict[str, list[ast.Call]] = {}
        attribute_calls: dict[str, list[ast.Call]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                calls.setdefault(node.func.id, []).append(node)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attribute_calls.setdefault(ast.unparse(node.func), []).append(node)
        self.assertNotIn(CLASS_NAME, calls, "cli.py still constructs ObservabilityAuthority directly")
        self.assertEqual(len(calls.get(HELPER_NAME, [])), 1)
        helper = calls[HELPER_NAME][0]
        self.assertEqual(
            ast.unparse(helper.args[0]), "composition.state_root / 'observability' / 'observability.sqlite3'"
        )
        self.assertEqual(
            {keyword.arg: ast.unparse(keyword.value) for keyword in helper.keywords},
            {
                "max_events": "DEFAULT_SEGMENT_EVENTS",
                "max_segment_bytes": "DEFAULT_SEGMENT_BYTES",
                "max_segments": "MAX_SEGMENTS",
                "operation_log": "composition.operation_log",
                "collectors": "product_observability_collectors()",
            },
        )
        # The product collectors are registered inside the opener, never after it.
        self.assertNotIn("register_product_observability_collectors", calls)
        for name in ("TelemetryWriter", "record_product_observability_collector_states"):
            self.assertTrue(calls.get(name), name)
            self.assertTrue(all(guarded(call) for call in calls[name]), f"{name} is not guarded")
        for name in ("observability_authority.queued_operation_log_event_sink",
                     "composition.operation_log.add_record_sink"):
            matching = attribute_calls.get(name, [])
            if name.endswith("add_record_sink"):
                matching = [call for call in matching if ast.unparse(call.args[0]) == "log_sink_queue"]
            self.assertTrue(matching, name)
            self.assertTrue(all(guarded(call) for call in matching), f"{name} is not guarded")
        # Host counters are still probed whether or not the store opened.
        self.assertTrue(calls.get("default_resource_counter_source"))
        self.assertFalse(any(guarded(call) for call in calls["default_resource_counter_source"]))
        providers = calls.get("ObservabilityTelemetryStateProvider", [])
        self.assertEqual(len(providers), 1)
        node = providers[0]
        while node in parents and not isinstance(node, ast.IfExp):
            node = parents[node]
        self.assertIsInstance(node, ast.IfExp, "the telemetry state provider is not conditional")
        self.assertEqual(ast.unparse(node.test), "observability_authority is not None")
        bindings = calls.get("build_observability_application_service_bindings", [])
        self.assertEqual(len(bindings), 1)
        self.assertEqual(ast.unparse(bindings[0].args[0]), "observability_authority")
        keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in bindings[0].keywords}
        self.assertEqual(keywords.get("state_directory"), "composition.state_root / 'observability'")


def test_cli61_observability_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli61ObservabilityStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result
