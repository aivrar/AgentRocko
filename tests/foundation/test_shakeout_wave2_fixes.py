"""Regression tests for Shakeout Wave 2 fixes: Rocko Apps size cache, Comfy preview fallback, and Wan 2.2 format.codec."""
from __future__ import annotations

import builtins
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import comfy_preview
from agent_rocko.api_contracts import load_api_examples
from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.rocko_apps_host import RockoAppsHost


class RockoAppsListSizeCacheTests(unittest.TestCase):
    def _write_app(self, apps_root: Path, app_id: str) -> Path:
        app_dir = apps_root / app_id
        (app_dir / "ui").mkdir(parents=True, exist_ok=True)
        (app_dir / "data").mkdir(parents=True, exist_ok=True)
        (app_dir / "ui" / "index.html").write_text("<h1>hello</h1>", encoding="utf-8")
        (app_dir / "data" / "notes.txt").write_text("0123456789", encoding="utf-8")
        manifest = {
            "schema_version": 1,
            "app_id": app_id,
            "name": "Demo App",
            "version": "0.1.0",
            "tier": 0,
            "uses_rocko_components": [],
            "isolate_from_shared": False,
            "ui": {"entrypoint": "ui/index.html"},
            "permissions": ["data.read"],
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
        (app_dir / "rocko-app.json").write_text(json.dumps(manifest), encoding="utf-8")
        (app_dir / ".rocko").mkdir(parents=True, exist_ok=True)
        receipt = {
            "schema_version": 1,
            "app_id": app_id,
            "enabled": True,
            "revision": 3,
            "content_sha256": "a" * 64,
            "installed_at_ns": 123,
        }
        (app_dir / ".rocko" / "install.json").write_text(json.dumps(receipt), encoding="utf-8")
        return app_dir

    def test_legacy_install_json_walks_once_persists_size_and_memoizes_data_dir(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            apps_root = root / "apps"
            bundled_root = root / "bundled"
            bundled_root.mkdir(parents=True, exist_ok=True)
            app_dir = self._write_app(apps_root, "demo-cache")

            host = RockoAppsHost(apps_root=apps_root, bundled_root=bundled_root)
            calls: list[Path] = []
            import agent_rocko.rocko_apps_host as rah

            real_walk = rah._directory_size_bytes

            def tracked(path: Path, **kwargs):
                calls.append(Path(path))
                return real_walk(path, **kwargs)

            with mock.patch.object(rah, "_directory_size_bytes", side_effect=tracked):
                first = host.list_apps()
                self.assertEqual(len(first["apps"]), 1)
                self.assertGreater(first["apps"][0]["total_size_bytes"], 0)
                self.assertEqual(first["apps"][0]["data_size_bytes"], 10)
                first_call_count = len(calls)
                self.assertEqual(first_call_count, 2)

                saved = json.loads((app_dir / ".rocko" / "install.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["revision"], 3)
                self.assertTrue(saved["enabled"])
                self.assertEqual(saved["installed_size_bytes"], first["apps"][0]["total_size_bytes"])

                second = host.list_apps()
                self.assertEqual(len(calls), first_call_count)
                self.assertEqual(second["apps"][0]["total_size_bytes"], first["apps"][0]["total_size_bytes"])


class ComfyPreviewAndContractTests(unittest.TestCase):
    def test_missing_websockets_returns_clean_no_frame_instead_of_raising(self) -> None:
        real_import = builtins.__import__

        def block_ws(name, *args, **kwargs):
            if name == "websockets" or name.startswith("websockets."):
                raise ModuleNotFoundError("No module named 'websockets'")
            return real_import(name, *args, **kwargs)

        instance = ComfyPrivateInstance(
            instance_id="comfyui.test",
            worker_id="w1",
            host="127.0.0.1",
            port=8188,
            generation=1,
        )
        checked = []

        with mock.patch.dict(
            sys.modules,
            {"websockets": None, "websockets.sync": None, "websockets.sync.client": None, "websockets.exceptions": None},
        ):
            with mock.patch.object(builtins, "__import__", side_effect=block_ws):
                res = comfy_preview.observe_preview(
                    instance,
                    prompt_id="prompt-1",
                    client_id="client-1",
                    check_active=lambda: checked.append(True),
                    timeout_seconds=0.1,
                )
        self.assertEqual(res, {"reason": "no_frame", "node_id": None, "progress_fraction": None, "image": None})
        self.assertEqual(checked, [True])

    def test_wan22_symbolic_video_example_uses_format_codec(self) -> None:
        examples = load_api_examples()
        match = next(e for e in examples["examples"] if e.get("id") == "comfy-wan22-symbolic-video")
        nodes = match["payload"]["plan"]["nodes"]
        save_node = next(n for n in nodes if n.get("class") == "SaveVideo")
        self.assertIn("format.codec", save_node["params"])
        self.assertNotIn("codec", save_node["params"])


if __name__ == "__main__":
    unittest.main()
