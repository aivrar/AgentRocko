"""CLI34: one damaged Comfy catalog recovery-journal row or unreadable target never stops catalog startup."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import comfy_workflow_catalog as catalog_module
from agent_rocko import comfy_workflow_recovery as recovery_module
from agent_rocko.artifact_budget import CATEGORIES
from agent_rocko.comfy_workflow_catalog import (
    COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
    ComfyWorkflowCatalog,
    ComfyWorkflowCatalogConflict,
    ComfyWorkflowCatalogError,
)
from agent_rocko.comfy_workflow_recovery import (
    ComfyWorkflowRecoveryError,
    ComfyWorkflowRecoveryIntegrityError,
    ComfyWorkflowReferenceIntent,
)
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactReference,
    ProductArtifactStore,
)


GRAPH = {"1": {"class_type": "PreviewImage", "inputs": {}}}
INTENT_UNREADABLE = "comfy.workflow_catalog.recovery_intent_unreadable"
TARGET_UNREADABLE = "comfy.workflow_catalog.recovery_target_unreadable"
REFERENCE_BOUND = 16 * 1024
ZERO_COUNTS = {
    "recovered_intents": 0,
    "committed_intents_reconciled": 0,
    "uncommitted_intents_rolled_back": 0,
}
ONE_ROLLED_BACK = {
    "recovered_intents": 1,
    "committed_intents_reconciled": 0,
    "uncommitted_intents_rolled_back": 1,
}


class ComfyRecoveryDamagedRowTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        artifact_root = root / "artifacts"
        artifact_root.mkdir(mode=0o700)
        # artifact_budget reads this policy; a zero free-space reserve keeps the test
        # independent of the sandbox disk size.
        (artifact_root / "storage-budget.json").write_text(
            json.dumps(
                {
                    "total_bytes": None,
                    "minimum_free_bytes": 0,
                    "categories": dict.fromkeys(CATEGORIES),
                }
            ),
            encoding="utf-8",
        )
        self.store = DurableJobDocumentStore(root / "catalog.sqlite3")
        self.artifacts = ProductArtifactStore(artifact_root)
        self.log = OperationDebugLog(root / "logs")
        self.catalog = ComfyWorkflowCatalog(
            self.store, self.artifacts, operation_log=self.log
        )
        self.journal = self.catalog.recovery_journal

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # -- fixtures -----------------------------------------------------------

    def _save(self, workflow_id: str) -> None:
        self.catalog.save(
            workflow_id=workflow_id,
            owner_id="owner-cli34",
            name=f"Workflow {workflow_id}",
            description="",
            tags=["demo"],
            workflow=GRAPH,
            expected_revision=0,
            idempotency_key=f"cli34-{workflow_id}",
        )

    def _seed(self, *workflow_ids: str) -> None:
        # Every catalog save runs recovery first, so all saves precede the intents.
        for workflow_id in workflow_ids:
            self._save(workflow_id)

    def _current_reference(self, workflow_id: str) -> ProductArtifactReference:
        snapshot = self.store.load(workflow_id)
        reference = self.artifacts.get_reference(snapshot.document["artifact_reference_id"])
        self.assertIsNotNone(reference)
        return reference

    def _pending_update(self, workflow_id: str, *, prepared_at_ns: int):
        """A durable r1->r2 update interrupted after its r2 reference was written."""

        r1 = self._current_reference(workflow_id)
        digest = r1.artifact_id.removeprefix("sha256:")
        r2 = ProductArtifactReference(
            reference_id=f"comfy-workflow:{workflow_id}:r2:{digest[:16]}",
            artifact_id=r1.artifact_id,
            owner_kind="system",
            owner_id=f"comfy-workflow:{workflow_id}",
            purpose="catalog-revision",
            created_at_ns=r1.created_at_ns,
            retain_until_ns=None,
        )
        intent = ComfyWorkflowReferenceIntent.create(
            operation="save",
            workflow_id=workflow_id,
            expected_revision=1,
            target_revision=2,
            command_id=f"cli34-save-{workflow_id}",
            document_sha256="c" * 64,
            new_reference=r2,
            release_reference=r1,
            prepared_at_ns=prepared_at_ns,
        )
        self.assertTrue(self.journal.prepare(intent))
        self.artifacts.ensure_reference(r2)
        return intent, r1, r2

    def _committed_intent(self, workflow_id: str, *, prepared_at_ns: int):
        """A durable create whose catalog commit landed before its intent resolved."""

        snapshot = self.store.load(workflow_id)
        change = self.store.history(workflow_id, limit=1)[0]
        intent = ComfyWorkflowReferenceIntent.create(
            operation="save",
            workflow_id=workflow_id,
            expected_revision=0,
            target_revision=1,
            command_id=change.command_id,
            document_sha256=snapshot.change_token,
            new_reference=self._current_reference(workflow_id),
            release_reference=None,
            prepared_at_ns=prepared_at_ns,
        )
        self.assertTrue(self.journal.prepare(intent))
        return intent

    def _journal_sql(self, sql: str, params: tuple = (), *, raw_text: bool = False) -> list[tuple]:
        connection = sqlite3.connect(self.journal.database_path)
        if raw_text:
            # Malformed UTF-8 TEXT can only be compared as the exact saved bytes.
            connection.text_factory = bytes
        try:
            with connection:
                return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def _raw_row(self, intent_id, *, text_bytes: bool = False) -> tuple | None:
        # text_bytes matches an intent_id saved as TEXT holding these exact bytes.
        rows = self._journal_sql(
            "SELECT * FROM comfy_workflow_reference_intents WHERE intent_id="
            + ("CAST(? AS TEXT)" if text_bytes else "?"),
            (intent_id,),
            raw_text=True,
        )
        return rows[0] if rows else None

    def _damage_document(self, workflow_id: str) -> None:
        connection = sqlite3.connect(self.store.database_path)
        try:
            with connection:
                current = connection.execute(
                    "SELECT current_json FROM job_documents WHERE document_id=?",
                    (workflow_id,),
                ).fetchone()[0]
                connection.execute(
                    "UPDATE job_documents SET current_json=? WHERE document_id=?",
                    (bytes(current) + b" ", workflow_id),
                )
        finally:
            connection.close()

    # -- guarded calls: a crash on the old code is a failure, never an error --

    def _start(self):
        with mock.patch.object(catalog_module, "note_failure") as noted:
            try:
                catalog = ComfyWorkflowCatalog(
                    self.store, self.artifacts, operation_log=self.log
                )
            except Exception as exc:  # noqa: BLE001 - the regression under test
                self.fail(f"catalog startup crashed on a damaged row: {type(exc).__name__}")
        return catalog, noted

    def _recover(self, catalog: ComfyWorkflowCatalog | None = None):
        with mock.patch.object(catalog_module, "note_failure") as noted:
            try:
                counts = (catalog or self.catalog).recover_pending_references()
            except Exception as exc:  # noqa: BLE001 - the regression under test
                self.fail(f"recovery crashed on a damaged row: {type(exc).__name__}")
        return dict(counts), noted

    def _assert_fails_closed(self, expected, call) -> BaseException:
        try:
            call()
        except expected as exc:
            return exc
        except Exception as exc:  # noqa: BLE001 - reported as a failure
            self.fail(f"expected {expected}, got {type(exc).__name__}")
        self.fail("damaged state was read without failing closed")

    def _assert_strict_reads_fail_closed(self, intent: ComfyWorkflowReferenceIntent) -> None:
        """pending(), prepare() and require() never skip or crash on the damaged row."""

        self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, self.journal.pending)
        self._assert_fails_closed(
            ComfyWorkflowRecoveryIntegrityError, lambda: self.journal.prepare(intent)
        )
        with self.journal.exclusive() as transaction:
            self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, transaction.pending)
            self._assert_fails_closed(
                ComfyWorkflowRecoveryIntegrityError, lambda: transaction.require(intent)
            )

    def _assert_notes(self, noted, code: str, correlations: list[dict], errors) -> None:
        self.assertEqual(noted.call_count, len(correlations))
        words = set()
        for call, correlation, error_type in zip(
            sorted(noted.call_args_list, key=lambda c: c.kwargs["correlation"]["intent_id"]),
            sorted(correlations, key=lambda c: c["intent_id"]),
            errors,
        ):
            self.assertEqual(call.args[0], code)
            self.assertEqual(len(call.args), 2)
            self.assertIsInstance(call.args[1], str)
            words.add(call.args[1])
            self.assertNotIn(correlation["intent_id"], call.args[1])
            self.assertEqual(
                set(call.kwargs),
                {"component", "error", "code", "correlation", "log", "collection"},
            )
            self.assertEqual(call.kwargs["component"], "comfy_workflow_catalog")
            self.assertEqual(call.kwargs["code"], code)
            self.assertEqual(call.kwargs["correlation"], correlation)
            self.assertIs(call.kwargs["log"], self.log)
            self.assertEqual(call.kwargs["collection"], COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA)
            self.assertIsInstance(call.kwargs["error"], error_type)
            self.assertNotIsInstance(call.kwargs["error"], ComfyWorkflowCatalogConflict)
        self.assertLessEqual(len(words), 1)

    @staticmethod
    def _noted_error(noted, intent_id: str) -> BaseException:
        matches = [
            call.kwargs["error"]
            for call in noted.call_args_list
            if call.kwargs["correlation"]["intent_id"] == intent_id
        ]
        assert len(matches) == 1, matches
        return matches[0]

    # -- tests --------------------------------------------------------------

    def test_healthy_journal_recovers_exact_counts_without_noting(self) -> None:
        counts, noted = self._recover()
        self.assertEqual(counts, ZERO_COUNTS)
        self.assertEqual(noted.call_count, 0)

        self._seed("healthy-committed", "healthy-pending")
        committed = self._committed_intent("healthy-committed", prepared_at_ns=10)
        pending, _r1, r2 = self._pending_update("healthy-pending", prepared_at_ns=20)
        counts, noted = self._recover()
        self.assertEqual(
            counts,
            {
                "recovered_intents": 2,
                "committed_intents_reconciled": 1,
                "uncommitted_intents_rolled_back": 1,
            },
        )
        self.assertEqual(noted.call_count, 0)
        self.assertIsNone(self._raw_row(committed.intent_id))
        self.assertIsNone(self._raw_row(pending.intent_id))
        self.assertIsNone(self.artifacts.get_reference(r2.reference_id))
        self.assertEqual(self.journal.pending(), ())

        _catalog, noted = self._start()
        self.assertEqual(noted.call_count, 0)

    def test_tampered_hash_row_is_noted_kept_and_healthy_rows_still_recover(self) -> None:
        self._seed("alpha", "beta", "gamma")
        healthy, _r1, healthy_r2 = self._pending_update("alpha", prepared_at_ns=10)
        tampered, r1, r2 = self._pending_update("beta", prepared_at_ns=20)
        committed = self._committed_intent("gamma", prepared_at_ns=30)
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET intent_sha256=? WHERE intent_id=?",
            ("0" * 64, tampered.intent_id),
        )
        damaged_row = self._raw_row(tampered.intent_id)

        _catalog, noted = self._start()
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            [{"intent_id": tampered.intent_id}],
            [ComfyWorkflowRecoveryIntegrityError],
        )
        self.assertEqual(self._raw_row(tampered.intent_id), damaged_row)
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self._raw_row(committed.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        self.assertEqual(self.artifacts.get_reference(r1.reference_id), r1)
        self.assertEqual(self.artifacts.get_reference(r2.reference_id), r2)

        counts, noted = self._recover()
        self.assertEqual(counts, ZERO_COUNTS)
        self.assertEqual(noted.call_count, 1)
        self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, self.journal.pending)

    def test_malformed_and_deeply_nested_reference_json_rows_are_noted(self) -> None:
        self._seed("malformed", "nested", "healthy")
        malformed, _m1, malformed_r2 = self._pending_update("malformed", prepared_at_ns=10)
        nested, _n1, nested_r2 = self._pending_update("nested", prepared_at_ns=20)
        healthy, _h1, healthy_r2 = self._pending_update("healthy", prepared_at_ns=30)
        # Deep nesting that still fits the 16 KiB reference bound; newer Pythons
        # parse it, so the parser's RecursionError is raised for this payload only.
        nested_json = b"[" * 8000 + b"]" * 8000
        self.assertLessEqual(len(nested_json), REFERENCE_BOUND)
        real_loads = json.loads

        def loads(value, *args, **kwargs):
            if isinstance(value, (bytes, bytearray)) and bytes(value) == nested_json:
                raise RecursionError("maximum recursion depth exceeded")
            return real_loads(value, *args, **kwargs)

        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET new_reference_json=? WHERE intent_id=?",
            (b"{not json", malformed.intent_id),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET release_reference_json=? WHERE intent_id=?",
            (nested_json, nested.intent_id),
        )
        rows = {i.intent_id: self._raw_row(i.intent_id) for i in (malformed, nested)}

        with mock.patch.object(json, "loads", side_effect=loads):
            counts, noted = self._recover()
        self.assertEqual(counts, ONE_ROLLED_BACK)
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            [{"intent_id": malformed.intent_id}, {"intent_id": nested.intent_id}],
            [ComfyWorkflowRecoveryIntegrityError] * 2,
        )
        self.assertIsInstance(self._noted_error(noted, nested.intent_id).__cause__, RecursionError)
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        self.assertEqual(self.artifacts.get_reference(malformed_r2.reference_id), malformed_r2)
        self.assertEqual(self.artifacts.get_reference(nested_r2.reference_id), nested_r2)

        with mock.patch.object(json, "loads", side_effect=loads):
            _catalog, noted = self._start()
            self.assertEqual(noted.call_count, 2)
            self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, self.journal.pending)

            # With the malformed row gone, the nested row alone must still fail the
            # strict read closed as an integrity error, never a bare RecursionError.
            self._journal_sql(
                "DELETE FROM comfy_workflow_reference_intents WHERE intent_id=?",
                (malformed.intent_id,),
            )
            self.assertEqual(
                self._journal_sql("SELECT intent_id FROM comfy_workflow_reference_intents"),
                [(nested.intent_id,)],
            )
            error = self._assert_fails_closed(
                ComfyWorkflowRecoveryIntegrityError, self.journal.pending
            )
            self.assertIsInstance(error.__cause__, RecursionError)
            with self.journal.exclusive() as transaction:
                error = self._assert_fails_closed(
                    ComfyWorkflowRecoveryIntegrityError, transaction.pending
                )
            self.assertIsInstance(error.__cause__, RecursionError)
        self.assertEqual(self._raw_row(nested.intent_id), rows[nested.intent_id])

    def test_malformed_utf8_text_rows_are_noted_and_healthy_rows_still_recover(self) -> None:
        self._seed("bad-command", "bad-id", "utf8-healthy")
        bad_command, c1, c2 = self._pending_update("bad-command", prepared_at_ns=10)
        bad_id, i1, i2 = self._pending_update("bad-id", prepared_at_ns=20)
        healthy, _h1, healthy_r2 = self._pending_update("utf8-healthy", prepared_at_ns=30)
        # CAST keeps the exact bytes as TEXT, so sqlite3 cannot decode them to str.
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents "
            "SET command_id=CAST(X'636c6933342dff' AS TEXT) WHERE intent_id=?",
            (bad_command.intent_id,),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents "
            "SET intent_id=CAST(X'636f6d6679ff' AS TEXT) WHERE intent_id=?",
            (bad_id.intent_id,),
        )
        bad_id_key = b"comfy\xff"
        self.assertEqual(
            self._journal_sql(
                "SELECT typeof(command_id) FROM comfy_workflow_reference_intents "
                "WHERE intent_id=?",
                (bad_command.intent_id,),
            ),
            [("text",)],
        )
        command_row = self._raw_row(bad_command.intent_id)
        id_row = self._raw_row(bad_id_key, text_bytes=True)
        self.assertIsNotNone(id_row)
        expected_notes = [
            {"intent_id": bad_command.intent_id},
            {"intent_id": "comfy\\xff"},
        ]

        catalog, noted = self._start()
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            expected_notes,
            [ComfyWorkflowRecoveryIntegrityError] * 2,
        )
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        self.assertEqual(self._raw_row(bad_command.intent_id), command_row)
        self.assertEqual(self._raw_row(bad_id_key, text_bytes=True), id_row)
        for reference in (c1, c2, i1, i2):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)

        counts, noted = self._recover(catalog)
        self.assertEqual(counts, ZERO_COUNTS)
        self.assertEqual(noted.call_count, 2)
        self._assert_strict_reads_fail_closed(bad_command)
        self.assertEqual(self._raw_row(bad_command.intent_id), command_row)
        self.assertEqual(self._raw_row(bad_id_key, text_bytes=True), id_row)

    def test_oversized_and_padded_values_are_damage_and_never_reconciled(self) -> None:
        self._seed("oversized", "padded", "oversized-text", "size-healthy")
        oversized, o1, o2 = self._pending_update("oversized", prepared_at_ns=10)
        padded, p1, p2 = self._pending_update("padded", prepared_at_ns=20)
        long_text, t1, t2 = self._pending_update("oversized-text", prepared_at_ns=30)
        healthy, _h1, healthy_r2 = self._pending_update("size-healthy", prepared_at_ns=40)
        new_json = self._raw_row(oversized.intent_id)[8]
        release_json = self._raw_row(padded.intent_id)[9]
        self.assertIsInstance(new_json, bytes)
        # Whitespace padding rebuilds the same typed reference on a naive read.
        self.assertEqual(json.loads(new_json + b" " * REFERENCE_BOUND), json.loads(new_json))
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET new_reference_json=? WHERE intent_id=?",
            (new_json + b" " * REFERENCE_BOUND, oversized.intent_id),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET release_reference_json=? WHERE intent_id=?",
            (release_json + b" ", padded.intent_id),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET command_id=? WHERE intent_id=?",
            ("x" * 4096, long_text.intent_id),
        )
        rows = {i.intent_id: self._raw_row(i.intent_id) for i in (oversized, padded, long_text)}
        expected_notes = [{"intent_id": i.intent_id} for i in (oversized, padded, long_text)]

        catalog, noted = self._start()
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            expected_notes,
            [ComfyWorkflowRecoveryIntegrityError] * 3,
        )
        # The byte bound is enforced in SQL before the value reaches Python.
        for intent, column in ((oversized, "new_reference_json"), (long_text, "command_id")):
            error = self._noted_error(noted, intent.intent_id)
            self.assertIn(f"{column} exceeds its byte bound", str(error))
            self.assertIsNone(error.__cause__)
        self.assertIn(
            "not canonical JSON", str(self._noted_error(noted, padded.intent_id).__cause__)
        )
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        for reference in (o1, o2, p1, p2, t1, t2):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)

        counts, noted = self._recover(catalog)
        self.assertEqual(counts, ZERO_COUNTS)
        self.assertEqual(noted.call_count, 3)
        for intent in (oversized, padded):
            with self.subTest(intent=intent.workflow_id):
                self._assert_strict_reads_fail_closed(intent)
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)

    def test_json_null_reference_blob_before_healthy_rows_is_damage(self) -> None:
        self._seed("null-new", "null-release", "null-healthy", "null-sql-healthy")
        null_new, n1, n2 = self._pending_update("null-new", prepared_at_ns=10)
        null_release = self._committed_intent("null-release", prepared_at_ns=20)
        healthy, _h1, healthy_r2 = self._pending_update("null-healthy", prepared_at_ns=30)
        # A creation intent legitimately stores its absent prior reference as SQL NULL.
        sql_null = self._committed_intent("null-sql-healthy", prepared_at_ns=40)
        self.assertEqual(
            self._journal_sql(
                "SELECT typeof(release_reference_json) FROM comfy_workflow_reference_intents "
                "WHERE intent_id=?",
                (sql_null.intent_id,),
            ),
            [("null",)],
        )
        # JSON null BLOBs are never written; one in place of a required reference
        # or of an absent SQL NULL reference is damage, not an absent reference.
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET new_reference_json=? WHERE intent_id=?",
            (b"null", null_new.intent_id),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET release_reference_json=? WHERE intent_id=?",
            (b"null", null_release.intent_id),
        )
        damaged = (null_new, null_release)
        for intent in damaged:
            self.assertIn(b"null", self._raw_row(intent.intent_id))
        rows = {i.intent_id: self._raw_row(i.intent_id) for i in damaged}
        kept_reference = self._current_reference("null-release")

        # Startup still reconciles the later healthy rows past the damaged ones.
        catalog, noted = self._start()
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            [{"intent_id": i.intent_id} for i in damaged],
            [ComfyWorkflowRecoveryIntegrityError] * 2,
        )
        for intent in damaged:
            error = self._noted_error(noted, intent.intent_id)
            self.assertNotIsInstance(error.__cause__, AttributeError)
            self.assertIsInstance(error.__cause__, ValueError)
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self._raw_row(sql_null.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        for reference in (n1, n2, kept_reference):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)

        counts, noted = self._recover(catalog)
        self.assertEqual(counts, ZERO_COUNTS)
        self.assertEqual(noted.call_count, 2)
        # The strict read still fails closed as an integrity error, never AttributeError.
        error = self._assert_fails_closed(
            ComfyWorkflowRecoveryIntegrityError, self.journal.pending
        )
        self.assertNotIsInstance(error.__cause__, AttributeError)
        for intent in damaged:
            with self.subTest(intent=intent.workflow_id):
                self._assert_strict_reads_fail_closed(intent)
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)

    def test_fractional_sqlite_integers_are_damage_not_truncated(self) -> None:
        self._seed("fractional-revision", "fractional-prepared")
        revisions, r1, r2 = self._pending_update("fractional-revision", prepared_at_ns=10)
        prepared, p1, p2 = self._pending_update("fractional-prepared", prepared_at_ns=20)
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents "
            "SET expected_revision=1.5, target_revision=2.5 WHERE intent_id=?",
            (revisions.intent_id,),
        )
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET prepared_at_ns=20.5 WHERE intent_id=?",
            (prepared.intent_id,),
        )
        rows = {i.intent_id: self._raw_row(i.intent_id) for i in (revisions, prepared)}
        self.assertIsInstance(rows[revisions.intent_id][4], float)
        self.assertIsInstance(rows[prepared.intent_id][10], float)
        expected_notes = [
            {"intent_id": revisions.intent_id},
            {"intent_id": prepared.intent_id},
        ]

        # Startup with the fractional rows already persisted is the regression.
        catalog, noted = self._start()
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            expected_notes,
            [ComfyWorkflowRecoveryIntegrityError] * 2,
        )
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        for reference in (r1, r2, p1, p2):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)

        counts, noted = self._recover(catalog)
        self.assertEqual(counts, ZERO_COUNTS)
        self._assert_notes(
            noted,
            INTENT_UNREADABLE,
            expected_notes,
            [ComfyWorkflowRecoveryIntegrityError] * 2,
        )
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        for reference in (r1, r2, p1, p2):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)
        self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, self.journal.pending)

    def test_unreadable_targets_are_noted_and_keep_intent_and_references(self) -> None:
        self._seed("target-damaged", "target-malformed", "target-healthy")
        damaged, d1, d2 = self._pending_update("target-damaged", prepared_at_ns=10)
        malformed, m1, m2 = self._pending_update("target-malformed", prepared_at_ns=20)
        healthy, _h1, healthy_r2 = self._pending_update("target-healthy", prepared_at_ns=30)
        self._damage_document("target-damaged")
        self.store.save(
            "target-malformed",
            {"schema_version": 1, "workflow_id": "target-malformed", "unexpected": True},
            expected_revision=1,
            command_id="cli34-malformed",
        )
        rows = {i.intent_id: self._raw_row(i.intent_id) for i in (damaged, malformed)}

        counts, noted = self._recover()
        self.assertEqual(counts, ONE_ROLLED_BACK)
        self._assert_notes(
            noted,
            TARGET_UNREADABLE,
            [
                {"intent_id": damaged.intent_id, "workflow_id": "target-damaged"},
                {"intent_id": malformed.intent_id, "workflow_id": "target-malformed"},
            ],
            [
                error
                for _, error in sorted(
                    [
                        (damaged.intent_id, JobDocumentIntegrityError),
                        (malformed.intent_id, ComfyWorkflowCatalogError),
                    ]
                )
            ],
        )
        self.assertIsNone(self._raw_row(healthy.intent_id))
        self.assertIsNone(self.artifacts.get_reference(healthy_r2.reference_id))
        for intent_id, row in rows.items():
            self.assertEqual(self._raw_row(intent_id), row)
        for reference in (d1, d2, m1, m2):
            self.assertEqual(self.artifacts.get_reference(reference.reference_id), reference)

        _catalog, noted = self._start()
        self.assertEqual(noted.call_count, 2)
        self._assert_fails_closed(JobDocumentIntegrityError, lambda: self.catalog.get("target-damaged"))
        self._assert_fails_closed(ComfyWorkflowCatalogError, lambda: self.catalog.get("target-malformed"))
        self._assert_fails_closed(
            JobDocumentIntegrityError, lambda: self._save("after-damaged-target")
        )

    def test_save_and_delete_stay_fail_closed_on_a_damaged_row(self) -> None:
        self._seed("kept", "tampered")
        tampered, _r1, _r2 = self._pending_update("tampered", prepared_at_ns=10)
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET document_sha256=? WHERE intent_id=?",
            ("d" * 64, tampered.intent_id),
        )
        row = self._raw_row(tampered.intent_id)
        self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, lambda: self._save("new"))
        self._assert_fails_closed(
            ComfyWorkflowRecoveryIntegrityError,
            lambda: self.catalog.delete(
                workflow_id="kept",
                expected_revision=1,
                idempotency_key="cli34-delete-kept",
                confirmation="delete:kept:1",
            ),
        )
        self.assertEqual(self.store.load("kept").revision, 1)
        self.assertEqual(self._raw_row(tampered.intent_id), row)
        self._assert_fails_closed(KeyError, lambda: self.store.load("new"))

    def test_conflicts_and_artifact_errors_still_stop_recovery(self) -> None:
        self._seed("conflicted")
        pending, _r1, r2 = self._pending_update("conflicted", prepared_at_ns=10)
        for error in (
            ProductArtifactConflict("reference belongs to another owner"),
            ComfyWorkflowCatalogConflict("catalog conflict"),
            ComfyWorkflowRecoveryError("recovery disagreement"),
            KeyboardInterrupt(),
        ):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(
                    ComfyWorkflowCatalog, "_intent_was_committed", side_effect=error
                ), mock.patch.object(catalog_module, "note_failure") as noted:
                    with self.assertRaises(type(error)):
                        self.catalog.recover_pending_references()
                    with self.assertRaises(type(error)):
                        ComfyWorkflowCatalog(self.store, self.artifacts, operation_log=self.log)
                self.assertEqual(noted.call_count, 0)
                self.assertIsNotNone(self._raw_row(pending.intent_id))
                self.assertEqual(self.artifacts.get_reference(r2.reference_id), r2)

    def test_pending_checked_reports_every_row_without_raising(self) -> None:
        check_type = getattr(recovery_module, "ComfyWorkflowRecoveryIntentCheck", None)
        if check_type is None:
            self.fail("ComfyWorkflowRecoveryIntentCheck is not exported")
        self.assertIn("ComfyWorkflowRecoveryIntentCheck", recovery_module.__all__)
        self.assertTrue(dataclasses.is_dataclass(check_type))
        if not callable(getattr(self.journal, "pending_checked", None)):
            self.fail("journal has no pending_checked()")

        self._seed("checked-healthy", "checked-damaged")
        healthy, _h1, _h2 = self._pending_update("checked-healthy", prepared_at_ns=10)
        damaged, _d1, _d2 = self._pending_update("checked-damaged", prepared_at_ns=20)
        self._journal_sql(
            "UPDATE comfy_workflow_reference_intents SET intent_id=? WHERE intent_id=?",
            (b"\x01\xff", damaged.intent_id),
        )
        checks = self.journal.pending_checked()
        self.assertEqual(len(checks), 2)
        self.assertTrue(all(type(check) is check_type for check in checks))
        self.assertEqual(checks[0].intent_id, healthy.intent_id)
        self.assertEqual(checks[0].intent, healthy)
        self.assertIsNone(checks[0].error)
        self.assertEqual(checks[1].intent_id, str(b"\x01\xff"))
        self.assertIsNone(checks[1].intent)
        self.assertIsInstance(checks[1].error, ComfyWorkflowRecoveryIntegrityError)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            checks[0].intent_id = "changed"
        self.assertIsNotNone(self._raw_row(b"\x01\xff"))
        self._assert_fails_closed(ComfyWorkflowRecoveryIntegrityError, self.journal.pending)

        with self.journal.exclusive() as transaction:
            self.assertEqual(
                [check.intent_id for check in transaction.pending_checked()],
                [healthy.intent_id, str(b"\x01\xff")],
            )


if __name__ == "__main__":
    unittest.main()
