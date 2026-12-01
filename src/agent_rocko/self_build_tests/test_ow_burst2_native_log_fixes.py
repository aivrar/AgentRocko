"""Regression tests for Direct-Fix Burst #2 (native-log forensic findings)."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import chat_approval_answer as caa
from agent_rocko import context_semantic_memory as csm
from agent_rocko.chat_tool_catalog_snapshot import ExpiredTurnCatalogChanged, _changed_tools
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.mediated_tool_contracts import MediatedToolIndeterminate
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelProviderError,
    ModelRoute,
)
from agent_rocko.observability import (
    CollectorDefinition,
    ObservabilityAuthority,
    ObservabilityConflict,
    ObservabilityEvent,
)
from agent_rocko.telemetry_writer import TelemetryWriter


def _session(sid: str = "burst2-session") -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-burst2", "instance-burst2", sid)


def _obs_event(event_id: str, cursor: str, outcome: str = "completed") -> ObservabilityEvent:
    return ObservabilityEvent(
        schema_version=1,
        event_id=event_id,
        occurred_at_ns=1_000_000,
        observed_at_ns=1_000_000,
        domain="operation",
        event_type="capability.invoke.completed",
        source_id="application-service-audit",
        source_cursor=cursor,
        outcome=outcome,
        confidence="observed",
        identities={"request_id": cursor},
        dimensions={},
        measures={},
        redaction_policy="agent-rocko.content-free-observability/1",
    )


class TestOwBurst2NativeLogFixes(unittest.TestCase):
    def test_ow6_settle_left_cards_skips_terminal_turns_and_changed_catalog(self) -> None:
        turns = [
            types.SimpleNamespace(correlation_id="turn-done"),
            types.SimpleNamespace(correlation_id="turn-pre-update"),
            types.SimpleNamespace(correlation_id="turn-real-err"),
        ]
        control_calls: list[str] = []

        def read_corr(_stream_id: str, request_id: str, limit: int | None = None):
            if request_id == "turn-done":
                return [
                    types.SimpleNamespace(event_type="chat.user.message"),
                    types.SimpleNamespace(event_type="model.execution.started"),
                    types.SimpleNamespace(event_type="model.execution.completed"),
                ]
            return [
                types.SimpleNamespace(event_type="chat.user.message"),
                types.SimpleNamespace(event_type="model.execution.started"),
            ]

        def saved_control(_capsule, request_id, _authority, _prior):
            control_calls.append(request_id)
            if request_id == "turn-pre-update":
                raise _changed_tools()
            raise RuntimeError("boom")

        fabric = types.SimpleNamespace(
            event_store=types.SimpleNamespace(
                read_stream_events_by_type=lambda *a, **kw: turns,
                read_correlation=read_corr,
            ),
            _chat_tool_operation_ids=lambda cid, rid: (f"op-{rid}", None, None),
            _operation_authority=lambda op_id: None,
            _saved_chat_work_control=saved_control,
        )
        capsule = types.SimpleNamespace(capsule_id="rocko", session=_session())
        tally = caa.new_left_tally()
        self.assertIsInstance(_changed_tools(), MediatedToolIndeterminate)
        self.assertIsInstance(_changed_tools(), ExpiredTurnCatalogChanged)
        declined = caa.settle_left_cards(fabric, capsule, tally)
        self.assertEqual(declined, 0)
        self.assertEqual(control_calls, ["turn-pre-update", "turn-real-err"])
        self.assertEqual(tally["looked"], 3)
        self.assertEqual(tally["unreadable"], 1)
        self.assertEqual(dict(tally["classes"]), {"RuntimeError": 1})

    def test_stale_lock_cleanup_scans_past_fresh_locks_up_to_removal_limit(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = HarnessEventStore(Path(tmp) / "events.sqlite3")
            session = _session("locks")
            fresh_leases = [
                store.acquire_execution_lease(operation_stream_id(session, f"fresh-{i}"))
                for i in range(6)
            ]
            stale_leases = [
                store.acquire_execution_lease(operation_stream_id(session, f"stale-{i}"))
                for i in range(4)
            ]
            for lease in fresh_leases:
                lease.close()
            for lease in stale_leases:
                os.utime(lease.path, ns=(1_000_000_000, 1_000_000_000))
                lease.close()
            removed = store.cleanup_stale_execution_locks(
                stale_after_seconds=3600, limit=3, max_seconds=5.0
            )
            self.assertEqual(removed, 3)
            remaining = store.cleanup_stale_execution_locks(
                stale_after_seconds=3600, limit=10, max_seconds=5.0
            )
            self.assertEqual(remaining, 1)
            for lease in fresh_leases:
                self.assertTrue(lease.path.is_file())

    def test_context_history_revision_survives_st_dev_change_and_keeps_verified_prefix(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "events.sqlite3"
            store = HarnessEventStore(db_path)
            session = _session("stdev")
            sid = session_stream_id(session)
            events = store.append_command(
                command_id="cmd-1",
                command={"a": 1},
                stream_id=sid,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id="req-1",
                events=(HarnessEventSpec("chat.user.message", {"content": "hello"}),),
            )
            rev1 = store.context_history_revision()
            self.assertIsNotNone(rev1)
            self.assertTrue(store.save_verified_prefix(sid, events[-1].sequence, events[-1].event_hash, rev1))

            real_stat = Path.stat

            def fake_stat(path_self: Path, *args, **kwargs):
                st = real_stat(path_self, *args, **kwargs)
                if path_self == db_path:
                    return types.SimpleNamespace(st_dev=st.st_dev + 16, st_ino=st.st_ino)
                return st

            with mock.patch.object(Path, "stat", fake_stat):
                rev2 = store.context_history_revision()
                self.assertEqual(rev2, rev1)
                self.assertEqual(
                    store.verified_prefix(sid, rev2),
                    (events[-1].sequence, events[-1].event_hash),
                )

    def test_enumerate_streams_workflow_dispatch_partial_index_query(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = HarnessEventStore(Path(tmp) / "events.sqlite3")
            s1 = _session("wf-1")
            s2 = _session("wf-2")
            expected_run: list[str] = []
            for idx in range(5):
                op_id = f"wf-run-{idx}"
                sid = operation_stream_id(s1, op_id)
                expected_run.append(sid)
                store.append_command(
                    command_id=f"cmd-run-{idx}",
                    command={"idx": idx},
                    stream_id=sid,
                    stream_kind="operation",
                    session=s1,
                    operation_id=op_id,
                    correlation_id=f"corr-{idx}",
                    events=(
                        HarnessEventSpec("workflow.created", {"id": idx}),
                        HarnessEventSpec("workflow.run_requested", {"id": idx}),
                    ),
                )
            ctrl_sid = operation_stream_id(s1, "wf-ctrl-0")
            store.append_command(
                command_id="cmd-ctrl-0",
                command={"ctrl": True},
                stream_id=ctrl_sid,
                stream_kind="operation",
                session=s1,
                operation_id="wf-ctrl-0",
                correlation_id="corr-ctrl",
                events=(HarnessEventSpec("workflow.control", {"control": "cancelled"}),),
            )
            # Another session's workflow must be filtered out when session=s1.
            other_sid = operation_stream_id(s2, "wf-other-0")
            store.append_command(
                command_id="cmd-other-0",
                command={"other": True},
                stream_id=other_sid,
                stream_kind="operation",
                session=s2,
                operation_id="wf-other-0",
                correlation_id="corr-other",
                events=(HarnessEventSpec("workflow.run_requested", {"id": 99}),),
            )

            # Paginate with limit=2 over workflow.run_requested for s1.
            found: list[str] = []
            cursor = None
            while True:
                page = store.enumerate_streams(
                    after_stream_id=cursor,
                    stream_kind="operation",
                    session=s1,
                    required_event_type="workflow.run_requested",
                    limit=2,
                )
                found.extend(item.stream_id for item in page)
                if len(page) < 2:
                    break
                cursor = page[-1].stream_id
            self.assertEqual(found, sorted(expected_run))

            ctrl_page = store.enumerate_streams(
                stream_kind="operation",
                session=s1,
                required_event_type="workflow.control",
                limit=10,
            )
            self.assertEqual([item.stream_id for item in ctrl_page], [ctrl_sid])

    def test_observability_write_batch_coalesces_isolates_conflicts_and_rolls_over(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "observability.sqlite3"
            authority = ObservabilityAuthority(db_path, max_events=3, max_segments=4)
            authority.register_collector(
                CollectorDefinition(
                    "application-service-audit",
                    "1.0.0",
                    ("operation",),
                    "live",
                    60_000_000_000,
                    1000,
                    "application.audit",
                )
            )
            sink = authority.application_service_audit_sink("application-service-audit")
            self.assertIs(getattr(sink, "_observability_authority", None), authority)

            # 1) Savepoint isolation on a genuine ObservabilityConflict inside write_batch.
            connect_calls = 0
            orig_conn = authority._connection

            def counting_conn():
                nonlocal connect_calls
                connect_calls += 1
                return orig_conn()

            with mock.patch.object(authority, "_connection", counting_conn):
                with authority.write_batch():
                    authority.append(_obs_event("obs-1", "cur-1", "completed"))
                    with self.assertRaises(ObservabilityConflict):
                        authority.append(_obs_event("obs-1", "cur-1", "failed"))
                    authority.append(_obs_event("obs-2", "cur-2", "completed"))

            self.assertEqual(connect_calls, 1)
            self.assertEqual(len(authority.query(limit=20)["events"]), 2)

            # 2) Segment rollover mid-batch (max_events=3) followed by more rows in same batch.
            with authority.write_batch():
                for idx in range(3, 9):
                    authority.append(_obs_event(f"obs-{idx}", f"cur-{idx}", "completed"))

            events = authority.query(limit=20)["events"]
            self.assertEqual(len(events), 8)
            self.assertFalse(Path(str(db_path) + "-wal").exists())
            self.assertFalse(Path(str(db_path) + "-shm").exists())

            # 3) TelemetryWriter batches queued rows cleanly across rollover too.
            writer = TelemetryWriter(report_seconds=3600)
            try:
                wrapped = writer.wrap(sink)
                for i in range(4):
                    wrapped(
                        {
                            "event_type": "capability.invoke.completed",
                            "request_id": f"tw-{i}",
                            "capability_id": "settings.read",
                            "principal_id": "qa",
                            "transport": "internal",
                            "remote": False,
                            "elapsed_ms": 1,
                        }
                    )
                deadline = time.monotonic() + 5.0
                while writer.written < 4 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(writer.written, 4)
                self.assertEqual(writer.failed, 0)
            finally:
                writer.stop(timeout=5)
            self.assertEqual(len(authority.query(limit=50)["events"]), 12)

    def test_compaction_retries_once_with_distinct_request_id_and_respects_cancel(self) -> None:
        session = _session("compact")
        ev = types.SimpleNamespace(
            event_id="ev-1",
            event_type="chat.user.message",
            sequence=1,
            event_hash="a" * 64,
            payload={"content": "Keep portable data on E drive."},
        )
        seen_ids: list[str] = []

        def fake_exec(_executor, req, *_args, **_kwargs):
            seen_ids.append(req.request_id)
            if len(seen_ids) == 1:
                raise ModelProviderError("provider_server_error", "transient 500")
            return types.SimpleNamespace(
                content='{"entries":[{"event_id":"ev-1","quote":"Keep portable data on E drive.","kind":"constraint"}]}',
                model="opus",
                finish_reason="stop",
                tool_calls=(),
            )

        runtime = types.SimpleNamespace(_execute_model=fake_exec)
        executor = types.SimpleNamespace(
            route=ModelRoute("anthropic.claude-sdk", "https://claude.ai", "opus", "remote_allowed"),
            context_tokens=200000,
            limits_scope=None,
        )
        with mock.patch("agent_rocko.context_semantic_memory.time.sleep", return_value=None):
            summary = csm.summarize(
                runtime,
                executor,
                (ev,),
                None,
                4096,
                session=session,
                request_id="req-compact-1",
                cancellation=None,
                on_stream_event=None,
            )
        self.assertEqual(len(seen_ids), 2)
        self.assertNotEqual(seen_ids[0], seen_ids[1])
        self.assertTrue(seen_ids[1].endswith("-retry-1"))
        self.assertIn("Keep portable data on E drive.", summary)

        # Cancellation during backoff raises ModelExecutionCancelled instead of masking it.
        cancel = threading.Event()

        def failing_exec(_executor, _req, *_args, **_kwargs):
            raise ModelProviderError("provider_server_error", "transient 500")

        def cancel_during_sleep(_secs: float) -> None:
            cancel.set()

        runtime_cancel = types.SimpleNamespace(_execute_model=failing_exec)
        with mock.patch("agent_rocko.context_semantic_memory.time.sleep", side_effect=cancel_during_sleep):
            with self.assertRaises(ModelExecutionCancelled):
                csm.summarize(
                    runtime_cancel,
                    executor,
                    (ev,),
                    None,
                    4096,
                    session=session,
                    request_id="req-compact-2",
                    cancellation=cancel,
                    on_stream_event=None,
                )


if __name__ == "__main__":
    unittest.main()
