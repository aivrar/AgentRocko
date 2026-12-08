"""Source331a (baby step 5): a step refused at its start is that refused step after a restart, not "result unknown".

The fault: AR ended right after a step's refusal was recorded (Source329a's one append: the attempt's accept, start and
failed end, nothing sent) and before the supervisor recorded the step. After the next start the step was still held
running with nobody running it, and the workflow stopped "AR restarted" with its result called unknown, although the
record said the step was refused and nothing was sent. Now the restart's question about such a step (interrupted_step)
answers with the recorded refusal when the record itself proves it: the one command that wrote the attempt's three
events is the refusal's (recursive.model.refuse.<request id>). The supervisor, after its usual proof that the dead
process's hold on capacity is gone, records the step failed with the reason the ordinary path gives that refusal, so
recovery plans it as it would have without the restart. No new retry number: the ordinary budgets apply.

One test per refusal that uses the one-append path: the gone route (in test_route_gone_at_step_start, its R3 test
turned to expect this), the reviewer the run refuses (Source329a) and generation_changed (Source330a R1), here; and
one where the record does not prove it (an ordinary call that failed after its start with a route code, in its own
second append): that step stays as today.

Each kill test is a real AR process (a child) on real durable stores, ended with SIGKILL by the test right after the
attempt's record was written; AR is then opened again over the same stores. Stand-in routes only; no model call; no
login file of any kind.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_job_stop_keeps_work import _until
from .test_orchestration_workflow import _Adapter
from .test_restart_reruns_step import WORKFLOW, _create, _open

ORDINARY_REASON = "executor_error:ModelRouteExecutionUnavailable"  # the supervisor's reason for a refused step
CODES = {"reviewer": "reviewer_not_independent", "changed": "generation_changed", "unknown": "route_unhealthy"}
MOVED_TO = {"reviewer": "model-route:other", "changed": "model-route:backup"}
STEP = {"reviewer": ("ra", "workflow-ra"), "changed": ("wa", "workflow-wa"), "unknown": ("wa", "workflow-wa")}


def _review(document):
    return json.dumps({"schema_version": 2, "plan_sha256": document["plan_sha256"], "verdict": "approved",
                       "summary": "Verified saved outputs",
                       "evidence_sha256": list(dict.fromkeys(row["artifact_sha256"] for row in document["dependencies"])),
                       "blocking_findings": [], "suggested_tasks": []})


def _setup(tmp, case, *, create, put):
    """The scenario of `case`: made (create) in the AR child, or opened again over the same stores after its kill, with
    the same routes. `put(owner, name, value)` sets a stand-in (setattr in the child; monkeypatch in the test)."""
    if case == "changed":
        # The broker's budget holds a provider permit for the worker's provider, so the governor charges its route one
        # (as test_route_gone_at_step_start._charged); made before the scenario.
        from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
        from . import test_orchestration_workflow as base
        real = base._route_execution_fabric

        def charged(tmp_path, resolver, **values):
            values.setdefault("budget", ResourceBudget(
                ResourceVector(2_000, 2_000_000_000, 16, 0, 0, {},
                               provider_slots_by_provider={"resolved.worker": 4}),
                ResourceVector(500, 500_000_000, 4, 0, 0, {}), ResourceVector(0, 0, 0, 0, 0, {})))
            return real(tmp_path, resolver, **values)
        put(base, "_route_execution_fabric", charged)
    scenario = _open(tmp, create=create, backup=case != "reviewer")
    scenario.workloads = [spec for spec in scenario.workloads if spec["workload_id"] in {"wa", "ra"}]
    if case == "reviewer":
        # Source329a's case: the reviewer's route resolves to the author's model at its step's start (while the
        # authority fingerprint stays unchanged), so the run refuses it at its start and recovery moves it to another
        # route at another provider that no step names.
        other = _Adapter("reviewer", _review)
        other.route = replace(other.route, provider_id="resolved.other-reviewer", model="other-model")
        other.native_tool_owner, other.context_tokens, other.host_only_exchange = False, 32768, True
        scenario.resolver.executors["model-route:other"] = other
        scenario.other = other
        real_step, provider = fab.own_tools_step, scenario.worker.route.provider_id

        def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                           author_job=False, **more):  # way2-2: author_job; the fabric also passes report/exact
            if spec["workload_id"] == "ra" and executor.route.provider_id == provider:
                return "own", executor
            return real_step(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                             workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job, **more)
        put(fab, "own_tools_step", own_tools_step)
    return scenario


def _uncovered(scenario, case):
    """What makes the step's record in the child: the route lookups (gone at the round's admission) or the call."""
    if case == "reviewer":
        resolve = scenario.resolver.resolve

        def reviewer_resolution(route_ref, **kwargs):
            resolved = resolve(route_ref, **kwargs)
            if route_ref == "model-route:reviewer" and str(kwargs.get("dispatch_id", "")).startswith("recursive-run-"):
                conflict = _Adapter("reviewer", _review)
                conflict.route = scenario.worker.route
                conflict.native_tool_owner = resolved.native_tool_owner
                conflict.context_tokens = resolved.context_tokens
                conflict.host_only_exchange = resolved.host_only_exchange
                return conflict
            return resolved
        scenario.resolver.resolve = reviewer_resolution
    if case == "changed":
        resolve = scenario.resolver.resolve

        def resolution(route_ref, **kwargs):
            if route_ref == "model-route:worker" and str(kwargs.get("dispatch_id", "")).startswith("recursive-plan-"):
                raise ModelRouteExecutionUnavailable("route_missing", "Gone while the round was admitted")
            return resolve(route_ref, **kwargs)
        scenario.resolver.resolve = resolution
    if case == "unknown":
        # An ordinary call that fails after its start with a route code, as the route's own wrapper turns a model
        # unloaded during the call (model_route_execution.py, ResolvedModelExecutor._invoke): its end is a second append.
        def unloaded(document):
            raise ModelRouteExecutionUnavailable("route_unhealthy", "The model was unloaded during the call")
        scenario.worker.reply = unloaded


def refusal_child_main(tmp, case):
    """The AR process: the step's call is recorded (one append for a refusal, two for "unknown"), and then this process
    holds before the step's failure is recorded anywhere else. The test ends it with SIGKILL."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _setup(tmp, case, create=True, put=setattr)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    harness = scenario.fabric.harness.runtime
    real = harness.execute_borrowed_role

    def execute(*args, **values):
        try:
            return real(*args, **values)
        except ModelRouteExecutionUnavailable as exc:
            if exc.code == CODES[case]:
                (Path(tmp) / "recorded").write_text(values["workload_id"])
                time.sleep(3600)
            raise
    harness.execute_borrowed_role = execute
    store, step = harness.store, STEP[case][0]
    append = store.append_command

    def append_command(**values):
        # Every append of the step's call records, one line each, so the test sees one append or two.
        if values["correlation_id"].startswith(f"recursive-model/{step}/"):
            with open(Path(tmp) / "appends.jsonl", "a", encoding="utf-8") as stream:
                stream.write(json.dumps([values["correlation_id"], [spec.event_type for spec in values["events"]]])
                             + "\n")
        return append(**values)
    store.append_command = append_command
    _create(scenario)
    _uncovered(scenario, case)
    runtime.start()
    runtime.submit(WORKFLOW, "run-one")
    time.sleep(3600)


