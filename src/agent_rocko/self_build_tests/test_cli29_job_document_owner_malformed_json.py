"""CLI29 regression tests for owner_id paging with malformed or non-object current_json."""

from __future__ import annotations

import io
import re
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

from agent_rocko import log_failure_note as note
from agent_rocko import model_call_watch
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceError)
from agent_rocko.creator_production import SCHEMA as PRODUCTION_SCHEMA
from agent_rocko.creator_production import CreatorProductionRuntime
from agent_rocko.job_document_store import (DurableJobDocumentStore, JobDocumentError,
                                            JobDocumentIntegrityError)
from agent_rocko.vme_speech_runtime import VmeSpeechBatchRuntime

SCHEMA = "cli29.owner-doc"
OTHER_SCHEMA = "cli29.other-doc"
OWNER_INDEX = "job_document_owner_created"

# Every damage fixture the request names: three syntax errors, non-object JSON and an embedded-NUL blob.
TRUNCATED = b'{"owner_id":"alice"'
NOT_UTF8 = b"\xff not json"
EMPTY = b""
NON_OBJECT = b"[1]"
EMBEDDED_NUL = b'{"owner_id":"bob"}\x00garbage'

# Rows in SCHEMA that an "alice" page returns, as (document id, created_at_ns, kind). Ascending ids and
# descending created_at_ns are both laid out so that, with limit=2, a page ends on a syntax-error row
# and the next page starts with the [1] row or the embedded-NUL row.
#   ascending:     [alice-1, trunc] [list, ff] [nul, alice-2] [empty, alice-3] [alice-4]
#   newest first:  [alice-4, ff] [nul, alice-3] [empty, trunc] [list, alice-2] [alice-1]
ALICE_PAGE_ROWS = (
    ("d01-alice-1", 100, "alice"),
    ("d02-trunc", 400, TRUNCATED),
    ("d03-list", 300, NON_OBJECT),
    ("d04-ff", 800, NOT_UTF8),
    ("d05-nul", 700, EMBEDDED_NUL),
    ("d06-alice-2", 200, "alice"),
    ("d07-empty", 500, EMPTY),
    ("d08-alice-3", 600, "alice"),
    ("d09-alice-4", 900, "alice"),
)
DAMAGED_IN_SCHEMA = tuple(ident for ident, _, kind in ALICE_PAGE_ROWS if kind != "alice")
HEALTHY_ALICE = tuple(ident for ident, _, kind in ALICE_PAGE_ROWS if kind == "alice")

# Rows an "alice" page must never return, interleaved with the rows above in both orders.
# (document id, schema, created_at_ns, owner value or MISSING, damage bytes or None, deleted)
MISSING = object()
EXCLUDED_ROWS = (
    ("d01b-bob-1", SCHEMA, 150, "bob", None, False),
    ("d02b-int-owner", SCHEMA, 350, 42, None, False),
    ("d03b-null-owner", SCHEMA, 450, None, None, False),
    ("d04b-no-owner", SCHEMA, 550, MISSING, None, False),
    ("d05b-object-owner", SCHEMA, 650, {"a": 1}, None, False),
    ("d06b-list-owner", SCHEMA, 750, ["alice"], None, False),
    ("d07b-object-text-owner", SCHEMA, 850, '{"a":1}', None, False),
    ("d08b-bob-2", SCHEMA, 950, "bob", None, False),
    ("d02c-other-schema-alice", OTHER_SCHEMA, 420, "alice", None, False),
    ("d05c-other-schema-trunc", OTHER_SCHEMA, 720, "alice", TRUNCATED, False),
    ("d03c-deleted-alice", SCHEMA, 320, "alice", None, True),
    ("d06c-deleted-trunc", SCHEMA, 220, "alice", TRUNCATED, True),
)


def _ids(page):
    return [row.document_id for row in page]


class _RecordingConnection:
    """Delegates to a real connection and records each statement and its parameters."""

    def __init__(self, connection, statements):
        self._connection = connection
        self._statements = statements

    def execute(self, sql, parameters=()):
        self._statements.append((sql, tuple(parameters)))
        return self._connection.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self._connection, name)


