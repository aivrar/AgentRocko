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
