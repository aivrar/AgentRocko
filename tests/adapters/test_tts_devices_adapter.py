import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.legacy_api import TtsDevice, TtsDevicesAdapter, TtsDevicesResult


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


MAINTAINED_PAYLOAD = {
    "devices": [{
        "id": "cuda:0",
        "name": "NVIDIA RTX",
        "vram_total_mb": 16384,
        "vram_free_mb": 12288,
        "workers": ["kokoro", "f5"],
    }]
}


class TtsDevicesAdapterTests(unittest.TestCase):
    def test_success_is_one_get_and_immutable(self):
        payload = {"devices": [{**MAINTAINED_PAYLOAD["devices"][0], "workers": ["kokoro", "f5"]}]}
        transport = FakeTransport(Response(payload))
        result = TtsDevicesAdapter("http://tts/", transport).get_devices()
        self.assertEqual(transport.calls, ["http://tts/api/devices"])
        self.assertIsInstance(result, TtsDevicesResult)
        self.assertEqual(result.devices, (TtsDevice("cuda:0", "NVIDIA RTX", 16384, 12288, ("kokoro", "f5")),))
        self.assertIs(type(result.devices[0].workers), tuple)
        payload["devices"][0]["workers"].append("edge")
        self.assertEqual(result.devices[0].workers, ("kokoro", "f5"))
        with self.assertRaises(FrozenInstanceError):
            result.devices[0].name = "other"
        with self.assertRaises(FrozenInstanceError):
            result.devices = ()

    def test_failures_are_stable_and_typed(self):
        result = TtsDevicesAdapter("http://tts", FakeTransport(error=OSError("offline"))).get_devices()
        self.assertEqual((result.code, result.route, result.status_code), ("transport_failure", "/api/devices", None))
        result = TtsDevicesAdapter("http://tts", FakeTransport(Response({}, 503))).get_devices()
        self.assertEqual((result.code, result.status_code), ("http_error", 503))
        result = TtsDevicesAdapter("http://tts", FakeTransport(Response(json_error=ValueError("bad")))).get_devices()
        self.assertEqual(result.code, "malformed_response")
        for payload in ([], {}, {"devices": [{"id": "cuda:0"}]},
                        {"devices": [{"id": "cuda:0", "name": "GPU", "vram_total_mb": True, "vram_free_mb": 1, "workers": []}]},
                        {"devices": [{"id": "cuda:0", "name": "GPU", "vram_total_mb": 1, "vram_free_mb": True, "workers": []}]},
                        {"devices": [{"id": 7, "name": "GPU", "vram_total_mb": 1, "vram_free_mb": 1, "workers": []}]},
                        {"devices": [{"id": "cuda:0", "name": 7, "vram_total_mb": 1, "vram_free_mb": 1, "workers": []}]},
                        {"devices": [{"id": "cuda:0", "name": "GPU", "vram_total_mb": 1, "vram_free_mb": 1, "workers": ["ok", 2]}]},
                        {"devices": [{"id": "cuda:0", "name": "GPU", "vram_total_mb": 1, "vram_free_mb": 1, "workers": "worker-1"}]},
                        {"devices": [{"name": "GPU", "total_vram_bytes": 16, "free_vram_bytes": 12, "used_vram_bytes": 4}]}):
            result = TtsDevicesAdapter("http://tts", FakeTransport(Response(payload))).get_devices()
            self.assertEqual(result.code, "malformed_response")

    def test_public_get_only_surface(self):
        import agent_rocko.adapters as adapters
        self.assertIs(adapters.TtsDevicesAdapter, TtsDevicesAdapter)
        self.assertTrue(all(name in adapters.__all__ for name in ("TtsDevice", "TtsDevicesAdapter", "TtsDevicesError", "TtsDevicesOutcome", "TtsDevicesResult")))
        self.assertFalse(any(hasattr(FakeTransport(), method) for method in ("post", "put", "delete", "patch")))

    def test_transport_has_no_mutating_methods(self):
        self.assertEqual([name for name in dir(FakeTransport()) if name in {"post", "put", "delete", "patch"}], [])


if __name__ == "__main__":
    unittest.main()
