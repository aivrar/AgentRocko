import unittest
from collections.abc import Mapping
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko import legacy_api as agent_rocko
import agent_rocko.adapters as adapters
from agent_rocko.adapters import (
    BinaryGetTransport,
    BinaryHttpResponse,
    TtsArtifactBytesAdapter,
    TtsArtifactBytesError,
    TtsArtifactBytesRequest,
    TtsArtifactBytesResult,
    TtsArtifactMetadataAdapter,
    TtsArtifactMetadataError,
    TtsArtifactMetadataRequest,
    TtsArtifactMetadataResult,
)


class Response:
    def __init__(self, payload=None, status_code=200, json_error=None):
        self.payload, self.status_code, self.json_error = payload, status_code, json_error

    def json(self):
        if self.json_error:
            raise self.json_error
        return self.payload


class FakeTransport:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        self.request_options = kwargs
        if self.error:
            raise self.error
        return self.response


class BytesResponse:
    def __init__(self, content, headers=None, status_code=200):
        self.content = content
        self.headers = {} if headers is None else headers
        self.status_code = status_code


class RaisingHeaders(Mapping[str, str]):
    """Mapping-shaped headers whose ``items`` method simulates a broken transport."""

    def __init__(self):
        self.items_called = False

    def __getitem__(self, key):
        raise KeyError(key)

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def items(self):
        self.items_called = True
        raise RuntimeError("header iteration exploded")


class TtsArtifactBytesAdapterTests(unittest.TestCase):
    def test_returns_exact_bytes_and_content_metadata(self):
        payload = b"\x00RIFF\xff\x10"
        transport = FakeTransport(
            BytesResponse(payload, {"Content-Type": "audio/wav; charset=binary", "Content-Length": "7"})
        )

        result = TtsArtifactBytesAdapter("http://tts/", transport).get_bytes(
            TtsArtifactBytesRequest("job /?%", 7)
        )

        self.assertIsInstance(result, TtsArtifactBytesResult)
        self.assertEqual(transport.calls, ["http://tts/api/jobs/job%20%2F%3F%25/output"])
        self.assertEqual(
            transport.request_options,
            {"max_bytes": 7, "timeout": 30.0},
        )
        self.assertIs(result.content, payload)
        self.assertEqual((result.metadata.media_type, result.metadata.content_length), ("audio/wav", 7))

    def test_boundary_and_over_limit_responses(self):
        accepted = TtsArtifactBytesAdapter("http://tts", FakeTransport(
            BytesResponse(b"1234", {"content-type": "audio/wav", "content-length": "4"})
        )).get_bytes(TtsArtifactBytesRequest("job", 4))
        self.assertIsInstance(accepted, TtsArtifactBytesResult)
        for response in (
            BytesResponse(b"ignored", {"content-type": "audio/wav", "content-length": "5"}),
            BytesResponse(b"12345", {"content-type": "audio/wav"}),
        ):
            result = TtsArtifactBytesAdapter("http://tts", FakeTransport(response)).get_bytes(
                TtsArtifactBytesRequest("job", 4)
            )
            self.assertIsInstance(result, TtsArtifactBytesError)
            self.assertEqual(result.code, "oversized_response")

    def test_invalid_input_does_not_call_transport(self):
        for request in (
            object(),
            TtsArtifactBytesRequest("", 1),
            TtsArtifactBytesRequest("job", 0),
            TtsArtifactBytesRequest("job", True),
            TtsArtifactBytesRequest("job", 5),
        ):
            transport = FakeTransport(BytesResponse(b"", {"content-type": "audio/wav"}))
            result = TtsArtifactBytesAdapter("http://tts", transport, max_bytes=4).get_bytes(request)
            self.assertEqual(result.code, "invalid_input")
            self.assertEqual(transport.calls, [])

    def test_transport_http_and_malformed_responses_are_typed(self):
        request = TtsArtifactBytesRequest("job", 10)
        result = TtsArtifactBytesAdapter("http://tts", FakeTransport(error=OSError())).get_bytes(request)
        self.assertEqual(result.code, "transport_failure")
        for response, code in (
            (BytesResponse(b"", {"content-type": "audio/wav"}, 500), "http_error"),
            (BytesResponse(b"", {"content-type": "audio/wav"}, True), "malformed_response"),
            (BytesResponse(b"", {}), "malformed_response"),
            (BytesResponse(b"", {"content-type": "audio/wav", "content-length": "bad"}), "malformed_response"),
            (BytesResponse(b"12", {"content-type": "audio/wav", "content-length": "3"}), "malformed_response"),
            (BytesResponse("not-bytes", {"content-type": "audio/wav"}), "malformed_response"),
        ):
            result = TtsArtifactBytesAdapter("http://tts", FakeTransport(response)).get_bytes(request)
            self.assertEqual(result.code, code)

    def test_header_iteration_exception_is_typed_malformed_response(self):
        request = TtsArtifactBytesRequest("job", 10)
        headers = RaisingHeaders()
        self.assertIsInstance(headers, Mapping)
        response = BytesResponse(b"", headers)
        result = TtsArtifactBytesAdapter("http://tts", FakeTransport(response)).get_bytes(request)
        self.assertTrue(headers.items_called)
        self.assertIsInstance(result, TtsArtifactBytesError)
        self.assertEqual(result.code, "malformed_response")
        self.assertEqual(result.route, "/api/jobs/job/output")

    def test_binary_get_protocols_are_publicly_exported(self):
        for name, value in (
            ("BinaryHttpResponse", BinaryHttpResponse),
            ("BinaryGetTransport", BinaryGetTransport),
        ):
            self.assertIn(name, adapters.__all__)
            self.assertIs(getattr(adapters, name), value)
            self.assertIs(getattr(agent_rocko, name), value)
        self.assertEqual(
            set(BinaryHttpResponse.__annotations__),
            {"status_code", "headers", "content"},
        )
        self.assertIn("get", BinaryGetTransport.__dict__)


