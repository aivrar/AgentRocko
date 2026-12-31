"""Wave 7 First-Time User hardening regression suite.

Covers:
1. Crash-safe journaled Rocko App update() & recovery across crash points.
2. RockoAppsHost.update() post-provision TOCTOU re-checks & shutdown() completed-job guard.
3. Rocko Apps GPU lease accuracy on CPU-only & single/multi-GPU rigs (UUID aliasing + logical cuda:0).
4. rocko_apps_venv.py proxy & corporate CA env forwarding into uv/venv/pip without secret leakage.
5. Role Packs read-only local ZIP import on C: while writable state stays strictly off C:.
6. optional_ecosystem_packs.py crash recovery, stale dir pruning, and cooperative cancel_check.
7. model_hub.py direct-URL cancel cleanup, fsynced receipts, and shutdown() kill+wait+fresh join timeout.
8. Windows PowerShell UTF-8 wslpath decoding, diskpart UTF-16 LE BOM, and already-attached VHD codes.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import pytest

from agent_rocko import model_hub, optional_ecosystem_packs, rocko_apps_host, rocko_apps_venv
from agent_rocko.model_hub import ModelHubDownloadManager
from agent_rocko.optional_ecosystem_packs import (
    EcosystemPackCancelledError,
    install_optional_ecosystem_pack,
    list_optional_ecosystem_packs,
    probe_optional_ecosystem_pack,
)
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko.rocko_apps_contracts import RockoAppError, validate_manifest_dict
from agent_rocko.rocko_apps_host import (
    RockoAppsHost,
    _RunningJobHandle,
    _connect_app_sqlite,
    _create_job_row,
    _read_job_row,
    _update_job_row,
    build_resource_broker_gpu_hooks,
)
from agent_rocko.rocko_apps_venv import RockoAppsRuntimeResolver, _forward_tool_env
from agent_rocko.role_packs import RolePacksHost, _on_c_drive

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_local_app(base: Path, app_id: str = "demo-app", version: str = "1.0.0", tier: int = 0) -> Path:
    src = base / f"src-{app_id}-{version}"
    (src / "ui").mkdir(parents=True, exist_ok=True)
    (src / "ui" / "index.html").write_text(f"<html><body>{app_id} {version}</body></html>", encoding="utf-8")
    manifest: dict = {
        "schema_version": 1,
        "app_id": app_id,
        "name": f"Demo {app_id}",
        "version": version,
        "description": "Wave 7 test app.",
        "tier": tier,
        "uses_rocko_components": [],
        "isolate_from_shared": tier == 2,
        "ui": {"entrypoint": "ui/index.html"},
        "permissions": ["data.read", "data.write"],
        "tools": [
            {
                "name": "save_note",
                "description": "Save state note.",
                "handler": "state.put",
                "input_schema": {
                    "type": "object",
                    "properties": {"note": {"type": "string", "maxLength": 128}},
                    "additionalProperties": False,
                },
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["data.write"],
            }
        ],
        "source": {"kind": "local"},
    }
    if tier >= 1:
        (src / "src").mkdir(parents=True, exist_ok=True)
        (src / "src" / "main.py").write_text(
            "def invoke(tool, arguments, context):\n"
            "    return {'ok': True, 'version': " + repr(version) + "}\n",
            encoding="utf-8",
        )
        host_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        manifest["python"] = {
            "version": host_ver,
            "entrypoint": "src/main.py",
            "requirements": ["demo-pkg==1.0.0"] if tier == 2 else [],
        }
        manifest["tools"].append(
            {
                "name": "run_py",
                "description": "Run python tool.",
                "handler": "python",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["data.read"],
            }
        )
    (src / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    return src


# ---------------------------------------------------------------------------
# 1. Crash-safe journaled Rocko App update() & recovery
# ---------------------------------------------------------------------------


def test_update_writes_fsynced_journal_phases_and_removes_on_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path)
    src_v1 = _make_local_app(tmp_path, "journal-app", "1.0.0")
    p1 = host.preflight(source_kind="local", local_path=str(src_v1), principal_id="user")
    host.install(plan_id=p1["plan_id"], principal_id="user", install_packages=False)
    host.invoke(app_id="journal-app", tool="save_note", arguments={"note": "keep-my-data"})

    src_v2 = _make_local_app(tmp_path, "journal-app", "2.0.0")
    p2 = host.preflight(source_kind="local", local_path=str(src_v2), principal_id="user")

    observed_phases: list[str] = []
    fsync_calls: list[int] = []
    orig_write_journal = host._write_tx_journal
    orig_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        orig_fsync(fd)

    def spy_write_journal(tx_file: Path, payload: dict) -> None:
        observed_phases.append(str(payload.get("phase")))
        assert payload["app_id"] == "journal-app"
        assert {"app_id", "staging_dir", "backup_dir", "target", "phase"} <= set(payload.keys())
        orig_write_journal(tx_file, payload)
        assert tx_file.is_file()

    monkeypatch.setattr(rocko_apps_host.os, "fsync", spy_fsync)
    monkeypatch.setattr(host, "_write_tx_journal", spy_write_journal)

    updated = host.update(plan_id=p2["plan_id"], principal_id="user", install_packages=False)
    assert updated["version"] == "2.0.0"
    assert updated["revision"] == 2
    assert observed_phases == ["moving_data", "swapping_target", "installing_staged"]
    assert len(fsync_calls) >= 3
    # Journal is removed after swap succeeds
    assert not (host._tx_root / f"{p2['plan_id']}.json").exists()
    # User data survived intact
    detail = host.get_app(app_id="journal-app")
    assert detail["state"]["note"] == "keep-my-data"


@pytest.mark.parametrize("crash_point", ["after_data_move", "after_target_backup", "after_install_swap"])
def test_recover_interrupted_update_journal_restores_app_and_data_before_sweep(
    tmp_path: Path, crash_point: str
) -> None:
    apps_root = tmp_path / "apps"
    host = RockoAppsHost(apps_root, state_root=tmp_path)
    src_v1 = _make_local_app(tmp_path, "crash-app", "1.0.0")
    p1 = host.preflight(source_kind="local", local_path=str(src_v1), principal_id="user")
    host.install(plan_id=p1["plan_id"], principal_id="user", install_packages=False)
    host.invoke(app_id="crash-app", tool="save_note", arguments={"note": "precious-user-state"})

    target = apps_root / "crash-app"
    staging_dir = host._staging_root / "plan-crash-123"
    backup_dir = host._trash_root / "upd-backup-crash-app-deadbeef"
    host._staging_root.mkdir(parents=True, exist_ok=True)
    host._trash_root.mkdir(parents=True, exist_ok=True)
    host._tx_root.mkdir(parents=True, exist_ok=True)

    # Prepare a staged v2 directory
    src_v2 = _make_local_app(tmp_path, "crash-app", "2.0.0")
    shutil.copytree(src_v2, staging_dir)
    (staging_dir / ".rocko").mkdir(parents=True, exist_ok=True)
    (staging_dir / ".rocko" / "install.json").write_text(
        json.dumps({"schema_version": 1, "app_id": "crash-app", "version": "2.0.0", "revision": 2, "enabled": True}),
        encoding="utf-8",
    )

    if crash_point == "after_data_move":
        os.replace(target / "data", staging_dir / "data")
        phase = "swapping_target"
        expected_version = "1.0.0"
    elif crash_point == "after_target_backup":
        os.replace(target / "data", staging_dir / "data")
        os.replace(target, backup_dir)
        phase = "installing_staged"
        expected_version = "1.0.0"
    else:
        os.replace(target / "data", staging_dir / "data")
        os.replace(target, backup_dir)
        os.replace(staging_dir, target)
        phase = "installing_staged"
        expected_version = "2.0.0"

    tx_file = host._tx_root / "plan-crash-123.json"
    tx_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "operation": "update",
                "plan_id": "plan-crash-123",
                "app_id": "crash-app",
                "staging_dir": str(staging_dir),
                "backup_dir": str(backup_dir),
                "target": str(target),
                "phase": phase,
            }
        ),
        encoding="utf-8",
    )

    # Restart host -> triggers _recover_interrupted_transactions()
    recovered_host = RockoAppsHost(apps_root, state_root=tmp_path)
    detail = recovered_host.get_app(app_id="crash-app")
    assert detail["version"] == expected_version
    assert detail["state"]["note"] == "precious-user-state"
    # Leftover staging, backup, and journal were cleanly swept after recovery
    assert not staging_dir.exists()
    assert not backup_dir.exists()
    assert not tx_file.exists()


# ---------------------------------------------------------------------------
# 2. update() post-provision TOCTOU re-check & shutdown() completed-job guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("conflict_kind", ["revision_changed", "target_removed", "active_job"])
def test_update_post_provision_toctou_recheck_rejects_and_cleans_staging(
    tmp_path: Path, conflict_kind: str
) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path)
    src_v1 = _make_local_app(tmp_path, "toctou-app", "1.0.0")
    p1 = host.preflight(source_kind="local", local_path=str(src_v1), principal_id="user")
    host.install(plan_id=p1["plan_id"], principal_id="user", install_packages=False)

    src_v2 = _make_local_app(tmp_path, "toctou-app", "2.0.0")
    p2 = host.preflight(source_kind="local", local_path=str(src_v2), principal_id="user")
    staged_path = host._plans[p2["plan_id"]].staging_dir
    orig_provision = host.resolver.provision_runtime

    def racing_provision(app_dir: Path, manifest, *, install_packages: bool = True):
        lock = orig_provision(app_dir, manifest, install_packages=install_packages)
        if conflict_kind == "revision_changed":
            host.enable(app_id="toctou-app", enabled=False)
        elif conflict_kind == "target_removed":
            host.remove(app_id="toctou-app")
        elif conflict_kind == "active_job":
            with host._jobs_lock:
                host._active_jobs["job-race-1"] = _RunningJobHandle(
                    app_id="toctou-app",
                    job_id="job-race-1",
                    db_path=host.apps_root / "toctou-app" / "data" / "app.sqlite3",
                    cancel_event=threading.Event(),
                )
        return lock

    host.resolver.provision_runtime = racing_provision  # type: ignore[method-assign]
    try:
        with pytest.raises(RockoAppError) as exc_info:
            host.update(plan_id=p2["plan_id"], principal_id="user", install_packages=False)
        if conflict_kind == "target_removed":
            assert exc_info.value.code == "apps.not_found"
            assert exc_info.value.status == 404
        else:
            assert exc_info.value.code == "apps.conflict"
            assert exc_info.value.status == 409
        assert not staged_path.exists()
    finally:
        with host._jobs_lock:
            host._active_jobs.pop("job-race-1", None)


def test_shutdown_does_not_overwrite_completed_jobs(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path)
    src = _make_local_app(tmp_path, "job-guard-app", "1.0.0")
    p = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=p["plan_id"], principal_id="user", install_packages=False)

    db_path = host.apps_root / "job-guard-app" / "data" / "app.sqlite3"
    # Case 1: handle.finalized is already True and DB row is succeeded
    _create_job_row(
        db_path,
        job_id="job-done-finalized",
        tool="run_py",
        actor={"kind": "human", "id": "u", "label": "U"},
        gpu_device=None,
        gpu_lease_id=None,
        timeout_seconds=60.0,
    )
    _update_job_row(db_path, "job-done-finalized", status="succeeded", progress_pct=100.0, completed=True)
    h1 = _RunningJobHandle(
        app_id="job-guard-app",
        job_id="job-done-finalized",
        db_path=db_path,
        cancel_event=threading.Event(),
        finalized=True,
    )
    # Case 2: SQL guard prevents overwrite even if handle.finalized was False while DB already has 'succeeded'
    _create_job_row(
        db_path,
        job_id="job-done-sql-guard",
        tool="run_py",
        actor={"kind": "human", "id": "u", "label": "U"},
        gpu_device=None,
        gpu_lease_id=None,
        timeout_seconds=60.0,
    )
    _update_job_row(db_path, "job-done-sql-guard", status="succeeded", progress_pct=100.0, completed=True)
    h2 = _RunningJobHandle(
        app_id="job-guard-app",
        job_id="job-done-sql-guard",
        db_path=db_path,
        cancel_event=threading.Event(),
        finalized=False,
    )
    # Case 3: Truly running job IS marked interrupted
    _create_job_row(
        db_path,
        job_id="job-still-running",
        tool="run_py",
        actor={"kind": "human", "id": "u", "label": "U"},
        gpu_device=None,
        gpu_lease_id=None,
        timeout_seconds=60.0,
    )
    h3 = _RunningJobHandle(
        app_id="job-guard-app",
        job_id="job-still-running",
        db_path=db_path,
        cancel_event=threading.Event(),
        finalized=False,
    )
    with host._jobs_lock:
        host._active_jobs[h1.job_id] = h1
        host._active_jobs[h2.job_id] = h2
        host._active_jobs[h3.job_id] = h3

    host.shutdown(timeout_s=1.0)
    assert _read_job_row(db_path, "job-done-finalized")["status"] == "succeeded"  # type: ignore[index]
    assert _read_job_row(db_path, "job-done-sql-guard")["status"] == "succeeded"  # type: ignore[index]
    assert _read_job_row(db_path, "job-still-running")["status"] == "interrupted"  # type: ignore[index]


# ---------------------------------------------------------------------------
# 3. GPU lease accuracy on CPU-only & single/multi-GPU rigs
# ---------------------------------------------------------------------------


def test_gpu_hooks_reject_cpu_only_broker_and_resolve_cuda_alias_to_uuid(tmp_path: Path) -> None:
    # 1. Wired CPU-only broker (empty vram_bytes_by_device) MUST raise 409 apps.gpu_unavailable
    class _CpuOnlyBroker:
        def snapshot(self) -> dict:
            return {"budget": {"total": {"vram_bytes_by_device": {}}}, "active_leases": []}

    acq_cpu, _rel_cpu = build_resource_broker_gpu_hooks(_CpuOnlyBroker())
    with pytest.raises(RockoAppError) as exc_cpu:
        acq_cpu("gpu-app", "job-cpu", 0, None)
    assert exc_cpu.value.code == "apps.gpu_unavailable"
    assert exc_cpu.value.status == 409

    # 2. resource_broker=None keeps unit-test fallback behavior
    acq_none, _rel_none = build_resource_broker_gpu_hooks(None)
    fallback_lease = acq_none("gpu-app", "job-none", 0, None)
    assert fallback_lease["device"] == "cuda:0"
    assert fallback_lease["broker_lease_id"] is None

    # 3. Multi-GPU broker resolves preferred_device="cuda:1" -> 2nd discovered UUID
    admitted: list[dict[str, int]] = []

    class _MultiGpuBroker:
        def snapshot(self) -> dict:
            return {
                "budget": {
                    "total": {
                        "vram_bytes_by_device": {
                            "GPU-aaaa-1111": 24 * 1024 * 1024 * 1024,
                            "GPU-bbbb-2222": 16 * 1024 * 1024 * 1024,
                        }
                    }
                },
                "active_leases": [],
            }

        def admit(self, req, *, now_ns: int):
            admitted.append(dict(req.requested.vram_bytes_by_device))
            return SimpleNamespace(
                admitted=True,
                receipt=SimpleNamespace(lease_id="lease-multi-1", fencing_token=3),
            )

    acq_multi, _rel_multi = build_resource_broker_gpu_hooks(_MultiGpuBroker())
    lease = acq_multi("gpu-app", "job-multi", 4096, "cuda:1")
    assert lease["device"] == "GPU-bbbb-2222"
    assert lease["broker_lease_id"] == "lease-multi-1"
    assert admitted == [{"GPU-bbbb-2222": 4096 * 1024 * 1024}]

    # Out-of-range alias fails cleanly
    with pytest.raises(RockoAppError) as exc_oor:
        acq_multi("gpu-app", "job-oor", 1024, "cuda:5")
    assert exc_oor.value.code == "apps.gpu_unavailable"
    assert exc_oor.value.status == 409

    # 4. build_python_launch exports CUDA_VISIBLE_DEVICES=<uuid> and logical cuda:0 in ROCKO_APP_GPU_DEVICE
    manifest = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "gpu-launch",
            "name": "GPU Launch",
            "version": "1.0.0",
            "tier": 2,
            "uses_rocko_components": [],
            "isolate_from_shared": True,
            "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": ["demo-pkg==1.0.0"]},
            "resources": {"gpu": True, "min_vram_mb": 4096},
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["gpu.use"],
            "tools": [
                {
                    "name": "run",
                    "description": "Run",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["gpu.use"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    app_dir = tmp_path / "apps" / "gpu-launch"
    app_dir.mkdir(parents=True)
    resolver = RockoAppsRuntimeResolver(state_root=tmp_path)
    _cmd, env_uuid = resolver.build_python_launch(
        app_dir,
        manifest,
        db_path=app_dir / "data" / "app.sqlite3",
        job_id="job-1",
        read_only=False,
        gpu_device="GPU-bbbb-2222",
        gpu_lease_id="lease-multi-1",
    )
    assert env_uuid["CUDA_VISIBLE_DEVICES"] == "GPU-bbbb-2222"
    assert env_uuid["ROCKO_APP_GPU_DEVICE"] == "cuda:0"
    assert env_uuid["ROCKO_APP_GPU_UUID"] == "GPU-bbbb-2222"

    _cmd2, env_idx = resolver.build_python_launch(
        app_dir,
        manifest,
        db_path=app_dir / "data" / "app.sqlite3",
        job_id="job-2",
        read_only=False,
        gpu_device="cuda:1",
        gpu_lease_id="lease-multi-2",
    )
    assert env_idx["CUDA_VISIBLE_DEVICES"] == "1"
    assert env_idx["ROCKO_APP_GPU_DEVICE"] == "cuda:0"
    assert env_idx["ROCKO_APP_GPU_UUID"] == "1"


# ---------------------------------------------------------------------------
# 4. rocko_apps_venv.py proxy & corporate CA env forwarding
# ---------------------------------------------------------------------------


def test_venv_resolver_forwards_proxy_and_ca_env_to_uv_venv_and_pip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Direct helper check with both uppercase & lowercase proxy vars + CA certs, never leaking secrets
    forwarded = _forward_tool_env(
        {"PATH": "/usr/bin"},
        source_env={
            "HTTP_PROXY": "http://proxy.corp:8080",
            "HTTPS_PROXY": "http://proxy.corp:8443",
            "NO_PROXY": "127.0.0.1,localhost",
            "ALL_PROXY": "socks5://proxy.corp:1080",
            "http_proxy": "http://proxy.corp:8080",
            "https_proxy": "http://proxy.corp:8443",
            "no_proxy": "127.0.0.1",
            "all_proxy": "socks5://proxy.corp:1080",
            "SSL_CERT_FILE": "/etc/ssl/corp-ca.pem",
            "REQUESTS_CA_BUNDLE": "/etc/ssl/corp-bundle.pem",
            "PIP_CERT": "/etc/ssl/corp-pip.pem",
            "SYSTEMROOT": r"C:\Windows",
            "COMSPEC": r"C:\Windows\System32\cmd.exe",
            "OPENAI_API_KEY": "sk-secret-must-not-leak",
            "GITHUB_TOKEN": "ghp_secret_must_not_leak",
        },
    )
    for k in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "PIP_CERT",
    ):
        assert k in forwarded
    assert "OPENAI_API_KEY" not in forwarded
    assert "GITHUB_TOKEN" not in forwarded
    if os.name == "nt":
        assert forwarded["SYSTEMROOT"] == r"C:\Windows"
        assert forwarded["COMSPEC"] == r"C:\Windows\System32\cmd.exe"

    # End-to-end forwarding into uv_env, venv_cmd, and pip_env
    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy.local:3128")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "corp-ca.pem"))
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "corp-ca.pem"))
    monkeypatch.setenv("PIP_CERT", str(tmp_path / "corp-ca.pem"))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-forward")
    if os.name == "nt":
        monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
        monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")

    captured_envs: dict[str, dict[str, str]] = {}
    fake_py = tmp_path / "fake-py311" / "python.exe"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("", encoding="utf-8")

    def fake_which(name: str) -> str | None:
        if name == "uv":
            return "/usr/bin/uv"
        return None

    def fake_run(cmd: list[str], *, env: dict[str, str], **_kwargs):
        if cmd[0] == "/usr/bin/uv" and cmd[1:3] == ["python", "install"]:
            captured_envs["uv"] = dict(env)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "/usr/bin/uv" and cmd[1:3] == ["python", "find"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=str(fake_py) + "\n", stderr="")
        if "-m" in cmd and "venv" in cmd:
            captured_envs["venv"] = dict(env)
            venv_dir = Path(cmd[-1])
            bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
            bin_dir.mkdir(parents=True, exist_ok=True)
            (bin_dir / ("python.exe" if os.name == "nt" else "python")).write_text("", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected subprocess call: {cmd}")

    monkeypatch.setattr(rocko_apps_venv.shutil, "which", fake_which)
    monkeypatch.setattr(rocko_apps_venv.subprocess, "run", fake_run)

    resolver = RockoAppsRuntimeResolver(
        state_root=tmp_path,
        pip_runner=lambda _cmd, env: captured_envs.setdefault("pip", dict(env)),
    )
    target_py_ver = "3.12.9" if sys.version_info[:2] == (3, 11) else "3.11.9"
    resolved_py, _ver, matches = resolver.resolve_python_interpreter(
        target_py_ver, allow_install=True, cache_dir=tmp_path / "cache"
    )
    assert resolved_py == fake_py
    assert matches is False

    manifest = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "corp-proxy-app",
            "name": "Corp Proxy App",
            "version": "1.0.0",
            "tier": 2,
            "uses_rocko_components": [],
            "isolate_from_shared": True,
            "python": {
                "version": target_py_ver,
                "entrypoint": "src/main.py",
                "requirements": ["demo-pkg==1.0.0"],
            },
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["data.read"],
            "tools": [
                {
                    "name": "ping",
                    "description": "Ping",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.read"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    app_dir = tmp_path / "apps" / "corp-proxy-app"
    app_dir.mkdir(parents=True)
    resolver.provision_runtime(app_dir, manifest, install_packages=True)

    for stage in ("uv", "venv", "pip"):
        assert stage in captured_envs, f"missing captured env for {stage}"
        env = captured_envs[stage]
        assert env.get("HTTPS_PROXY") == "http://corp-proxy.local:3128"
        assert env.get("SSL_CERT_FILE") == str(tmp_path / "corp-ca.pem")
        assert env.get("REQUESTS_CA_BUNDLE") == str(tmp_path / "corp-ca.pem")
        assert env.get("PIP_CERT") == str(tmp_path / "corp-ca.pem")
        assert "OPENAI_API_KEY" not in env
        if os.name == "nt":
            assert env.get("SYSTEMROOT")
            assert env.get("COMSPEC")


# ---------------------------------------------------------------------------
# 5. Role Packs read-only local ZIP import on C: (writable state still off C:)
# ---------------------------------------------------------------------------


def test_role_packs_allows_readonly_c_drive_zip_while_blocking_c_drive_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Writable storage on C: remains strictly forbidden (including extended-length prefix and /mnt/c)
    assert _on_c_drive(Path("C:/Users/Alice/state"))
    assert _on_c_drive(Path(r"\\?\C:\Users\Alice\state"))
    assert _on_c_drive(Path("/mnt/c/Users/Alice/state"))
    c_host = RolePacksHost(Path("C:/agent-rocko-role-packs-forbidden"))
    with pytest.raises(ValueError, match="non-C: state root"):
        c_host.list_packs()

    # Build a valid minimal skill pack ZIP in memory
    manifest = {
        "schema_version": 1,
        "pack_id": "laptop-craft",
        "pack_kind": "skill_pack",
        "name": "Laptop Craft",
        "version": "1.0.0",
        "description": "Reusable procedures.",
        "author": "Community contributors",
        "recommended_apps": [],
        "skills": [],
        "seasoning_receipt": {
            "mined_patterns": 0,
            "curated_lessons": 0,
            "knowledge_records": 0,
            "distilled_skills": 0,
            "redactions_applied": 0,
            "built_at": "2026-12-30T00:00:00+00:00",
        },
        "source": {"kind": "local", "repo_slug": None, "commit_sha": None, "tag": "v1.0.0"},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rocko-role.json", json.dumps(manifest).encode("utf-8"))
        zf.writestr("lessons.jsonl", b"")
    zip_bytes = buf.getvalue()

    # Writable host state sits strictly on E: (tmp_path under E:\AgentRocko_tmp\temp)
    host = RolePacksHost(tmp_path / "role_packs")
    c_zip_path = (
        r"C:\Users\Alice\Downloads\laptop-craft-v1.0.0.rocko-role.zip"
        if os.name == "nt"
        else "/mnt/c/Users/Alice/Downloads/laptop-craft-v1.0.0.rocko-role.zip"
    )
    seen_paths: list[Path] = []

    def fake_bounded_file(path: Path, maximum: int) -> bytes:
        seen_paths.append(path)
        if path.name == "registry.json":
            raise FileNotFoundError(path)
        assert path.name == "laptop-craft-v1.0.0.rocko-role.zip"
        return zip_bytes

    from agent_rocko import role_packs as role_packs_mod

    monkeypatch.setattr(role_packs_mod, "_bounded_file", fake_bounded_file)
    preview = host.preflight(
        source_kind="zip",
        source=c_zip_path,
        principal_id="first-party-ui:test",
        target_capsule_id="worker-1",
        local_file=True,
    )
    assert preview["manifest"]["pack_id"] == "laptop-craft"
    assert preview["install_kind"] == "fresh"
    assert any(_on_c_drive(p) for p in seen_paths if p.name.endswith(".rocko-role.zip"))
    # Plan written strictly under host.root (off C:)
    plan_file = host.root / "plans" / f"{preview['plan_id']}.json"
    assert plan_file.is_file()
    assert not _on_c_drive(plan_file)


# ---------------------------------------------------------------------------
# 6. optional_ecosystem_packs.py crash recovery + cooperative cancel_check
# ---------------------------------------------------------------------------


def _seed_valid_blood_browser_dir(directory: Path, version: str, payload_bytes: bytes) -> None:
    (directory / "bin").mkdir(parents=True, exist_ok=True)
    bin_path = directory / "bin" / "blood-browser"
    bin_path.write_bytes(payload_bytes)
    optional_ecosystem_packs._atomic_write_receipt(
        directory,
        {
            "schema_version": 1,
            "pack_id": "browser.blood_browser",
            "payload": "bin/blood-browser",
            "entrypoint": "bin/blood-browser",
            "license": "MIT",
            "license_accepted": True,
            "version": version,
            "installed_at": "2026-12-30T00:00:00+00:00",
            "sha256": hashlib.sha256(payload_bytes).hexdigest(),
        },
    )


def test_optional_ecosystem_packs_recovers_newest_backup_and_prunes_stale_dirs(tmp_path: Path) -> None:
    packs_root = tmp_path / "optional_ecosystem_packs"
    tmp_parent = tmp_path / "tmp" / "optional_ecosystem_packs"
    packs_root.mkdir(parents=True)
    tmp_parent.mkdir(parents=True)

    older_backup = packs_root / ".backup-browser.blood_browser-old111"
    newer_backup = packs_root / ".backup-browser.blood_browser-new222"
    stale_staging = packs_root / ".staging-browser.blood_browser-stale333"
    stale_tmp = tmp_parent / "install-browser.blood_browser-stale444"
    stale_staging.mkdir()
    stale_tmp.mkdir()

    _seed_valid_blood_browser_dir(older_backup, "v1.0.0", b"#!/bin/sh\necho old\n")
    _seed_valid_blood_browser_dir(newer_backup, "v1.2.0", b"#!/bin/sh\necho new\n")
    now = time.time()
    os.utime(older_backup, (now - 120, now - 120))
    os.utime(newer_backup, (now - 10, now - 10))

    # Pack dir is absent (simulating crash between pack_dir -> backup and staging -> pack_dir)
    assert not (packs_root / "browser.blood_browser").exists()

    listed = list_optional_ecosystem_packs(tmp_path)
    blood = next(p for p in listed if p["pack_id"] == "browser.blood_browser")
    assert blood["installed"] is True
    assert blood["preflight"]["ready"] is True
    assert blood["version"] == "v1.2.0"
    assert (packs_root / "browser.blood_browser" / "bin" / "blood-browser").read_bytes() == b"#!/bin/sh\necho new\n"
    assert not older_backup.exists()
    assert not newer_backup.exists()
    assert not stale_staging.exists()
    assert not stale_tmp.exists()


def test_optional_ecosystem_packs_skips_recovery_while_pack_lock_is_held(tmp_path: Path) -> None:
    packs_root = tmp_path / "optional_ecosystem_packs"
    packs_root.mkdir(parents=True)
    active_staging = packs_root / ".staging-browser.blood_browser-live"
    active_staging.mkdir()
    with optional_ecosystem_packs._pack_operation_lock(packs_root, "browser.blood_browser"):
        listed = list_optional_ecosystem_packs(tmp_path)
        assert len(listed) == 5
        # Active install staging directory MUST NOT be deleted while lock is held
        assert active_staging.is_dir()


def test_optional_ecosystem_packs_cooperative_cancel_in_download_gzip_and_tar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(optional_ecosystem_packs, "_CHUNK_BYTES", 8)

    class _MockResp:
        def __init__(self, body: bytes) -> None:
            self._buf = io.BytesIO(body)
            self.headers = {"Content-Length": str(len(body))}

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    # 1. Cancel mid-download
    payload = b"0123456789abcdef" * 4
    gz_bytes = gzip.compress(payload)
    gz_release = {
        "tag_name": "v2.0.0",
        "assets": [
            {
                "name": "blood-browser-linux-x64.gz",
                "size": len(gz_bytes),
                "digest": f"sha256:{hashlib.sha256(gz_bytes).hexdigest()}",
                "browser_download_url": "https://downloads.example/blood-browser-linux-x64.gz",
            }
        ],
    }

    dl_checks = 0

    def cancel_during_download() -> bool:
        nonlocal dl_checks
        dl_checks += 1
        return dl_checks >= 4

    with patch(
        "agent_rocko.optional_ecosystem_packs.urllib.request.urlopen",
        side_effect=lambda req, timeout=None: _MockResp(
            json.dumps(gz_release).encode("utf-8") if "api.github.com" in req.full_url else gz_bytes
        ),
    ):
        with pytest.raises(EcosystemPackCancelledError):
            install_optional_ecosystem_pack(
                "browser.blood_browser", tmp_path, accept_license=True, cancel_check=cancel_during_download
            )
    assert not probe_optional_ecosystem_pack("browser.blood_browser", tmp_path)["installed"]

    # 2. Cancel mid-gzip extraction
    big_bin = b"#!/bin/sh\n" + (b"echo line\n" * 20)
    big_gz = gzip.compress(big_bin)
    gz_release2 = {
        "tag_name": "v2.0.1",
        "assets": [
            {
                "name": "blood-browser-linux-x64.gz",
                "size": len(big_gz),
                "digest": f"sha256:{hashlib.sha256(big_gz).hexdigest()}",
                "browser_download_url": "https://downloads.example/blood-browser-linux-x64.gz",
            }
        ],
    }
    in_extract = {"flag": False}
    gz_checks = 0
    orig_gz_open = optional_ecosystem_packs.gzip.GzipFile

    def wrapped_gz(*args, **kwargs):
        in_extract["flag"] = True
        return orig_gz_open(*args, **kwargs)

    def cancel_during_gzip() -> bool:
        nonlocal gz_checks
        if in_extract["flag"]:
            gz_checks += 1
            return gz_checks >= 3
        return False

    monkeypatch.setattr(optional_ecosystem_packs.gzip, "GzipFile", wrapped_gz)
    with patch(
        "agent_rocko.optional_ecosystem_packs.urllib.request.urlopen",
        side_effect=lambda req, timeout=None: _MockResp(
            json.dumps(gz_release2).encode("utf-8") if "api.github.com" in req.full_url else big_gz
        ),
    ):
        with pytest.raises(EcosystemPackCancelledError):
            install_optional_ecosystem_pack(
                "browser.blood_browser", tmp_path, accept_license=True, cancel_check=cancel_during_gzip
            )
    assert gz_checks >= 3
    assert not probe_optional_ecosystem_pack("browser.blood_browser", tmp_path)["installed"]

    # 3. Cancel mid-tar extraction
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        data = b"#!/bin/sh\n" + (b"echo noca\n" * 20)
        info = tarfile.TarInfo("noca_1.0/noca")
        info.size = len(data)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(data))
    tar_bytes = tar_buf.getvalue()
    tar_release = {
        "tag_name": "v1.0.0",
        "assets": [
            {
                "name": "noca_1.0_linux_amd64.tar.gz",
                "size": len(tar_bytes),
                "digest": f"sha256:{hashlib.sha256(tar_bytes).hexdigest()}",
                "browser_download_url": "https://downloads.example/noca.tar.gz",
            }
        ],
    }
    tar_flag = {"active": False}
    tar_checks = 0
    orig_tar_open = optional_ecosystem_packs.tarfile.open

    def wrapped_tar(*args, **kwargs):
        tar_flag["active"] = True
        return orig_tar_open(*args, **kwargs)

    def cancel_during_tar() -> bool:
        nonlocal tar_checks
        if tar_flag["active"]:
            tar_checks += 1
            return tar_checks >= 3
        return False

    monkeypatch.setattr(optional_ecosystem_packs.tarfile, "open", wrapped_tar)
    with patch(
        "agent_rocko.optional_ecosystem_packs.urllib.request.urlopen",
        side_effect=lambda req, timeout=None: _MockResp(
            json.dumps(tar_release).encode("utf-8") if "api.github.com" in req.full_url else tar_bytes
        ),
    ):
        with pytest.raises(EcosystemPackCancelledError):
            install_optional_ecosystem_pack(
                "computer_use.noca", tmp_path, accept_license=True, cancel_check=cancel_during_tar
            )
    assert tar_checks >= 3
    assert not probe_optional_ecosystem_pack("computer_use.noca", tmp_path)["installed"]


# ---------------------------------------------------------------------------
# 7. model_hub.py direct-URL cancel cleanup, fsync receipt & shutdown() join
# ---------------------------------------------------------------------------


def test_model_hub_direct_cancel_after_import_cleans_destination_and_orphaned_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"GGUF-direct-cancel-race"
    digest = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "artifacts")
    manager = ModelHubDownloadManager(tmp_path / "hub", artifact_store=store)
    monkeypatch.setattr(manager, "_ensure_workers", lambda: None)
    plan = manager.review_url(
        "https://models.example/cancel-race.gguf",
        "cancel-race.gguf",
        maximum_bytes=1024,
        sha256=digest,
        timeout_seconds=60,
    )
    manager.start(plan["plan_sha256"], confirmed=True)
    download_id = manager._queue.get_nowait()

    def fake_popen(command, **kwargs):
        target = Path(command[5])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return SimpleNamespace(
            stdin=io.StringIO(),
            stdout=io.StringIO(
                json.dumps({"event": "complete", "bytes_downloaded": len(content), "sha256": digest}) + "\n"
            ),
            poll=lambda: 0,
            wait=lambda **_: 0,
        )

    orig_import = manager._import_direct

    def import_then_cancel(entry, complete):
        binding = orig_import(entry, complete)
        # Simulate user cancellation landing right after _import_direct finishes
        with manager._lock:
            entry["status"] = "cancelled"
        return binding

    monkeypatch.setattr(model_hub.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(manager, "_import_direct", import_then_cancel)

    manager._execute(download_id)
    manager._queue.task_done()

    entry = manager._downloads[download_id]
    assert entry["status"] == "cancelled"
    assert not entry["destination"].exists()
    # Orphaned model-hub/<sha> ref MUST be removed!
    assert store.get_reference(f"model-hub/{digest}") is None
    manager.shutdown()


def test_model_hub_direct_cancel_preserves_preexisting_ref_and_receipt_uses_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"GGUF-shared-preexisting"
    digest = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "artifacts")
    seed_file = tmp_path / "seed.gguf"
    seed_file.write_bytes(content)
    manifest = store.put_file(
        seed_file,
        media_type="application/octet-stream",
        producer="model-hub",
        metadata={"filename": "shared.gguf", "source_origin": "https://models.example"},
    )
    store.add_reference(
        ProductArtifactReference(
            reference_id=f"model-hub/{digest}",
            artifact_id=manifest.artifact_id,
            owner_kind="system",
            owner_id="model-hub",
            purpose="downloaded-model",
            created_at_ns=manifest.created_at_ns,
            retain_until_ns=None,
        )
    )

    manager = ModelHubDownloadManager(tmp_path / "hub", artifact_store=store)
    monkeypatch.setattr(manager, "_ensure_workers", lambda: None)
    plan = manager.review_url(
        "https://models.example/shared.gguf",
        "shared.gguf",
        maximum_bytes=1024,
        sha256=digest,
        timeout_seconds=60,
    )
    manager.start(plan["plan_sha256"], confirmed=True)
    download_id = manager._queue.get_nowait()

    def fake_popen(command, **kwargs):
        target = Path(command[5])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return SimpleNamespace(
            stdin=io.StringIO(),
            stdout=io.StringIO(
                json.dumps({"event": "complete", "bytes_downloaded": len(content), "sha256": digest}) + "\n"
            ),
            poll=lambda: 0,
            wait=lambda **_: 0,
        )

    orig_import = manager._import_direct

    def import_then_cancel(entry, complete):
        binding = orig_import(entry, complete)
        with manager._lock:
            entry["status"] = "cancelled"
        return binding

    monkeypatch.setattr(model_hub.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(manager, "_import_direct", import_then_cancel)
    manager._execute(download_id)
    manager._queue.task_done()
    # Pre-existing reference must NOT be deleted when a duplicate download cancels
    assert store.get_reference(f"model-hub/{digest}") is not None

    # Receipt write calls os.fsync() before os.replace()
    fsynced: list[int] = []
    orig_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        fsynced.append(fd)
        orig_fsync(fd)

    monkeypatch.setattr(model_hub.os, "fsync", spy_fsync)
    dest = tmp_path / "hub" / "receipt-test.gguf"
    dest.parent.mkdir(parents=True, exist_ok=True)
    manager._write_file_receipt(
        {
            "destination": dest,
            "repository_id": "Test/Model",
            "revision": "1" * 40,
            "filename": "receipt-test.gguf",
            "bytes_downloaded": len(content),
            "sha256": digest,
            "binding": {"kind": "huggingface_file"},
        }
    )
    assert len(fsynced) == 1
    assert dest.with_name(dest.name + ".agent-rocko-model.json").is_file()
    assert not dest.with_name(dest.name + ".agent-rocko-model.json.tmp").exists()
    manager.shutdown()


def test_model_hub_shutdown_waits_after_kill_and_gives_workers_fresh_join_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = ModelHubDownloadManager(tmp_path / "hub", worker_count=1, queue_max=2)
    wait_calls: list[float | None] = []
    killed = {"flag": False}

    class _StubbornProcess:
        def poll(self):
            return 0 if killed["flag"] else None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            wait_calls.append(timeout)
            if not killed["flag"]:
                raise subprocess.TimeoutExpired(["worker"], timeout or 0)
            return -9

        def kill(self):
            killed["flag"] = True

    join_timeouts: list[float | None] = []

    class _FakeWorker:
        def join(self, timeout=None):
            join_timeouts.append(timeout)

        def is_alive(self):
            return False

    manager._processes["hub-stuck"] = _StubbornProcess()  # type: ignore[assignment]
    manager._workers.append(_FakeWorker())  # type: ignore[arg-type]

    # Simulate clock advancing 6s during process wait so old shared deadline would have expired
    ticks = iter([100.0, 100.0, 106.0, 106.0, 106.0])
    monkeypatch.setattr(model_hub.time, "monotonic", lambda: next(ticks, 106.0))

    summary = manager.shutdown()
    assert summary["status"] == "stopped"
    assert killed["flag"] is True
    assert len(wait_calls) == 2
    assert wait_calls[1] == 3.0
    # Fresh join deadline gives ~5.0s instead of depleted 0.1s
    assert join_timeouts and join_timeouts[0] is not None and join_timeouts[0] >= 4.0


# ---------------------------------------------------------------------------
# 8. Windows PowerShell UTF-8 wslpath, diskpart UTF-16 LE BOM, & already-attached VHD codes
# ---------------------------------------------------------------------------


def test_windows_ps1_scripts_have_utf8_wslpath_utf16_diskpart_and_already_attached_codes() -> None:
    win_dir = REPO_ROOT / "packaging" / "windows"
    for name in (
        "prepare_model_storage.ps1",
        "manage_model_storage.ps1",
        "migrate_model_storage.ps1",
        "update_application_source.ps1",
    ):
        text = (win_dir / name).read_text(encoding="utf-8")
        assert "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)" in text, name
        assert "[Console]::OutputEncoding = $savedOutputEncoding" in text, name

    prep = (win_dir / "prepare_model_storage.ps1").read_text(encoding="utf-8")
    assert "[Text.Encoding]::Unicode" in prep
    assert ".diskpart" in prep

    mgr = (win_dir / "manage_model_storage.ps1").read_text(encoding="utf-8")
    for code in (
        "WSL_E_DISK_ALREADY_MOUNTED",
        "WSL_E_USER_VHD_ALREADY_ATTACHED",
        "WSL_E_DISK_ALREADY_ATTACHED",
    ):
        assert code in mgr


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 integration test")
def test_prepare_model_storage_writes_utf16_le_bom_diskpart_and_handles_unicode_root(tmp_path: Path) -> None:
    install = tmp_path / "Portable Café"
    (install / "guardian-state").mkdir(parents=True)
    (install / "app.json").write_text(json.dumps({"distro": "linbox-Agent_Rocko"}), encoding="utf-8")
    diskpart_capture = tmp_path / "captured.diskpart"
    linux_root_capture = tmp_path / "linux-root.txt"

    wrapper = tmp_path / "unicode_prepare.ps1"
    wrapper.write_text(
        r"""
