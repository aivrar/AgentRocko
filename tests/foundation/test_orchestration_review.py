"""Behavioral coverage for bounded workflow review parsing."""

import json
import unittest

from agent_rocko.orchestration_review import parse_workflow_review
from agent_rocko.reviewer_contract import parse_strict_reviewer_verdict

PLAN, EVIDENCE, OTHER = "a" * 64, "b" * 64, "c" * 64


def review(rejected=False):
    return {"schema_version": 2, "plan_sha256": PLAN,
            "verdict": "rejected" if rejected else "approved",
            "summary": " Summary intact. ", "evidence_sha256": [EVIDENCE],
            "blocking_findings": ([{"workload_id": "worker", "kind": "repairable",
                                    "detail": " Fix defect. "}] if rejected else []),
            "suggested_tasks": [{"title": " Follow up ", "reason": " Useful. ",
                                 "workload_ids": ["worker"]}]}


def parse(value, **overrides):
    arguments = dict(expected_evidence_sha256=[EVIDENCE], plan_sha256=PLAN,
                     worker_ids=["worker"])
    arguments.update(overrides)
    return parse_workflow_review(json.dumps(value, ensure_ascii=False), **arguments)


class WorkflowReviewTests(unittest.TestCase):
    def invalid(self, value, **overrides):
        with self.assertRaises(ValueError):
            parse(value, **overrides)

    def test_roundtrip_and_multiple_defects(self):
        for rejected in (False, True):
            value = review(rejected)
            self.assertEqual(parse(value), value)
        value = review(True)
        for kind in ("harness", "authorization", "scope", "stale_evidence"):
            value["blocking_findings"].append(
                {"workload_id": "worker", "kind": kind, "detail": "Another defect"})
        self.assertEqual(parse(value), value)

    def test_identity_and_invalid_expected_arguments(self):
        for changes in ({"plan_sha256": OTHER}, {"evidence_sha256": []},
                        {"evidence_sha256": [OTHER]}):
            self.invalid(dict(review(), **changes))
        self.assertEqual(parse(dict(review(), evidence_sha256=[EVIDENCE] * 2)), review())
        for overrides in ({"plan_sha256": OTHER}, {"plan_sha256": "A" * 64},
                          {"plan_sha256": None}, {"expected_evidence_sha256": [OTHER]},
                          {"expected_evidence_sha256": [None]},
                          {"expected_evidence_sha256": EVIDENCE},
                          {"worker_ids": "worker"}, {"worker_ids": [""]},
                          {"worker_ids": [None]}, {"worker_ids": ["worker"] * 2},
                          {"worker_ids": [str(i) for i in range(65)]}):
            self.invalid(review(), **overrides)
        self.assertEqual(parse(review(), worker_ids=["worker"] + [str(i) for i in range(63)]), review())

    def test_structure_scope_and_verdict(self):
        for field, invalids in {
            "schema_version": [True, 2.0, "2", 1, None],
            "plan_sha256": ["A" * 64, [], None], "verdict": [True, "unknown"],
            "summary": ["", " ", 1], "evidence_sha256": [None, [True]],
            "blocking_findings": [{}, ["legacy"]], "suggested_tasks": [{}, [None]],
        }.items():
            for invalid in invalids:
                with self.subTest(field=field, invalid=invalid):
                    self.invalid(dict(review(), **{field: invalid}))
        for key in review():
            value = review(); del value[key]
            self.invalid(value)
        self.invalid(dict(review(), extra=True))
        for field, invalid in (("workload_id", "foreign"), ("workload_id", []),
                               ("kind", "runtime"), ("kind", []), ("detail", " "),
                               ("extra", True)):
            value = review(True); value["blocking_findings"][0][field] = invalid
            self.invalid(value)
        for field, invalid in (("workload_ids", ["foreign"]), ("workload_ids", []),
                               ("workload_ids", ["worker"] * 2), ("workload_ids", [None]),
                               ("title", ""), ("reason", None), ("extra", True)):
            value = review(); value["suggested_tasks"][0][field] = invalid
            self.invalid(value)
        self.invalid(dict(review(True), verdict="approved"))
        self.invalid(dict(review(), verdict="rejected"))

    def test_json_failures(self):
        raw = json.dumps(review())
        for content in (None, "{", "[]", raw + raw, "[" * 2000 + "]" * 2000,
                        "[" * 2000, raw.replace('"schema_version": 2', '"schema_version": 2, "schema_version": 2'),
                        raw.replace('"title":', '"title": "duplicate", "title":'),
                        raw.replace('"schema_version": 2', '"schema_version": NaN'),
                        raw.replace('"schema_version": 2', '"schema_version": Infinity'),
                        raw.replace('"schema_version": 2', '"schema_version": 1e999')):
            with self.subTest(content=str(content)[:50]), self.assertRaises(ValueError):
                parse_workflow_review(content, [EVIDENCE], plan_sha256=PLAN, worker_ids=["worker"])

    def test_byte_and_count_boundaries(self):
        for location, field, maximum in (("root", "summary", 16384),
                                        ("blocking_findings", "detail", 1024),
                                        ("suggested_tasks", "title", 160),
                                        ("suggested_tasks", "reason", 1024)):
            value = review(True)
            target = value if location == "root" else value[location][0]
            target[field] = "é" * (maximum // 2)
            self.assertEqual(parse(value), value)
            target[field] += "é"
            self.invalid(value)
        value = review(True)
        value["blocking_findings"] *= 2
        self.invalid(value)
        value["blocking_findings"] = [dict(value["blocking_findings"][0], detail=str(i)) for i in range(32)]
        value["suggested_tasks"] *= 8
        self.assertEqual(parse(value), value)
        self.invalid(dict(value, blocking_findings=value["blocking_findings"] + [dict(value["blocking_findings"][0], detail="33")]))
        self.invalid(dict(value, suggested_tasks=value["suggested_tasks"] * 2))
        raw = json.dumps(review())
        padded = raw + " " * (65536 - len(raw.encode("utf-8")))
        self.assertEqual(parse_workflow_review(padded, [EVIDENCE], plan_sha256=PLAN, worker_ids=["worker"]), review())
        with self.assertRaises(ValueError):
            parse_workflow_review(padded + " ", [EVIDENCE], plan_sha256=PLAN, worker_ids=["worker"])

    def test_legacy_remains_separate(self):
        legacy = {key: review()[key] for key in
                  ("verdict", "summary", "evidence_sha256", "blocking_findings")}
        self.assertEqual(parse_strict_reviewer_verdict(json.dumps(legacy), [EVIDENCE]), legacy)
        self.invalid(legacy)