class TtsArtifactMetadataAdapterTests(unittest.TestCase):
    def test_exact_encoded_metadata_url_and_immutable_metadata(self):
        artifact_id = "job /?%"
        payload = {
            "job_id": artifact_id,
            "filename": "speech.wav",
            "path": "/outputs/speech.wav",
            "format": "wav",
            "size_bytes": 400,
            "duration_sec": 1.2,
            "artifact": {
                "path": "/outputs/speech.wav",
                "ref": f"tts://jobs/{artifact_id}/output",
                "media_type": "audio",
                "mime": "audio/wav",
                "duration": 1.2,
                "dimensions": None,
                "metadata": {
                    "job_id": artifact_id,
                    "filename": "speech.wav",
                    "format": "wav",
                    "size_bytes": 400,
                    "sample_rate": 24000,
                    "channels": 1,
                    "frames": 28800,
                },
            },
        }
        transport = FakeTransport(Response(payload))

        result = TtsArtifactMetadataAdapter("http://tts/", transport).get_metadata(
            TtsArtifactMetadataRequest(artifact_id)
        )

        self.assertIsInstance(result, TtsArtifactMetadataResult)
        self.assertEqual(
            transport.calls, ["http://tts/api/jobs/job%20%2F%3F%25/output/info"]
        )
        self.assertEqual(result.artifact_id, artifact_id)
        self.assertEqual(result.artifact_ref, f"tts://jobs/{artifact_id}/output")
        self.assertEqual(result.metadata["duration_sec"], 1.2)
        self.assertEqual(result.metadata["artifact"]["mime"], "audio/wav")
        with self.assertRaises(TypeError):
            result.metadata["duration_sec"] = 0
        with self.assertRaises(TypeError):
            result.metadata["artifact"]["metadata"]["format"] = "mp3"
        payload["artifact"]["metadata"]["format"] = "changed"
        self.assertEqual(result.metadata["artifact"]["metadata"]["format"], "wav")

    def test_invalid_identifier_does_not_call_transport(self):
        for artifact_id in ("", 3, False, None):
            transport = FakeTransport(Response({}))
            result = TtsArtifactMetadataAdapter("http://tts", transport).get_metadata(
                TtsArtifactMetadataRequest(artifact_id)
            )
            self.assertEqual(result.code, "invalid_input")
            self.assertEqual(transport.calls, [])

    def test_transport_and_http_errors_are_typed(self):
        request = TtsArtifactMetadataRequest("job-1")
        result = TtsArtifactMetadataAdapter(
            "http://tts", FakeTransport(error=OSError("offline"))
        ).get_metadata(request)
        self.assertEqual((result.code, result.route), ("transport_failure", "/api/jobs/job-1/output/info"))
        for status, code, status_code in (
            (True, "invalid_http_status", None),
            ("200", "invalid_http_status", None),
            (503, "http_error", 503),
        ):
            result = TtsArtifactMetadataAdapter(
                "http://tts", FakeTransport(Response({}, status))
            ).get_metadata(request)
            self.assertEqual((result.code, result.status_code), (code, status_code))

    def test_invalid_json_and_malformed_response_are_typed(self):
        request = TtsArtifactMetadataRequest("job-1")
        result = TtsArtifactMetadataAdapter(
            "http://tts", FakeTransport(Response(json_error=ValueError("bad json")))
        ).get_metadata(request)
        self.assertEqual(result.code, "invalid_json")
        valid = {
            "job_id": "job-1",
            "filename": "speech.wav",
            "path": "/outputs/speech.wav",
            "format": "wav",
            "size_bytes": 400,
            "artifact": {
                "path": "/outputs/speech.wav",
                "ref": "tts://jobs/job-1/output",
                "media_type": "audio",
                "mime": "audio/wav",
                "metadata": {"job_id": "job-1"},
            },
        }
        for payload in (
            [],
            {"artifact": {"ref": "tts://jobs/other/output"}},
            {**valid, "job_id": "other"},
            {**valid, "size_bytes": -1},
            {**valid, "artifact": {**valid["artifact"], "path": "/other"}},
            {**valid, "bad": object()},
        ):
            result = TtsArtifactMetadataAdapter("http://tts", FakeTransport(Response(payload))).get_metadata(request)
            self.assertEqual(result.code, "malformed_response")

    def test_outcome_types_are_frozen_and_package_exports_them(self):
        error = TtsArtifactMetadataError("x", "y", "/route")
        with self.assertRaises(FrozenInstanceError):
            error.code = "z"
        with self.assertRaises(FrozenInstanceError):
            TtsArtifactMetadataResult("id", "ref", {}).artifact_id = "other"


if __name__ == "__main__":
    unittest.main()
