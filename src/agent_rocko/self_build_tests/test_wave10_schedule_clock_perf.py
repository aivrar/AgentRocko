"""Wave 10 Bottleneck A: the cold schedule clock must not replay unrelated history.

Boot #5 spent 129.7 s in the first schedule pass because the dispatcher's cold
start replayed the whole shared session stream (2,400 unrelated events in a
407 MiB store) to find zero dispatch events.  The cold start now reads only
``schedule_dispatch.*`` events through the (stream_id, event_type, sequence)
index, anchored to one verified stream head inside one read snapshot; warm
ticks keep the hash-chain-anchored tail read.  The schedule clock can also
delay or hold its first pass until the listener serves, and stop() always
interrupts that wait.
"""

from __future__ import annotations

import gc
import hashlib
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from agent_rocko import durable_schedule_dispatcher as dispatcher_module
from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    AgentCapsule,
    AgentGoal,
    AgentSchedule,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_schedule_dispatcher import (
    DurableScheduleDispatchIntegrityError,
    DurableScheduleDispatcher,
    ScheduleDispatchEvidence,
)
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
)
from agent_rocko.schedule_dispatch_service import BoundedScheduleDispatchService

GRAPH_ID = "graph-1"
DUE_NS = 10_000_000_000
NOW_NS = 20_000_000_000
DISPATCH_TYPES = (
    "schedule_dispatch.prepared",
    "schedule_dispatch.succeeded",
    "schedule_dispatch.failed",
    "schedule_dispatch.indeterminate",
)


def _session() -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


def _schedule(schedule_id: str) -> AgentSchedule:
    return AgentSchedule(
        AGENT_GRAPH_SCHEMA_VERSION,
        GRAPH_ID,
        schedule_id,
        "rocko",
        "goal-1",
        "once",
        None,
        DUE_NS,
        True,
        0,
    )


