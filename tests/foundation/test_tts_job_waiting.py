"""Deterministic checks for bounded synchronous TTS job waiting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from agent_rocko.adapters.tts import TtsJobStatusError, TtsJobStatusResult
from agent_rocko.tts_job_lifecycle import (
    TTS_JOB_WAIT_ERROR,
    TTS_JOB_WAIT_FAILURE,
    TTS_JOB_WAIT_INVALID,
    TTS_JOB_WAIT_SUCCESS,
    TTS_JOB_WAIT_TIMEOUT,
    TtsJobLifecycleHandle,
    wait_for_tts_job,
)
from agent_rocko.tts_route import TTS_ROUTE_MISSING, TTS_ROUTE_SUCCESS


@dataclass
class RouteOutcome:
    status: str = TTS_ROUTE_SUCCESS
    registration: Any = None


def _handle() -> TtsJobLifecycleHandle:
    return TtsJobLifecycleHandle("build", "instance", "capability", "model", "job", {"exact": True})


def _route(**_: Any) -> RouteOutcome:
    return RouteOutcome(registration={"exact": True})


def _result(state: str) -> TtsJobStatusResult:
    return TtsJobStatusResult("job", "/api/jobs/job", {"state": state})


class Clock:
    def __init__(self) -> None:
        self.value = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.value

    def sleep(self, duration: float) -> None:
        self.sleeps.append(duration)
        self.value += duration


def test_wait_returns_terminal_success_with_last_typed_result() -> None:
    clock = Clock()
    calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal calls
        calls += 1
        return _result("completed")

    outcome = wait_for_tts_job(_handle(), timeout=5, polling_interval=1, status=status, route=_route, sleeper=clock.sleep, monotonic=clock.monotonic)
    assert outcome.status == TTS_JOB_WAIT_SUCCESS
    assert outcome.result == _result("completed")
    assert calls == 1
    assert clock.sleeps == []


def test_wait_returns_terminal_failure_without_sleeping() -> None:
    clock = Clock()
    outcome = wait_for_tts_job(_handle(), timeout=5, polling_interval=1, status=lambda **_: _result("failed"), route=_route, sleeper=clock.sleep, monotonic=clock.monotonic)
    assert outcome.status == TTS_JOB_WAIT_FAILURE
    assert outcome.result == _result("failed")
    assert clock.sleeps == []


def test_wait_propagates_status_error_immediately() -> None:
    clock = Clock()
    error = TtsJobStatusError("transport_failure", "no connection", "/api/jobs/job")
    outcome = wait_for_tts_job(_handle(), timeout=5, polling_interval=1, status=lambda **_: error, route=_route, sleeper=clock.sleep, monotonic=clock.monotonic)
    assert outcome.status == TTS_JOB_WAIT_ERROR
    assert outcome.error is error
    assert clock.sleeps == []


def test_wait_propagates_exact_route_failure_before_status_or_sleep() -> None:
    clock = Clock()
    status_calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal status_calls
        status_calls += 1
        return _result("running")

    outcome = wait_for_tts_job(
        _handle(),
        timeout=5,
        polling_interval=1,
        status=status,
        route=lambda **_: RouteOutcome(status=TTS_ROUTE_MISSING),
        sleeper=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert outcome.status == TTS_JOB_WAIT_ERROR
    assert getattr(outcome.error, "code", None) == TTS_ROUTE_MISSING
    assert status_calls == 0
    assert clock.sleeps == []


def test_wait_propagates_pinned_registration_mismatch_before_status_or_sleep() -> None:
    clock = Clock()
    status_calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal status_calls
        status_calls += 1
        return _result("running")

    outcome = wait_for_tts_job(
        _handle(),
        timeout=5,
        polling_interval=1,
        status=status,
        route=lambda **_: RouteOutcome(registration={"exact": False}),
        sleeper=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert outcome.status == TTS_JOB_WAIT_ERROR
    assert getattr(outcome.error, "code", None) == TTS_ROUTE_MISSING
    assert status_calls == 0
    assert clock.sleeps == []


def test_wait_propagates_malformed_status_after_one_observation_without_sleep() -> None:
    clock = Clock()
    status_calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal status_calls
        status_calls += 1
        return TtsJobStatusResult("job", "/api/jobs/job", {})

    outcome = wait_for_tts_job(
        _handle(),
        timeout=5,
        polling_interval=1,
        status=status,
        route=_route,
        sleeper=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert outcome.status == TTS_JOB_WAIT_ERROR
    assert isinstance(outcome.error, ValueError)
    assert str(outcome.error) == "TTS job status result has no usable state"
    assert status_calls == 1
    assert clock.sleeps == []


def test_wait_stops_at_deadline_without_cancellation() -> None:
    clock = Clock()
    calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal calls
        calls += 1
        return _result("running")

    outcome = wait_for_tts_job(_handle(), timeout=2.5, polling_interval=2, status=status, route=_route, sleeper=clock.sleep, monotonic=clock.monotonic)
    assert outcome.status == TTS_JOB_WAIT_TIMEOUT
    assert outcome.result == _result("running")
    assert calls == 2
    assert clock.sleeps == [2, 0.5]


@pytest.mark.parametrize("timeout, interval", [(True, 1), (-1, 1), (1, 0), (1, float("inf"))])
def test_invalid_timing_is_rejected_before_status_or_sleep(timeout: float, interval: float) -> None:
    def forbidden(*_: Any, **__: Any) -> Any:
        raise AssertionError("boundary must not be called")

    outcome = wait_for_tts_job(_handle(), timeout=timeout, polling_interval=interval, status=forbidden, route=forbidden, sleeper=forbidden, monotonic=forbidden)
    assert outcome.status == TTS_JOB_WAIT_INVALID
    assert isinstance(outcome.error, ValueError)


def test_wait_makes_one_status_observation_per_polling_iteration() -> None:
    clock = Clock()
    states = iter(("running", "running", "succeeded"))
    calls = 0

    def status(**_: Any) -> TtsJobStatusResult:
        nonlocal calls
        calls += 1
        return _result(next(states))

    outcome = wait_for_tts_job(_handle(), timeout=10, polling_interval=1, status=status, route=_route, sleeper=clock.sleep, monotonic=clock.monotonic)
    assert outcome.status == TTS_JOB_WAIT_SUCCESS
    assert calls == 3
    assert clock.sleeps == [1, 1]
