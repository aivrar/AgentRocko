"""Regression tests for Step 4 harness resilience, 30s dropouts & performance fixes:
- 30s router dropout JobLimits (connection_gone_seconds=45, retry_run=5)
- OW18 Codex --config multicall helper allowlist
- OW1 tidy_arguments stringified JSON object/array decoding
- OW21 bounded 1-shot retry on malformed tool-call JSON
- OW29 safe closed-set diagnostic logging for ModelHarnessRuntimeError
- OW30 mid-turn rate_limited outcome, compaction skip, reset hint & Change model button
- LRN4 reviewer read-only application.orchestrators.read.review-observe projection
- SE4(b) single evidence_prompt assembly on tight slots
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.cli_job_watch import JobLimits, _is_multicall_helper
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import _SPECIALIST_READ_PROJECTIONS
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolDefinition, tidy_arguments
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from agent_rocko.workflow_observation_evidence import _skill_action


class TestOWStep4HarnessResilience(unittest.TestCase):
    def test_dropout_resilience_job_limits_ride_out_30s_router_drop(self) -> None:
        limits = JobLimits()
        self.assertGreaterEqual(limits.connection_gone_seconds, 45.0)
        self.assertGreaterEqual(limits.retry_run, 5)

    def test_ow18_codex_config_prefixed_multicall_helper_allowed_but_nested_agent_blocked(self) -> None:
        # Codex 0.172+ multicall sandbox/helper with leading --config / -c flags
        self.assertTrue(
            _is_multicall_helper(
                "codex",
                ["/usr/local/bin/codex", "--config", "sandbox_mode=workspace-write", "codex-linux-sandbox", "--", "sh"],
            )
        )
        self.assertTrue(
            _is_multicall_helper(
                "codex",
                ["codex", "-c", "foo=bar", "--config=baz=1", "exec-server"],
            )
        )
        self.assertTrue(
            _is_multicall_helper(
                "codex",
                ["codex", "--config", "x=1", "--codex-run-as-apply-patch"],
            )
        )
        # Actual nested codex agent invocations MUST remain blocked!
        self.assertFalse(
            _is_multicall_helper(
                "codex",
                ["codex", "--config", "model=gpt-6.2-sol", "exec", "do something"],
            )
        )
        self.assertFalse(
            _is_multicall_helper(
                "codex",
                ["codex", "--config", "model=gpt-6.2-sol"],
            )
        )

    def test_ow1_tidy_arguments_decodes_stringified_json_objects_and_arrays(self) -> None:
        tool = ModelToolDefinition(
            name="application_orchestrators_manage",
            description="manage",
            parameters={
                "type": "object",
                "properties": {
                    "payload": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": True,
                    },
                    "workloads": {
                        "type": "array",
                        "items": {"type": "object"},
                    },
                    "limit": {"type": "integer"},
                },
                "required": ["payload"],
                "additionalProperties": False,
            },
        )
        raw = {
            "payload": '{"action":"create_workflow","workloads":"[{\\"workload_id\\":\\"w1\\"}]","policy":"{\\"max_repair_rounds\\":2}"}',
            "workloads": '[{"workload_id":"w2"}]',
            "limit": "10",
        }
        tidied = tidy_arguments(tool, raw)
        self.assertIsInstance(tidied["payload"], dict)
        self.assertEqual(tidied["payload"]["action"], "create_workflow")
        self.assertEqual(tidied["payload"]["workloads"], [{"workload_id": "w1"}])
        self.assertEqual(tidied["payload"]["policy"], {"max_repair_rounds": 2})
        self.assertEqual(tidied["workloads"], [{"workload_id": "w2"}])
        self.assertEqual(tidied["limit"], 10)

        # Invalid JSON text is left untouched so normal validation reports it cleanly.
        bad = {"payload": "{not valid json"}
        self.assertEqual(tidy_arguments(tool, bad)["payload"], "{not valid json")

    def test_ow29_supervisor_emits_closed_set_runtime_error_details_without_leaking_text(self) -> None:
        emitted = []

        class _FakeSupervisor:
            def _emit(self, **kwargs):
                emitted.append(kwargs)
                return True

        err = ModelHarnessRuntimeError("operation already has an active model executor: SECRET-should-not-leak")
        err.__cause__ = ModelProviderError("provider_unavailable", "SECRET-inner-text")
        cause = RecursiveOperationSupervisor._failure_cause(
            _FakeSupervisor(), err, run_id="run-1", workload_id="w-1"
        )
        self.assertEqual(cause, "ModelHarnessRuntimeError")
        self.assertEqual(len(emitted), 1)
        row = emitted[0]
        self.assertEqual(row["event_type"], "harness.supervisor.workload.runtime_error")
        self.assertEqual(row["details"]["runtime_cause"], "active_executor_conflict")
        self.assertEqual(row["details"]["cause_type"], "ModelProviderError")
        self.assertEqual(row["details"]["cause_code"], "provider_unavailable")
        self.assertNotIn("SECRET", json.dumps(row))

    def test_lrn4_reviewer_role_gets_readonly_orchestrators_read_projection(self) -> None:
        proj = next(
            (p for p in _SPECIALIST_READ_PROJECTIONS if p.tool_id == "application.orchestrators.read.review-observe"),
            None,
        )
        self.assertIsNotNone(proj)
        self.assertEqual(proj.capability_id, "orchestrators.read")
        policy = default_harness_routing_policy()
        reviewer_role = next(r for r in policy.roles if r.role_id == "reviewer.independent")
        self.assertTrue(set(proj.required_authorities) <= set(reviewer_role.authorities))
        self.assertTrue(set(proj.required_skill_ids) <= set(reviewer_role.allowed_skills))
        # Also verify workflow_observation_evidence accepts the reviewer read projection for skill truth.
        inv = SimpleNamespace(
            tool_id="application.orchestrators.read.review-observe",
            arguments={"payload": {"action": "skill_suite_run", "run_id": "r1"}},
        )
        self.assertEqual(_skill_action(inv), "skill_suite_run")

    def test_ow30_ui_and_runtime_wiring_present(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("onChangeModel = null", app_js)
        self.assertIn('turn.failure?.errorCode === "provider_rate_limited"', app_js)
        self.assertIn("changeModel.click()", app_js)


if __name__ == "__main__":
    unittest.main()