class _StoreCase(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.base = Path(self._temporary.name).resolve()
        self.store = DurableJobDocumentStore(self.base / "jobs.sqlite3")

    def tearDown(self):
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------

    def _create(self, ident, owner, *, schema=SCHEMA, created_at_ns=1, extra=None):
        document = {"name": ident}
        if owner is not MISSING:
            document["owner_id"] = owner
        if extra:
            document.update(extra)
        self.store.create(ident, document, document_schema=schema, document_schema_version=1,
                          command_id=ident + ":create", created_at_ns=created_at_ns)

    def _delete(self, ident, created_at_ns):
        self.store.delete(ident, expected_revision=1, command_id=ident + ":delete",
                          confirmation=f"delete:{ident}:1", changed_at_ns=created_at_ns + 1)

    def _connect(self):
        return sqlite3.connect(self.store.database_path)

    def _damage(self, damage):
        """Writes exact stored bytes; the owner index is dropped first since it cannot hold them."""
        connection = self._connect()
        try:
            with connection:
                connection.execute(f"DROP INDEX IF EXISTS {OWNER_INDEX}")
                for ident, raw in damage.items():
                    connection.execute("UPDATE job_documents SET current_json=? WHERE document_id=?",
                                       (raw, ident))
        finally:
            connection.close()
        for ident, raw in damage.items():
            self.assertEqual(bytes(self._raw(ident)[0]), raw, "fixture did not keep the damaged bytes")

    def _raw(self, ident):
        connection = self._connect()
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents "
                "WHERE document_id=?", (ident,)).fetchone()
        finally:
            connection.close()

    def _all_raw(self):
        connection = self._connect()
        try:
            return connection.execute(
                "SELECT document_id, current_json, current_sha256, revision, deleted "
                "FROM job_documents ORDER BY document_id").fetchall()
        finally:
            connection.close()

    def _build_mixed_store(self, *, damage=True):
        damaged = {}
        for ident, created_at_ns, kind in ALICE_PAGE_ROWS:
            # A damaged row starts as a healthy alice row; its bytes are replaced afterwards.
            self._create(ident, "alice", created_at_ns=created_at_ns)
            if kind != "alice":
                damaged[ident] = kind
        for ident, schema, created_at_ns, owner, raw, deleted in EXCLUDED_ROWS:
            self._create(ident, owner, schema=schema, created_at_ns=created_at_ns)
            if deleted:
                self._delete(ident, created_at_ns)
            if raw is not None:
                damaged[ident] = raw
        if damage:
            self._damage(damaged)
        return damaged

    # Calls: an escaped sqlite3.OperationalError fails the test, never errors it ------------------

    def _checked(self, **kwargs):
        try:
            return self.store.enumerate_current_checked(**kwargs)
        except sqlite3.OperationalError as exc:
            self.fail(f"enumerate_current_checked leaked sqlite3.OperationalError: {exc}")

    def _pages(self, *, newest_first, owner_id="alice", limit=2, include_deleted=False, schema=SCHEMA):
        pages = []
        after = None
        for _ in range(50):
            page = self._checked(document_schema=schema, owner_id=owner_id, include_deleted=include_deleted,
                                 newest_first=newest_first, limit=limit, after_document_id=after)
            if not page:
                break
            pages.append(page)
            self.assertLessEqual(len(page), limit)
            for row in page:
                self.assertIsNotNone(row.cursor)
                self.assertIs(row.cursor.newest_first, newest_first)
            after = page[-1].cursor
            if len(page) < limit:
                break
        else:
            self.fail("owner paging never ended")
        return pages

    def _enumerate(self, **kwargs):
        try:
            return self.store.enumerate_current(**kwargs)
        except sqlite3.OperationalError as exc:
            self.fail(f"enumerate_current leaked sqlite3.OperationalError: {exc}")


