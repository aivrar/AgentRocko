"""Regression tests for Eng-Core-2 P0 security, reliability, and parity fixes."""
from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import zipfile

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.browser_control import (
    BrowserControlForbidden,
    BrowserControlRuntime,
    BrowserNavigationPolicy,
    BrowserNavigationRejected,
    _PlaywrightSessionDriver,
    build_browser_control_application_service_binding,
)
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.connectors.access_rules import (
    GITHUB_REPOSITORY_OPERATIONS,
    ConnectorCaller,
    scoped_arguments,
)
from agent_rocko.connectors.core import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorPolicyError,
    ConnectorStore,
)
from agent_rocko.connectors.providers import GitHubAdapter, TelegramBotAdapter
from agent_rocko.connectors.runtime import ConnectorManager
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.rocko_apps_application_services import (
    APPS_ACTION_NAMES,
    build_rocko_apps_application_service_bindings,
)
from agent_rocko.rocko_apps_contracts import (
    RockoAppError,
    collect_distributable_files,
    extract_safe_archive,
    validate_manifest_dict,
    validate_tool_arguments,
)
from agent_rocko import rocko_apps_host
from agent_rocko.rocko_apps_host import (
    RockoAppsHost,
    _connect_app_sqlite,
    _normalize_tree_permissions,
    build_connector_github_publisher,
    build_resource_broker_gpu_hooks,
)
from agent_rocko.rocko_apps_venv import RockoAppsRuntimeResolver
from agent_rocko.served_ui import (
    _is_safe_proxy_path,
    _is_tts_proxy_route,
    make_server,
)
from agent_rocko.windows_live_browser import (
    WindowsLiveBrowserController,
    _is_blocked_navigation_uri,
    validate_live_browser_url,
)

CATALOG = Path(__file__).resolve().parents[2] / "config" / "product" / "application-services.json"


def _local_ui_ctx(scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "req-local-ui",
        ApplicationPrincipal("first-party-ui:session-1", "http", scopes, True, False),
    )


def _remote_ctx(scopes: tuple[str, ...], principal_id: str = "api-token:remote-1") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "req-remote",
        ApplicationPrincipal(principal_id, "http", scopes, True, True),
    )


def _agent_ctx(scopes: tuple[str, ...], principal_id: str = "capsule/rocko") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "req-agent",
        ApplicationPrincipal.internal(principal_id, scopes),
        operation_id="op-1",
        mediated_workload_id="workload-1",
        mediated_lease_id="lease-1",
        mediated_fencing_token=1,
    )