def _decisions(result, step):
    return [(row["code"], row["action"], row.get("to_route_ref")) for entry in result["rounds"]
            for row in entry.get("recovery", {}).get("decisions", []) if row["workload_id"] == step]


def _round0(scenario, result, case):
    """The step's round-0 state and its attempt-1 record (event types and the failed payload)."""
    from agent_rocko.model_harness_runtime import operation_stream_id
    step, capsule_id = STEP[case]
    operation_id = result["rounds"][0]["operation_id"]
    state = {row["workload_id"]: row for row in scenario.controller._saved(operation_id)["operation"]["workloads"]}
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == capsule_id)
    events = scenario.fabric.harness.runtime.store.read_correlation(
        operation_stream_id(capsule.session, operation_id), f"recursive-model/{step}/1")
    failed = [event.payload for event in events if event.event_type == "recursive.model.failed"]
    return state[step], [event.event_type for event in events], failed


def _run_to_end(scenario, lines=None, *, fresh_case=None):
    """Run the workflow to its end: the one AR left after its kill, or (fresh_case) a new one, made and run here as
    the child makes and runs it, with no kill."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1, operation_log=SimpleNamespace(
        emit=lambda **line: lines.append(line) if lines is not None else None))
    if fresh_case is not None:
        _create(scenario)
        _uncovered(scenario, fresh_case)
    runtime.start()
    if fresh_case is not None:
        runtime.submit(WORKFLOW, "run-one")
    try:
        _until(lambda: scenario.controller.read(WORKFLOW)["status"] in ("accepted", "blocked", "cancelled"), 240,
               "the workflow to end by itself")
        result = scenario.controller.read(WORKFLOW)
        _until(lambda: runtime.completion_notice(WORKFLOW) is not None, 30, "the completion notice")
        notice = json.loads(runtime.completion_notice(WORKFLOW).content)
    finally:
        runtime.stop(timeout_seconds=30)
    return result, notice


def _killed_after_the_record(tmp_path, case):
    import agent_rocko
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_refusal_answered_after_restart import refusal_child_main; "
            "refusal_child_main(sys.argv[1], sys.argv[2])"
            % (str(here.parents[2]), str(Path(agent_rocko.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), case], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    try:
        def recorded():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            return (tmp_path / "recorded").exists()
        _until(recorded, 120, "the step's record")
        os.kill(ar.pid, signal.SIGKILL)  # AR dies. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    return [json.loads(line) for line in (tmp_path / "appends.jsonl").read_text(encoding="utf-8").splitlines()]


def _after_restart(tmp_path, case, monkeypatch):
    scenario = _setup(tmp_path, case, create=False, put=monkeypatch.setattr)
    executed, real = [], scenario.fabric.harness.runtime.execute_borrowed_role

    def execute(*args, **values):
        executed.append((values["operation_id"], values["workload_id"], values["attempt"]))
        return real(*args, **values)
    scenario.fabric.harness.runtime.execute_borrowed_role = execute
    lines = []
    result, notice = _run_to_end(scenario, lines)
    return scenario, result, notice, executed, lines


@pytest.mark.parametrize("case", ["reviewer", "changed"])
def test_ar_killed_right_after_a_refusal_s_append_is_that_refused_step_after_the_restart_and_is_moved(
        tmp_path, monkeypatch, case):
    """The reviewer the run refuses (Source329a) and the step admitted for a stand-in whose route is back at its start
    (generation_changed, Source330a R1). After the restart the step is the refused step: failed with the ordinary
    path's reason, moved by recovery's usual rule to the connected route at another provider, and the workflow ends as
    the same workflow does with no kill. Nothing is sent for the refused attempt and it is never run again."""
    # The same workflow with no kill, in one process: what recovery plans for the refusal without a restart.
    (tmp_path / "no-kill").mkdir()
    plain = _setup(tmp_path / "no-kill", case, create=True, put=monkeypatch.setattr)
    plain_result, _ = _run_to_end(plain, fresh_case=case)
    plain_state, plain_types, _ = _round0(plain, plain_result, case)
    step = STEP[case][0]
    ordinary = (plain_result["status"], plain_result["reason"], _decisions(plain_result, step),
                plain_state["state"], plain_state.get("failure_reason"), plain_types)
    assert ordinary == ("accepted", "reviews_accepted_untested", [(CODES[case], "fallback", MOVED_TO[case])], "failed",
                        ORDINARY_REASON, ["recursive.model.accepted", "recursive.model.started",
                                          "recursive.model.failed"]), ordinary

    (tmp_path / "killed").mkdir()
    appends = _killed_after_the_record(tmp_path / "killed", case)
    # Killed right after the refusal's one append: the attempt's accept, start and end in that one append.
    assert appends == [[f"recursive-model/{step}/1", ["recursive.model.accepted", "recursive.model.started",
                                                      "recursive.model.failed"]]], appends
    scenario, result, notice, executed, lines = _after_restart(tmp_path / "killed", case, monkeypatch)
    state, types, failed = _round0(scenario, result, case)
    seen = (result["status"], result["reason"], _decisions(result, step), state["state"], state.get("failure_reason"),
            types)
    # Before Source331a: ("blocked", "ar_restarted", [], "running", None, ...): the result was called unknown.
    assert seen == ordinary, seen
    assert failed[0]["error_code"] == CODES[case] and failed[0]["host_tools_only"] is True
    # The refused attempt was never run again, and nothing reached the refused route.
    refused_operation = result["rounds"][0]["operation_id"]
    assert not [row for row in executed if row[0] == refused_operation and row[1] == step]
    if case == "reviewer":
        assert not scenario.reviewer.requests and len(scenario.other.requests) == 1
    else:
        assert not scenario.worker.requests and len(scenario.backup.requests) == 1
    assert not any("Indeterminate" in json.dumps(line, default=str) for line in lines)
    assert notice["completion"]["reason"] == "reviews_accepted_untested"


def test_a_step_whose_call_ended_after_its_start_in_a_second_append_stays_unknown_after_the_restart(
        tmp_path, monkeypatch):
    """The record does not prove nothing was sent: the call was accepted and started, and its end (a route code,
    host-only facts like a refusal's) came in a second append, as an ordinary call that failed during its run. AR
    killed after that end and before the supervisor's record: the step stays as today, held running, and the workflow
    stops with the restart's own line. Nothing is run again."""
    appends = _killed_after_the_record(tmp_path, "unknown")
    # Its end came in a second append, after the call had started.
    assert appends == [["recursive-model/wa/1", ["recursive.model.accepted", "recursive.model.started"]],
                       ["recursive-model/wa/1", ["recursive.model.failed"]]], appends
    scenario, result, notice, executed, lines = _after_restart(tmp_path, "unknown", monkeypatch)
    state, types, failed = _round0(scenario, result, "unknown")
    # The same three events and the same facts a refusal's record has: only how they were written differs.
    assert types == ["recursive.model.accepted", "recursive.model.started", "recursive.model.failed"]
    assert (failed[0]["error_code"], failed[0]["host_tools_only"], failed[0]["exchange_host_only"],
            failed[0]["provider_failure"]["category"]) == ("route_unhealthy", True, True, "route")
    assert (result["status"], result["reason"], _decisions(result, "wa")) == ("blocked", "ar_restarted", [])
    assert state["state"] == "running" and state.get("failure_reason") is None
    assert executed == [] and not scenario.backup.requests
    assert notice["completion"]["reason"] == "ar_restarted"
    assert notice["job_report"]["restart"]["steps"] == [{"workload_id": "wa", "role": "worker", "host_test": False}]


# --- The proof: only the refusal's own command (cli_job_fabric.refused_attempt) ---------------------------------------

OPERATION, CORRELATION = "operation-x", "recursive-model/wa/1"
ROUTE_FACTS = {"version": 2, "category": "route", "code": "route_missing", "status_code": None,
               "process_returncode": None, "primary_failure": None}
THREE = ["recursive.model.accepted", "recursive.model.started", "recursive.model.failed"]


def _session():
    from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
    return SessionIdentity(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id="agent_rocko",
                           build_id="build-331a", instance_id="instance-331a", session_id="session-331a")


def _command_id(kind, operation=OPERATION):
    from agent_rocko.model_harness_runtime import _hash_id, recursive_request_id
    return _hash_id("command", f"recursive.model.{kind}." + recursive_request_id(operation, "wa", 1), CORRELATION)


def _write(store, command_id, types, *, operation=OPERATION, failed=None):
    from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id
    payloads = {"recursive.model.accepted": {"workload_id": "wa", "attempt": 1, "role": "worker"},
                "recursive.model.started": {"workload_id": "wa", "attempt": 1, "provider_id": "resolved.worker"},
                "recursive.model.failed": {"workload_id": "wa", "attempt": 1,
                                           "error_type": "ModelRouteExecutionUnavailable",
                                           "error_code": "route_missing", "provider_failure": ROUTE_FACTS,
                                           "host_tools_only": True, "exchange_host_only": True, **(failed or {})}}
    store.append_command(command_id=command_id, command={"kind": command_id},
                         stream_id=operation_stream_id(_session(), operation), stream_kind="operation",
                         session=_session(), operation_id=operation, correlation_id=CORRELATION,
                         events=tuple(HarnessEventSpec(kind, payloads[kind]) for kind in types))


def _records(store, shape):
    if shape == "refusal":
        _write(store, _command_id("refuse"), THREE)
    elif shape == "two_appends":  # an ordinary call: accepted and started, its end written later
        _write(store, _command_id("accept"), THREE[:2])
        _write(store, _command_id("fail"), THREE[2:])
    elif shape == "refuse_command_in_another_stream":
        _write(store, _command_id("refuse"), THREE, operation="operation-other")
        _write(store, _command_id("accept"), THREE[:2])
        _write(store, _command_id("fail"), THREE[2:])
    elif shape == "refuse_command_wrote_part":  # the three are there, but the refuse command wrote only two of them
        _write(store, _command_id("refuse"), THREE[:2])
        _write(store, _command_id("fail"), THREE[2:])
    elif shape == "more_after_the_refusal":
        _write(store, _command_id("refuse"), THREE)
        _write(store, "command-later-1", THREE[2:])
    elif shape == "not_route_facts":
        _write(store, _command_id("refuse"), THREE, failed={"provider_failure": {
            "version": 1, "category": "provider", "code": "transport_error", "status_code": None,
            "process_returncode": None, "primary_failure": None}, "error_code": "transport_error"})
    elif shape == "code_differs":
        _write(store, _command_id("refuse"), THREE, failed={"error_code": "generation_changed"})
    elif shape == "another_error_type":
        _write(store, _command_id("refuse"), THREE, failed={"error_type": "ModelProviderError"})
    elif shape == "another_attempt":
        _write(store, _command_id("refuse"), THREE, failed={"attempt": 2})


@pytest.mark.parametrize("shape", ["refusal", "two_appends", "refuse_command_in_another_stream",
                                   "refuse_command_wrote_part", "more_after_the_refusal", "not_route_facts", "code_differs",
                                   "another_error_type", "another_attempt"])
def test_only_the_refusal_s_own_command_over_exactly_the_attempt_s_three_events_proves_it(tmp_path, shape):
    from agent_rocko.harness_event_store import HarnessEventStore
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    _records(store, shape)
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(store=store)))
    refusal = fab.refused_attempt(fabric, session_of=_session, operation_id=OPERATION, workload_id="wa", attempt=1)
    if shape == "refusal":
        assert isinstance(refusal, ModelRouteExecutionUnavailable) and refusal.code == "route_missing"
    else:
        assert refusal is None, shape