class OwnerQueryMalformedJsonTest(_StoreCase):
    def _assert_alice_pages(self, newest_first):
        before = self._all_raw()
        pages = self._pages(newest_first=newest_first)
        ordered = sorted(ALICE_PAGE_ROWS, key=lambda row: (-row[1], row[0]) if newest_first else row[0])
        expected = [ident for ident, _, _ in ordered]
        expected_pages = [expected[index:index + 2] for index in range(0, len(expected), 2)]
        self.assertEqual([_ids(page) for page in pages], expected_pages)
        for page in pages:
            for row in page:
                if row.document_id in HEALTHY_ALICE:
                    self.assertIsNone(row.error, row.document_id)
                    self.assertIsNotNone(row.snapshot, row.document_id)
                    self.assertEqual(row.snapshot.document_id, row.document_id)
                    self.assertEqual(row.snapshot.document["owner_id"], "alice")
                    self.assertEqual(row.snapshot.document_schema, SCHEMA)
                    self.assertFalse(row.snapshot.deleted)
                else:
                    self.assertIn(row.document_id, DAMAGED_IN_SCHEMA)
                    self.assertIsNone(row.snapshot, row.document_id)
                    self.assertIsInstance(row.error, JobDocumentIntegrityError, row.document_id)
        # Nothing was repaired or deleted, and each damaged row's own load still fails.
        self.assertEqual(self._all_raw(), before)
        for ident in DAMAGED_IN_SCHEMA:
            with self.assertRaises(JobDocumentIntegrityError, msg=ident):
                self.store.load(ident)

    def test_checked_owner_pages_oldest_first_with_every_damage_kind(self):
        self._build_mixed_store()
        self._assert_alice_pages(newest_first=False)

    def test_checked_owner_pages_newest_first_with_every_damage_kind(self):
        self._build_mixed_store()
        self._assert_alice_pages(newest_first=True)

    def test_checked_owner_single_page_matches_paged_rows(self):
        self._build_mixed_store()
        for newest_first in (False, True):
            whole = self._checked(document_schema=SCHEMA, owner_id="alice", newest_first=newest_first)
            paged = [row for page in self._pages(newest_first=newest_first) for row in page]
            self.assertEqual(_ids(whole), _ids(paged))
            self.assertEqual(sorted(_ids(whole)), sorted(HEALTHY_ALICE + DAMAGED_IN_SCHEMA))

    def test_checked_owner_bob_gets_only_bob_and_the_damaged_rows(self):
        self._build_mixed_store()
        for newest_first in (False, True):
            rows = [row for page in self._pages(newest_first=newest_first, owner_id="bob") for row in page]
            healthy = [row.document_id for row in rows if row.snapshot is not None]
            damaged = [row.document_id for row in rows if row.snapshot is None]
            self.assertEqual(sorted(healthy), ["d01b-bob-1", "d08b-bob-2"])
            self.assertEqual(sorted(damaged), sorted(DAMAGED_IN_SCHEMA))
            for row in rows:
                if row.snapshot is not None:
                    self.assertEqual(row.snapshot.document["owner_id"], "bob")
                else:
                    self.assertIsInstance(row.error, JobDocumentIntegrityError)

    def test_checked_owner_include_deleted_adds_only_deleted_rows_of_this_schema(self):
        self._build_mixed_store()
        for newest_first in (False, True):
            rows = [row for page in self._pages(newest_first=newest_first, include_deleted=True) for row in page]
            self.assertEqual(sorted(_ids(rows)), sorted(
                HEALTHY_ALICE + DAMAGED_IN_SCHEMA + ("d03c-deleted-alice", "d06c-deleted-trunc")))
            by_id = {row.document_id: row for row in rows}
            self.assertTrue(by_id["d03c-deleted-alice"].snapshot.deleted)
            self.assertIsNone(by_id["d06c-deleted-trunc"].snapshot)
            self.assertIsInstance(by_id["d06c-deleted-trunc"].error, JobDocumentIntegrityError)

    def test_checked_other_schema_owner_page_sees_only_its_own_rows(self):
        self._build_mixed_store()
        rows = [row for page in self._pages(newest_first=False, schema=OTHER_SCHEMA) for row in page]
        self.assertEqual(_ids(rows), ["d02c-other-schema-alice", "d05c-other-schema-trunc"])
        self.assertIsNotNone(rows[0].snapshot)
        self.assertIsNone(rows[1].snapshot)
        self.assertIsInstance(rows[1].error, JobDocumentIntegrityError)

    def test_each_damage_kind_alone_is_surfaced_not_raised(self):
        for index, raw in enumerate((TRUNCATED, NOT_UTF8, EMPTY, NON_OBJECT, EMBEDDED_NUL)):
            with self.subTest(raw=raw):
                self.store = DurableJobDocumentStore(self.base / f"alone-{index}.sqlite3")
                self._create("a-alice", "alice", created_at_ns=10)
                self._create("b-damaged", "alice", created_at_ns=20)
                self._create("c-bob", "bob", created_at_ns=30)
                self._damage({"b-damaged": raw})
                for newest_first in (False, True):
                    rows = self._checked(document_schema=SCHEMA, owner_id="alice", newest_first=newest_first)
                    expected = ["a-alice", "b-damaged"]
                    self.assertEqual(_ids(rows), expected[::-1] if newest_first else expected)
                    damaged = rows[0] if newest_first else rows[1]
                    self.assertIsNone(damaged.snapshot)
                    self.assertIsInstance(damaged.error, JobDocumentIntegrityError)
                with self.assertRaises(JobDocumentIntegrityError):
                    self._enumerate(document_schema=SCHEMA, owner_id="alice")
                with self.assertRaises(JobDocumentIntegrityError):
                    self.store.load("b-damaged")
                self.assertEqual(bytes(self._raw("b-damaged")[0]), raw)

    def test_enumerate_current_owner_fails_closed_with_integrity_error(self):
        self._build_mixed_store()
        for newest_first in (False, True):
            for owner in ("alice", "bob"):
                with self.assertRaises(JobDocumentIntegrityError):
                    self._enumerate(document_schema=SCHEMA, owner_id=owner, newest_first=newest_first)
        for ident in DAMAGED_IN_SCHEMA + ("d05c-other-schema-trunc", "d06c-deleted-trunc"):
            with self.assertRaises(JobDocumentIntegrityError, msg=ident):
                self.store.load(ident, include_deleted=True)

    def test_enumerate_current_owner_without_damage_in_scope_still_works_after_index_loss(self):
        self._create("a-alice", "alice", created_at_ns=10)
        self._create("b-bob", "bob", created_at_ns=20)
        self._create("c-object-owner", {"a": 1}, created_at_ns=30)
        self._create("d-other-trunc", "alice", schema=OTHER_SCHEMA, created_at_ns=40)
        self._damage({"d-other-trunc": TRUNCATED})
        self.assertEqual(_ids(self._enumerate(document_schema=SCHEMA, owner_id="alice")), ["a-alice"])
        self.assertEqual(_ids(self._enumerate(document_schema=SCHEMA, owner_id="bob", newest_first=True)),
                         ["b-bob"])

    def test_owner_index_present_by_name_but_unusable_falls_back_cleanly(self):
        damaged = self._build_mixed_store()
        # The owner index name exists but no longer covers the owner expression, so the indexed query
        # itself reaches a malformed row and must fall back instead of raising.
        connection = self._connect()
        try:
            with connection:
                connection.execute(f"CREATE INDEX {OWNER_INDEX} ON job_documents(document_schema)")
        finally:
            connection.close()
        self.assertTrue(damaged)
        self._assert_alice_pages(newest_first=False)
        self._assert_alice_pages(newest_first=True)


