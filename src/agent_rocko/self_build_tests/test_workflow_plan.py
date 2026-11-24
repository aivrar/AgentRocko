"""Behavioral tests for immutable workflow planning and evidence scope."""

import copy
import hashlib
import json
import unittest

from agent_rocko.orchestration_workflow_plan import (
    canonical_bytes, evidence_prompt, make_context, normalize_policy,
    plan_sha256, select_repairs,
)
from agent_rocko.workflow_failure_recovery import DEFAULT_RECOVERY


def spec(wid, deps=(), role="worker"):
    return dict(workload_id=wid, capsule_id="capsule-" + wid, role=role,
                routing_phase="default", prompt="assignment " + wid,
                depends_on=list(deps), max_output_tokens=100)


def plan():
    return [spec("a"), spec("b"), spec("r", ["a", "b"], "reviewer"),
            spec("s", ["a"], "reviewer")]


def receipt(body):
    return {"artifact": {"sha256": hashlib.sha256(body.encode()).hexdigest(), "ref": body},
            "metadata": {"accepted": True}}


def finding(wid="a", kind="repairable"):
    return dict(workload_id=wid, kind=kind, detail="fix defect")


def review(blockers):
    return dict(schema_version=2, verdict="rejected" if blockers else "approved",
                plan_sha256="a" * 64, summary="checked", evidence_sha256=[],
                blocking_findings=blockers, suggested_tasks=[{"title": "advisory only"}])


