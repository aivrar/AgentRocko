import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.legacy_api import TtsSchemaAdapter, TtsSchemaError, TtsSchemaResult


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
        if self.error:
            raise self.error
        return self.response


class TtsSchemaAdapterTests(unittest.TestCase):
    def test_documented_routes_and_immutable_normalization(self):
        payload = {"schema": "tts", "fields": [{"name": "text", "options": {"required": True}}]}
        transport = FakeTransport(Response(payload))
        result = TtsSchemaAdapter("http://tts/", transport).get_schema("kokoro")
        self.assertIsInstance(result, TtsSchemaResult)
        self.assertEqual(result.route, "/api/schema/tts/kokoro")
        self.assertEqual(transport.calls, ["http://tts/api/schema/tts/kokoro"])
        self.assertEqual(result.payload["schema"], "tts")
        with self.assertRaises(TypeError):
            result.payload["schema"] = "other"
        with self.assertRaises(TypeError):
            result.payload["fields"][0]["name"] = "changed"
        with self.assertRaises(TypeError):
            result.payload["fields"] += ("x",)

        root_transport = FakeTransport(Response({"version": 1}))
        root_result = TtsSchemaAdapter("http://tts", root_transport).schema()
        self.assertEqual(root_result.route, "/api/schema/tts")
        self.assertEqual(root_transport.calls, ["http://tts/api/schema/tts"])

    def test_invalid_input_does_not_call_transport(self):
        for model in ("", "a/b", "a?b", "a#b", "a%b", 3, False):
            transport = FakeTransport(Response({}))
            result = TtsSchemaAdapter("http://tts", transport).get_schema(model)
            self.assertEqual(result.code, "invalid_input")
            self.assertEqual(transport.calls, [])

    def test_transport_and_http_errors_are_typed(self):
        result = TtsSchemaAdapter("http://tts", FakeTransport(error=OSError("offline"))).get_schema()
        self.assertEqual((result.code, result.route), ("transport_failure", "/api/schema/tts"))
        for status, code, status_code in ((True, "invalid_http_status", None), ("200", "invalid_http_status", None), (503, "http_error", 503)):
            result = TtsSchemaAdapter("http://tts", FakeTransport(Response({}, status))).get_schema()
            self.assertEqual((result.code, result.status_code), (code, status_code))

    def test_json_and_payload_errors_are_typed(self):
        result = TtsSchemaAdapter("http://tts", FakeTransport(Response(json_error=ValueError("bad json")))).get_schema()
        self.assertEqual(result.code, "invalid_json")
        for payload, code in (([], "malformed_response"), ({"bad": object()}, "unsupported_value"), ({"bad": float("inf")}, "unsupported_value")):
            result = TtsSchemaAdapter("http://tts", FakeTransport(Response(payload))).get_schema()
            self.assertEqual(result.code, code)

    def test_public_exports_and_get_only_transport(self):
        import agent_rocko.adapters as adapters
        self.assertIs(adapters.TtsSchemaAdapter, TtsSchemaAdapter)
        self.assertTrue(all(name in adapters.__all__ for name in ("TtsSchemaAdapter", "TtsSchemaError", "TtsSchemaOutcome", "TtsSchemaResult")))
        transport = FakeTransport(Response({}))
        TtsSchemaAdapter("http://tts", transport).get_schema()
        self.assertFalse(any(hasattr(transport, method) for method in ("post", "put", "delete", "patch")))

    def test_outcome_types_are_frozen(self):
        with self.assertRaises(FrozenInstanceError):
            TtsSchemaResult("/api/schema/tts", None, {}).route = "/other"
        with self.assertRaises(FrozenInstanceError):
            TtsSchemaError("x", "y", "/api/schema/tts").code = "z"


if __name__ == "__main__":
    unittest.main()
