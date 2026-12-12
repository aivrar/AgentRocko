"""Baby step 8, step 5, sw21 set 2: every kind-A interpreter lookup under a wrapped server.

Kind A (group_launch.base_interpreter()): the image's direct interpreter, for what runs in a sandbox that binds only
/usr, for supervisors that launch their engine through their own wrapper and check for the direct AR interpreter, and
for installers and builders. Kind B (sys.executable): the server's own environment. The parents here are real wrapped
interpreters (test_sandbox_interpreter_sw21.wrapped_environment), selected through a real selection record where a
launch goes through launch_argv; the children are real.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import agent_rocko
from agent_rocko import group_launch
from agent_rocko import workspace_commands as commands
from .test_sandbox_interpreter_sw21 import real, wrapped_environment
from .test_workspace_commands import fixture, run

IMAGE = os.path.realpath(sys.executable)
SOURCE = Path(agent_rocko.__file__).resolve().parents[2]  # The tree holding src/ and engines/.


def selected_wrapped_environment(root: Path) -> tuple[Path, dict]:
    """A wrapped environment under a component root's .python-env, with the selection record naming it."""
    environment = wrapped_environment(root / "component")
    selected = root / "component" / ".python-env"
    selected.mkdir()
    env_id = "a" * 32
    environment.rename(selected / env_id)
    environment = selected / env_id
    receipt = json.loads((environment / group_launch.RECEIPT).read_text())
    from agent_rocko.python_environment import LAUNCHER
    (environment / "bin" / "python").write_text(LAUNCHER.format(  # The launcher names its folder: written again.
        python=IMAGE, launcher=Path(group_launch.__file__).resolve(), environment=environment), encoding="utf-8")
    receipt["environment"] = environment.name
    receipt["identity"] = group_launch.identity(str(environment))
    data = json.dumps(receipt).encode()
    (environment / group_launch.RECEIPT).write_bytes(data)
    (selected / group_launch.SELECTED).write_text(json.dumps(
        {"environment": environment.name, "receipt_sha256": hashlib.sha256(data).hexdigest()}))
    for name in ("state", "cache", "run", "log"):
        (root / name).mkdir()
    return environment, {"AR_COMPONENT_ROOT": str(root / "component"), "AR_STATE_ROOT": str(root / "state"),
                         "AR_CACHE_ROOT": str(root / "cache"), "AR_RUN_ROOT": str(root / "run"),
                         "AR_LOG_ROOT": str(root / "log")}


def run_wrapped(environment: Path, code: str, extra: dict | None = None, *args: str) -> dict:
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/root", "LANG": "C.UTF-8", **(extra or {})}
    done = subprocess.run([str(environment / "bin" / "python"), "-c", code, *args], capture_output=True, text=True,
                          timeout=240, env=env)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


SPEECH = r'''
import json, subprocess, sys
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko import python_environment_use
from agent_rocko.python_environment_use import launch_argv
supervisor = AgentRockoRuntimeSupervisor.from_environment()
python_environment_use.IMAGE_PYTHON = str(supervisor.python_executable)
supervisor._validate_runtime()  # The speech gateway's own check, as at its start.
# The gateway's launch command exactly as start() builds it (runtime_supervisor.py: command, then launch_argv),
# up to the point it would exec: the engine is not started and no model is loaded.
command = launch_argv([str(supervisor.python_executable), str(supervisor.engine_script), "--host", "127.0.0.1",
                       "--port", "1"])
inner = subprocess.run([*command[:5], "-c", "import sys; print(sys.executable)"], capture_output=True, text=True,
                       timeout=60)
print(json.dumps({"python": str(supervisor.python_executable), "command": command, "outer": sys.executable,
                  "inner": inner.stdout.strip(), "inner_error": inner.stderr[-1000:]}))
'''


def test_the_speech_gateway_passes_its_check_and_launches_through_the_selected_environment(tmp_path):
    environment, extra = selected_wrapped_environment(tmp_path)
    got = run_wrapped(environment, SPEECH, {**extra, "AR_INSTALLED_SOURCE": str(SOURCE)})  # AR_PYTHON is not read.
    assert got["outer"] == str(environment / "bin" / "python")
    assert got["python"] == IMAGE  # Kind A, not the server's launcher.
    assert got["command"][:5] == [IMAGE, "-I", "-S", str(Path(group_launch.__file__).resolve()), str(environment)]
    assert got["command"][5:7] == [str(SOURCE / "engines/tts_server/server/tts_api_server.py"), "--host"]
    assert got["inner"] == str(environment / "bin" / "python"), got["inner_error"]  # The engine runs wrapped (kind B).


