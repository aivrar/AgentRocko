"""Deterministic stdlib tests for RockoAppsHost.update() atomic data/ preservation."""
from __future__ import annotations

import errno
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


_SNAPSHOT_SRC = Path(__file__).resolve().parents[2] / "src"
_HOST_FILE = _SNAPSHOT_SRC / "agent_rocko" / "rocko_apps_host.py"


def _as_path(value: object) -> Path | None:
    try:
        return Path(os.fsdecode(os.fspath(value)))
    except (TypeError, ValueError, OSError):
        return None


def _same_path(left: object, right: Path) -> bool:
    parsed = _as_path(left)
    if parsed is None:
        return False
    try:
        return parsed.resolve() == right.resolve()
    except OSError:
        return parsed == right


def _install_missing_import_stubs() -> None:
    """Install minimal stubs only when this snapshot lacks host import deps."""

    def _ensure(name: str, **attrs: object) -> types.ModuleType:
        existing = sys.modules.get(name)
        if existing is not None:
            return existing
        mod = types.ModuleType(name)
        if "." not in name:
            mod.__path__ = [str(_SNAPSHOT_SRC / name.replace(".", os.sep))]  # type: ignore[attr-defined]
            mod.__package__ = name
        for key, value in attrs.items():
            setattr(mod, key, value)
        sys.modules[name] = mod
        parent_name, _, child = name.rpartition(".")
        if parent_name:
            parent = _ensure(parent_name)
            setattr(parent, child, mod)
        return mod

    class RockoAppError(Exception):
        def __init__(self, code: str, message: str, status: int = 400) -> None:
            super().__init__(message)
            self.code = code
            self.status = status

    class RockoAppManifest:
        pass

    class RockoAppToolSpec:
        pass

    def load_manifest_file(path: Path, expected_app_id: str | None = None) -> SimpleNamespace:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        source = data.get("source") if isinstance(data.get("source"), dict) else {}
        return SimpleNamespace(
            schema_version=int(data.get("schema_version", 1)),
            app_id=data.get("app_id", expected_app_id or Path(path).parent.name),
            name=data.get("name", "app"),
            version=data.get("version", "0.0.0"),
            description=data.get("description", ""),
            tier=int(data.get("tier", 0)),
            isolate_from_shared=bool(data.get("isolate_from_shared", False)),
            uses_rocko_components=list(data.get("uses_rocko_components") or []),
            permissions=list(data.get("permissions") or []),
            resources=None,
            source=SimpleNamespace(as_dict=lambda: dict(source)),
            ui_entrypoint=(data.get("ui") or {}).get("entrypoint", "ui/index.html"),
            tools=[],
            python=None,
        )

    import re

    _ensure("agent_rocko")
    _ensure("agent_rocko.git_attribution_filter", strip_ai_contributor_trailers=lambda text: text)
    _ensure(
        "agent_rocko.process_identity",
        observe_process_identity=lambda pid, observed_at_ns=0: SimpleNamespace(
            state="running", process_start_token="token"
        ),
    )
    _ensure(
        "agent_rocko.product_artifacts",
        ProductArtifactStore=type("ProductArtifactStore", (), {}),
        ProductArtifactConflict=type("ProductArtifactConflict", (Exception,), {}),
        ProductArtifactError=type("ProductArtifactError", (Exception,), {}),
        ProductArtifactIntegrityError=type("ProductArtifactIntegrityError", (Exception,), {}),
    )
    _ensure(
        "agent_rocko.rocko_apps_contracts",
        APP_ID_PATTERN=re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$"),
        DEFAULT_GITHUB_TOPIC="rocko-app",
        MAX_ARCHIVE_COMPRESSED_BYTES=50 * 1024 * 1024,
        PRINTABLE_CONTROL_PATTERN=re.compile(r"[\x00-\x1f]"),
        PRIVATE_TOP_LEVEL_DIRS=frozenset(),
        WINDOWS_RESERVED_NAMES=frozenset(),
        RockoAppError=RockoAppError,
        RockoAppManifest=RockoAppManifest,
        RockoAppToolSpec=RockoAppToolSpec,
        collect_distributable_files=lambda src: [],
        compute_directory_digest=lambda root: "0" * 64,
        extract_safe_archive=lambda *args, **kwargs: None,
        load_manifest_file=load_manifest_file,
        parse_github_app_url=lambda *args, **kwargs: ("o", "r", "main"),
        scan_distributable_files_for_secrets=lambda *args, **kwargs: [],
        validate_manifest_dict=lambda *args, **kwargs: None,
        validate_safe_relative_path=lambda *args, **kwargs: None,
        validate_tool_arguments=lambda *args, **kwargs: None,
    )
    _ensure(
        "agent_rocko.rocko_apps_venv",
        RockoAppsRuntimeResolver=type("RockoAppsRuntimeResolver", (), {"__init__": lambda self, *a, **k: None}),
    )


