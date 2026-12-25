"""Regression tests covering Opus 5.6 full code audit remediations."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from agent_rocko.browser_control import BrowserNavigationPolicy, BrowserNavigationRejected
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_hub_download_worker import _download_once
from agent_rocko.resource_governed_native_process import (
    MAX_NATIVE_PROCESS_ARGUMENTS,
    MAX_VME_NATIVE_PROCESS_ARGUMENTS,
    _command,
)
from agent_rocko.rocko_apps_application_services import _strict_bool
from agent_rocko.rocko_apps_contracts import (
    RockoAppError,
    load_manifest_file,
    scan_distributable_files_for_secrets,
)
from agent_rocko.rocko_apps_host import (
    RockoAppsHost,
    _extract_inner_tool_failure,
    build_resource_broker_gpu_hooks,
)
from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime


def test_app17_strict_bool_parsing() -> None:
    assert _strict_bool(True, "flag", default=False) is True
    assert _strict_bool(False, "flag", default=True) is False
    assert _strict_bool(None, "flag", default=True) is True
    assert _strict_bool(None, "flag", default=False) is False
    for bad in ("false", "true", "0", 1, []):
        with pytest.raises(RockoAppError):
            _strict_bool(bad, "flag", default=False)


def test_app18_secret_scanner_flags_hf_google_and_env_files() -> None:
    findings = scan_distributable_files_for_secrets(
        [
            (".env", b"SECRET=1"),
            ("sub/.env.local", b"FOO=bar"),
            (
                "config.py",
                b"HF = 'hf_abcdefghijklmnopqrstuvwxyz123456'\n"
                b"G = 'AIzaSyD-0123456789abcdefghijklmnopqrstuvwx'\n",
            ),
        ]
    )
    kinds = {f["kind"] for f in findings}
    assert "dotenv_file" in kinds
    assert "huggingface_token" in kinds
    assert "google_api_key" in kinds


def test_app1_gpu_hooks_discover_real_broker_snapshot() -> None:
    admitted_requests: list[object] = []
    released_leases: list[dict[str, object]] = []

    class _FakeReceipt:
        def __init__(self, lease_id: str, fencing_token: int) -> None:
            self.lease_id = lease_id
            self.fencing_token = fencing_token

    class _FakeDecision:
        def __init__(self, receipt: _FakeReceipt) -> None:
            self.admitted = True
            self.receipt = receipt
            self.reason = None

    class _ProductionShapedBroker:
        def snapshot(self) -> dict[str, object]:
            return {
                "budget": {
                    "total": {
                        "vram_bytes_by_device": {"GPU-0": 24 * 1024 * 1024 * 1024}
                    }
                },
                "active_leases": [
                    {
                        "status": "active",
                        "requested": {
                            "vram_bytes_by_device": {"GPU-0": 4 * 1024 * 1024 * 1024}
                        },
                    }
                ],
            }

        def admit(self, request: object, *, now_ns: int) -> _FakeDecision:
            admitted_requests.append(request)
            return _FakeDecision(_FakeReceipt("lease-gpu-1", 7))

        def release(self, **kwargs: object) -> None:
            released_leases.append(dict(kwargs))

    hooks = build_resource_broker_gpu_hooks(_ProductionShapedBroker())
    assert hooks is not None
    acquire, release = hooks
    lease = acquire("rocko-lora-studio", "job-1", 8192, None)
    assert lease["broker_lease_id"] == "lease-gpu-1"
    assert lease["device"] == "GPU-0"
    assert len(admitted_requests) == 1
    release(lease["lease_id"])
    assert len(released_leases) == 1
    assert released_leases[0]["lease_id"] == "lease-gpu-1"
    assert released_leases[0]["fencing_token"] == 7


def test_app2_inner_tool_failure_detection() -> None:
    assert _extract_inner_tool_failure({"ok": True, "x": 1}) is None
    err = _extract_inner_tool_failure(
        {"ok": False, "error": {"code": "talk.failed", "message": "GPU missing"}}
    )
    assert err is not None
    assert "talk.failed" in err
    assert "GPU missing" in err


def test_app20_publish_preview_defaults_private(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps")
    host.scaffold_app(app_id="my-private-app", name="My Private App", tier=0)
    preview = host.publish_preview(app_id="my-private-app")
    assert preview["visibility"] == "private"


def test_app5_corrupt_install_receipt_fails_closed(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps")
    host.scaffold_app(app_id="corrupt-app", name="Corrupt App", tier=0)
    receipt = tmp_path / "apps" / "corrupt-app" / ".rocko" / "install.json"
    receipt.write_text("{not valid json", encoding="utf-8")
    listing = host.list_apps()
    entry = next(a for a in listing["apps"] if a["app_id"] == "corrupt-app")
    assert entry["enabled"] is False
    assert entry["status"] == "disabled"


def test_sec2_unrestricted_browser_always_blocks_control_plane() -> None:
    policy = BrowserNavigationPolicy(
        (),
        resolver=lambda host, _port: ("127.0.0.1",) if host in {"localhost", "127.0.0.1"} else ("93.184.216.34",),
        allow_unrestricted=True,
    )
    assert policy.validate("http://127.0.0.1:8080/preview", policy="unrestricted").origin == "http://127.0.0.1:8080"
    for blocked in (
        "http://127.0.0.1:10190/",
        "http://localhost:10190/api/health",
        "ws://127.0.0.1:10190/ws",
    ):
        with pytest.raises(BrowserNavigationRejected):
            policy.validate(blocked, policy="unrestricted")
    with pytest.raises(BrowserNavigationRejected):
        policy.connection_addresses("127.0.0.1", 10190, "unrestricted")


def test_vme1_argument_limit_allows_large_vme_timelines() -> None:
    import sys

    assert MAX_NATIVE_PROCESS_ARGUMENTS == 128
    assert MAX_VME_NATIVE_PROCESS_ARGUMENTS >= 512
    with pytest.raises(ValueError):
        _command([sys.executable] + ["-V"] * 128)
    cmd = _command([sys.executable] + ["-V"] * 219, max_arguments=MAX_VME_NATIVE_PROCESS_ARGUMENTS)
    assert len(cmd) == 220


def test_vme4_read_log_tail_extracts_bounded_stderr(tmp_path: Path) -> None:
    log_file = tmp_path / "ffmpeg.log"
    log_file.write_text("line\n" * 500 + "Error initializing filtergraph: bad arg\n", encoding="utf-8")
    tail = VmeProjectRenderRuntime._read_log_tail(log_file, max_chars=200)
    assert tail is not None
    assert len(tail) <= 200
    assert "Error initializing filtergraph: bad arg" in tail


def test_db1_corrupt_branch_db_is_isolated(tmp_path: Path) -> None:
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    branch_dir = store._branch_root()
    branch_dir.mkdir(parents=True, exist_ok=True)
    bad_branch = branch_dir / "branch-corrupt.sqlite3"
    bad_branch.write_bytes(b"not a valid sqlite database header at all")
    store.bind_stream_branch("workflow:wf-corrupt", "corrupt")
    # Also map the corrupt file path if branch files use hashed names
    mapped = store._mapped_branch_files()
    if "corrupt" in mapped:
        (branch_dir / mapped["corrupt"]).write_bytes(b"not a valid sqlite database")
    stores = store._all_stores()
    assert store in stores


def test_eng6_completed_part_file_promotes_without_416(tmp_path: Path) -> None:
    payload = b"hello model weights" * 100
    expected_sha = hashlib.sha256(payload).hexdigest()
    dest = tmp_path / "weights.bin"
    part = tmp_path / "weights.bin.part"
    part.write_bytes(payload)

    size, digest = _download_once(
        "https://huggingface.co/org/repo/resolve/main/weights.bin",
        dest,
        expected_size=len(payload),
        expected_sha256=expected_sha,
        maximum_bytes=len(payload) + 1024,
        token=None,
        deadline=None,
    )
    assert size == len(payload)
    assert digest == expected_sha
    assert dest.read_bytes() == payload
    assert not part.exists()


def test_bundled_app_manager_manifest_and_component_ids() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    mgr_dir = repo_root / "src" / "agent_rocko" / "bundled_apps" / "rocko-app-manager"
    manifest = load_manifest_file(mgr_dir / "rocko-app.json")
    assert manifest.app_id == "rocko-app-manager"
    html = (mgr_dir / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'value="tts.core"' in html
    assert 'value="omni.comfyui"' in html
    assert 'value="tts"' not in html


def test_sandboxed_canvas_app_assets_allow_opaque_null_origin_not_external() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src = (repo_root / "src" / "agent_rocko" / "served_ui.py").read_text(encoding="utf-8")
    assert '("Cross-Origin-Resource-Policy", "cross-origin")' in src
    assert 'if req_origin == "null":' in src
    assert '("Access-Control-Allow-Origin", "null")' in src
    assert "if fetch_dest == \"document\":" in src


def test_linux_start_sh_accepts_antigravity_cli_transport() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    start_sh = (repo_root / "packaging" / "linux" / "start.sh").read_text(encoding="utf-8")
    assert 'antigravity_cli) worker_provider_id="google.antigravity-cli" ;;' in start_sh
    assert 'antigravity_cli) reviewer_provider_id="google.antigravity-cli" ;;' in start_sh
