"""Focused regressions for /goal creative batch 1 fixes (Omni, VME, TTS)."""

from __future__ import annotations

import builtins
import threading
import time
from pathlib import Path

import pytest

import agent_rocko.omni_application_services as omni_svc
from agent_rocko.vme_render_runtime import VmeRenderRuntimeError
from tests.foundation.test_vme_video_encoders import EncoderRunner, _text_render_runtime


def test_omni_available_worker_memory_falls_back_to_proc_meminfo_without_psutil(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "psutil":
            raise ImportError("psutil absent in lean base image")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(omni_svc, "_proc_meminfo_available_mb", lambda: 20480)
    assert omni_svc._available_worker_memory_mb() == 20480 - 4096

    monkeypatch.setattr(omni_svc, "_proc_meminfo_available_mb", lambda: None)
    with pytest.raises(RuntimeError, match="psutil is required"):
        omni_svc._available_worker_memory_mb()


def test_vme_probe_encoders_runs_multiple_gpus_sequentially_in_deterministic_order(tmp_path, monkeypatch):
    # Wave 5: parallel GPU probes contended for the shared host sampling lock
    # and IO headroom (HTTP 408). Probes now run one at a time.
    gpu0 = "GPU-11111111-2222-3333-4444-555555555555"
    gpu1 = "GPU-22222222-3333-4444-5555-666666666666"
    runtime, _artifacts, _saved = _text_render_runtime(tmp_path, owner_instance_id="multi-gpu-probe")
    running, peak, lock = [0], [0], threading.Lock()

    class SequentialProbeRunner(EncoderRunner):
        def run(self, request, arguments, **kwargs):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            try:
                return super().run(request, arguments, **kwargs)
            finally:
                with lock:
                    running[0] -= 1

    runner = SequentialProbeRunner(tmp_path / "encoder-logs")
    runner.environments = []
    runtime.process_runner = runner
    monkeypatch.setattr(
        "agent_rocko.vme_render_runtime.observe_nvidia_devices",
        lambda: [
            {"id": "cuda:0", "uuid": gpu0, "name": "Test RTX 3060"},
            {"id": "cuda:1", "uuid": gpu1, "name": "Test RTX 3090"},
        ],
    )
    try:
        snapshot = runtime.probe_encoders()
        assert snapshot["cpu"]["available"] is True
        assert [row["device_uuid"] for row in snapshot["devices"]] == [gpu0, gpu1]
        assert all(row["available"] for row in snapshot["devices"])
        assert peak[0] == 1
    finally:
        runtime.shutdown(timeout_seconds=2)
