"""Unit and security tests for Rocko Apps -> ProductArtifactStore CAS promotion."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import MappingProxyType

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.rocko_apps_application_services import (
    build_rocko_apps_application_service_bindings,
)
from agent_rocko.rocko_apps_contracts import RockoAppError
from agent_rocko import rocko_apps_host
from agent_rocko.rocko_apps_host import RockoAppsHost


def _install_demo_app(host: RockoAppsHost, tmp_path: Path, app_id: str = "demo-studio") -> Path:
    src_dir = tmp_path / f"src_{app_id}"
    (src_dir / "ui").mkdir(parents=True, exist_ok=True)
    (src_dir / "ui" / "index.html").write_text("<html><body>Demo</body></html>", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "app_id": app_id,
        "name": "Demo Studio",
        "version": "1.0.0",
        "tier": 0,
        "uses_rocko_components": [],
        "isolate_from_shared": False,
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
    (src_dir / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    plan = host.preflight(source_kind="local", local_path=str(src_dir), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)
    app_dir = host.apps_root / app_id
    (app_dir / "data").mkdir(parents=True, exist_ok=True)
    return app_dir


def _try_symlink(target: Path, link_path: Path, *, target_is_directory: bool = False) -> bool:
    try:
        os.symlink(target, link_path, target_is_directory=target_is_directory)
        return True
    except OSError:
        return False


def test_promote_artifact_valid_and_media_type_inference_and_idempotency(tmp_path: Path) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(
        tmp_path / "apps",
        state_root=tmp_path,
        artifact_store=store,
        auto_seed_manager=False,
    )
    app_dir = _install_demo_app(host, tmp_path, "motion-demo")

    mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42DEMO_VIDEO_BYTES"
    mp4_path = app_dir / "data" / "renders" / "job-1" / "launch.mp4"
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    mp4_path.write_bytes(mp4_bytes)

    first = host.promote_artifact(
        "motion-demo",
        "data/renders/job-1/launch.mp4",
        title="Launch Trailer",
        description="Rendered in Motion Studio",
        operation_id="op-render-001",
    )
    expected_id = f"sha256:{hashlib.sha256(mp4_bytes).hexdigest()}"
    assert first == {
        "ok": True,
        "app_id": "motion-demo",
        "relative_path": "data/renders/job-1/launch.mp4",
        "artifact_id": expected_id,
        "created": True,
        "media_type": "video/mp4",
        "size_bytes": len(mp4_bytes),
        "producer": "rocko-app:motion-demo",
    }

    manifest = store.verify(expected_id)
    assert manifest.producer == "rocko-app:motion-demo"
    assert manifest.operation_id == "op-render-001"
    assert manifest.metadata["filename"] == "launch.mp4"
    assert manifest.metadata["app_id"] == "motion-demo"
    assert manifest.metadata["relative_path"] == "data/renders/job-1/launch.mp4"
    assert manifest.metadata["title"] == "Launch Trailer"
    assert manifest.metadata["description"] == "Rendered in Motion Studio"

    # Idempotent re-promotion with identical metadata returns created=False
    second = host.promote_artifact(
        "motion-demo",
        "data/renders/job-1/launch.mp4",
        title="Launch Trailer",
        description="Rendered in Motion Studio",
        operation_id="op-render-001",
    )
    assert second["ok"] is True
    assert second["artifact_id"] == expected_id
    assert second["created"] is False

    # Re-promotion of identical bytes with different metadata/operation_id still verifies & reuses CAS blob
    third = host.promote_artifact(
        "motion-demo",
        "data/renders/job-1/launch.mp4",
        title="Renamed Title",
        operation_id="op-render-002",
    )
    assert third["ok"] is True
    assert third["artifact_id"] == expected_id
    assert third["created"] is False

    # Verify extension inference matrix + explicit override + unknown fallback
    samples = [
        ("clip.mov", b"mov-bytes", None, "video/quicktime"),
        ("clip.webm", b"webm-bytes", None, "video/webm"),
        ("audio.wav", b"wav-bytes", None, "audio/wav"),
        ("audio.mp3", b"mp3-bytes", None, "audio/mpeg"),
        ("audio.flac", b"flac-bytes", None, "audio/flac"),
        ("still.png", b"png-bytes", None, "image/png"),
        ("photo.jpeg", b"jpeg-bytes", None, "image/jpeg"),
        ("thumb.webp", b"webp-bytes", None, "image/webp"),
        ("mesh.glb", b"glb-bytes", None, "model/gltf-binary"),
        ("mesh.gltf", b"gltf-bytes", None, "model/gltf+json"),
        ("mesh.obj", b"obj-bytes", None, "model/obj"),
        ("mesh.stl", b"stl-bytes", None, "model/stl"),
        ("meta.json", b'{"v":1}', None, "application/json"),
        ("blob.bin", b"raw-bytes", None, "application/octet-stream"),
        ("custom.dat", b"custom-bytes", "application/x-rocko-custom", "application/x-rocko-custom"),
    ]
    for filename, payload, explicit_mt, expected_mt in samples:
        target = app_dir / "data" / filename
        target.write_bytes(payload)
        res = host.promote_artifact("motion-demo", f"data/{filename}", media_type=explicit_mt)
        assert res["ok"] is True
        assert res["created"] is True
        assert res["media_type"] == expected_mt
        assert res["size_bytes"] == len(payload)


def test_promote_artifact_rejects_traversal_outside_data_absolute_nul_and_dir(tmp_path: Path) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=store)
    app_dir = _install_demo_app(host, tmp_path, "sec-app")
    (app_dir / "data" / "subdir").mkdir(parents=True, exist_ok=True)
    (app_dir / "data" / "good.png").write_bytes(b"pngdata")

    # Outside data/
    for outside in ("rocko-app.json", "ui/index.html", ".rocko/install.json", "data"):
        with pytest.raises(RockoAppError) as exc:
            host.promote_artifact("sec-app", outside)
        assert exc.value.code == "apps.forbidden"
        assert exc.value.status == 403

    # Path traversal, absolute paths, backslashes, NUL bytes, drive prefix
    bad_paths = [
        "data/../rocko-app.json",
        "../sec-app/data/good.png",
        "data/subdir/../../ui/index.html",
        "/etc/passwd",
        "C:/Windows/win.ini",
        r"data\good.png",
        "data/good.png\x00.mp4",
        "data/./good.png",
        "data//good.png",
        "data/",
        "",
    ]
    for bad in bad_paths:
        with pytest.raises(RockoAppError) as exc:
            host.promote_artifact("sec-app", bad)
        assert exc.value.status in (400, 403)

    # Directory inside data/ rejected
    with pytest.raises(RockoAppError) as dir_exc:
        host.promote_artifact("sec-app", "data/subdir")
    assert dir_exc.value.code == "apps.invalid_request"
    assert dir_exc.value.status == 400

    # Non-existent file rejected with 404
    with pytest.raises(RockoAppError) as nf_exc:
        host.promote_artifact("sec-app", "data/missing.mp4")
    assert nf_exc.value.code == "apps.not_found"
    assert nf_exc.value.status == 404


def test_promote_artifact_rejects_symlinks_anywhere_in_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=store)
    app_dir = _install_demo_app(host, tmp_path, "sym-app")

    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("top-secret", encoding="utf-8")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "leak.png").write_bytes(b"leak")

    leaf_link = app_dir / "data" / "leaf_link.txt"
    dir_link = app_dir / "data" / "dir_link"

    if _try_symlink(outside_file, leaf_link) and _try_symlink(outside_dir, dir_link, target_is_directory=True):
        with pytest.raises(RockoAppError) as exc1:
            host.promote_artifact("sym-app", "data/leaf_link.txt")
        assert exc1.value.code == "apps.forbidden"
        assert exc1.value.status == 403

        with pytest.raises(RockoAppError) as exc2:
            host.promote_artifact("sym-app", "data/dir_link/leak.png")
        assert exc2.value.code == "apps.forbidden"
        assert exc2.value.status == 403
    else:
        # Fallback when Windows privilege blocks os.symlink: simulate symlink st_mode on intermediate & leaf segments
        import stat as stat_mod

        real_dir = app_dir / "data" / "nested"
        real_dir.mkdir(parents=True, exist_ok=True)
        real_file = real_dir / "clip.mp4"
        real_file.write_bytes(b"video-bytes")

        real_lstat = os.lstat

        class _FakeSymlinkStat:
            st_mode = stat_mod.S_IFLNK | 0o777
            st_size = 11

        # 1. Leaf symlink
        monkeypatch.setattr(
            os,
            "lstat",
            lambda p: _FakeSymlinkStat() if Path(p) == real_file else real_lstat(p),
        )
        with pytest.raises(RockoAppError) as exc1:
            host.promote_artifact("sym-app", "data/nested/clip.mp4")
        assert exc1.value.code == "apps.forbidden"
        assert exc1.value.status == 403

        # 2. Intermediate directory symlink
        monkeypatch.setattr(
            os,
            "lstat",
            lambda p: _FakeSymlinkStat() if Path(p) == real_dir else real_lstat(p),
        )
        with pytest.raises(RockoAppError) as exc2:
            host.promote_artifact("sym-app", "data/nested/clip.mp4")
        assert exc2.value.code == "apps.forbidden"
        assert exc2.value.status == 403


def test_promote_artifact_rejects_empty_oversize_disabled_missing_and_unconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=store)
    app_dir = _install_demo_app(host, tmp_path, "edge-app")

    # Empty (0-byte) file rejected
    empty_file = app_dir / "data" / "empty.mp4"
    empty_file.write_bytes(b"")
    with pytest.raises(RockoAppError) as empty_exc:
        host.promote_artifact("edge-app", "data/empty.mp4")
    assert empty_exc.value.code == "apps.invalid_request"
    assert empty_exc.value.status == 400

    # Oversize file rejected with 413
    big_file = app_dir / "data" / "big.mp4"
    big_file.write_bytes(b"0123456789abcdef0123456789abcdef")
    monkeypatch.setattr(rocko_apps_host, "MAX_PROMOTE_ARTIFACT_BYTES", 16)
    with pytest.raises(RockoAppError) as big_exc:
        host.promote_artifact("edge-app", "data/big.mp4")
    assert big_exc.value.code == "apps.too_large"
    assert big_exc.value.status == 413
    monkeypatch.undo()

    # Missing app rejected with 404
    with pytest.raises(RockoAppError) as miss_exc:
        host.promote_artifact("no-such-app", "data/big.mp4")
    assert miss_exc.value.code == "apps.not_found"
    assert miss_exc.value.status == 404

    # Disabled app rejected with 409
    host.enable(app_id="edge-app", enabled=False)
    with pytest.raises(RockoAppError) as dis_exc:
        host.promote_artifact("edge-app", "data/big.mp4")
    assert dis_exc.value.code == "apps.conflict"
    assert dis_exc.value.status == 409

    # Unconfigured artifact_store rejected with 503
    host_no_store = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=None)
    with pytest.raises(RockoAppError) as uncfg_exc:
        host_no_store.promote_artifact("edge-app", "data/big.mp4")
    assert uncfg_exc.value.code == "apps.artifact_store_unavailable"
    assert uncfg_exc.value.status == 503


def test_apps_actions_promote_artifact_round_trip(tmp_path: Path) -> None:
    store = ProductArtifactStore(tmp_path / "artifacts")
    host = RockoAppsHost(tmp_path / "apps", state_root=tmp_path, artifact_store=store)
    app_dir = _install_demo_app(host, tmp_path, "bridge-app")
    render_bytes = b"\x00\x00\x00\x18ftypmp42BRIDGE_ROUNDTRIP"
    out_file = app_dir / "data" / "renders" / "scene.mp4"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(render_bytes)

    bindings = {b.capability_id: b for b in build_rocko_apps_application_service_bindings(host)}
    ctx = ApplicationServiceContext(
        "req-promote-1",
        ApplicationPrincipal.internal("capsule/rocko", ("apps:read", "apps:manage")),
    )

    promoted = bindings["apps.actions"].handler(
        ctx,
        MappingProxyType(
            {
                "action": "promote_artifact",
                "app_id": "bridge-app",
                "relative_path": "data/renders/scene.mp4",
                "title": "Scene 1",
                "description": "Promoted via apps.actions",
                "operation_id": "op-bridge-42",
            }
        ),
    )
    assert promoted["ok"] is True
    assert promoted["app_id"] == "bridge-app"
    assert promoted["relative_path"] == "data/renders/scene.mp4"
    assert promoted["created"] is True
    assert promoted["media_type"] == "video/mp4"
    assert promoted["size_bytes"] == len(render_bytes)
    assert promoted["producer"] == "rocko-app:bridge-app"
    assert promoted["artifact_id"] == f"sha256:{hashlib.sha256(render_bytes).hexdigest()}"

    verified = store.verify(promoted["artifact_id"])
    assert verified.metadata["title"] == "Scene 1"
    assert verified.operation_id == "op-bridge-42"

    # Second call through apps.actions is idempotent (created=False)
    again = bindings["apps.actions"].handler(
        ctx,
        {
            "action": "promote_artifact",
            "app_id": "bridge-app",
            "relative_path": "data/renders/scene.mp4",
            "title": "Scene 1",
            "description": "Promoted via apps.actions",
            "operation_id": "op-bridge-42",
        },
    )
    assert again["ok"] is True
    assert again["created"] is False
    assert again["artifact_id"] == promoted["artifact_id"]

    # Outside-data path error translates cleanly to ApplicationServiceError(403)
    with pytest.raises(ApplicationServiceError) as err_info:
        bindings["apps.actions"].handler(
            ctx,
            {
                "action": "promote_artifact",
                "app_id": "bridge-app",
                "relative_path": "rocko-app.json",
            },
        )
    assert err_info.value.status == 403
    assert err_info.value.code == "apps.forbidden"