class OwnerQueryHealthyIndexTest(_StoreCase):
    @contextmanager
    def _recording(self):
        statements = []
        original = self.store._connection

        @contextmanager
        def recording_connection():
            with original() as connection:
                yield _RecordingConnection(connection, statements)

        self.store._connection = recording_connection
        try:
            yield statements
        finally:
            del self.store._connection

    def _assert_indexed_plan(self, statements):
        selects = [(sql, parameters) for sql, parameters in statements
                   if sql.lstrip().upper().startswith("SELECT * FROM JOB_DOCUMENTS")]
        self.assertEqual(len(selects), 1, "a healthy owner page must run exactly one row query")
        sql, parameters = selects[0]
        self.assertNotIn("UNION", sql.upper())
        connection = self._connect()
        try:
            plan = [str(row[-1]) for row in connection.execute("EXPLAIN QUERY PLAN " + sql, parameters)]
        finally:
            connection.close()
        self.assertTrue(any(f"USING INDEX {OWNER_INDEX}" in detail for detail in plan), plan)
        self.assertTrue(any(detail.startswith("SEARCH") for detail in plan), plan)
        for detail in plan:
            self.assertIsNone(re.search(r"\bSCAN\b.*\bjob_documents\b", detail), plan)
            self.assertNotIn("UNION", detail.upper(), plan)
            self.assertNotIn("COMPOUND", detail.upper(), plan)

    def _healthy_store(self):
        self._create("a-alice", "alice", created_at_ns=10)
        self._create("b-bob", "bob", created_at_ns=20)
        self._create("c-alice", "alice", created_at_ns=30)
        self._create("d-alice-other", "alice", schema=OTHER_SCHEMA, created_at_ns=40)
        self._create("e-alice", "alice", created_at_ns=50)

    def test_healthy_owner_query_uses_owner_index_without_scan_or_union(self):
        self._healthy_store()
        for newest_first in (False, True):
            with self._recording() as statements:
                rows = self._checked(document_schema=SCHEMA, owner_id="alice", newest_first=newest_first,
                                     limit=2)
            expected = ["e-alice", "c-alice"] if newest_first else ["a-alice", "c-alice"]
            self.assertEqual(_ids(rows), expected)
            self.assertTrue(all(row.error is None for row in rows))
            self._assert_indexed_plan(statements)
            with self._recording() as statements:
                rest = self._checked(document_schema=SCHEMA, owner_id="alice", newest_first=newest_first,
                                     limit=2, after_document_id=rows[-1].cursor)
            self.assertEqual(_ids(rest), ["a-alice"] if newest_first else ["e-alice"])
            self._assert_indexed_plan(statements)
            with self._recording() as statements:
                snapshots = self._enumerate(document_schema=SCHEMA, owner_id="alice", newest_first=newest_first)
            self.assertEqual(_ids(snapshots), ["e-alice", "c-alice", "a-alice"] if newest_first
                             else ["a-alice", "c-alice", "e-alice"])
            self._assert_indexed_plan(statements)

    def test_object_owner_never_matches_its_json_text(self):
        self._create("a-object-owner", {"a": 1}, created_at_ns=10)
        self._create("b-text-owner", '{"a":1}', created_at_ns=20)
        self._create("c-list-owner", ["x"], created_at_ns=30)
        self._create("d-text-list", '["x"]', created_at_ns=40)
        for newest_first in (False, True):
            self.assertEqual(_ids(self._checked(document_schema=SCHEMA, owner_id='{"a":1}',
                                                newest_first=newest_first)), ["b-text-owner"])
            self.assertEqual(_ids(self._enumerate(document_schema=SCHEMA, owner_id='{"a":1}',
                                                  newest_first=newest_first)), ["b-text-owner"])
            self.assertEqual(_ids(self._checked(document_schema=SCHEMA, owner_id='["x"]',
                                                newest_first=newest_first)), ["d-text-list"])
            self.assertEqual(_ids(self._enumerate(document_schema=SCHEMA, owner_id='["x"]',
                                                  newest_first=newest_first)), ["d-text-list"])

    def test_object_owner_never_matches_its_json_text_on_the_safe_scan(self):
        self._create("a-object-owner", {"a": 1}, created_at_ns=10)
        self._create("b-text-owner", '{"a":1}', created_at_ns=20)
        self._create("c-trunc", "alice", created_at_ns=30)
        self._damage({"c-trunc": TRUNCATED})
        for newest_first in (False, True):
            rows = self._checked(document_schema=SCHEMA, owner_id='{"a":1}', newest_first=newest_first)
            self.assertEqual(sorted(_ids(rows)), ["b-text-owner", "c-trunc"])
            valid = [row.document_id for row in rows if row.snapshot is not None]
            self.assertEqual(valid, ["b-text-owner"])

    def test_healthy_store_without_owner_filter_is_unchanged(self):
        self._healthy_store()
        rows = self._checked(document_schema=SCHEMA)
        self.assertEqual(_ids(rows), ["a-alice", "b-bob", "c-alice", "e-alice"])
        self.assertEqual(_ids(self._enumerate(newest_first=True)),
                         ["e-alice", "d-alice-other", "c-alice", "b-bob", "a-alice"])


