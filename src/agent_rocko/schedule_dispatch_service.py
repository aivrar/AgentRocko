"""Owned, opt-in background clock for durable orchestrator schedules.

The existing orchestrator fabric remains the only authority that knows how a
due schedule is dispatched.  This service owns only one bounded clock thread:
it supplies a wall-clock observation and dispatch limit, then waits.  It does
not create schedules, inspect mailboxes, or infer handlers.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .distro_containment import DistroShutdownIncomplete
from .durable_schedule_dispatcher import MAX_SCHEDULE_DISPATCHES_PER_PASS
from .operation_debug_log import OperationDebugLog, OperationDebugLogError


MIN_SCHEDULE_TICK_SECONDS = 0.01
MAX_SCHEDULE_TICK_SECONDS = 3_600.0
MAX_SCHEDULE_FAILURE_BACKOFF_SECONDS = 3_600.0
MAX_SCHEDULE_RESULT_IDENTIFIERS = 1_000_000
DEFAULT_SCHEDULE_TICK_SECONDS = 1.0
DEFAULT_SCHEDULE_FAILURE_BACKOFF_SECONDS = 2.0
DEFAULT_SCHEDULE_MAX_FAILURE_BACKOFF_SECONDS = 60.0
DEFAULT_SCHEDULE_STOP_TIMEOUT_SECONDS = 5.0
# A held clock starts its first pass after serving(), or this long after start().
DEFAULT_SCHEDULE_HOLD_FALLBACK_SECONDS = 120.0


DispatchDueSchedules = Callable[..., Mapping[str, Any]]


def _seconds(
    value: float,
    field: str,
    *,
    minimum: float = MIN_SCHEDULE_TICK_SECONDS,
    maximum: float = MAX_SCHEDULE_TICK_SECONDS,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    value = float(value)
    if not minimum <= value <= maximum:
        raise ValueError(f"{field} must be within [{minimum}, {maximum}]")
    return value


def _count_result_items(value: Any, field: str, *, maximum: int) -> int:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"schedule dispatch {field} must be a sequence")
    count = len(value)
    if count > maximum:
        raise ValueError(f"schedule dispatch {field} exceeds its item limit")
    return count


@dataclass(frozen=True)
class ScheduleDispatchServiceSnapshot:
    """Content-free current state of the single owned clock thread."""

    state: str
    generation: int
    thread_alive: bool
    ticks_started: int
    ticks_completed: int
    ticks_failed: int
    consecutive_failures: int
    last_tick_started_at_ns: int | None
    last_tick_completed_at_ns: int | None
    last_success_at_ns: int | None
    last_failure_at_ns: int | None
    last_failure_type: str | None
    last_receipt_count: int
    last_missing_handler_count: int
    last_remaining_due_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "generation": self.generation,
            "thread_alive": self.thread_alive,
            "ticks_started": self.ticks_started,
            "ticks_completed": self.ticks_completed,
            "ticks_failed": self.ticks_failed,
            "consecutive_failures": self.consecutive_failures,
            "last_tick_started_at_ns": self.last_tick_started_at_ns,
            "last_tick_completed_at_ns": self.last_tick_completed_at_ns,
            "last_success_at_ns": self.last_success_at_ns,
            "last_failure_at_ns": self.last_failure_at_ns,
            "last_failure_type": self.last_failure_type,
            "last_receipt_count": self.last_receipt_count,
            "last_missing_handler_count": self.last_missing_handler_count,
            "last_remaining_due_count": self.last_remaining_due_count,
        }


class BoundedScheduleDispatchService:
    """Run non-overlapping bounded schedule-dispatch passes on one thread."""

    def __init__(
        self,
        dispatch_due_schedules: DispatchDueSchedules,
        *,
        operation_log: OperationDebugLog | None = None,
        tick_seconds: float = DEFAULT_SCHEDULE_TICK_SECONDS,
        max_dispatches_per_tick: int = MAX_SCHEDULE_DISPATCHES_PER_PASS,
        failure_backoff_seconds: float = DEFAULT_SCHEDULE_FAILURE_BACKOFF_SECONDS,
        max_failure_backoff_seconds: float = (
            DEFAULT_SCHEDULE_MAX_FAILURE_BACKOFF_SECONDS
        ),
        clock_ns: Callable[[], int] | None = None,
    ) -> None:
        if not callable(dispatch_due_schedules):
            raise TypeError("dispatch_due_schedules must be callable")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if (
            isinstance(max_dispatches_per_tick, bool)
            or not isinstance(max_dispatches_per_tick, int)
            or not 1 <= max_dispatches_per_tick <= MAX_SCHEDULE_DISPATCHES_PER_PASS
        ):
            raise ValueError(
                "max_dispatches_per_tick must be between 1 and "
                f"{MAX_SCHEDULE_DISPATCHES_PER_PASS}"
            )
        if clock_ns is not None and not callable(clock_ns):
            raise TypeError("clock_ns must be callable or null")
        self.dispatch_due_schedules = dispatch_due_schedules
        self.operation_log = operation_log
        self.tick_seconds = _seconds(tick_seconds, "tick_seconds")
        self.max_dispatches_per_tick = max_dispatches_per_tick
        self.failure_backoff_seconds = _seconds(
            failure_backoff_seconds,
            "failure_backoff_seconds",
        )
        self.max_failure_backoff_seconds = _seconds(
            max_failure_backoff_seconds,
            "max_failure_backoff_seconds",
        )
        if self.max_failure_backoff_seconds < self.failure_backoff_seconds:
            raise ValueError(
                "max_failure_backoff_seconds cannot be below failure_backoff_seconds"
            )
        self.clock_ns = time.time_ns if clock_ns is None else clock_ns
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._state = "stopped"
        self._generation = 0
        self._ticks_started = 0
        self._ticks_completed = 0
        self._ticks_failed = 0
        self._consecutive_failures = 0
        self._last_tick_started_at_ns: int | None = None
        self._last_tick_completed_at_ns: int | None = None
        self._last_success_at_ns: int | None = None
        self._last_failure_at_ns: int | None = None
        self._last_failure_type: str | None = None
        self._last_receipt_count = 0
        self._last_missing_handler_count = 0
        self._last_remaining_due_count = 0
        self._last_idle_log_monotonic_ns = 0
        # Unheld by default: the first pass needs no listener signal.
        self._serving = threading.Event()
        self._serving.set()
        self._hold_wake = threading.Event()
        self._hold_fallback_seconds = DEFAULT_SCHEDULE_HOLD_FALLBACK_SECONDS

    def _emit(
        self,
        *,
        event_type: str,
        level: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        error: Exception | None = None,
    ) -> None:
        if self.operation_log is None:
            return
        correlation = {"service_generation": self._generation}
        try:
            if error is None:
                self.operation_log.emit(
                    level=level,
                    event_type=event_type,
                    component="harness.schedule.clock",
                    message=message,
                    correlation=correlation,
                    details=details,
                    outcome=outcome,
                    durable=level != "DEBUG",
                )
            else:
                self.operation_log.exception(
                    event_type=event_type,
                    component="harness.schedule.clock",
                    message=message,
                    error=error,
                    correlation=correlation,
                    details=details,
                )
        except (OperationDebugLogError, OSError):
            return

    def snapshot(self) -> ScheduleDispatchServiceSnapshot:
        with self._lock:
            thread = self._thread
            return ScheduleDispatchServiceSnapshot(
                self._state,
                self._generation,
                thread is not None and thread.is_alive(),
                self._ticks_started,
                self._ticks_completed,
                self._ticks_failed,
                self._consecutive_failures,
                self._last_tick_started_at_ns,
                self._last_tick_completed_at_ns,
                self._last_success_at_ns,
                self._last_failure_at_ns,
                self._last_failure_type,
                self._last_receipt_count,
                self._last_missing_handler_count,
                self._last_remaining_due_count,
            )

    def hold(
        self,
        fallback_seconds: float = DEFAULT_SCHEDULE_HOLD_FALLBACK_SECONDS,
    ) -> None:
        """Before start(): the first pass waits for serving(), or ``fallback_seconds``.

        Keeps the cold first pass off the disk while the listener binds and the
        UI hydrates. stop() ends a hold at once, so shutdown is never blocked.
        """

        fallback = _seconds(
            fallback_seconds,
            "fallback_seconds",
            minimum=0.0,
            maximum=MAX_SCHEDULE_TICK_SECONDS,
        )
        with self._lock:
            self._hold_fallback_seconds = fallback
            self._serving.clear()

    def serving(self) -> None:
        """The listener serves now; a held first pass may begin."""

        self._serving.set()
        self._hold_wake.set()

    def _await_serving(self, stop_event: threading.Event) -> None:
        with self._lock:
            fallback = self._hold_fallback_seconds
        deadline = time.monotonic() + fallback
        while True:
            self._hold_wake.clear()
            if self._serving.is_set() or stop_event.is_set():
                break
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self._hold_wake.wait(left)
        # A hold covers one first pass only; a later restart is not held.
        self._serving.set()

    def start(
        self,
        *,
        immediate: bool = True,
        startup_delay_seconds: float | None = None,
    ) -> ScheduleDispatchServiceSnapshot:
        """Start one clock thread; repeated starts never create another.

        Without ``startup_delay_seconds`` the first pass runs at once when
        ``immediate`` and after ``tick_seconds`` otherwise. With it, the first
        pass waits exactly that long (after any hold); stop() interrupts it.
        """

        if not isinstance(immediate, bool):
            raise TypeError("immediate must be boolean")
        if startup_delay_seconds is None:
            delay = 0.0 if immediate else self.tick_seconds
        else:
            delay = _seconds(
                startup_delay_seconds,
                "startup_delay_seconds",
                minimum=0.0,
                maximum=MAX_SCHEDULE_TICK_SECONDS,
            )
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.snapshot()
            self._generation += 1
            generation = self._generation
            stop_event = threading.Event()
            thread = threading.Thread(
                target=self._run,
                args=(generation, stop_event, delay),
                name="agent-rocko-schedule-dispatch",
                daemon=True,
            )
            self._stop_event = stop_event
            self._thread = thread
            self._state = "running"
            try:
                thread.start()
            except BaseException:
                self._state = "stopped"
                self._thread = None
                self._stop_event = None
                raise
        self._emit(
            event_type="harness.schedule.clock.started",
            level="INFO",
            message="Autonomous durable schedule clock started",
            outcome="started",
            details={
                "tick_seconds": self.tick_seconds,
                "max_dispatches_per_tick": self.max_dispatches_per_tick,
                "immediate": immediate,
                "startup_delay_seconds": delay,
                "held": not self._serving.is_set(),
            },
        )
        return self.snapshot()

    def _result_counts(self, result: Any) -> tuple[int, int, int, int]:
        if not isinstance(result, Mapping):
            raise TypeError("schedule dispatch must return a mapping")
        receipts = _count_result_items(
            result.get("receipts"),
            "receipts",
            maximum=self.max_dispatches_per_tick,
        )
        missing = _count_result_items(
            result.get("missing_handler_schedule_ids"),
            "missing_handler_schedule_ids",
            maximum=MAX_SCHEDULE_RESULT_IDENTIFIERS,
        )
        remaining = _count_result_items(
            result.get("remaining_due_schedule_ids"),
            "remaining_due_schedule_ids",
            maximum=MAX_SCHEDULE_RESULT_IDENTIFIERS,
        )
        recovered = result.get("recovered_indeterminate_count")
        if (
            isinstance(recovered, bool)
            or not isinstance(recovered, int)
            or not 0 <= recovered <= receipts
        ):
            raise ValueError(
                "schedule dispatch recovered_indeterminate_count is invalid"
            )
        return receipts, missing, remaining, recovered

    def _tick(self, generation: int) -> bool:
        started_monotonic_ns = time.monotonic_ns()
        observed_at_ns: int | None = None
        with self._lock:
            if generation != self._generation:
                return False
            # Cooperative shutdown: never begin a pass once stop() was asked.
            # A direct call without a running clock has no stop event.
            if self._stop_event is not None and self._stop_event.is_set():
                return False
            self._ticks_started += 1
        try:
            observed_at_ns = self.clock_ns()
            if (
                isinstance(observed_at_ns, bool)
                or not isinstance(observed_at_ns, int)
                or observed_at_ns < 1
            ):
                raise ValueError("schedule clock returned an invalid timestamp")
            with self._lock:
                self._last_tick_started_at_ns = observed_at_ns
            result = self.dispatch_due_schedules(
                observed_at_ns=observed_at_ns,
                max_dispatches=self.max_dispatches_per_tick,
            )
            receipts, missing, remaining, recovered = self._result_counts(result)
        except Exception as error:
            failed_at_ns = max(time.time_ns(), 1)
            with self._lock:
                self._ticks_failed += 1
                self._consecutive_failures += 1
                self._last_failure_at_ns = failed_at_ns
                self._last_failure_type = type(error).__name__
            next_delay = self._next_delay()
            self._emit(
                event_type="harness.schedule.clock.tick_failed",
                level="ERROR",
                message="Autonomous durable schedule dispatch pass failed",
                outcome="failed",
                details={
                    "observed_at_ns": observed_at_ns,
                    "consecutive_failures": self.snapshot().consecutive_failures,
                    "next_delay_seconds": next_delay,
                },
                error=error,
            )
            return False
        completed_at_ns = max(time.time_ns(), 1)
        duration_ms = (time.monotonic_ns() - started_monotonic_ns) / 1_000_000
        with self._lock:
            self._ticks_completed += 1
            self._consecutive_failures = 0
            self._last_tick_completed_at_ns = completed_at_ns
            self._last_success_at_ns = completed_at_ns
            self._last_failure_type = None
            self._last_receipt_count = receipts
            self._last_missing_handler_count = missing
            self._last_remaining_due_count = remaining
        now_monotonic_ns = time.monotonic_ns()
        with self._lock:
            idle = not any((receipts, missing, remaining, recovered))
            log_tick = not idle or now_monotonic_ns - self._last_idle_log_monotonic_ns >= 60_000_000_000
            if log_tick:
                self._last_idle_log_monotonic_ns = now_monotonic_ns
        if not log_tick:
            return True
        self._emit(
            event_type="harness.schedule.clock.tick_completed",
            level="DEBUG",
            message="Autonomous durable schedule dispatch pass completed",
            outcome="succeeded",
            details={
                "observed_at_ns": observed_at_ns,
                "duration_ms": duration_ms,
                "receipt_count": receipts,
                "missing_handler_count": missing,
                "remaining_due_count": remaining,
                "recovered_indeterminate_count": recovered,
            },
        )
        return True

    def _next_delay(self) -> float:
        with self._lock:
            failures = self._consecutive_failures
        if failures == 0:
            return self.tick_seconds
        exponent = min(failures - 1, 30)
        return min(
            self.failure_backoff_seconds * (2**exponent),
            self.max_failure_backoff_seconds,
        )

    def _run(
        self,
        generation: int,
        stop_event: threading.Event,
        delay: float,
    ) -> None:
        try:
            if not self._serving.is_set():
                self._await_serving(stop_event)
            while not stop_event.wait(delay):
                if stop_event.is_set():
                    break
                self._tick(generation)
                delay = self._next_delay()
        finally:
            with self._lock:
                if generation == self._generation:
                    self._state = "stopped"
            self._emit(
                event_type="harness.schedule.clock.stopped",
                level="INFO",
                message="Autonomous durable schedule clock stopped",
                outcome="stopped",
                details={"clean": True},
            )

    def stop(
        self,
        *,
        timeout_seconds: float = DEFAULT_SCHEDULE_STOP_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        """Request stop and join for a bounded duration."""

        timeout = _seconds(
            timeout_seconds,
            "timeout_seconds",
            minimum=0.0,
            maximum=30.0,
        )
        with self._lock:
            thread = self._thread
            stop_event = self._stop_event
            if thread is None:
                self._state = "stopped"
                return {
                    "state": "stopped",
                    "clean": True,
                    "thread_alive": False,
                    "generation": self._generation,
                }
            self._state = "stopping"
            if stop_event is not None:
                stop_event.set()
            self._hold_wake.set()
        if thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            alive = thread.is_alive()
            if not alive and self._thread is thread:
                self._thread = None
                self._stop_event = None
                self._state = "stopped"
            elif alive and self._thread is thread and self._state != "stopped":
                self._state = "stopping"
            generation = self._generation
        if alive:
            self._emit(
                event_type="harness.schedule.clock.stop_timeout",
                level="WARNING",
                message="Schedule clock did not stop within its join bound",
                outcome="degraded",
                details={"timeout_seconds": timeout},
            )
        return {
            "state": "stop_timeout" if alive else "stopped",
            "clean": not alive,
            "thread_alive": alive,
            "generation": generation,
        }


@dataclass
class ScheduleDispatchShutdownParticipant:
    """Whole-distro shutdown adapter for the autonomous schedule clock."""

    service: BoundedScheduleDispatchService
    timeout_seconds: float = DEFAULT_SCHEDULE_STOP_TIMEOUT_SECONDS
    # The coordinator orders participant IDs lexicographically.  The clock
    # must stop before any worker or resource finalizer can be asked to stop,
    # otherwise a final tick could dispatch new work during shutdown.
    participant_id: str = "activity-schedule-dispatch-clock"

    def __post_init__(self) -> None:
        if not isinstance(self.service, BoundedScheduleDispatchService):
            raise TypeError("service must be a BoundedScheduleDispatchService")
        self.timeout_seconds = _seconds(
            self.timeout_seconds,
            "timeout_seconds",
            minimum=0.0,
            maximum=30.0,
        )

    def stop(self) -> Mapping[str, Any]:
        result = self.service.stop(timeout_seconds=self.timeout_seconds)
        if not result["clean"]:
            raise DistroShutdownIncomplete(
                "autonomous schedule clock survived bounded shutdown"
            )
        return result


__all__ = [
    "DEFAULT_SCHEDULE_FAILURE_BACKOFF_SECONDS",
    "DEFAULT_SCHEDULE_HOLD_FALLBACK_SECONDS",
    "DEFAULT_SCHEDULE_MAX_FAILURE_BACKOFF_SECONDS",
    "DEFAULT_SCHEDULE_STOP_TIMEOUT_SECONDS",
    "DEFAULT_SCHEDULE_TICK_SECONDS",
    "MAX_SCHEDULE_FAILURE_BACKOFF_SECONDS",
    "MAX_SCHEDULE_RESULT_IDENTIFIERS",
    "MAX_SCHEDULE_TICK_SECONDS",
    "MIN_SCHEDULE_TICK_SECONDS",
    "BoundedScheduleDispatchService",
    "DispatchDueSchedules",
    "ScheduleDispatchServiceSnapshot",
    "ScheduleDispatchShutdownParticipant",
]
