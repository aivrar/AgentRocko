"""The opt-in isolated Playwright runtime: discovery, priority, launch scope and catalog readiness (fake files)."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

from agent_rocko import browser_control, browser_isolated_runtime as isolated
from agent_rocko.component_application_services import (
    _component_installability_projection,
    _isolated_ready_component_ids,
)

_FAKE_SYNC_API = '''
import os
calls = {"browsers_path": [], "launch": [], "fail_start": False}


class _Thing:
    def __getattr__(self, name):
        return lambda *args, **kwargs: _Thing()


class _Chromium:
    def launch(self, **kwargs):
        calls["launch"].append(kwargs)
        return _Thing()


class _Playwright(_Thing):
    chromium = _Chromium()


class _Manager:
    def start(self):
        calls["browsers_path"].append(os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))
        if calls["fail_start"]:
            raise RuntimeError("driver failed")
        return _Playwright()


def sync_playwright():
    return _Manager()
'''


def _write(path: Path, text: str = "", mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def _build(root: Path, *, ffmpeg: bool = True, lib: bool = False) -> None:
    site = root / "site-packages"
    _write(root / "runtime.json", json.dumps({
        "schema_version": 1, "component_id": "tools.browser-control",
        "playwright": "1.60.0", "chromium_revision": "1223"}))
    _write(site / "playwright" / "__init__.py")
    _write(site / "playwright" / "sync_api.py", _FAKE_SYNC_API)
    _write(site / "playwright-1.60.0.dist-info" / "METADATA", "Name: playwright\nVersion: 1.60.0\n")
    for name in ("pyee", "greenlet"):
        _write(site / name / "__init__.py")
    _write(site / "typing_extensions.py")
    _write(site / "playwright" / "driver" / "node", mode=0o755)
    _write(site / "playwright" / "driver" / "package" / "browsers.json", json.dumps({"browsers": [
        {"name": "chromium", "revision": "1223"},
        {"name": "chromium-headless-shell", "revision": "1223"},
        {"name": "ffmpeg", "revision": "1011"}]}))
    _write(root / "browsers" / "chromium-1223" / "chrome-linux64" / "chrome", mode=0o755)
    if ffmpeg:
        _write(root / "browsers" / "ffmpeg-1011" / "ffmpeg-linux", mode=0o755)
    if lib:
        (root / "lib").mkdir()
    root.chmod(0o755)


@contextlib.contextmanager
def _sandbox(**options):
    """A temporary component root and an AR Python without Playwright; restores sys.path and modules."""
    saved_path = list(sys.path)
    saved_modules = {name: sys.modules.pop(name) for name in list(sys.modules)
                     if name.split(".")[0] == "playwright"}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve() / "browser-control"
        _build(root, **options)
        environment = {"AR_COMPONENT_ROOT": os.fspath(root.parent), "AR_PLAYWRIGHT_EXECUTABLE": ""}
        try:
            with mock.patch.dict(os.environ, environment), \
                    mock.patch.object(isolated, "_appended_site", None), \
                    mock.patch.object(browser_control, "_package_version", lambda name: None):
                yield root
        finally:
            sys.path[:] = saved_path
            for name in [item for item in sys.modules if item.split(".")[0] == "playwright"]:
                del sys.modules[name]
            sys.modules.update(saved_modules)


def _factory():
    return browser_control.DefaultBrowserDriverFactory("playwright")


def _open(**options):
    return _factory().open_session(
        viewport=(1280, 720), navigation_policy=browser_control.BrowserNavigationPolicy(), **options)


def test_valid_runtime_is_discovered_without_touching_sys_path():
    with _sandbox() as root:
        before = list(sys.path)
        runtime, reason = isolated.discover()
        assert reason == "" and runtime.ffmpeg and runtime.lib is None
        assert runtime.chromium == os.fspath(root / "browsers/chromium-1223/chrome-linux64/chrome")
        assert _factory().availability()[0].available
        assert sys.path == before


def test_incomplete_or_unsafe_runtimes_are_refused():
    def rewrite(relative, text):
        return lambda root: (root / relative).write_text(text, encoding="utf-8")

    def link(relative):
        def apply(root):
            target = root / relative
            moved = root.parent / "moved"
            target.rename(moved)
            target.symlink_to(moved)
        return apply

    breakages = [
        lambda root: (root / "runtime.json").unlink(),
        rewrite("runtime.json", "{"),
        rewrite("runtime.json", "x" * 5000),
        rewrite("runtime.json", json.dumps({"schema_version": 1, "component_id": "tools.browser-control",
                                            "playwright": "1.59.0", "chromium_revision": "1223"})),
        rewrite("site-packages/playwright-1.60.0.dist-info/METADATA", "Name: playwright\nVersion: 1.59.0\n"),
        rewrite("site-packages/playwright/driver/package/browsers.json",
                json.dumps({"browsers": [{"name": "chromium", "revision": "1"}]})),
        lambda root: (root / "site-packages/playwright/driver/node").unlink(),
        lambda root: (root / "browsers/chromium-1223/chrome-linux64/chrome").unlink(),
        link("runtime.json"), link("site-packages"), link("browsers"),
    ]
    if os.name != "nt":
        breakages += [lambda root: root.chmod(0o777), lambda root: (root / "runtime.json").chmod(0o664)]
    for index, breakage in enumerate(breakages):
        with _sandbox() as root:
            breakage(root)
            runtime, reason = isolated.discover()
            assert runtime is None and reason, index
            assert not _factory().availability()[0].available, index
    with _sandbox() as root:
        moved = root.parent / "real"
        root.rename(moved)
        root.symlink_to(moved)
        assert isolated.discover()[0] is None


def test_working_installed_playwright_keeps_priority():
    with _sandbox():
        with mock.patch.object(browser_control, "_package_version", lambda name: "1.60.0"), \
                mock.patch.object(browser_control, "_find_playwright_executable", lambda **kw: "/image/chrome"), \
                mock.patch.object(browser_control, "_PlaywrightSessionDriver") as driver:
            _open()
        assert driver.call_args.kwargs["playwright_executable"] == "/image/chrome"
        assert "isolated_runtime" not in driver.call_args.kwargs


def test_open_appends_once_scopes_environment_and_library_path():
    with _sandbox(lib=True) as root, mock.patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": "/before",
                                                                 "LD_LIBRARY_PATH": "/system"}):
        site = os.fspath(root / "site-packages")
        first_path = sys.path[0]
        for _ in range(2):
            assert _open(record_video=True).close()
        assert sys.path.count(site) == 1 and sys.path[-1] == site and sys.path[0] == first_path
        calls = sys.modules["playwright.sync_api"].calls
        assert calls["browsers_path"] == [os.fspath(root / "browsers")] * 2
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "/before"
        assert os.environ["LD_LIBRARY_PATH"] == "/system"
        launched = calls["launch"][0]
        assert launched["env"]["LD_LIBRARY_PATH"] == os.fspath(root / "lib") + os.pathsep + "/system"
        assert launched["executable_path"].startswith(os.fspath(root / "browsers"))
        calls["fail_start"] = True
        try:
            isolated.start_playwright(isolated.discover()[0])
        except RuntimeError:
            pass
        else:
            raise AssertionError("start should fail")
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "/before"


def test_recording_without_ffmpeg_is_refused_before_launch():
    with _sandbox(ffmpeg=False) as root:
        try:
            _open(record_video=True)
        except browser_control.BrowserControlUnavailable as error:
            assert "ffmpeg" in str(error)
        else:
            raise AssertionError("recording should be refused")
        assert os.fspath(root / "site-packages") not in sys.path
        assert _open().close()


def test_catalog_marks_browser_control_ready_only_with_a_runtime():
    catalog = {"shared_dependency_groups": [], "components": [{
        "id": "tools.browser-control", "install_method": "python_bundle", "depends_on": [],
        "shared_dependency_groups": [], "target": {"qualification_status": "qualified"}}]}

    def project(**extra):
        return _component_installability_projection(
            catalog, {"components": {}, "shared_dependency_groups": {}},
            qualified_native_ids=frozenset(), qualified_pack_ids=frozenset(),
            shared_python_group_ids=frozenset(), native_driver_composed=False,
            pack_driver_composed=False, **extra)["tools.browser-control"]

    with _sandbox() as root:
        before = project()
        ready = project(isolated_ready_ids=_isolated_ready_component_ids())
        assert before["status"] == "blocked" and before["blockers"]
        assert (ready["status"], ready["action_required"], ready["shared_groups_ready"], ready["blockers"]) == (
            "ready", False, True, [])
        assert set(ready) == set(before) and ready["lifecycle"] == before["lifecycle"]
        (root / "runtime.json").unlink()
        assert project(isolated_ready_ids=_isolated_ready_component_ids()) == before