SUPERVISORS = r'''
import inspect, json, sys
from types import SimpleNamespace
from agent_rocko.group_launch import base_interpreter
from agent_rocko import comfy_private_supervisor, omni_private_worker, omni_runtime_supervisor, runtime_supervisor
from agent_rocko.optional_comfy_runtime import OptionalComfyRuntime
defaults = {}
for module in (runtime_supervisor, omni_runtime_supervisor, omni_private_worker, comfy_private_supervisor):
    for cls_name, cls in vars(module).items():
        if inspect.isclass(cls) and cls.__module__ == module.__name__ and "__init__" in vars(cls):
            parameter = inspect.signature(cls.__init__).parameters.get("python_executable")
            if parameter is not None and parameter.default is not inspect.Parameter.empty:
                defaults[f"{module.__name__}.{cls_name}"] = str(parameter.default)
area = sys.argv[1]
scopes = SimpleNamespace(selected=lambda component: None, root=area, component_root=area, pack_manager_factory=None)
configuration = SimpleNamespace(instance_id="comfy-test", as_dict=lambda: {"instance_id": "comfy-test"})
refused = None
try:  # Bundled ComfyUI's binding, as the directory hands it its interpreter (comfy_private_supervisor.py).
    OptionalComfyRuntime(scopes, area, configuration, source_root=area, python_executable=defaults[
        "agent_rocko.comfy_private_supervisor.ComfySupervisorDirectory"])
except ValueError as error:
    refused = str(error)
# Each supervisor's own check, on a stand-in holding the interpreter it is given: the check may stop at a later step
# (the stand-in has nothing else), never at "the direct AR interpreter".
from pathlib import Path
checks = {}
for name, method in (("speech", runtime_supervisor.AgentRockoRuntimeSupervisor._validate_runtime),
                     ("minimax", omni_runtime_supervisor.MiniMaxMusic3Supervisor._validate),
                     ("omni", omni_private_worker.OmniPrivateWorkerSupervisor._validate_runtime),
                     ("comfy", comfy_private_supervisor.ComfyPrivateSupervisor._validate)):
    stand_in = SimpleNamespace(python_executable=Path(base_interpreter()).resolve(strict=False), require_linux=True,
                               optional_runtime=None)
    try:
        method(stand_in)
        checks[name] = "passed"
    except Exception as error:
        checks[name] = f"{type(error).__name__}: {error}"
print(json.dumps({"defaults": defaults, "base": base_interpreter(), "comfy_refused": refused, "checks": checks}))
'''


def test_every_supervisor_takes_the_image_interpreter_and_bundled_comfy_is_not_refused(tmp_path):
    environment = wrapped_environment(tmp_path)
    area = tmp_path / "area"
    area.mkdir()
    got = run_wrapped(environment, SUPERVISORS, None, str(area))
    assert got["base"] == IMAGE
    assert len(got["defaults"]) == 6, got["defaults"]  # Speech, MiniMax, two Omni, two Comfy.
    assert set(got["defaults"].values()) == {IMAGE}, got["defaults"]
    assert got["comfy_refused"] is None
    for name, outcome in got["checks"].items():
        assert "direct" not in outcome and "active AR" not in outcome, (name, outcome)
        assert outcome.startswith(("passed", "AttributeError", "RuntimeError", "ComfySupervisorError",
                                   "OmniPrivateWorkerUnavailable")), (name, outcome)


def test_a_workspace_run_starts_its_worker_on_the_image_interpreter(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(commands, "base_interpreter", lambda: "/image/python")  # Which name the start uses.
    assert run(services, context).ok
    argv = native.calls[0][1]
    assert argv[:3] == ["/image/python", "-I", "-B"] and argv[3].endswith("workspace_run_worker.py")


WORKSPACE = r'''
import json, subprocess, sys
from pathlib import Path
from agent_rocko import workspace_commands
from agent_rocko.group_launch import base_interpreter
project, marker = sys.argv[1], sys.argv[2]
worker = Path(workspace_commands.__file__).resolve().with_name("workspace_run_worker.py")
# The worker's command line as workspace_commands builds it, on the interpreter it now names.
done = subprocess.run([base_interpreter(), "-I", "-B", str(worker), "--workspace", project, "--timeout", "30",
                       "--cpu-millicores", "1000", "--memory-bytes", str(512 * 1024 * 1024), "--copied-marker",
                       marker, "--command", json.dumps(["python", "test_it.py"])],
                      capture_output=True, text=True, timeout=120, cwd=worker.parent)
print(json.dumps({"returncode": done.returncode, "stdout": done.stdout[-3000:], "stderr": done.stderr[-2000:],
                  "outer": sys.executable}))
'''


@real
def test_a_wrapped_server_s_workspace_run_completes_in_the_real_sandbox(tmp_path):
    environment = wrapped_environment(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "test_it.py").write_text("import sys; print('ran', sys.version_info[:2])\n")
    got = run_wrapped(environment, WORKSPACE, None, str(project), str(tmp_path / "copied"))
    assert got["outer"] == str(environment / "bin" / "python")
    result = json.loads(got["stdout"].strip().splitlines()[-1])
    assert result["outcome"] == "completed", result
    assert "ran (3, 14)" in result["log_tail"], result


def test_the_comfy_directory_factory_names_the_image_interpreter_and_ignores_ar_python(tmp_path, monkeypatch):
    """comfy_private_supervisor.py: from_environment hands kind A to the directory, never AR_PYTHON (a stale or
    different value there must not reach Comfy's interpreter check)."""
    from agent_rocko import comfy_private_supervisor as comfy
    source = tmp_path / "source"
    source.mkdir()
    for name, value in (("AR_COMFY_SOURCE_ROOT", source), ("AR_CACHE_ROOT", tmp_path / "cache"),
                        ("AR_LOG_ROOT", tmp_path / "log"), ("AR_PYTHON", tmp_path / "elsewhere" / "python3")):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setattr(comfy, "base_interpreter", lambda: "/image/python")
    directory = comfy.ComfySupervisorDirectory.from_environment(
        defer_reconcile=True, state_root=tmp_path / "state", containment=object(), lifecycle=object(),
        resource_broker=None, operation_log=None)
    assert directory.python_executable == Path("/image/python")
