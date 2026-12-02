"""CLI24: one damaged or malformed catalog row never stops list() or search().

ComfyWorkflowCatalog.list and search read through enumerate_current_checked. A row that
fails the store's integrity check, or whose document cannot be projected, is noted, left
as saved, and skipped. next_cursor stays a JSON string (the row document_id). Exact get()
stays fail-closed via load().
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_rocko.comfy_workflow_catalog import (
    COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
    COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
    ComfyWorkflowCatalog,
)
from agent_rocko.job_document_store import (
    DurableJobDocumentStore,
    JobDocumentError,
    JobDocumentIntegrityError,
    JobDocumentPageCursor,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactCancellationError, ProductArtifactStore


GRAPH = {"1": {"class_type": "PreviewImage", "inputs": {}}}


def _document(workflow_id: str, *, name: str, tags: list[str]) -> dict:
    digest = "a" * 64
    return {
        "schema_version": COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
        "workflow_id": workflow_id,
        "owner_id": "owner-cli24",
        "name": name,
        "description": "",
        "tags": tags,
        "workflow_artifact_id": "sha256:" + digest,
        "artifact_reference_id": f"comfy-workflow:{workflow_id}:r1:{digest[:16]}",
        "workflow_sha256": digest,
        "size_bytes": 64,
        "node_count": 1,
        "class_types": ["PreviewImage"],
        "model_references": [],
        "created_at_ns": 1,
        "updated_at_ns": 1,
        "last_idempotency_key": f"cli24-{workflow_id}",
        "last_request_sha256": "b" * 64,
    }


class ComfyCatalogDamagedRowTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        self.database_path = root / "catalog.sqlite3"
        self.store = DurableJobDocumentStore(self.database_path)
        self.log = OperationDebugLog(root / "logs")
        self.catalog = ComfyWorkflowCatalog(
            self.store,
            ProductArtifactStore(root / "artifacts"),
            operation_log=self.log,
        )
        self.catalog._load_workflow = self._load_workflow
        suffix = uuid.uuid4().hex[:12]
        self.alpha = f"a-healthy-alpha-{suffix}"
        self.damaged = f"b-damaged-beta-{suffix}"
        self.gamma = f"c-healthy-gamma-{suffix}"
        self.malformed = f"d-malformed-delta-{suffix}"
        self.epsilon = f"e-healthy-epsilon-{suffix}"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _load_workflow(self, document, *, cancel_check=None):
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError("workflow catalog search was cancelled")
        return dict(GRAPH)

    def _create(self, workflow_id: str, *, name: str, tags: list[str], created_at_ns: int) -> None:
        self.store.create(
            workflow_id,
            _document(workflow_id, name=name, tags=tags),
            document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
            document_schema_version=COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
            command_id=f"create-{workflow_id}",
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
                current = connection.execute(
                    "SELECT current_json FROM job_documents WHERE document_id=?",
                    (document_id,),
                ).fetchone()[0]
                connection.execute(
                    "UPDATE job_documents SET current_json=? WHERE document_id=?",
                    (bytes(current) + b" ", document_id),
                )
        finally:
            connection.close()

    def _seed(self) -> None:
        self._create(self.alpha, name="Alpha Portrait", tags=["demo", "portrait"], created_at_ns=1_000)
        self._create(self.damaged, name="Beta Portrait", tags=["demo", "portrait"], created_at_ns=2_000)
        self._create(self.gamma, name="Gamma Landscape", tags=["demo", "landscape"], created_at_ns=3_000)
        self.store.create(
            self.malformed,
            {"schema_version": 1, "workflow_id": self.malformed, "unexpected": True},
            document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
            document_schema_version=COMFY_WORKFLOW_CATALOG_DOCUMENT_VERSION,
            command_id=f"create-{self.malformed}",
            created_at_ns=4_000,
        )
        self._create(self.epsilon, name="Epsilon Portrait", tags=["portrait"], created_at_ns=5_000)
        self._damage(self.damaged)

    def _json_page(self, page: dict, *, keys: set[str]) -> None:
        try:
            json.dumps(page)
        except TypeError as exc:
            self.fail(f"catalog page is not JSON-serializable: {exc}")
        self.assertEqual(set(page), keys)
        self.assertIsInstance(page["has_more"], bool)
        cursor = page["next_cursor"]
        self.assertNotIsInstance(cursor, JobDocumentPageCursor)
        self.assertTrue(cursor is None or isinstance(cursor, str))

    def _list(self, **kwargs) -> dict:
        try:
            page = self.catalog.list(**kwargs)
        except Exception as exc:
            self.fail(f"catalog list failed on a damaged or malformed row: {type(exc).__name__}: {exc}")
        self._json_page(page, keys={"workflows", "next_cursor", "has_more"})
        return page

    def _search(self, **kwargs) -> dict:
        try:
            page = self.catalog.search(**kwargs)
        except ProductArtifactCancellationError:
            raise
        except Exception as exc:
            self.fail(f"catalog search failed on a damaged or malformed row: {type(exc).__name__}: {exc}")
        self._json_page(
            page,
            keys={
                "query",
                "tags",
                "workflows",
                "returned_count",
                "scanned_count",
                "scan_limit",
                "graph_bytes_scanned",
                "search_text_bytes",
                "content_truncated",
                "budget_exhausted",
                "next_cursor",
                "has_more",
            },
        )
        return page

    def _ids(self, page: dict) -> list[str]:
        return [item["workflow_id"] for item in page["workflows"]]

    def _logged(self, event_type: str) -> tuple:
        try:
            return self.log.tail(limit=50, event_type=event_type)
        except Exception as exc:
            self.fail(f"operation log could not be read: {type(exc).__name__}: {exc}")

    def test_list_skips_damaged_and_malformed_rows_and_pages_with_json(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged)
        malformed_before = self._raw_row(self.malformed)

        full = self._list()
        self.assertEqual(self._ids(full), [self.alpha, self.gamma, self.epsilon])
        self.assertNotIn(self.damaged, self._ids(full))
        self.assertNotIn(self.malformed, self._ids(full))
        self.assertIsInstance(full["next_cursor"], str)
        self.assertEqual(full["next_cursor"], self.epsilon)
        self.assertFalse(full["has_more"])

        first = self._list(limit=1)
        self.assertEqual(self._ids(first), [self.alpha])
        self.assertEqual(first["next_cursor"], self.alpha)
        self.assertTrue(first["has_more"])

        after_alpha = self._list(after_workflow_id=first["next_cursor"], limit=1)
        self.assertEqual(after_alpha["workflows"], [])
        self.assertEqual(after_alpha["next_cursor"], self.damaged)
        self.assertTrue(after_alpha["has_more"])

        damaged_last = self._list(limit=2)
        self.assertEqual(self._ids(damaged_last), [self.alpha])
        self.assertEqual(damaged_last["next_cursor"], self.damaged)
        self.assertTrue(damaged_last["has_more"])

        after_damaged = self._list(after_workflow_id=damaged_last["next_cursor"], limit=2)
        self.assertEqual(self._ids(after_damaged), [self.gamma])
        self.assertEqual(after_damaged["next_cursor"], self.malformed)
        self.assertTrue(after_damaged["has_more"])

        after_malformed = self._list(after_workflow_id=after_damaged["next_cursor"], limit=2)
        self.assertEqual(self._ids(after_malformed), [self.epsilon])
        self.assertEqual(after_malformed["next_cursor"], self.epsilon)
        self.assertFalse(after_malformed["has_more"])

        self.assertEqual(self._raw_row(self.damaged), damaged_before)
        self.assertEqual(self._raw_row(self.malformed), malformed_before)
        self.assertGreaterEqual(len(self._logged("job_document.saved_record_damaged")), 1)
        self.assertGreaterEqual(len(self._logged("comfy.workflow_catalog_record_skipped")), 1)

    def test_search_query_and_tags_skip_damaged_rows_and_serialize(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged)
        malformed_before = self._raw_row(self.malformed)

        by_query = self._search(query="portrait")
        self.assertEqual(self._ids(by_query), [self.alpha, self.epsilon])
        self.assertNotIn(self.damaged, self._ids(by_query))
        self.assertNotIn(self.malformed, self._ids(by_query))
        self.assertEqual(by_query["returned_count"], 2)
        self.assertIsInstance(by_query["next_cursor"], str)

        by_tags = self._search(tags=["landscape"])
        self.assertEqual(self._ids(by_tags), [self.gamma])
        self.assertNotIn(self.damaged, self._ids(by_tags))
        self.assertEqual(by_tags["tags"], ["landscape"])
        self.assertIsInstance(by_tags["next_cursor"], str)

        demo = self._search(tags=["demo"])
        self.assertEqual(self._ids(demo), [self.alpha, self.gamma])
        self.assertNotIn(self.damaged, self._ids(demo))

        first = self._search(query="portrait", limit=1)
        self.assertEqual(self._ids(first), [self.alpha])
        self.assertTrue(first["has_more"])
        self.assertIsInstance(first["next_cursor"], str)
        rest = self._search(query="portrait", after_workflow_id=first["next_cursor"], limit=1)
        self.assertEqual(self._ids(rest), [self.epsilon])
        self.assertNotIn(self.damaged, self._ids(rest))

        self.assertEqual(self._raw_row(self.damaged), damaged_before)
        self.assertEqual(self._raw_row(self.malformed), malformed_before)
        self.assertGreaterEqual(len(self._logged("job_document.saved_record_damaged")), 1)
        self.assertGreaterEqual(len(self._logged("comfy.workflow_catalog_record_skipped")), 1)

    def test_search_cancel_check_propagates_past_damaged_row(self) -> None:
        self._seed()
        calls = {"n": 0}

        def cancel_check() -> bool:
            calls["n"] += 1
            return calls["n"] >= 3

        with self.assertRaises(ProductArtifactCancellationError):
            self._search(query="portrait", cancel_check=cancel_check)
        self.assertGreaterEqual(calls["n"], 3)

        page = self._search(query="portrait", cancel_check=lambda: False)
        self.assertEqual(self._ids(page), [self.alpha, self.epsilon])

    def test_get_damaged_id_fails_closed(self) -> None:
        self._seed()
        damaged_before = self._raw_row(self.damaged)
        with self.assertRaises((JobDocumentIntegrityError, JobDocumentError)):
            self.catalog.get(self.damaged)
        self.assertEqual(self._raw_row(self.damaged), damaged_before)
        healthy = self.catalog.get(self.alpha, include_workflow=False)
        self.assertEqual(healthy["workflow_id"], self.alpha)


if __name__ == "__main__":
    unittest.main()