OWNER = "capsule/cli29-alice"
OTHER_OWNER = "capsule/cli29-bob"
UNREADABLE = "creator_production.record_unreadable"


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _capsule(owner):
    return ApplicationServiceContext(request_id="cli29-" + uuid.uuid4().hex[:8],
                                     principal=ApplicationPrincipal.internal(owner, ()))


class CreatorProductionOwnerMalformedJsonTest(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.base = Path(self._temporary.name).resolve()
        with note._lock:
            note._places.clear()
            note._codes.clear()
        self._previous_log = model_call_watch.app_log()
        self.log = _Log()
        model_call_watch.use_log(self.log)
        self.store = DurableJobDocumentStore(self.base / "productions.sqlite3")
        self.runtime = CreatorProductionRuntime(None, VmeSpeechBatchRuntime(None, self.store), None, self.store)
        self.suffix = uuid.uuid4().hex[:8]

    def tearDown(self):
        try:
            model_call_watch.use_log(self._previous_log)
        finally:
            self._temporary.cleanup()

    def _add(self, name, owner):
        ident = f"{name}-cli29-{self.suffix}"
        document = {"production_id": ident, "owner_id": owner, "request_sha256": "cli29", "prepared": {},
                    "state": "completed", "stage": "done", "project": {"kind": "named", "name": "cli29-" + name},
                    "receipts": {}, "failure": None, "review": None, "review_token": None}
        self.store.create("production:" + ident, document, document_schema=PRODUCTION_SCHEMA,
                          document_schema_version=1, command_id="production:" + ident + ":create")
        return ident

    def _truncate(self, ident):
        connection = sqlite3.connect(self.store.database_path)
        try:
            with connection:
                connection.execute(f"DROP INDEX IF EXISTS {OWNER_INDEX}")
                current = bytes(connection.execute("SELECT current_json FROM job_documents WHERE document_id=?",
                                                   ("production:" + ident,)).fetchone()[0])
                connection.execute("UPDATE job_documents SET current_json=? WHERE document_id=?",
                                   (current[: len(current) // 2], "production:" + ident))
        finally:
            connection.close()
        return ident

    def _raw(self, ident):
        connection = sqlite3.connect(self.store.database_path)
        try:
            return connection.execute("SELECT current_json, current_sha256, revision FROM job_documents "
                                      "WHERE document_id=?", ("production:" + ident,)).fetchone()
        finally:
            connection.close()

    def _list_all(self, owner, *, limit):
        listed = []
        cursor = None
        for _ in range(20):
            payload = {"action": "list", "limit": limit}
            if cursor is not None:
                payload["after_document_id"] = cursor
            try:
                result = self.runtime.binding().handler(_capsule(owner), payload)
            except (sqlite3.OperationalError, JobDocumentError, ApplicationServiceError, KeyError,
                    TypeError, AttributeError) as exc:
                self.fail(f"production list broke on a truncated record: {type(exc).__name__}: {exc}")
            listed.extend(production["production_id"] for production in result["productions"])
            cursor = result["next_cursor"]
            if cursor is None:
                return listed
        self.fail("production list paging never ended")

    def test_multi_owner_production_list_survives_one_truncated_record(self):
        alice = [self._add("a1", OWNER), self._add("c2", OWNER), self._add("e3", OWNER)]
        bob = [self._add("b1", OTHER_OWNER), self._add("f2", OTHER_OWNER)]
        damaged = self._truncate(self._add("d-trunc", OWNER))
        before = self._raw(damaged)
        for limit in (100, 2):
            self.assertEqual(self._list_all(OWNER, limit=limit), sorted(alice))
            self.assertEqual(self._list_all(OTHER_OWNER, limit=limit), sorted(bob))
        noted = {row["correlation"].get("document_id") for row in self.log.rows
                 if row.get("event_type") == UNREADABLE}
        self.assertEqual(noted, {note._correlation_id("production:" + damaged)})
        self.assertEqual(self._raw(damaged), before)
        with self.assertRaises(JobDocumentIntegrityError):
            self.store.load("production:" + damaged)


def test_cli29_job_document_owner_malformed_json():
    """Plain entry point: the whole CLI29 suite passes with no failure and no error."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([
        loader.loadTestsFromTestCase(OwnerQueryMalformedJsonTest),
        loader.loadTestsFromTestCase(OwnerQueryHealthyIndexTest),
        loader.loadTestsFromTestCase(CreatorProductionOwnerMalformedJsonTest),
    ])
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
