"""Native workflow coverage with deterministic adapters and persisted receipts.

Verify durable operation states, artifact bytes, and terminal broker ownership.
No deadline clock is patched or model service invoked by these adapters.
"""

import hashlib
import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.model_provider import ModelProviderError
from .test_orchestrator_fabric import (
    _Executor,
    _ModelRouteResolver,
    _create_route_bound_capsule,
    _route_execution_fabric,
)


def _payload(request):
    marker = '{"assignment":'
    for message in request.messages:
        content = message.get("content") if isinstance(message, dict) else message.content
        if not isinstance(content, str):
            continue
        if marker in content and '"plan_sha256"' in content:
            document, _end = json.JSONDecoder().raw_decode(content[content.index(marker):])
            assert isinstance(document["assignment"], dict)
            assert document["plan_sha256"]
            return document
    raise AssertionError("No production evidence document in provider request")


def _decode(value):
    return json.loads(value) if isinstance(value, str) else value


def _stable(outcome):
    return {
        **outcome,
        "rounds": [
            {key: value for key, value in row.items() if key != "supervisor_status"}
            for row in outcome["rounds"]
        ],
    }


class _Adapter(_Executor):
    def __init__(self, role, reply):
        super().__init__(
            f"resolved.{role}", f"resolved-{role}-model", "",
            18201 if role == "worker" else 18202,
        )
        self.reply = reply
        self.payloads = []
        self.lock = threading.Lock()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        document = _payload(request)
        with self.lock:
            self.requests.append(request)
            self.payloads.append(document)
        output = self.reply(document)
        # A separate executor owns each response; concurrent calls share no output.
        executor = _Executor(
            self.route.provider_id, self.route.model, output,
            18201 if self.route.provider_id.endswith("worker") else 18202,
        )
        return executor.execute(
            request, cancellation=cancellation, on_stream_event=on_stream_event,
        )


