"""Comprehensive tests for Rocko Apps v1: manifest, 3-tier venv, host, API, CSP, and flagship app."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tarfile
import urllib.request

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.connectors.providers import GitHubAdapter
from agent_rocko.harness_retention_preview import ABOUT, FOLDERS
from agent_rocko.rocko_apps_application_services import (
    build_rocko_apps_application_service_bindings,
)
from agent_rocko.rocko_apps_contracts import (
    RockoAppError,
    extract_safe_archive,
    parse_github_app_url,
    parse_strict_json_bytes,
    scan_distributable_files_for_secrets,
    validate_manifest_dict,
)
from agent_rocko.rocko_apps_host import RockoAppsHost
from agent_rocko.rocko_apps_venv import RockoAppsRuntimeResolver
from agent_rocko.served_ui import _UI_ASSET_SPECS, _UI_RESPONSE_HEADERS, make_server


def _tier0_manifest(app_id: str = "pad-lite") -> dict:
    return {
        "schema_version": 1,
        "app_id": app_id,
        "name": "Pad Lite",
        "version": "1.0.0",
        "tier": 0,
        "uses_rocko_components": [],
        "isolate_from_shared": False,
        "ui": {"entrypoint": "ui/index.html"},
        "permissions": ["data.read", "data.write"],
        "tools": [
            {
                "name": "read_state",
                "description": "Read pad state",
                "handler": "state.get",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["data.read"],
            }
        ],
        "source": {"kind": "local"},
    }


def test_manifest_validation_all_tiers_and_rejections() -> None:
    m0 = validate_manifest_dict(_tier0_manifest())
    assert m0.tier == 0 and m0.python is None

    # Duplicate keys rejected
    with pytest.raises(RockoAppError):
        parse_strict_json_bytes(b'{"a":1,"a":2}')

    # Tier 0 cannot declare python
    bad = _tier0_manifest()
    bad["python"] = {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []}
    with pytest.raises(RockoAppError):
        validate_manifest_dict(bad)

    # Tool permission escalation rejected
    bad_perm = _tier0_manifest()
    bad_perm["permissions"] = []
    with pytest.raises(RockoAppError):
        validate_manifest_dict(bad_perm)

    # Tier 1 valid
    m1 = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "voice-pad",
            "name": "Voice Pad",
            "version": "1.0.0",
            "tier": 1,
            "uses_rocko_components": ["omni.moshi"],
            "isolate_from_shared": False,
            "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []},
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["component.use"],
            "tools": [
                {
                    "name": "ready",
                    "description": "Check voice",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["component.use"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    assert m1.tier == 1

    # Tier 2 isolated requires empty uses_rocko_components
    with pytest.raises(RockoAppError):
        validate_manifest_dict(
            {
                "schema_version": 1,
                "app_id": "bad-iso",
                "name": "Bad Iso",
                "version": "1.0.0",
                "tier": 2,
                "uses_rocko_components": ["omni.moshi"],
                "isolate_from_shared": True,
                "python": {
                    "version": "3.14.7",
                    "entrypoint": "src/main.py",
                    "requirements": ["colorama==0.4.6"],
                },
                "ui": {"entrypoint": "ui/index.html"},
                "permissions": ["component.use"],
                "tools": [
                    {
                        "name": "run",
                        "description": "Run",
                        "handler": "python",
                        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "permissions": ["component.use"],
                    }
                ],
                "source": {"kind": "local"},
            }
        )


def test_github_url_parser_and_safe_archive_extraction(tmp_path: Path) -> None:
    assert parse_github_app_url("https://github.com/aivrar/my-app") == ("aivrar", "my-app", None)
    assert parse_github_app_url("https://github.com/aivrar/my-app/tree/main") == (
        "aivrar",
        "my-app",
        "main",
    )
    for bad_url in (
        "http://github.com/aivrar/my-app",
        "https://user:pass@github.com/aivrar/my-app",
        "https://github.com/aivrar/my-app.git",
        "https://evil.example/aivrar/my-app",
    ):
        with pytest.raises(RockoAppError):
            parse_github_app_url(bad_url)

    # Safe tar.gz with GitHub single top-level wrapper folder
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("repo-deadbeef/rocko-app.json")
        data = b'{"ok":true}'
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    out = tmp_path / "ok"
    stats = extract_safe_archive(buf.getvalue(), out, kind="tar.gz")
    assert stats["files"] == 1
    assert (out / "rocko-app.json").read_bytes() == data

    # Reject symlink inside tar.gz
    bad_buf = io.BytesIO()
    with tarfile.open(fileobj=bad_buf, mode="w:gz") as tf:
        sym = tarfile.TarInfo("repo-abc/evil")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)
    with pytest.raises(RockoAppError):
        extract_safe_archive(bad_buf.getvalue(), tmp_path / "bad_sym", kind="tar.gz")

    # Reject private directory inside tar.gz
    priv_buf = io.BytesIO()
    with tarfile.open(fileobj=priv_buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("repo-abc/.venv/pwn.py")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(RockoAppError):
        extract_safe_archive(priv_buf.getvalue(), tmp_path / "bad_priv", kind="tar.gz")


def test_three_tier_venv_resolver_sharing_and_isolation(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    (state_root / "components").mkdir(parents=True)
    (state_root / "components" / "installed-state.json").write_text(
        json.dumps({"components": {"omni.core": {"status": "installed", "version": "1.0.0"}}}),
        encoding="utf-8",
    )
    shared_site = tmp_path / "shared_site"
    shared_site.mkdir()
    # Fake installed distribution in shared_site to prove Tier 2 reuses it without duplicating
    dist_info = shared_site / "demo_shared-2.0.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: demo-shared\nVersion: 2.0.0\n", encoding="utf-8")

    pip_calls: list[tuple[list[str], dict[str, str]]] = []
    resolver = RockoAppsRuntimeResolver(
        state_root=state_root,
        shared_site_paths=(str(shared_site),),
        pip_runner=lambda cmd, env: pip_calls.append((cmd, env)),
    )

    # Tier 1 with one installed + one missing component
    m1 = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "t1-demo",
            "name": "T1 Demo",
            "version": "1.0.0",
            "tier": 1,
            "uses_rocko_components": ["omni.core", "omni.moshi"],
            "isolate_from_shared": False,
            "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []},
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["component.use"],
            "tools": [
                {
                    "name": "ping",
                    "description": "Ping",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["component.use"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    app1 = tmp_path / "apps" / "t1-demo"
    lock1 = resolver.provision_runtime(app1, m1)
    assert lock1["venv_created"] is False
    assert not (app1 / ".venv").exists()
    assert len(lock1["installed_components"]) == 1
    assert [c["component_id"] for c in lock1["missing_components"]] == ["omni.moshi"]
    assert str(shared_site.resolve()) in (app1 / ".rocko" / "shared.pth").read_text(encoding="utf-8")

    # Tier 2 overlay reuses demo-shared==2.0.0 and installs only extra-only==1.0.0
    m2 = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "t2-demo",
            "name": "T2 Demo",
            "version": "1.0.0",
            "tier": 2,
            "uses_rocko_components": ["omni.core"],
            "isolate_from_shared": False,
            "python": {
                "version": "3.14.7",
                "entrypoint": "src/main.py",
                "requirements": ["demo-shared==2.0.0", "extra-only==1.0.0"],
            },
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["component.use"],
            "tools": [
                {
                    "name": "run",
                    "description": "Run",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["component.use"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    app2 = tmp_path / "apps" / "t2-demo"
    lock2 = resolver.provision_runtime(app2, m2, install_packages=True)
    assert lock2["reused_requirements"] == ["demo-shared==2.0.0"]
    assert lock2["overlay_requirements"] == ["extra-only==1.0.0"]
    assert len(pip_calls) == 1
    assert "extra-only==1.0.0" in pip_calls[0][0]
    assert "demo-shared==2.0.0" not in pip_calls[0][0]
    # Verify TEMP/TMP/PIP_CACHE_DIR are pinned inside app2/.rocko/cache (never C:)
    assert str((app2 / ".rocko" / "cache")) in pip_calls[0][1]["PIP_CACHE_DIR"]


def test_flagship_rocko_app_manager_end_to_end_codrive_and_clean_remove(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    shared_marker = state_root / "components" / "keep-me.txt"
    shared_marker.parent.mkdir(parents=True)
    shared_marker.write_text("shared", encoding="utf-8")

    host = RockoAppsHost(state_root / "apps", state_root=state_root, auto_seed_manager=True)
    listing = host.list_apps()
    assert any(a["app_id"] == "rocko-app-manager" for a in listing["apps"])

    # Human saves note via Canvas path
    r1 = host.invoke(
        app_id="rocko-app-manager",
        tool="save_workspace_state",
        arguments={"pinned_apps": ["rocko-app-manager", "my-daw"], "workspace_note": "Hello"},
        actor={"kind": "human", "id": "chris", "label": "You"},
        expected_revision=1,
    )
    assert r1["state_revision"] == 2
    assert r1["result"]["pinned_apps"] == ["rocko-app-manager", "my-daw"]

    # Master Rocko co-drives the same app
    r2 = host.invoke(
        app_id="rocko-app-manager",
        tool="save_workspace_state",
        arguments={"workspace_note": "Updated by Rocko"},
        actor={"kind": "agent", "id": "rocko", "label": "Rocko"},
        expected_revision=2,
    )
    assert r2["state_revision"] == 3
    assert r2["result"]["workspace_note"] == "Updated by Rocko"

    # Stale human click gets 409 apps.revision_conflict with latest state
    with pytest.raises(RockoAppError) as exc_info:
        host.invoke(
            app_id="rocko-app-manager",
            tool="save_workspace_state",
            arguments={"workspace_note": "Stale"},
            actor={"kind": "human", "id": "chris", "label": "You"},
            expected_revision=2,
        )
    assert exc_info.value.status == 409
    assert exc_info.value.code == "apps.revision_conflict"
    assert exc_info.value.details["current_revision"] == 3

    # Persist across fresh host reload
    host2 = RockoAppsHost(state_root / "apps", state_root=state_root, auto_seed_manager=False)
    detail = host2.get_app("rocko-app-manager")
    assert detail["state_revision"] == 3
    assert detail["state"]["workspace_note"] == "Updated by Rocko"
    assert detail["last_actor"]["label"] == "Rocko"

    # 1-click remove deletes app folder + SQLite and leaves shared components untouched
    removed = host2.remove(app_id="rocko-app-manager", expected_revision=1)
    assert removed["removed"] is True
    assert removed["shared_components_untouched"] is True
    assert not (state_root / "apps" / "rocko-app-manager").exists()
    assert shared_marker.read_text(encoding="utf-8") == "shared"


def test_python_app_subprocess_and_wrap_and_secret_scan(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=False)
    # Create a Tier 1/2-style python app via scaffold
    wrapped = host.wrap_github_repo(
        app_id="cool-daw",
        name="Cool DAW",
        repo_url="https://github.com/example/cool-daw",
        upstream_commit="a" * 40,
    )
    assert wrapped["app_id"] == "cool-daw"
    assert wrapped["source"]["kind"] == "wrapped"
    assert wrapped["source"]["upstream_repository"] == "example/cool-daw"

    # Secret scan blocks publish when a token is accidentally present
    (tmp_path / "apps" / "cool-daw" / "README.md").write_text(
        "token = ghp_1234567890abcdefghij1234567890\n", encoding="utf-8"
    )
    preview = host.publish_preview(app_id="cool-daw")
    assert preview["publish_blocked"] is True
    assert preview["secret_findings"][0]["kind"] == "github_token"
    with pytest.raises(RockoAppError) as exc_info:
        host.publish(app_id="cool-daw")
    assert exc_info.value.code == "apps.secret_detected"


def test_application_service_bindings_and_http_sandbox_headers(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=True)
    bindings = {b.capability_id: b for b in build_rocko_apps_application_service_bindings(host)}
    ctx = ApplicationServiceContext(
        "req-1",
        ApplicationPrincipal.internal("capsule/rocko", ("apps:read", "apps:manage")),
    )
    listed = bindings["apps.read"].handler(ctx, {})
    assert any(a["app_id"] == "rocko-app-manager" for a in listed["apps"])

    from types import MappingProxyType

    invoked = bindings["apps.actions"].handler(
        ctx,
        MappingProxyType(
            {
                "action": "invoke",
                "app_id": "rocko-app-manager",
                "tool": "save_workspace_state",
                "arguments": MappingProxyType(
                    {
                        "workspace_note": "From agent binding",
                        "bookmarks": (MappingProxyType({"repo": "aivrar/AgentRocko", "kind": "rocko-app"}),),
                    }
                ),
            }
        ),
    )
    assert invoked["actor"] == {"kind": "agent", "id": "rocko", "label": "Rocko"}
    assert invoked["state_revision"] == 2

    # Stale expected_revision translates cleanly to 409 ApplicationServiceError
    with pytest.raises(ApplicationServiceError) as err_info:
        bindings["apps.actions"].handler(
            ctx,
            {
                "action": "invoke",
                "app_id": "rocko-app-manager",
                "tool": "save_workspace_state",
                "arguments": {"workspace_note": "stale"},
                "expected_revision": 1,
            },
        )
    assert err_info.value.status == 409
    assert err_info.value.code == "apps.revision_conflict"

    # Both action="disable" and action="enable" (with explicit enabled flag) work cleanly.
    disabled = bindings["apps.actions"].handler(
        ctx,
        {"action": "disable", "app_id": "rocko-app-manager"},
    )
    assert disabled["enabled"] is False
    reenabled = bindings["apps.actions"].handler(
        ctx,
        {"action": "enable", "enabled": True, "app_id": "rocko-app-manager"},
    )
    assert reenabled["enabled"] is True

    # Static UI & retention registry contracts
    assert "/ui/apps-panel.js" in _UI_ASSET_SPECS
    assert "apps" in FOLDERS and "apps" in ABOUT
    header_map = dict(_UI_RESPONSE_HEADERS)
    assert "script-src 'self'" in header_map["Content-Security-Policy"]
    assert header_map["X-Frame-Options"] == "DENY"


def test_github_adapter_search_repositories() -> None:
    class _FakeApi:
        def request(self, method: str, url: str, headers: dict):
            assert method == "GET"
            assert "/search/repositories?" in url
            assert "topic%3Aagent-rocko-app" in url
            return (
                200,
                {
                    "total_count": 2,
                    "incomplete_results": False,
                    "items": [
                        {
                            "full_name": "aivrar/rocko-daw",
                            "description": "DAW app",
                            "html_url": "https://github.com/aivrar/rocko-daw",
                            "default_branch": "main",
                            "topics": ["agent-rocko-app", "audio"],
                            "stargazers_count": 42,
                            "license": {"spdx_id": "MIT"},
                            "updated_at": "2026-12-23T00:00:00Z",
                            "archived": False,
                        },
                        {
                            "full_name": "evil/escaped-query",
                            "description": "Missing topic",
                            "html_url": "https://github.com/evil/escaped-query",
                            "default_branch": "main",
                            "topics": ["other"],
                            "stargazers_count": 1,
                        },
                    ],
                },
                {"link": ""},
            )

    adapter = GitHubAdapter()
    adapter.api = _FakeApi()
    res = adapter.execute("search_repositories", "tok", {"topic": "agent-rocko-app", "query": "daw"})
    assert res["untrusted_external_content"] is True
    assert len(res["results"]) == 1
    assert res["results"][0]["full_name"] == "aivrar/rocko-daw"


def test_connector_github_publisher_creates_uploads_and_tags_topic(tmp_path: Path) -> None:
    from agent_rocko.rocko_apps_host import build_connector_github_publisher

    calls: list[tuple[str, dict]] = []

    class _FakeAdapter:
        def identity(self, _token: str) -> dict:
            return {"account_label": "aivrar", "metadata": {"login": "aivrar"}}

        def execute(self, operation: str, _token: str, args: dict) -> dict:
            calls.append((operation, dict(args)))
            if operation == "get_repository":
                return {"found": False}
            if operation == "create_repository":
                return {"repository": {"default_branch": "main", "html_url": "https://github.com/aivrar/rocko-app-manager"}}
            if operation == "create_or_update_file":
                return {"commit_sha": "a" * 40}
            if operation == "update_repository":
                return {"updated": True, "topics_updated": True}
            raise AssertionError(operation)

    class _FakeManager:
        def _select_connection(self, provider: str, _cid: str) -> dict:
            assert provider == "github"
            return {"id": "gh-1"}

        def _access_token(self, _conn: dict) -> str:
            return "tok"

        def _adapter(self, provider: str):
            assert provider == "github"
            return _FakeAdapter()

    host = RockoAppsHost(
        tmp_path / "apps",
        state_root=tmp_path,
        github_publisher=build_connector_github_publisher(_FakeManager()),
        auto_seed_manager=True,
    )
    receipt = host.publish(app_id="rocko-app-manager", repo_name="rocko-app-manager", visibility="public")
    assert receipt["published"] is True
    assert receipt["repository"] == "aivrar/rocko-app-manager"
    assert receipt["topics"] == ["agent-rocko-app"]
    ops = [op for op, _ in calls]
    assert "create_repository" in ops
    assert "create_or_update_file" in ops
    assert ops[-1] == "update_repository"
    assert calls[-1][1]["topics"] == ["agent-rocko-app"]


def test_background_jobs_concurrent_progress_gpu_lease_and_cancel(tmp_path: Path) -> None:
    import sys
    import time

    from agent_rocko.rocko_apps_host import build_resource_broker_gpu_hooks

    class _FakeBroker:
        def snapshot(self) -> dict:
            return {
                "gpus": [
                    {"id": "cuda:0", "vram_free_mb": 24000},
                    {"id": "cuda:1", "vram_free_mb": 9000},
                ]
            }

    acq, rel = build_resource_broker_gpu_hooks(_FakeBroker())
    acquired: list[dict] = []
    released: list[str] = []

    def _track_acq(app_id: str, job_id: str, min_vram_mb: int, pref: str | None) -> dict:
        rec = acq(app_id, job_id, min_vram_mb, pref)
        acquired.append(rec)
        return rec

    def _track_rel(lease_id: str) -> None:
        released.append(lease_id)
        rel(lease_id)

    host_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    src_app = tmp_path / "src_gpu_app"
    (src_app / "ui").mkdir(parents=True)
    (src_app / "src").mkdir(parents=True)
    (src_app / "ui" / "index.html").write_text("<html></html>", encoding="utf-8")
    (src_app / "src" / "main.py").write_text(
        "import os, time\n"
        "def invoke(tool, arguments, context):\n"
        "    if tool == 'sleep_job':\n"
        "        context['report_progress'](25, 'Running')\n"
        "        time.sleep(float(arguments.get('seconds', 0.2)))\n"
        "        context['report_progress'](90, 'Almost done')\n"
        "        return {\n"
        "            'gpu': context.get('gpu_device'),\n"
        "            'cuda_env': os.environ.get('CUDA_VISIBLE_DEVICES'),\n"
        "            'tag': arguments.get('tag', ''),\n"
        "        }\n"
        "    raise RuntimeError('unknown')\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "app_id": "gpu-trainer",
        "name": "GPU Trainer",
        "version": "0.1.0",
        "tier": 2,
        "uses_rocko_components": [],
        "isolate_from_shared": True,
        "python": {
            "version": host_ver,
            "entrypoint": "src/main.py",
            "requirements": ["demo-pkg==1.0.0"],
            "allow_source_builds": True,
        },
        "resources": {
            "gpu": True,
            "min_vram_mb": 16000,
            "max_timeout_seconds": 3600,
        },
        "ui": {"entrypoint": "ui/index.html"},
        "permissions": ["data.read", "data.write", "gpu.use"],
        "tools": [
            {
                "name": "sleep_job",
                "description": "Run a background GPU task.",
                "handler": "python",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "seconds": {"type": "number", "minimum": 0, "maximum": 30},
                        "tag": {"type": "string", "maxLength": 32},
                    },
                    "additionalProperties": False,
                },
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["gpu.use"],
            }
        ],
        "source": {"kind": "local"},
    }
    (src_app / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")

    host = RockoAppsHost(
        tmp_path / "apps",
        state_root=tmp_path,
        gpu_lease_acquire=_track_acq,
        gpu_lease_release=_track_rel,
    )
    plan = host.preflight(source_kind="local", local_path=str(src_app), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)

    # Start background job — should select cuda:0 (24 GiB > 16 GiB) and stream progress
    started = host.start_job(
        app_id="gpu-trainer",
        tool="sleep_job",
        arguments={"seconds": 0.15, "tag": "run-1"},
    )
    job_id = started["job"]["job_id"]
    assert started["job"]["gpu_device"] == "cuda:0"

    # Wait for completion
    deadline = time.time() + 10.0
    final = None
    while time.time() < deadline:
        info = host.get_job(app_id="gpu-trainer", job_id=job_id)["job"]
        if info["status"] in {"succeeded", "failed", "cancelled"}:
            final = info
            break
        time.sleep(0.05)
    assert final is not None and final["status"] == "succeeded", final
    assert final["result"]["gpu"] == "cuda:0"
    assert final["result"]["cuda_env"] == "0"
    assert final["progress_pct"] == 100.0
    assert len(acquired) == 1 and released == [acquired[0]["lease_id"]]

    # Requesting more VRAM than any GPU has must fail cleanly with 409 apps.gpu_unavailable
    with pytest.raises(RockoAppError) as vram_exc:
        host.start_job(
            app_id="gpu-trainer",
            tool="sleep_job",
            arguments={"seconds": 0.1},
            gpu_vram_mb=32000,
        )
    assert vram_exc.value.code == "apps.gpu_unavailable"
    assert vram_exc.value.status == 409

    # Cancel a long-running background job cleanly and verify GPU lease released
    long_start = host.start_job(
        app_id="gpu-trainer",
        tool="sleep_job",
        arguments={"seconds": 15.0, "tag": "cancel-me"},
        gpu_vram_mb=4000,
    )
    long_id = long_start["job"]["job_id"]
    time.sleep(0.15)
    cancelled = host.cancel_job(app_id="gpu-trainer", job_id=long_id)
    assert cancelled["cancelled"] is True
    assert cancelled["job"]["status"] == "cancelled"
    # Give worker thread a moment to run its finally block
    deadline = time.time() + 5.0
    while len(released) < 2 and time.time() < deadline:
        time.sleep(0.05)
    assert len(released) == 2


def test_per_app_python_version_isolates_shared_and_allows_source_builds(tmp_path: Path) -> None:
    import sys

    pip_calls: list[list[str]] = []
    resolver = RockoAppsRuntimeResolver(
        state_root=tmp_path,
        shared_site_paths=(str(tmp_path / "shared_site"),),
        pip_runner=lambda cmd, _env: pip_calls.append(cmd),
        python_resolver=lambda ver, _allow, _cache: (Path(sys.executable), ver, False),
    )
    manifest = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "py311-ml-app",
            "name": "Py311 ML App",
            "version": "0.1.0",
            "tier": 2,
            "uses_rocko_components": [],
            "isolate_from_shared": False,
            "python": {
                "version": "3.11.11",
                "entrypoint": "src/main.py",
                "requirements": ["basic-pitch==0.4.0"],
                "allow_source_builds": True,
            },
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["data.read", "data.write"],
            "tools": [
                {
                    "name": "run_convert",
                    "description": "Convert audio to MIDI.",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["data.read"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    app_dir = tmp_path / "apps" / "py311-ml-app"
    app_dir.mkdir(parents=True)
    lock = resolver.provision_runtime(app_dir, manifest, install_packages=True)
    assert lock["cross_python_isolated"] is True
    assert lock["isolate_from_shared"] is True
    assert lock["resolved_python_version"] == "3.11.11"
    assert lock["allow_source_builds"] is True
    assert lock["shared_paths"] == []
    assert not (app_dir / ".rocko" / "shared.pth").exists()
    assert len(pip_calls) == 1
    assert "--only-binary=:all:" not in pip_calls[0]


def test_gpu_resources_contract_validation() -> None:
    base = {
        "schema_version": 1,
        "app_id": "bad-gpu",
        "name": "Bad GPU",
        "version": "0.1.0",
        "tier": 2,
        "uses_rocko_components": [],
        "isolate_from_shared": True,
        "python": {
            "version": "3.14.0",
            "entrypoint": "src/main.py",
            "requirements": ["foo==1.0.0"],
        },
        "resources": {"gpu": True, "min_vram_mb": 4096},
        "ui": {"entrypoint": "ui/index.html"},
        "permissions": ["data.read"],
        "tools": [
            {
                "name": "run",
                "description": "Run",
                "handler": "python",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "permissions": ["data.read"],
            }
        ],
        "source": {"kind": "local"},
    }
    with pytest.raises(RockoAppError) as exc:
        validate_manifest_dict(base)
    assert "gpu.use" in exc.value.message


def test_discover_shared_site_paths_is_bounded_and_uses_selected_python_env(tmp_path: Path) -> None:
    """Shared site discovery must resolve selected.json in O(1) and never rglob cache trees."""
    comp_root = tmp_path / "components"
    py_env = comp_root / "runtime" / ".python-env" / "envabc123" / "lib"
    py_env.mkdir(parents=True)
    (comp_root / "runtime" / ".python-env" / "selected.json").write_text(
        json.dumps({"environment": "envabc123"}), encoding="utf-8"
    )
    # Plant a fake site-packages inside .python-env-cache that an unbounded rglob would hit
    cache_sp = comp_root / "runtime" / ".python-env-cache" / "wheels" / "site-packages"
    cache_sp.mkdir(parents=True)
    # Plant a legitimate component-local site-packages
    comp_sp = comp_root / "audio-pack" / "lib" / "python3.14" / "site-packages"
    comp_sp.mkdir(parents=True)

    (comp_root / "installed-state.json").write_text(
        json.dumps({"components": {"omni.ace-step": {"status": "installed", "version": "1.5"}}}),
        encoding="utf-8",
    )

    resolver = RockoAppsRuntimeResolver(state_root=tmp_path)
    paths = resolver._discover_shared_site_paths()
    assert str(py_env.resolve()) in paths
    assert str(comp_sp.resolve()) in paths
    assert str(cache_sp.resolve()) not in paths

    manifest = validate_manifest_dict(
        {
            "schema_version": 1,
            "app_id": "fast-list-app",
            "name": "Fast List App",
            "version": "0.1.0",
            "description": "Checks include_site_paths=False skips filesystem scan.",
            "tier": 1,
            "uses_rocko_components": ["omni.ace-step"],
            "isolate_from_shared": False,
            "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []},
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["component.use"],
            "tools": [
                {
                    "name": "ping",
                    "description": "Ping",
                    "handler": "python",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "output_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "permissions": ["component.use"],
                }
            ],
            "source": {"kind": "local"},
        }
    )
    res_fast = resolver.resolve_components(manifest, include_site_paths=False)
    assert len(res_fast.installed) == 1
    assert res_fast.missing == ()
    assert res_fast.shared_site_paths == ()

    res_full = resolver.resolve_components(manifest, include_site_paths=True)
    assert str(py_env.resolve()) in res_full.shared_site_paths


def test_app_gpu_broker_non_vram_refusal_reports_resources_unavailable():
    from types import SimpleNamespace
    from agent_rocko.rocko_apps_host import build_resource_broker_gpu_hooks

    class _FakeBroker:
        def snapshot(self):
            return {
                "gpus": [{"id": "cuda:0", "vram_total_mb": 24576, "vram_free_mb": 24000}],
                "active_leases": [],
            }

        def admit(self, req, *, now_ns=None):
            return SimpleNamespace(
                admitted=False,
                receipt=None,
                reason="insufficient_resources: cpu_millicores requested=250 available=30",
            )

    acquire, _release = build_resource_broker_gpu_hooks(_FakeBroker())
    with pytest.raises(RockoAppError) as exc:
        acquire("rocko-train-studio", "job-1", 1024, None)
    assert exc.value.code == "apps.resources_unavailable"
    assert exc.value.status == 409
    assert "cpu_millicores" in exc.value.message


def test_start_job_concurrent_burst_never_exceeds_max_concurrent_cap(tmp_path: Path, monkeypatch):
    import concurrent.futures
    import threading
    import time
    from agent_rocko import rocko_apps_host as rah

    host = RockoAppsHost(apps_root=tmp_path / "apps", state_root=tmp_path / "state")
    src = tmp_path / "burst-app"
    (src / "src").mkdir(parents=True)
    (src / "ui").mkdir(parents=True)
    (src / "ui" / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (src / "src" / "main.py").write_text(
        "import json, sys, time\n"
        "req = json.loads(sys.stdin.readline())\n"
        "time.sleep(0.4)\n"
        "sys.stdout.write(json.dumps({'ok': True, 'job': req.get('job_id')}) + '\\n')\n"
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )
    (src / "rocko-app.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "burst-app",
                "name": "Burst App",
                "version": "0.1.0",
                "description": "Concurrency cap regression test app.",
                "tier": 2,
                "uses_rocko_components": [],
                "isolate_from_shared": True,
                "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []},
                "ui": {"entrypoint": "ui/index.html"},
                "permissions": ["data.read", "data.write"],
                "tools": [
                    {
                        "name": "slow_job",
                        "description": "Slow background job",
                        "handler": "python",
                        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "output_schema": {"type": "object", "properties": {}, "additionalProperties": True},
                        "permissions": ["data.read", "data.write"],
                    }
                ],
                "source": {"kind": "local"},
            }
        ),
        encoding="utf-8",
    )
    plan = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)

    # Widen the old TOCTOU window between limit check and job row insertion.
    orig_create = rah._create_job_row
    peak_active = 0
    peak_lock = threading.Lock()

    def _slow_create(*args, **kwargs):
        nonlocal peak_active
        with host._jobs_lock:
            cur = len(host._active_jobs)
        with peak_lock:
            peak_active = max(peak_active, cur)
        time.sleep(0.05)
        return orig_create(*args, **kwargs)

    monkeypatch.setattr(rah, "_create_job_row", _slow_create)

    total_calls = rah.MAX_CONCURRENT_APP_JOBS + 8
    barrier = threading.Barrier(total_calls)

    def _fire(_idx: int):
        barrier.wait(timeout=5.0)
        try:
            res = host.start_job(app_id="burst-app", tool="slow_job", arguments={})
            return ("ok", res["job"]["job_id"])
        except RockoAppError as err:
            return ("err", err.code, err.status)

    with concurrent.futures.ThreadPoolExecutor(max_workers=total_calls) as ex:
        outcomes = list(ex.map(_fire, range(total_calls)))

    oks = [o for o in outcomes if o[0] == "ok"]
    errs = [o for o in outcomes if o[0] == "err"]
    assert len(oks) == rah.MAX_CONCURRENT_APP_JOBS
    assert len(errs) == 8
    assert all(code == "apps.busy" and status == 429 for _, code, status in errs)
    assert peak_active <= rah.MAX_CONCURRENT_APP_JOBS

    # Wait briefly for spawned jobs to finish cleanly so tmp_path cleanup has zero open handles.
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        with host._jobs_lock:
            if not host._active_jobs:
                break
        time.sleep(0.05)
    with host._jobs_lock:
        assert len(host._active_jobs) == 0


def test_start_job_releases_reserved_slot_on_gpu_lease_failure(tmp_path: Path):
    def _failing_acquire(*args, **kwargs):
        raise RockoAppError("apps.gpu_busy", "GPU busy", status=409)

    host = RockoAppsHost(
        apps_root=tmp_path / "apps",
        state_root=tmp_path / "state",
        gpu_lease_acquire=_failing_acquire,
    )
    src = tmp_path / "gpu-fail-app"
    (src / "src").mkdir(parents=True)
    (src / "ui").mkdir(parents=True)
    (src / "ui" / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (src / "src" / "main.py").write_text("import sys; sys.stdout.write('{\"ok\":true}\\n')\n", encoding="utf-8")
    (src / "rocko-app.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "gpu-fail-app",
                "name": "GPU Fail App",
                "version": "0.1.0",
                "description": "Tests slot rollback when GPU lease fails.",
                "tier": 2,
                "uses_rocko_components": [],
                "isolate_from_shared": True,
                "python": {"version": "3.14.7", "entrypoint": "src/main.py", "requirements": []},
                "resources": {"gpu": True, "min_vram_mb": 4096, "max_timeout_seconds": 60},
                "ui": {"entrypoint": "ui/index.html"},
                "permissions": ["data.read", "gpu.use"],
                "tools": [
                    {
                        "name": "run_gpu",
                        "description": "GPU job",
                        "handler": "python",
                        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "output_schema": {"type": "object", "properties": {}, "additionalProperties": True},
                        "permissions": ["data.read", "gpu.use"],
                    }
                ],
                "source": {"kind": "local"},
            }
        ),
        encoding="utf-8",
    )
    plan = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)

    with pytest.raises(RockoAppError) as exc:
        host.start_job(app_id="gpu-fail-app", tool="run_gpu", arguments={})
    assert exc.value.code == "apps.gpu_busy"
    with host._jobs_lock:
        assert len(host._active_jobs) == 0


def test_non_dict_arguments_rejected_for_invoke_and_start_job(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=True)
    bindings = {b.capability_id: b for b in build_rocko_apps_application_service_bindings(host)}
    ctx = ApplicationServiceContext(
        "req-bad-args",
        ApplicationPrincipal.internal("capsule/rocko", ("apps:read", "apps:manage")),
    )
    for bad_args in (["a"], "str", 123, True):
        with pytest.raises(ApplicationServiceError) as inv_err:
            bindings["apps.actions"].handler(
                ctx,
                {
                    "action": "invoke",
                    "app_id": "rocko-app-manager",
                    "tool": "save_workspace_state",
                    "arguments": bad_args,
                },
            )
        assert inv_err.value.code == "apps.invalid_request"
        assert inv_err.value.status == 400

        with pytest.raises(ApplicationServiceError) as job_err:
            bindings["apps.actions"].handler(
                ctx,
                {
                    "action": "start_job",
                    "app_id": "rocko-app-manager",
                    "tool": "save_workspace_state",
                    "arguments": bad_args,
                },
            )
        assert job_err.value.code == "apps.invalid_request"
        assert job_err.value.status == 400

    # Omitted or None arguments remain valid and default cleanly to {}
    ok_none = bindings["apps.actions"].handler(
        ctx,
        {
            "action": "invoke",
            "app_id": "rocko-app-manager",
            "tool": "get_workspace_state",
            "arguments": None,
        },
    )
    assert ok_none["ok"] is True


def test_scaffold_and_wrapped_app_save_state_schema_and_starter_js_parity(tmp_path: Path) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=False)

    host.scaffold_app(app_id="notes-scaffold", name="Notes Scaffold", tier=0)
    scaf_dir = tmp_path / "apps" / "notes-scaffold"
    scaf_manifest = json.loads((scaf_dir / "rocko-app.json").read_text(encoding="utf-8"))
    scaf_save = next(t for t in scaf_manifest["tools"] if t["name"] == "save_state")
    assert scaf_save["input_schema"]["properties"] == {}
    scaf_js = (scaf_dir / "ui" / "app.js").read_text(encoding="utf-8")
    assert 'tool: "save_state"' in scaf_js
    res_scaf = host.invoke(
        app_id="notes-scaffold",
        tool="save_state",
        arguments={"note": "hello scaffold"},
        expected_revision=1,
    )
    assert res_scaf["ok"] is True
    assert res_scaf["result"]["note"] == "hello scaffold"

    host.wrap_github_repo(
        app_id="notes-wrapped",
        name="Notes Wrapped",
        repo_url="https://github.com/example/notes-wrapped",
        upstream_commit="b" * 40,
    )
    wrap_dir = tmp_path / "apps" / "notes-wrapped"
    wrap_manifest = json.loads((wrap_dir / "rocko-app.json").read_text(encoding="utf-8"))
    wrap_save = next(t for t in wrap_manifest["tools"] if t["name"] == "save_wrapper_state")
    assert wrap_save["input_schema"]["properties"] == {}
    wrap_js = (wrap_dir / "ui" / "app.js").read_text(encoding="utf-8")
    assert 'tool: "save_wrapper_state"' in wrap_js
    res_wrap = host.invoke(
        app_id="notes-wrapped",
        tool="save_wrapper_state",
        arguments={"note": "hello wrapper"},
        expected_revision=1,
    )
    assert res_wrap["ok"] is True
    assert res_wrap["result"]["note"] == "hello wrapper"


def test_python_bootstrap_ctx_exposes_data_dir_workspace_dir_and_allowed_roots(tmp_path: Path) -> None:
    import sys

    state_root = tmp_path / "state"
    ws_dir = state_root / "workspaces"
    ws_dir.mkdir(parents=True)
    src = tmp_path / "ctx-probe-src"
    (src / "ui").mkdir(parents=True)
    (src / "src").mkdir(parents=True)
    (src / "ui" / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
    (src / "src" / "main.py").write_text(
        "def invoke(tool, arguments, context):\n"
        "    return {\n"
        "        'data_dir': context.get('data_dir'),\n"
        "        'workspace_dir': context.get('workspace_dir'),\n"
        "        'allowed_roots': context.get('allowed_roots'),\n"
        "        'db_path': context.get('db_path'),\n"
        "    }\n",
        encoding="utf-8",
    )
    host_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    (src / "rocko-app.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "ctx-probe",
                "name": "Context Probe",
                "version": "0.1.0",
                "tier": 2,
                "uses_rocko_components": [],
                "isolate_from_shared": True,
                "python": {"version": host_ver, "entrypoint": "src/main.py", "requirements": []},
                "ui": {"entrypoint": "ui/index.html"},
                "permissions": ["data.read"],
                "tools": [
                    {
                        "name": "inspect_ctx",
                        "description": "Inspect invocation context",
                        "handler": "python",
                        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "output_schema": {"type": "object", "properties": {}, "additionalProperties": True},
                        "permissions": ["data.read"],
                    }
                ],
                "source": {"kind": "local"},
            }
        ),
        encoding="utf-8",
    )

    host = RockoAppsHost(state_root / "apps", state_root=state_root, auto_seed_manager=False)
    plan = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)

    res = host.invoke(app_id="ctx-probe", tool="inspect_ctx", arguments={})
    expected_data_dir = str((state_root / "apps" / "ctx-probe" / "data").resolve())
    assert res["result"]["data_dir"] == expected_data_dir
    assert res["result"]["workspace_dir"] == expected_data_dir
    assert res["result"]["allowed_roots"] == [expected_data_dir, str(ws_dir.resolve())]


def test_update_and_keep_data_preserve_symlinks_in_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno
    import os
    import shutil
    from agent_rocko import rocko_apps_host as rah

    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=False)
    src = tmp_path / "sym-app-src"
    (src / "ui").mkdir(parents=True)
    (src / "ui" / "index.html").write_text("<!doctype html><html><body>v1</body></html>", encoding="utf-8")
    manifest = _tier0_manifest("sym-app")
    (src / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")

    plan1 = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    host.install(plan_id=plan1["plan_id"], principal_id="user", install_packages=False)

    runtime_dir = tmp_path / "apps" / "sym-app" / "data" / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    target_file = runtime_dir / "AppRun.real"
    target_file.write_text("binary", encoding="utf-8")
    symlink_path = runtime_dir / "AppRun"
    created_real_symlink = False
    try:
        os.symlink("AppRun.real", symlink_path)
        created_real_symlink = True
    except OSError:
        pass

    # Force EXDEV on os.replace(old_data, staged_data) so shutil.copytree fallback runs
    copytree_calls: list[dict] = []
    real_copytree = shutil.copytree
    real_replace = os.replace

    def _spy_copytree(s, d, *args, **kwargs):
        copytree_calls.append({"src": str(s), "dst": str(d), "symlinks": kwargs.get("symlinks")})
        return real_copytree(s, d, *args, **kwargs)

    def _exdev_on_data_replace(s, d):
        if Path(s).name == "data" and Path(d).name == "data":
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(s, d)

    monkeypatch.setattr(rah.shutil, "copytree", _spy_copytree)
    monkeypatch.setattr(rah.os, "replace", _exdev_on_data_replace)

    manifest["version"] = "1.1.0"
    (src / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    plan2 = host.preflight(source_kind="local", local_path=str(src), principal_id="user")
    updated = host.update(plan_id=plan2["plan_id"], principal_id="user", install_packages=False)
    assert updated["version"] == "1.1.0"
    assert any(c["symlinks"] is True for c in copytree_calls)
    if created_real_symlink:
        assert (tmp_path / "apps" / "sym-app" / "data" / "runtime" / "AppRun").is_symlink()

    copytree_calls.clear()
    removed = host.remove(app_id="sym-app", keep_data=True)
    assert removed["removed"] is True
    assert any(c["symlinks"] is True for c in copytree_calls)
    if created_real_symlink:
        assert (Path(removed["preserved_data_path"]) / "runtime" / "AppRun").is_symlink()


def test_start_job_marks_db_row_failed_on_launch_setup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, auto_seed_manager=False)
    host.scaffold_app(app_id="launch-fail-app", name="Launch Fail", tier=2, isolate_from_shared=True)

    def _boom(*args, **kwargs):
        raise RockoAppError("apps.launch_broken", "Simulated launch failure", status=500)

    monkeypatch.setattr(host.resolver, "build_python_launch", _boom)

    with pytest.raises(RockoAppError) as exc:
        host.start_job(app_id="launch-fail-app", tool="run_action", arguments={"payload": "hi"})
    assert exc.value.code == "apps.launch_broken"

    jobs = host.list_jobs(app_id="launch-fail-app")["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["error"]["code"] == "apps.launch_broken"
    with host._jobs_lock:
        assert len(host._active_jobs) == 0


def test_terminate_pid_group_posix_always_sigkills_even_after_leader_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import signal as _sig
    from agent_rocko import rocko_apps_host as rah

    sent_signals: list[tuple[int, int]] = []
    monkeypatch.setattr(rah.os, "name", "posix")
    monkeypatch.setattr(rah.os, "getpgrp", lambda: 100, raising=False)
    monkeypatch.setattr(
        rah.os,
        "getpgid",
        lambda _pid: (_ for _ in ()).throw(ProcessLookupError("leader gone")),
        raising=False,
    )

    def _fake_killpg(pgid: int, sig: int) -> None:
        sent_signals.append((pgid, sig))
        if sig == 0:
            raise ProcessLookupError("no members left")

    monkeypatch.setattr(rah.os, "killpg", _fake_killpg, raising=False)
    sigkill = getattr(_sig, "SIGKILL", 9)
    monkeypatch.setattr(rah.signal, "SIGKILL", sigkill, raising=False)

    rah._terminate_pid_group(4242, wait_proc=None, grace_s=0.1)
    assert (4242, _sig.SIGTERM) in sent_signals
    assert (4242, sigkill) in sent_signals