def _make_demo_app_dir(root: Path, app_id: str = "demo-app", *, tier: int = 0) -> Path:
    src = root / f"src-{app_id}"
    (src / "ui").mkdir(parents=True, exist_ok=True)
    (src / "ui" / "index.html").write_text("<!doctype html><html><body>Demo</body></html>", encoding="utf-8")
    (src / "ui" / "app.js").write_text("console.log('demo');\n", encoding="utf-8")
    manifest: dict = {
        "schema_version": 1,
        "app_id": app_id,
        "name": "Demo App",
        "version": "1.0.0",
        "tier": tier,
        "uses_rocko_components": [],
        "isolate_from_shared": tier == 2,
        "ui": {"entrypoint": "ui/index.html"},
        "permissions": ["data.read", "data.write"],
        "tools": [
            {
                "name": "read_state",
                "description": "Read state",
                "handler": "state.get",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["data.read"],
            }
        ],
        "source": {"kind": "local"},
    }
    if tier == 2:
        manifest["python"] = {
            "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "entrypoint": "src/main.py",
            "requirements": [],
        }
        manifest["tools"].append(
            {
                "name": "run_work",
                "description": "Run background work",
                "handler": "python",
                "input_schema": {
                    "type": "object",
                    "properties": {"sleep_s": {"type": "number", "minimum": 0, "maximum": 30}},
                    "additionalProperties": False,
                },
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": True},
                "permissions": ["data.write"],
            }
        )
        (src / "src").mkdir(parents=True, exist_ok=True)
        (src / "src" / "main.py").write_text(
            "import time\n"
            "def invoke(tool, arguments, context):\n"
            "    context['report_progress'](25.0, 'working')\n"
            "    time.sleep(float(arguments.get('sleep_s', 0.05)))\n"
            "    context['report_progress'](75.0, 'finishing')\n"
            "    return {'done': True}\n",
            encoding="utf-8",
        )
    (src / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    return src


# ---------------------------------------------------------------------------
# 1. CRIT-02 / Core-06 CRIT-01 & HIGH-02: strict payload keys & local_path gate
# ---------------------------------------------------------------------------

def test_apps_actions_rejects_unknown_keys_and_gates_local_preflight(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=True)
    bindings = {b.capability_id: b for b in build_rocko_apps_application_service_bindings(host)}
    assert bindings["apps.actions"].actions == APPS_ACTION_NAMES

    local_ctx = _local_ui_ctx(("apps:read", "apps:manage"))
    remote_ctx = _remote_ctx(("apps:read", "apps:manage"))
    agent_ctx = _agent_ctx(("apps:read", "apps:manage"))

    # Mistyped preserve_data on remove MUST fail 400 and keep app + data intact
    with pytest.raises(ApplicationServiceError) as bad_rm:
        bindings["apps.actions"].handler(
            local_ctx,
            {"action": "remove", "app_id": "rocko-app-manager", "preserve_data": True},
        )
    assert bad_rm.value.status == 400
    assert bad_rm.value.code == "apps.invalid_request"
    assert (host.apps_root / "rocko-app-manager" / "rocko-app.json").is_file()

    # Unknown key on apps.read MUST fail 400
    with pytest.raises(ApplicationServiceError) as bad_read:
        bindings["apps.read"].handler(local_ctx, {"unexpected_flag": True})
    assert bad_read.value.status == 400

    # Remote apps.read redacts apps_root
    remote_list = bindings["apps.read"].handler(remote_ctx, {})
    assert "apps_root" not in remote_list
    local_list = bindings["apps.read"].handler(local_ctx, {})
    assert "apps_root" in local_list

    # preflight(source_kind="local", local_path=...) refused for remote & mediated callers
    src_dir = _make_demo_app_dir(tmp_path, "local-stage")
    for untrusted in (remote_ctx, agent_ctx):
        with pytest.raises(ApplicationServiceError) as blocked:
            bindings["apps.actions"].handler(
                untrusted,
                {"action": "preflight", "source_kind": "local", "local_path": str(src_dir)},
            )
        assert blocked.value.status == 403
        assert blocked.value.code == "apps.forbidden"

    # Permitted for local first-party UI
    plan = bindings["apps.actions"].handler(
        local_ctx,
        {"action": "preflight", "source_kind": "local", "local_path": str(src_dir)},
    )
    assert plan["app_id"] == "local-stage"


# ---------------------------------------------------------------------------
# 2. CRIT-06 / Core-06 CRIT-04: GitHub publish visibility conflict protection
# ---------------------------------------------------------------------------

def test_publish_refuses_private_upload_into_existing_public_repo(tmp_path: Path) -> None:
    uploaded: list[str] = []

    class _FakeAdapter:
        def identity(self, _token: str) -> dict:
            return {"account_label": "octo", "metadata": {"login": "octo"}}

        def execute(self, operation: str, _token: str, args: dict) -> dict:
            if operation == "get_repository":
                return {
                    "found": True,
                    "repository": {
                        "private": False,
                        "default_branch": "main",
                        "html_url": "https://github.com/octo/rocko-app-manager",
                    },
                }
            if operation == "create_or_update_file":
                uploaded.append(args["path"])
                return {"commit_sha": "a" * 40}
            raise AssertionError(f"Unexpected operation: {operation}")

    class _FakeManager:
        def _select_connection(self, provider: str, _cid: str) -> dict:
            return {"id": "gh-1"}

        def _access_token(self, _conn: dict) -> str:
            return "tok"

        def _adapter(self, _provider: str):
            return _FakeAdapter()

    host = RockoAppsHost(
        tmp_path / "apps",
        state_root=tmp_path,
        github_publisher=build_connector_github_publisher(_FakeManager()),
        auto_seed_manager=True,
    )
    with pytest.raises(RockoAppError) as err:
        host.publish(app_id="rocko-app-manager", repo_name="rocko-app-manager", visibility="private")
    assert err.value.code == "apps.github_visibility_conflict"
    assert err.value.status == 409
    assert uploaded == [], "Zero files may be uploaded when repo visibility conflicts"


# ---------------------------------------------------------------------------
# 3. CRIT-07 / Apps-06 F-01: Permission normalization (no world-writable 0o777)
# ---------------------------------------------------------------------------

def test_normalize_tree_permissions_sets_0755_dirs_and_0644_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "app"
    (root / "src").mkdir(parents=True)
    (root / "bin").mkdir(parents=True)
    (root / "src" / "main.py").write_text("pass\n", encoding="utf-8")
    (root / "bin" / "helper").write_text("#!/bin/sh\n", encoding="utf-8")

    chmod_calls: list[tuple[Path, int]] = []
    monkeypatch.setattr(rocko_apps_host.os, "chmod", lambda p, mode: chmod_calls.append((Path(p), mode)))

    _normalize_tree_permissions(root, _force_posix=True)
    recorded = dict(chmod_calls)
    assert recorded[root] == 0o755
    assert recorded[root / "src"] == 0o755
    assert recorded[root / "src" / "main.py"] == 0o644
    assert recorded[root / "bin" / "helper"] == 0o755
    assert all((mode & 0o002) == 0 for mode in recorded.values())


# ---------------------------------------------------------------------------
# 4. CRIT-11 / Cross-02 CRIT-01, HIGH-01, HIGH-06: shutdown, PID identity, SQLite WAL & broker lease
# ---------------------------------------------------------------------------

def test_host_shutdown_recycled_pid_guard_sqlite_wal_and_broker_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    released_leases: list[str] = []
    admitted_durations_ns: list[int] = []

    class _FlakyBroker:
        def __init__(self) -> None:
            self.release_attempts = 0

        def snapshot(self) -> dict:
            return {"gpus": [{"id": "cuda:0", "vram_total_mb": 24000, "vram_free_mb": 20000}]}

        def admit(self, req, *, now_ns: int):
            admitted_durations_ns.append(req.lease_duration_ns)
            return SimpleNamespace(
                admitted=True,
                receipt=SimpleNamespace(lease_id="broker-lease-1", fencing_token=7),
            )

        def release(self, **kwargs) -> None:
            self.release_attempts += 1
            if self.release_attempts == 1:
                raise sqlite3.OperationalError("database is locked")
            released_leases.append(kwargs["lease_id"])

    broker = _FlakyBroker()
    acq, rel = build_resource_broker_gpu_hooks(broker)
    monkeypatch.setattr(rocko_apps_host, "_BROKER_RELEASE_BUSY_BACKOFF_S", 0.001)

    lease = acq("demo-gpu", "job-1", 4096, "cuda:0", timeout_seconds=14400.0)
    assert lease["lease_id"] == "broker-lease-1"
    assert admitted_durations_ns[-1] >= 14400 * 1_000_000_000

    rel("broker-lease-1")
    assert broker.release_attempts == 2
    assert released_leases == ["broker-lease-1"]

    # Verify _connect_app_sqlite sets WAL + busy_timeout=30000
    db_file = tmp_path / "check.sqlite3"
    con = _connect_app_sqlite(db_file)
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert int(con.execute("PRAGMA busy_timeout").fetchone()[0]) == 30000
    finally:
        con.close()

    # Verify _recover_interrupted_transactions NEVER kills a recycled/unverified PID
    killed_pids: list[int] = []
    monkeypatch.setattr(
        rocko_apps_host,
        "_terminate_pid_group",
        lambda pid, **kwargs: killed_pids.append(pid),
    )
    apps_root = tmp_path / "apps"
    host = RockoAppsHost(apps_root, state_root=tmp_path, gpu_lease_acquire=acq, gpu_lease_release=rel)
    assert host.participant_id == "rocko-apps-host"
    src = _make_demo_app_dir(tmp_path, "job-app", tier=2)
    plan = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)

    # Plant a stale running row with mismatched start token and verify it is NOT killed on restart
    app_db = apps_root / "job-app" / "data" / "app.sqlite3"
    con2 = _connect_app_sqlite(app_db)
    try:
        now_ns = time.time_ns()
        con2.execute(
            """
            INSERT INTO app_jobs (
                job_id, tool, status, actor_json, timeout_seconds,
                started_at_ns, updated_at_ns, pid, pid_start_token, pid_starttime, pid_boot_id
            ) VALUES (?, 'run_work', 'running', '{}', 60.0, ?, ?, ?, 'stale-token-mismatch', '999999', '00000000-0000-0000-0000-000000000000')
            """,
            ("job-stale-1", now_ns, now_ns, 999999),
        )
        con2.commit()
    finally:
        con2.close()

    host2 = RockoAppsHost(apps_root, state_root=tmp_path)
    assert killed_pids == [], "Stale/mismatched PID must never be sent SIGKILL on recovery"
    stale_row = host2.get_job(app_id="job-app", job_id="job-stale-1")["job"]
    assert stale_row["status"] == "interrupted"

    # Verify shutdown() stops active jobs cleanly
    monkeypatch.undo()
    started = host2.start_job(app_id="job-app", tool="run_work", arguments={"sleep_s": 5.0})
    assert started["ok"] is True
    time.sleep(0.1)
    summary = host2.stop()
    assert summary["status"] == "stopped"
    assert summary["stopped_jobs"] >= 1


