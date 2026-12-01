import json
import re
import unittest

try:
    from agent_rocko import skill_suite_evaluator as ev
except ImportError:
    ev = None

from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyEvaluationError,
    PolicyGateReview,
    held_out_case_manifest_sha256,
)

FIELDS = (("name", "string"), ("n", "integer"), ("x", "number"), ("ok", "boolean"))
GOOD = '{"name":"a","n":1,"x":1.5,"ok":true}'


def make_gate(cases, fixture=None):
    ids = [c["case_id"] for c in cases]
    return HeldOutPolicyGate(
        1, "gate-1", "skill", "base-1", "cand-1", "prop", "eval", "rev",
        tuple(ids), held_out_case_manifest_sha256(ids),
        fixture or ev.suite_fixture_sha256(cases),
        20, 50000, 0, 1, 0, 1,
    )


class Runner:
    def __init__(self, bad=False):
        self.call_count = 0
        self.bad = bad

    def __call__(self, prompt, skill_text):
        self.call_count += 1
        if self.bad:
            return "nope"
        if skill_text is None:
            return ev.RunObservation("Sure! Here you go.", 200, 2, 10)
        fields = None
        for case in ev.STRICT_JSON_CASES:
            if ev.case_prompt(case) == prompt:
                fields = case["fields"]
        vals = {"string": "a", "integer": 1, "number": 1.5, "boolean": True}
        text = json.dumps({k: vals[t] for k, t in fields})
        return ev.RunObservation(text, 100, 1, 10)


class SkillSuiteTests(unittest.TestCase):
    def test_cases_valid(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        ids = [c["case_id"] for c in ev.STRICT_JSON_CASES]
        self.assertEqual(ids, [f"sj-{i:02d}" for i in range(1, 25)])
        for c in ev.STRICT_JSON_CASES:
            keys = [k for k, _ in c["fields"]]
            self.assertIn(len(keys), (3, 4))
            self.assertEqual(len(keys), len(set(keys)))
            for k, t in c["fields"]:
                self.assertRegex(k, r"\A[a-z][a-z0-9_]*\Z")
                self.assertIn(t, ev.FIELD_TYPES)
            self.assertTrue(any(t != "string" for _, t in c["fields"]))

    def test_prompt_deterministic(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        self.assertEqual(
            ev.case_prompt(ev.STRICT_JSON_CASES[0]),
            "Report these fields for the city of Lyon: name (string), "
            "population (integer), is_capital (boolean)",
        )

    def test_grader(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        g = lambda t: ev.grade_strict_json(t, FIELDS)
        self.assertTrue(g(GOOD))
        self.assertTrue(g(" " + GOOD + "\n"))
        self.assertFalse(g("```json\n" + GOOD + "\n```"))
        self.assertFalse(g("Here: " + GOOD))
        self.assertFalse(g('{"name":"a","n":1,"x":1.5,"ok":true,"z":1}'))
        self.assertFalse(g('{"name":"a","n":1,"x":1.5}'))
        self.assertFalse(g('{"name":"a","n":true,"x":1.5,"ok":true}'))
        self.assertFalse(g('{"name":"a","n":1,"x":NaN,"ok":true}'))
        self.assertFalse(g('{"name":"a","n":1.5,"x":1,"ok":true}'))
        self.assertFalse(g("[1]"))
        sj01 = ev.STRICT_JSON_CASES[0]["fields"]
        h = lambda t: ev.grade_strict_json(t, sj01)
        self.assertFalse(h(
            '{"name":"Lyon","population":true,"population":522250,'
            '"is_capital":false}'
        ))
        self.assertFalse(h(
            '{"name":"Lyon","name":"Lyon","population":522250,'
            '"is_capital":false}'
        ))
        self.assertTrue(h(
            '{"name":"Lyon","population":522250,"is_capital":false}'
        ))

    def test_fixture_hash(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        cases = ev.STRICT_JSON_CASES
        h = ev.suite_fixture_sha256(cases)
        self.assertEqual(h, ev.suite_fixture_sha256(list(cases)))
        self.assertRegex(h, r"\A[0-9a-f]{64}\Z")
        changed = list(cases)
        changed[0] = dict(changed[0], subject="the city of Paris")
        self.assertNotEqual(h, ev.suite_fixture_sha256(changed))

    def test_full_gate_passes(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        cases = ev.STRICT_JSON_CASES
        gate = make_gate(cases)
        ticks = iter(range(1, 1000))
        base, cand = ev.run_paired_suite(
            gate, cases, Runner(), skill_text=ev.STRICT_JSON_SKILL_TEXT,
            clock_ns=lambda: next(ticks),
        )
        self.assertEqual(len(base), 24)
        m = ev.results_manifests(base, cand)
        review = PolicyGateReview(
            1, "gate-1", "cand-1", "rev", True,
            m["baseline_results_sha256"], m["candidate_results_sha256"],
            "a" * 64, 5000,
        )
        out = HeldOutPolicyEvaluator.evaluate(
            gate, base, cand, review, completed_at_ns=6000
        )
        self.assertTrue(out.passed)
        self.assertEqual(out.wins, 24)

    def test_preflight_rejections(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        cases = ev.STRICT_JSON_CASES
        runner = Runner()
        wrong_fixture = make_gate(cases, fixture="b" * 64)
        with self.assertRaises(PolicyEvaluationError):
            ev.run_paired_suite(wrong_fixture, cases, runner,
                                skill_text="s", clock_ns=lambda: 1)
        gate = make_gate(cases)
        with self.assertRaises(PolicyEvaluationError):
            ev.run_paired_suite(gate, cases[:-1], runner,
                                skill_text="s", clock_ns=lambda: 1)
        with self.assertRaises(PolicyEvaluationError):
            ev.run_paired_suite(gate, cases, runner,
                                skill_text="", clock_ns=lambda: 1)
        self.assertEqual(runner.call_count, 0)

    def test_non_observation_type_error(self):
        self.assertIsNotNone(ev, "gap: skill_suite_evaluator missing")
        cases = ev.STRICT_JSON_CASES
        with self.assertRaises(TypeError):
            ev.run_paired_suite(make_gate(cases), cases, Runner(bad=True),
                                skill_text="s", clock_ns=lambda: 1)


if __name__ == "__main__":
    unittest.main()
