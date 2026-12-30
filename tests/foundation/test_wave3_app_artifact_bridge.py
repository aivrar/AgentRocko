"""Stdlib unittest verification for the Wave 3 12-App Artifact Bridge & automatic CAS promotion."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import textwrap
import threading
import time
from types import MappingProxyType
from typing import Any, Mapping
import unittest

from agent_rocko import rocko_apps_host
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
from agent_rocko.rocko_apps_host import RockoAppsHost


def _read_cas_bytes(store: ProductArtifactStore, sha256_hex: str) -> bytes:
    """Verify and stream CAS content by digest (mirrors artifacts.content lookup)."""
    artifact_id = sha256_hex if sha256_hex.startswith("sha256:") else f"sha256:{sha256_hex}"
    manifest = store.verify(artifact_id)
    iter_range = getattr(store, "iter_verified_range", None)
    if callable(iter_range):
        return b"".join(iter_range(manifest))
    read_fn = getattr(store, "read_bytes", None)
    if callable(read_fn):
        return read_fn(artifact_id)
    root_attr = getattr(store, "root", None) or getattr(store, "root_dir", None)
    assert root_attr is not None
    return (Path(root_attr) / manifest.relative_path).read_bytes()


def _install_python_app(
    host: RockoAppsHost,
    tmp_root: Path,
    app_id: str,
    tools: list[str],
    python_code: str,
    *,
    input_properties: Mapping[str, Mapping[str, Any]] | None = None,
) -> Path:
    src_dir = tmp_root / f"stage_{app_id}"
    (src_dir / "ui").mkdir(parents=True, exist_ok=True)
    (src_dir / "src").mkdir(parents=True, exist_ok=True)
    (src_dir / "ui" / "index.html").write_text("<html><body>App</body></html>", encoding="utf-8")
    (src_dir / "src" / "main.py").write_text(textwrap.dedent(python_code), encoding="utf-8")
    props_by_tool = dict(input_properties or {})
    manifest = {
        "schema_version": 1,
        "app_id": app_id,
        "name": app_id.replace("-", " ").title(),
        "version": "1.0.0",
        "description": f"Test app {app_id}.",
        "tier": 2,
        "uses_rocko_components": [],
        "isolate_from_shared": True,
        "ui": {"entrypoint": "ui/index.html"},
        "python": {
            "version": "3.14.7",
            "entrypoint": "src/main.py",
            "requirements": [],
        },
        "permissions": ["data.read", "data.write"],
        "tools": [
            {
                "name": tool_name,
                "description": f"Run {tool_name}.",
                "handler": "python",
                "input_schema": {
                    "type": "object",
                    "properties": dict(props_by_tool.get(tool_name) or {}),
                    "additionalProperties": False,
                },
                "output_schema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
                "permissions": ["data.read", "data.write"],
            }
            for tool_name in tools
        ],
        "source": {"kind": "local"},
    }
    (src_dir / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
    plan = host.preflight(source_kind="local", local_path=str(src_dir), principal_id="user")
    host.install(plan_id=plan["plan_id"], principal_id="user", install_packages=False)
    app_dir = host.apps_root / app_id
    (app_dir / "data").mkdir(parents=True, exist_ok=True)
    return app_dir


class Wave3AppArtifactBridgeTests(unittest.TestCase):
    """End-to-end stdlib unittest suite for 12-App -> ProductArtifactStore CAS promotion."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=(os.name == "nt"))
        self.tmp_path = Path(self._tmp.name).resolve()
        self.store = ProductArtifactStore(self.tmp_path / "artifacts")
        self.host = RockoAppsHost(
            self.tmp_path / "apps",
            state_root=self.tmp_path,
            artifact_store=self.store,
            auto_seed_manager=False,
        )
        self.bindings = {
            b.capability_id: b
            for b in build_rocko_apps_application_service_bindings(self.host)
        }
        self.agent_ctx = ApplicationServiceContext(
            "req-wave3-bridge",
            ApplicationPrincipal.internal("capsule/rocko", ("apps:read", "apps:manage")),
        )

    def tearDown(self) -> None:
        self.host.close()
        self._tmp.cleanup()

    def test_rocko_daw_single_and_stem_exports_auto_promote_to_cas(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "rocko-daw",
            ["export_master", "bounce_stems"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                if tool == "export_master":
                    out = data_dir / "exports" / "master_mix.wav"
                    out.parent.mkdir(parents=True, exist_ok=True)
                    wav = b"RIFF\\x24\\x00\\x00\\x00WAVEfmt_ROCKO_DAW_MASTER"
                    out.write_bytes(wav)
                    return {
                        "ok": True,
                        "output_path": str(out),
                        "path": "data/exports/master_mix.wav",
                        "bytes": len(wav),
                        "sha256": hashlib.sha256(wav).hexdigest(),
                    }
                if tool == "bounce_stems":
                    stems_dir = data_dir / "exports" / "stems"
                    stems_dir.mkdir(parents=True, exist_ok=True)
                    drums = stems_dir / "drums.flac"
                    midi = stems_dir / "lead.mid"
                    drums_b = b"fLaC_DRUMS_STEM_PAYLOAD"
                    midi_b = b"MThd_MIDI_PATTERN_BYTES"
                    drums.write_bytes(drums_b)
                    midi.write_bytes(midi_b)
                    return {
                        "ok": True,
                        "stems": [
                            {
                                "track": "drums",
                                "output_path": "exports/stems/drums.flac",
                                "size_bytes": len(drums_b),
                                "sha256": hashlib.sha256(drums_b).hexdigest(),
                            },
                            {
                                "track": "lead",
                                "file_path": "./data/exports/stems/lead.mid",
                                "size_bytes": len(midi_b),
                                "sha256": hashlib.sha256(midi_b).hexdigest(),
                            },
                        ],
                    }
                raise ValueError(tool)
            """,
        )

        resp = self.bindings["apps.actions"].handler(
            self.agent_ctx,
            MappingProxyType(
                {"action": "invoke", "app_id": "rocko-daw", "tool": "export_master"}
            ),
        )
        res = resp["result"]
        expected_wav = b"RIFF\x24\x00\x00\x00WAVEfmt_ROCKO_DAW_MASTER"
        expected_sha = hashlib.sha256(expected_wav).hexdigest()
        self.assertEqual(res["sha256"], expected_sha)
        self.assertEqual(res["artifact_id"], f"sha256:{expected_sha}")
        # output_path (abs) and path (rel) refer to the same file and must deduplicate cleanly
        self.assertEqual(len(resp["promoted_artifacts"]), 1)
        self.assertEqual(resp["promoted_artifacts"][0]["media_type"], "audio/wav")
        self.assertEqual(_read_cas_bytes(self.store, expected_sha), expected_wav)

        stems_resp = self.bindings["apps.actions"].handler(
            self.agent_ctx,
            {"action": "invoke", "app_id": "rocko-daw", "tool": "bounce_stems"},
        )
        stems = stems_resp["result"]["stems"]
        self.assertEqual(len(stems), 2)
        self.assertEqual(len(stems_resp["promoted_artifacts"]), 2)
        for item, expected_bytes, expected_mt in (
            (stems[0], b"fLaC_DRUMS_STEM_PAYLOAD", "audio/flac"),
            (stems[1], b"MThd_MIDI_PATTERN_BYTES", "audio/midi"),
        ):
            digest = item["sha256"]
            self.assertEqual(item["artifact_id"], f"sha256:{digest}")
            manifest = self.store.verify(f"sha256:{digest}")
            self.assertEqual(manifest.media_type, expected_mt)
            self.assertEqual(manifest.producer, "rocko-app:rocko-daw")
            self.assertEqual(_read_cas_bytes(self.store, digest), expected_bytes)

    def test_rocko_3d_studio_nested_mesh_preview_and_path_list_exports(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "rocko-3d-studio",
            ["export_scene"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                (data_dir / "exports").mkdir(parents=True, exist_ok=True)
                (data_dir / "previews").mkdir(parents=True, exist_ok=True)
                glb = data_dir / "exports" / "mech.glb"
                obj = data_dir / "exports" / "mech.obj"
                png = data_dir / "previews" / "mech_turntable.png"
                glb_b = b"glTF\\x02\\x00\\x00\\x00ROCKO_3D_BINARY"
                obj_b = b"v 0.0 1.0 0.0\\nf 1 1 1\\n"
                png_b = b"\\x89PNG\\r\\n\\x1a\\nROCKO_3D_PREVIEW"
                glb.write_bytes(glb_b)
                obj.write_bytes(obj_b)
                png.write_bytes(png_b)
                return {
                    "ok": True,
                    "export": {
                        "export_path": "exports/mech.glb",
                        "sha256": hashlib.sha256(glb_b).hexdigest(),
                        "size_bytes": len(glb_b),
                    },
                    "preview": {
                        "preview_path": "data/previews/mech_turntable.png",
                        "sha256": hashlib.sha256(png_b).hexdigest(),
                        "size_bytes": len(png_b),
                    },
                    "auxiliary_files": ["exports/mech.obj"],
                }
            """,
        )

        resp = self.host.invoke(app_id="rocko-3d-studio", tool="export_scene")
        export_info = resp["result"]["export"]
        preview_info = resp["result"]["preview"]
        self.assertEqual(len(resp["promoted_artifacts"]), 3)
        self.assertEqual(
            self.store.verify(export_info["artifact_id"]).media_type, "model/gltf-binary"
        )
        self.assertEqual(
            self.store.verify(preview_info["artifact_id"]).media_type, "image/png"
        )
        obj_sha = hashlib.sha256(b"v 0.0 1.0 0.0\nf 1 1 1\n").hexdigest()
        self.assertEqual(self.store.verify(f"sha256:{obj_sha}").media_type, "model/obj")
        self.assertEqual(
            _read_cas_bytes(self.store, export_info["sha256"]),
            b"glTF\x02\x00\x00\x00ROCKO_3D_BINARY",
        )

    def test_rocko_game_studio_zip_and_html5_export_downgrades_unsafe_mime(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "rocko-game-studio",
            ["export_build"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                builds = data_dir / "builds"
                builds.mkdir(parents=True, exist_ok=True)
                zip_p = builds / "arcade_release.zip"
                html_p = builds / "playable_standalone.html"
                zip_b = b"PK\\x03\\x04ROCKO_GAME_BUNDLE_ZIP"
                html_b = b"<!doctype html><canvas id='game'></canvas>"
                zip_p.write_bytes(zip_b)
                html_p.write_bytes(html_b)
                return {
                    "ok": True,
                    "artifacts": [
                        {
                            "bundle_path": "data/builds/arcade_release.zip",
                            "sha256": hashlib.sha256(zip_b).hexdigest(),
                            "bytes": len(zip_b),
                        },
                        {
                            "output_path": str(html_p),
                            "media_type": "text/html; charset=utf-8",
                            "sha256": hashlib.sha256(html_b).hexdigest(),
                            "bytes": len(html_b),
                        },
                    ],
                }
            """,
        )

        resp = self.host.invoke(app_id="rocko-game-studio", tool="export_build")
        items = resp["result"]["artifacts"]
        zip_manifest = self.store.verify(f"sha256:{items[0]['sha256']}")
        html_manifest = self.store.verify(f"sha256:{items[1]['sha256']}")
        self.assertEqual(zip_manifest.media_type, "application/zip")
        # Active HTML/JS MIME types remain forbidden in CAS; bytes still promote safely as octet-stream
        self.assertEqual(html_manifest.media_type, "application/octet-stream")
        self.assertEqual(
            _read_cas_bytes(self.store, items[1]["sha256"]),
            b"<!doctype html><canvas id='game'></canvas>",
        )

    def test_rocko_motion_studio_sync_and_async_background_job_promotion(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "rocko-motion-studio",
            ["render_sync", "render_async"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                renders = data_dir / "renders" / "comp-01"
                renders.mkdir(parents=True, exist_ok=True)
                if tool == "render_sync":
                    mp4 = renders / "intro_60fps.mp4"
                    mp4_b = b"\\x00\\x00\\x00\\x18ftypmp42MOTION_SYNC_60FPS"
                    mp4.write_bytes(mp4_b)
                    return {
                        "ok": True,
                        "relative_path": r"renders\\comp-01\\intro_60fps.mp4",
                        "uri": mp4.resolve().as_uri(),
                        "fps": 60,
                        "size_bytes": len(mp4_b),
                        "sha256": hashlib.sha256(mp4_b).hexdigest().upper(),
                    }
                if tool == "render_async":
                    mp4 = renders / "feature_render.mp4"
                    mp4_b = b"\\x00\\x00\\x00\\x18ftypmp42MOTION_ASYNC_JOB_RENDER"
                    mp4.write_bytes(mp4_b)
                    return {
                        "ok": True,
                        "output_path": str(mp4),
                        "fps": 30,
                        "bytes": len(mp4_b),
                        "sha256": hashlib.sha256(mp4_b).hexdigest(),
                    }
                raise ValueError(tool)
            """,
        )

        # 1. Synchronous invoke with Windows-style relative separators + uppercase hex sha256 + file:// URI
        sync_resp = self.host.invoke(app_id="rocko-motion-studio", tool="render_sync")
        sync_bytes = b"\x00\x00\x00\x18ftypmp42MOTION_SYNC_60FPS"
        sync_sha = hashlib.sha256(sync_bytes).hexdigest()
        self.assertEqual(sync_resp["result"]["artifact_id"], f"sha256:{sync_sha}")
        self.assertEqual(self.store.verify(f"sha256:{sync_sha}").media_type, "video/mp4")
        self.assertEqual(_read_cas_bytes(self.store, sync_sha), sync_bytes)

        # 2. Asynchronous start_job polled via apps.read(action="job")
        started = self.bindings["apps.actions"].handler(
            self.agent_ctx,
            {
                "action": "start_job",
                "app_id": "rocko-motion-studio",
                "tool": "render_async",
            },
        )
        job_id = started["job"]["job_id"]
        deadline = time.monotonic() + 10.0
        final_job = None
        while time.monotonic() < deadline:
            polled = self.bindings["apps.read"].handler(
                self.agent_ctx,
                {
                    "action": "job",
                    "app_id": "rocko-motion-studio",
                    "job_id": job_id,
                },
            )
            if polled["job"]["status"] in ("succeeded", "failed", "cancelled"):
                final_job = polled["job"]
                break
            time.sleep(0.03)

        self.assertIsNotNone(final_job)
        assert final_job is not None
        self.assertEqual(final_job["status"], "succeeded", f"Async job failed: {final_job}")
        async_bytes = b"\x00\x00\x00\x18ftypmp42MOTION_ASYNC_JOB_RENDER"
        async_sha = hashlib.sha256(async_bytes).hexdigest()
        self.assertEqual(final_job["result"]["sha256"], async_sha)
        self.assertEqual(final_job["result"]["artifact_id"], f"sha256:{async_sha}")
        manifest = self.store.verify(f"sha256:{async_sha}")
        self.assertEqual(manifest.operation_id, job_id)
        self.assertEqual(_read_cas_bytes(self.store, async_sha), async_bytes)

    def test_digest_only_and_bare_filename_fallback_discovery(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "digest-only-app",
            ["export_without_path"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                deep = data_dir / "renders" / "job-77" / "final_cut.webm"
                deep.parent.mkdir(parents=True, exist_ok=True)
                payload = b"\\x1a\\x45\\xdf\\xa3WEBM_DIGEST_ONLY_EXPORT"
                deep.write_bytes(payload)
                return {
                    "ok": True,
                    "render_id": "job-77",
                    "filename": "final_cut.webm",
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            """,
        )

        resp = self.host.invoke(app_id="digest-only-app", tool="export_without_path")
        expected = b"\x1a\x45\xdf\xa3WEBM_DIGEST_ONLY_EXPORT"
        digest = hashlib.sha256(expected).hexdigest()
        self.assertEqual(resp["result"]["artifact_id"], f"sha256:{digest}")
        self.assertEqual(self.store.verify(f"sha256:{digest}").media_type, "video/webm")
        self.assertEqual(_read_cas_bytes(self.store, digest), expected)

    def test_collection_dict_maps_and_multi_artifact_ids_shapes(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "multi-shape-studio",
            ["export_bundle_map"],
            """
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                (data_dir / "exports").mkdir(parents=True, exist_ok=True)
                stl = data_dir / "exports" / "part.stl"
                svg = data_dir / "exports" / "blueprint.svg"
                stl.write_bytes(b"solid part\\nendsolid part\\n")
                svg.write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
                return {
                    "ok": True,
                    "files": {
                        "mesh": "exports/part.stl",
                        "diagram": "data/exports/blueprint.svg",
                    },
                }
            """,
        )

        resp = self.host.invoke(app_id="multi-shape-studio", tool="export_bundle_map")
        stl_sha = hashlib.sha256(b"solid part\nendsolid part\n").hexdigest()
        svg_sha = hashlib.sha256(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").hexdigest()
        self.assertEqual(len(resp["promoted_artifacts"]), 2)
        self.assertEqual(
            resp["result"]["files"]["artifact_ids"],
            [f"sha256:{stl_sha}", f"sha256:{svg_sha}"],
        )
        self.assertEqual(self.store.verify(f"sha256:{stl_sha}").media_type, "model/stl")
        self.assertEqual(self.store.verify(f"sha256:{svg_sha}").media_type, "image/svg+xml")

    def test_security_boundaries_block_symlinks_traversal_c_drive_and_private_files(self) -> None:
        outside_secret = self.tmp_path / "outside_secret.txt"
        outside_bytes = b"TOP_SECRET_OUTSIDE_APP_SANDBOX"
        outside_secret.write_bytes(outside_bytes)
        outside_sha = hashlib.sha256(outside_bytes).hexdigest()

        outside_dir = self.tmp_path / "outside_dir"
        outside_dir.mkdir(parents=True, exist_ok=True)
        outside_nested_bytes = b"NESTED_SECRET_VIA_DIR_SYMLINK"
        (outside_dir / "leak.png").write_bytes(outside_nested_bytes)
        outside_nested_sha = hashlib.sha256(outside_nested_bytes).hexdigest()

        app_dir = _install_python_app(
            self.host,
            self.tmp_path,
            "untrusted-studio",
            ["smuggle_attempt"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                (data_dir / "exports").mkdir(parents=True, exist_ok=True)
                (data_dir / "cache").mkdir(parents=True, exist_ok=True)

                legit = data_dir / "exports" / "legit.png"
                legit_b = b"\\x89PNG\\r\\n\\x1a\\nLEGIT_EXPORT"
                legit.write_bytes(legit_b)

                (data_dir / "cache" / "cached.mp4").write_bytes(b"CACHE_PRIVATE_BYTES")
                (data_dir / "secret.key").write_bytes(b"PRIVATE_KEY_MATERIAL")
                (data_dir / ".env").write_bytes(b"API_TOKEN=secret")
                (data_dir / "exports" / "empty.mp4").write_bytes(b"")

                manifest_bytes = (app_dir / "rocko-app.json").read_bytes()
                return {
                    "ok": True,
                    "attempts": [
                        {"output_path": "data/exports/leaf_link.txt", "sha256": arguments["outside_sha"]},
                        {"output_path": "data/dir_link/leak.png", "sha256": arguments["outside_nested_sha"]},
                        {"output_path": "data/../../outside_secret.txt", "sha256": arguments["outside_sha"]},
                        {"output_path": "../outside_secret.txt", "sha256": arguments["outside_sha"]},
                        {"output_path": str(app_dir / "rocko-app.json"), "sha256": hashlib.sha256(manifest_bytes).hexdigest()},
                        {"output_path": "rocko-app.json", "sha256": hashlib.sha256(manifest_bytes).hexdigest()},
                        {"output_path": "ui/index.html"},
                        {"output_path": "C:/Windows/win.ini"},
                        {"output_path": r"C:\\Windows\\System32\\drivers\\etc\\hosts"},
                        {"output_path": "/etc/passwd"},
                        {"output_path": "data/app.sqlite3"},
                        {"output_path": "data/secret.key", "sha256": hashlib.sha256(b"PRIVATE_KEY_MATERIAL").hexdigest()},
                        {"output_path": "data/.env", "sha256": hashlib.sha256(b"API_TOKEN=secret").hexdigest()},
                        {"output_path": "data/cache/cached.mp4", "sha256": hashlib.sha256(b"CACHE_PRIVATE_BYTES").hexdigest()},
                        {"output_path": "data/exports/empty.mp4"},
                        {"output_path": "data/exports/legit.png", "sha256": hashlib.sha256(legit_b).hexdigest()},
                    ],
                }
            """,
            input_properties={
                "smuggle_attempt": {
                    "outside_sha": {"type": "string", "maxLength": 128},
                    "outside_nested_sha": {"type": "string", "maxLength": 128},
                }
            },
        )

        # Create symlinks inside data/ pointing outside
        (app_dir / "data" / "exports").mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside_secret, app_dir / "data" / "exports" / "leaf_link.txt")
            os.symlink(outside_dir, app_dir / "data" / "dir_link", target_is_directory=True)
        except OSError:
            pass

        resp = self.host.invoke(
            app_id="untrusted-studio",
            tool="smuggle_attempt",
            arguments={
                "outside_sha": outside_sha,
                "outside_nested_sha": outside_nested_sha,
            },
        )
        # Only legit.png is promoted; every escape, symlink, private file, C: path, and empty file is blocked
        self.assertEqual(len(resp.get("promoted_artifacts", [])), 1)
        self.assertEqual(
            resp["promoted_artifacts"][0]["relative_path"], "data/exports/legit.png"
        )
        legit_sha = hashlib.sha256(b"\x89PNG\r\n\x1a\nLEGIT_EXPORT").hexdigest()
        self.assertIsNotNone(self.store.get(f"sha256:{legit_sha}"))

        manifest_sha = hashlib.sha256((app_dir / "rocko-app.json").read_bytes()).hexdigest()
        forbidden_shas = [
            outside_sha,
            outside_nested_sha,
            manifest_sha,
            hashlib.sha256(b"PRIVATE_KEY_MATERIAL").hexdigest(),
            hashlib.sha256(b"API_TOKEN=secret").hexdigest(),
            hashlib.sha256(b"CACHE_PRIVATE_BYTES").hexdigest(),
        ]
        for bad_sha in forbidden_shas:
            self.assertIsNone(self.store.get(f"sha256:{bad_sha}"))

    def test_failed_tool_invocation_never_promotes_partial_files(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "abort-studio",
            ["fail_inner", "fail_exception"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                partial = data_dir / "partial.mp4"
                raw = b"CORRUPT_INCOMPLETE_RENDER"
                partial.write_bytes(raw)
                if tool == "fail_inner":
                    return {
                        "ok": False,
                        "error": "encoder aborted",
                        "output_path": "data/partial.mp4",
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    }
                raise RuntimeError("subprocess crashed mid-render")
            """,
        )

        partial_sha = hashlib.sha256(b"CORRUPT_INCOMPLETE_RENDER").hexdigest()
        with self.assertRaises(RockoAppError):
            self.host.invoke(app_id="abort-studio", tool="fail_inner")
        self.assertIsNone(self.store.get(f"sha256:{partial_sha}"))

        with self.assertRaises(RockoAppError):
            self.host.invoke(app_id="abort-studio", tool="fail_exception")
        self.assertIsNone(self.store.get(f"sha256:{partial_sha}"))

    def test_manual_promote_artifact_backwards_compatibility_and_limits(self) -> None:
        app_dir = _install_python_app(
            self.host,
            self.tmp_path,
            "compat-studio",
            ["noop_echo"],
            """
            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                return {"echo": arguments.get("msg", "hi")}
            """,
            input_properties={
                "noop_echo": {
                    "msg": {"type": "string", "maxLength": 128},
                }
            },
        )

        # Non-export tool call keeps exact response shape with no promoted_artifacts key
        echo_resp = self.host.invoke(
            app_id="compat-studio", tool="noop_echo", arguments={"msg": "clean"}
        )
        self.assertEqual(echo_resp["result"], {"echo": "clean"})
        self.assertNotIn("promoted_artifacts", echo_resp)

        # Direct promote_artifact contract & idempotency remain unchanged
        clip_bytes = b"\x00\x00\x00\x18ftypmp42MANUAL_PROMOTE_BYTES"
        clip_path = app_dir / "data" / "renders" / "clip.mp4"
        clip_path.parent.mkdir(parents=True, exist_ok=True)
        clip_path.write_bytes(clip_bytes)
        expected_id = f"sha256:{hashlib.sha256(clip_bytes).hexdigest()}"

        first = self.host.promote_artifact(
            "compat-studio",
            "data/renders/clip.mp4",
            title="Manual Clip",
            operation_id="op-manual-1",
        )
        self.assertEqual(
            first,
            {
                "ok": True,
                "app_id": "compat-studio",
                "relative_path": "data/renders/clip.mp4",
                "artifact_id": expected_id,
                "created": True,
                "media_type": "video/mp4",
                "size_bytes": len(clip_bytes),
                "producer": "rocko-app:compat-studio",
            },
        )
        second = self.host.promote_artifact(
            "compat-studio",
            "data/renders/clip.mp4",
            title="Renamed Clip",
            operation_id="op-manual-2",
        )
        self.assertFalse(second["created"])
        self.assertEqual(second["artifact_id"], expected_id)

        # Direct promote_artifact still strictly rejects non-data/ and malformed relative_path values
        for bad in ("rocko-app.json", "renders/clip.mp4", r"data\renders\clip.mp4", "/etc/passwd"):
            with self.assertRaises(RockoAppError):
                self.host.promote_artifact("compat-studio", bad)

        with self.assertRaises(ApplicationServiceError) as ctx_err:
            self.bindings["apps.actions"].handler(
                self.agent_ctx,
                {
                    "action": "promote_artifact",
                    "app_id": "compat-studio",
                    "relative_path": "rocko-app.json",
                },
            )
        self.assertEqual(ctx_err.exception.status, 403)
        self.assertEqual(ctx_err.exception.code, "apps.forbidden")

        # Oversize file rejected cleanly during manual promote and skipped during auto-promote
        orig_limit = rocko_apps_host.MAX_PROMOTE_ARTIFACT_BYTES
        try:
            rocko_apps_host.MAX_PROMOTE_ARTIFACT_BYTES = 12
            big = app_dir / "data" / "renders" / "big.mp4"
            big.write_bytes(b"0123456789ABCDEF0123456789")
            with self.assertRaises(RockoAppError) as big_err:
                self.host.promote_artifact("compat-studio", "data/renders/big.mp4")
            self.assertEqual(big_err.exception.status, 413)
        finally:
            rocko_apps_host.MAX_PROMOTE_ARTIFACT_BYTES = orig_limit

        # Host without artifact_store still executes Python tools cleanly (auto-promote is a safe no-op)
        host_no_store = RockoAppsHost(
            self.tmp_path / "apps",
            state_root=self.tmp_path,
            artifact_store=None,
            auto_seed_manager=False,
        )
        try:
            no_store_resp = host_no_store.invoke(
                app_id="compat-studio", tool="noop_echo", arguments={"msg": "ok"}
            )
            self.assertEqual(no_store_resp["result"], {"echo": "ok"})
        finally:
            host_no_store.close()

    def test_node_media_type_applies_only_to_described_file_not_secondary_paths(self) -> None:
        app_dir = _install_python_app(
            self.host,
            self.tmp_path,
            "media-attribution-studio",
            [
                "export_video_with_thumbnail",
                "export_digest_matched_secondary",
                "export_digest_fallback_with_thumbnail",
            ],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                (data_dir / "exports").mkdir(parents=True, exist_ok=True)

                if tool == "export_video_with_thumbnail":
                    mp4 = data_dir / "exports" / "a.mp4"
                    png = data_dir / "exports" / "a.png"
                    mp4.write_bytes(b"\\x00\\x00\\x00\\x18ftypmp42PRIMARY_VIDEO_A")
                    png.write_bytes(b"\\x89PNG\\r\\n\\x1a\\nTHUMBNAIL_PNG_A")
                    return {
                        "ok": True,
                        "output_path": "exports/a.mp4",
                        "thumbnail_path": "exports/a.png",
                        "media_type": "video/mp4",
                        "title": "Primary Feature Cut",
                    }

                if tool == "export_digest_matched_secondary":
                    preview = data_dir / "exports" / "b_preview.png"
                    render = data_dir / "exports" / "b_render.custom"
                    preview_b = b"\\x89PNG\\r\\n\\x1a\\nPREVIEW_PNG_B"
                    render_b = b"\\x1a\\x45\\xdf\\xa3CUSTOM_WEBM_STREAM_B"
                    preview.write_bytes(preview_b)
                    render.write_bytes(render_b)
                    return {
                        "ok": True,
                        "preview_path": "exports/b_preview.png",
                        "render_path": "exports/b_render.custom",
                        "sha256": hashlib.sha256(render_b).hexdigest(),
                        "mime_type": "video/webm",
                    }

                if tool == "export_digest_fallback_with_thumbnail":
                    deep = data_dir / "renders" / "take-9" / "c_cut.custom"
                    deep.parent.mkdir(parents=True, exist_ok=True)
                    thumb = data_dir / "exports" / "c_thumb.webp"
                    cut_b = b"QUICKTIME_CUSTOM_CONTAINER_C"
                    thumb_b = b"RIFF\\x18\\x00\\x00\\x00WEBPVP8_THUMB_C"
                    deep.write_bytes(cut_b)
                    thumb.write_bytes(thumb_b)
                    return {
                        "ok": True,
                        "filename": "c_cut.custom",
                        "size_bytes": len(cut_b),
                        "sha256": hashlib.sha256(cut_b).hexdigest(),
                        "content_type": "video/quicktime",
                        "thumbnail_path": "exports/c_thumb.webp",
                    }

                raise ValueError(tool)
            """,
        )

        # 1. Primary output_path + secondary thumbnail_path with node media_type="video/mp4" (no sha256)
        resp1 = self.host.invoke(
            app_id="media-attribution-studio", tool="export_video_with_thumbnail"
        )
        mp4_bytes = b"\x00\x00\x00\x18ftypmp42PRIMARY_VIDEO_A"
        png_bytes = b"\x89PNG\r\n\x1a\nTHUMBNAIL_PNG_A"
        mp4_id = f"sha256:{hashlib.sha256(mp4_bytes).hexdigest()}"
        png_id = f"sha256:{hashlib.sha256(png_bytes).hexdigest()}"

        self.assertEqual(resp1["result"]["artifact_id"], mp4_id)
        mp4_manifest = self.store.verify(mp4_id)
        png_manifest = self.store.verify(png_id)
        self.assertEqual(mp4_manifest.media_type, "video/mp4")
        self.assertEqual(mp4_manifest.metadata.get("title"), "Primary Feature Cut")
        self.assertEqual(png_manifest.media_type, "image/png")
        self.assertNotIn("title", png_manifest.metadata)

        # Later promotion of the identical PNG bytes reuses the image/png CAS manifest cleanly
        dup_png = app_dir / "data" / "exports" / "a_reused.png"
        dup_png.write_bytes(png_bytes)
        reused = self.host.promote_artifact(
            "media-attribution-studio", "data/exports/a_reused.png"
        )
        self.assertFalse(reused["created"])
        self.assertEqual(reused["artifact_id"], png_id)
        self.assertEqual(reused["media_type"], "image/png")

        # 2. Digest-matched path receives mime_type="video/webm"; sibling preview_path infers image/png
        resp2 = self.host.invoke(
            app_id="media-attribution-studio", tool="export_digest_matched_secondary"
        )
        preview_b = b"\x89PNG\r\n\x1a\nPREVIEW_PNG_B"
        render_b = b"\x1a\x45\xdf\xa3CUSTOM_WEBM_STREAM_B"
        preview_id = f"sha256:{hashlib.sha256(preview_b).hexdigest()}"
        render_id = f"sha256:{hashlib.sha256(render_b).hexdigest()}"
        self.assertEqual(resp2["result"]["artifact_id"], render_id)
        self.assertEqual(self.store.verify(render_id).media_type, "video/webm")
        self.assertEqual(self.store.verify(preview_id).media_type, "image/png")

        # 3. Digest-only fallback main export + explicit thumbnail_path keeps thumbnail as image/webp
        resp3 = self.host.invoke(
            app_id="media-attribution-studio", tool="export_digest_fallback_with_thumbnail"
        )
        cut_b = b"QUICKTIME_CUSTOM_CONTAINER_C"
        thumb_b = b"RIFF\x18\x00\x00\x00WEBPVP8_THUMB_C"
        cut_id = f"sha256:{hashlib.sha256(cut_b).hexdigest()}"
        thumb_id = f"sha256:{hashlib.sha256(thumb_b).hexdigest()}"
        self.assertEqual(resp3["result"]["artifact_id"], cut_id)
        self.assertEqual(self.store.verify(cut_id).media_type, "video/quicktime")
        self.assertEqual(self.store.verify(thumb_id).media_type, "image/webp")

    def test_start_job_cancelled_during_artifact_promotion_stays_cancelled(self) -> None:
        _install_python_app(
            self.host,
            self.tmp_path,
            "cancel-promo-studio",
            ["render_heavy_pair"],
            """
            import hashlib
            from pathlib import Path

            def invoke(tool: str, arguments: dict, context: dict) -> dict:
                ctx_app = context.get("app_dir") if hasattr(context, "get") else None
                ctx_data = context.get("data_dir") if hasattr(context, "get") else None
                app_dir = Path(ctx_app or Path(__file__).resolve().parents[1]).resolve()
                data_dir = Path(ctx_data or (app_dir / "data")).resolve()
                renders = data_dir / "renders"
                renders.mkdir(parents=True, exist_ok=True)
                first = renders / "first_heavy.mp4"
                second = renders / "second_heavy.mp4"
                first_b = b"\\x00\\x00\\x00\\x18ftypmp42FIRST_HEAVY_RENDER_PAYLOAD"
                second_b = b"\\x00\\x00\\x00\\x18ftypmp42SECOND_HEAVY_RENDER_PAYLOAD"
                first.write_bytes(first_b)
                second.write_bytes(second_b)
                return {
                    "ok": True,
                    "artifacts": [
                        {
                            "output_path": "renders/first_heavy.mp4",
                            "sha256": hashlib.sha256(first_b).hexdigest(),
                            "size_bytes": len(first_b),
                        },
                        {
                            "output_path": "renders/second_heavy.mp4",
                            "sha256": hashlib.sha256(second_b).hexdigest(),
                            "size_bytes": len(second_b),
                        },
                    ],
                }
            """,
        )

        entered_promotion = threading.Event()
        allow_promotion_continue = threading.Event()
        orig_promote = self.host.promote_artifact
        promote_calls: list[str] = []

        def _controlled_promote(app_id: str, relative_path: str, **kwargs: Any) -> dict[str, Any]:
            promote_calls.append(relative_path)
            if not entered_promotion.is_set():
                entered_promotion.set()
                allow_promotion_continue.wait(timeout=5.0)
            return orig_promote(app_id, relative_path, **kwargs)

        self.host.promote_artifact = _controlled_promote  # type: ignore[method-assign]
        try:
            started = self.bindings["apps.actions"].handler(
                self.agent_ctx,
                {
                    "action": "start_job",
                    "app_id": "cancel-promo-studio",
                    "tool": "render_heavy_pair",
                },
            )
            job_id = started["job"]["job_id"]
            with self.host._jobs_lock:
                worker_handle = self.host._active_jobs.get(job_id)

            # Wait deterministically until subprocess has exited and worker is inside promotion
            self.assertTrue(
                entered_promotion.wait(timeout=10.0),
                "Background worker did not enter _auto_promote_tool_artifacts in time",
            )
            if worker_handle is not None and worker_handle.proc is not None:
                self.assertIsNotNone(worker_handle.proc.poll())

            # Cancel while _auto_promote_tool_artifacts is in flight
            cancel_resp = self.bindings["apps.actions"].handler(
                self.agent_ctx,
                {
                    "action": "cancel_job",
                    "app_id": "cancel-promo-studio",
                    "job_id": job_id,
                },
            )
            self.assertTrue(cancel_resp["ok"])
            self.assertTrue(cancel_resp["cancelled"])
            self.assertEqual(cancel_resp["job"]["status"], "cancelled")
            self.assertEqual(
                cancel_resp["job"]["error"],
                {"code": "apps.cancelled", "message": "Job cancelled"},
            )

            # Release promotion and wait for the background worker thread to finish completely
            allow_promotion_continue.set()
            if worker_handle is not None and worker_handle.thread is not None:
                worker_handle.thread.join(timeout=10.0)
                self.assertFalse(worker_handle.thread.is_alive())
        finally:
            allow_promotion_continue.set()
            self.host.promote_artifact = orig_promote  # type: ignore[method-assign]

        polled = self.bindings["apps.read"].handler(
            self.agent_ctx,
            {
                "action": "job",
                "app_id": "cancel-promo-studio",
                "job_id": job_id,
            },
        )
        final_job = polled["job"]
        self.assertEqual(final_job["status"], "cancelled")
        self.assertEqual(final_job["progress_message"], "Cancelled")
        self.assertEqual(
            final_job["error"],
            {"code": "apps.cancelled", "message": "Job cancelled"},
        )
        self.assertIsNone(final_job["result"])
        self.assertIsNotNone(final_job["completed_at_ns"])
        # Remaining artifacts in the batch were skipped promptly once cancel_event was set
        self.assertEqual(promote_calls, ["data/renders/first_heavy.mp4"])
        second_sha = hashlib.sha256(
            b"\x00\x00\x00\x18ftypmp42SECOND_HEAVY_RENDER_PAYLOAD"
        ).hexdigest()
        self.assertIsNone(self.store.get(f"sha256:{second_sha}"))


if __name__ == "__main__":
    unittest.main()
