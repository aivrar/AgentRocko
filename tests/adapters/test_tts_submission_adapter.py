import unittest
from pathlib import Path
import sys
from typing import Any



ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from agent_rocko import legacy_api as agent_rocko_package

from agent_rocko.legacy_api import CapabilityInvocation
from agent_rocko.legacy_api import (
    TTS_JOB_STATUS_INVALID,
    TTS_JOB_STATUS_SUCCESS,
    TTS_JOB_STATUS_TRANSPORT,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
)
from agent_rocko.adapters import (
    TtsSynthesisSubmissionAdapter,
    TtsSynthesisSubmissionError,
    TtsSynthesisSubmissionRequest,
    TtsSynthesisSubmissionResult,
    TtsJobStatusError,
    TtsJobStatusResult,
)
from agent_rocko.tts_route import TtsRouteOutcome
from agent_rocko.tts_job_lifecycle import (
    TtsJobLifecycleHandle,
    advance_tts_job_status,
    start_tts_job,
)


class Response:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class FakePostTransport:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def post(self, url, json, **kwargs):
        self.calls.append((url, json))
        if self.error is not None:
            raise self.error
        return self.response


def invocation():
    return CapabilityInvocation(
        1, "tts", "build", "instance", "tts", "inv-1", {"text": "hello"}
    )


class TtsSynthesisSubmissionAdapterTests(unittest.TestCase):
    def test_submit_posts_pipeline_payload_and_returns_authoritative_accepted_job(self):
        response_payload = {
            "status": "submitted",
            "job_id": "job-42",
            "model": "alpha",
            "total_chunks": 3,
            "stem": "chapter-1",
            "output_format": "wav",
            "poll_url": "/api/jobs/job-42",
            "output_url": "/api/jobs/job-42/output",
        }
        transport = FakePostTransport(Response(response_payload, 202))
        request = TtsSynthesisSubmissionRequest("alpha", invocation())

        outcome = TtsSynthesisSubmissionAdapter("http://tts/", transport).submit(request)

        self.assertIsInstance(outcome, TtsSynthesisSubmissionResult)
        self.assertEqual(
            transport.calls,
            [("http://tts/api/tts/alpha/submit", invocation().payload)],
        )
        self.assertEqual(outcome.model, "alpha")
        self.assertEqual(outcome.job_id, "job-42")
        self.assertEqual(outcome.route, "/api/tts/alpha/submit")
        self.assertEqual(outcome.status, "submitted")
        self.assertEqual(outcome.total_chunks, 3)
        self.assertEqual(outcome.stem, "chapter-1")
        self.assertEqual(outcome.output_format, "wav")
        self.assertEqual(outcome.payload, response_payload)

    def test_only_exact_202_produces_a_submitted_job_result(self):
        request = TtsSynthesisSubmissionRequest("alpha", invocation())
        for status_code in (200, 201, 204, 422):
            with self.subTest(status_code=status_code):
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts",
                    FakePostTransport(Response({"job_id": "job-42"}, status_code)),
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "http_error")
                self.assertEqual(outcome.status_code, status_code)

    def test_malformed_non_202_and_transport_outcomes_remain_typed(self):
        request = TtsSynthesisSubmissionRequest("alpha", invocation())
        for transport, code, status_code in (
            (FakePostTransport(Response([], 202)), "malformed_response", 202),
            (FakePostTransport(Response({}, 422)), "http_error", 422),
            (FakePostTransport(error=OSError("offline")), "transport_failure", None),
        ):
            with self.subTest(code=code):
                outcome = TtsSynthesisSubmissionAdapter("http://tts", transport).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, code)
                self.assertEqual(outcome.status_code, status_code)
                self.assertEqual(outcome.route, "/api/tts/alpha/submit")
                self.assertEqual(len(transport.calls), 1)

    def test_http_202_rejects_non_string_submission_status(self):
        payload = {
            "status": 202,
            "job_id": "job-42",
            "model": "alpha",
            "total_chunks": 1,
            "stem": "chapter-1",
            "output_format": "wav",
            "poll_url": "/api/jobs/job-42",
            "output_url": "/api/jobs/job-42/output",
        }

        outcome = TtsSynthesisSubmissionAdapter(
            "http://tts", FakePostTransport(Response(payload, 202))
        ).submit(TtsSynthesisSubmissionRequest("alpha", invocation()))

        self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
        self.assertEqual(outcome.code, "malformed_response")

    def test_every_authoritative_required_response_field_is_validated(self):
        accepted = {
            "status": "submitted",
            "job_id": "job-42",
            "model": "alpha",
            "total_chunks": 1,
            "stem": "chapter-1",
            "output_format": "wav",
            "poll_url": "/api/jobs/job-42",
            "output_url": "/api/jobs/job-42/output",
        }
        invalid_values = {
            "status": "queued",
            "job_id": "",
            "model": "other",
            "total_chunks": True,
            "stem": "",
            "output_format": "",
            "poll_url": "",
            "output_url": "",
        }
        request = TtsSynthesisSubmissionRequest("alpha", invocation())
        for field, invalid_value in invalid_values.items():
            with self.subTest(field=field):
                payload = dict(accepted)
                payload[field] = invalid_value
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts", FakePostTransport(Response(payload, 202))
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "malformed_response")

        wrong_typed_values = {
            "status": 202,
            "job_id": 42,
            "model": 42,
            "stem": 42,
            "output_format": 42,
            "poll_url": 42,
            "output_url": 42,
        }
        for field, invalid_value in wrong_typed_values.items():
            with self.subTest(wrong_type=field):
                payload = dict(accepted)
                payload[field] = invalid_value
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts", FakePostTransport(Response(payload, 202))
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "malformed_response")

        for invalid_value in (0, -1):
            with self.subTest(total_chunks=invalid_value):
                payload = dict(accepted)
                payload["total_chunks"] = invalid_value
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts", FakePostTransport(Response(payload, 202))
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "malformed_response")

        for invalid_value in ("3", 3.0, None, {"count": 3}):
            with self.subTest(total_chunks=invalid_value):
                payload = dict(accepted)
                payload["total_chunks"] = invalid_value
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts", FakePostTransport(Response(payload, 202))
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "malformed_response")

        for field in accepted:
            with self.subTest(missing=field):
                payload = dict(accepted)
                del payload[field]
                outcome = TtsSynthesisSubmissionAdapter(
                    "http://tts", FakePostTransport(Response(payload, 202))
                ).submit(request)
                self.assertIsInstance(outcome, TtsSynthesisSubmissionError)
                self.assertEqual(outcome.code, "malformed_response")