def _authority(root: Path, schedule_ids: tuple[str, ...] = ()) -> DurableAgentGraphAuthority:
    authority = DurableAgentGraphAuthority(
        HarnessEventStore(root / "events.sqlite3"),
        session=_session(),
        graph_id=GRAPH_ID,
    )
    snapshot = authority.create_capsule(
        AgentCapsule(
            AGENT_GRAPH_SCHEMA_VERSION, GRAPH_ID, "rocko", _session(),
            "master_orchestrator", "system", None, "Rocko", "Own scheduled work",
            "active", "logical", 0, 1_000_000_000, 1_000_000_000, None, (), (),
            True, 8,
        ),
        expected_graph_revision=0,
        command_id="create-rocko",
    ).snapshot
    snapshot = authority.create_goal(
        AgentGoal(
            AGENT_GRAPH_SCHEMA_VERSION, GRAPH_ID, "goal-1", "rocko", None,
            "Exercise bounded schedules", "active", ("schedule-evidence",),
            2_000_000_000, None, 0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="create-goal",
    ).snapshot
    for schedule_id in schedule_ids:
        snapshot = authority.create_schedule(
            _schedule(schedule_id),
            expected_graph_revision=snapshot.revision,
            command_id=f"create-{schedule_id}",
        ).snapshot
    return authority


_noise_commands = iter(range(1, 10**9))


def _append_noise(authority: DurableAgentGraphAuthority, count: int) -> None:
    """Append unrelated conversation events, in 32-event commands."""

    while count > 0:
        batch = min(count, 32)
        number = next(_noise_commands)
        authority.event_store.append_command(
            command_id=f"noise-command-{number}",
            command={"noise": number},
            stream_id=authority.stream_id,
            stream_kind="session",
            session=authority.session,
            operation_id=None,
            correlation_id=f"noise-{number}",
            events=tuple(
                # The graph id is present on purpose: only the type index may
                # exclude these rows.
                HarnessEventSpec("conversation.noise", {"graph_id": GRAPH_ID, "index": index})
                for index in range(batch)
            ),
        )
        count -= batch


def _append_raw(authority, event_type: str, correlation_id: str, payload: dict) -> None:
    authority.event_store.append_command(
        command_id=f"raw-{correlation_id}-{event_type}",
        command={"event_type": event_type, "payload": payload},
        stream_id=authority.stream_id,
        stream_kind="session",
        session=authority.session,
        operation_id=None,
        correlation_id=correlation_id,
        events=(HarnessEventSpec(event_type, payload),),
    )


def _dispatch_id(schedule_id: str, revision: int = 0) -> str:
    material = f"{GRAPH_ID}:{schedule_id}:{revision}".encode("utf-8")
    return f"schedule-dispatch-{hashlib.sha256(material).hexdigest()}"


def _claim(authority: DurableAgentGraphAuthority, schedule_id: str) -> str:
    snapshot = authority.snapshot()
    schedule = next(item for item in snapshot.schedules if item.schedule_id == schedule_id)
    dispatch_id = _dispatch_id(schedule_id, schedule.revision)
    authority.claim_schedule_dispatch(
        schedule_id,
        dispatch_id,
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=schedule.revision,
        observed_at_ns=DUE_NS,
        command_id=dispatch_id,
    )
    return dispatch_id


def _evidence(_context) -> ScheduleDispatchEvidence:
    return ScheduleDispatchEvidence("a" * 64)


def _fail(_context) -> ScheduleDispatchEvidence:
    raise RuntimeError("planned handler failure")


def _head(authority: DurableAgentGraphAuthority) -> tuple[int, str | None]:
    _, sequence, head_hash, _ = authority.event_store.session_routing_fingerprint(
        authority.session
    )
    return sequence, head_hash


class _Spy:
    """Count store reads on the dispatcher's stream and whether a snapshot was pinned."""

    def __init__(self, authority: DurableAgentGraphAuthority) -> None:
        self.authority = authority
        store = authority.event_store
        self.store = store
        self.page_calls: list[int] = []
        self.page_events = 0
        self.typed_calls: list[tuple[str, bool]] = []
        self.fingerprint_pinned: list[bool] = []
        self.snapshot_depth = 0
        self.snapshots_opened = 0
        self.on_typed = None
        self._originals = {
            name: getattr(store, name)
            for name in (
                "read_stream_page",
                "read_stream_events_by_type",
                "session_routing_fingerprint",
                "read_snapshot",
            )
        }
        originals = self._originals

        def read_stream_page(stream_id, **kwargs):
            page = originals["read_stream_page"](stream_id, **kwargs)
            if stream_id == authority.stream_id:
                self.page_calls.append(kwargs.get("after_sequence", 0))
                self.page_events += len(page.events)
            return page

        def read_stream_events_by_type(stream_id, event_type, **kwargs):
            if stream_id == authority.stream_id:
                self.typed_calls.append((event_type, self._pinned()))
                if self.on_typed is not None:
                    self.on_typed(event_type)
            return originals["read_stream_events_by_type"](stream_id, event_type, **kwargs)

        def session_routing_fingerprint(session, **kwargs):
            self.fingerprint_pinned.append(self._pinned())
            return originals["session_routing_fingerprint"](session, **kwargs)

        @contextmanager
        def read_snapshot():
            if self.snapshot_depth == 0:
                self.snapshots_opened += 1
            self.snapshot_depth += 1
            try:
                with originals["read_snapshot"]():
                    yield
            finally:
                self.snapshot_depth -= 1

        store.read_stream_page = read_stream_page
        store.read_stream_events_by_type = read_stream_events_by_type
        store.session_routing_fingerprint = session_routing_fingerprint
        store.read_snapshot = read_snapshot

    def _pinned(self) -> bool:
        return (
            self.snapshot_depth > 0
            and getattr(self.store._pinned, "connection", None) is not None
        )

    def reset(self) -> None:
        self.page_calls.clear()
        self.page_events = 0
        self.typed_calls.clear()
        self.fingerprint_pinned.clear()
        self.snapshots_opened = 0

    def restore(self) -> None:
        for name in self._originals:
            self.store.__dict__.pop(name, None)


class _StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory(
            prefix="ar-wave10-schedule-", ignore_cleanup_errors=True
        )
        self.root = Path(self._directory.name)

    def tearDown(self) -> None:
        # Windows keeps a file open until its last SQLite handle is collected.
        gc.collect()
        self._directory.cleanup()

    def _execute(self, sql: str, parameters: tuple) -> None:
        connection = sqlite3.connect(self.root / "events.sqlite3")
        try:
            connection.execute(sql, parameters)
            connection.commit()
        finally:
            connection.close()


class ColdBootstrapAvoidsFullReplayTest(_StoreCase):
    def test_cold_scan_uses_type_index_and_never_pages_unrelated_history(self) -> None:
        authority = _authority(self.root)
        _append_noise(authority, 260)
        sequence, head_hash = _head(authority)
        self.assertGreaterEqual(sequence, 262)
        dispatcher = DurableScheduleDispatcher(authority, {})
        spy = _Spy(authority)
        try:
            self.assertEqual(dispatcher._dispatch_events(), {})
            self.assertEqual(spy.page_calls, [], "cold bootstrap paged the whole stream")
            self.assertEqual(sorted({item[0] for item in spy.typed_calls}), sorted(DISPATCH_TYPES))
            self.assertEqual(dispatcher._replay_sequence, sequence)
            self.assertEqual(dispatcher._replay_head_hash, head_hash)

            # A full idle dispatch pass on a fresh dispatcher decodes no history
            # through the paged reader either (the graph projection is warm).
            authority.snapshot()
            fresh = DurableScheduleDispatcher(authority, {})
            spy.reset()
            result = fresh.dispatch_due(now_ns=NOW_NS)
            self.assertEqual(result.receipts, ())
            self.assertEqual(spy.page_events, 0)
            self.assertEqual(len(spy.typed_calls), len(DISPATCH_TYPES))
            self.assertEqual(fresh._replay_sequence, sequence)
            self.assertEqual(fresh._replay_head_hash, head_hash)

            # The warm tick reads only the (empty) tail after the verified head.
            spy.reset()
            self.assertEqual(fresh._dispatch_events(), {})
            self.assertEqual(spy.typed_calls, [])
            self.assertEqual(spy.page_calls, [sequence])
            self.assertEqual(spy.page_events, 0)
        finally:
            spy.restore()

    def test_typed_reads_page_through_the_bounded_index_limit(self) -> None:
        authority = _authority(self.root)
        for index in range(5):
            _append_noise(authority, 7)
            _append_raw(authority, "schedule_dispatch.prepared", f"other-{index}",
                        {"graph_id": "graph-other", "dispatch_id": f"other-{index}"})
        original = dispatcher_module.SCHEDULE_DISPATCH_EVENT_PAGE_SIZE
        dispatcher_module.SCHEDULE_DISPATCH_EVENT_PAGE_SIZE = 2
        spy = _Spy(authority)
        try:
            dispatcher = DurableScheduleDispatcher(authority, {})
            # Other graphs' dispatches share the stream but never this projection.
            self.assertEqual(dispatcher._dispatch_events(), {})
            prepared_calls = [item for item in spy.typed_calls if item[0] == DISPATCH_TYPES[0]]
            self.assertEqual(len(prepared_calls), 3)  # 2 + 2 + 1 of 5 rows
            self.assertEqual(spy.page_calls, [])
            self.assertEqual(dispatcher._replay_sequence, _head(authority)[0])
        finally:
            dispatcher_module.SCHEDULE_DISPATCH_EVENT_PAGE_SIZE = original
            spy.restore()

    def test_empty_stream_stays_cold_and_publishes_nothing(self) -> None:
        authority = DurableAgentGraphAuthority(
            HarnessEventStore(self.root / "events.sqlite3"),
            session=_session(),
            graph_id=GRAPH_ID,
        )
        dispatcher = DurableScheduleDispatcher(authority, {})
        spy = _Spy(authority)
        try:
            self.assertEqual(dispatcher._dispatch_events(), {})
            self.assertEqual(spy.typed_calls, [])
            self.assertEqual(spy.page_calls, [])
            self.assertEqual(dispatcher._replay_sequence, 0)
            self.assertIsNone(dispatcher._replay_head_hash)
        finally:
            spy.restore()


class IndexedRecoveryTest(_StoreCase):
    def test_interleaved_occurrences_rebuild_in_sequence_order_and_recover(self) -> None:
        authority = _authority(self.root, ("s-ok", "s-fail", "s-crash", "s-open"))
        handlers = {"s-ok": _evidence, "s-fail": _fail}
        _append_noise(authority, 64)
        first = DurableScheduleDispatcher(authority, handlers)
        # Due order is (due time, schedule id): "s-fail" sorts before "s-ok".
        self.assertEqual(first.dispatch_due(now_ns=NOW_NS, max_dispatches=1).receipts[0].status,
                         "failed")
        _append_noise(authority, 64)
        self.assertEqual(first.dispatch_due(now_ns=NOW_NS, max_dispatches=1).receipts[0].status,
                         "succeeded")
        _append_noise(authority, 64)
        crash_id = _claim(authority, "s-crash")
        _append_noise(authority, 64)
        recovered = DurableScheduleDispatcher(authority, handlers).dispatch_due(now_ns=NOW_NS)
        self.assertEqual([item.status for item in recovered.receipts], ["indeterminate"])
        self.assertEqual(recovered.receipts[0].dispatch_id, crash_id)
        _append_noise(authority, 64)
        open_id = _claim(authority, "s-open")
        _append_noise(authority, 40)
        _append_raw(authority, "schedule_dispatch.prepared", "foreign-dispatch",
                    {"graph_id": "graph-other", "dispatch_id": "foreign-dispatch"})
        _append_noise(authority, 3)
        sequence, head_hash = _head(authority)

        expected = {}
        for event in authority.event_store.read_stream(authority.stream_id):
            if event.event_type in DISPATCH_TYPES and event.payload.get("graph_id") == GRAPH_ID:
                expected.setdefault(event.correlation_id, []).append(event)
        self.assertEqual(len(expected), 4)

        calls = []
        cold = DurableScheduleDispatcher(
            authority,
            {schedule_id: (lambda context: calls.append(context) or _evidence(context))
             for schedule_id in ("s-ok", "s-fail", "s-crash", "s-open")},
        )
        spy = _Spy(authority)
        try:
            grouped = cold._dispatch_events()
            self.assertEqual(spy.page_calls, [])
            self.assertEqual({key: list(value) for key, value in grouped.items()}, expected)
            for events in grouped.values():
                sequences = [event.sequence for event in events]
                self.assertEqual(sequences, sorted(sequences))
            self.assertEqual(
                [events[-1].event_type for events in grouped.values()].count(
                    "schedule_dispatch.prepared"),
                1,
            )
            self.assertEqual(len(grouped[open_id]), 1)
            self.assertNotIn("foreign-dispatch", grouped)
            self.assertEqual(cold._replay_sequence, sequence)
            self.assertEqual(cold._replay_head_hash, head_hash)

            result = cold.dispatch_due(now_ns=NOW_NS)
            self.assertEqual(result.recovered_indeterminate_count, 1)
            self.assertEqual([(item.dispatch_id, item.status, item.failure_code)
                              for item in result.receipts],
                             [(open_id, "indeterminate", "prepared_without_terminal")])
            self.assertEqual(calls, [], "a recovered occurrence must never be replayed")

            # The recovery's own terminal is observed by the warm tail, in order.
            after = cold._dispatch_events()
            self.assertEqual([event.event_type for event in after[open_id]],
                             ["schedule_dispatch.prepared", "schedule_dispatch.indeterminate"])
            self.assertEqual(cold._replay_sequence, _head(authority)[0])
            self.assertEqual(cold.dispatch_due(now_ns=NOW_NS).receipts, ())
        finally:
            spy.restore()


class SnapshotAtomicityTest(_StoreCase):
    def test_head_and_typed_reads_share_one_snapshot(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 100)
        dispatcher = DurableScheduleDispatcher(authority, {"s-ok": _evidence})
        spy = _Spy(authority)
        try:
            dispatcher._dispatch_events()
            self.assertEqual(spy.snapshots_opened, 1)
            self.assertEqual(spy.fingerprint_pinned, [True])
            self.assertEqual(len(spy.typed_calls), len(DISPATCH_TYPES))
            self.assertTrue(all(pinned for _, pinned in spy.typed_calls))
            self.assertIsNone(getattr(authority.event_store._pinned, "connection", None))
        finally:
            spy.restore()

    def test_concurrent_append_lands_after_the_snapshot_and_is_seen_by_the_tail(self) -> None:
        authority = _authority(self.root, ("s-race", "s-next"))
        _append_noise(authority, 90)
        before_sequence, before_hash = _head(authority)
        other = DurableAgentGraphAuthority(
            HarnessEventStore(self.root / "events.sqlite3"),
            session=_session(),
            graph_id=GRAPH_ID,
        )
        race_ids: list[str] = []
        errors: list[BaseException] = []

        def append_from_another_connection(event_type: str) -> None:
            if race_ids or event_type != DISPATCH_TYPES[0]:
                return

            def claim() -> None:
                try:
                    race_ids.append(_claim(other, "s-race"))
                except BaseException as error:  # pragma: no cover - surfaced below
                    errors.append(error)

            thread = threading.Thread(target=claim)
            thread.start()
            thread.join(30)
            self.assertFalse(thread.is_alive())

        handled = []
        dispatcher = DurableScheduleDispatcher(
            authority,
            {"s-race": lambda context: handled.append(context) or _evidence(context),
             "s-next": _evidence},
        )
        spy = _Spy(authority)
        spy.on_typed = append_from_another_connection
        try:
            self.assertEqual(dispatcher._dispatch_events(), {})
            self.assertEqual(errors, [])
            self.assertEqual(len(race_ids), 1)
            # The snapshot predates the concurrent claim: nothing was skipped.
            self.assertEqual(dispatcher._replay_sequence, before_sequence)
            self.assertEqual(dispatcher._replay_head_hash, before_hash)
            spy.on_typed = None

            spy.reset()
            grouped = dispatcher._dispatch_events()
            self.assertEqual(spy.typed_calls, [])
            self.assertEqual(spy.page_calls[0], before_sequence)
            self.assertEqual([event.event_type for event in grouped[race_ids[0]]],
                             ["schedule_dispatch.prepared"])
            self.assertEqual(dispatcher._replay_sequence, _head(authority)[0])

            # Progression: the recovered claim and a new dispatch are each seen once.
            authority.snapshot()
            result = dispatcher.dispatch_due(now_ns=NOW_NS)
            self.assertEqual(sorted(item.status for item in result.receipts),
                             ["indeterminate", "succeeded"])
            self.assertEqual(handled, [])
            _append_noise(authority, 33)
            grouped = dispatcher._dispatch_events()
            self.assertEqual(len(grouped), 2)
            for events in grouped.values():
                self.assertEqual(len(events), 2)
            self.assertEqual(dispatcher._replay_sequence, _head(authority)[0])
            fresh = DurableScheduleDispatcher(authority, {})
            self.assertEqual(fresh._dispatch_events(), grouped)
        finally:
            spy.restore()


class FailClosedIntegrityTest(_StoreCase):
    def _cold(self, authority) -> DurableScheduleDispatcher:
        return DurableScheduleDispatcher(authority, {"s-ok": _evidence})

    def test_terminal_without_prepared_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        _append_raw(authority, "schedule_dispatch.succeeded", "orphan-dispatch", {
            "graph_id": GRAPH_ID, "dispatch_id": "orphan-dispatch", "status": "succeeded",
            "prepared_event_hash": "b" * 64, "evidence": None, "failure_code": None,
        })
        with self.assertRaisesRegex(DurableScheduleDispatchIntegrityError, "prepared event"):
            self._cold(authority).dispatch_due(now_ns=NOW_NS)

    def test_mismatched_prepared_hash_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        dispatch_id = _claim(authority, "s-ok")
        _append_noise(authority, 20)
        _append_raw(authority, "schedule_dispatch.succeeded", dispatch_id, {
            "graph_id": GRAPH_ID, "dispatch_id": dispatch_id, "status": "succeeded",
            "prepared_event_hash": "c" * 64,
            "evidence": {"evidence_sha256": "a" * 64, "operation_id": None},
            "failure_code": None,
        })
        with self.assertRaisesRegex(DurableScheduleDispatchIntegrityError, "differs from its prepared"):
            self._cold(authority).dispatch_due(now_ns=NOW_NS)

    def test_malformed_schedule_snapshot_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        _append_raw(authority, "schedule_dispatch.prepared", "bad-dispatch", {
            "graph_id": GRAPH_ID, "dispatch_id": "bad-dispatch", "schedule": {"bogus": True},
        })
        with self.assertRaisesRegex(DurableScheduleDispatchIntegrityError, "schedule snapshot"):
            self._cold(authority).dispatch_due(now_ns=NOW_NS)

    def test_duplicate_prepared_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        dispatch_id = _claim(authority, "s-ok")
        _append_noise(authority, 10)
        _append_raw(authority, "schedule_dispatch.prepared", dispatch_id, {
            "graph_id": GRAPH_ID, "dispatch_id": dispatch_id, "schedule": None,
        })
        with self.assertRaisesRegex(DurableScheduleDispatchIntegrityError, "exactly one prepared"):
            self._cold(authority).dispatch_due(now_ns=NOW_NS)

    def test_tampered_dispatch_row_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        _claim(authority, "s-ok")
        _append_noise(authority, 10)
        self._execute(
            "UPDATE harness_events SET payload_json=? WHERE stream_id=? "
            "AND event_type='schedule_dispatch.prepared'",
            (b'{"graph_id":"graph-1"}', authority.stream_id),
        )
        with self.assertRaises(HarnessEventStoreIntegrityError):
            self._cold(authority)._dispatch_events()

    def test_broken_chain_link_before_a_dispatch_row_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        _claim(authority, "s-ok")
        _append_noise(authority, 10)
        connection = sqlite3.connect(self.root / "events.sqlite3")
        try:
            prepared_sequence = connection.execute(
                "SELECT sequence FROM harness_events WHERE stream_id=? "
                "AND event_type='schedule_dispatch.prepared'",
                (authority.stream_id,),
            ).fetchone()[0]
        finally:
            connection.close()
        self._execute(
            "UPDATE harness_events SET event_hash=? WHERE stream_id=? AND sequence=?",
            ("d" * 64, authority.stream_id, prepared_sequence - 1),
        )
        with self.assertRaisesRegex(HarnessEventStoreIntegrityError, "hash-chain"):
            self._cold(authority)._dispatch_events()

    def test_stream_head_mismatch_fails_closed_and_publishes_nothing(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        _append_noise(authority, 50)
        self._execute(
            "UPDATE harness_streams SET head_hash=? WHERE stream_id=?",
            ("e" * 64, authority.stream_id),
        )
        dispatcher = self._cold(authority)
        with self.assertRaises(HarnessEventStoreIntegrityError):
            dispatcher._dispatch_events()
        self.assertEqual(dispatcher._replay_sequence, 0)
        self.assertIsNone(dispatcher._replay_head_hash)
        self.assertEqual(dispatcher._replayed_dispatches, {})

    def test_reconstruction_limit_is_enforced_before_reading(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        original = dispatcher_module.MAX_SCHEDULE_DISPATCH_EVENTS
        dispatcher_module.MAX_SCHEDULE_DISPATCH_EVENTS = 2
        spy = _Spy(authority)
        try:
            with self.assertRaisesRegex(DurableScheduleDispatchIntegrityError, "reconstruction limit"):
                self._cold(authority)._dispatch_events()
            self.assertEqual(spy.typed_calls, [])
        finally:
            dispatcher_module.MAX_SCHEDULE_DISPATCH_EVENTS = original
            spy.restore()

    def test_warm_head_change_still_fails_closed(self) -> None:
        authority = _authority(self.root, ("s-ok",))
        dispatcher = self._cold(authority)
        dispatcher._dispatch_events()
        self._execute(
            "UPDATE harness_events SET event_hash=? WHERE stream_id=? AND sequence=?",
            ("f" * 64, authority.stream_id, dispatcher._replay_sequence),
        )
        self._execute(
            "UPDATE harness_streams SET head_hash=? WHERE stream_id=?",
            ("f" * 64, authority.stream_id),
        )
        with self.assertRaises((DurableScheduleDispatchIntegrityError, HarnessEventStoreIntegrityError)):
            dispatcher._dispatch_events()


def _result() -> dict:
    return {
        "receipts": [],
        "missing_handler_schedule_ids": [],
        "remaining_due_schedule_ids": [],
        "recovered_indeterminate_count": 0,
    }


class ScheduleServiceStartupTest(unittest.TestCase):
    def _service(self, ticked: threading.Event, calls: list) -> BoundedScheduleDispatchService:
        def dispatch(**kwargs):
            calls.append(time.monotonic())
            ticked.set()
            return _result()

        return BoundedScheduleDispatchService(dispatch, tick_seconds=60.0)

    def test_default_start_still_ticks_immediately(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        started = time.monotonic()
        service.start()
        try:
            self.assertTrue(ticked.wait(5))
            self.assertLess(calls[0] - started, 5)
        finally:
            self.assertTrue(service.stop(timeout_seconds=5)["clean"])

    def test_startup_delay_postpones_first_tick_and_stop_interrupts_it(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        with self.assertRaises(ValueError):
            service.start(startup_delay_seconds=-1)
        with self.assertRaises(TypeError):
            service.start(startup_delay_seconds=True)
        service.start(startup_delay_seconds=0.3)
        self.assertFalse(ticked.wait(0.1))
        self.assertTrue(ticked.wait(5))
        self.assertTrue(service.stop(timeout_seconds=5)["clean"])

        ticked.clear()
        calls.clear()
        service.start(startup_delay_seconds=3_000)
        started = time.monotonic()
        result = service.stop(timeout_seconds=5)
        self.assertTrue(result["clean"])
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(calls, [])
        self.assertEqual(service.snapshot().ticks_started, 1)

    def test_hold_waits_for_serving(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        service.hold(fallback_seconds=60)
        service.start()
        try:
            self.assertFalse(ticked.wait(0.3))
            self.assertEqual(calls, [])
            service.serving()
            self.assertTrue(ticked.wait(5))
        finally:
            self.assertTrue(service.stop(timeout_seconds=5)["clean"])

    def test_hold_falls_back_after_its_bound(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        service.hold(fallback_seconds=0.2)
        service.start()
        try:
            self.assertTrue(ticked.wait(5))
        finally:
            self.assertTrue(service.stop(timeout_seconds=5)["clean"])

    def test_stop_ends_a_hold_without_ticking(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        service.hold(fallback_seconds=3_000)
        service.start(startup_delay_seconds=0.0)
        time.sleep(0.05)
        started = time.monotonic()
        result = service.stop(timeout_seconds=5)
        self.assertTrue(result["clean"])
        self.assertFalse(result["thread_alive"])
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(calls, [])
        self.assertEqual(service.snapshot().state, "stopped")

    def test_tick_after_stop_request_does_not_dispatch(self) -> None:
        ticked, calls = threading.Event(), []
        service = self._service(ticked, calls)
        # Direct passes still run when no clock thread exists.
        self.assertTrue(service._tick(0))
        self.assertEqual(len(calls), 1)
        service.hold(fallback_seconds=3_000)
        service.start()
        stop_event = service._stop_event
        generation = service.snapshot().generation
        stop_event.set()
        self.assertFalse(service._tick(generation))
        self.assertEqual(len(calls), 1)
        self.assertTrue(service.stop(timeout_seconds=5)["clean"])


if __name__ == "__main__":
    unittest.main()