def test_the_same_step_and_attempt_in_two_rounds_only_the_refused_round_s_question_answers_refused(tmp_path):
    """Source331a review T2. wa's attempt 1 in two rounds (two operations): refused at its start in one, an ordinary
    call that failed after its start in the other. Only the refused round's question answers "refused"."""
    from agent_rocko.harness_event_store import HarnessEventStore
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    _write(store, _command_id("refuse"), THREE)
    _write(store, _command_id("accept", "operation-y"), THREE[:2], operation="operation-y")
    _write(store, _command_id("fail", "operation-y"), THREE[2:], operation="operation-y")
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(store=store)))
    answers = {operation: fab.refused_attempt(fabric, session_of=_session, operation_id=operation, workload_id="wa",
                                              attempt=1) for operation in (OPERATION, "operation-y")}
    assert isinstance(answers[OPERATION], ModelRouteExecutionUnavailable) and answers["operation-y"] is None


@pytest.mark.parametrize("refused", [False, True], ids=["no_refusal", "refusal_recorded"])
def test_the_agent_s_session_is_read_only_once_a_refuse_command_is_found(tmp_path, refused):
    """Source331a review F1. With no refuse command the refusal question reads nothing more: a step whose agent's
    session cannot be read says nothing, as before Source331a. With one, the unreadable session is one line."""
    from agent_rocko.harness_event_store import HarnessEventStore
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    if refused:
        _write(store, _command_id("refuse"), THREE)
    lines, asked = [], []

    def capsule_of(row):
        asked.append(row["workload_id"])
        raise KeyError("no such agent")
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(store=store)),
                             operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)),
                             task_workspace_authority=None)
    spec = {"workload_id": "wa", "capsule_id": "workflow-wa", "role": "worker"}
    answer = fab.interrupted_step(fabric, workloads=[spec], workload_id="wa", capsule_of=capsule_of,
                                  workflow_context={}, original_by_id={"wa": spec}, operation_id=OPERATION, attempt=1)
    assert answer is None
    if refused:
        assert asked == ["wa"] and [(line["details"]["stage"], line["details"]["error_type"]) for line in lines] == [
            ("refusal", "KeyError")]
    else:
        assert asked == [] and lines == []


