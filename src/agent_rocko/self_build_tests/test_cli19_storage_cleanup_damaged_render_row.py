"""CLI19: one integrity-damaged render record never stops storage cleanup from reading the rest.

storage_cleanup._render_records reads jobs/vme-render-operations.sqlite3 with
enumerate_current_checked. A row that fails the store's integrity check is left as saved and
fails closed: its own render's kept files stay "owner_unreadable", and so does every file no
readable record names (an orphan), since the damaged record may own it. The healthy ended
render around it is still read and stays cleanable. A render store that is not a database at
all still keeps every item "owner_unreadable".
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agent_rocko import storage_cleanup
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.vme_render_runtime import VME_RENDER_OPERATION_SCHEMA, VME_RENDER_OPERATION_SCHEMA_VERSION

DAY_NS = storage_cleanup.DAY_NS
NOW_NS = 30 * DAY_NS
PREFIX = "/".join(storage_cleanup.RENDER_FOLDER) + "/vme-render-"


def _sha(operation_id: str) -> str:
    return hashlib.sha256(operation_id.encode("utf-8")).hexdigest()


def _settings() -> dict:
    return {"readable": True, **storage_cleanup.KEEP_DEFAULTS, "keep_work_days": 1, "project_copy_days": 14}


def _render_row(rows) -> dict:
    for row in rows:
        if row["id"] == storage_cleanup.RENDER_TEMPORARIES:
            return row
    raise AssertionError("no render temporaries row")


class StorageCleanupDamagedRenderRowTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.state_root = Path(os.path.realpath(self._temporary.name)) / "state"
        self.state_root.mkdir()
        self.records_path = self.state_root.joinpath(*storage_cleanup.RENDER_RECORDS)
        self.folder = self.state_root.joinpath(*storage_cleanup.RENDER_FOLDER)
        self.folder.mkdir(parents=True)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _temporaries(self, operation_id: str, *, work: bool) -> None:
        sha = _sha(operation_id)
        (self.folder / f"vme-render-{sha}.mp4").write_bytes(b"partial render " + operation_id.encode("utf-8"))
        if work:
            work_folder = self.folder / f"vme-render-{sha}.work"
            work_folder.mkdir()
            (work_folder / "segment.bin").write_bytes(b"segment")

    def _create(self, store: DurableJobDocumentStore, operation_id: str, *, created_at_ns: int) -> None:
        store.create(
            "vme-render:" + operation_id,
            {"operation_id": operation_id, "state": "completed", "execution_phase": None, "failure_code": None},
            document_schema=VME_RENDER_OPERATION_SCHEMA,
            document_schema_version=VME_RENDER_OPERATION_SCHEMA_VERSION,
            command_id=f"create-{operation_id}",
            created_at_ns=created_at_ns,
        )

    def _raw_row(self, document_id: str) -> tuple:
        connection = sqlite3.connect(self.records_path)
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents WHERE document_id=?",
                (document_id,),
            ).fetchone()
        finally:
            connection.close()

    def _damaged_store(self) -> None:
        store = DurableJobDocumentStore(self.records_path)
        self._create(store, "r-damaged", created_at_ns=DAY_NS)
        self._create(store, "r-done", created_at_ns=DAY_NS + 1)
        connection = sqlite3.connect(self.records_path)
        try:
            with connection:
                connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                                   ("0" * 64, "vme-render:r-damaged"))
        finally:
            connection.close()
        for operation_id in ("r-damaged", "r-done", "r-orphan"):
            self._temporaries(operation_id, work=True)

    def test_damaged_row_fails_closed_while_healthy_render_stays_cleanable(self) -> None:
        self._damaged_store()
        damaged_before = self._raw_row("vme-render:r-damaged")

        try:
            records, unmatched = storage_cleanup._render_records(self.state_root, lambda: False)
        except Exception as exc:  # The unrepaired reader stops here: report it as a failure.
            self.fail(f"_render_records failed on one damaged render record: {type(exc).__name__}: {exc}")
        self.assertIs(unmatched, True)
        done = records.get(_sha("r-done"))
        self.assertIsNotNone(done)
        self.assertEqual(done["document_id"], "vme-render:r-done")
        self.assertEqual(done["state"], "completed")
        self.assertFalse(done["named_twice"])
        damaged = records.get(_sha("r-damaged"))
        self.assertIsNotNone(damaged)
        self.assertTrue(damaged["named_twice"])
        self.assertEqual(storage_cleanup._render_owner(records, unmatched, _sha("r-damaged"))[1], "owner_unreadable")
        self.assertEqual(storage_cleanup._render_owner(records, unmatched, _sha("r-orphan"))[1], "owner_unreadable")
        self.assertIsNone(storage_cleanup._render_owner(records, unmatched, _sha("r-done"))[1])

        planned = storage_cleanup.plan(self.state_root, [storage_cleanup.RENDER_TEMPORARIES],
                                       {"older_than_days": 1}, now_ns=NOW_NS)
        self.assertEqual([item["id"] for item in planned["items"]], [PREFIX + _sha("r-done")])
        self.assertEqual([item["record"] for item in planned["items"]], ["vme-render:r-done"])
        row = _render_row(planned["rows"])
        self.assertEqual(row["count"], 3)
        self.assertEqual(row["would_free_count"], 1)
        self.assertEqual(set(row["protected"]), {"owner_unreadable"})
        self.assertEqual(row["protected"]["owner_unreadable"]["count"], 2)  # r-damaged and r-orphan

        listed = storage_cleanup.inventory(self.state_root, settings=_settings(), now_ns=NOW_NS,
                                           measure_folders=False)
        row = _render_row(listed["categories"])
        self.assertEqual(row["count"], 3)
        self.assertEqual(row["would_free_count"], 1)
        self.assertEqual(set(row["protected"]), {"owner_unreadable"})
        self.assertEqual(row["protected"]["owner_unreadable"]["count"], 2)

        # Read only: the damaged record and every kept file are still as saved.
        self.assertEqual(self._raw_row("vme-render:r-damaged"), damaged_before)
        for operation_id in ("r-damaged", "r-done", "r-orphan"):
            self.assertTrue((self.folder / f"vme-render-{_sha(operation_id)}.mp4").is_file())

    def test_render_store_that_is_not_a_database_keeps_every_item(self) -> None:
        self.records_path.parent.mkdir(parents=True, exist_ok=True)
        self.records_path.write_bytes(b"not a database" * 100)
        for operation_id in ("r-damaged", "r-done", "r-orphan"):
            self._temporaries(operation_id, work=True)

        planned = storage_cleanup.plan(self.state_root, [storage_cleanup.RENDER_TEMPORARIES],
                                       {"older_than_days": 1}, now_ns=NOW_NS)
        self.assertEqual(planned["items"], [])
        row = _render_row(planned["rows"])
        self.assertEqual(row["count"], 3)
        self.assertEqual(row["would_free_count"], 0)
        self.assertEqual(set(row["protected"]), {"owner_unreadable"})
        self.assertEqual(row["protected"]["owner_unreadable"]["count"], 3)

        listed = storage_cleanup.inventory(self.state_root, settings=_settings(), now_ns=NOW_NS,
                                           measure_folders=False)
        row = _render_row(listed["categories"])
        self.assertEqual(row["would_free_count"], 0)
        self.assertEqual(row["protected"]["owner_unreadable"]["count"], 3)


if __name__ == "__main__":
    unittest.main()
