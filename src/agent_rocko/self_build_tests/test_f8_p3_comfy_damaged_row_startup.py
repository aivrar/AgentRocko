"""F8 P3: one damaged or malformed saved Comfy record never stops ComfyWorkflowRuntime startup.

The three startup loops (_restore_registered_sources, reconcile_resource_leases and
reconcile_input_cleanup) read saved operations with enumerate_current_checked. A row that fails
the store's integrity check, or a row whose payload is not a valid Comfy operation document, is
noted in the operation log, left exactly as saved and skipped; the healthy rows still run.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from agent_rocko import comfy_workflow_runtime as cwr
from agent_rocko.comfy_api import ComfyInputArtifactBinding
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory


class _Instances:
    """Not used by the startup loops; only satisfies the constructor's shape check."""

    def instances(self):
        return ()

    def resolve(self, instance_id=None):
        raise LookupError("no Comfy instance in this test")


class _InputStaging:
    def relative_input_name(self, *args, **kwargs):
        raise AssertionError("not used at startup in this test")

    def stage_input(self, *args, **kwargs):
        raise AssertionError("not used at startup in this test")

    def cleanup_inputs(self, *args, **kwargs):
        raise AssertionError("not used at startup in this test")


def _private_worker_instances() -> cwr.PrivateWorkerComfyInstanceProvider:
    # Makes reconcile_resource_leases run its loop without an H2 lease authority. The lifecycle
    # authority is never reached: every terminal row goes to the patched cleanup recorder.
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
        "owner_id": "owner-f8p3",
        "idempotency_key": f"idem-{operation_id}",
        "instance_id": "instance-f8p3",
        "worker_id": "worker-f8p3",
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


class ComfyDamagedRowStartupTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        self.database_path = root / "operations.sqlite3"
        self.store = DurableJobDocumentStore(self.database_path)
        self.artifacts = ProductArtifactStore(root / "artifacts")
        self.log = OperationDebugLog(root / "logs")
        self.cleanup_calls: list[str] = []
        self.suffix = uuid.uuid4().hex[:12]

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
        except Exception as exc:  # The unrepaired runtime stops here: report it as a failure.
            self.fail(f"Comfy runtime startup failed on a damaged or malformed row: {type(exc).__name__}: {exc}")

    def _loops(self, runtime) -> tuple:
        try:
            with mock.patch.object(
                cwr.ComfyWorkflowRuntime,
                "_persist_terminal_cleanup",
                lambda runtime_, snapshot, *, release_reason: self._record_cleanup(
                    runtime_, snapshot, release_reason=release_reason
                ),
            ):
                runtime._registered_sources.clear()
                runtime.operation_directory = ProductOperationProjectionDirectory()
                runtime._restore_registered_sources()
                leases = runtime.reconcile_resource_leases()
                cleanup = runtime.reconcile_input_cleanup()
        except Exception as exc:
            self.fail(f"Comfy startup loop failed on a damaged or malformed row: {type(exc).__name__}: {exc}")
        return leases, cleanup

    def _logged(self, event_type: str) -> tuple:
        try:
            return self.log.tail(limit=50, event_type=event_type)
        except Exception as exc:
            self.fail(f"operation log could not be read: {type(exc).__name__}: {exc}")

    def test_integrity_damaged_row_is_skipped_untouched_and_logged(self) -> None:
        damaged_id = f"f8p3-damaged-{self.suffix}"
        healthy_id = f"f8p3-healthy-a-{self.suffix}"
        self._create(damaged_id, _healthy_document(damaged_id), created_at_ns=1_000)
        self._create(healthy_id, _healthy_document(healthy_id), created_at_ns=2_000)
        self._damage(damaged_id)
        damaged_before = self._raw_row(damaged_id)

        runtime = self._start()

        self.assertIn(healthy_id, runtime._registered_sources)
        self.assertNotIn(damaged_id, runtime._registered_sources)
        # reconcile_resource_leases and reconcile_input_cleanup each reached the healthy row.
        self.assertEqual(self.cleanup_calls, [healthy_id, healthy_id])
        self.assertEqual(self._raw_row(damaged_id), damaged_before)
        self.assertGreaterEqual(len(self._logged("job_document.saved_record_damaged")), 1)

        self.cleanup_calls.clear()
        leases, cleanup = self._loops(runtime)
        self.assertEqual(leases, {"enabled": True, "attached": 0, "released": 1})
        self.assertEqual(cleanup, {"enabled": True, "cleaned": 1})
        self.assertEqual(runtime._registered_sources, {healthy_id})
        self.assertEqual(self.cleanup_calls, [healthy_id, healthy_id])
        self.assertEqual(self._raw_row(damaged_id), damaged_before)

    def test_semantically_malformed_row_is_skipped_untouched_and_logged(self) -> None:
        malformed_id = f"f8p3-malformed-{self.suffix}"
        healthy_id = f"f8p3-healthy-b-{self.suffix}"
        # A valid store hash and a valid operation_id, but not a Comfy operation document.
        self._create(
            malformed_id,
            {"operation_id": malformed_id, "state": "completed", "unexpected": True},
            created_at_ns=1_000,
        )
        self._create(healthy_id, _healthy_document(healthy_id), created_at_ns=2_000)
        malformed_before = self._raw_row(malformed_id)

        runtime = self._start()

        self.assertIn(healthy_id, runtime._registered_sources)
        self.assertNotIn(malformed_id, runtime._registered_sources)
        self.assertEqual(self.cleanup_calls, [healthy_id, healthy_id])
        self.assertEqual(self._raw_row(malformed_id), malformed_before)
        self.assertGreaterEqual(len(self._logged("comfy.startup_record_skipped")), 1)

        self.cleanup_calls.clear()
        leases, cleanup = self._loops(runtime)
        self.assertEqual(leases, {"enabled": True, "attached": 0, "released": 1})
        self.assertEqual(cleanup, {"enabled": True, "cleaned": 1})
        self.assertEqual(runtime._registered_sources, {healthy_id})
        self.assertEqual(self.cleanup_calls, [healthy_id, healthy_id])
        self.assertEqual(self._raw_row(malformed_id), malformed_before)


if __name__ == "__main__":
    unittest.main()
