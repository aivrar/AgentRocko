"""Source338a (baby step 6, build 1): a CLI job killed by signal 9 reads as killed in AR's own record, and recovery
decides exactly as before.

Real durable workflow, AR's real recovery, AR's real job runner in the real sandbox; the CLI is a stand-in script run
as a real child that kills its own process with signal 9 (test_died_job_retries_same_route's fixtures, unchanged).
What these tests add: the run row's exit code and signal, the attempt's failed record (provider_failure unchanged,
the exit facts beside it), the job report's words, and the rows in AR's operation log (the job's start and end, the
recovery round with what it weighed, and the ID links), each tied to the task by its IDs.
"""
from __future__ import annotations

import json

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import model_call_watch
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.provider_failure_receipts import capture_provider_failure
from .test_died_job_retries_same_route import (  # noqa: F401  (fixtures are used by name)
    BACKUP, KILLED, _job_seam, _workflow, dying)
from .test_job_stop_keeps_work import project_area, stand_in  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import WORKFLOW, _failed_record, _rows


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    root = tmp_path / "app-log"
    monkeypatch.setattr(model_call_watch, "_log", OperationDebugLog(root))
    return root


def _of(root, event_type):
    path = root / "operations.jsonl"
    return [row for row in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
            if row["event_type"] == event_type]


def test_exit_facts_read_a_signal_only_from_the_codes_that_say_one():
    assert fab.exit_facts(137) == {"returncode": 137, "signal": 9, "signal_from": "sandbox_exit_code"}
    assert fab.exit_facts(-9) == {"returncode": -9, "signal": 9, "signal_from": "process_signal"}
    assert fab.exit_facts(143) == {"returncode": 143, "signal": 15, "signal_from": "sandbox_exit_code"}
    assert fab.exit_facts(0) == {"returncode": 0} and fab.exit_facts(1) == {"returncode": 1}
    assert fab.exit_facts(200) == {"returncode": 200}, "128 + 72 names no signal a stop or a kill sends"
    assert fab.exit_facts(None) == {} and fab.exit_facts(True) == {} and fab.exit_facts("137") == {}


def test_the_job_report_says_a_signal_only_when_no_stop_of_ar_s_is_recorded():
    base = {"role": "worker", "provider": "codex", "operation": "edit", "code": "cli_exit_error", "patch": None}
    assert fab.stop_said({**base, "stopped_by": None})["reason"] == "the CLI ended with an error", "as before"
    # L3: a negative return code is the process's own report of the signal that ended it: said plainly.
    killed = fab.stop_said({**base, "stopped_by": None, **fab.exit_facts(-9)})
    assert killed["reason"] == ("its CLI's process was ended by signal 9 (SIGKILL), with no stop or cancel of AR's "
                                "recorded for it") and killed["code"] == "cli_exit_error"
    # L3: 137 is the code a process ended by signal 9 leaves, but a CLI can return it itself: only what is known.
    coded = fab.stop_said({**base, "stopped_by": None, **fab.exit_facts(137)})
    assert coded["reason"] == ("its CLI ended with exit code 137, the code a process ended by signal 9 (SIGKILL) "
                               "leaves, with no stop or cancel of AR's recorded for it")
    assert "was ended by" not in coded["line"] and coded["code"] == "cli_exit_error"
    stopped = fab.stop_said({**base, "stopped_by": "no_progress", "returncode": 137, "signal": 9})
    assert stopped["reason"] == "it made no progress", "AR's own stop keeps its own words"


