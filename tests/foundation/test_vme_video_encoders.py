"""Encoder selection, resource ownership and bounded fallback behavior."""
import threading

import pytest

from agent_rocko.vme_video_encoders import VideoEncoding, select_encoding
from agent_rocko.vme_render_runtime import VmeRenderRuntimeError
from tests.foundation.test_vme_render_runtime import _FakeH2Runner, _text_render_runtime, _wait_terminal


GPU = "GPU-11111111-2222-3333-4444-555555555555"


class EncoderRunner(_FakeH2Runner):
    failure = "failed"

    def run(self, request, arguments, **kwargs):
        if "-show_streams" in arguments or ("-filter_complex_script" in arguments and "h264_nvenc" not in arguments):
            return super().run(request, arguments, **kwargs)
        self.calls.append(tuple(arguments))
        self.requests.append(request)
        self.environments.append(kwargs.get("environment_overrides", {}))
        log = self.root / f"call-{len(self.calls)}.log"
        log.write_bytes(b"")
        if "-filter_complex_script" in arguments:
            if self.failure == "uncertain":
                raise RuntimeError("containment cleanup could not be confirmed")
            return self._result(request, self.failure, log)
        return self._result(request, "completed", log)


def runtime_fixture(tmp_path, monkeypatch):
    runtime, artifacts, saved = _text_render_runtime(tmp_path, owner_instance_id="encoding-test")
    runner = EncoderRunner(tmp_path / "encoder-logs")
    runner.environments = []
    runtime.process_runner = runner
    monkeypatch.setattr("agent_rocko.vme_render_runtime.observe_nvidia_devices", lambda: [
        {"id": "cuda:1", "uuid": GPU, "name": "Test GPU"}])
    return runtime, runner, saved


def test_probe_is_explicit_cached_invalidated_and_reserves_exact_device(tmp_path, monkeypatch):
    runtime, runner, _ = runtime_fixture(tmp_path, monkeypatch)
    try:
        assert runtime.availability()["encoding_capabilities"] is None
        assert not runner.calls
        result = runtime.probe_encoders()
        assert result["devices"][0]["device_uuid"] == GPU
        assert runner.requests[0].requested.vram_bytes_by_device == {}
        assert runner.requests[1].requested.vram_bytes_by_device[GPU] > 256 * 1024**2
        assert runner.environments[1]["CUDA_VISIBLE_DEVICES"] == GPU
        assert runner.calls[1][runner.calls[1].index("-gpu") + 1] == "0"
        assert runtime.availability()["encoding_capabilities"] == result
        assert len(runner.calls) == 2, "status must not re-probe"
        signal = threading.Event()
        signal.set()
        with pytest.raises(VmeRenderRuntimeError, match="cancelled"):
            runtime.probe_encoders(signal)
        assert runtime.availability()["encoding_capabilities"] is None
        assert not runtime._active
    finally:
        runtime.shutdown(timeout_seconds=2)


@pytest.mark.parametrize("failure,fallback,expected,attempts", [
    ("failed", True, "completed", 2), ("failed", False, "failed", 1),
    ("cancelled", True, "cancelled", 1),
    ("timed_out", True, "failed", 1), ("uncertain", True, "failed", 1),
])
def test_render_fallback_only_after_clean_gpu_failure(tmp_path, monkeypatch, failure, fallback, expected, attempts):
    runtime, runner, saved = runtime_fixture(tmp_path, monkeypatch)
    runner.failure = failure
    original_load = runtime.project_loader
    def load(selector):
        result = original_load(selector)
        result["project"]["output"]["cpu_fallback"] = fallback
        return result
    runtime.project_loader = load
    try:
        runtime.probe_encoders()
        runtime.render({"kind": "named", "name": "Title"}, expected_revision=saved["revision"],
            expected_change_token=None, operation_id="test-encoder-render", idempotency_key="encoder-idempotency",
            owner_id="vme-owner")
        result = _wait_terminal(runtime, "test-encoder-render")
        assert result["state"] == expected
        rendered = [call for call in runner.calls if "-filter_complex_script" in call]
        assert len(rendered) == attempts
        assert "h264_nvenc" in rendered[0]
        if attempts == 2:
            assert "libx264" in rendered[1]
            assert len(result["plan_descriptor"]["encoding_attempts"]) == 2
            assert result["plan_descriptor"]["encoding"]["fallback_reason"]
            cpu_request = [r for r in runner.requests if r.operation_id == "test-encoder-render" and r.requested.cpu_millicores >= 1000][-1]
            assert cpu_request.requested.vram_bytes_by_device == {}
    finally:
        runtime.shutdown(timeout_seconds=2)


def test_selection_checks_explicit_controls_and_failed_cpu():
    caps = {"cpu": {"available": True}, "devices": [{"encoder": "h264_nvenc", "available": True,
        "device_uuid": GPU, "physical_index": 1}]}
    assert select_encoding({"gpu_index": 1}, caps).device_uuid == GPU
    assert select_encoding({"acceleration": "cpu"}, caps).encoder == "libx264"
    assert select_encoding({}, None).fallback_reason
    with pytest.raises(ValueError, match="recently probed"):
        select_encoding({"acceleration": "gpu"}, None)
    with pytest.raises(ValueError, match="conflicts"):
        select_encoding({"acceleration": "gpu", "video_encoder": "libx264"}, caps)
    with pytest.raises(ValueError, match="CPU encoder failed"):
        select_encoding({}, {"cpu": {"available": False}})
    for bad in ({"gpu_device": "0 -arbitrary"}, {"cpu_fallback": "true"}, {"gpu_index": True}):
        with pytest.raises(ValueError):
            select_encoding(bad, caps)
    with pytest.raises(ValueError):
        VideoEncoding("h264_nvenc", "0")
