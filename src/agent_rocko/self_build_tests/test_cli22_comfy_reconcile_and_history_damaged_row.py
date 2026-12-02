"""CLI22: one damaged Comfy operation row never stops reconcile or paged history.

reconcile_active_resource_operations and history list through enumerate_current_checked.
A row that fails the store's integrity check is noted, left as saved, and skipped; healthy
rows around it still run. Exact-id history stays fail-closed via load().
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from agent_rocko import comfy_workflow_runtime as cwr
from agent_rocko.comfy_api import ComfyInputArtifactBinding
from agent_rocko.job_document_store import (
    DurableJobDocumentStore,
    JobDocumentError,
    JobDocumentIntegrityError,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory


class _InputStaging:
    def relative_input_name(self, *args, **kwargs):
        raise AssertionError("not used in this test")

    def stage_input(self, *args, **kwargs):
        raise AssertionError("not used in this test")

    def cleanup_inputs(self, *args, **kwargs):
        raise AssertionError("not used in this test")


def _private_worker_instances() -> cwr.PrivateWorkerComfyInstanceProvider:
    return cwr.PrivateWorkerComfyInstanceProvider.__new__(cwr.PrivateWorkerComfyInstanceProvider)


def _healthy_document(operation_id: str) -> dict:
    binding = ComfyInputArtifactBinding(
        artifact_id="sha256:" + hashlib.sha256(operation_id.encode("utf-8")).hexdigest(),
        node_id="1",
        input_name="image",
    )
    document = {
        "schema_version": cwr.COMFY_OPERATION_DOCUMENT_VERSION,
        "operation_id": operation_id,
        "job_id": f"comfy:{operation_id}",
        "owner_id": "owner-cli22",
        "idempotency_key": f"idem-{operation_id}",
        "instance_id": "instance-cli22",
        "worker_id": "worker-cli22",
        "worker_generation": 1,
        "workflow_sha256": "a" * 64,
        "state": "completed",
        "phase": cwr.PRODUCT_LIFECYCLE_PHASES[-1],
        "attempt": 1,
        "prompt_id": None,
        "client_id": "ar-" + "b" * 32,
        "progress_truth": "unknown",
        "progress_fraction": None,
        "cancellation_truth": "known",
        "cleanup_truth": "unknown",
        "resource_request": {},
        "artifact_ids": [],
        "donor_provenance": {
            "input_artifacts": [
                {**binding.as_dict(), "reference_id": cwr._input_reference_id(operation_id, binding)}
            ],
        },
        "failure": None,
        "final_receipt": None,
        "lifecycle": cwr._phase_document(),
    }
    assert set(document) == cwr._COMFY_DOCUMENT_FIELDS
    return document


class ComfyReconcileAndHistoryDamagedRowTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        self.database_path = root / "operations.sqlite3"
        self.store = DurableJobDocumentStore(self.database_path)
        self.artifacts = ProductArtifactStore(root / "artifacts")
        self.log = OperationDebugLog(root / "logs")
        self.cleanup_calls: list[str] = []
        self.suffix = uuid.uuid4().hex[:12]
        self.healthy_a = f"cli22-a-healthy-{self.suffix}"
        self.damaged_id = f"cli22-b-damaged-{self.suffix}"
        self.healthy_b = f"cli22-c-healthy-{self.suffix}"
        self.malformed_id = f"cli22-d-malformed-{self.suffix}"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _create(self, document_id: str, document: dict, *, created_at_ns: int) -> None:
        self.store.create(
            document_id,
            document,
            document_schema=cwr.COMFY_OPERATION_DOCUMENT_SCHEMA,
            document_schema_version=cwr.COMFY_OPERATION_DOCUMENT_VERSION,
            command_id=f"create-{document_id}",
            created_at_ns=created_at_ns,
        )

    def _raw_row(self, document_id: str) -> tuple:
        connection = sqlite3.connect(self.database_path)
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents "
                "WHERE document_id=?",
                (document_id,),
            ).fetchone()
        finally:
            connection.close()

    def _damage(self, document_id: str) -> None:
        connection = sqlite3.connect(self.database_path)
        try:
            with connection:
                connection.execute(
                    "UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                    ("0" * 64, document_id),
                )
        finally:
            connection.close()

    def _record_cleanup(self, runtime, snapshot, *, release_reason):
        self.cleanup_calls.append(snapshot.document_id)

    def _seed(self) -> None:
        self._create(self.healthy_a, _healthy_document(self.healthy_a), created_at_ns=1_000)
        self._create(self.damaged_id, _healthy_document(self.damaged_id), created_at_ns=2_000)
        self._create(self.healthy_b, _healthy_document(self.healthy_b), created_at_ns=3_000)
        self._create(
            self.malformed_id,
            {"operation_id": self.malformed_id, "state": "completed", "unexpected": True},
            created_at_ns=4_000,
        )
        self._damage(self.damaged_id)

    def _start(self) -> cwr.ComfyWorkflowRuntime:
        try:
            with mock.patch.object(
                cwr.ComfyWorkflowRuntime,
                "_persist_terminal_cleanup",
                lambda runtime, snapshot, *, release_reason: self._record_cleanup(
                    runtime, snapshot, release_reason=release_reason
                ),
            ):
                return cwr.ComfyWorkflowRuntime(
                    self.store,
                    self.artifacts,
                    _private_worker_instances(),
                    operation_directory=ProductOperationProjectionDirectory(),
                    operation_log=self.log,
                    input_staging=_InputStaging(),
                )
        except Exception as exc:
            self.fail(
                f"Comfy runtime startup failed on a damaged or malformed row: {type(exc).__name__}: {exc}"
            )

    def _enable_reconcile(self, runtime: cwr.ComfyWorkflowRuntime) -> list[str]:
        lease = mock.Mock()
        lease.capability_id = "comfy.workflows"
        lease.status = "admitted"
        runtime.resource_authority = mock.Mock()
        runtime.resource_authority.get.return_value = lease
        reconciled: list[str] = []

        def _reconcile(operation_id: str):
            reconciled.append(operation_id)
            return {"operation_id": operation_id, "outcome": "skipped"}

        runtime.reconcile_resource_operation = _reconcile
        return reconciled

    def _reconcile(self, runtime: cwr.ComfyWorkflowRuntime, **kwargs):
        try:
            return runtime.reconcile_active_resource_operations(**kwargs)
        except Exception as exc:
            self.fail(
                f"Comfy reconcile failed on a damaged or malformed row: {type(exc).__name__}: {exc}"
            )

    def _history(self, runtime: cwr.ComfyWorkflowRuntime, **kwargs):
        try:
            page = runtime.history(**kwargs)
        except Exception as exc:
            self.fail(
                f"Comfy history failed on a damaged or malformed row: {type(exc).__name__}: {exc}"
            )
        try:
            json.dumps(page)
        except TypeError as exc:
            self.fail(f"Comfy history page is not JSON-serializable: {exc}")
        return page

    def _logged(self, event_type: str) -> tuple:
        try:
            return self.log.tail(limit=50, event_type=event_type)
        except Exception as exc:
            self.fail(f"operation log could not be read: {type(exc).__name__}: {exc}")

    def test_reconcile_skips_damaged_row_and_pages_with_string_cursor(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged_id)
        healthy_a_before = self._raw_row(self.healthy_a)
        healthy_b_before = self._raw_row(self.healthy_b)
        runtime = self._start()
        reconciled_ids = self._enable_reconcile(runtime)

        first = self._reconcile(runtime, limit=1)
        self.assertEqual(first["scanned"], 1)
        self.assertEqual(first["reconciled"], 1)
        self.assertEqual(first["retained_on_error"], 0)
        self.assertIsInstance(first["next_after_document_id"], str)
        self.assertEqual(first["next_after_document_id"], self.healthy_a)
        self.assertFalse(first["cycle_complete"])
        self.assertEqual(reconciled_ids, [self.healthy_a])

        second = self._reconcile(
            runtime, after_document_id=first["next_after_document_id"], limit=1
        )
        self.assertEqual(second["scanned"], 1)
        self.assertEqual(second["reconciled"], 0)
        self.assertEqual(second["retained_on_error"], 1)
        self.assertIsInstance(second["next_after_document_id"], str)
        self.assertEqual(second["next_after_document_id"], self.damaged_id)
        self.assertNotIn(self.damaged_id, reconciled_ids)

        third = self._reconcile(
            runtime, after_document_id=second["next_after_document_id"], limit=1
        )
        self.assertEqual(third["scanned"], 1)
        self.assertEqual(third["reconciled"], 1)
        self.assertEqual(third["retained_on_error"], 0)
        self.assertIsInstance(third["next_after_document_id"], str)
        self.assertEqual(third["next_after_document_id"], self.healthy_b)
        self.assertEqual(reconciled_ids, [self.healthy_a, self.healthy_b])

        full = self._reconcile(runtime, limit=16)
        self.assertEqual(full["enabled"], True)
        self.assertEqual(full["scanned"], 4)
        self.assertEqual(full["reconciled"], 2)
        self.assertGreaterEqual(full["retained_on_error"], 1)
        self.assertTrue(full["cycle_complete"])
        self.assertIsNone(full["next_after_document_id"])
        self.assertEqual(set(reconciled_ids), {self.healthy_a, self.healthy_b})
        self.assertNotIn(self.damaged_id, reconciled_ids)
        self.assertNotIn(self.malformed_id, reconciled_ids)

        self.assertEqual(self._raw_row(self.damaged_id), damaged_before)
        self.assertEqual(self._raw_row(self.healthy_a), healthy_a_before)
        self.assertEqual(self._raw_row(self.healthy_b), healthy_b_before)
        self.assertGreaterEqual(len(self._logged("job_document.saved_record_damaged")), 1)
        self.assertGreaterEqual(len(self._logged("comfy.workflow.reconcile_retained")), 1)

    def test_history_skips_damaged_and_malformed_rows_and_pages_with_json(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged_id)
        malformed_before = self._raw_row(self.malformed_id)
        runtime = self._start()

        for compact in (False, True):
            page = self._history(runtime, limit=25, compact=compact)
            self.assertEqual(set(page), {"operations", "next_cursor", "refreshes_runtime"})
            self.assertIs(page["refreshes_runtime"], False)
            self.assertIsNone(page["next_cursor"])
            ids = [item["operation_id"] for item in page["operations"]]
            self.assertEqual(ids, [self.healthy_a, self.healthy_b])
            self.assertNotIn(self.damaged_id, ids)
            self.assertNotIn(self.malformed_id, ids)

        first = self._history(runtime, limit=1)
        self.assertEqual([item["operation_id"] for item in first["operations"]], [self.healthy_a])
        self.assertIsInstance(first["next_cursor"], str)
        self.assertEqual(first["next_cursor"], self.healthy_a)

        second = self._history(runtime, limit=1, after_document_id=first["next_cursor"])
        self.assertEqual(second["operations"], [])
        self.assertIsInstance(second["next_cursor"], str)
        self.assertEqual(second["next_cursor"], self.damaged_id)

        third = self._history(runtime, limit=1, after_document_id=second["next_cursor"])
        self.assertEqual([item["operation_id"] for item in third["operations"]], [self.healthy_b])
        self.assertIsInstance(third["next_cursor"], str)
        self.assertEqual(third["next_cursor"], self.healthy_b)

        fourth = self._history(runtime, limit=1, after_document_id=third["next_cursor"])
        self.assertEqual(fourth["operations"], [])
        self.assertIsInstance(fourth["next_cursor"], str)
        self.assertEqual(fourth["next_cursor"], self.malformed_id)

        fifth = self._history(runtime, limit=1, after_document_id=fourth["next_cursor"])
        self.assertEqual(fifth["operations"], [])
        self.assertIsNone(fifth["next_cursor"])

        self.assertEqual(self._raw_row(self.damaged_id), damaged_before)
        self.assertEqual(self._raw_row(self.malformed_id), malformed_before)
        self.assertGreaterEqual(len(self._logged("job_document.saved_record_damaged")), 1)
        self.assertGreaterEqual(len(self._logged("comfy.history_record_skipped")), 1)

    def test_history_exact_damaged_id_fails_closed(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged_id)
        runtime = self._start()
        with self.assertRaises((JobDocumentIntegrityError, JobDocumentError)):
            runtime.history(operation_id=self.damaged_id)
        self.assertEqual(self._raw_row(self.damaged_id), damaged_before)


if __name__ == "__main__":
    unittest.main()
