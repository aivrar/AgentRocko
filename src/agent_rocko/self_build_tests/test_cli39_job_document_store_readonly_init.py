"""Exercise job-document store initialization and reopening."""

import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentError


class StoreInitializationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "store.db"
        self.store = DurableJobDocumentStore(self.path)

    def test_writer(self):
        snapshot = self.store.create("doc", {"value": 42}, document_schema="sample",
                                     document_schema_version=1, command_id="create")
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            try:
                reopened = DurableJobDocumentStore(self.path, busy_timeout_ms=50)
            except sqlite3.OperationalError as exc:
                self.fail(f"Reopening under a writer failed: {exc}")
            finally:
                writer.rollback()
        self.assertEqual(reopened.load("doc"), snapshot)

    def test_new_database(self):
        with closing(sqlite3.connect(self.path)) as db:
            objects = set(db.execute("SELECT type, name FROM sqlite_master"))
            self.assertTrue({("table", "job_documents"), ("table", "job_document_changes"),
                             ("index", "job_document_owner_created"),
                             ("index", "job_document_changes_time")} <= objects)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("delete",))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_missing_index(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP INDEX job_document_owner_created")
        DurableJobDocumentStore(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIn(("job_document_owner_created",), list(db.execute(
                "SELECT name FROM sqlite_master WHERE type='index'")))

    def test_unsupported_version(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(JobDocumentError, "schema is unsupported"):
            DurableJobDocumentStore(self.path)

    def test_wal(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        DurableJobDocumentStore(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("delete",))

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_permissions(self):
        self.path.parent.chmod(0o755)
        self.path.chmod(0o644)
        DurableJobDocumentStore(self.path)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        with patch("agent_rocko.job_document_store.os.chmod") as mock_chmod:
            DurableJobDocumentStore(self.path)
            mock_chmod.assert_not_called()


def test_store_initialization():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StoreInitializationTests)
    result = unittest.TestResult()
    suite.run(result)
    if not result.wasSuccessful():
        raise AssertionError(result.failures + result.errors)
