"""Focused tests for the immutable exact-instance TTS job lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Mapping, Optional

import pytest

from agent_rocko.tts_job_lifecycle import (
    TTS_JOB_START_SUCCESS,
    TTS_JOB_START_TRANSPORT,
    TTS_JOB_STATUS_SUCCESS,
    TTS_JOB_STATUS_TRANSPORT,
    TtsJobLifecycleHandle,
    advance_tts_job_status,
    start_tts_job,
)
from agent_rocko.shared_ingress_tts import TtsIngressRoutingError
from agent_rocko.adapters.tts import (
    TtsJobStatusError,
    TtsJobStatusResult,
    TtsSynthesisSubmissionResult,
)
from agent_rocko.tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
)


# ---------------------------------------------------------------------------
# Fakes for the existing boundaries
# ---------------------------------------------------------------------------


@dataclass
class FakeRouteOutcome:
    status: str
    registration: Optional[Mapping[str, Any]] = None
    message: str = ""


@dataclass
class FakeSubmissionOutcome:
    status: str
    job_id: Optional[str] = None
    error: Optional[TtsIngressRoutingError] = None


@dataclass
class FakeStatusOutcome:
    status: str
    error: Optional[TtsIngressRoutingError] = None


class FakeBoundary:
    """Records calls and returns scripted outcomes."""

    def __init__(self) -> None:
        self.calls: List[Mapping[str, Any]] = []
        self.route_outcomes: List[FakeRouteOutcome] = []
        self.submission_outcome: Optional[FakeSubmissionOutcome] = None
        self.status_outcome: Optional[FakeStatusOutcome] = None

    def route(self, **kwargs: Any) -> FakeRouteOutcome:
        self.calls.append({"kind": "route", **kwargs})
        if self.route_outcomes:
            return self.route_outcomes.pop(0)
        return FakeRouteOutcome(status=TTS_ROUTE_SUCCESS, registration={"exact": True})

    def submission(self, **kwargs: Any) -> FakeSubmissionOutcome:
        self.calls.append({"kind": "submission", **kwargs})
        if self.submission_outcome is None:
            return FakeSubmissionOutcome(status="success", job_id="job-123")
        return self.submission_outcome

    def status(self, **kwargs: Any) -> FakeStatusOutcome:
        self.calls.append({"kind": "status", **kwargs})
        if self.status_outcome is None:
            return FakeStatusOutcome(status="success")
        return self.status_outcome


def _route_error(status: str) -> TtsIngressRoutingError:
    return TtsIngressRoutingError(status, f"routed {status}")


# ---------------------------------------------------------------------------
# Handle immutability
# ---------------------------------------------------------------------------


def test_handle_is_immutable_and_freezes_registration_snapshot() -> None:
    registration = {"exact": True, "nested": {"authority": "original"}}
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration=registration,
    )
    assert handle.build_id == "build-1"
    assert handle.instance_id == "inst-1"
    assert handle.capability_id == "cap-1"
    assert handle.model == "model-x"
    assert handle.job_id == "job-123"
    registration["nested"]["authority"] = "mutated"
    assert handle.registration["nested"]["authority"] == "original"
    with pytest.raises(Exception):
        handle.job_id = "other"  # type: ignore[misc]
    with pytest.raises(TypeError):
        handle.registration["exact"] = False  # type: ignore[index]


# ---------------------------------------------------------------------------
# Successful start
# ---------------------------------------------------------------------------


def test_production_submitted_result_starts_handle_with_exact_submission_payload() -> None:
    """The production adapter marks accepted jobs as ``submitted``, not ``success``."""
    boundary = FakeBoundary()
    registration = {"exact": True, "endpoint": "tts-primary"}
    boundary.route_outcomes = [
        FakeRouteOutcome(status=TTS_ROUTE_SUCCESS, registration=registration)
    ]
    submitted = TtsSynthesisSubmissionResult(
        model="model-x",
        job_id="job-submitted",
        route="/api/tts/model-x/submit",
        status="submitted",
        total_chunks=2,
        stem="speech",
        output_format="wav",
        poll_url="/api/jobs/job-submitted",
        output_url="/api/outputs/job-submitted",
        payload={"job_id": "job-submitted"},
    )
    boundary.submission_outcome = submitted  # type: ignore[assignment]

    outcome = start_tts_job(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        submission=boundary.submission,
        route=boundary.route,
    )

    assert outcome.status == TTS_JOB_START_SUCCESS
    assert outcome.handle is not None
    assert outcome.handle.job_id == submitted.job_id
    submission_calls = [call for call in boundary.calls if call["kind"] == "submission"]
    assert len([call for call in boundary.calls if call["kind"] == "route"]) == 1
    assert len(submission_calls) == 1
    assert submission_calls[0]["registration"] is registration
    assert len([call for call in boundary.calls if call["kind"] == "status"]) == 0


def test_successful_start_invokes_submission_exactly_once_and_returns_handle() -> None:
    boundary = FakeBoundary()
    outcome = start_tts_job(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        submission=boundary.submission,
        route=boundary.route,
    )
    assert outcome.status == TTS_JOB_START_SUCCESS
    assert outcome.handle is not None
    assert outcome.handle.job_id == "job-123"
    assert outcome.handle.registration == {"exact": True}

    submission_calls = [c for c in boundary.calls if c["kind"] == "submission"]
    assert len(submission_calls) == 1
    assert submission_calls[0]["build_id"] == "build-1"
    assert submission_calls[0]["instance_id"] == "inst-1"
    assert submission_calls[0]["capability_id"] == "cap-1"
    assert submission_calls[0]["model"] == "model-x"
    assert submission_calls[0]["registration"] == {"exact": True}


# ---------------------------------------------------------------------------
# Status advancement
# ---------------------------------------------------------------------------


def test_production_status_result_is_returned_with_exact_status_payload() -> None:
    boundary = FakeBoundary()
    registration = {"exact": True, "endpoint": "tts-primary"}
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration=registration,
    )
    resolved_registration = {"exact": True, "endpoint": "tts-primary"}
    boundary.route_outcomes = [
        FakeRouteOutcome(status=TTS_ROUTE_SUCCESS, registration=resolved_registration)
    ]
    typed_result = TtsJobStatusResult(
        job_id="job-123",
        route="/api/jobs/job-123",
        payload={"state": "running"},
    )
    boundary.status_outcome = typed_result  # type: ignore[assignment]

    outcome = advance_tts_job_status(handle, status=boundary.status, route=boundary.route)

    assert outcome.status == TTS_JOB_STATUS_SUCCESS
    assert outcome.result is typed_result
    status_calls = [call for call in boundary.calls if call["kind"] == "status"]
    assert len([call for call in boundary.calls if call["kind"] == "route"]) == 1
    assert len(status_calls) == 1
    assert status_calls[0]["job_id"] == typed_result.job_id
    assert status_calls[0]["registration"] is resolved_registration
    assert len([call for call in boundary.calls if call["kind"] == "submission"]) == 0


def test_status_advancement_re_resolves_and_passes_raw_job_id_once() -> None:
    boundary = FakeBoundary()
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration={"exact": True},
    )
    outcome = advance_tts_job_status(handle, status=boundary.status, route=boundary.route)
    assert outcome.status == TTS_JOB_STATUS_SUCCESS

    route_calls = [c for c in boundary.calls if c["kind"] == "route"]
    assert len(route_calls) == 1
    assert route_calls[0]["registration"] == {"exact": True}

    status_calls = [c for c in boundary.calls if c["kind"] == "status"]
    assert len(status_calls) == 1
    assert status_calls[0]["job_id"] == "job-123"
    assert status_calls[0]["build_id"] == "build-1"
    assert status_calls[0]["instance_id"] == "inst-1"
    assert status_calls[0]["capability_id"] == "cap-1"


def test_mismatched_re_resolved_authority_makes_no_status_request() -> None:
    boundary = FakeBoundary()
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration={"exact": True},
    )
    boundary.route_outcomes = [
        FakeRouteOutcome(status=TTS_ROUTE_SUCCESS, registration={"exact": False})
    ]

    outcome = advance_tts_job_status(handle, status=boundary.status, route=boundary.route)

    assert outcome.status == TTS_ROUTE_MISSING
    assert outcome.error is not None
    assert len([c for c in boundary.calls if c["kind"] == "status"]) == 0


# ---------------------------------------------------------------------------
# Sibling instance isolation
# ---------------------------------------------------------------------------


def test_sibling_instance_receives_neither_submission_nor_status() -> None:
    boundary = FakeBoundary()
    sibling_handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-OTHER",
        capability_id="cap-1",
        model="model-x",
        job_id="job-999",
        registration={"exact": False},
    )
    # A sibling route resolution fails as missing exact authority.
    boundary.route_outcomes = [FakeRouteOutcome(status=TTS_ROUTE_MISSING, message="no exact")]
    outcome = advance_tts_job_status(sibling_handle, status=boundary.status, route=boundary.route)
    assert outcome.status == TTS_ROUTE_MISSING
    assert len([c for c in boundary.calls if c["kind"] == "status"]) == 0
    assert len([c for c in boundary.calls if c["kind"] == "submission"]) == 0


# ---------------------------------------------------------------------------
# Routing authority failures yield typed errors and zero status requests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "route_status",
    [
        TTS_ROUTE_MISSING,
        TTS_ROUTE_AMBIGUOUS,
        TTS_ROUTE_EXPIRED,
        TTS_ROUTE_INVALID,
    ],
)
def test_routing_failures_yield_typed_error_and_zero_status_requests(
    route_status: str,
) -> None:
    boundary = FakeBoundary()
    boundary.route_outcomes = [FakeRouteOutcome(status=route_status, message="nope")]

    start_outcome = start_tts_job(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        submission=boundary.submission,
        route=boundary.route,
    )
    assert start_outcome.status == route_status
    assert start_outcome.handle is None
    assert start_outcome.error is not None
    assert start_outcome.error.code == route_status
    assert len([c for c in boundary.calls if c["kind"] == "submission"]) == 0

    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration={"exact": True},
    )
    boundary.route_outcomes = [FakeRouteOutcome(status=route_status, message="nope")]
    status_outcome = advance_tts_job_status(handle, status=boundary.status, route=boundary.route)
    assert status_outcome.status == route_status
    assert status_outcome.error is not None
    assert status_outcome.error.code == route_status
    assert len([c for c in boundary.calls if c["kind"] == "status"]) == 0


# ---------------------------------------------------------------------------
# Submission transport uncertainty
# ---------------------------------------------------------------------------


def test_submission_transport_uncertainty_returns_no_handle_and_no_retry() -> None:
    boundary = FakeBoundary()
    boundary.submission_outcome = FakeSubmissionOutcome(
        status="transport", error=_route_error("transport")
    )
    outcome = start_tts_job(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        submission=boundary.submission,
        route=boundary.route,
    )
    assert outcome.status == TTS_JOB_START_TRANSPORT
    assert outcome.handle is None
    submission_calls = [c for c in boundary.calls if c["kind"] == "submission"]
    assert len(submission_calls) == 1
    assert len([c for c in boundary.calls if c["kind"] == "status"]) == 0


@pytest.mark.parametrize(
    "typed_error",
    [
        TtsJobStatusError(
            code="transport_failure",
            message="status transport failed",
            route="/api/jobs/job-123",
        ),
        TtsIngressRoutingError("missing", "ingress routing failed"),
    ],
)
def test_typed_status_errors_are_preserved_and_stop_after_one_request(
    typed_error: object,
) -> None:
    boundary = FakeBoundary()
    registration = {"exact": True}
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap-1",
        model="model-x",
        job_id="job-123",
        registration=registration,
    )
    boundary.route_outcomes = [
        FakeRouteOutcome(status=TTS_ROUTE_SUCCESS, registration={"exact": True})
    ]
    boundary.status_outcome = typed_error  # type: ignore[assignment]

    outcome = advance_tts_job_status(handle, status=boundary.status, route=boundary.route)

    assert outcome.status == TTS_JOB_STATUS_TRANSPORT
    assert outcome.error is typed_error
    assert len([call for call in boundary.calls if call["kind"] == "route"]) == 1
    assert len([call for call in boundary.calls if call["kind"] == "status"]) == 1
    assert len([call for call in boundary.calls if call["kind"] == "submission"]) == 0
