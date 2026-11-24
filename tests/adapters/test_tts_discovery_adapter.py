import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.adapters import TtsDiscoveryAdapter, TtsDiscoveryError, TtsDiscoveryRequest


class Response:
    def __init__(self, payload, status_code=200):
        self.payload, self.status_code = payload, status_code

    def json(self):
        return self.payload


class FakeTransport:
    def __init__(self, responses=None, error=None):
        self.responses, self.calls, self.error = responses or {}, [], error

    def get(self, url, **kwargs):
        self.calls.append(url)
        if self.error:
            raise self.error
        return self.responses[url]


def responses():
    return {
        "http://tts/health": Response({"status": "ok", "loaded_models": [], "worker_count": 1}),
        "http://tts/api/live": Response({"ok": True, "status": "live", "app": "tts"}),
        "http://tts/api/ready?timeout=0": Response({"ready": True, "status": "ready"}),
        "http://tts/api/models": Response({"models": [{"name": "zeta"}, {"name": "alpha"}, {"name": "alpha"}]}),
        "http://tts/api/models/status": Response({"models": [{"name": "zeta", "available": False}, {"name": "alpha"}]}),
        "http://tts/api/capabilities": Response({"capabilities": [{"id": "tts", "available": True}, {"name": "voice-clone"}]}),
    }


class TtsDiscoveryAdapterTests(unittest.TestCase):
    def test_get_routes_normalize_and_sort(self):
        transport = FakeTransport(responses())
        result = TtsDiscoveryAdapter("http://tts/", transport).discover()
        self.assertEqual(result.engines, ("alpha", "zeta"))
        self.assertEqual(
            tuple((model.name, model.available) for model in result.model_status),
            (("alpha", True), ("zeta", False)),
        )
        self.assertEqual(tuple(c.name for c in result.capabilities), ("tts", "voice-clone"))
        self.assertEqual(transport.calls, list(responses()))
        self.assertTrue(all("/infer" not in call for call in transport.calls))

    def test_non_boolean_availability_and_readiness_are_malformed(self):
        data = responses()
        data["http://tts/api/models/status"] = Response(
            {"models": [{"name": "alpha", "available": "yes"}]}
        )
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
        self.assertIsInstance(result, TtsDiscoveryError)
        self.assertEqual(result.code, "malformed_response")

    def test_unexpected_wrapper_is_malformed_but_expected_empty_collections_are_valid(self):
        data = responses()
        data["http://tts/api/models"] = Response({"items": []})
        transport = FakeTransport(data)
        result = TtsDiscoveryAdapter("http://tts", transport).discover()
        self.assertEqual(
            (result.code, result.route),
            ("malformed_response", "/api/models"),
        )
        self.assertEqual(transport.calls, list(data))
        self.assertTrue(all("/infer" not in call for call in transport.calls))

        data = responses()
        data["http://tts/api/models"] = Response({"models": []})
        data["http://tts/api/models/status"] = Response({"status": []})
        data["http://tts/api/capabilities"] = Response({"capabilities": []})
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
        self.assertEqual(result.engines, ())
        self.assertEqual(result.model_status, ())
        self.assertEqual(result.capabilities, ())

        data = responses()
        data["http://tts/api/models/status"] = Response(
            {"models": [{"name": "alpha", "ready": 1}]}
        )
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
        self.assertIsInstance(result, TtsDiscoveryError)
        self.assertEqual(result.code, "malformed_response")

    def test_request_query_is_encoded(self):
        data = responses()
        data["http://tts/api/ready?timeout=5&model=voice+one"] = data.pop("http://tts/api/ready?timeout=0")
        transport = FakeTransport(data)
        TtsDiscoveryAdapter("http://tts", transport).discover(TtsDiscoveryRequest("voice one", 5))
        self.assertEqual(transport.calls[2], "http://tts/api/ready?timeout=5&model=voice+one")

    def test_falsy_non_request_values_are_rejected_without_transport_calls(self):
        for request in (False, 0, "", {}):
            with self.subTest(request=request):
                transport = FakeTransport(responses())
                result = TtsDiscoveryAdapter("http://tts", transport).discover(request)
                self.assertEqual((result.code, result.route), ("invalid_request", ""))
                self.assertEqual(transport.calls, [])

    def test_scalar_health_live_and_ready_payloads_identify_the_failing_route(self):
        for url, payload, route in (
            ("http://tts/health", "ok", "/health"),
            ("http://tts/api/live", 1, "/api/live"),
            ("http://tts/api/ready?timeout=0", False, "/api/ready"),
        ):
            with self.subTest(route=route):
                data = responses()
                data[url] = Response(payload)
                result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
                self.assertEqual((result.code, result.route), ("malformed_response", route))

    def test_malformed_http_and_transport_are_typed(self):
        data = responses()
        data["http://tts/api/models"] = Response({"models": "not-a-list"})
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
        self.assertIsInstance(result, TtsDiscoveryError)
        self.assertEqual(result.code, "malformed_response")
        data = responses()
        data["http://tts/api/models"] = Response({}, 503)
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(data)).discover()
        self.assertEqual((result.code, result.status_code), ("http_error", 503))
        result = TtsDiscoveryAdapter("http://tts", FakeTransport(error=OSError("offline"))).discover()
        self.assertEqual(result.code, "transport_failure")

    def test_values_are_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            TtsDiscoveryRequest().model = "x"

    def test_transport_surface_is_get_only(self):
        transport = FakeTransport(responses())
        TtsDiscoveryAdapter("http://tts", transport).discover()
        self.assertTrue(all(call.startswith("http://tts/") for call in transport.calls))
        self.assertFalse(any(hasattr(transport, method) for method in ("post", "put", "delete", "patch")))


if __name__ == "__main__":
    unittest.main()