class WorkflowPlanTests(unittest.TestCase):
    def test_policy_and_canonical(self):
        self.assertEqual(normalize_policy({}), dict(max_repair_rounds=None, max_workers=4,
                                                   deadline_seconds=1800, task_list_requested=False,
                                                   failure_recovery=DEFAULT_RECOVERY))
        for key, values in {"max_repair_rounds": [True, 2.0, -1, 5],
                            "max_workers": [False, 0, 17], "deadline_seconds": [29, 7201],
                            "task_list_requested": [0, "yes"], "extra": [1]}.items():
            for value in values:
                with self.assertRaises(ValueError): normalize_policy({key: value})
        for rounds, workers, seconds in ((0, 1, 30), (4, 16, 7200)):
            self.assertEqual(normalize_policy(dict(max_repair_rounds=rounds, max_workers=workers,
                                                   deadline_seconds=seconds))["max_workers"], workers)
        self.assertEqual(canonical_bytes({"z": "é", "a": 1}), '{"a":1,"z":"é"}'.encode())
        for value in (float("nan"), float("inf"), {1: "bad"}, (1,)):
            with self.assertRaises(ValueError): canonical_bytes(value)

    def test_repairs_and_transitive_staleness(self):
        original = plan(); snapshot = copy.deepcopy(original)
        selected, findings = select_repairs(original, {"r": review([finding()]), "s": review([])})
        self.assertEqual([s["workload_id"] for s in selected], ["a", "r", "s"])
        self.assertEqual(selected[1]["depends_on"], ["a"])
        self.assertEqual(findings, [finding()])
        self.assertEqual(original, snapshot)
        self.assertEqual(select_repairs(original, {"r": review([])}), ([], []))
        original.insert(2, spec("c", ["a"]))
        original.insert(3, spec("d", ["c"]))
        original.append(spec("t", ["d"], "reviewer"))
        selected, _ = select_repairs(original, {"r": review([finding()])})
        self.assertEqual([s["workload_id"] for s in selected], ["a", "c", "d", "r", "s", "t"])
        self.assertEqual(selected[0], original[0])

    def test_blockers_and_bad_scope(self):
        for kind in ("harness", "authorization", "scope", "stale_evidence"):
            with self.assertRaisesRegex(ValueError, "review_blocked:" + kind):
                select_repairs(plan(), {"r": review([finding(), finding(kind=kind)])})
        for reviews in ({"a": review([])}, {"unknown": review([])},
                        {"s": review([finding("b")])}, {"r": review([finding("r")])}):
            with self.assertRaises(ValueError): select_repairs(plan(), reviews)
        for dep in ("missing", "r", "a"):
            invalid = plan(); invalid[0]["depends_on"] = [dep]
            with self.assertRaises(ValueError): plan_sha256(invalid)

    def test_evidence_merge_identity_and_revision(self):
        original = plan(); prior = {"a": receipt("old"), "b": receipt("frozen")}
        context = make_context("flow", 1, original, prior, [finding()])
        saved = copy.deepcopy(context)
        selected, _ = select_repairs(original, {"r": review([finding()])})
        reader = lambda artifact: artifact["ref"]
        for reviewer in selected[1:]:
            prompt, hashes = evidence_prompt(reviewer, {"a": receipt("new")}, context, read_artifact=reader)
            payload = json.loads(prompt.splitlines()[-1])
            self.assertEqual(payload["original_workloads"], original)
            self.assertEqual(payload["plan_sha256"], context["plan_sha256"])
            self.assertEqual(payload["dependencies"][0]["output"], "new")
            expected = [receipt("new")["artifact"]["sha256"]]
            if reviewer["workload_id"] == "r":
                expected.append(receipt("frozen")["artifact"]["sha256"])
            self.assertEqual(hashes, expected)
        prompt, hashes = evidence_prompt(selected[0], {}, context, read_artifact=reader)
        self.assertEqual(json.loads(prompt.splitlines()[-1])["previous_own_output"]["output"], "old")
        self.assertEqual(hashes, [])
        self.assertEqual(context, saved)
        self.assertNotEqual(context["plan_sha256"], make_context("flow", 2, original, prior, [finding()])["plan_sha256"])
        prior["a"] = receipt("changed")
        self.assertNotEqual(context["plan_sha256"], make_context("flow", 1, original, prior, [finding()])["plan_sha256"])
        self.assertNotEqual(context["plan_sha256"], make_context("flow", 1, original, saved["prior_outputs"], [])["plan_sha256"])

    def test_fail_closed_and_first_round(self):
        original = plan(); context = make_context("flow", 0, original, {}, [])
        reads = []
        def reader(artifact):
            reads.append(artifact)
            return artifact["ref"]
        self.assertEqual(evidence_prompt(original[0], {}, context, read_artifact=reader)[1], [])
        with self.assertRaisesRegex(ValueError, "missing dependency output:a"):
            evidence_prompt(original[2], {}, context, read_artifact=reader)
        tampered = copy.deepcopy(context); tampered["round_index"] = 1
        with self.assertRaisesRegex(ValueError, "context hash mismatch"):
            evidence_prompt(original[2], {}, tampered, read_artifact=reader)
        self.assertEqual(reads, [])
        for key in ("workload_id", "capsule_id", "role", "routing_phase", "prompt", "max_output_tokens", "depends_on"):
            changed = dict(original[0]); changed[key] = ["b"] if key == "depends_on" else "changed"
            with self.assertRaises(ValueError): evidence_prompt(changed, {}, context, read_artifact=reader)
        for outputs in ({"r": receipt("x")}, {"foreign": {}}, {"a": {"artifact": {"sha256": "bad"}}}):
            with self.assertRaises(ValueError): evidence_prompt(original[2], outputs, context, read_artifact=reader)
        for round_index in (True, -1, 17):  # Source305: rounds go up to the storage guard, index 16.
            with self.assertRaises(ValueError): make_context("flow", round_index, original, {}, [])
        oversized = plan(); oversized[0]["prompt"] = "é" * 32768
        with self.assertRaises(ValueError): plan_sha256(oversized)
        with self.assertRaises(ValueError): make_context("flow", 0, original, {"a": receipt("x" * 262144)}, [])
        with self.assertRaisesRegex(ValueError, "evidence prompt exceeds byte bound"):
            evidence_prompt(original[2], {"a": receipt("x"), "b": receipt("y")}, context,
                            read_artifact=lambda artifact: "x" * 140000)
