"""CLI54: a readable component setup record that cannot be closed never stops the setup controller from starting.

ComponentSetupJobs.__init__ closes every saved unfinished setup as "interrupted". A record whose document
reads fine but whose identity differs (its job_id is not its document id, or its document id is not a setup
id), or whose save fails, cannot be closed. Start notes it to the composition's operation log as
component_setup.restart_record_skipped, leaves it exactly as saved, and still closes healthy siblings that the
store lists after it. A hash-mismatched row is noted as component_setup.record_unreadable to the same log.
status() of the bad record stays fail-closed, and while the bad record remains, _assert_cleanup_settled refuses
new work and owner release. cli.py hands composition.operation_log to the controller.

Fixtures are real saved rows in a temporary store. No network.
"""

from __future__ import annotations

import ast
import os
import sqlite3
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from agent_rocko.component_setup_jobs import SCHEMA, ComponentSetupJobs
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError

SKIPPED = "component_setup.restart_record_skipped"
UNREADABLE = "component_setup.record_unreadable"
UNSETTLED = "component_setup.record_unsettled"
CLEANUP_MESSAGE = "Component setup needs exact installer cleanup before new work or owner release"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"


def _setup_id(first: str) -> str:
    # Fresh per test, so note_failure's per-key repeat guard never hides a row this test expects. The first hex
    # digit fixes the store's document_id order: "0" rows are listed before "f" rows.
    return "component-setup-" + first + (uuid.uuid4().hex + uuid.uuid4().hex)[:39]


class _Log:
    """Records the rows note_failure writes."""

    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def events(self, event_type):
        return [row for row in self.rows if row.get("event_type") == event_type]


class _NoPackManager:
    """Enable-style records need no installer; any installer use would be a test failure."""

    def __getattr__(self, name):
        raise AssertionError(f"pack manager was used: {name}")


def _document(job_id: str, state: str, created_at_ns: int) -> dict:
    return {"schema_version": 1, "job_id": job_id, "owner_id": "user",
            "request": {"enable_component_id": "component.example"}, "request_sha256": "0" * 64,
            "state": state, "cancel_requested": False, "message": "Saved for the CLI54 test",
            "component_ids": ["component.example"], "created_at_ns": created_at_ns,
            "updated_at_ns": created_at_ns, "deadline_ns": created_at_ns + 3600 * 10**9}


