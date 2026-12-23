"""Tests for revision-validated operation-graph directory startup cache."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
    _operation_graph_directory_cache_path,
    restore_durable_graph_projection_sources,
)
from agent_rocko.resource_contracts import ResourceVector


def _session(session_id: str = "session-cache-test") -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "test-v1", "inst-1", session_id)


def _create_op(
    event_store: HarnessEventStore,
    artifact_store: ImmutableHarnessArtifactStore,
    op_id: str,
) -> None:
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"req-{op_id}",
        operation_id=op_id,
        workload_id="job-1",
        workload_kind="model",
        owner_instance_id="capsule-rocko",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(100, 1000, 1, 0, 0, {}),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    graph = GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id=f"graph-{op_id}",
        revision=1,
        items=(GlobalScheduledWork(request, (), 1, ()),),
    )
    authority = DurableOperationGraphAuthority(
        event_store,
        artifact_store,
        session=_session(),
        operation_id=op_id,
    )
    authority.create(
        graph,
        owner_capsule_id="capsule-rocko",
        created_at_ns=100,
        command_id=f"create-{op_id}",
    )


class OperationDirectoryStartupCacheTests(unittest.TestCase):
    def test_cache_hit_skips_enumerate_streams_and_invalidates_on_new_op(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            event_store = HarnessEventStore(root / "events.sqlite3")
            artifact_store = ImmutableHarnessArtifactStore(root / "artifacts")
            _create_op(event_store, artifact_store, "op-alpha")
            _create_op(event_store, artifact_store, "op-beta")

            # Cold restore discovers via SQLite and writes sidecar cache.
            dir1 = ProductOperationProjectionDirectory()
            restored1 = restore_durable_graph_projection_sources(
                dir1, event_store, artifact_store
            )
            self.assertEqual(sorted(restored1), ["op-alpha", "op-beta"])
            cache_path = _operation_graph_directory_cache_path(event_store)
            self.assertIsNotNone(cache_path)
            assert cache_path is not None
            self.assertTrue(cache_path.is_file())

            # Second restore hits sidecar cache without touching enumerate_streams().
            dir2 = ProductOperationProjectionDirectory()
            with patch.object(
                event_store,
                "enumerate_streams",
                side_effect=AssertionError("should not scan SQLite on valid cache hit"),
            ):
                restored2 = restore_durable_graph_projection_sources(
                    dir2, event_store, artifact_store
                )
            self.assertEqual(sorted(restored2), ["op-alpha", "op-beta"])

            # Appending a new operation invalidates the cache fingerprint cleanly.
            _create_op(event_store, artifact_store, "op-gamma")
            dir3 = ProductOperationProjectionDirectory()
            restored3 = restore_durable_graph_projection_sources(
                dir3, event_store, artifact_store
            )
            self.assertEqual(sorted(restored3), ["op-alpha", "op-beta", "op-gamma"])

            # Corrupt cache safely falls back to SQLite discovery and heals itself.
            cache_path.write_text("{not-valid-json", encoding="utf-8")
            dir4 = ProductOperationProjectionDirectory()
            restored4 = restore_durable_graph_projection_sources(
                dir4, event_store, artifact_store
            )
            self.assertEqual(sorted(restored4), ["op-alpha", "op-beta", "op-gamma"])
            healed = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(len(healed["entries"]), 3)


if __name__ == "__main__":
    unittest.main()
