import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.legacy_api import CapabilityInvocation
from agent_rocko.adapters import TtsDryRunAdapter, TtsDryRunError, TtsDryRunResult


class Response:
    def __init__(self, payload, status_code=200):
        self.payload, self.status_code = payload, status_code

    def json(self):
        return self.payload


class FakePostTransport:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def post(self, url, body, **kwargs):
        self.calls.append((url, body))
        if self.error:
            raise self.error
        return self.response


def invocation():
    return CapabilityInvocation(1, "tts", "build", "instance", "tts", "inv-1", {"text": "hello", "voice": "default"})


class TtsDryRunAdapterTests(unittest.TestCase):
    def test_routes_one_deterministic_post_and_retains_identity(self):
        transport = FakePostTransport(Response({"accepted": True, "checks": [{"name": "voice"}]}))
        result = TtsDryRunAdapter("http://tts/", transport).invoke("alpha", invocation())
        self.assertIsInstance(result, TtsDryRunResult)
        self.assertEqual(transport.calls, [("http://tts/api/tts/alpha/dryrun", invocation().as_dict())])
        self.assertEqual((result.service_id, result.instance_id, result.invocation_id), ("tts", "instance", "inv-1"))
        self.assertEqual(result.payload["accepted"], True)
        self.assertEqual(len(transport.calls), 1)

    def test_result_and_nested_collections_are_immutable(self):
        transport = FakePostTransport(Response({"checks": [{"name": "voice"}]}))
        result = TtsDryRunAdapter("http://tts", transport).invoke("alpha", invocation())
        with self.assertRaises(FrozenInstanceError):
            result.model = "other"
        with self.assertRaises(TypeError):
            result.payload["new"] = True
        with self.assertRaises(TypeError):
            result.payload["checks"][0]["name"] = "other"

    def test_invalid_inputs_are_rejected_before_transport(self):
        transport = FakePostTransport(Response({}))
        adapter = TtsDryRunAdapter("http://tts", transport)
        for model, request in (("", invocation()), ("bad/model", invocation()), ("alpha", object())):
            result = adapter.invoke(model, request)
            self.assertEqual(result.code, "invalid_input")
        self.assertEqual(transport.calls, [])

    def test_unsafe_model_segments_are_rejected_without_dispatch(self):
        for unsafe_class, models in (
            ("path separators", ("bad/model", "bad\\model")),
            ("query or fragment delimiters", ("bad?model", "bad#model")),
            ("percent-encoding ambiguity", ("bad%2Fmodel", "bad%model")),
        ):
            with self.subTest(unsafe_class=unsafe_class):
                transport = FakePostTransport(Response({}))
                result = TtsDryRunAdapter("http://tts", transport).invoke(models[0], invocation())
                self.assertIsInstance(result, TtsDryRunError)
                self.assertEqual(result.code, "invalid_input")
                self.assertEqual(transport.calls, [])
                for model in models[1:]:
                    result = TtsDryRunAdapter("http://tts", transport).invoke(model, invocation())
                    self.assertEqual(result.code, "invalid_input")
                self.assertEqual(transport.calls, [])

    def test_transport_http_and_malformed_failures_are_typed(self):
        for transport, code in (
            (FakePostTransport(error=OSError("offline")), "transport_failure"),
            (FakePostTransport(Response({}, 503)), "http_error"),
            (FakePostTransport(Response([])), "malformed_response"),
            (FakePostTransport(Response({"checks": {1: "bad"}})), "malformed_response"),
        ):
            result = TtsDryRunAdapter("http://tts", transport).invoke("alpha", invocation())
            self.assertEqual(result.code, code)

    def test_dry_run_never_uses_synthesis_or_lifecycle_routes(self):
        transport = FakePostTransport(Response({}))
        TtsDryRunAdapter("http://tts", transport).invoke("alpha", invocation())
        self.assertEqual(transport.calls[0][0], "http://tts/api/tts/alpha/dryrun")
        self.assertNotIn("/infer", transport.calls[0][0])
        self.assertNotIn("/jobs", transport.calls[0][0])


if __name__ == "__main__":
    unittest.main()