class TestCli54ComponentSetupStartupSkip(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name)) / "component-setup"
        self.root.mkdir(mode=0o700)
        self.database = self.root / "jobs.sqlite3"
        self.jobs = None
        self.log = _Log()

    def tearDown(self) -> None:
        jobs = self.jobs
        if jobs is not None and getattr(jobs, "_owner_fd", None) is not None:
            try:
                jobs.stop()
            except Exception:
                pass  # stop() fails closed while a bad record remains; release the owner lock here.
            if jobs._owner_fd is not None:
                os.close(jobs._owner_fd)
                jobs._owner_fd = None
        self._temporary.cleanup()

    def _create(self, store, document_id, document) -> None:
        store.create(document_id, document, document_schema=SCHEMA, document_schema_version=1,
                     command_id=document_id + ":create")

    def _raw_row(self, document_id: str) -> tuple:
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents WHERE document_id=?",
                (document_id,),
            ).fetchone()
        finally:
            connection.close()

    def _row_count(self) -> int:
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute("SELECT COUNT(*) FROM job_documents").fetchone()[0]
        finally:
            connection.close()

    def _assert_listed_first(self, store, bad_id: str, good_id: str) -> None:
        # Start must continue past the skipped row: it is listed before its healthy sibling.
        order = [checked.document_id for checked in store.enumerate_current_checked(document_schema=SCHEMA)]
        self.assertLess(order.index(bad_id), order.index(good_id), order)

    def _open(self) -> ComponentSetupJobs:
        try:
            self.jobs = ComponentSetupJobs(self.root, pack_manager=_NoPackManager(), operation_log=self.log)
        except (TypeError, ValueError) as exc:  # The unrepaired controller stops here: report it as a failure.
            self.fail(f"ComponentSetupJobs failed to start beside one unclosable record: "
                      f"{type(exc).__name__}: {exc}")
        return self.jobs

    def _assert_skipped(self, bad_id: str) -> None:
        rows = self.log.events(SKIPPED)
        self.assertEqual(len(rows), 1, self.log.rows)
        row = rows[0]
        self.assertEqual(row["component"], "component_setup_jobs")
        self.assertEqual(row["level"], "WARNING")
        self.assertEqual(row["details"]["failure"]["code"], SKIPPED)
        self.assertEqual(row["message"],
                         "A saved component setup record could not be closed at start; it was left as saved.")
        self.assertIn("document_id", row["correlation"])
        self.assertTrue(row["correlation"]["document_id"])

    def _assert_healthy_interrupted(self, jobs, good_id: str) -> None:
        good = jobs.status(good_id)
        self.assertEqual(good["job_id"], good_id)
        self.assertEqual(good["state"], "interrupted")
        self.assertTrue(good["inspection_required"])
        self.assertNotEqual(self._raw_row(good_id)[2], 1)  # Saved again with a new revision.

    def _assert_new_work_refused(self, jobs, bad_id: str, bad_before: tuple) -> None:
        rows_before = self._row_count()
        with self.assertRaises(RuntimeError) as caught:
            jobs._assert_cleanup_settled()
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        unsettled = self.log.events(UNSETTLED)
        self.assertTrue(unsettled, self.log.rows)
        self.assertEqual(unsettled[0]["component"], "component_setup_jobs")
        self.assertEqual(unsettled[0]["details"]["failure"]["code"], UNSETTLED)
        with self.assertRaises(RuntimeError) as caught:
            jobs.submit_enable("component.other", idempotency_key="cli54-" + uuid.uuid4().hex, owner_id="user")
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        with self.assertRaises(RuntimeError) as caught:
            jobs.stop()
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        self.assertIsNotNone(jobs._owner_fd)  # Owner release was refused, not half-done.
        self.assertFalse(jobs._active)
        self.assertEqual(self._row_count(), rows_before)  # No new setup record was admitted.
        self.assertEqual(self._raw_row(bad_id), bad_before)  # Refusal never repairs the bad row.

    def test_mismatched_job_id_is_skipped_and_healthy_sibling_is_closed(self) -> None:
        bad_id, good_id = _setup_id("0"), _setup_id("f")
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        self._create(store, good_id, _document(good_id, "installing", now))
        mismatched = _document(bad_id, "downloading", now + 1)
        mismatched["job_id"] = _setup_id("8")  # Readable, unfinished, but its identity differs from its row.
        self._create(store, bad_id, mismatched)
        self._assert_listed_first(store, bad_id, good_id)
        bad_before = self._raw_row(bad_id)

        jobs = self._open()

        self._assert_skipped(bad_id)
        self.assertEqual(self._raw_row(bad_id), bad_before)  # Left exactly as saved.
        self._assert_healthy_interrupted(jobs, good_id)
        with self.assertRaises(ValueError):
            jobs.status(bad_id)  # The bad record itself stays strict.
        self.assertEqual(self._raw_row(bad_id), bad_before)
        self._assert_new_work_refused(jobs, bad_id, bad_before)

    def test_invalid_document_id_is_skipped_and_healthy_sibling_is_closed(self) -> None:
        good_id = _setup_id("f")
        bad_id = "component-setup-0legacy-" + uuid.uuid4().hex  # Not a setup id: fails _ID.fullmatch.
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        self._create(store, good_id, _document(good_id, "installing", now))
        self._create(store, bad_id, _document(bad_id, "queued", now + 1))
        self._assert_listed_first(store, bad_id, good_id)
        bad_before = self._raw_row(bad_id)

        jobs = self._open()

        self._assert_skipped(bad_id)
        self.assertEqual(self._raw_row(bad_id), bad_before)
        self._assert_healthy_interrupted(jobs, good_id)
        with self.assertRaises(ValueError):
            jobs.status(bad_id)
        self.assertEqual(self._raw_row(bad_id), bad_before)
        self._assert_new_work_refused(jobs, bad_id, bad_before)

    def test_failed_save_is_skipped_and_unfinished_row_blocks_new_work(self) -> None:
        bad_id, good_id = _setup_id("0"), _setup_id("f")
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        self._create(store, good_id, _document(good_id, "installing", now))
        self._create(store, bad_id, _document(bad_id, "downloading", now + 1))
        self._assert_listed_first(store, bad_id, good_id)
        bad_before = self._raw_row(bad_id)
        original_save = DurableJobDocumentStore.save

        def save(store_self, document_id, *args, **kwargs):
            if document_id == bad_id:
                raise OSError("simulated save failure")
            return original_save(store_self, document_id, *args, **kwargs)

        with mock.patch.object(DurableJobDocumentStore, "save", save):
            jobs = self._open()

        self._assert_skipped(bad_id)
        self.assertEqual(self._raw_row(bad_id), bad_before)  # Still "downloading", exactly as saved.
        self._assert_healthy_interrupted(jobs, good_id)
        self.assertEqual(jobs.status(bad_id)["state"], "downloading")  # Identity is valid: status still reads it.
        self._assert_new_work_refused(jobs, bad_id, bad_before)

    def test_healthy_rows_alone_still_settle(self) -> None:
        good_id, done_id = _setup_id("1"), _setup_id("2")
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        self._create(store, good_id, _document(good_id, "installing", now))
        self._create(store, done_id, _document(done_id, "completed", now + 1))

        jobs = self._open()

        self.assertEqual(self.log.events(SKIPPED), [])
        self._assert_healthy_interrupted(jobs, good_id)
        jobs._assert_cleanup_settled()  # No bad record: the gate does not over-refuse.
        self.assertEqual(self.log.events(UNSETTLED), [])
        self.assertEqual(jobs.stop(), {"controller_stopped": True, "active_setups": 0})
        self.assertIsNone(jobs._owner_fd)

    def test_hash_mismatched_row_is_noted_to_operation_log(self) -> None:
        damaged_id, good_id = _setup_id("0"), _setup_id("f")
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        self._create(store, good_id, _document(good_id, "installing", now))
        self._create(store, damaged_id, _document(damaged_id, "installing", now + 1))
        connection = sqlite3.connect(self.database)
        try:
            with connection:
                connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                                   ("0" * 64, damaged_id))
        finally:
            connection.close()
        damaged_before = self._raw_row(damaged_id)

        jobs = self._open()

        unreadable = self.log.events(UNREADABLE)
        self.assertTrue(unreadable, self.log.rows)
        self.assertEqual(unreadable[0]["component"], "component_setup_jobs")
        self.assertEqual(unreadable[0]["details"]["failure"]["code"], UNREADABLE)
        self.assertEqual(self.log.events(SKIPPED), [])
        self.assertEqual(self._raw_row(damaged_id), damaged_before)
        self._assert_healthy_interrupted(jobs, good_id)
        with self.assertRaises(JobDocumentIntegrityError):
            jobs.status(damaged_id)
        with self.assertRaises(RuntimeError):
            jobs._assert_cleanup_settled()
        self.assertEqual(self._raw_row(damaged_id), damaged_before)

    def test_cli_passes_operation_log_to_component_setup_jobs(self) -> None:
        tree = ast.parse(CLI_PATH.read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "ComponentSetupJobs"]
        self.assertEqual(len(calls), 1)
        keywords = {keyword.arg: keyword.value for keyword in calls[0].keywords}
        self.assertIn("operation_log", keywords)
        self.assertEqual(ast.unparse(keywords["operation_log"]), "composition.operation_log")


def test_cli54_component_setup_startup_skip():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli54ComponentSetupStartupSkip)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == 6, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
