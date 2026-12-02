"""CLI26: one damaged or malformed creator production record never breaks the production scans.

CreatorProductionRuntime.start (capacity), the vme.production list action (page and lookahead) and
shutdown read through enumerate_current_checked. A row that fails the store's integrity check (its
saved bytes changed under their hash) or whose verified document lacks the fields a scan reads is
noted as creator_production.record_unreadable and left exactly as saved: list skips it, start still
counts it toward the 100-record limit, shutdown counts it as needing cleanup. Cursors stay plain
document ids. status(production_id, owner) of the exact damaged id stays fail-closed.

Fixtures are real saved rows in a temporary store: damaged rows are real stored corruption,
malformed rows are validly sealed documents with missing or wrong-typed fields. No network.
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_rocko import log_failure_note as note
from agent_rocko import model_call_watch
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceError)
from agent_rocko.creator_production import (SCHEMA, CreatorProductionRuntime,
                                            CreatorProductionShutdownParticipant)
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentError
from agent_rocko.vme_speech_runtime import VmeSpeechBatchRuntime

UNREADABLE = "creator_production.record_unreadable"
OWNER = "capsule/cli26-owner"
HUMAN = "local-user-cli26"
SCAN_ERRORS = (JobDocumentError, KeyError, TypeError, AttributeError, ApplicationServiceError)


class _Log:
    """Records the rows note_failure writes through model_call_watch.app_log()."""

    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


class _Fabric:
    """Grants every capsule permission asked for, and records what was asked."""

    def __init__(self):
        self.asked = []

    def capsule_permission_allowed(self, *, principal_id, capsule_id, permission):
        self.asked.append((principal_id, capsule_id, permission))
        return True


def _context(principal):
    return ApplicationServiceContext(request_id="cli26-" + uuid.uuid4().hex[:8], principal=principal)


def _capsule(owner=OWNER):
    return _context(ApplicationPrincipal.internal(owner, ()))


def _human():
    return _context(ApplicationPrincipal(HUMAN, "http", (), True, False))


class CreatorProductionDamagedRowTest(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.base = Path(self._temporary.name).resolve()
        with note._lock:
            # Each test asserts its own per-row notes; the minute-long repeat guard is process-wide.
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

    # Fixtures -----------------------------------------------------------------------------------

    def _ident(self, name):
        return f"{name}-cli26-{self.suffix}"

    def _add(self, name, *, owner=OWNER, state="completed", drop=(), **changes):
        ident = self._ident(name)
        document = {"production_id": ident, "owner_id": owner, "request_sha256": "cli26", "prepared": {},
                    "state": state, "stage": "done", "project": {"kind": "named", "name": "cli26-" + name},
                    "receipts": {}, "failure": None, "review": None, "review_token": None}
        document.update(changes)
        for field in drop:
            document.pop(field)
        self.store.create("production:" + ident, document, document_schema=SCHEMA, document_schema_version=1,
                          command_id="production:" + ident + ":create")
        return ident

    def _raw(self, ident):
        connection = sqlite3.connect(self.store.database_path)
        try:
            return connection.execute("SELECT current_json, current_sha256, revision, deleted FROM job_documents "
                                      "WHERE document_id=?", ("production:" + ident,)).fetchone()
        finally:
            connection.close()

    def _damage(self, ident):
        connection = sqlite3.connect(self.store.database_path)
        try:
            with connection:
                current = connection.execute("SELECT current_json FROM job_documents WHERE document_id=?",
                                             ("production:" + ident,)).fetchone()[0]
                connection.execute("UPDATE job_documents SET current_json=? WHERE document_id=?",
                                   (bytes(current) + b" ", "production:" + ident))
        finally:
            connection.close()
        return ident

    def _unreadable_ids(self):
        return sorted(row["correlation"].get("document_id") for row in self.log.rows
                      if row.get("event_type") == UNREADABLE)

    @staticmethod
    def _noted(*idents):
        return sorted(note._correlation_id("production:" + ident) for ident in idents)

    # Calls: a scan failure fails the test instead of erroring it --------------------------------

    def _list(self, context, *, fabric=None, **payload):
        try:
            return self.runtime.binding(fabric=fabric).handler(context, {"action": "list", **payload})
        except SCAN_ERRORS as exc:
            self.fail(f"list broke on a damaged or malformed production row: {type(exc).__name__}")

    def _listed(self, result):
        self.assertEqual(set(result), {"productions", "next_cursor"})
        return [production["production_id"] for production in result["productions"]]

    def _shutdown(self):
        try:
            return CreatorProductionShutdownParticipant(self.runtime).stop()
        except SCAN_ERRORS as exc:
            self.fail(f"shutdown broke on a damaged or malformed production row: {type(exc).__name__}")

    # list ----------------------------------------------------------------------------------------

    def test_list_skips_damaged_row_and_keeps_healthy_ones(self):
        first = self._add("a-healthy")
        damaged = self._damage(self._add("b-damaged"))
        second = self._add("c-healthy", state="failed")
        before = self._raw(damaged)
        result = self._list(_capsule())
        self.assertEqual(self._listed(result), [first, second])
        self.assertIsNone(result["next_cursor"])
        self.assertEqual(result["productions"][0], {"production_id": first, "state": "completed",
                                                    "project": {"kind": "named", "name": "cli26-a-healthy"}})
        self.assertEqual(result["productions"][1]["state"], "failed")
        self.assertEqual(self._unreadable_ids(), self._noted(damaged))
        self.assertEqual(self._raw(damaged), before)

    def test_list_skips_structurally_malformed_rows(self):
        healthy = self._add("a-healthy")
        malformed = [
            self._add("b-no-state", drop=("state",)),
            self._add("c-int-state", state=7),
            self._add("d-empty-state", state=""),
            self._add("e-text-project", project="not-a-mapping"),
            self._add("f-no-project", drop=("project",)),
            self._add("g-no-production-id", drop=("production_id",)),
            self._add("h-int-production-id", production_id=5),
            self._add("i-other-production-id", production_id="someone-else"),
            self._add("j-no-receipts", drop=("receipts",)),
        ]
        result = self._list(_capsule())
        self.assertEqual(self._listed(result), [healthy])
        self.assertIsNone(result["next_cursor"])
        self.assertEqual(self._unreadable_ids(), self._noted(*malformed))

    def test_list_non_text_owner_with_fabric_is_skipped_before_access_check(self):
        healthy = self._add("a-healthy")
        number_owner = self._add("b-number-owner", owner=42)
        empty_owner = self._add("c-empty-owner", owner="")
        no_owner = self._add("d-no-owner", drop=("owner_id",))
        damaged = self._damage(self._add("e-damaged"))
        fabric = _Fabric()
        result = self._list(_human(), fabric=fabric)
        self.assertEqual(self._listed(result), [healthy])
        self.assertIsNone(result["next_cursor"])
        self.assertEqual(self._unreadable_ids(), self._noted(number_owner, empty_owner, no_owner, damaged))
        self.assertTrue(fabric.asked)
        self.assertTrue(all(capsule == OWNER.removeprefix("capsule/") for _, capsule, _ in fabric.asked))

    def test_list_terminal_damaged_lookahead_limit_one(self):
        healthy = self._add("a-healthy")
        damaged = self._damage(self._add("b-damaged"))
        first = self._list(_capsule(), limit=1)
        self.assertEqual(self._listed(first), [healthy])
        self.assertIs(type(first["next_cursor"]), str)
        self.assertEqual(first["next_cursor"], "production:" + healthy)
        second = self._list(_capsule(), limit=1, after_document_id=first["next_cursor"])
        self.assertEqual(self._listed(second), [])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(self._unreadable_ids(), self._noted(damaged))

    def test_list_terminal_damaged_row_limit_two(self):
        healthy = self._add("a-healthy")
        damaged = self._damage(self._add("b-damaged"))
        result = self._list(_capsule(), limit=2)
        self.assertEqual(self._listed(result), [healthy])
        self.assertIsNone(result["next_cursor"])
        self.assertEqual(self._unreadable_ids(), self._noted(damaged))

    def test_list_damaged_row_ends_page_with_plain_text_cursor(self):
        first = self._add("a-healthy")
        damaged = self._damage(self._add("b-damaged"))
        second = self._add("c-healthy")
        page = self._list(_capsule(), limit=2)
        self.assertEqual(self._listed(page), [first])
        self.assertIs(type(page["next_cursor"]), str)
        self.assertEqual(page["next_cursor"], "production:" + damaged)
        rest = self._list(_capsule(), limit=2, after_document_id=page["next_cursor"])
        self.assertEqual(self._listed(rest), [second])
        self.assertIsNone(rest["next_cursor"])
        self.assertEqual(self._unreadable_ids(), self._noted(damaged))

    def test_list_healthy_rows_unchanged(self):
        first, second = self._add("a-healthy"), self._add("b-healthy")
        self._add("c-other", owner="capsule/cli26-other")
        result = self._list(_capsule(), limit=1)
        self.assertEqual(self._listed(result), [first])
        self.assertEqual(result["next_cursor"], "production:" + first)
        rest = self._list(_capsule(), limit=1, after_document_id=result["next_cursor"])
        self.assertEqual(self._listed(rest), [second])
        self.assertIsNone(rest["next_cursor"])
        self.assertEqual(self._unreadable_ids(), [])

    # start ---------------------------------------------------------------------------------------

    def test_start_counts_damaged_row_toward_capacity(self):
        for index in range(99):
            self._add(f"a-healthy-{index:03d}")
        damaged = self._damage(self._add("b-damaged"))
        message = None
        try:
            self.runtime.start(_capsule(), {"production_id": self._ident("z-new"), "plan": {}})
        except ValueError as exc:
            message = str(exc)
        except SCAN_ERRORS as exc:
            self.fail(f"start broke on a damaged production row: {type(exc).__name__}")
        self.assertIsNotNone(message, "start admitted a 101st production record")
        self.assertIn("Forget completed production records", message)
        with self.assertRaises(KeyError):
            self.store.load("production:" + self._ident("z-new"))
        self.assertEqual(self._unreadable_ids(), self._noted(damaged))

    # shutdown ------------------------------------------------------------------------------------

    def test_stop_counts_damaged_and_malformed_rows_as_cleanup_required(self):
        self._add("a-cleanup", state="cleanup_required")
        self._add("b-completed")
        damaged = self._damage(self._add("c-damaged"))
        no_state = self._add("d-no-state", drop=("state",))
        int_state = self._add("e-int-state", state=3)
        result = self._shutdown()
        self.assertEqual(result, {"clean": True, "worker_alive": False, "cleanup_required_count": 4})
        self.assertEqual(self._unreadable_ids(), self._noted(damaged, no_state, int_state))

    def test_stop_healthy_rows_count_only_cleanup_required(self):
        self._add("a-cleanup", state="cleanup_required")
        self._add("b-completed")
        self.assertEqual(self._shutdown()["cleanup_required_count"], 1)
        self.assertEqual(self._unreadable_ids(), [])

    # exact status --------------------------------------------------------------------------------

    def test_exact_status_of_damaged_row_stays_fail_closed(self):
        damaged = self._damage(self._add("a-damaged"))
        before = self._raw(damaged)
        with self.assertRaises(JobDocumentError):
            self.runtime.status(damaged, OWNER)
        with self.assertRaises(JobDocumentError):
            self.runtime.binding().handler(_capsule(), {"action": "status", "production_id": damaged})
        self.assertEqual(self._raw(damaged), before)

    def test_exact_status_of_non_text_owner_row_is_not_found(self):
        ident = self._add("a-number-owner", owner=42)
        code = None
        try:
            self.runtime.binding(fabric=_Fabric()).handler(_human(), {"action": "status", "production_id": ident})
        except ApplicationServiceError as exc:
            code = exc.code
        except (JobDocumentError, KeyError, TypeError, AttributeError) as exc:
            self.fail(f"the access check broke on a non-text owner: {type(exc).__name__}")
        self.assertEqual(code, "production.not_found")


def test_cli26_creator_production_damaged_rows():
    """Plain entry point: the whole CLI26 case passes with no failure and no error."""
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CreatorProductionDamagedRowTest)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