class _Scenario:
    def __init__(self, tmp_path, *, mode="repair", rejection_kind="repairable",
                 create_capsules=True):
        self.mode = mode
        self.rejection_kind = rejection_kind
        self.worker = _Adapter("worker", self.worker_reply)
        self.reviewer = _Adapter("reviewer", self.review_reply)
        self.resolver = _ModelRouteResolver({
            "model-route:worker": self.worker,
            "model-route:reviewer": self.reviewer,
        })
        (self.fabric, self.broker, self.bootstrap_worker,
         self.bootstrap_reviewer) = _route_execution_fabric(tmp_path, self.resolver)
        self.workloads = []
        for name, role, dependencies in (
            ("wa", "worker", []), ("wb", "worker", []),
            ("ra", "reviewer", ["wa"]), ("rb", "reviewer", ["wb"]),
        ):
            capsule_id = f"workflow-{name}"
            if create_capsules:
                _create_route_bound_capsule(
                    self.fabric, capsule_id=capsule_id, capsule_kind=role,
                    model_route_ref=f"model-route:{role}",
                )
            self.workloads.append({
                "workload_id": name, "capsule_id": capsule_id, "role": role,
                "routing_phase": f"operation.repository-analysis.{role}",
                "prompt": f"Perform bounded assignment {name}.",
                "depends_on": dependencies, "max_output_tokens": 512,
            })
        self.workloads.sort(key=lambda spec: spec["workload_id"])
        self.controller = OrchestrationWorkflowController(self.fabric)
        self.workflow_id = "workflow-under-test"

    def create(self, **policy):
        return self.controller.create(
            workflow_id=self.workflow_id, owner_capsule_id="rocko",
            workloads=self.workloads, policy={"max_workers": 2, **policy},
            command_id="create-workflow",
        )

    def run(self, controller=None, cancellation=None):
        return (controller or self.controller).run(
            workflow_id=self.workflow_id, run_id="test-run",
            cancellation=cancellation,
        )

    def control(self, action):
        return self.controller.control(
            workflow_id=self.workflow_id, action=action,
            command_id=f"control-{action}",
        )

    def worker_reply(self, document):
        name = document["assignment"]["workload_id"]
        if self.mode == "provider_failure":
            raise RuntimeError("workflow-test-provider-failure")
        ok = name == "wb" or self.mode == "approved"
        if name == "wa" and document["round_index"] > 0:
            assert document["blocking_findings"]
            prior_evidence = document["previous_own_output"]
            assert prior_evidence["workload_id"] == "wa"
            if 'assignment_ref' in prior_evidence:
                assert prior_evidence['assignment_ref'] == 'assignment'
                assert 'assignment' not in prior_evidence
            else:
                assert prior_evidence["assignment"] == document["assignment"]
            previous = _decode(prior_evidence["output"])
            assert previous == {"worker": "wa", "ok": False}
            assert any(
                finding["workload_id"] == "wa"
                for finding in document["blocking_findings"]
            )
            ok = self.mode != "always_reject"
        return json.dumps({"worker": name, "ok": ok})

    def review_reply(self, document):
        assert document["original_workloads"] == self.workloads
        assignment = document["assignment"]
        dependencies = document["dependencies"]
        assert [item["workload_id"] for item in dependencies] == assignment["depends_on"]
        findings = []
        for item in dependencies:
            original = next(
                spec for spec in self.workloads
                if spec["workload_id"] == item["workload_id"]
            )
            assert item["assignment"] == original
            output = _decode(item["output"])
            assert output["worker"] == item["workload_id"]
            if not output["ok"]:
                findings.append({
                    "workload_id": item["workload_id"],
                    "kind": self.rejection_kind,
                    "detail": "Worker reported ok=false; repair this assignment.",
                })
        hashes = list(dict.fromkeys(item["artifact_sha256"] for item in dependencies))
        assert hashes and all(isinstance(value, str) and len(value) == 64 for value in hashes)
        if self.mode == "invalid_review":
            return "this is not JSON"
        return json.dumps({
            "schema_version": 2,
            "plan_sha256": "0" * 64 if self.mode == "wrong_hash" else document["plan_sha256"],
            "verdict": "rejected" if findings else "approved",
            "summary": "Dependency output checked against its original assignment.",
            "evidence_sha256": hashes,
            "blocking_findings": findings,
            "suggested_tasks": [{
                "title": "Optional extension", "reason": "Advisory only",
                "workload_ids": assignment["depends_on"],
            }],
        })

    def counts(self):
        return Counter(
            document["assignment"]["workload_id"]
            for adapter in (self.worker, self.reviewer)
            for document in adapter.payloads
        )

    def assert_persisted(self, outcome):
        saved_workers = {}
        for position, row in enumerate(outcome["rounds"]):
            native = self.fabric.operation(row["operation_id"])
            operation = native["operation"]
            expected_status = (
                "completed"
                if outcome["status"] == "accepted" and position == len(outcome["rounds"]) - 1
                else "failed"
            )
            assert row["operation_status"] == expected_status
            assert operation["status"] == expected_status
            states = {item["workload_id"]: item["state"] for item in operation["workloads"]}
            round_workers = {
                doc["assignment"]["workload_id"]: doc
                for doc in self.worker.payloads
                if doc["round_index"] == row["round_index"]
            }
            if self.mode == "provider_failure":
                assert any(states[name] == "failed" for name in round_workers)
                assert not native["outputs"]
            else:
                for name in round_workers:
                    assert states[name] == "completed"
                    assert name in native["outputs"]
                if self.mode not in ("invalid_review", "wrong_hash"):
                    assert states["ra"] == (
                        "completed" if expected_status == "completed" else "failed"
                    )
                    if "rb" in states:
                        assert states["rb"] == "completed"
            for name, receipt in native["outputs"].items():
                artifact = ImmutableHarnessArtifact(**dict(receipt["artifact"]))
                body = self.fabric.artifact_store.read(artifact)
                assert hashlib.sha256(body).hexdigest() == receipt["artifact"]["sha256"]
                if name in ("wa", "wb"):
                    expected_ok = (
                        name == "wb" or self.mode == "approved"
                        or (row["round_index"] > 0 and self.mode != "always_reject")
                    )
                    output = json.loads(body)
                    assert output == {"worker": name, "ok": expected_ok}
                    saved_workers[(row["round_index"], name)] = (
                        receipt["artifact"]["sha256"], output,
                    )
        for adapter in (self.worker, self.reviewer):
            for document in adapter.payloads:
                evidence = list(document["dependencies"])
                if document.get("previous_own_output") is not None:
                    evidence.append(document["previous_own_output"])
                for item in evidence:
                    output_digest = item["artifact_sha256"]
                    if "host_observations" in item:
                        bundle = item["host_observations"]
                        encoded = json.dumps(bundle, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False).encode("utf-8")
                        assert hashlib.sha256(encoded).hexdigest() == item["artifact_sha256"]
                        reference = ImmutableHarnessArtifact(
                            "sha256:" + item["artifact_sha256"], item["artifact_sha256"],
                            len(encoded), "application/json",
                            "blobs/sha256/" + item["artifact_sha256"][:2] + "/" + item["artifact_sha256"])
                        assert self.fabric.artifact_store.read(reference) == encoded
                        assert bundle["instruction_authority"] is False
                        assert bundle["binding"]["workload_id"] == item["workload_id"]
                        output_digest = item["output_artifact_sha256"]
                        assert bundle["output_artifact_sha256"] == output_digest
                    assert any(
                        name == item["workload_id"]
                        and round_index <= document["round_index"]
                        and digest == output_digest
                        and output == _decode(item["output"])
                        for (round_index, name), (digest, output) in saved_workers.items()
                    )
        snapshot = self.broker.snapshot()
        for key in (
            "active_count", "active_process_count", "active_activity_count",
            "cleanup_required_count",
        ):
            assert snapshot[key] == 0, (key, snapshot)

    def assert_routes(self):
        assert not self.bootstrap_worker.requests
        assert not self.bootstrap_reviewer.requests
        assert all(
            route == f"model-route:{'reviewer' if capsule.endswith(('ra', 'rb')) else 'worker'}"
            for route, capsule, _ in self.resolver.resolutions
        )


