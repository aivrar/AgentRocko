"""Baby step 8, rule F6: the five starts that run a user's programs or build tools get exactly today's environment outside
an AR Python environment (no AR_PYTHON_ENVIRONMENT), and inside one the same environment without PYTHONPATH and
AR_PYTHON_ENVIRONMENT. Each start is called through the smallest real function that holds it."""
from __future__ import annotations

import os
import subprocess
import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

SELECTION = ("PYTHONPATH", "AR_PYTHON_ENVIRONMENT")


class Patched:
    """A module with some names replaced. Set on the one module under test, so nothing else sees the replacement."""

    def __init__(self, real, **replaced):
        self._real = real
        self.__dict__.update(replaced)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture(params=["outside", "inside"])
def where(request, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/ar-test/pythonpath")
    monkeypatch.setenv("AR_TEST_KEEP", "1")
    monkeypatch.delenv("AR_PYTHON_ENVIRONMENT", raising=False)
    if request.param == "inside":
        monkeypatch.setenv("AR_PYTHON_ENVIRONMENT", "/ar-test/env")
    return request.param


def inside_expected():
    """The process environment without the two names the wrapper sets."""
    return {key: value for key, value in os.environ.items() if key not in SELECTION}


def selection_gone_rest_kept(env):
    assert not set(SELECTION) & set(env)
    assert env["AR_TEST_KEEP"] == "1"


def test_helper_is_none_without_the_marker_and_the_filtered_copy_with_it():
    from agent_rocko.python_environment_use import environment_without_selection
    assert environment_without_selection({"PYTHONPATH": "/p", "PATH": "/bin"}) is None
    base = {"PYTHONPATH": "/p", "AR_PYTHON_ENVIRONMENT": "/e", "PATH": "/bin", "KEEP": "1"}
    copy = environment_without_selection(base)
    assert copy == {"PATH": "/bin", "KEEP": "1"} and copy is not base
    assert base["PYTHONPATH"] == "/p" and base["AR_PYTHON_ENVIRONMENT"] == "/e"  # The base itself is not changed.


def test_cli_job_runner_git_child_environment(tmp_path, where):
    # Calls _git (real function, real git child, an alias running `env`) down both its paths: Popen and, with
    # input_bytes, subprocess.run. Stubs nothing.
    from agent_rocko.cli_job_runner import _git
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for branch, extra in (("popen", {}), ("run", {"input_bytes": b""})):
        shown = _git(tmp_path, "-c", "alias.showenv=!env", "showenv", **extra).decode()
        env = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
        if where == "outside":
            assert env.get("PYTHONPATH") == "/ar-test/pythonpath", branch  # Inherited, as today.
            assert env["AR_TEST_KEEP"] == "1", branch
        else:
            assert "PYTHONPATH" not in env and "AR_PYTHON_ENVIRONMENT" not in env, branch
            assert env["AR_TEST_KEEP"] == "1", branch


def test_workspace_materialization_windows_git_environment(where, monkeypatch):
    # Calls _person_git_settings (real); stubs shutil.which (a git.exe exists) and subprocess.run (records its kwargs,
    # returns one setting) in that module only.
    import agent_rocko.workspace_materialization as materialization
    seen = []

    def run(command, **options):
        seen.append((command, options))
        return subprocess.CompletedProcess(command, 0, stdout="core.autocrlf true\n", stderr="")
    monkeypatch.setattr(materialization, "shutil", Patched(materialization.shutil, which=lambda *a, **k: "/ar-test/git.exe"))
    monkeypatch.setattr(materialization, "subprocess", Patched(subprocess, run=run))
    assert materialization._person_git_settings("/ar-test/project") == (("core.autocrlf", "true"),)
    (command, options), = seen
    assert command[0] == "/ar-test/git.exe"
    if where == "outside":
        assert options.get("env") is None  # The child inherits, so it still has PYTHONPATH.
    else:
        selection_gone_rest_kept(options["env"])
        assert options["env"] == inside_expected()


def test_optional_native_preparation_environment(tmp_path, where, monkeypatch):
    # Calls ParentOwnedPreparationRunner.run (real; built with object.__new__ and its log root, as test_optional_pack_
    # releases does, because __init__ needs a lease receipt and a process-group leader); stubs Popen in that module only.
    import agent_rocko.optional_native_installation as installation
    seen = []

    class Stop(Exception):
        pass

    def popen(arguments, **options):
        seen.append(options)
        raise Stop()
    runner = object.__new__(installation.ParentOwnedPreparationRunner)
    runner.root = tmp_path
    monkeypatch.setattr(installation, "subprocess", Patched(subprocess, Popen=popen))
    with pytest.raises(Stop):
        runner.run("version-probe", ["/ar-test/tool"], cwd=tmp_path, timeout_seconds=5,
                   environment_overrides={"LD_LIBRARY_PATH": "/ar-test/lib"})
    env = seen[0]["env"]
    assert env["LD_LIBRARY_PATH"] == "/ar-test/lib"
    if where == "outside":
        assert env == {**os.environ, "LD_LIBRARY_PATH": "/ar-test/lib"}  # What dict(os.environ) plus the override gave.
        assert env["PYTHONPATH"] == "/ar-test/pythonpath"
    else:
        selection_gone_rest_kept(env)
        assert env == {**inside_expected(), "LD_LIBRARY_PATH": "/ar-test/lib"}


def test_lm_studio_sdk_child_environment(tmp_path, where, monkeypatch):
    # Calls LMStudioJavaScriptSDK.call (real object, real constructor with a node path that is never run); stubs Popen in
    # that module only: it records its kwargs and raises OSError, which call() turns into PublicSDKError.
    import agent_rocko.lm_studio_js_sdk as sdk_module
    monkeypatch.setenv("NODE_OPTIONS", "--ar-test")
    monkeypatch.setenv("NODE_PATH", "/ar-test/node")
    seen = []

    def popen(arguments, **options):
        seen.append(options)
        raise OSError("the child is not started")
    monkeypatch.setattr(sdk_module, "subprocess", Patched(subprocess, Popen=popen))
    sdk = sdk_module.LMStudioJavaScriptSDK(node=tmp_path / "node")
    with pytest.raises(sdk_module.PublicSDKError):
        sdk.call("inspect", "http://127.0.0.1:1234", timeout=5)
    env = seen[0]["env"]
    wanted = {key: value for key, value in os.environ.items() if key not in {"NODE_OPTIONS", "NODE_PATH"}}
    if where == "outside":
        assert env == {**wanted, "WS_NO_BUFFER_UTIL": "1", "WS_NO_UTF_8_VALIDATE": "1"}  # As the live code built it.
        assert env["PYTHONPATH"] == "/ar-test/pythonpath"
    else:
        selection_gone_rest_kept(env)
        assert env == {**{k: v for k, v in wanted.items() if k not in SELECTION},
                       "WS_NO_BUFFER_UTIL": "1", "WS_NO_UTF_8_VALIDATE": "1"}
    assert "NODE_OPTIONS" not in env and "NODE_PATH" not in env


def test_browser_playwright_launch_arguments(where, monkeypatch):
    # Calls _PlaywrightSessionDriver.__init__ (real; its own local connection proxy starts and is closed); stubs the
    # playwright package in sys.modules as test_browser_visible_launch does and records chromium.launch's kwargs.
    from agent_rocko import browser_control
    package, module, runtime = ModuleType("playwright"), ModuleType("playwright.sync_api"), MagicMock()
    package.__path__ = []
    module.sync_playwright = MagicMock()
    module.sync_playwright.return_value.start.return_value = runtime
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", module)
    driver = browser_control._PlaywrightSessionDriver(
        backend_id="playwright", viewport=(900, 700), navigation_policy=browser_control.BrowserNavigationPolicy(),
        playwright_executable="/ar-test/chromium")
    try:
        launch_arguments = runtime.chromium.launch.call_args.kwargs
    finally:
        driver.close()
    assert launch_arguments["executable_path"] == "/ar-test/chromium" and launch_arguments["headless"] is True
    if where == "outside":
        assert "env" not in launch_arguments  # Playwright then gives the browser the process's environment itself.
    else:
        selection_gone_rest_kept(launch_arguments["env"])
        assert launch_arguments["env"] == inside_expected()