@SANDBOX
def test_real_child_a_cli_killed_by_signal_9_reads_as_killed_and_recovery_decides_as_before(tmp_path, dying,
                                                                                            monkeypatch, app_log):
    run, _ = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"))
    result = done.result
    # Recovery: the same decision test_died_job_retries_same_route holds, on the same kill.
    assert done.decisions == [("cli_exit_error", "retry", None)], (result["status"], result["reason"])
    assert result["status"] == "accepted" and len(done.tries) == 2
    first_round, second_round = (entry["operation_id"] for entry in result["rounds"])

    # The job's own record: how its process ended.
    died, again = _rows(dying)
    assert (died["returncode"], died["signal"], died["signal_from"]) == (KILLED, 9, "sandbox_exit_code")
    assert again["returncode"] == 0 and "signal" not in again
    # The attempt's failed record: provider_failure, which recovery reads, exactly as before; the exit facts beside it.
    failed = _failed_record(done.scenario, first_round)
    assert failed["provider_failure"] == capture_provider_failure(fab.OwnToolsError("cli_exit_error", "x"))
    assert failed["process_exit"] == {"returncode": KILLED, "signal": 9, "signal_from": "sandbox_exit_code"}
    # The job report's line for the lead.
    said = fab.stop_said(died)["line"]  # L3: the sandbox's 137, said as what is known.
    assert "ended with exit code 137, the code a process ended by signal 9 (SIGKILL) leaves" in said

    # AR's log: one start and one end row per job, tied to the step's attempt by its IDs.
    started, ended = _of(app_log, "cli_job.run.started"), _of(app_log, "cli_job.run.ended")
    assert [row["correlation"]["request_id"] for row in started] == done.tries
    assert [row["correlation"]["request_id"] for row in ended] == done.tries
    killed, finished = ended
    assert {key: killed["correlation"].get(key) for key in ("workload_id", "operation_id", "attempt")} == {
        "workload_id": "wa", "operation_id": first_round, "attempt": 1}
    assert killed["correlation"].get("lease_id"), "the attempt's lease, from its task block"
    assert (killed["outcome"], killed["details"]["code"], killed["details"]["returncode"], killed["details"]["signal"]
            ) == ("failed", "cli_exit_error", KILLED, 9)
    assert finished["outcome"] == "completed" and finished["correlation"]["operation_id"] == second_round
    assert not {"handoff", "step_labels", "copy", "records", "patch"} & set(killed["details"]), "the CLI's text stays out"

    # The recovery round: its decision with what it weighed, typed fields only.
    round_row, = _of(app_log, "workflow.recovery.round")
    assert (round_row["correlation"]["workflow_id"], round_row["correlation"]["operation_id"]) == (WORKFLOW, first_round)
    step, = round_row["details"]["steps"]
    assert (step["workload_id"], step["code"], step["action"]) == ("wa", "cli_exit_error", "retry")
    assert step["to_route_ref"] == step["from_route_ref"] and step["to_capsule_id"] == step["from_capsule_id"]
    weighed = {row["route_ref"]: row["reasons"] for row in step["candidates"]}
    assert step["from_route_ref"] in weighed and BACKUP in weighed, "the retry and the backup it was weighed against"
    assert round_row["details"]["backup_order"] == "as_today" and round_row["details"]["order_from"] == "start_value"
    assert (round_row["details"]["failed_round_index"], round_row["details"]["next_round_index"]) == (0, 1)

    # The ID links: the workflow's name to its operation, each round to the workflow, each attempt to its call.
    links = _of(app_log, "ids.linked")
    workflow, = [row for row in links if row["details"]["link"] == "workflow"]
    assert workflow["correlation"]["workflow_id"] == WORKFLOW
    workflow_operation = workflow["correlation"]["operation_id"]
    rounds = [row for row in links if row["details"]["link"] == "workflow_round"]
    assert [row["correlation"]["operation_id"] for row in rounds] == [first_round, second_round]
    assert all(row["details"]["parent"] == {"operation_id": workflow_operation} for row in rounds)
    assert rounds[1]["details"]["child"]["source_operation_id"] == first_round, "a recovery round names its source"
    attempts = [row for row in links if row["details"]["link"] == "step_attempt"
                and row["correlation"].get("workload_id") == "wa"]
    assert [row["details"]["child"]["request_id"] for row in attempts] == done.tries
    assert [row["correlation"]["operation_id"] for row in attempts] == [first_round, second_round]


def test_a_recovery_under_an_order_names_the_order_the_logins_its_wait_passed_over_and_each_skip(tmp_path,
                                                                                                monkeypatch):
    """The backup order test's own real recovery (test_recovery_waits_for_a_cli_login_due_back_before_paying, back
    after the wait): its decision is unchanged, and its rows now say what was weighed."""
    from collections import OrderedDict
    from agent_rocko import backup_order
    from agent_rocko import model_route_cooling as cooling
    from agent_rocko.harness_settings import STATUS_ENV
    from .test_backup_order import Log, _pool
    for name in ("_rows", "_last_failure", "_last_failure_facts", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(backup_order, "_open", {}, raising=False)
    monkeypatch.setattr(backup_order, "_waited", OrderedDict(), raising=False)
    cooling.use_path(tmp_path / "route-state.json")
    log = Log()
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setenv(backup_order.ORDER_ENV, "")
    monkeypatch.delenv(STATUS_ENV, raising=False)
    result, _ = _pool(tmp_path, "strongest_first", held_cli=1200)
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", "endpoint:paid"), "as before"
    wait, = [row for row in log.rows if row["event_type"] == "backup_order.wait"]
    assert wait["details"]["reason"] == "back_after_the_wait"
    login, = wait["details"]["logins"]
    assert (login["provider_id"], login["route_ref"], login["held_reason"], login["skip"]) == (
        "resolved.cli-worker", "model-route:cli/held", "rate_limited", "back_after_the_wait")
    assert 1190 < login["back_in_seconds"] <= 1200
    round_row, = [row for row in log.rows if row["event_type"] == "workflow.recovery.round"]
    assert round_row["details"]["backup_order"] == list(backup_order.PRESETS["strongest_first"])
    step, = round_row["details"]["steps"]
    assert (step["action"], step["to_route_ref"], step["code"]) == ("fallback", "endpoint:paid", "unsupported_tool_calls")
    passed = {row["route_ref"]: row["reason"] for row in step["passed_over"]}
    assert passed["model-route:cli/held"] == "cooling" and passed.get(step["from_route_ref"], "tried") == "tried"
    assert [row["route_ref"] for row in step["candidates"]][0] == "endpoint:paid"
    labels = {row["route_ref"]: row["usage_policy"] for row in step["candidates"]}
    assert labels["endpoint:paid"] == "metered" and labels.get("endpoint:free", "free_tier") == "free_tier"
    assert all(isinstance(reason, str) for row in step["candidates"] for reason in row["reasons"])