def test_rejection_repairs_only_affected_subgraph(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "accepted"
    assert outcome["reason"] == "reviews_accepted_untested"  # G4 (Source159): no host test stage in this plan.
    assert len(outcome["rounds"]) == 2
    assert [row["operation_status"] for row in outcome["rounds"]] == ["failed", "completed"]
    assert scenario.counts() == {"wa": 2, "wb": 1, "ra": 2, "rb": 1}
    assert outcome.get("task_list") is None
    assert outcome["outputs"]
    assert outcome["suggested_tasks"] == [
        {"title": "Optional extension", "reason": "Advisory only", "workload_ids": [wid]}
        for wid in ("wa", "wb")
    ]
    assert all(doc["original_workloads"] == scenario.workloads for doc in scenario.reviewer.payloads)
    assert {doc["round_index"] for doc in scenario.worker.payloads} == {0, 1}
    scenario.assert_persisted(outcome)
    scenario.assert_routes()


@pytest.mark.parametrize("replacement", [[], [{
    "title": "Updated A advice", "reason": "Latest review", "workload_ids": ["wa"],
}]])
def test_a_repair_rounds_review_adds_to_its_reviewers_advice(tmp_path, replacement):
    scenario = _Scenario(tmp_path)
    original_reply = scenario.reviewer.reply

    def reply(document):
        review = json.loads(original_reply(document))
        if document["round_index"] == 1:
            review["suggested_tasks"] = replacement
        return json.dumps(review)

    scenario.reviewer.reply = reply
    scenario.create()
    result = scenario.run()
    # Source312a: round 0's advice from both reviewers stays; what round 1 adds comes after it.
    expected = [{"title": "Optional extension", "reason": "Advisory only", "workload_ids": [worker]}
                for worker in ("wa", "wb")] + replacement
    assert result["status"] == "accepted"
    assert result["suggested_tasks"] == expected
    assert result["task_list"] is None
    assert scenario.counts() == {"wa": 2, "wb": 1, "ra": 2, "rb": 1}
    restored = OrchestrationWorkflowController(scenario.fabric)
    assert restored.read(scenario.workflow_id)["suggested_tasks"] == expected
    assert scenario.counts() == {"wa": 2, "wb": 1, "ra": 2, "rb": 1}


def test_repeat_and_reconstructed_controller_preserve_acceptance(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create(task_list_requested=True)
    first = scenario.run()
    assert first["status"] == "accepted"
    counts = scenario.counts()
    restored = OrchestrationWorkflowController(scenario.fabric)
    scenario.assert_persisted(first)
    for controller in (scenario.controller, restored):
        assert _stable(controller.read(scenario.workflow_id)) == _stable(first)
        repeated = scenario.run(controller)
        assert repeated["status"] == "accepted"
        assert repeated["outputs"] == first["outputs"]
        assert _stable(repeated) == _stable(first)
        assert repeated["task_list"] == first["task_list"]
        assert scenario.counts() == counts
        scenario.assert_persisted(repeated)
    tasks = first["task_list"]
    assert tasks is not None and len(tasks) == 4
    assert sorted(tasks, key=lambda task: task["workload_id"]) == [
        {
            "workload_id": spec["workload_id"],
            "prompt": spec["prompt"],
            "role": spec["role"],
            "depends_on": spec["depends_on"],
            "configured_max_output_tokens": spec["max_output_tokens"],
            "status": "completed",
        }
        for spec in scenario.workloads
    ]
    scenario.assert_routes()


@pytest.mark.parametrize("budget,rounds", [(None, 3), (0, 1)])
def test_repair_budget_is_bounded(tmp_path, budget, rounds):
    scenario = _Scenario(tmp_path, mode="always_reject")
    scenario.create(**({} if budget is None else {"max_repair_rounds": budget}))
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    # Source305: with no cap, the same finding in three rounds in a row stops it as no progress, at the same count.
    assert ("no_progress:not_reduced" if budget is None else "repair_budget_exhausted") in json.dumps(outcome)
    assert len(outcome["rounds"]) == rounds
    assert len({row["operation_id"] for row in outcome["rounds"]}) == rounds
    assert scenario.counts() == {"wa": rounds, "ra": rounds, "wb": 1, "rb": 1}
    scenario.assert_persisted(outcome)
    before = scenario.counts()
    repeated = scenario.run()
    assert _stable(repeated) == _stable(outcome)
    assert scenario.counts() == before
    scenario.assert_persisted(repeated)
    scenario.assert_routes()


@pytest.mark.parametrize("mode", ["invalid_review", "wrong_hash", "provider_failure"])
def test_invalid_evidence_or_provider_failure_blocks_without_replay(tmp_path, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    assert len(outcome["rounds"]) == 1
    assert all(count == 1 for count in scenario.counts().values())
    if mode == "provider_failure":
        assert not scenario.reviewer.requests
    scenario.assert_persisted(outcome)
    before = scenario.counts()
    repeated = scenario.run()
    assert repeated["status"] == "blocked"
    assert _stable(repeated) == _stable(outcome)
    assert scenario.counts() == before
    scenario.assert_persisted(repeated)
    scenario.assert_routes()


@pytest.mark.parametrize("kind", ["harness", "authorization"])
@pytest.mark.parametrize("budget", [0, 2])
def test_nonrepairable_rejection_does_not_start_repair(tmp_path, kind, budget):
    scenario = _Scenario(tmp_path, rejection_kind=kind)
    scenario.create(max_repair_rounds=budget)
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    assert outcome['reason'] == 'review_blocked:' + kind
    assert len(outcome["rounds"]) == 1
    assert scenario.counts()["wa"] == 1
    assert all(count == 1 for count in scenario.counts().values())
    scenario.assert_persisted(outcome)
    before = scenario.counts()
    repeated = scenario.run()
    assert _stable(repeated) == _stable(outcome)
    assert scenario.counts() == before
    scenario.assert_persisted(repeated)
    scenario.assert_routes()


def test_prepared_round_is_reused_after_create_interruption(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    original = scenario.fabric.create_operation
    attempts = []

    def interrupt_once(*args, **kwargs):
        attempts.append((args, dict(kwargs)))
        if len(attempts) == 1:
            raise OSError("interrupted before native create effect")
        return original(*args, **kwargs)

    monkeypatch.setattr(scenario.fabric, "create_operation", interrupt_once)
    try:
        scenario.run()
    except OSError as error:
        assert str(error) == "interrupted before native create effect"
    outcome = scenario.run(OrchestrationWorkflowController(scenario.fabric))
    assert outcome["status"] == "accepted"
    assert len(outcome["rounds"]) == 1
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert scenario.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}


def test_busy_driver_does_not_prevent_cancel(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    second = OrchestrationWorkflowController(scenario.fabric)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with scenario.controller._journal(scenario.workflow_id).execution_lease():
            busy = pool.submit(scenario.run, second).result(timeout=5)
            assert busy["status"] == "busy"
            assert not scenario.counts()
            cancelled = pool.submit(scenario.control, "cancel").result(timeout=5)
            assert cancelled["status"] == "cancelled"
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    assert scenario.run(second)["status"] == "cancelled"
    try:
        scenario.control("resume")
    except ValueError:
        pass
    assert second.read(scenario.workflow_id)["status"] == "cancelled"
    assert scenario.run(second)["status"] == "cancelled"
    assert not scenario.counts()


def test_precancelled_caller_prevents_dispatch(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    cancellation = threading.Event()
    cancellation.set()
    assert scenario.run(cancellation=cancellation)["status"] == "cancelled"
    assert not scenario.counts()
    scenario.assert_routes()


def test_changed_route_blocks_without_bootstrap_fallback(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    scenario.resolver.failure_codes["model-route:worker"] = "route_missing"
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    # Source330a (decision 5): the route went before any call, so the steps were carried by the routes saved at
    # create and refused with nothing sent; no other route is connected here, so recovery's own reason ends it (before:
    # a block at the workflow's authority check).
    assert outcome["reason"] == "model_recovery_blocked:recovery_candidates_exhausted:wa"
    assert not scenario.counts()
    scenario.assert_routes()


def test_direct_native_run_cannot_bypass_workflow_driver(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "accepted"
    before = scenario.counts()
    with pytest.raises(ValueError, match="workflow"):
        scenario.fabric.run_operation(
            operation_id=outcome["rounds"][0]["operation_id"],
            run_id="outside", max_workers=1,
        )
    assert scenario.counts() == before
    assert scenario.controller.read(scenario.workflow_id)["status"] == "accepted"


def test_pause_before_dispatch_and_resume(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    assert scenario.control("pause")["status"] == "paused"
    paused = scenario.run()
    assert paused["status"] == "paused"
    assert paused["rounds"] == []
    assert not scenario.counts()
    scenario.control("resume")
    outcome = scenario.run()
    assert outcome["status"] == "accepted"
    assert len(outcome["rounds"]) == 1
    assert scenario.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}
    scenario.assert_routes()


@pytest.mark.parametrize("role", ["worker", "reviewer"])
def test_task_timeout_preserves_cause_and_terminal_work_is_not_replayed(tmp_path, role):
    scenario = _Scenario(tmp_path, mode="approved")
    def timeout(_document):
        raise ModelProviderError("task_timeout", "Task budget stopped: deadline_exhausted")
    getattr(scenario, role).reply = timeout
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    expected = "wa" if role == "worker" else "ra"
    assert outcome["reason"] == "workload_task_timeout:" + expected
    assert outcome["resource_status"] == "clear"
    calls = (len(scenario.worker.requests), len(scenario.reviewer.requests))
    restarted = OrchestrationWorkflowController(scenario.fabric)
    assert _stable(scenario.run(restarted)) == _stable(outcome)
    assert (len(scenario.worker.requests), len(scenario.reviewer.requests)) == calls
    assert scenario.broker.snapshot()['active_count'] == 0


def test_a_recovery_integrity_error_still_blocks_the_workflow(tmp_path, monkeypatch):
    # Source167: only "can't recover safely" lets the workload's own reason stand; an integrity error still blocks.
    from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery

    def changed(*_args, **_kwargs):
        raise ValueError("Recovery changed task scope")
    monkeypatch.setattr(WorkflowFailureRecovery, "plan", changed)
    scenario = _Scenario(tmp_path, mode="approved")

    def timeout(_document):
        raise ModelProviderError("task_timeout", "Task budget stopped: deadline_exhausted")
    scenario.worker.reply = timeout
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    assert outcome["reason"] == "model_recovery_blocked:Recovery changed task scope"


@pytest.mark.parametrize("role", ["worker", "reviewer"])
@pytest.mark.parametrize("code", ["provider_cancelled", "transport_error"])
def test_executor_failure_precedes_dependent_missing_output_and_is_not_replayed(tmp_path, role, code):
    scenario = _Scenario(tmp_path, mode="approved")
    def fail(_document):
        raise ModelProviderError(code, "provider execution did not complete")
    getattr(scenario, role).reply = fail
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "blocked"
    expected = "wa" if role == "worker" else "ra"
    assert outcome["reason"] == "workload_execution_failed:" + expected
    assert outcome["resource_status"] == "clear"
    if role == "worker":
        assert not scenario.reviewer.requests
    calls = (len(scenario.worker.requests), len(scenario.reviewer.requests))
    restarted = OrchestrationWorkflowController(scenario.fabric)
    assert _stable(scenario.run(restarted)) == _stable(outcome)
    assert (len(scenario.worker.requests), len(scenario.reviewer.requests)) == calls
    assert scenario.broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize("mode", ["approved", "repair"])
def test_late_steering_without_round_budget_blocks_without_replaying(tmp_path, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create(max_workers=1, max_repair_rounds=0)
    review_reply = scenario.reviewer.reply

    def late_direction(document):
        answer = review_reply(document)
        if document["assignment"]["workload_id"] == "rb":
            operation_id = scenario.controller.read(scenario.workflow_id)["current_operation_id"]
            scenario.fabric.control_operation(
                operation_id=operation_id, action="steer", command_id="late-direction",
                steering_id="new-requirement", instruction="Also check interruption recovery.",
            )
        return answer

    scenario.reviewer.reply = late_direction
    result = scenario.run()
    assert result["status"] == "blocked"
    assert result["reason"] == "steering_requires_review"
    assert scenario.broker.snapshot()["active_count"] == 0
    assert scenario.counts() == Counter({"wa": 1, "wb": 1, "ra": 1, "rb": 1})
    resumed = scenario.run(OrchestrationWorkflowController(scenario.fabric))
    assert resumed["status"] == "blocked"
    assert resumed["reason"] == "steering_requires_review"
    assert scenario.counts() == Counter({"wa": 1, "wb": 1, "ra": 1, "rb": 1})


@pytest.mark.parametrize("restart_before_repair", [False, True])
def test_accepted_steering_survives_selective_repair_rounds(tmp_path, monkeypatch, restart_before_repair):
    scenario = _Scenario(tmp_path)
    scenario.create(max_workers=1)
    worker_reply = scenario.worker.reply
    instruction = "Keep cancellation recovery in the acceptance criteria."

    def steer_first_round(document):
        answer = worker_reply(document)
        if document["assignment"]["workload_id"] == "wa" and document["round_index"] == 0:
            scenario.fabric.control_operation(
                operation_id=scenario.controller.read(scenario.workflow_id)["current_operation_id"],
                action="steer", command_id="first-round-direction", steering_id="retain-recovery",
                instruction=instruction,
            )
        return answer

    scenario.worker.reply = steer_first_round
    if restart_before_repair:
        run_operation = scenario.fabric.run_operation
        interrupted = False

        def interrupt_before_repair(**kwargs):
            nonlocal interrupted
            context = scenario.fabric._operation_plan(kwargs["operation_id"])["workflow_context"]
            if context["round_index"] == 1 and not interrupted:
                interrupted = True
                raise RuntimeError("test interruption after steering inheritance")
            return run_operation(**kwargs)

        monkeypatch.setattr(scenario.fabric, "run_operation", interrupt_before_repair)
        with pytest.raises(RuntimeError, match="test interruption"):
            scenario.run()
        result = scenario.run(OrchestrationWorkflowController(scenario.fabric))
    else:
        result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 2
    for row in result["rounds"]:
        native = scenario.fabric.operation(row["operation_id"])
        assert [item["instruction"] for item in native["operation"]["steering"]] == [instruction]
    requests = list(zip(scenario.worker.requests, scenario.worker.payloads))
    repaired_request = next(request for request, doc in requests if doc["round_index"] == 1)
    assert any(instruction in message.content for message in repaired_request.messages)
    counts = scenario.counts()
    assert scenario.run(OrchestrationWorkflowController(scenario.fabric))["status"] == "accepted"
    assert scenario.counts() == counts
    assert scenario.broker.snapshot()["active_count"] == 0


def test_repair_steering_refreshes_only_the_old_approved_review(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create(max_workers=1)
    worker_reply = scenario.worker.reply

    def steer_repair(document):
        answer = worker_reply(document)
        if document["round_index"] == 1:
            scenario.fabric.control_operation(
                operation_id=scenario.controller.read(scenario.workflow_id)["current_operation_id"],
                action="steer", command_id="repair-direction", steering_id="global-requirement",
                instruction="All assignments must satisfy the new cancellation requirement.",
            )
        return answer

    scenario.worker.reply = steer_repair
    result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 3
    assert scenario.counts() == Counter({"wa": 2, "wb": 1, "ra": 2, "rb": 2})
    assert scenario.broker.snapshot()["active_count"] == 0
    counts = scenario.counts()
    assert scenario.run(OrchestrationWorkflowController(scenario.fabric))["status"] == "accepted"
    assert scenario.counts() == counts


@pytest.mark.parametrize("cause", ["caller_cancelled", "workflow_deadline"])
def test_workflow_stop_keeps_noncooperative_provider_owned_until_drain(tmp_path, monkeypatch, cause):
    import agent_rocko.orchestrator_fabric as fabric_module

    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create(max_workers=1)
    entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
    stopped.reason = cause
    original = scenario.worker.reply
    supervisors = []
    supervisor_type = fabric_module.RecursiveOperationSupervisor

    def record_supervisor(*args, **kwargs):
        supervisor = supervisor_type(*args, **kwargs)
        supervisors.append(supervisor)
        return supervisor

    def ignore_stop(document):
        entered.set()
        assert release.wait(8), "test must release its deliberately stuck provider"
        return original(document)

    monkeypatch.setattr(fabric_module, "RecursiveOperationSupervisor", record_supervisor)
    scenario.worker.reply = ignore_stop
    try:
        with ThreadPoolExecutor(max_workers=1) as caller:
            pending = caller.submit(scenario.run, cancellation=stopped)
            assert entered.wait(3)
            stopped.set()
            try:
                result = pending.result(timeout=2)
                assert result["status"] == ("cleanup_required" if cause == "workflow_deadline" else "stopping")
                assert result["reason"] == cause
                assert result["resource_status"] == "active"
                assert scenario.broker.snapshot()["active_count"] == 1
                assert not scenario.reviewer.requests
                repeated = scenario.run(OrchestrationWorkflowController(scenario.fabric))
                assert repeated["status"] == result["status"]
                assert repeated["resource_status"] == "active"
                assert len(scenario.worker.requests) == 1
            finally:
                release.set()
    finally:
        release.set()
    for supervisor in supervisors:
        assert supervisor.wait_for_drain(timeout=3)
    final = scenario.controller.read(scenario.workflow_id)
    assert final["status"] == ("blocked" if cause == "workflow_deadline" else "cancelled")
    assert final["resource_status"] == "clear"
    assert scenario.broker.snapshot()["active_count"] == 0
    assert len(scenario.worker.requests) == 1
    assert not scenario.reviewer.requests


@pytest.mark.parametrize("mode,restart", [("approved", False), ("repair", False), ("approved", True)])
def test_late_steering_refreshes_reviews_before_selective_repair(tmp_path, monkeypatch, mode, restart):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create(max_workers=1)
    reply = scenario.reviewer.reply
    instruction = "Also check interruption recovery."

    def late_direction(document):
        answer = reply(document)
        if document["assignment"]["workload_id"] == "rb" and document["round_index"] == 0:
            scenario.fabric.control_operation(
                operation_id=scenario.controller.read(scenario.workflow_id)["current_operation_id"],
                action="steer", command_id="late-direction", steering_id="new-requirement",
                instruction=instruction)
        return answer

    scenario.reviewer.reply = late_direction
    if restart:
        run = scenario.fabric.run_operation
        interrupted = False

        def interrupt(**kwargs):
            nonlocal interrupted
            context = scenario.fabric._operation_plan(kwargs["operation_id"])["workflow_context"]
            if context["round_index"] == 1 and not interrupted:
                interrupted = True
                raise RuntimeError("interruption before fresh review")
            return run(**kwargs)

        monkeypatch.setattr(scenario.fabric, "run_operation", interrupt)
        with pytest.raises(RuntimeError, match="interruption before fresh review"):
            scenario.run()
        result = scenario.run(OrchestrationWorkflowController(scenario.fabric))
    else:
        result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    expected = Counter({"wa": 1, "wb": 1, "ra": 2, "rb": 2})
    if mode == "repair":
        expected.update({"wa": 1, "ra": 1})
    assert scenario.counts() == expected
    assert len(result["rounds"]) == (3 if mode == "repair" else 2)
    refreshed = scenario.fabric.operation(result["rounds"][1]["operation_id"])
    assert set(refreshed["outputs"]) == {"ra", "rb"}
    manifest = [{"steering_id": "new-requirement", "instruction_sha256": hashlib.sha256(instruction.encode()).hexdigest()}]
    assert all(receipt["steering"] == manifest for receipt in refreshed["outputs"].values())
    for request, document in zip(scenario.reviewer.requests, scenario.reviewer.payloads):
        if document["round_index"] > 0:
            assert any(instruction in message.content for message in request.messages)
    assert scenario.run(OrchestrationWorkflowController(scenario.fabric))["status"] == "accepted"
    assert scenario.counts() == expected
    state = scenario.broker.snapshot()
    assert state["active_count"] == state["active_activity_count"] == state["cleanup_required_count"] == 0


def test_repeated_late_steering_stops_at_existing_round_budget(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create(max_workers=1, max_repair_rounds=1)
    reply = scenario.reviewer.reply

    def keep_steering(document):
        answer = reply(document)
        if document["assignment"]["workload_id"] == "rb":
            index = document["round_index"]
            scenario.fabric.control_operation(
                operation_id=scenario.controller.read(scenario.workflow_id)["current_operation_id"],
                action="steer", command_id=f"late-{index}", steering_id=f"requirement-{index}",
                instruction=f"Also check requirement {index}.")
        return answer

    scenario.reviewer.reply = keep_steering
    result = scenario.run()
    assert result["status"] == "blocked"
    assert result["reason"] == "steering_requires_review"
    assert len(result["rounds"]) == 2
    assert scenario.counts() == Counter({"wa": 1, "wb": 1, "ra": 2, "rb": 2})
    assert scenario.broker.snapshot()["active_count"] == 0


def test_review_only_round_requires_original_plan_and_frozen_worker_evidence(tmp_path):
    from agent_rocko.orchestration_workflow_plan import make_context

    scenario = _Scenario(tmp_path)
    reviewer = {**next(row for row in scenario.workloads if row["workload_id"] == "ra"), "depends_on": []}
    arguments = dict(operation_id="unbound-review", owner_capsule_id="rocko", workloads=[reviewer],
                     attached_client_ids=[], command_id="unbound-review")
    with pytest.raises(ValueError, match="between 2 and 64"):
        scenario.fabric.create_operation(**arguments)
    context = make_context(scenario.workflow_id, 1, scenario.workloads, {}, [])
    with pytest.raises(ValueError, match="frozen dependency evidence"):
        scenario.fabric.create_operation(**arguments, _workflow_context=context)
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()["active_count"] == 0


def test_steering_racing_round_seal_is_inherited_before_review(tmp_path, monkeypatch):
    import time
    from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority

    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create(max_workers=1)
    reply = scenario.reviewer.reply

    def late_direction(document):
        answer = reply(document)
        if document["assignment"]["workload_id"] == "rb" and document["round_index"] == 0:
            scenario.fabric.control_operation(
                operation_id=scenario.controller.read(scenario.workflow_id)["current_operation_id"],
                action="steer", command_id="late-direction", steering_id="first-direction",
                instruction="Check the first requirement.")
        return answer

    scenario.reviewer.reply = late_direction
    change_status = DurableOperationGraphAuthority.change_status
    injected = False

    def race(authority, status, **kwargs):
        nonlocal injected
        if kwargs["command_id"].startswith("workflow-stale-review-") and not injected:
            injected = True
            snapshot = authority.snapshot()
            authority.steer("racing-direction", "Check the newer requirement too.",
                            expected_operation_revision=snapshot.revision,
                            observed_at_ns=max(time.time_ns(), snapshot.updated_at_ns), command_id="race-steer")
        return change_status(authority, status, **kwargs)

    monkeypatch.setattr(DurableOperationGraphAuthority, "change_status", race)
    result = scenario.run()
    assert injected
    assert result["status"] == "accepted", result["reason"]
    assert scenario.counts() == Counter({"wa": 1, "wb": 1, "ra": 2, "rb": 2})
    final = scenario.fabric.operation(result["rounds"][-1]["operation_id"])
    for receipt in final["outputs"].values():
        assert [row["steering_id"] for row in receipt["steering"]] == ["first-direction", "racing-direction"]
    assert scenario.broker.snapshot()["active_count"] == 0
