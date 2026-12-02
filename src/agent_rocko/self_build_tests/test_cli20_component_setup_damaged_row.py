"""CLI20: one damaged component setup record never stops the setup controller from starting or reading the rest.

ComponentSetupJobs reads jobs.sqlite3 with enumerate_current_checked. A row that fails the store's
integrity check (or whose document is unusable) is left exactly as saved: start skips it and still
marks a healthy unfinished setup "interrupted"; status and list keep working for healthy records;
the damaged record's own status fails closed. Installer cleanup cannot be proven for a record that
cannot be read, so new work and owner release stay refused.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from agent_rocko.component_setup_jobs import MAX_JOBS, SCHEMA, ComponentSetupJobs
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentError, JobDocumentIntegrityError

CLEANUP_MESSAGE = "Component setup needs exact installer cleanup before new work or owner release"
RUNNING_ID = "component-setup-" + "1" * 40
DONE_ID = "component-setup-" + "2" * 40
DAMAGED_ID = "component-setup-" + "3" * 40
UNUSABLE_ID = "component-setup-" + "4" * 40


class _NoPackManager:
    """Enable-style records need no installer; any installer use would be a test failure."""

    def __getattr__(self, name):
        raise AssertionError(f"pack manager was used: {name}")


def _document(job_id: str, state: str, created_at_ns: int) -> dict:
    return {"schema_version": 1, "job_id": job_id, "owner_id": "user",
            "request": {"enable_component_id": "component.example"}, "request_sha256": "0" * 64,
            "state": state, "cancel_requested": False, "message": "Saved for the test",
            "component_ids": ["component.example"], "created_at_ns": created_at_ns,
            "updated_at_ns": created_at_ns, "deadline_ns": created_at_ns + 3600 * 10**9}


class ComponentSetupDamagedRowTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name)) / "component-setup"
        self.root.mkdir(mode=0o700)
        self.database = self.root / "jobs.sqlite3"
        self.jobs = None

    def tearDown(self) -> None:
        jobs = self.jobs
        if jobs is not None and jobs._owner_fd is not None:
            try:
                jobs.stop()
            except Exception:
                pass  # stop() fails closed while a damaged record remains; release the owner lock here.
            if jobs._owner_fd is not None:
                os.close(jobs._owner_fd)
                jobs._owner_fd = None
        self._temporary.cleanup()

    def _seed(self, *, unusable: bool = False) -> None:
        store = DurableJobDocumentStore(self.database)
        now = time.time_ns()
        for offset, (job_id, state) in enumerate(((RUNNING_ID, "installing"), (DONE_ID, "completed"),
                                                   (DAMAGED_ID, "installing"))):
            store.create(job_id, _document(job_id, state, now + offset), document_schema=SCHEMA,
                         document_schema_version=1, command_id=job_id + ":create")
        if unusable:
            document = _document(UNUSABLE_ID, "installing", now + 3)
            document["state"] = 7  # Passes the integrity check, but its state is not usable.
            store.create(UNUSABLE_ID, document, document_schema=SCHEMA, document_schema_version=1,
                         command_id=UNUSABLE_ID + ":create")
        connection = sqlite3.connect(self.database)
        try:
            with connection:
                connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                                   ("0" * 64, DAMAGED_ID))
        finally:
            connection.close()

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

    def _open(self) -> ComponentSetupJobs:
        try:
            self.jobs = ComponentSetupJobs(self.root, pack_manager=_NoPackManager())
        except JobDocumentError as exc:  # The unrepaired controller stops here: report it as a failure.
            self.fail(f"ComponentSetupJobs failed to start beside one damaged record: {type(exc).__name__}: {exc}")
        return self.jobs

    def _healthy_reads(self, jobs: ComponentSetupJobs) -> None:
        try:
            running = jobs.status(RUNNING_ID)
            done = jobs.status(DONE_ID)
            listed = jobs.list()
        except JobDocumentError as exc:
            self.fail(f"healthy setup reads failed beside one damaged record: {type(exc).__name__}: {exc}")
        self.assertEqual(running["job_id"], RUNNING_ID)
        self.assertEqual(running["state"], "interrupted")
        self.assertTrue(running["inspection_required"])
        self.assertEqual(done["job_id"], DONE_ID)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(set(listed), {"jobs", "limit", "available", "maximum_active", "automatic_model_loading"})
        self.assertEqual(listed["limit"], MAX_JOBS)
        self.assertIs(listed["available"], True)
        self.assertEqual(listed["maximum_active"], 1)
        self.assertIs(listed["automatic_model_loading"], False)
        states = {job["job_id"]: job["state"] for job in listed["jobs"]}
        self.assertEqual(states, {RUNNING_ID: "interrupted", DONE_ID: "completed"})
        for job in listed["jobs"]:
            self.assertEqual(job["component_ids"], ["component.example"])
            self.assertEqual(job["component_count"], 1)

    def _new_work_refused(self, jobs: ComponentSetupJobs) -> None:
        with self.assertRaises(RuntimeError) as caught:
            jobs._assert_cleanup_settled()
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        with self.assertRaises(RuntimeError) as caught:
            jobs._enqueue("component-setup-" + "5" * 40, "user", {"enable_component_id": "component.other"},
                          lambda: False, {"component_ids": ["component.other"], "message": "Queued"})
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        with self.assertRaises(RuntimeError) as caught:
            jobs.submit_enable("component.other", idempotency_key="cli20-new-work", owner_id="user")
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        with self.assertRaises(RuntimeError) as caught:
            jobs.stop()
        self.assertEqual(str(caught.exception), CLEANUP_MESSAGE)
        self.assertIsNotNone(jobs._owner_fd)  # Owner release was refused, not half-done.
        self.assertFalse(jobs._active)

    def test_damaged_row_is_skipped_on_start_while_new_work_fails_closed(self) -> None:
        self._seed()
        damaged_before = self._raw_row(DAMAGED_ID)
        done_before = self._raw_row(DONE_ID)

        jobs = self._open()
        self.assertEqual(self._raw_row(DAMAGED_ID), damaged_before)
        self.assertEqual(self._raw_row(DONE_ID), done_before)
        self.assertNotEqual(self._raw_row(RUNNING_ID)[2], 1)  # Healthy unfinished setup was closed.

        self._healthy_reads(jobs)

        with self.assertRaises(JobDocumentIntegrityError):
            jobs.status(DAMAGED_ID)

        self._new_work_refused(jobs)

        self.assertEqual(self._raw_row(DAMAGED_ID), damaged_before)
        self.assertEqual(self._row_count(), 3)  # No new setup record was admitted.

    def test_unusable_row_is_left_as_saved_and_blocks_new_work(self) -> None:
        self._seed(unusable=True)
        unusable_before = self._raw_row(UNUSABLE_ID)
        damaged_before = self._raw_row(DAMAGED_ID)

        jobs = self._open()
        self.assertEqual(self._raw_row(UNUSABLE_ID), unusable_before)
        self.assertEqual(self._raw_row(DAMAGED_ID), damaged_before)

        self._healthy_reads(jobs)
        self._new_work_refused(jobs)

        self.assertEqual(self._raw_row(UNUSABLE_ID), unusable_before)
        self.assertEqual(self._raw_row(DAMAGED_ID), damaged_before)
        self.assertEqual(self._row_count(), 4)


if __name__ == "__main__":
    unittest.main()