param([string]$Repository,[string]$Install,[string]$CaptureDiskpart,[string]$CaptureLinuxRoot)
$ErrorActionPreference='Stop'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName='linbox-Agent_Rocko';BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:LASTEXITCODE=0
    if ($args -contains 'wslpath') {
        if ([Console]::OutputEncoding.WebName -ne 'utf-8') { throw "Expected UTF-8 OutputEncoding before wslpath, got $([Console]::OutputEncoding.WebName)" }
        return '/mnt/e/Portable Café'
    }
    if ($args -contains 'inventory') { return '[]' }
    if ($args -contains 'bind') {
        $idx = [Array]::IndexOf($args, '--configuration')
        [IO.File]::WriteAllText($CaptureLinuxRoot, $args[$idx + 1], [Text.UTF8Encoding]::new($false))
    }
}
function diskpart.exe {
    $scriptArg = $args[1]
    [IO.File]::Copy($scriptArg, $CaptureDiskpart, $true)
    [IO.File]::WriteAllBytes((Join-Path $Install 'storage/models.vhdx'), [byte[]](1,2,3))
    $global:LASTEXITCODE=0
}
& (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -ActivateEmpty
""",
        encoding="utf-8-sig",
    )
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(wrapper),
            "-Repository",
            str(REPO_ROOT),
            "-Install",
            str(install),
            "-CaptureDiskpart",
            str(diskpart_capture),
            "-CaptureLinuxRoot",
            str(linux_root_capture),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    raw_dp = diskpart_capture.read_bytes()
    assert raw_dp.startswith(b"\xff\xfe"), f"Expected UTF-16 LE BOM, got {raw_dp[:4]!r}"
    decoded = raw_dp.decode("utf-16")
    assert "Portable Café" in decoded
    assert "create vdisk file=" in decoded
    assert linux_root_capture.read_text(encoding="utf-8") == "/mnt/e/Portable Café/storage/models.pending.json"


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 integration test")
@pytest.mark.parametrize("wsl_code", ["WSL_E_USER_VHD_ALREADY_ATTACHED", "WSL_E_DISK_ALREADY_ATTACHED"])
def test_manage_model_storage_handles_all_already_attached_vhd_codes(tmp_path: Path, wsl_code: str) -> None:
    install = tmp_path / "Portable Attach"
    windows = install / "packaging" / "windows"
    windows.mkdir(parents=True)
    for name in ("manage_model_storage.ps1", "model_storage_instance.ps1"):
        shutil.copyfile(REPO_ROOT / "packaging" / "windows" / name, windows / name)
    linux_dir = install / "packaging" / "linux"
    linux_dir.mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "packaging" / "linux" / "model_volume.py", linux_dir / "model_volume.py")
    (install / "guardian-state").mkdir()
    (install / "app.json").write_text(json.dumps({"distro": "linbox-Agent_Rocko"}), encoding="utf-8")
    storage = install / "storage"
    storage.mkdir()
    vol_id = "a" * 32
    fs_uuid = "01234567-89ab-cdef-0123-456789abcdef"
    (storage / "models.vhdx").write_bytes(b"disk sentinel")
    (storage / "models.guard").write_text(
        f"AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t{vol_id}\nfilesystem_uuid\t{fs_uuid}\n",
        encoding="utf-8",
    )

    wrapper = tmp_path / f"attach_{wsl_code}.ps1"
    wrapper.write_text(
        r"""
param([string]$Script,[string]$Install,[string]$WslCode)
$ErrorActionPreference='Stop'
$global:ArInspectCalls = 0
function New-Object {
    param([string]$TypeName, [object[]]$ArgumentList)
    if ($TypeName -eq 'Security.Principal.WindowsPrincipal') {
        return [pscustomobject]@{} | Add-Member -MemberType ScriptMethod -Name IsInRole -Value { $true } -PassThru
    }
    if ($null -eq $ArgumentList) { return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName }
    return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName -ArgumentList $ArgumentList
}
function wsl.exe {
    if ($args -contains 'wslpath') { $global:LASTEXITCODE=0; return '/mnt/test/portable' }
    if ($args -contains 'inspect') {
        $global:ArInspectCalls++
        if ($global:ArInspectCalls -eq 1) { $global:LASTEXITCODE=2; return 'models disk is not mounted' }
        $global:LASTEXITCODE=0; return '{"verified":true}'
    }
    if ($args -contains '--mount') {
        $global:LASTEXITCODE=-1
        return "Error code: Wsl/Service/AttachDisk/$WslCode"
    }
    $global:LASTEXITCODE=0
}
& $Script -Action Attach -InstallRoot $Install
exit $LASTEXITCODE
""",
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(wrapper),
            "-Script",
            str(windows / "manage_model_storage.ps1"),
            "-Install",
            str(install),
            "-WslCode",
            wsl_code,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    log = install / "guardian-state" / "model-storage.log"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    already_rows = [r for r in rows if r.get("stage") == "already_attached"]
    assert len(already_rows) == 1
    assert wsl_code in already_rows[0]["message"]
