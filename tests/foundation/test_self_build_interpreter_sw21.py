"""Baby step 8, step 5, sw21 set 3 (SAFETY_PATHS rows: the interpreter lookup only, every check unchanged).

self_build_behavioral_qualification.py finds its sandbox interpreter through group_launch.base_interpreter() (loaded
beside it, since it also runs by path); self_build_baseline.py and production_self_build.py start their checkers on
it. The "/usr" check itself is untouched: a wrapped server's launcher still could not pass it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_rocko import production_self_build, self_build_baseline
from .test_production_behavioral_gate import authority as authority  # noqa: F401 (fixture)
from .test_sandbox_interpreter_sw21 import real, wrapped_environment
from .test_self_build_baseline import candidate as candidate  # noqa: F401 (fixture)

IMAGE = os.path.realpath(sys.executable)
QUALIFY = r'''
import importlib.util, json, sys
from pathlib import Path
from agent_rocko import self_build_behavioral_qualification as installed
# As workspace_run_worker.py and the baseline start it: the file by path, outside the package, in a process whose
# sys.executable is the wrapped server's launcher.
spec = importlib.util.spec_from_file_location("owned_workspace_sandbox", installed.__file__)
sandbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sandbox)
result = sandbox.qualify(sys.argv[1], workspace_command=["python", "test_it.py"], workspace_timeout_seconds=30)
print(json.dumps({"outer": sys.executable, "outcome": result["outcome"], "log_tail": result.get("log_tail", ""),
                  "reason": result.get("reason")}))
'''


@real
def test_the_sandbox_python_is_the_image_s_own_even_when_the_qualifier_runs_wrapped(tmp_path):
    environment = wrapped_environment(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "test_it.py").write_text("import sys; print('ran', sys.executable)\n")
    done = subprocess.run([str(environment / "bin" / "python"), "-c", QUALIFY, str(project)], capture_output=True,
                          text=True, timeout=240, env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/root"})
    assert done.returncode == 0, done.stderr[-3000:]
    got = json.loads(done.stdout.strip().splitlines()[-1])
    assert got["outer"] == str(environment / "bin" / "python")
    assert got["outcome"] == "completed", got  # Not "sandbox Python must reside under /usr".
    assert "ran " in got["log_tail"], got


class _Stop(Exception):
    pass


def test_the_baseline_starts_its_checker_on_the_image_interpreter(candidate, monkeypatch):  # noqa: F811
    owner, plan, build = candidate
    seen = []

    def run_admitted(self, receipt, argv, **kwargs):
        seen.append(list(argv))
        raise _Stop()

    monkeypatch.setattr(self_build_baseline, "base_interpreter", lambda: "/image/python")
    monkeypatch.setattr("agent_rocko.self_build_baseline.ResourceGovernedNativeProcessRunner.run_admitted",
                        run_admitted)
    try:
        owner.baseline(build.candidate_id)
    except _Stop:
        pass
    assert seen and seen[0][:3] == ["/image/python", "-I", "-B"], seen
    assert seen[0][3].endswith("self_build_behavioral_qualification.py")


def test_the_qualification_executor_is_given_the_image_interpreter(candidate, monkeypatch, tmp_path):  # noqa: F811
    owner, plan, build = candidate
    marker = tmp_path / "usr-python"
    marker.write_bytes(b"")
    given = []

    class Executor:
        def __init__(self, *args, executable_paths, **kwargs):
            given.append(dict(executable_paths))
            raise _Stop()

    journal = {"qualification_outcome": None, "qualification_started_at_ns": 1, "operation_id": "op",
               "prepared": {}}
    monkeypatch.setattr(type(owner), "_read_for_update", lambda self, candidate_id: journal)
    monkeypatch.setattr(type(owner), "_resource_requests", lambda self, **kwargs: ())
    monkeypatch.setattr(production_self_build, "IndependentMediatedSelfBuildPlanCompiler",
                        lambda *args: type("Compiler", (), {"compile": lambda self, prepared: None})())
    monkeypatch.setattr(production_self_build, "base_interpreter", lambda: str(marker))
    monkeypatch.setattr(production_self_build, "SelfBuildQualificationExecutor", Executor)
    with pytest.raises(_Stop):
        owner._qualify(build.candidate_id)
    assert given == [{"python": marker.resolve()}]