def _load_host_symbols():
    """Load RockoAppsHost from this snapshot file, not a preloaded/installed copy."""
    src = str(_SNAPSHOT_SRC)
    if src in sys.path:
        sys.path.remove(src)
    sys.path.insert(0, src)

    pkg = sys.modules.get("agent_rocko")
    if pkg is not None:
        src_pkg = str(_SNAPSHOT_SRC / "agent_rocko")
        paths = [str(p) for p in list(getattr(pkg, "__path__", []) or [])]
        if src_pkg in paths:
            paths.remove(src_pkg)
        paths.insert(0, src_pkg)
        try:
            pkg.__path__[:] = paths  # type: ignore[index]
        except Exception:
            pkg.__path__ = paths  # type: ignore[attr-defined]

    def _exec_snapshot():
        sys.modules.pop("agent_rocko.rocko_apps_host", None)
        spec = importlib.util.spec_from_file_location("agent_rocko.rocko_apps_host", _HOST_FILE)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load {_HOST_FILE}")
        module = importlib.util.module_from_spec(spec)
        sys.modules["agent_rocko.rocko_apps_host"] = module
        spec.loader.exec_module(module)
        pkg_mod = sys.modules.get("agent_rocko")
        if pkg_mod is not None:
            setattr(pkg_mod, "rocko_apps_host", module)
        return module

    try:
        module = _exec_snapshot()
    except (ModuleNotFoundError, ImportError):
        _install_missing_import_stubs()
        module = _exec_snapshot()
    return module.RockoAppsHost, module._StagedPlan


RockoAppsHost, _StagedPlan = _load_host_symbols()


APP_ID = "cad-studio"
USER_NOTE = "user-cad-project-v1"
USER_BLOB = b"isolated-user-bytes-keep-me"


class _FakeResolver:
    def provision_runtime(self, staging_dir, manifest, install_packages=True):
        return {"venv_created": False}

    def resolve_components(self, manifest, include_site_paths=False):
        return SimpleNamespace(as_dict=lambda: {"missing_components": [], "installed_components": []})