# ---------------------------------------------------------------------------
# 5. Cross-01 RED-04/RED-06 / Core-06 HIGH-10: promote_artifact hardening
# ---------------------------------------------------------------------------

def test_promote_artifact_blocks_sqlite_cache_and_bad_mime_types(tmp_path: Path) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=store)
    src = _make_demo_app_dir(tmp_path, "promo-app")
    plan = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)
    app_dir = host.apps_root / "promo-app"

    (app_dir / "data" / "cache").mkdir(parents=True, exist_ok=True)
    for rel, content in (
        ("data/app.sqlite3-wal", b"wal"),
        ("data/app.sqlite3-shm", b"shm"),
        ("data/private.db", b"db"),
        ("data/cache/internal.bin", b"ssrf"),
        ("data/.env", b"SECRET=1"),
    ):
        (app_dir / rel).write_bytes(content)

    for forbidden_rel in (
        "data/app.sqlite3",
        "data/app.sqlite3-wal",
        "data/app.sqlite3-shm",
        "data/private.db",
        "data/cache/internal.bin",
        "data/.env",
    ):
        with pytest.raises(RockoAppError) as err:
            host.promote_artifact("promo-app", forbidden_rel)
        assert err.value.code == "apps.forbidden"
        assert err.value.status == 403

    (app_dir / "data" / "good.txt").write_bytes(b"hello")
    for bad_mime in ("text/html", "text/javascript", "not a/mime type", "image/png; evil=1"):
        with pytest.raises(RockoAppError) as err:
            host.promote_artifact("promo-app", "data/good.txt", media_type=bad_mime)
        assert err.value.code == "apps.invalid_request"
        assert err.value.status == 400


