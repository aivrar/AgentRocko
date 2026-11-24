"""Cleanup must preserve recovery data and own its thread through failures."""

import importlib.util
import hashlib
import json
import os
from pathlib import Path
import threading
import time

import pytest


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    server = Path(__file__).resolve().parents[2] / "engines/tts_server/server"
    monkeypatch.syspath_prepend(str(server))
    monkeypatch.setenv("TTS_INDEX_PROJECT_JOBS", "0")
    spec = importlib.util.spec_from_file_location("tts_cleanup_test", server / "job_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.JobManager(tmp_path / "jobs")


def test_failed_thread_start_can_be_stopped_and_retried(jobs, monkeypatch):
    real_start = threading.Thread.start

    def fail_start(_thread):
        raise RuntimeError("thread exhaustion")

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="thread exhaustion"):
        jobs.start_periodic_cleanup(72)
    assert jobs._cleanup_thread is None
    assert jobs.stop_periodic_cleanup()
    monkeypatch.setattr(threading.Thread, "start", real_start)
    jobs.start_periodic_cleanup(72)
    assert jobs.stop_periodic_cleanup()


def test_timed_out_stop_retains_thread_and_prevents_a_second_sweep(jobs, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def blocked_sweep(_hours):
        calls.append(threading.current_thread())
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(jobs, "cleanup_old_jobs", blocked_sweep)
    jobs.start_periodic_cleanup(72, interval_seconds=0.001)
    first = jobs._cleanup_thread
    try:
        assert entered.wait(5)
        assert jobs.stop_periodic_cleanup(timeout=0) is False
        jobs.start_periodic_cleanup(72, interval_seconds=0.001)
        assert jobs._cleanup_thread is first
        assert jobs._cleanup_stop.is_set()
    finally:
        release.set()
        assert jobs.stop_periodic_cleanup()
    assert calls == [first]
    jobs.start_periodic_cleanup(72)
    assert jobs._cleanup_thread is not first
    assert jobs.stop_periodic_cleanup()


@pytest.mark.parametrize("status", ["running", "completed", "failed", "cancelled"])
def test_old_committed_jobs_survive_restart_and_both_cleanup_paths(jobs, status):
    directory = jobs.jobs_dir / "temp_recovery"
    job = jobs.create_job("kokoro", "retained speech", ["retained speech"], {}, job_dir=directory)
    job["status"] = status
    job["final_file"] = "final.wav"
    (directory / "job.json").write_text(json.dumps(job), encoding="utf-8")
    files = {"chunk_000.wav": b"chunk", "final.wav": b"final", "captions.srt": b"captions"}
    for name, data in files.items():
        (directory / name).write_bytes(data)
    stale = time.time() - 100 * 3600
    os.utime(directory, (stale, stale))

    restarted = type(jobs)(jobs.jobs_dir)
    restarted.recover_stale_running_jobs()
    # Startup recovery may update metadata; age it again to exercise retention.
    os.utime(directory, (stale, stale))
    assert restarted.cleanup_old_jobs(72) == 0
    assert restarted.cleanup_orphan_job_directories() == 0
    assert restarted.get_job(job["job_id"])["input_text"] == "retained speech"
    for name, data in files.items():
        assert (directory / name).read_bytes() == data
    # A confirmed AR delete can still reclaim the exact retained private job.
    assert restarted.delete_job(job["job_id"])
    assert not directory.exists()


@pytest.mark.parametrize("metadata", ["{broken", "{}", "null"])
def test_unreadable_job_record_is_not_mistaken_for_an_orphan(jobs, metadata):
    directory = jobs.jobs_dir / "temp_damaged"
    directory.mkdir()
    (directory / "job.json").write_text(metadata, encoding="utf-8")
    (directory / "final.wav").write_bytes(b"recoverable")
    stale = time.time() - 100 * 3600
    os.utime(directory, (stale, stale))
    assert jobs.cleanup_old_jobs(72) == 0
    assert jobs.cleanup_orphan_job_directories() == 0
    assert (directory / "final.wav").read_bytes() == b"recoverable"


def test_record_inspection_failure_never_authorizes_cleanup(jobs, monkeypatch):
    directory = jobs.jobs_dir / "temp_denied"
    directory.mkdir()
    stale = time.time() - 100 * 3600
    os.utime(directory, (stale, stale))
    real_lstat = Path.lstat

    def denied(path, *args, **kwargs):
        if path == directory / "job.json":
            raise PermissionError("record cannot be inspected")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", denied)
    assert jobs.cleanup_old_jobs(72) == 0
    assert jobs.cleanup_orphan_job_directories() == 0
    assert directory.exists()


def test_only_exact_import_acknowledgment_allows_aged_output_cleanup(jobs, monkeypatch):
    directory = jobs.jobs_dir / "temp_imported"
    job = jobs.create_job("kokoro", "saved speech", ["saved speech"], {}, job_dir=directory)
    job.update(status="completed", final_file="final.wav")
    jobs._write_job(directory / "job.json", job)
    (directory / "final.wav").write_bytes(b"durable audio")
    artifact_id = "sha256:" + hashlib.sha256(b"durable audio").hexdigest()
    with pytest.raises(ValueError, match="does not match"):
        jobs.acknowledge_output(job["job_id"], "sha256:" + "0" * 64)
    assert "ar_output_import" not in jobs.get_job(job["job_id"])
    assert jobs.acknowledge_output(job["job_id"], artifact_id)
    assert jobs.cleanup_old_jobs(72) == 0
    ack = jobs.get_job(job["job_id"])["ar_output_import"]
    # Replay is idempotent and does not keep extending retention indefinitely.
    monkeypatch.setattr(time, "time", lambda: ack["acknowledged_at"] + 73 * 3600)
    assert jobs.acknowledge_output(job["job_id"], artifact_id)
    restarted = type(jobs)(jobs.jobs_dir)
    assert restarted.cleanup_old_jobs(72) == 1
    assert restarted.get_job(job["job_id"]) is None
    assert not directory.exists()


def test_editing_imported_output_revokes_cleanup_acknowledgment(jobs, monkeypatch):
    directory = jobs.jobs_dir / "temp_edited"
    job = jobs.create_job("kokoro", "speech", ["speech"], {}, job_dir=directory)
    job.update(status="completed", final_file="final.wav")
    jobs._write_job(directory / "job.json", job)
    (directory / "final.wav").write_bytes(b"audio")
    jobs.acknowledge_output(job["job_id"], "sha256:" + hashlib.sha256(b"audio").hexdigest())
    current = jobs.get_job(job["job_id"])
    stale = current["ar_output_import"]["acknowledged_at"] + 73 * 3600
    jobs.invalidate_output(current)
    jobs._write_job(directory / "job.json", current)
    monkeypatch.setattr(time, "time", lambda: stale)
    assert "ar_output_import" not in jobs.get_job(job["job_id"])
    assert jobs.cleanup_old_jobs(72) == 0
    assert directory.exists()
