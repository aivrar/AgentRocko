"""OW34 regression tests: startup scaling for HarnessEventStore, operation discovery,
ProductOperationIdentityRegistry replay, and DurableAgentGraphAuthority checkpoints."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import agent_rocko.durable_agent_graph as graph_module
from agent_rocko.agent_graph_contracts import AGENT_GRAPH_SCHEMA_VERSION, AgentCapsule
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import (
    DurableAgentGraphAuthority,
    DurableAgentGraphIntegrityError,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityClaim,
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)


def _session(session_id: str = "ow34-session") -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-ow34", "instance-ow34", session_id)


def _root_capsule(graph_id: str, session: SessionIdentity) -> AgentCapsule:
    return AgentCapsule(
        schema_version=AGENT_GRAPH_SCHEMA_VERSION,
        graph_id=graph_id,
        capsule_id="root-1",
        session=session,
        capsule_kind="master_orchestrator",
        origin="system",
        parent_capsule_id=None,
        name="root-1",
        objective="OW34 test root",
        status="active",
        isolation_level="logical",
        revision=0,
        created_at_ns=1_000_000_000,
        updated_at_ns=1_000_000_000,
        checkpoint_id=None,
        project_ids=("project-1",),
        capability_ids=("repository.inspect",),
        can_create_children=True,
        max_descendant_depth=8,
        model_route_ref=None,
    )


class TestOW34StartupScaling(unittest.TestCase):
    def test_event_store_init_skips_ddl_write_and_uses_operation_graph_partial_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "events.sqlite3"
            store = HarnessEventStore(db_path)
            session = _session()
            for idx in range(5):
                op_id = f"op-graph-{idx}"
                store.append_command(
                    command_id=f"cmd-og-{idx}",
                    command={"op": op_id},
                    stream_id=operation_stream_id(session, op_id),
                    stream_kind="operation",
                    session=session,
                    operation_id=op_id,
                    correlation_id=f"corr-og-{idx}",
                    events=(HarnessEventSpec("operation_graph.created", {"op": op_id}),),
                )
            for idx in range(5):
                op_id = f"op-other-{idx}"
                store.append_command(
                    command_id=f"cmd-other-{idx}",
                    command={"op": op_id},
                    stream_id=operation_stream_id(session, op_id),
                    stream_kind="operation",
                    session=session,
                    operation_id=op_id,
                    correlation_id=f"corr-other-{idx}",
                    events=(HarnessEventSpec("workflow.created", {"op": op_id}),),
                )

            with sqlite3.connect(db_path) as conn:
                plan = conn.execute(
                    "EXPLAIN QUERY PLAN "
                    "SELECT s.* FROM ("
                    "SELECT DISTINCT e.stream_id "
                    "FROM harness_events e INDEXED BY harness_events_operation_graph_created "
                    "WHERE e.event_type='operation_graph.created' "
                    "ORDER BY e.stream_id COLLATE BINARY ASC"
                    ") m CROSS JOIN harness_streams s ON s.stream_id = m.stream_id "
                    "WHERE s.stream_kind = ? "
                    "ORDER BY s.stream_id COLLATE BINARY ASC LIMIT ?",
                    ("operation", 10),
                ).fetchall()
            plan_text = " ".join(str(row) for row in plan)
            self.assertIn("harness_events_operation_graph_created", plan_text)

            orig_connect = HarnessEventStore._connect
            scripts_called: list[str] = []

            def spy_connect(self_store):
                conn = orig_connect(self_store)

                class _Proxy:
                    def __getattr__(self, name):
                        return getattr(conn, name)

                    def executescript(self, sql):
                        scripts_called.append(sql)
                        return conn.executescript(sql)

                return _Proxy()

            with mock.patch.object(HarnessEventStore, "_connect", spy_connect):
                reopened = HarnessEventStore(db_path)
            self.assertEqual(scripts_called, [])

            page1 = reopened.enumerate_streams(
                stream_kind="operation",
                required_event_type="operation_graph.created",
                limit=3,
            )
            self.assertEqual(len(page1), 3)
            page2 = reopened.enumerate_streams(
                after_stream_id=page1[-1].stream_id,
                stream_kind="operation",
                required_event_type="operation_graph.created",
                limit=3,
            )
            self.assertEqual(len(page2), 2)
            found_ops = sorted(d.operation_id for d in (*page1, *page2))
            self.assertEqual(found_ops, [f"op-graph-{i}" for i in range(5)])

    def test_identity_registry_replay_batch_avoids_write_transaction_and_keeps_conflict_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "operation-identities.sqlite3"
            registry = ProductOperationIdentityRegistry(db_path)
            claims = tuple(
                ProductOperationIdentityClaim(
                    operation_id=f"op-{i}",
                    source_authority="harness.operation_graph",
                    source_locator=f"operation/loc-{i}",
                )
                for i in range(10)
            )
            first = registry.claim_many(claims)
            self.assertEqual(len(first), 10)

            statements: list[str] = []
            orig_conn = registry._connection

            @contextmanager
            def spy_connection():
                with orig_conn() as conn:
                    class _Proxy:
                        def __getattr__(self, name):
                            return getattr(conn, name)

                        def execute(self, sql, *args):
                            statements.append(str(sql))
                            return conn.execute(sql, *args)

                    yield _Proxy()

            with mock.patch.object(registry, "_connection", spy_connection):
                replayed = registry.claim_many(claims)
            self.assertEqual(replayed, first)
            self.assertFalse(
                any("BEGIN IMMEDIATE" in sql.upper() for sql in statements),
                f"Unexpected write transaction during pure replay: {statements}",
            )

            bad_claims = (
                ProductOperationIdentityClaim(
                    operation_id="op-0",
                    source_authority="harness.operation_graph",
                    source_locator="operation/different-loc",
                ),
            )
            with self.assertRaises(ProductOperationIdentityConflict):
                registry.claim_many(bad_claims)

    def test_stale_lock_cleanup_scandir_respects_max_seconds_and_skips_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "events.sqlite3"
            store = HarnessEventStore(db_path)
            session = _session()
            leases = [
                store.acquire_execution_lease(operation_stream_id(session, f"op-{i}"))
                for i in range(5)
            ]
            for lease in leases:
                os.utime(lease.path, ns=(1, 1))
            for lease in leases[1:]:
                lease.close()
            try:
                removed = store.cleanup_stale_execution_locks(
                    stale_after_seconds=0, limit=100, max_seconds=5.0
                )
                self.assertEqual(removed, 4)
                self.assertTrue(leases[0].path.is_file())
            finally:
                leases[0].close()
            self.assertEqual(
                store.cleanup_stale_execution_locks(stale_after_seconds=0), 1
            )

    def test_agent_graph_cold_boot_uses_verified_prefix_and_invalidates_on_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = HarnessEventStore(root / "events.sqlite3")
            artifacts = ImmutableHarnessArtifactStore(root / "artifacts")
            session = _session("ow34-graph")

            with mock.patch.object(graph_module, "GRAPH_CHECKPOINT_INTERVAL", 64):
                writer = DurableAgentGraphAuthority(
                    store,
                    session=session,
                    graph_id="graph-ow34",
                    artifact_store=artifacts,
                )
                writer.create_capsule(
                    _root_capsule("graph-ow34", session),
                    expected_graph_revision=0,
                    command_id="create-root",
                )
                stream_id = session_stream_id(session)
                store.append_command(
                    command_id="pad-events-1",
                    command={"pad": 1},
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id="pad-1",
                    events=tuple(
                        HarnessEventSpec("other.event", {"idx": i}) for i in range(32)
                    ),
                )
                store.append_command(
                    command_id="pad-events-2",
                    command={"pad": 2},
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id="pad-2",
                    events=tuple(
                        HarnessEventSpec("other.event", {"idx": 32 + i}) for i in range(32)
                    ),
                )
                for step in range(64):
                    target_status = "paused" if step % 2 == 0 else "active"
                    writer.transition_capsule(
                        "root-1",
                        target_status,
                        expected_graph_revision=1 + step,
                        expected_capsule_revision=step,
                        observed_at_ns=2_000_000_000 + step,
                        command_id=f"tr-{step}",
                    )
                self.assertEqual(writer.checkpoint_status()["state"], "captured")
                expected = writer.transition_capsule(
                    "root-1",
                    "paused",
                    expected_graph_revision=65,
                    expected_capsule_revision=64,
                    observed_at_ns=3_000_000_000,
                    command_id="tr-tail-1",
                ).snapshot
                writer.save_verified_prefix()

            reader = DurableAgentGraphAuthority(
                HarnessEventStore(root / "events.sqlite3"),
                session=session,
                graph_id="graph-ow34",
                artifact_store=ImmutableHarnessArtifactStore(root / "artifacts"),
            )
            self.assertEqual(reader.snapshot(), expected)
            status = reader.checkpoint_status()
            self.assertTrue(status["restored"])
            self.assertLessEqual(status["verified_events"], 5)
            # rev 64 triggered the checkpoint; transition #64 (rev 65) + tr-tail-1 (rev 66) = 2 tail events.
            self.assertEqual(status["replayed_events"], 2)

            # Appending a bogus checkpoint after the verified checkpoint MUST fail closed on cold boot!
            bogus_ckpt = {
                "schema_version": 1,
                "graph_id": "graph-ow34",
                "revision": 64,
                "source_sequence": 1,
                "source_head_hash": "0" * 64,
                "archive": store.read_stream_events_by_type(
                    stream_id, "agent_graph_checkpoint.created", newest=True, limit=1
                )[0].payload["archive"],
            }
            store.append_command(
                command_id="bogus-ckpt-ow34",
                command=bogus_ckpt,
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id="bogus-ckpt-ow34",
                events=(HarnessEventSpec("agent_graph_checkpoint.created", bogus_ckpt),),
            )
            bogus_reader = DurableAgentGraphAuthority(
                HarnessEventStore(root / "events.sqlite3"),
                session=session,
                graph_id="graph-ow34",
                artifact_store=ImmutableHarnessArtifactStore(root / "artifacts"),
            )
            with self.assertRaises(DurableAgentGraphIntegrityError):
                bogus_reader.snapshot()

            with sqlite3.connect(root / "events.sqlite3") as conn:
                conn.execute(
                    "UPDATE harness_events SET payload_json='{}' WHERE stream_id=? AND sequence=1",
                    (stream_id,),
                )
            tampered_reader = DurableAgentGraphAuthority(
                HarnessEventStore(root / "events.sqlite3"),
                session=session,
                graph_id="graph-ow34",
                artifact_store=ImmutableHarnessArtifactStore(root / "artifacts"),
            )
            with self.assertRaises(DurableAgentGraphIntegrityError):
                tampered_reader.snapshot()


if __name__ == "__main__":
    unittest.main()
