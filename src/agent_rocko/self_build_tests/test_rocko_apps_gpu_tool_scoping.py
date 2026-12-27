"""Tests for per-tool GPU lease scoping, broker busy resilience, and rocko-app-manager schemas."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko import rocko_apps_host as apps
from agent_rocko.rocko_apps_contracts import (
    RockoAppError,
    load_manifest_file,
    validate_tool_arguments,
)


_ENTRYPOINT = """import json, sys
for raw in sys.stdin:
    if not raw.strip():
        continue
    req = json.loads(raw)
    print(json.dumps({"protocol": 1, "job_id": req["job_id"], "ok": True, "result": {"tool": req["tool"]}}), flush=True)
"""


def _write_app(root: Path, app_id: str, tools: list[dict], *, gpu: bool = True) -> Path:
    app_dir = root / "apps" / app_id
    (app_dir / "src").mkdir(parents=True, exist_ok=True)
    (app_dir / "ui").mkdir(parents=True, exist_ok=True)
    (app_dir / "ui" / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (app_dir / "src" / "main.py").write_text(_ENTRYPOINT, encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "app_id": app_id,
        "name": f"Test {app_id}",
        "version": "0.1.0",
        "description": "Per-tool GPU scoping test app",
        "tier": 2,
        "uses_rocko_components": [],
        "isolate_from_shared": False,
        "ui": {"entrypoint": "ui/index.html"},
        "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": ["PyYAML==6.0.3"]},
        "resources": {"gpu": gpu, "min_vram_mb": 4096, "max_timeout_seconds": 300},
        "permissions": ["data.read", "data.write", "gpu.use"],
        "tools": tools,
        "source": {"kind": "local"},
    }
    (app_dir / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    return app_dir


def _tool_def(name: str, permissions: list[str]) -> dict:
    return {
        "name": name,
        "description": f"Tool {name}",
        "handler": "python",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "output_schema": {"type": "object", "properties": {"tool": {"type": "string"}}, "additionalProperties": False},
        "permissions": permissions,
    }


def _fake_launch(app_dir: Path, manifest, **kwargs):
    return [sys.executable, str(app_dir / "src" / "main.py")], os.environ.copy()


def test_per_tool_gpu_scoping_skips_lease_for_cpu_tools_and_reserves_for_gpu_tools():
    check = unittest.TestCase()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        app_id = "scoped-gpu-app"
        _write_app(
            root,
            app_id,
            [_tool_def("runtime_status", ["data.read"]), _tool_def("run_gpu", ["data.write", "gpu.use"])],
        )
        acquired: list[tuple[str, str]] = []
        released: list[str] = []

        def acquire_fail(aid, jid, vram, dev):
            acquired.append((aid, jid))
            raise RockoAppError("apps.gpu_unavailable", "GPU busy", status=409)

        host = apps.RockoAppsHost(
            root / "apps",
            gpu_lease_acquire=acquire_fail,
            gpu_lease_release=released.append,
        )
        with (
            patch.object(host, "_read_install_receipt", return_value={"enabled": True}),
            patch.object(host.resolver, "build_python_launch", side_effect=_fake_launch),
        ):
            # CPU/read-only tool must bypass GPU lease even when GPU is unavailable.
            resp = host.invoke(app_id=app_id, tool="runtime_status", arguments={})
            check.assertIs(resp["ok"], True)
            check.assertIsNone(resp["gpu_device"])
            check.assertEqual(acquired, [])

            # GPU-declared tool MUST still request a GPU lease and surface 409.
            with check.assertRaises(RockoAppError) as caught:
                host.invoke(app_id=app_id, tool="run_gpu", arguments={})
            check.assertEqual(caught.exception.code, "apps.gpu_unavailable")
            check.assertEqual(caught.exception.status, 409)
            check.assertEqual(len(acquired), 1)

            # Explicit GPU acquire succeeds and releases cleanly for run_gpu.
            def acquire_ok(aid, jid, vram, dev):
                acquired.append((aid, jid))
                return {"lease_id": f"lease-{jid}", "device": "cuda:1"}

            host._gpu_lease_acquire = acquire_ok
            gpu_resp = host.invoke(app_id=app_id, tool="run_gpu", arguments={})
            check.assertIs(gpu_resp["ok"], True)
            check.assertEqual(gpu_resp["gpu_device"], "cuda:1")
            check.assertEqual(len(released), 1)


def test_start_job_respects_per_tool_gpu_scoping_and_explicit_overrides():
    check = unittest.TestCase()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        app_id = "scoped-job-app"
        _write_app(
            root,
            app_id,
            [_tool_def("runtime_status", ["data.read"]), _tool_def("run_gpu", ["data.write", "gpu.use"])],
        )
        acquired: list[tuple[str, int, str | None]] = []

        def acquire_ok(aid, jid, vram, dev):
            acquired.append((aid, vram, dev))
            return {"lease_id": f"lease-{jid}", "device": dev or "cuda:0"}

        host = apps.RockoAppsHost(root / "apps", gpu_lease_acquire=acquire_ok, gpu_lease_release=lambda _lid: None)
        with (
            patch.object(host, "_read_install_receipt", return_value={"enabled": True}),
            patch.object(host.resolver, "build_python_launch", side_effect=_fake_launch),
            patch.object(apps.threading.Thread, "start", lambda self: None),
        ):
            job_cpu = host.start_job(app_id=app_id, tool="runtime_status", arguments={})
            check.assertIsNone(job_cpu["job"]["gpu_device"])
            check.assertEqual(acquired, [])

            job_override = host.start_job(
                app_id=app_id, tool="runtime_status", arguments={}, gpu_device="cuda:1", gpu_vram_mb=2048
            )
            check.assertEqual(job_override["job"]["gpu_device"], "cuda:1")
            check.assertEqual(len(acquired), 1)
            check.assertEqual(acquired[0][2], "cuda:1")


def test_legacy_gpu_manifest_without_tool_gpu_permissions_still_acquires_lease():
    check = unittest.TestCase()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        app_id = "legacy-gpu-app"
        _write_app(root, app_id, [_tool_def("run_all", ["data.write"])])
        acquired: list[str] = []
        released: list[str] = []

        def acquire_ok(aid, jid, vram, dev):
            acquired.append(jid)
            return {"lease_id": f"lease-{jid}", "device": "cuda:0"}

        host = apps.RockoAppsHost(root / "apps", gpu_lease_acquire=acquire_ok, gpu_lease_release=released.append)
        with (
            patch.object(host, "_read_install_receipt", return_value={"enabled": True}),
            patch.object(host.resolver, "build_python_launch", side_effect=_fake_launch),
        ):
            resp = host.invoke(app_id=app_id, tool="run_all", arguments={})
            check.assertIs(resp["ok"], True)
            check.assertEqual(resp["gpu_device"], "cuda:0")
            check.assertEqual(len(acquired), 1)
            check.assertEqual(len(released), 1)


def test_broker_gpu_hooks_retry_transient_sqlite_lock_and_translate_persistent_lock_to_409():
    check = unittest.TestCase()
    seen_requests: list[tuple[str, int]] = []
    attempts = {"count": 0}

    class FakeBroker:
        def snapshot(self):
            return {
                "gpus": [{"id": "cuda:0", "vram_total_mb": 24576, "vram_free_mb": 24576}],
            }

        def admit(self, req, now_ns):
            seen_requests.append((req.request_id, req.submitted_at_ns))
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return SimpleNamespace(
                admitted=True,
                receipt=SimpleNamespace(lease_id="broker-lease-1", fencing_token=7),
            )

    acquire, _release = apps.build_resource_broker_gpu_hooks(FakeBroker())
    with patch.object(apps.time, "sleep", lambda _s: None):
        lease = acquire("rocko-train-studio", "job-1", 4096, None)
    check.assertEqual(lease["lease_id"], "broker-lease-1")
    check.assertEqual(len(seen_requests), 2)
    check.assertEqual(seen_requests[0], seen_requests[1])  # immutable request replay

    class AlwaysBusyBroker(FakeBroker):
        def admit(self, req, now_ns):
            raise sqlite3.OperationalError("database is locked")

    busy_acquire, _ = apps.build_resource_broker_gpu_hooks(AlwaysBusyBroker())
    with patch.object(apps.time, "sleep", lambda _s: None):
        with check.assertRaises(RockoAppError) as caught:
            busy_acquire("rocko-train-studio", "job-2", 4096, None)
    check.assertEqual(caught.exception.code, "apps.gpu_unavailable")
    check.assertEqual(caught.exception.status, 409)


def test_bundled_rocko_app_manager_manifest_accepts_workspace_state_output_and_keeps_closed_input():
    check = unittest.TestCase()
    manifest_path = Path(apps.__file__).resolve().parent / "bundled_apps" / "rocko-app-manager" / "rocko-app.json"
    manifest = load_manifest_file(manifest_path)
    for name in ("get_workspace_state", "save_workspace_state", "reset_workspace_state"):
        tool = manifest.tool_by_name(name)
        check.assertIsNotNone(tool, name)
        assert tool is not None
        validate_tool_arguments(tool.output_schema, {"pinned_apps": ["rocko-3d-studio"]})
        with check.assertRaises(RockoAppError):
            validate_tool_arguments(tool.input_schema, {"undeclared_field": True})
