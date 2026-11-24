from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


def _job_manager_class(monkeypatch):
    source = (
        Path(__file__).resolve().parents[2]
        / "engines"
        / "tts_server"
        / "server"
    )
    monkeypatch.syspath_prepend(str(source))
    name = "agent_rocko_test_tts_job_manager"
    spec = importlib.util.spec_from_file_location(name, source / "job_manager.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.JobManager


def test_worker_assignment_history_survives_job_and_gateway_restart(
    tmp_path: Path, monkeypatch
):
    JobManager = _job_manager_class(monkeypatch)
    manager = JobManager(tmp_path / "jobs")
    job = manager.create_job(
        "kokoro",
        "hello",
        ["hello"],
        {},
        job_dir=tmp_path / "jobs" / "job-output",
    )
    manager.record_worker_assignment(
        job["job_id"],
        worker_id="kokoro-1",
        pid=321,
        process_start_token="linux-proc-startticks-42",
    )
    manager.record_worker_release(
        job["job_id"],
        worker_id="kokoro-1",
        pid=321,
        process_start_token="linux-proc-startticks-42",
    )

    stored = manager.get_job(job["job_id"])
    assert stored["resource_worker_bindings"] == [
        {
            "worker_id": "kokoro-1",
            "pid": 321,
            "process_start_token": "linux-proc-startticks-42",
            "first_assigned_at_ns": stored["resource_worker_bindings"][0][
                "first_assigned_at_ns"
            ],
            "last_assigned_at_ns": stored["resource_worker_bindings"][0][
                "last_assigned_at_ns"
            ],
            "released_at_ns": stored["resource_worker_bindings"][0][
                "released_at_ns"
            ],
            "assignment_count": 1,
            "status": "released",
        }
    ]
    restarted = JobManager(tmp_path / "jobs")
    assert restarted.get_job(job["job_id"])["resource_worker_bindings"] == stored[
        "resource_worker_bindings"
    ]
    lifecycle = restarted.get_resource_lifecycle(job["job_id"])
    assert lifecycle == {
        "job_id": job["job_id"],
        "status": "running",
        "resource_worker_bindings": stored["resource_worker_bindings"],
    }
    assert "input_text" not in lifecycle
    assert "chunks" not in lifecycle


def test_worker_release_without_exact_assignment_fails_closed(tmp_path: Path, monkeypatch):
    JobManager = _job_manager_class(monkeypatch)
    manager = JobManager(tmp_path / "jobs")
    job = manager.create_job("f5", "hello", ["hello"], {})
    with pytest.raises(RuntimeError, match="no matching assignment"):
        manager.record_worker_release(
            job["job_id"],
            worker_id="f5-1",
            pid=99,
            process_start_token="linux-proc-startticks-99",
        )


def test_gateway_restart_closes_stale_exact_assignment_for_resource_recovery(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("TTS_RECOVER_PROJECT_JOBS_ON_STARTUP", "0")
    JobManager = _job_manager_class(monkeypatch)
    manager = JobManager(tmp_path / "jobs")
    job = manager.create_job("kokoro", "hello", ["hello"], {})
    manager.record_worker_assignment(
        job["job_id"],
        worker_id="kokoro-1",
        pid=321,
        process_start_token="linux-proc-startticks-42",
    )

    assert manager.recover_stale_running_jobs() == 1

    lifecycle = manager.get_resource_lifecycle(job["job_id"])
    assert lifecycle["status"] == "failed"
    assert lifecycle["resource_worker_bindings"][0]["status"] == "released"
    assert (
        lifecycle["resource_worker_bindings"][0]["released_at_ns"]
        >= lifecycle["resource_worker_bindings"][0]["last_assigned_at_ns"]
    )
