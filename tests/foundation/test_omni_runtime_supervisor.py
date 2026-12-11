"""Tests for the lazy Omni engine integration in the AR runtime supervisor."""

from __future__ import annotations

import sys
import json

from agent_rocko.minimax_content import REQUIRED_MINIMAX_FILES

import pytest

import agent_rocko.runtime_supervisor as runtime_module
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor


class _FakeMiniMaxSupervisor:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.placement_plan = kwargs["placement_plan"]
        self.started = False
        self.stopped = False
        self.instances.append(self)

    def start(self):
        self.started = True
        return {"model_loaded": False}

    def load(self, *, bf16, cpu_offload):
        return {
            "model_loaded": True,
            "load_options": {"bf16": bf16, "cpu_offload": cpu_offload},
        }

    def health(self):
        return {
            "model_loaded": True,
            "cuda": {"uuid": self.placement_plan["gpu_uuids"][0]},
        }

    def generate(self, payload):
        return {
            "job_id": payload["job_id"],
            "output_path": "/private/result.wav",
            "duration_s": 1.0,
        }

    def unload(self):
        return {"model_loaded": False}

    def stop(self, *, raise_on_survivors=True, graceful=True):
        self.stopped = True
        self.graceful_stop = graceful


def _model_files(model):
    for name in REQUIRED_MINIMAX_FILES:
        p = model / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".safetensors"):
            import struct
            header = json.dumps({"tensor": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode()
            p.write_bytes(struct.pack("<Q", len(header)) + header + bytes(8))
        elif name.endswith(".index.json"):
            import struct
            shard = p.parent / "model-00001-of-00001.safetensors"
            header = json.dumps({"tensor": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode()
            shard.write_bytes(struct.pack("<Q", len(header)) + header + bytes(8))
            p.write_text(json.dumps({"weight_map": {"tensor": shard.name}}))
        else:
            p.write_bytes(b"qualified fixture")


def _runtime(tmp_path, monkeypatch):
    source = tmp_path / "source"
    state = tmp_path / "state"
    model = (
        state
        / "models"
        / "minimax_music3"
        / "models"
        / "official-diffusers"
    )
    model.mkdir(parents=True)
    _model_files(model)
    (model / ".install_complete").write_text("ready\n", encoding="utf-8")
    monkeypatch.setattr(runtime_module, "MiniMaxMusic3Supervisor", _FakeMiniMaxSupervisor)
    monkeypatch.setattr(
        runtime_module,
        "observe_nvidia_devices",
        lambda: [
            {
                "id": "cuda:7",
                "uuid": "GPU-stable",
                "stable_id": "GPU-stable",
                "name": "GPU",
                "vram_total_mb": 24_576,
                "vram_free_mb": 24_000,
                "compute_pids": [],
            }
        ],
    )
    monkeypatch.setattr(
        AgentRockoRuntimeSupervisor,
        "_available_memory_mb",
        staticmethod(lambda: 48_000),
    )
    return AgentRockoRuntimeSupervisor(
        source_root=source,
        python_executable=sys.executable,
        state_root=state,
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "log",
        public_port=10190,
        tts_port=18190,
        minimax_port=18291,
    )


def test_minimax_load_uses_stable_uuid_and_public_result_hides_private_path(
    tmp_path, monkeypatch
):
    runtime = _runtime(tmp_path, monkeypatch)
    loaded = runtime.minimax_load({"device": "GPU-stable"})
    assert loaded["running"] is True
    assert loaded["placement"]["placement_family"] == "dedicated_single_device"
    assert loaded["placement"]["gpu_uuids"] == ["GPU-stable"]
    child = _FakeMiniMaxSupervisor.instances[-1]
    assert child.kwargs["port"] == 18291

    result = runtime.minimax_generate(
        {"job_id": "job_123456", "prompt": "private song direction"}
    )
    assert "output_path" not in result
    assert result["output_url"] == (
        "/api/minimax_music3/outputs/job_123456/01.wav"
    )
    assert runtime.minimax_status()["model_loaded"] is True
    assert runtime.minimax_unload()["unloaded"] is True
    assert child.stopped is True

    raw_log = runtime.debug_log.path.read_text(encoding="utf-8")
    assert "private song direction" not in raw_log
    events = runtime.debug_log.tail(limit=10)
    assert [event["event_type"] for event in events] == [
        "runtime.minimax.load.started",
        "runtime.minimax.load.completed",
        "runtime.minimax.generate.started",
        "runtime.minimax.generate.completed",
        "runtime.minimax.unload.started",
        "runtime.minimax.unload.completed",
    ]
    assert events[2]["details"]["request"]["prompt"] == "[REDACTED]"
    assert events[3]["details"]["result"]["output_url"].endswith(
        "/job_123456/01.wav"
    )
    assert events[-1]["outcome"] == "succeeded"


def test_minimax_load_rejects_unknown_fields_and_missing_content(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="unknown MiniMax load field"):
        runtime.minimax_load({"surprise": True})
    (runtime._minimax_model_path / ".install_complete").unlink()
    with pytest.raises(FileNotFoundError, match="not installed"):
        runtime.minimax_load({})


def test_minimax_cancel_retires_only_the_exact_active_job(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path, monkeypatch)
    runtime.minimax_load({"device": "GPU-stable"})
    child = _FakeMiniMaxSupervisor.instances[-1]
    runtime._minimax_active_job_id = "job_exact_123456"

    unrelated = runtime.minimax_cancel("job_other_123456")
    assert unrelated["cancelled"] is False
    assert unrelated["exact_operation_active"] is False
    assert child.stopped is False
    assert runtime._minimax is child

    exact = runtime.minimax_cancel("job_exact_123456")
    assert exact["cancelled"] is True
    assert exact["worker_retired"] is True
    assert child.stopped is True
    assert child.graceful_stop is False
    assert runtime._minimax is None


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_minimax_failed_load_keeps_owner_until_cleanup_then_can_restart(tmp_path, monkeypatch, cleanup_fails):
    runtime = _runtime(tmp_path, monkeypatch)
    real_load = _FakeMiniMaxSupervisor.load
    real_stop = _FakeMiniMaxSupervisor.stop
    def failed_load(self, **kwargs):
        raise TimeoutError("lost load response")
    def failed_stop(self, **kwargs):
        assert kwargs["raise_on_survivors"] is True
        raise RuntimeError("surviving worker")
    monkeypatch.setattr(_FakeMiniMaxSupervisor, "load", failed_load)
    if cleanup_fails:
        monkeypatch.setattr(_FakeMiniMaxSupervisor, "stop", failed_stop)
        with pytest.raises(RuntimeError, match="lost load response.*cleanup is incomplete") as error:
            runtime.minimax_load({"device": "GPU-stable"})
        assert isinstance(error.value.__cause__, TimeoutError)
        old = _FakeMiniMaxSupervisor.instances[-1]
        assert runtime._minimax is old and not old.stopped
        monkeypatch.setattr(_FakeMiniMaxSupervisor, "stop", real_stop)
        runtime.minimax_unload()
    else:
        with pytest.raises(TimeoutError, match="lost load response"):
            runtime.minimax_load({"device": "GPU-stable"})
        old = _FakeMiniMaxSupervisor.instances[-1]
    assert old.stopped and runtime._minimax is None
    monkeypatch.setattr(_FakeMiniMaxSupervisor, "load", real_load)
    runtime.minimax_load({"device": "GPU-stable"})
    assert runtime._minimax is not old
    runtime.minimax_unload()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_minimax_unload_reports_exact_retirement_after_native_unload_failure(tmp_path, monkeypatch, cleanup_fails):
    runtime = _runtime(tmp_path, monkeypatch)
    runtime.minimax_load({"device": "GPU-stable"})
    child = runtime._minimax
    def failed_unload():
        raise RuntimeError("private-worker transition is illegal: degraded->unloading")
    monkeypatch.setattr(child, "unload", failed_unload)
    if cleanup_fails:
        def failed_stop(**kwargs):
            raise RuntimeError("exact worker still alive")
        monkeypatch.setattr(child, "stop", failed_stop)
        with pytest.raises(RuntimeError, match="cleanup is incomplete"):
            runtime.minimax_unload()
        assert runtime._minimax is child and not child.stopped
    else:
        result = runtime.minimax_unload()
        assert result == {"running": False, "unloaded": True, "worker_retired": True}
        assert runtime._minimax is None and child.stopped
        assert child.graceful_stop is False


@pytest.mark.parametrize("action", ["cancel", "unload"])
def test_minimax_failed_retirement_preserves_owner_for_retry(tmp_path, monkeypatch, action):
    runtime = _runtime(tmp_path, monkeypatch)
    runtime.minimax_load({"device": "GPU-stable"})
    child = runtime._minimax
    real_stop = child.stop
    runtime._minimax_active_job_id = "job_exact_123456"
    def failed_stop(**kwargs):
        raise RuntimeError("surviving worker")
    monkeypatch.setattr(child, "stop", failed_stop)
    def call():
        return runtime.minimax_cancel("job_exact_123456") if action == "cancel" else runtime.minimax_unload()
    with pytest.raises(RuntimeError, match="surviving worker"):
        call()
    assert runtime._minimax is child
    assert runtime._minimax_active_job_id == "job_exact_123456"
    monkeypatch.setattr(child, "stop", real_stop)
    call()
    assert runtime._minimax is None and runtime._minimax_active_job_id is None
    assert child.stopped


@pytest.mark.parametrize("published", [False, True])
def test_minimax_resolves_published_pack_at_load_time(tmp_path, monkeypatch, published):
    runtime = _runtime(tmp_path, monkeypatch)
    legacy = runtime._minimax_model_path
    assert runtime.minimax_status()["content_installed"] is True
    view = runtime.state_root / "component-pack-views" / "components" / "omni.minimax-music3"
    model = view / "models" / "official-diffusers"
    model.mkdir(parents=True)
    _model_files(model)
    if published:
        manifest = {"entry_id": "omni.minimax-music3", "files": [
            {"relative_path": "models/official-diffusers/" + name, "size_bytes": (model / name).stat().st_size}
            for name in REQUIRED_MINIMAX_FILES]}
        (view / "pack-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (legacy / ".install_complete").unlink()
    assert runtime.minimax_status()["content_installed"] is True
    runtime.minimax_load({"device": "GPU-stable"})
    assert _FakeMiniMaxSupervisor.instances[-1].kwargs["model_path"] == (model if published else legacy)
    runtime.minimax_unload()


def test_minimax_incomplete_published_pack_never_falls_back_to_legacy(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path, monkeypatch)
    view = runtime.state_root / "component-pack-views" / "components" / "omni.minimax-music3"
    (view / "models" / "official-diffusers").mkdir(parents=True)
    (view / "pack-manifest.json").write_text("{}\n", encoding="utf-8")
    assert runtime.minimax_status()["content_installed"] is False
    before = len(_FakeMiniMaxSupervisor.instances)
    with pytest.raises(FileNotFoundError, match="not installed"):
        runtime.minimax_load({"device": "GPU-stable"})
    assert len(_FakeMiniMaxSupervisor.instances) == before


@pytest.mark.parametrize("active", [False, True])
@pytest.mark.parametrize("raise_on_survivors", [False, True])
def test_runtime_stop_uses_active_minimax_policy(tmp_path, monkeypatch, active, raise_on_survivors):
    runtime = _runtime(tmp_path, monkeypatch)
    runtime.minimax_load({"device": "GPU-stable"})
    child = runtime._minimax
    runtime._minimax_active_job_id = "job_exact_123456" if active else None
    calls = []

    def stop_child(*, graceful=True, raise_on_survivors=True):
        calls.append((child, graceful, raise_on_survivors))
        # W19.5 P1-2: child remains registered under the retirement claim until stop confirms exit.
        assert runtime._minimax is child
        assert runtime._minimax_retiring is child

    monkeypatch.setattr(child, "stop", stop_child)
    monkeypatch.setattr(runtime, "cleanup_owned_processes", lambda **_: ())
    runtime.stop(raise_on_survivors=raise_on_survivors)
    assert calls == [(child, not active, raise_on_survivors)]
    assert runtime._minimax is None
    assert runtime._minimax_active_job_id is None
    assert runtime._stopped
