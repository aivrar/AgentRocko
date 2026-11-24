"""Baby step 8, step 5 (S1/S1b): AR always boots, an interrupted start does not cost the wrapped start for good, and a
broken environment does not make AR alternate forever. A wrapped start that did not serve is followed by one unwrapped
start; the follow then checks the environment in full once and allows one more wrapped start; a second wrapped start in
a row that does not serve keeps AR unwrapped (one row per start) until a new selection or a repair that rebuilt it.
Real children: start.sh's own server-start lines in bash, the real server-start command, the environment's real
launcher and wrapper, and the real follow thread; the server is a stand-in run_service.py that dies before serving or
calls the same serving() AR's listener calls and waits for the follow."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import agent_rocko.python_environment_use as use
from tests.foundation.test_python_environment_use_w6 import _state, ar  # noqa: F401 (the installation fixture)

ROOT = Path(__file__).resolve().parents[2]
START = (ROOT / "packaging/linux/start.sh").read_text(encoding="utf-8")
SERVER = """import json, os, sys
sys.path.insert(0, os.environ["STANDIN_AR_SRC"])
import agent_rocko.python_environment_use as use
wrapped = os.environ.get("AR_PYTHON_ENVIRONMENT") is not None
if wrapped and os.environ.get("STANDIN_SERVER_FAIL"):
    sys.exit(1)  # The environment's packages are damaged, or AR was stopped: the server never serves.
class FileLog:
    def emit(self, **row):
        with open(os.environ["STANDIN_LOG"], "a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, default=str) + "\\n")
use.configure(operation_log=FileLog())
follow = use.StartupFollow()
follow.start()
follow.serving()  # The point AR serves.
follow._thread.join(120)
print("served", "wrapped" if wrapped else "unwrapped")
"""
# The image's interpreter: the server-start command runs from this checkout's source (not an installed copy); the
# unwrapped server start runs the image's own interpreter on run_service.py.
IMAGE = """#!/bin/sh
if [ "$3" = "-m" ] && [ "$4" = "agent_rocko.python_environment_use" ]; then
  exec {python} -B -m agent_rocko.python_environment_use "$5"
fi
shift 4
exec {python} "$@"
"""


def _start(ar, *, fail: bool) -> subprocess.CompletedProcess:
    source = ar.tmp / "installed-source"
    (source / "packaging/linux").mkdir(parents=True, exist_ok=True)
    (source / "packaging/linux/run_service.py").write_text(SERVER, encoding="utf-8")
    image = ar.tmp / "image-python"
    image.write_text(IMAGE.format(python=sys.executable), encoding="utf-8")
    image.chmod(0o755)
    block = START[START.index("export AR_PYTHON_ENVIRONMENT_START=1"):]
    script = ("set -Eeuo pipefail\nar_bootstrap_stage() { echo \"stage $1\" >&2; }\n"
              f"AR_PYTHON={image}\nAR_INSTALLED_SOURCE={source}\nAR_CHECKPOINT=/c.json\nAR_HOST=127.0.0.1\n"
              "AR_PORT=10190\n" + block)
    env = {"PATH": os.environ["PATH"], "AR_COMPONENT_ROOT": str(ar.tmp / "components"), "AR_PAYLOAD_HOME": "0",
           "AR_CACHE_ROOT": str(ar.tmp / "cache"), "PYTHONPATH": str(ROOT / "src"), "STANDIN_AR_SRC": str(ROOT / "src"),
           "STANDIN_LOG": str(ar.tmp / "log.jsonl")}
    if fail:
        env["STANDIN_SERVER_FAIL"] = "1"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=180, env=env, check=False)


def _server_rows(ar) -> list[tuple[str, str | None]]:
    path = ar.tmp / "log.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [(row["details"]["code"], row["details"].get("found")) for row in rows
            if row["event_type"] == "python.environment.server"]


def _mark(ar) -> dict | None:
    path = ar.root / use.SERVER_ATTEMPT
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def test_s1b_stopped_once_before_serving_then_unwrapped_checked_and_wrapped_again(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    first = _start(ar, fail=True)  # Wrapped; stopped before it served.
    assert first.returncode == 1 and "stage python_serve_environment" in first.stderr
    assert _mark(ar) == {"environment": folder.name, "attempt": True, "failures": 0, "retry": False}
    second = _start(ar, fail=False)
    assert second.returncode == 0 and second.stdout.strip() == "served unwrapped", second.stderr
    assert "the last start through it did not serve" in second.stderr
    assert _server_rows(ar) == [("server_checked", "in_order")]  # The follow checked it in full, once.
    assert _mark(ar) == {"environment": folder.name, "attempt": False, "failures": 1, "retry": True}
    third = _start(ar, fail=False)
    assert third.returncode == 0 and third.stdout.strip() == "served wrapped", third.stderr
    assert _mark(ar) is None  # A wrapped start that serves leaves no mark.
    assert _server_rows(ar) == [("server_checked", "in_order")]


def test_s1b_failing_twice_stays_unwrapped_with_a_row_each_start_until_a_new_selection(ar):
    use.Activation().run(_state("python.one"))
    assert _start(ar, fail=True).returncode == 1  # Wrapped, did not serve (1).
    assert _start(ar, fail=True).stdout.strip() == "served unwrapped"  # Checked: in order; one more try.
    assert _start(ar, fail=True).returncode == 1  # Wrapped again, did not serve (2 in a row).
    for _ in range(2):
        stays = _start(ar, fail=True)
        assert stays.returncode == 0 and stays.stdout.strip() == "served unwrapped", stays.stderr
    assert _server_rows(ar) == [("server_checked", "in_order"), ("server_not_carried", None),
                                ("server_not_carried", None)]  # No second check: no alternating.
    assert _mark(ar)["failures"] == 2
    new = ar.root / use.Activation().run(_state("python.one", "python.two"))["environment"]
    good = _start(ar, fail=False)
    assert good.stdout.strip() == "served wrapped", good.stderr
    assert _mark(ar) is None and new.is_dir()


def test_s1b_a_repair_that_rebuilt_it_lets_the_next_start_try_again(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (ar.root / use.SERVER_ATTEMPT).write_text(json.dumps(
        {"environment": folder.name, "attempt": False, "failures": 2, "retry": False}), encoding="utf-8")
    use.Activation().repair(folder, "unusable")  # A launch site's repair.
    assert _mark(ar) is None


def test_s1_a_mark_for_an_environment_no_longer_selected_does_not_hold_the_new_one_back(ar):
    use.Activation().run(_state("python.one"))
    (ar.root / use.SERVER_ATTEMPT).write_text(json.dumps(
        {"environment": "an-older-environment", "attempt": False, "failures": 2, "retry": False}), encoding="utf-8")
    good = _start(ar, fail=False)
    assert good.stdout.strip() == "served wrapped", good.stderr
    assert _mark(ar) is None
