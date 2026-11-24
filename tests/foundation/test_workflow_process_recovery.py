"""Recover durable workflows after an abrupt process exit, without model services."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
CHILD = r'''
import json
import os
from pathlib import Path
import sys

from tests.foundation.test_orchestration_workflow import _Scenario

root, phase, case = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
scenario = _Scenario(root, mode="repair" if case == "repair" else "approved",
                     create_capsules=phase == "interrupt")
calls = root / "provider-calls"
calls.mkdir(exist_ok=True)
for adapter in (scenario.worker, scenario.reviewer):
    original = adapter.reply
    def reply(document, original=original):
        name = document["assignment"]["workload_id"]
        # Exclusive durable records expose duplicate dispatch across processes.
        with (calls / f'{document["round_index"]}-{name}.json').open("x") as stream:
            json.dump(document, stream)
            stream.flush()
            os.fsync(stream.fileno())
        if case == "uncertain" and phase == "interrupt":
            os._exit(82)  # Provider started; no outcome has been recorded.
        return original(document)
    adapter.reply = reply

if phase == "interrupt":
    scenario.create(max_workers=1 if case == "uncertain" else 2)
    original_run = scenario.fabric.run_operation
    def interrupted(**kwargs):
        result = original_run(**kwargs)
        assert result["operation"]["status"] in {"completed", "failed"}
        if case == "cancel":
            scenario.control("cancel")
        with (root / "before.json").open("x") as stream:
            json.dump(result, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os._exit(82)  # Deliberately bypass all controller and lease cleanup.
    scenario.fabric.run_operation = interrupted
    scenario.run()
    raise AssertionError("Interruption boundary was not reached")

result = scenario.controller.run(workflow_id=scenario.workflow_id, run_id="new-process")
if case == "uncertain":
    assert result["status"] == "blocked", result
    assert result["reason"] == "ar_restarted", result  # 319a: a restart's stop says so
    assert sorted(path.stem for path in calls.iterdir()) == ["0-wa"]
    again = scenario.controller.run(workflow_id=scenario.workflow_id, run_id="uncertain-replay")
    assert again["status"] == result["status"]
    assert sorted(path.stem for path in calls.iterdir()) == ["0-wa"]
    resources = scenario.broker.snapshot()
    counts = {key:resources[key] for key in (
        "active_count", "active_activity_count", "active_process_count", "cleanup_required_count")}
    assert all(value == 0 for value in counts.values()), counts
    print(json.dumps({"status":result["status"], "reason":result["reason"],
                      "uncertain_work_not_repeated":True, "resources":counts}))
    raise SystemExit(0)
before = json.loads((root / "before.json").read_text())
expected = "cancelled" if case == "cancel" else "accepted"
assert result["status"] == expected, result
old_operation = scenario.fabric.operation(before["operation"]["operation_id"])
assert old_operation["outputs"] == before["outputs"]
assert len(result["rounds"]) == (2 if case == "repair" else 1)
counts = sorted(path.stem for path in calls.iterdir())
assert counts == sorted(["0-wa", "0-wb", "0-ra", "0-rb"] +
                        (["1-wa", "1-ra"] if case == "repair" else [])), counts
again = scenario.controller.run(workflow_id=scenario.workflow_id, run_id="terminal-replay")
assert again["status"] == expected
assert sorted(path.stem for path in calls.iterdir()) == counts
resources = scenario.broker.snapshot()
for key in ("active_count", "active_activity_count", "active_process_count", "cleanup_required_count"):
    assert resources[key] == 0, resources
print(json.dumps({"status": result["status"], "calls": counts, "resources_clear": True}))
'''


@pytest.mark.parametrize("case", ["approved", "repair", "cancel", "uncertain"])
def test_workflow_recovers_after_process_exit(tmp_path, case):
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(
        (str(ROOT / "src"), str(ROOT), *sys.path),
    ))
    command = [sys.executable, "-B", "-c", CHILD, str(tmp_path)]
    interrupted = subprocess.run(
        [*command, "interrupt", case], cwd=ROOT, env=environment,
        capture_output=True, text=True, timeout=45,
    )
    assert interrupted.returncode == 82, interrupted.stdout + interrupted.stderr
    resumed = subprocess.run(
        [*command, "resume", case], cwd=ROOT, env=environment,
        capture_output=True, text=True, timeout=45,
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    result = json.loads(resumed.stdout)
    print(json.dumps(result))
    assert result["uncertain_work_not_repeated" if case == "uncertain" else "resources_clear"]
