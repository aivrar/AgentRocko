from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.standing_autonomous_grants import (
    STANDING_GRANT_EVENT,
    STANDING_RESERVE_EVENT,
    StandingAutonomousGrantAuthority,
)
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, full_auto_stops_running


class _FakePrincipal:
    principal_id = "first-party-ui:owner-test"
    authenticated = True
    remote = False


class _FakeCapsule:
    capsule_id = "rocko"
    session = SessionIdentity(
        schema_version=1,
        service_id="agent_rocko",
        build_id="test-build",
        instance_id="test-inst",
        session_id="sess-rocko",
    )


class _FakeFabric:
    def __init__(self, store):
        self.event_store = store
        self.permission_checks = []

    def _retained_capsule(self, capsule_id):
        assert capsule_id == "rocko"
        return _FakeCapsule()

    def require_capsule_permission(self, *, principal_id, capsule_id, permission):
        self.permission_checks.append((principal_id, capsule_id, permission))


class _StrictNoSqlStore:
    def read_stream_events_by_type(self, *args, **kwargs):
        raise AssertionError("stops_only=True must not scan harness_events")

    def read_correlation(self, *args, **kwargs):
        raise AssertionError("stops_only=True must not read correlations")

    def read_correlations(self, *args, **kwargs):
        raise AssertionError("stops_only=True must not read correlations")

    def read_stream_head(self, *args, **kwargs):
        raise AssertionError("stops_only=True must not read stream head")


def test_execution_grants_stops_only_skips_sqlite_completely():
    store = _StrictNoSqlStore()
    fabric = _FakeFabric(store)
    runtime = SimpleNamespace(controller=SimpleNamespace(fabric=fabric))
    auth = TaskExecutionAuthorization(runtime)

    result = auth.status(_FakePrincipal(), capsule_id="rocko", stops_only=True)

    assert result["capsule_id"] == "rocko"
    assert result["grants"] == []
    assert result["next_before_sequence"] is None
    expected_stops = full_auto_stops_running()
    assert result["never_asks"] == expected_stops["never_asks"]
    assert result["runs_without_asking"] == expected_stops["runs_without_asking"]
    assert fabric.permission_checks == [(_FakePrincipal.principal_id, "rocko", "read_content")]


def test_standing_events_single_flight_coalesces_concurrent_cold_scans():
    scan_calls = []
    scan_entered = threading.Event()
    release_scan = threading.Event()
    call_lock = threading.Lock()

    grant_ev = SimpleNamespace(
        sequence=1,
        payload={"grant_id": "sg-1", "capsule_id": "rocko"},
    )
    reserve_ev_a = SimpleNamespace(
        sequence=2,
        payload={
            "grant_id": "sg-1",
            "capsule_id": "rocko",
            "wake_request_id": "req-1",
            "invocation_sha256": "a" * 64,
        },
    )
    reserve_ev_b = SimpleNamespace(
        sequence=3,
        payload={
            "grant_id": "sg-1",
            "capsule_id": "rocko",
            "wake_request_id": "req-2",
            "invocation_sha256": "b" * 64,
        },
    )

    class _SlowStandingStore:
        def read_stream_head(self, stream_id):
            return (3, "h" * 64)

        def read_stream_events_by_type(self, stream_id, event_type, *, after_sequence=0, limit=500, newest=False):
            with call_lock:
                scan_calls.append((event_type, after_sequence))
            if event_type == STANDING_GRANT_EVENT:
                scan_entered.set()
                assert release_scan.wait(timeout=5.0)
                return (grant_ev,) if after_sequence < 1 else ()
            if event_type == STANDING_RESERVE_EVENT:
                return tuple(ev for ev in (reserve_ev_a, reserve_ev_b) if ev.sequence > after_sequence)
            return ()

    store = _SlowStandingStore()
    fabric = _FakeFabric(store)
    standing = StandingAutonomousGrantAuthority(SimpleNamespace(fabric=fabric, store=store))
    capsule = _FakeCapsule()

    results = []
    errors = []

    def _worker():
        try:
            results.append(standing.turn_effect_counts(capsule, ("req-1", "req-2", "req-missing")))
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t1.start()
    assert scan_entered.wait(timeout=5.0)

    t2 = threading.Thread(target=_worker)
    t3 = threading.Thread(target=_worker)
    t2.start()
    t3.start()
    time.sleep(0.05)
    release_scan.set()

    for t in (t1, t2, t3):
        t.join(timeout=5.0)

    assert not errors
    assert len(results) == 3
    for counts in results:
        assert counts == {"req-1": 1, "req-2": 1, "req-missing": 0}
    # Single-flight lock ensures only ONE thread scanned each standing event type (3 total calls, not 9).
    assert len([c for c in scan_calls if c[0] == STANDING_GRANT_EVENT]) == 1
    assert len([c for c in scan_calls if c[0] == STANDING_RESERVE_EVENT]) == 1