class TtsLifecycleInteropTest(unittest.TestCase):
    def test_status_advancement_uses_single_route_and_single_status_call_when_pinned(self):
        registration = {"endpoint": "one"}
        handle = TtsJobLifecycleHandle(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            job_id="job-42",
            registration=registration,
        )
        route_calls: list[dict[str, Any]] = []
        status_calls: list[dict[str, Any]] = []

        def route(**kwargs: Any) -> TtsRouteOutcome:
            route_calls.append(kwargs)
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "resolved", registration=registration)

        def status(**kwargs: Any) -> TtsJobStatusResult | TtsJobStatusError:
            status_calls.append(kwargs)
            return TtsJobStatusResult(
                job_id=kwargs["job_id"],
                route="/api/jobs/job-42",
                payload={"state": "running"},
            )

        outcome = advance_tts_job_status(handle, status=status, route=route)

        self.assertEqual(outcome.status, TTS_JOB_STATUS_SUCCESS)
        self.assertEqual(outcome.result.job_id, "job-42")  # type: ignore[union-attr]
        self.assertEqual(len(route_calls), 1)
        self.assertEqual(len(status_calls), 1)
        self.assertEqual(route_calls[0]["registration"], registration)
        self.assertEqual(status_calls[0]["job_id"], "job-42")

    def test_sibling_registration_is_blocked_without_status_request(self):
        registration = {"endpoint": "primary"}
        handle = TtsJobLifecycleHandle(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            job_id="job-42",
            registration=registration,
        )
        route_calls: list[dict[str, Any]] = []
        status_calls: list[dict[str, Any]] = []

        def route(**kwargs: Any) -> TtsRouteOutcome:
            route_calls.append(kwargs)
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "changed", registration={"endpoint": "replacement"})

        def status(**kwargs: Any) -> TtsJobStatusError:
            status_calls.append(kwargs)
            return TtsJobStatusError("unexpected", "should not run", "/api/jobs/job-42", 200)

        outcome = advance_tts_job_status(handle, status=status, route=route)

        self.assertEqual(outcome.status, TTS_ROUTE_MISSING)
        self.assertEqual(status_calls, [])
        self.assertEqual(len(route_calls), 1)

    def test_typed_status_failure_is_preserved_once(self):
        registration = {"endpoint": "one"}
        handle = TtsJobLifecycleHandle(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            job_id="job-42",
            registration=registration,
        )
        typed_error = TtsJobStatusError("transport_failure", "status transport failed", "/api/jobs/job-42", 503)

        def route(**kwargs: Any) -> TtsRouteOutcome:
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "resolved", registration=registration)

        def status(**kwargs: Any) -> TtsJobStatusError:
            return typed_error

        outcome = advance_tts_job_status(handle, status=status, route=route)

        self.assertEqual(outcome.status, TTS_JOB_STATUS_TRANSPORT)
        self.assertIs(outcome.error, typed_error)

    def test_invalid_production_gateway_is_typed_without_route_or_status_call(self):
        registration = {"endpoint": "one"}
        handle = TtsJobLifecycleHandle(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            job_id="job-42",
            registration=registration,
        )
        route_calls: list[dict[str, Any]] = []
        status_calls: list[dict[str, Any]] = []

        def route(**kwargs: Any) -> TtsRouteOutcome:
            route_calls.append(kwargs)
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "resolved", registration=registration)

        def status(**kwargs: Any) -> TtsJobStatusResult:
            status_calls.append(kwargs)
            return TtsJobStatusResult("job-42", "/api/jobs/job-42", {"state": "running"})

        outcome = advance_tts_job_status(
            handle,
            status=status,
            route=route,
            gateway=object(),  # type: ignore[arg-type]
        )

        self.assertEqual(outcome.status, TTS_JOB_STATUS_INVALID)
        self.assertEqual(route_calls, [])
        self.assertEqual(status_calls, [])

    def test_start_invokes_submission_once_after_route_resolution(self):
        route_calls: list[dict[str, Any]] = []
        submission_calls: list[dict[str, Any]] = []
        submitted = TtsSynthesisSubmissionResult(
            model="voice",
            job_id="job-42",
            route="/api/tts/voice/submit",
            status="submitted",
            total_chunks=1,
            stem="chapter-1",
            output_format="wav",
            poll_url="/api/jobs/job-42",
            output_url="/api/jobs/job-42/output",
            payload={"status": "submitted", "job_id": "job-42", "model": "voice", "total_chunks": 1, "stem": "chapter-1", "output_format": "wav", "poll_url": "/api/jobs/job-42", "output_url": "/api/jobs/job-42/output"},
        )

        def route(**kwargs: Any) -> TtsRouteOutcome:
            route_calls.append(kwargs)
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "resolved", registration={"endpoint": "one"})

        def submission(**kwargs: Any) -> TtsSynthesisSubmissionResult:
            submission_calls.append(kwargs)
            return submitted

        start_outcome = start_tts_job(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            route=route,
            submission=submission,
        )

        self.assertEqual(start_outcome.status, "tts_job_start_success")
        self.assertEqual(len(route_calls), 1)
        self.assertEqual(len(submission_calls), 1)

    def test_successful_start_route_without_registration_is_typed_and_does_not_submit(self):
        submission_calls: list[dict[str, Any]] = []

        def route(**kwargs: Any) -> TtsRouteOutcome:
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "malformed", registration=None)

        def submission(**kwargs: Any) -> TtsSynthesisSubmissionResult:
            submission_calls.append(kwargs)
            raise AssertionError("unbound submission must not run")

        outcome = start_tts_job(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            route=route,
            submission=submission,
        )

        self.assertEqual(outcome.status, "tts_route_invalid")
        self.assertIsNone(outcome.handle)
        self.assertEqual(submission_calls, [])

    def test_successful_status_route_without_registration_is_typed_and_does_not_read(self):
        handle = TtsJobLifecycleHandle(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            job_id="job-42",
            registration={"endpoint": "one"},
        )
        status_calls: list[dict[str, Any]] = []

        def route(**kwargs: Any) -> TtsRouteOutcome:
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "malformed", registration=None)

        def status(**kwargs: Any) -> TtsJobStatusResult:
            status_calls.append(kwargs)
            raise AssertionError("unbound status read must not run")

        outcome = advance_tts_job_status(handle, status=status, route=route)

        self.assertEqual(outcome.status, "tts_route_invalid")
        self.assertIsNone(outcome.result)
        self.assertEqual(status_calls, [])


