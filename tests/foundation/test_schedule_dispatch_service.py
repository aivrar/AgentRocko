from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from agent_rocko.distro_containment import DistroShutdownIncomplete
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.schedule_dispatch_service import (
    BoundedScheduleDispatchService,
    ScheduleDispatchShutdownParticipant,
)


def _result(*, receipts=(), missing=(), remaining=(), recovered=0):
    return {
        "receipts": list(receipts),
        "missing_handler_schedule_ids": list(missing),
        "remaining_due_schedule_ids": list(remaining),
        "recovered_indeterminate_count": recovered,
    }


def _wait_until(predicate, *, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before timeout")


def test_schedule_service_is_opt_in_single_threaded_and_dispatch_bounded():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs)
        entered.set()
        assert release.wait(2)
        return _result()

    service = BoundedScheduleDispatchService(
        dispatch,
        tick_seconds=0.01,
        max_dispatches_per_tick=3,
        clock_ns=lambda: 123,
    )
    assert calls == []
    first = service.start()
    second = service.start()
    assert first.generation == second.generation == 1
    assert entered.wait(1)
    time.sleep(0.04)
    assert calls == [{"observed_at_ns": 123, "max_dispatches": 3}]

    release.set()
    result = service.stop(timeout_seconds=2)
    assert result["clean"] is True
    assert service.snapshot().thread_alive is False


def test_schedule_service_retries_after_failure_with_bounded_backoff(tmp_path: Path):
    calls = []
    succeeded = threading.Event()

    def dispatch(**kwargs):
        calls.append((time.monotonic(), kwargs))
        if len(calls) == 1:
            raise RuntimeError("planned test failure")
        succeeded.set()
        return _result(receipts=({"id": "one"},))

    operation_log = OperationDebugLog(tmp_path / "logs")
    service = BoundedScheduleDispatchService(
        dispatch,
        operation_log=operation_log,
        tick_seconds=0.01,
        max_dispatches_per_tick=1,
        failure_backoff_seconds=0.05,
        max_failure_backoff_seconds=0.05,
    )
    service.start()
    assert succeeded.wait(2)
    service.stop(timeout_seconds=2)

    assert calls[1][0] - calls[0][0] >= 0.04
    snapshot = service.snapshot()
    assert snapshot.ticks_failed == 1
    assert snapshot.ticks_completed >= 1
    assert snapshot.consecutive_failures == 0
    assert snapshot.last_receipt_count == 1
    records = operation_log.tail(limit=20)
    event_types = [record["event_type"] for record in records]
    assert "harness.schedule.clock.tick_failed" in event_types
    failure = next(
        record
        for record in records
        if record["event_type"] == "harness.schedule.clock.tick_failed"
    )
    assert failure["details"]["exception"]["type"] == "RuntimeError"
    assert failure["details"]["next_delay_seconds"] == 0.05


def test_schedule_shutdown_participant_reports_bounded_join_timeout():
    entered = threading.Event()
    release = threading.Event()

    def dispatch(**_kwargs):
        entered.set()
        assert release.wait(2)
        return _result()

    service = BoundedScheduleDispatchService(dispatch, tick_seconds=0.01)
    participant = ScheduleDispatchShutdownParticipant(
        service,
        timeout_seconds=0.01,
    )
    assert participant.participant_id == "activity-schedule-dispatch-clock"
    assert participant.participant_id < "browser-control"
    service.start()
    assert entered.wait(1)

    with pytest.raises(DistroShutdownIncomplete, match="schedule clock"):
        participant.stop()
    assert service.snapshot().state == "stopping"
    assert service.snapshot().thread_alive is True
    assert service.stop(timeout_seconds=0.0) == {
        "state": "stop_timeout",
        "clean": False,
        "thread_alive": True,
        "generation": 1,
    }
    release.set()
    _wait_until(lambda: not service.snapshot().thread_alive)
    assert participant.stop()["clean"] is True


def test_schedule_service_fails_closed_on_oversized_dispatch_result():
    attempted = threading.Event()

    def dispatch(**_kwargs):
        attempted.set()
        return _result(receipts=({}, {}))

    service = BoundedScheduleDispatchService(
        dispatch,
        tick_seconds=0.01,
        max_dispatches_per_tick=1,
        failure_backoff_seconds=0.05,
        max_failure_backoff_seconds=0.05,
    )
    service.start()
    assert attempted.wait(1)
    _wait_until(lambda: service.snapshot().ticks_failed >= 1)
    service.stop(timeout_seconds=2)
    assert service.snapshot().ticks_completed == 0
    assert service.snapshot().last_failure_type == "ValueError"


def test_schedule_service_logs_and_backs_off_when_clock_observation_fails(
    tmp_path: Path,
):
    operation_log = OperationDebugLog(tmp_path / "logs")
    service = BoundedScheduleDispatchService(
        lambda **_kwargs: _result(),
        operation_log=operation_log,
        tick_seconds=0.01,
        failure_backoff_seconds=0.05,
        max_failure_backoff_seconds=0.05,
        clock_ns=lambda: 0,
    )
    service.start()
    _wait_until(lambda: service.snapshot().ticks_failed >= 1)
    assert service.snapshot().thread_alive is True
    service.stop(timeout_seconds=2)
    failure = next(
        record
        for record in operation_log.tail(limit=20)
        if record["event_type"] == "harness.schedule.clock.tick_failed"
    )
    assert failure["details"]["exception"]["type"] == "ValueError"