# ---------------------------------------------------------------------------
# 6. Apps-06 F-03 / F-07: validate_tool_arguments bounds, distributables, zip bomb
# ---------------------------------------------------------------------------

def test_contracts_honor_declared_limits_exclude_junk_and_bound_zip(tmp_path: Path) -> None:
    # Declared maxLength up to 2 MiB and maxItems up to 2048 are honored
    schema = {
        "type": "object",
        "properties": {
            "big_str": {"type": "string", "maxLength": 200_000},
            "default_str": {"type": "string"},
            "big_arr": {"type": "array", "maxItems": 1000, "items": {"type": "integer"}},
            "default_arr": {"type": "array", "items": {"type": "integer"}},
            "score": {"type": "number"},
        },
        "additionalProperties": False,
    }
    validated = validate_tool_arguments(
        schema,
        {"big_str": "x" * 50_000, "big_arr": list(range(600)), "score": 1.5},
    )
    assert len(validated["big_str"]) == 50_000
    assert len(validated["big_arr"]) == 600

    # Omitted maxLength / maxItems still enforce default 16,384 / 256
    with pytest.raises(RockoAppError):
        validate_tool_arguments(schema, {"default_str": "x" * 16_385})
    with pytest.raises(RockoAppError):
        validate_tool_arguments(schema, {"default_arr": list(range(257))})
    # Non-finite floats rejected
    with pytest.raises(RockoAppError):
        validate_tool_arguments(schema, {"score": float("nan")})

    # collect_distributable_files excludes nested __pycache__, *.pyc, .pytest_cache, state, tmp_test_*, models, node_modules, cache
    app_dir = tmp_path / "dist-app"
    (app_dir / "src" / "__pycache__").mkdir(parents=True)
    (app_dir / "tests" / ".pytest_cache").mkdir(parents=True)
    (app_dir / "state").mkdir(parents=True)
    (app_dir / "tmp_test_abc").mkdir(parents=True)
    (app_dir / "models").mkdir(parents=True)
    (app_dir / "node_modules" / "pkg").mkdir(parents=True)
    (app_dir / "cache").mkdir(parents=True)
    (app_dir / "src" / "main.py").write_text("ok = 1\n", encoding="utf-8")
    (app_dir / "src" / "__pycache__" / "main.cpython-314.pyc").write_bytes(b"\x00pyc")
    (app_dir / "src" / "orphan.pyc").write_bytes(b"\x00pyc")
    (app_dir / "tests" / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")
    (app_dir / "state" / "app.db").write_bytes(b"sqlite")
    (app_dir / "tmp_test_abc" / "tmp.db").write_bytes(b"tmp")
    (app_dir / "models" / "weights.bin").write_bytes(b"weights")
    (app_dir / "node_modules" / "pkg" / "index.js").write_text("module.exports={}", encoding="utf-8")
    (app_dir / "cache" / "blob.bin").write_bytes(b"blob")

    collected = [rel for rel, _ in collect_distributable_files(app_dir)]
    assert collected == ["src/main.py"]

    # Bounded ZIP extraction rejects deflate bomb exceeding ratio/expanded bounds
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb/payload.txt", b"A" * (5 * 1024 * 1024))
    with pytest.raises(RockoAppError) as bomb_err:
        extract_safe_archive(buf.getvalue(), tmp_path / "unzipped", kind="zip")
    assert bomb_err.value.code in {"apps.unsafe_archive", "apps.too_large"}


# ---------------------------------------------------------------------------
# 7. Apps-06 F-04: resolve_components shared site paths & PyTorch PYTHONPATH
# ---------------------------------------------------------------------------

def test_venv_resolver_exposes_shared_pytorch_when_components_empty(tmp_path: Path) -> None:
    py_env_lib = tmp_path / "components" / "runtime" / ".python-env" / "env-cuda-1" / "lib"
    py_env_lib.mkdir(parents=True)
    (tmp_path / "components" / "runtime" / ".python-env" / "selected.json").write_text(
        json.dumps({"environment": "env-cuda-1"}), encoding="utf-8"
    )
    resolver = RockoAppsRuntimeResolver(state_root=tmp_path)
    manifest = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "train-shared-demo",
            "name": "Train Shared Demo",
            "version": "1.0.0",
            "tier": 2,
            "uses_rocko_components": [],
            "isolate_from_shared": False,
            "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": ["PyYAML==6.0.3"]},
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["data.read"],
            "tools": [
                {
                    "name": "probe",
                    "description": "Probe torch",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": True},
                    "permissions": ["data.read"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    res = resolver.resolve_components(manifest, include_site_paths=True)
    assert str(py_env_lib.resolve()) in res.shared_site_paths

    app_dir = tmp_path / "apps" / "train-shared-demo"
    (app_dir / "src").mkdir(parents=True)
    (app_dir / "src" / "main.py").write_text("def invoke(t, a, c): return {}\n", encoding="utf-8")
    resolver.provision_runtime(app_dir, manifest, install_packages=False)
    _cmd, env = resolver.build_python_launch(
        app_dir,
        manifest,
        db_path=app_dir / "data" / "app.sqlite3",
        job_id="job-1",
        read_only=True,
    )
    assert str(py_env_lib.resolve()) in env.get("ROCKO_SHARED_PYTHON_SITE_PATHS", "")
    assert str(py_env_lib.resolve()) in env.get("PYTHONPATH", "")
    assert env["AR_STATE_ROOT"] == str(tmp_path.resolve())
    assert env["XDG_CACHE_HOME"] == str((app_dir / ".rocko" / "cache").resolve())
    assert env["PIP_CACHE_DIR"] == str((app_dir / ".rocko" / "cache").resolve())


# ---------------------------------------------------------------------------
# 8. Cross-01 RED-07/RED-08 / Core-06 HIGH-03: served_ui TTS proxy & /apps/ hardening
# ---------------------------------------------------------------------------

def test_served_ui_tts_proxy_traversal_headers_and_apps_localhost_csp(tmp_path: Path) -> None:
    # Traversal paths rejected before TTS proxy matching
    assert _is_safe_proxy_path("/api/jobs/123") is True
    assert _is_tts_proxy_route("/api/jobs/123") is True
    for bad_path in (
        "/api/jobs/../../secret",
        "/api/jobs/%2e%2e/secret",
        "/api/jobs/%2E%2E/secret",
        "/api/jobs/..\\secret",
        "/api/jobs//123",
    ):
        assert _is_safe_proxy_path(bad_path) is False
        assert _is_tts_proxy_route(bad_path) is False

    # Spin up real served_ui server with RockoAppsHost + Omni output fixture
    from tests.foundation.test_served_ui import RunningServer, _driver

    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=True)
    wav_file = tmp_path / "sample.wav"
    wav_file.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")

    class _OmniRuntime:
        @staticmethod
        def minimax_status():
            return {"engine": "minimax_music3", "running": True}

        @staticmethod
        def minimax_output_path(job_id: str, filename: str) -> Path:
            if job_id == "job_1" and filename == "01.wav":
                return wav_file
            raise FileNotFoundError(filename)

    server = make_server(
        _driver(tmp_path),
        port=0,
        omni_runtime=_OmniRuntime(),
        rocko_apps_host=host,
    )
    with RunningServer(server) as running:
        port = running.server.server_address[1]

        def _raw_get(path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path, headers=headers)
                resp = conn.getresponse()
                return (
                    resp.status,
                    {k.lower(): v for k, v in resp.getheaders()},
                    resp.read(),
                )
            finally:
                conn.close()

        # 1. Minimax output includes security headers
        st, hdrs, body = _raw_get(
            "/api/minimax_music3/outputs/job_1/01.wav",
            {"Host": f"127.0.0.1:{port}"},
        )
        assert st == 200
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["cross-origin-resource-policy"] == "same-origin"
        assert hdrs["x-frame-options"] == "DENY"
        assert "sandbox" in hdrs["content-security-policy"]

        # 2. /apps/ works on localhost:<port>, derives localhost in CSP script-src,
        # and supports opaque null-origin sandboxed canvas subresources safely
        st, hdrs, _ = _raw_get(
            "/apps/rocko-app-manager/",
            {"Host": f"localhost:{port}", "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin"},
        )
        assert st == 200
        assert f"script-src http://localhost:{port}/apps/rocko-app-manager/;" in hdrs["content-security-policy"]
        assert hdrs["cross-origin-resource-policy"] == "cross-origin"
        assert "access-control-allow-origin" not in hdrs

        st, hdrs, _ = _raw_get(
            "/apps/rocko-app-manager/app.js",
            {"Host": f"localhost:{port}", "Origin": "null", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "script"},
        )
        assert st == 200
        assert hdrs["access-control-allow-origin"] == "null"

        # 3. /apps/ rejects external origins, cross-site fetch/iframe, and DNS-rebinding Host headers
        for bad_headers in (
            {"Host": "evil.example:10190", "Sec-Fetch-Dest": "iframe"},
            {"Host": f"127.0.0.1:{port}", "Origin": "null", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "empty"},
            {"Host": f"127.0.0.1:{port}", "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        ):
            st, _hdrs, _ = _raw_get("/apps/rocko-app-manager/", bad_headers)
            assert st == 403

        # 4. /apps/ blocks disabled apps
        host.enable(app_id="rocko-app-manager", enabled=False)
        st, _hdrs, _ = _raw_get(
            "/apps/rocko-app-manager/",
            {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin"},
        )
        assert st == 403


# ---------------------------------------------------------------------------
# 9. CRIT-04 / Core-06 CRIT-02, HIGH-05, HIGH-06, HIGH-07 & Cross-02 HIGH-05
# ---------------------------------------------------------------------------

def test_browser_upload_scope_temp_dir_dynamic_port_and_live_browser_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.foundation.test_browser_control import _FakeResourceBroker
    from tests.foundation.test_browser_control_extras import _UploadFactory

    store = ProductArtifactStore(tmp_path / "artifacts")
    runtime = BrowserControlRuntime(
        store,
        driver_factory=_UploadFactory(),
        navigation_policy=BrowserNavigationPolicy(resolver=lambda _h, _p: ("93.184.216.34",)),
        resource_broker=_FakeResourceBroker(),
        owner_instance_id="test-owner",
    )
    binding = build_browser_control_application_service_binding(runtime)
    art = store.put_bytes(
        b"hello",
        media_type="text/plain",
        producer="test",
        provenance={"principal_id": "alice"},
    )

    # Verify _PlaywrightSessionDriver TemporaryDirectory honors AR_TEMP_DIR (off C:)
    custom_tmp = tmp_path / "ar_temp_dir"
    monkeypatch.setenv("AR_TEMP_DIR", str(custom_tmp))
    from agent_rocko.browser_download import _download_parent

    assert _download_parent(None) == str(custom_tmp)
    assert custom_tmp.is_dir()

    # Caller with only browser:control is forbidden from reading arbitrary CAS artifacts
    no_scope_ctx = ApplicationServiceContext(
        "req-no-scope",
        ApplicationPrincipal.internal("alice", ("browser:control",)),
    )
    sid = binding.handler(no_scope_ctx, {"action": "session.open"})["session_id"]
    ref = binding.handler(no_scope_ctx, {"action": "snapshot", "session_id": sid})["nodes"][0]["ref"]
    with pytest.raises(ApplicationServiceError) as err:
        binding.handler(
            no_scope_ctx,
            {"action": "upload", "session_id": sid, "ref": ref, "artifact_ids": [art.artifact_id], "confirm": True},
        )
    assert err.value.code == "browser.forbidden"
    binding.handler(no_scope_ctx, {"action": "session.close", "session_id": sid})

    # Caller with artifacts:content + matching owner succeeds; wrong owner fails
    bob_ctx = ApplicationServiceContext(
        "req-bob",
        ApplicationPrincipal.internal("bob", ("browser:control", "artifacts:content")),
    )
    sid_b = binding.handler(bob_ctx, {"action": "session.open"})["session_id"]
    ref_b = binding.handler(bob_ctx, {"action": "snapshot", "session_id": sid_b})["nodes"][0]["ref"]
    with pytest.raises(ApplicationServiceError) as err_owner:
        binding.handler(
            bob_ctx,
            {"action": "upload", "session_id": sid_b, "ref": ref_b, "artifact_ids": [art.artifact_id], "confirm": True},
        )
    assert err_owner.value.code == "browser.forbidden"
    binding.handler(bob_ctx, {"action": "session.close", "session_id": sid_b})

    alice_ctx = ApplicationServiceContext(
        "req-alice",
        ApplicationPrincipal.internal("alice", ("browser:control", "artifacts:content")),
    )
    sid_a = binding.handler(alice_ctx, {"action": "session.open"})["session_id"]
    ref_a = binding.handler(alice_ctx, {"action": "snapshot", "session_id": sid_a})["nodes"][0]["ref"]
    ok_res = binding.handler(
        alice_ctx,
        {"action": "upload", "session_id": sid_a, "ref": ref_a, "artifact_ids": [art.artifact_id], "confirm": True},
    )
    assert ok_res["uploaded"][0]["artifact_id"] == art.artifact_id
    binding.handler(alice_ctx, {"action": "session.close", "session_id": sid_a})

    # Dynamic control-plane port blocking in BrowserNavigationPolicy & WindowsLiveBrowser
    monkeypatch.setenv("AR_PORT", "19443")
    pol = BrowserNavigationPolicy(allow_unrestricted=True, resolver=lambda _h, _p: ("127.0.0.1",))
    with pytest.raises(BrowserNavigationRejected):
        pol.validate("http://127.0.0.1:19443/api/v1/health", policy="unrestricted")
    with pytest.raises(BrowserNavigationRejected):
        pol.connection_addresses("127.0.0.1", 19443, "unrestricted")
    with pytest.raises(ValueError):
        validate_live_browser_url("http://127.0.0.1:19443/")
    assert _is_blocked_navigation_uri("http://localhost:19443/test") is True

    # WindowsLiveBrowser uses stderr=DEVNULL and calls wait() after kill()
    popen_kwargs: dict = {}

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.stdout = io.StringIO('{"event":"ready"}\n')
            self.stderr = None
            self.killed = False
            self.waits: list[float] = []

        def poll(self):
            return None

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            self.waits.append(float(timeout or 0))
            if len(self.waits) == 1:
                raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 1)
            return 0

    fake_proc = _FakeProc()

    def _fake_popen(cmd, **kwargs):
        popen_kwargs.update(kwargs)
        return fake_proc

    fake_py = tmp_path / "python.exe"
    fake_py.write_bytes(b"")
    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    ctrl = WindowsLiveBrowserController(windows_python=str(fake_py), profile_dir=str(tmp_path / "prof"))
    ctrl._ensure_started()
    assert popen_kwargs["stderr"] == subprocess.DEVNULL
    ctrl._terminate_proc()
    assert fake_proc.killed is True
    assert len(fake_proc.waits) == 2

    # canvases.read live_browser.status is gated to local first-party UI only
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3", artifact_store=store)
    c_bindings = {b.capability_id: b for b in build_canvas_application_service_bindings(authority)}
    for bad_ctx in (
        _remote_ctx(("canvases:read",)),
        _agent_ctx(("canvases:read",)),
        ApplicationServiceContext(
            "spoof",
            ApplicationPrincipal("first-party-ui:spoof", "http", ("canvases:read",), True, True),
        ),
    ):
        with pytest.raises(ApplicationServiceError) as forbidden:
            c_bindings["canvases.read"].handler(bad_ctx, {"action": "live_browser.status"})
        assert forbidden.value.status == 403
        assert forbidden.value.code == "canvases.forbidden"
    ui_status = c_bindings["canvases.read"].handler(
        _local_ui_ctx(("canvases:read",)), {"action": "live_browser.status"}
    )
    assert "open" in ui_status


# ---------------------------------------------------------------------------
# 10. Core-06 HIGH-01: 4 connector write tools, invalid update_id, https OAuth URLs
# ---------------------------------------------------------------------------

def test_connector_write_tools_update_id_and_oauth_https_validation(tmp_path: Path) -> None:
    assert "publish_workspace_changes" in GITHUB_REPOSITORY_OPERATIONS

    gh_scoped_conn = {
        "policy": {
            "agent_access": {
                "principals": ["capsule/rocko"],
                "github_repositories": ["aivrar/AgentRocko"],
            }
        }
    }
    res_pub = scoped_arguments(
        gh_scoped_conn,
        ConnectorCaller("capsule/rocko"),
        "github",
        "publish_workspace_changes",
        "write",
        {"owner": "aivrar", "repo": "AgentRocko"},
    )
    assert res_pub["repo"] == "AgentRocko"

    gh_all_conn = {
        "policy": {
            "agent_access": {
                "principals": ["capsule/rocko"],
                "allow_all_repositories": True,
                "github_repositories": [],
            }
        }
    }
    for op in ("mark_notification_thread_read", "mark_notification_thread_done"):
        scoped_arguments(gh_scoped_conn, ConnectorCaller("first-party-ui:1", local_ui=True), "github", op, "write", {"thread_id": 1})
        with pytest.raises(ConnectorPolicyError):
            scoped_arguments(gh_all_conn, ConnectorCaller("capsule/rocko"), "github", op, "write", {"thread_id": 1})
        with pytest.raises(ConnectorPolicyError):
            scoped_arguments(gh_scoped_conn, ConnectorCaller("capsule/rocko"), "github", op, "write", {"thread_id": 1})

    tg_open_conn = {"policy": {"agent_access": {"principals": ["capsule/rocko"], "telegram_chats": []}}}
    tg_scoped_conn = {"policy": {"agent_access": {"principals": ["capsule/rocko"], "telegram_chats": ["@allowed"]}}}
    scoped_arguments(tg_open_conn, ConnectorCaller("first-party-ui:1", local_ui=True), "telegram", "ack_updates_through", "write", {"update_id": 5})
    scoped_arguments(tg_scoped_conn, ConnectorCaller("first-party-ui:1", local_ui=True), "telegram", "ack_updates_through", "write", {"update_id": 5})
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(tg_open_conn, ConnectorCaller("capsule/rocko"), "telegram", "ack_updates_through", "write", {"update_id": 5})
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(tg_scoped_conn, ConnectorCaller("capsule/rocko"), "telegram", "ack_updates_through", "write", {"update_id": 5})

    # Telegram invalid update_id raises ConnectorError cleanly (not uncaught TypeError/ValueError)
    tg = TelegramBotAdapter()
    for bad_uid in (None, "abc", True, -1):
        with pytest.raises(ConnectorError):
            tg.execute("ack_updates_through", "tok", {"update_id": bad_uid})

    # Non-https OAuth verification_uri rejected by both GitHubAdapter and ConnectorManager
    class _BadOAuthGitHub(GitHubAdapter):
        def begin_device_flow(self, client_id: str) -> dict:
            return {
                "device_code": "dc",
                "user_code": "uc",
                "verification_uri": "javascript:alert(1)",
                "expires_in": 600,
            }

    store = ConnectorStore(tmp_path / "connectors.sqlite3")
    secrets_map: dict[str, str] = {}
    mgr = ConnectorManager(
        store,
        get_secret=secrets_map.get,
        set_secret=secrets_map.__setitem__,
        delete_secret=lambda k: secrets_map.pop(k, None) is not None,
        oauth_redirect_uri="http://127.0.0.1:10190/oauth/callback",
        adapters={"github": _BadOAuthGitHub()},
    )
    try:
        mgr.configure_provider("github", "client-123")
        with pytest.raises(ConnectorAuthError):
            mgr.begin_authorization("github")
    finally:
        mgr.close()


# ---------------------------------------------------------------------------
# 11. Apps-06 F-02 / Core-06 HIGH-09: rocko-app-manager builder & UI parity
# ---------------------------------------------------------------------------

def test_bundled_rocko_app_manager_builder_fixes_and_index_constraints() -> None:
    app_dir = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "agent_rocko"
        / "bundled_apps"
        / "rocko-app-manager"
    )
    ui_dir = app_dir / "ui"
    manifest = json.loads((app_dir / "rocko-app.json").read_text(encoding="utf-8"))
    html_text = (ui_dir / "index.html").read_text(encoding="utf-8")
    js_text = (ui_dir / "app.js").read_text(encoding="utf-8")

    assert 'id="b-name"' in html_text and 'maxlength="80"' in html_text
    assert 'value="3.13.2"' in html_text
    assert 'id="note-input" maxlength="4000"' in html_text
    assert 'id="b-notes" maxlength="2000"' in html_text
    assert f"v{manifest['version']}" in html_text
    assert "./styles.css" in html_text and (ui_dir / "styles.css").is_file()

    assert "perms.slice(0, 3)" not in js_text
    assert 'kind: "wrapped"' in js_text
    assert "isolate && components.length > 0" in js_text
    assert "tier === 2 && !reqs.length && !isolate" in js_text
    assert "reset_workspace_state" in js_text
