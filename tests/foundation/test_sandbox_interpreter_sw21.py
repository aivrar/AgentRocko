"""Baby step 8, step 5, sw21 set 1: a CLI job's gate starts under a wrapped server.

Under a wrapped start sys.executable is the environment's bin/python, a launcher on the runtimes disk that a job's
sandbox does not bind (bwrap: execvp ...: No such file or directory, exit 1, before any CLI ran). The gate is standard
library only and runs on the image's own interpreter: group_launch.base_interpreter(). The parent here is a real
wrapped interpreter (an environment folder with its receipt, claim, view and launcher), the job a real bwrap with the
binds a job gets, and the CLI a stub program in its own program folder.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agent_rocko
from agent_rocko import group_launch
from agent_rocko.cli_job_sandbox import JobSandbox
from agent_rocko.python_environment import LAUNCHER

real = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                          reason="the job sandbox needs Linux, bwrap and AR's root service user")


def wrapped_environment(root: Path) -> Path:
    """A real environment folder the wrapper accepts: lib (the test's own packages through a .pth, after the view, as
    an environment's lib carries its packages), the view linking AR's package, the claim, the launcher, the receipt."""
    environment = root / "envs" / "wrapped-test"
    for name in ("lib", "view", "bin"):
        (environment / name).mkdir(parents=True)
    (environment / "view" / "agent_rocko").symlink_to(Path(agent_rocko.__file__).resolve().parent)
    (environment / "lib" / "test-paths.pth").write_text(
        "".join(f"{path}\n" for path in sys.path if path and os.path.isdir(path)), encoding="utf-8")
    (environment / group_launch.CLAIM).touch()
    launcher = environment / "bin" / "python"
    launcher.write_text(LAUNCHER.format(python=os.path.realpath(sys.executable),
                                        launcher=Path(group_launch.__file__).resolve(), environment=environment),
                        encoding="utf-8")
    launcher.chmod(0o755)
    receipt = {"schema": group_launch.RECEIPT_SCHEMA, "complete": True, "environment": environment.name,
               "identity": group_launch.identity(str(environment))}
    (environment / group_launch.RECEIPT).write_text(json.dumps(receipt), encoding="utf-8")
    return environment


def run_wrapped(environment: Path, code: str, *args: str) -> dict:
    done = subprocess.run([str(environment / "bin" / "python"), "-c", code, *args], capture_output=True, text=True,
                          timeout=240, env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/root", "LANG": "C.UTF-8"})
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_outside_an_environment_both_names_are_the_same_interpreter():
    assert group_launch.base_interpreter() is sys.executable  # Unwrapped (S1b, S1c, the old image): unchanged.


def test_inside_an_environment_the_base_interpreter_is_the_image_s_own(tmp_path):
    environment = wrapped_environment(tmp_path)
    got = run_wrapped(environment, "import json, os, sys; from agent_rocko import group_launch; "
                                   "print(json.dumps([sys.executable, group_launch.base_interpreter(), "
                                   "os.environ.get('AR_PYTHON_ENVIRONMENT'), "
                                   "getattr(sys, group_launch.STARTED_WITH, None)]))")
    image = os.path.realpath(sys.executable)
    assert got == [str(environment / "bin" / "python"), image, str(environment), image]  # sw21b: the record.


def test_a_plain_venv_keeps_its_own_interpreter(tmp_path):
    """sw21b: a venv made with --copies (as the Claude SDK release is, claude_sdk_upgrade_worker.py) has a
    sys._base_executable that is another file than sys.executable, with no wrapper; it is not wrapped, so
    base_interpreter() is its sys.executable, as before sw21."""
    subprocess.run([sys.executable, "-I", "-m", "venv", "--copies", "--without-pip", str(tmp_path / "venv")], check=True,
                   timeout=120, capture_output=True)
    code = ("import json, sys; from agent_rocko import group_launch; print(json.dumps([sys.executable, "
            "sys._base_executable, group_launch.base_interpreter(), sys.prefix != sys.base_prefix]))")
    done = subprocess.run([str(tmp_path / "venv" / "bin" / "python"), "-c", code], capture_output=True, text=True,
                          timeout=120, env={"PATH": "/usr/bin:/bin", "HOME": "/root",
                                            "PYTHONPATH": str(Path(agent_rocko.__file__).resolve().parents[1])})
    assert done.returncode == 0, done.stderr[-3000:]
    executable, base, chosen, in_venv = json.loads(done.stdout.strip().splitlines()[-1])
    assert in_venv and executable == str(tmp_path / "venv" / "bin" / "python")
    assert os.path.realpath(base) != os.path.realpath(executable)  # The case Codex named: two different files.
    assert chosen == executable


JOB = r'''
import json, os, sys
from pathlib import Path
from agent_rocko import native_cli_provider
from agent_rocko.cli_job_proxy import JobProxy
from agent_rocko.cli_job_sandbox import JobSandbox
area = Path(sys.argv[1])
copy = area / "copy"
copy.mkdir()
folder = area / "stub-cli"
(folder / "bin").mkdir(parents=True)
stub = folder / "bin" / "stub"
stub.write_text("#!/bin/sh\necho stub-ran $(id -u) $(pwd)\n")
stub.chmod(0o755)
# The program paths a job gets (cli_job_runner.py: the gate beside AR's modules, then the CLI's own folder).
gate = Path(native_cli_provider.__file__).with_name("native_cli_launch.py")
box = JobSandbox(provider="codex", copy=copy, job_root=area / "job", program_paths=(gate, folder))
box.prepare()
proxy = JobProxy(box.proxy_socket, on_record=lambda record: None)
proxy.start()
try:
    done = native_cli_provider._run_bounded_process([str(stub)], stdin_bytes=b"", cwd=copy, environment={},
                                                    timeout_seconds=120, cancellation=None,
                                                    contain_process_tree=True, sandbox=box)
finally:
    proxy.close()
    box.remove()
print(json.dumps({"returncode": done.returncode, "stdout": done.stdout.decode(errors="replace"),
                  "stderr": done.stderr.decode(errors="replace")[-2000:], "outer": sys.executable}))
'''


@real
def test_a_cli_job_gate_starts_through_the_real_sandbox_under_a_wrapped_server(tmp_path):
    environment = wrapped_environment(tmp_path)
    area = tmp_path / "area"
    area.mkdir()
    got = run_wrapped(environment, JOB, str(area))
    assert got["outer"] == str(environment / "bin" / "python")  # The server side really is wrapped.
    assert got["returncode"] == 0, got["stderr"]
    assert got["stdout"].split() == ["stub-ran", "1000", str(area / "copy")]  # The job's user, in its copy.
