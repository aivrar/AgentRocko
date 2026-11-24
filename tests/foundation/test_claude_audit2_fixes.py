"""Regression tests for the second Claude audit (2026-09-26): resource traps and gaps in active code."""
import importlib.util
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tts_job_manager(monkeypatch):
    server = ROOT / "engines/tts_server/server"
    monkeypatch.syspath_prepend(str(server))
    monkeypatch.setenv("TTS_INDEX_PROJECT_JOBS", "0")
    spec = importlib.util.spec_from_file_location("ar_tts_job_manager_audit2", server / "job_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tts_temp_jobs_are_swept_while_the_gateway_keeps_running(tmp_path, monkeypatch):
    module = _tts_job_manager(monkeypatch)
    manager = module.JobManager(tmp_path / "jobs")
    old = tmp_path / "jobs" / "temp_kokoro_1_old"
    old.mkdir(parents=True)
    (old / "chunk_000.wav").write_bytes(b"RIFF")
    kept = tmp_path / "jobs" / "named_project"
    kept.mkdir()
    stale = time.time() - 80 * 3600
    for path in (old, kept):
        os.utime(path, (stale, stale))
    manager.start_periodic_cleanup(72, interval_seconds=0.05)
    try:
        deadline = time.monotonic() + 5
        while old.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        manager.stop_periodic_cleanup()
    assert not old.exists(), "an old temp job is removed without a gateway restart"
    assert kept.exists(), "named jobs are never swept"
    assert manager._cleanup_thread is None


def test_tts_periodic_sweep_stops_and_restarts_cleanly(tmp_path, monkeypatch):
    module = _tts_job_manager(monkeypatch)
    manager = module.JobManager(tmp_path / "jobs")
    calls = []
    monkeypatch.setattr(manager, "cleanup_old_jobs", lambda hours: calls.append(hours) or 0)
    manager.start_periodic_cleanup(72, interval_seconds=3600)
    first = manager._cleanup_thread
    manager.start_periodic_cleanup(72, interval_seconds=3600)
    assert manager._cleanup_thread is first, "a second start does not add a sweeper"
    manager.stop_periodic_cleanup()
    assert not first.is_alive() and calls == []
    manager.start_periodic_cleanup(24, interval_seconds=0.01)
    deadline = time.monotonic() + 5
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    manager.stop_periodic_cleanup()
    assert calls and set(calls) == {24}


def test_reverb_output_does_not_depend_on_what_the_cache_held():
    import pytest

    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    from audiogen.synth.effects.time import ReverbFDN

    signal = np.zeros((2_000, 2), dtype=np.float32)
    signal[0] = 1.0
    reverb = ReverbFDN()
    request = {"room_size": 0.1049, "damping": 0.1, "mix": 0.5}
    ReverbFDN._IR_CACHE.clear()
    fresh = reverb.process(signal, 8_000, request)
    ReverbFDN._IR_CACHE.clear()
    reverb.process(signal, 8_000, {**request, "room_size": 0.1001})  # a neighbour warms the cache
    after_neighbour = reverb.process(signal, 8_000, request)
    for step in range(ReverbFDN._IR_CACHE_MAX + 1):
        reverb.process(signal, 8_000, {**request, "room_size": 0.3 + step * 0.01})
    after_eviction = reverb.process(signal, 8_000, request)
    assert np.array_equal(fresh, after_neighbour)
    assert np.array_equal(fresh, after_eviction)
    assert len(ReverbFDN._IR_CACHE) <= ReverbFDN._IR_CACHE_MAX


def test_log_monitor_thread_start_failure_is_best_effort_and_recoverable(tmp_path, monkeypatch):
    import threading

    import agent_rocko.bounded_subprocess_output as module

    log = module.BoundedSubprocessLogFile(tmp_path / "engine.log", check_interval_seconds=0.1)
    real_start = threading.Thread.start

    def exhausted(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", exhausted)
    assert log.start_best_effort() is False
    assert not log.running and log._thread is None, "no unstarted thread is kept"
    assert "can't start new thread" in log.status()["last_error"]
    assert log.stop_best_effort() is True, "shutdown after a failed start does not raise"
    monkeypatch.setattr(threading.Thread, "start", real_start)
    assert log.start_best_effort() is True and log.running
    assert log.stop_best_effort() is True and not log.running
