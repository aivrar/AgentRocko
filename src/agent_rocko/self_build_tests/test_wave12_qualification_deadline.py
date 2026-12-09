"""Wave12: the candidate qualification deadline fits the grown self_build_tests suite and stays fail-closed."""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import production_self_build as production
from agent_rocko import self_build_behavioral_qualification as sb_qual
from agent_rocko import self_build_regression_checks as sb_reg


class QualificationDeadline(unittest.TestCase):
    def test_default_candidate_deadline_is_at_least_240_seconds(self):
        self.assertGreaterEqual(sb_qual.QUALIFICATION_SECONDS, 240)
        self.assertEqual(sb_qual._run_seconds(None, 15, None), sb_qual.QUALIFICATION_SECONDS)
        # A baseline runs at most 32 named tests and keeps its own shorter bound.
        self.assertEqual(sb_qual._run_seconds(None, 15, ("test_a.py",)), sb_qual.BASELINE_SECONDS)
        self.assertLess(sb_qual.BASELINE_SECONDS, 120)
        self.assertIn("_run_seconds(workspace_command, workspace_timeout_seconds, baseline_tests)",
                      inspect.getsource(sb_qual.qualify))

    def test_cpu_rlimit_matches_the_wall_deadline(self):
        import resource
        seen = {}
        with mock.patch.object(resource, "setrlimit", side_effect=lambda kind, pair: seen.__setitem__(kind, pair)), \
                mock.patch.object(sb_qual.os, "sched_setaffinity"), mock.patch.object(sb_qual.os, "nice"):
            sb_qual._limits()
        self.assertEqual(seen[resource.RLIMIT_CPU], (sb_qual.QUALIFICATION_SECONDS,) * 2)
        self.assertGreaterEqual(seen[resource.RLIMIT_CPU][0], 240)

    def test_outer_and_inner_budgets_nest(self):
        self.assertGreater(production.HARNESS_BEHAVIOR_TIMEOUT_SECONDS, sb_qual.QUALIFICATION_SECONDS)
        self.assertEqual(production.HARNESS_BEHAVIOR_TIMEOUT_SECONDS, 270)
        self.assertLess(sb_reg.RUN_SECONDS, sb_qual.QUALIFICATION_SECONDS)
        self.assertLess(sb_reg.ALONE_SECONDS, sb_reg.RUN_SECONDS)
        template = inspect.getsource(production)
        self.assertIn('"check-harness-behavior",\n                "agent-rocko-harness-behavior-evaluator",', template)
        self.assertIn("None,\n                HARNESS_BEHAVIOR_TIMEOUT_SECONDS,", template)

    def test_caller_supplied_tight_deadline_is_kept(self):
        command = ("python", "-c", "pass")
        self.assertEqual(sb_qual._run_seconds(command, 1, None), 1)
        self.assertEqual(sb_qual._run_seconds(command, 7, None), 7)

    def test_out_of_bound_caller_deadline_fails_closed_before_dispatch(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(sb_qual.sys, "platform", "linux"), \
                mock.patch.object(Path, "is_file", return_value=True), \
                mock.patch.object(sb_qual.os, "access", return_value=True), \
                mock.patch.object(sb_qual.subprocess, "Popen", side_effect=AssertionError("dispatched")):
            for seconds in (0, -1, sb_qual.MAX_WORKSPACE_SECONDS + 1, True, 1.5, "1"):
                with self.subTest(seconds=seconds), self.assertRaisesRegex(ValueError, "duration is outside"):
                    sb_qual.qualify(root, workspace_command=("python", "-c", "pass"),
                                    workspace_timeout_seconds=seconds)


if __name__ == "__main__":
    unittest.main()