def _bytes(tmp_path):
    return {path.name: path.read_bytes() for path in sorted(tmp_path.iterdir())
            if path.name in ("events.sqlite3", "events.sqlite3-wal")}


def test_the_store_reads_a_command_s_range_while_another_holds_the_write_lock_and_writes_nothing(tmp_path):
    import sqlite3
    from agent_rocko.harness_event_store import HarnessEventStore, operation_stream_id
    path = tmp_path / "events.sqlite3"
    store = HarnessEventStore(path)
    _write(store, _command_id("refuse"), THREE)
    before = _bytes(tmp_path)
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # another connection holds the write lock all through the reads
    try:
        began = time.monotonic()
        assert store.read_command_range(_command_id("refuse")) == (operation_stream_id(_session(), OPERATION), 1, 3)
        assert store.read_command_range(_command_id("accept")) is None
        assert time.monotonic() - began < 2, "it never waits for the write lock"
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert _bytes(tmp_path) == before
    with pytest.raises(ValueError):
        store.read_command_range("not an id\n")


def test_a_record_that_cannot_be_read_is_one_log_line_and_the_question_goes_on_as_today():
    lines = []

    class Unreadable:
        def read_command_range(self, command_id):
            raise OSError("the store cannot be read")
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(store=Unreadable())),
                             operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)),
                             task_workspace_authority=None)
    spec = {"workload_id": "wa", "capsule_id": "workflow-wa", "role": "worker"}
    answer = fab.interrupted_step(fabric, workloads=[spec], workload_id="wa",
                                  capsule_of=lambda row: SimpleNamespace(session=_session()), workflow_context={},
                                  original_by_id={"wa": spec}, operation_id=OPERATION, attempt=1)
    assert answer is None  # as today for a step with no own-tools job: the restart's own stop
    assert [(line["event_type"], line["details"]["stage"]) for line in lines] == [
        ("cli_job.interrupted_step.not_read", "refusal")]