class PackageExportInteropTest(unittest.TestCase):
    def test_public_top_level_exports_job_status_ingress_boundary(self):
        self.assertIn("get_tts_job_status_through_ingress", agent_rocko_package.__all__)

    def test_start_pins_immutable_registration_snapshot(self):
        route_calls: list[dict[str, Any]] = []
        submission_calls: list[dict[str, Any]] = []
        source_registration = {"endpoint": "primary", "nested": {"scope": "tts"}}
        submitted = TtsSynthesisSubmissionResult(
            model="voice",
            job_id="job-42",
            route="/api/tts/voice/submit",
            status="submitted",
            total_chunks=1,
            stem="chapter-1",
            output_format="wav",
            poll_url="/api/jobs/job-42",
            output_url="/api/jobs/job-42/output",
            payload={"status": "submitted", "job_id": "job-42", "model": "voice", "total_chunks": 1, "stem": "chapter-1", "output_format": "wav", "poll_url": "/api/jobs/job-42", "output_url": "/api/jobs/job-42/output"},
        )

        def route(**kwargs: Any) -> TtsRouteOutcome:
            route_calls.append(kwargs)
            return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "resolved", registration=source_registration)

        def submission(**kwargs: Any) -> TtsSynthesisSubmissionResult:
            submission_calls.append(kwargs)
            return submitted

        start_outcome = start_tts_job(
            build_id="build-1",
            instance_id="instance-1",
            capability_id="cap-1",
            model="voice",
            route=route,
            submission=submission,
        )

        source_registration["nested"]["scope"] = "rotated"

        self.assertEqual(start_outcome.status, "tts_job_start_success")
        self.assertEqual(start_outcome.handle.registration["nested"]["scope"], "tts")
        self.assertEqual(submission_calls[0]["registration"], source_registration)
        self.assertNotEqual(start_outcome.handle.registration["nested"]["scope"], source_registration["nested"]["scope"])
        self.assertEqual(len(route_calls), 1)
        self.assertEqual(len(submission_calls), 1)


if __name__ == "__main__":
    unittest.main()
