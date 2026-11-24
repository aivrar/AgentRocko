"""Focused behavioral coverage for the typed TTS job-status adapter."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import unittest

from agent_rocko import legacy_api as agent_rocko
import agent_rocko.adapters as adapters
from agent_rocko.adapters import (
    TtsJobStatusAdapter,
    TtsJobStatusError,
    TtsJobStatusRequest,
    TtsJobStatusResult,
)


class _Response:
    def __init__(self, payload: object = None, status_code: object = 200, error: Exception | None = None) -> None:
        self.payload = payload
        self.status_code = status_code
        self.error = error

    def json(self) -> object:
        if self.error is not None:
            raise self.error
        return self.payload


class _Transport:
    def __init__(self, response: _Response | None = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: object) -> _Response:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


class TtsJobStatusAdapterTests(unittest.TestCase):
    def test_typed_request_encodes_path_segment_and_freezes_payload(self) -> None:
        job_id = "job /?%"
        payload = {"state": "running", "progress": {"completed": 2}}
        transport = _Transport(_Response(payload))

        result = TtsJobStatusAdapter("http://tts/", transport).get_status(
            TtsJobStatusRequest(job_id)
        )

        self.assertIsInstance(result, TtsJobStatusResult)
        self.assertEqual(transport.calls, ["http://tts/api/jobs/job%20%2F%3F%25"])
        self.assertEqual(result.job_id, job_id)
        self.assertEqual(result.payload["progress"]["completed"], 2)
        with self.assertRaises(TypeError):
            result.payload["state"] = "done"  # type: ignore[index]
        with self.assertRaises(TypeError):
            result.payload["progress"]["completed"] = 3  # type: ignore[index]
        payload["progress"]["completed"] = 9
        self.assertEqual(result.payload["progress"]["completed"], 2)
        with self.assertRaises(FrozenInstanceError):
            result.job_id = "other"  # type: ignore[misc]

    def test_transport_http_and_non_mapping_failures_are_typed(self) -> None:
        request = TtsJobStatusRequest("job-1")
        transport_failure = TtsJobStatusAdapter(
            "http://tts", _Transport(error=OSError("offline"))
        ).get_status(request)
        self.assertIsInstance(transport_failure, TtsJobStatusError)
        self.assertEqual(transport_failure.code, "transport_failure")

        http_failure = TtsJobStatusAdapter(
            "http://tts", _Transport(_Response({}, 503))
        ).get_status(request)
        self.assertEqual((http_failure.code, http_failure.status_code), ("http_error", 503))

        malformed = TtsJobStatusAdapter(
            "http://tts", _Transport(_Response(["not", "an", "object"]))
        ).get_status(request)
        self.assertEqual(malformed.code, "malformed_response")

    def test_json_decoding_failure_is_a_malformed_response(self) -> None:
        result = TtsJobStatusAdapter(
            "http://tts", _Transport(_Response(error=ValueError("invalid JSON")))
        ).get_status(TtsJobStatusRequest("job-1"))

        self.assertIsInstance(result, TtsJobStatusError)
        self.assertEqual(
            (result.code, result.route, result.status_code),
            ("malformed_response", "/api/jobs/job-1", 200),
        )

    def test_status_types_have_unambiguous_package_exports(self) -> None:
        for name in (
            "TtsJobStatusAdapter",
            "TtsJobStatusError",
            "TtsJobStatusRequest",
            "TtsJobStatusResult",
        ):
            self.assertIn(name, adapters.__all__)
            self.assertIs(getattr(adapters, name), getattr(agent_rocko, name))
        self.assertIn("TtsJobStatusOutcome", adapters.__all__)
        self.assertIs(
            adapters.TtsJobStatusOutcome,
            agent_rocko.TtsJobStatusAdapterOutcome,
        )
        self.assertIsNot(
            agent_rocko.TtsJobStatusOutcome,
            agent_rocko.TtsJobStatusAdapterOutcome,
        )