# --- The supervisor: a proven refusal, after the same proof the old hold on capacity is gone --------------------------

def test_the_supervisor_records_a_proven_refusal_as_that_failed_step_only_once_the_hold_on_capacity_is_gone(tmp_path):
    from .test_restart_reruns_step import _left_running, _supervise
    authority, broker, receipt = _left_running(tmp_path)
    order = []

    def record():
        order.append(("record", broker.lease_view(receipt.lease_id).status, authority.snapshot().workloads[0].state))
        return True

    def resolver(context):
        order.append("asked")
        return ModelRouteExecutionUnavailable("route_missing", "Prior exact model route is unavailable"), record
    # The old process's hold on capacity is not proven gone: the step stays unknown, as today.
    result = _supervise(authority, broker, resolver)
    assert result.status == "indeterminate" and result.snapshot.workloads[0].state == "running"
    assert order == ["asked"] and broker.lease_view(receipt.lease_id).status == "active"
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id="rocko",
                   operation_id="operation-1", now_ns=5_000_000_000, reason="test_owner_exit_proven")
    result = _supervise(authority, broker, resolver, run_id="after-restart-2")
    state, = result.snapshot.workloads
    assert order[1:] == ["asked", ("record", "released", "running")]
    assert (result.status, state.state, state.failure_reason) == ("failed", "failed", ORDINARY_REASON)
    assert result.indeterminate_workload_ids == () and broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("answer", [
    (ModelRouteExecutionUnavailable("invalid_resolution", "not a code recovery moves a step for"), lambda: True),
    (ValueError("route_missing"), lambda: True),
    (ModelRouteExecutionUnavailable("route_missing", "a refusal"), "not a call"),
], ids=["not_a_recoverable_route_code", "not_a_route_failure", "record_is_no_call"])
def test_the_supervisor_takes_a_refusal_only_with_a_recoverable_route_code_and_a_record_call(tmp_path, answer):
    from .test_restart_reruns_step import _left_running, _supervise
    authority, broker, receipt = _left_running(tmp_path)
    result = _supervise(authority, broker, lambda context: answer)
    assert result.status == "cleanup_failed" and result.snapshot.workloads[0].state == "running"
    assert broker.lease_view(receipt.lease_id).status == "active"