def _manifest_dict(app_id: str, version: str) -> dict:
    return {
        "schema_version": 1,
        "app_id": app_id,
        "name": "CAD Studio",
        "version": version,
        "description": "Test app",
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


def _write_app_tree(app_dir: Path, *, app_id: str, version: str) -> None:
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "ui").mkdir(parents=True, exist_ok=True)
    (app_dir / "ui" / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (app_dir / "rocko-app.json").write_text(
        json.dumps(_manifest_dict(app_id, version), indent=2) + "\n",
        encoding="utf-8",
    )


class Wave3AppsAtomicUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        loaded = Path(sys.modules["agent_rocko.rocko_apps_host"].__file__ or "").resolve()
        self.assertEqual(loaded, _HOST_FILE.resolve())
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        root = Path(self._tmpdir.name)
        self.host = RockoAppsHost(
            root / "apps",
            state_root=root,
            resolver=_FakeResolver(),
            auto_seed_manager=False,
        )
        self.host._summarize_installed_app = types.MethodType(  # type: ignore[method-assign]
            lambda _self, app_dir, *, include_state=False: {
                "app_id": app_dir.name,
                "version": json.loads((app_dir / "rocko-app.json").read_text(encoding="utf-8"))["version"],
                "revision": int(_self._read_install_receipt(app_dir).get("revision", 1)),
                "enabled": True,
            },
            self.host,
        )

    def _seed_installed(self, *, version: str = "0.3.1") -> Path:
        target = self.host.apps_root / APP_ID
        _write_app_tree(target, app_id=APP_ID, version=version)
        data_dir = target / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "user-note.txt").write_text(USER_NOTE, encoding="utf-8")
        (data_dir / "nested").mkdir(parents=True, exist_ok=True)
        (data_dir / "nested" / "blob.bin").write_bytes(USER_BLOB)
        self.host._write_install_receipt(
            target,
            {
                "schema_version": 1,
                "app_id": APP_ID,
                "version": version,
                "revision": 4,
                "enabled": True,
                "content_sha256": "old-sha",
                "installed_at_ns": 11,
            },
        )
        return target

    def _seed_update_plan(self, *, version: str = "0.3.2") -> str:
        plan_id = "plan-atomic01"
        staging_dir = self.host._staging_root / plan_id
        _write_app_tree(staging_dir, app_id=APP_ID, version=version)
        now = time.time()
        self.host._plans[plan_id] = _StagedPlan(
            plan_id=plan_id,
            app_id=APP_ID,
            principal_id="user",
            source_kind="local",
            source_label="/tmp/cad-studio-src",
            source_commit=None,
            staging_dir=staging_dir,
            manifest=SimpleNamespace(version=version, tier=0),
            content_sha256="new-sha",
            download_bytes=32,
            component_resolution={"missing_components": [], "installed_components": []},
            created_at=now,
            expires_at=now + 900,
        )
        return plan_id

    def _assert_user_data_intact(self, data_dir: Path) -> None:
        self.assertTrue(data_dir.is_dir())
        self.assertEqual((data_dir / "user-note.txt").read_text(encoding="utf-8"), USER_NOTE)
        self.assertEqual((data_dir / "nested" / "blob.bin").read_bytes(), USER_BLOB)

    def _patch_fs(
        self,
        *,
        old_data: Path,
        staged_data: Path,
        exdev_on_data: bool = False,
        fail_swap: tuple[Path, Path] | None = None,
        fail_src: Path | None = None,
    ):
        real_replace = os.replace
        real_copytree = shutil.copytree
        data_replace_attempts: list[tuple[Path, Path]] = []
        data_copytree_calls: list[tuple[Path, Path]] = []

        def replace_side_effect(src: object, dst: object, *args: object, **kwargs: object) -> None:
            src_path = _as_path(src)
            dst_path = _as_path(dst)
            if src_path is not None and dst_path is not None:
                if _same_path(src_path, old_data) and _same_path(dst_path, staged_data):
                    data_replace_attempts.append((src_path, dst_path))
                    if exdev_on_data:
                        raise OSError(errno.EXDEV, "Invalid cross-device link")
                if fail_swap is not None and _same_path(src_path, fail_swap[0]) and _same_path(dst_path, fail_swap[1]):
                    raise OSError(errno.EPERM, "simulated staging swap failure")
                if fail_src is not None and _same_path(src_path, fail_src):
                    raise OSError(errno.EPERM, "simulated target backup swap failure")
            real_replace(src, dst, *args, **kwargs)  # type: ignore[misc]

        def copytree_side_effect(src: object, dst: object, *args: object, **kwargs: object):
            src_path = _as_path(src)
            dst_path = _as_path(dst)
            if src_path is not None and dst_path is not None:
                if _same_path(src_path, old_data) and _same_path(dst_path, staged_data):
                    data_copytree_calls.append((src_path, dst_path))
            return real_copytree(src, dst, *args, **kwargs)

        replace_patch = mock.patch("agent_rocko.rocko_apps_host.os.replace", side_effect=replace_side_effect)
        copytree_patch = mock.patch("agent_rocko.rocko_apps_host.shutil.copytree", side_effect=copytree_side_effect)
        return replace_patch, copytree_patch, data_replace_attempts, data_copytree_calls

    def test_same_fs_update_preserves_data_without_copytree(self) -> None:
        target = self._seed_installed()
        plan_id = self._seed_update_plan()
        old_data = target / "data"
        staged_data = self.host._plans[plan_id].staging_dir / "data"
        replace_patch, copytree_patch, data_replace_attempts, data_copytree_calls = self._patch_fs(
            old_data=old_data,
            staged_data=staged_data,
        )
        with replace_patch, copytree_patch:
            result = self.host.update(plan_id=plan_id, principal_id="user", install_packages=False)
        self.assertEqual(len(data_replace_attempts), 1)
        self.assertEqual(data_copytree_calls, [])
        self.assertEqual(result["version"], "0.3.2")
        self.assertEqual(result["revision"], 5)
        self.assertEqual(json.loads((target / "rocko-app.json").read_text(encoding="utf-8"))["version"], "0.3.2")
        self._assert_user_data_intact(target / "data")
        self.assertFalse((self.host.apps_root / ".staging" / plan_id).exists())

    def test_swap_failure_after_data_move_restores_target_data(self) -> None:
        target = self._seed_installed()
        plan_id = self._seed_update_plan()
        staging_dir = self.host._plans[plan_id].staging_dir
        old_data = target / "data"
        staged_data = staging_dir / "data"
        replace_patch, copytree_patch, data_replace_attempts, data_copytree_calls = self._patch_fs(
            old_data=old_data,
            staged_data=staged_data,
            fail_swap=(staging_dir, target),
        )
        with replace_patch, copytree_patch:
            with self.assertRaises(OSError) as raised:
                self.host.update(plan_id=plan_id, principal_id="user", install_packages=False)
        self.assertEqual(raised.exception.errno, errno.EPERM)
        self.assertEqual(len(data_replace_attempts), 1)
        self.assertEqual(data_copytree_calls, [])
        self.assertTrue(target.is_dir())
        self.assertEqual(json.loads((target / "rocko-app.json").read_text(encoding="utf-8"))["version"], "0.3.1")
        self._assert_user_data_intact(target / "data")

    def test_swap_failure_restores_data_before_lock_release(self) -> None:
        """data/ must be back under target before update() drops self._lock."""
        target = self._seed_installed()
        plan_id = self._seed_update_plan()
        staging_dir = self.host._plans[plan_id].staging_dir
        old_data = target / "data"
        staged_data = staging_dir / "data"
        replace_patch, copytree_patch, data_replace_attempts, data_copytree_calls = self._patch_fs(
            old_data=old_data,
            staged_data=staged_data,
            fail_src=target,
        )
        release_notes: list[str | None] = []
        inner_lock = self.host._lock

        class _ObserveLockRelease:
            def __enter__(self):
                return inner_lock.__enter__()

            def __exit__(self, exc_type, exc, tb):
                note_path = target / "data" / "user-note.txt"
                if note_path.is_file():
                    release_notes.append(note_path.read_text(encoding="utf-8"))
                else:
                    # get_app -> _read_app_state -> _init_app_sqlite mkdir of empty data/
                    (target / "data").mkdir(parents=True, exist_ok=True)
                    (target / "data" / "app.sqlite3").write_bytes(b"")
                    release_notes.append(None)
                return inner_lock.__exit__(exc_type, exc, tb)

        self.host._lock = _ObserveLockRelease()  # type: ignore[method-assign]
        with replace_patch, copytree_patch:
            with self.assertRaises(OSError) as raised:
                self.host.update(plan_id=plan_id, principal_id="user", install_packages=False)
        self.assertEqual(raised.exception.errno, errno.EPERM)
        self.assertEqual(len(data_replace_attempts), 1)
        self.assertEqual(data_copytree_calls, [])
        self.assertTrue(release_notes)
        self.assertNotIn(None, release_notes)
        self.assertEqual(release_notes[-1], USER_NOTE)
        self.assertTrue(target.is_dir())
        self.assertEqual(json.loads((target / "rocko-app.json").read_text(encoding="utf-8"))["version"], "0.3.1")
        self._assert_user_data_intact(target / "data")

    def test_exdev_falls_back_to_copytree(self) -> None:
        target = self._seed_installed()
        plan_id = self._seed_update_plan()
        old_data = target / "data"
        staged_data = self.host._plans[plan_id].staging_dir / "data"
        replace_patch, copytree_patch, data_replace_attempts, data_copytree_calls = self._patch_fs(
            old_data=old_data,
            staged_data=staged_data,
            exdev_on_data=True,
        )
        with replace_patch, copytree_patch:
            result = self.host.update(plan_id=plan_id, principal_id="user", install_packages=False)
        self.assertEqual(len(data_replace_attempts), 1)
        self.assertEqual(len(data_copytree_calls), 1)
        self.assertEqual(data_copytree_calls[0][0].resolve(), old_data.resolve())
        self.assertEqual(data_copytree_calls[0][1].resolve(), staged_data.resolve())
        self.assertEqual(result["version"], "0.3.2")
        self._assert_user_data_intact(target / "data")


if __name__ == "__main__":
    unittest.main()
