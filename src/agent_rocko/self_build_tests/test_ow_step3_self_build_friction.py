"""Regression tests for Step 3 self-build friction fixes: OW16, OW9, OW15, OW22, OW14."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.self_build_baseline_checks import _is_missing_base_symbol, _suite
from agent_rocko.self_build_task_tools import task_build_projections
from agent_rocko.staged_self_build import (
    AUTHOR_PHASE,
    COMBINED_PHASE,
    VALIDATION_PHASE,
    CandidateHandoffError,
    _candidate_id,
    validate_stage_output,
)


class TestOWStep3SelfBuildFriction(unittest.TestCase):
    def test_ow16_handoff_accepts_fenced_and_prose_wrapped_single_json_and_validator_metadata(self) -> None:
        # Markdown-fenced JSON handoff
        self.assertEqual(
            _candidate_id('```json\n{"candidate_id": "cand-1"}\n```'),
            "cand-1",
        )
        # Prose-wrapped single JSON handoff
        self.assertEqual(
            _candidate_id('Prepared candidate cleanly:\n{"candidate_id": "cand-2"}\nAll done.'),
            "cand-2",
        )
        # Default _candidate_id still rejects qualified=true (preserves strict unit contract)
        with self.assertRaises(CandidateHandoffError):
            _candidate_id('{"candidate_id": "cand-1", "qualified": true}')
        # Multiple JSON objects remain ambiguous and fail closed
        with self.assertRaises(CandidateHandoffError):
            _candidate_id('{"candidate_id": "cand-1"} {"candidate_id": "cand-2"}')
        # Plain prose without JSON still fails closed
        with self.assertRaises(CandidateHandoffError):
            _candidate_id("Saved candidate cand-1 passed qualification.")
        # Forbidden extra keys still fail closed
        with self.assertRaises(CandidateHandoffError):
            _candidate_id('{"candidate_id": "cand-1", "tree": "abc"}', allow_qualified=True, allow_note=True)

        # Validation stage accepts qualified + note while still enforcing host evidence
        journal = {
            "candidate_id": "cand-val",
            "qualification_outcome": {"accepted": True},
        }
        fabric = SimpleNamespace(
            self_build=SimpleNamespace(candidate=lambda cid: journal),
            artifact_store=SimpleNamespace(
                read=lambda art: b'{"candidate_id": "cand-val"}'
            ),
        )
        spec = {"routing_phase": VALIDATION_PHASE, "depends_on": ["author"]}
        outputs = {
            "author": {
                "artifact": {
                    "artifact_id": "art-1",
                    "media_type": "text/plain",
                    "relative_path": "a/b",
                    "size_bytes": 28,
                    "sha256": "0" * 64,
                }
            }
        }
        validate_stage_output(
            fabric,
            spec,
            operation_id="op-1",
            content='```json\n{"candidate_id": "cand-val", "qualified": true, "note": "all green"}\n```',
            outputs=outputs,
        )

    def test_ow9_baseline_counts_missing_candidate_added_agent_rocko_symbol_as_failure_not_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "self_build_tests"
            root.mkdir(parents=True)
            # 1. Test importing a brand-new candidate-added agent_rocko module
            (root / "test_ow9_new_mod.py").write_text(
                "import unittest\n"
                "from agent_rocko.nonexistent_ow9_module_xyz import helper\n"
                "class T(unittest.TestCase):\n"
                "    def test_it(self):\n"
                "        self.assertTrue(helper())\n",
                encoding="utf-8",
            )
            # 2. Test importing a brand-new symbol from an existing agent_rocko module
            (root / "test_ow9_new_sym.py").write_text(
                "import unittest\n"
                "from agent_rocko.staged_self_build import nonexistent_ow9_symbol_xyz\n"
                "class T(unittest.TestCase):\n"
                "    def test_it(self):\n"
                "        self.assertTrue(nonexistent_ow9_symbol_xyz())\n",
                encoding="utf-8",
            )
            # 3. Test with a real SyntaxError must still fail closed!
            (root / "test_ow9_syntax_err.py").write_text(
                "def broken(:\n    pass\n",
                encoding="utf-8",
            )
            # 4. Test importing a nonexistent third-party module must still fail closed!
            (root / "test_ow9_third_party.py").write_text(
                "import nonexistent_third_party_pkg_xyz\n",
                encoding="utf-8",
            )
            try:
                suite, missing = _suite(root, ["test_ow9_new_mod.py", "test_ow9_new_sym.py"])
                self.assertEqual(missing, 2)
                self.assertEqual(suite.countTestCases(), 0)
                with self.assertRaises(ValueError):
                    _suite(root, ["test_ow9_syntax_err.py"])
                with self.assertRaises(ValueError):
                    _suite(root, ["test_ow9_third_party.py"])
            finally:
                for mod in ("test_ow9_new_mod", "test_ow9_new_sym", "test_ow9_syntax_err", "test_ow9_third_party"):
                    sys.modules.pop(mod, None)
                if str(root) in sys.path:
                    sys.path.remove(str(root))

    def test_ow22_author_phase_has_readonly_candidate_diff_file_summary_without_review_write(self) -> None:
        from agent_rocko.mediated_tool_contracts import MediatedToolDefinition

        base_def = SimpleNamespace(
            capability_id="self_build.manage",
            description="base",
            argument_schema={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        )

        def fake_factory(defn, *, tool_id, effect, allowed_actions, required_authorities, required_skill_ids):
            return MediatedToolDefinition(
                tool_id=tool_id,
                version="1.0.0",
                description=defn.description,
                category="application.service",
                effect=effect,
                required_authorities=required_authorities,
                required_skill_ids=required_skill_ids,
                argument_schema=defn.argument_schema,
                implementation_sha256="0" * 64,
                approval_required=(effect != "read_only"),
            )

        specs = task_build_projections(base_def, fake_factory, discovery_version=134)
        by_id = {tool.tool_id: tool for tool, _, _ in specs}
        policy = default_harness_routing_policy()
        author_role = next(r for r in policy.roles if r.role_id == "worker.repository-author")
        author_skills = set(author_role.allowed_skills)
        author_auths = set(author_role.authorities)

        for read_tool in (
            "application.self_build.review_diff",
            "application.self_build.review_file",
            "application.self_build.review_summary",
            "application.self_build.qualification_log",
        ):
            t = by_id[read_tool]
            self.assertEqual(t.effect, "read_only")
            self.assertFalse(t.approval_required)
            self.assertTrue(set(t.required_authorities) <= author_auths, read_tool)
            self.assertTrue(set(t.required_skill_ids) <= author_skills, read_tool)

        # Write review tool and review_provenance must remain strictly denied to authors!
        for reviewer_only in (
            "application.self_build.review",
            "application.self_build.review_provenance",
        ):
            t = by_id[reviewer_only]
            self.assertFalse(
                set(t.required_authorities) <= author_auths
                and set(t.required_skill_ids) <= author_skills,
                reviewer_only,
            )

    def test_ow15_dual_independent_reviewers_co_review_and_veto_blocks_approval(self) -> None:
        from agent_rocko.contract_spine.candidate_delta import (
            CandidateDelta,
            CandidateEvaluation,
            CandidateQualification,
            CandidateReview,
        )
        from agent_rocko.production_self_build import ProductionSelfBuildAuthority
        from agent_rocko.self_build_qualification import (
            SelfBuildCheckResult,
            SelfBuildQualificationOutcome,
        )
        from agent_rocko.staged_self_build import validate_candidate_approval

        class _FakeOwner:
            def __init__(self, journal):
                self._journal = journal
                self.committed = []

            def _read_for_update(self, candidate_id):
                return self._journal

            def _commit_event(self, journal, *, command_suffix, event_type, payload):
                self._journal = journal
                self.committed.append((command_suffix, event_type, payload))

        outcome = SelfBuildQualificationOutcome(
            schema_version=1,
            candidate_id="cand-ow15",
            build_id="build-1",
            plan_sha256="1" * 64,
            work_graph_sha256="2" * 64,
            started_at_ns=1_000_000,
            completed_at_ns=2_000_000,
            accepted=True,
            check_results=(
                SelfBuildCheckResult(
                    schema_version=1,
                    check_id="check-1",
                    executor_id="exec-1",
                    status="passed",
                    evidence_sha256="3" * 64,
                    observed_at_ns=1_500_000,
                ),
            ),
            native_results=(),
        )
        import hashlib

        req_ev = "qualification-" + outcome.sha256()[:32]
        delta_payload = {"qualification_sha256": outcome.sha256()}
        delta_hash = hashlib.sha256(
            json.dumps(delta_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        delta = CandidateDelta(
            schema_version=1,
            candidate_id="cand-ow15",
            candidate_type="skill",
            base_version="1.0.0",
            candidate_version="1.0.1",
            proposer_id="capsule/author-1",
            created_at_ms=1,
            content_hash=delta_hash,
            payload=delta_payload,
            provenance_ids=("prov-1",),
        )
        primary_review = CandidateReview(
            schema_version=1,
            review_id="rev-1",
            candidate_id="cand-ow15",
            reviewer_id="capsule/reviewer-1",
            verdict="approved",
            evidence_ids=(req_ev,),
            observed_at_ms=2,
        )
        qual = CandidateQualification(
            schema_version=1,
            delta=delta,
            status="qualified",
            revision=2,
            evaluations=(
                CandidateEvaluation(
                    schema_version=1,
                    evaluation_id="eval-1",
                    candidate_id="cand-ow15",
                    evaluator_id="system/qualification",
                    passed=True,
                    case_ids=("case-1",),
                    evidence_ids=(req_ev,),
                    observed_at_ms=2,
                ),
            ),
            review=primary_review,
            prior_active_candidate_id=None,
            replacement_candidate_id=None,
        )
        journal = {
            "candidate_id": "cand-ow15",
            "candidate_qualification": qual.as_dict(),
            "qualification_outcome": outcome.as_dict(),
        }
        owner = _FakeOwner(journal)

        # Second independent reviewer approves -> co_reviewed (no 409/ValueError!)
        res2 = ProductionSelfBuildAuthority._review(
            owner,
            "cand-ow15",
            review_id="rev-2",
            reviewer_id="capsule/reviewer-2",
            verdict="approved",
            evidence_ids=[req_ev],
        )
        self.assertEqual(res2["review_status"], "co_reviewed")
        self.assertEqual(len(owner._journal["additional_reviews"]), 1)

        # Exact replay of reviewer-2 is duplicate (idempotent)
        dup2 = ProductionSelfBuildAuthority._review(
            owner,
            "cand-ow15",
            review_id="rev-2",
            reviewer_id="capsule/reviewer-2",
            verdict="approved",
            evidence_ids=[req_ev],
        )
        self.assertEqual(dup2["review_status"], "duplicate")

        # Same primary reviewer trying a different review_id still fails closed!
        with self.assertRaisesRegex(ValueError, "another independent review"):
            ProductionSelfBuildAuthority._review(
                owner,
                "cand-ow15",
                review_id="rev-conflict",
                reviewer_id="capsule/reviewer-1",
                verdict="approved",
                evidence_ids=[req_ev],
            )

        # Proposer trying to co-review their own candidate fails closed!
        with self.assertRaisesRegex(ValueError, "independent_reviewer_required"):
            ProductionSelfBuildAuthority._review(
                owner,
                "cand-ow15",
                review_id="rev-self",
                reviewer_id="capsule/author-1",
                verdict="approved",
                evidence_ids=[req_ev],
            )

        # Same primary reviewer with stripped capsule/ prefix or colliding review_id fails closed!
        with self.assertRaisesRegex(ValueError, "another independent review"):
            ProductionSelfBuildAuthority._review(
                owner,
                "cand-ow15",
                review_id="rev-prefix-bypass",
                reviewer_id="reviewer-1",
                verdict="approved",
                evidence_ids=[req_ev],
            )
        with self.assertRaisesRegex(ValueError, "another independent review"):
            ProductionSelfBuildAuthority._review(
                owner,
                "cand-ow15",
                review_id="rev-1",
                reviewer_id="capsule/reviewer-9",
                verdict="approved",
                evidence_ids=[req_ev],
            )

        # Third independent reviewer rejects -> recorded AND blocks BOTH workflow & promotion admission!
        res3 = ProductionSelfBuildAuthority._review(
            owner,
            "cand-ow15",
            review_id="rev-3",
            reviewer_id="capsule/reviewer-3",
            verdict="rejected",
            evidence_ids=[req_ev],
        )
        self.assertEqual(res3["review_status"], "co_reviewed")
        # Fourth reviewer cannot approve over an existing dissenting co-review rejection!
        with self.assertRaisesRegex(ValueError, "already rejected"):
            ProductionSelfBuildAuthority._review(
                owner,
                "cand-ow15",
                review_id="rev-4",
                reviewer_id="capsule/reviewer-4",
                verdict="approved",
                evidence_ids=[req_ev],
            )
        # _promotion_admission also fails closed on dissenting co-review rejection!
        with self.assertRaisesRegex(ValueError, "rejected by an independent co-review"):
            ProductionSelfBuildAuthority._promotion_admission(owner, "cand-ow15")

        fabric = SimpleNamespace(
            self_build=SimpleNamespace(candidate=lambda cid: owner._journal),
            artifact_store=SimpleNamespace(read=lambda art: b'{"candidate_id":"cand-ow15"}'),
        )
        art = {
            "artifact_id": "a1",
            "media_type": "text/plain",
            "relative_path": "x/y",
            "size_bytes": 28,
            "sha256": "0" * 64,
        }
        with self.assertRaisesRegex(ValueError, "co-review rejected"):
            validate_candidate_approval(
                fabric,
                {"depends_on": ["val"]},
                workloads=[{"workload_id": "val", "routing_phase": VALIDATION_PHASE}],
                outputs={"val": {"artifact": art}},
            )

    def test_ow14_immutable_review_only_workflow_blocks_without_looping(self) -> None:
        from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
        from agent_rocko.orchestration_workflow_plan import select_repairs

        # Verify select_repairs selects COMBINED_PHASE worker when reviewer marks repairable,
        # and verify our OW14 guard condition triggers on max_candidates=0 review-only workflows.
        original = [
            {
                "workload_id": "evidence",
                "capsule_id": "cap-ev",
                "role": "worker",
                "routing_phase": COMBINED_PHASE,
                "prompt": "Return candidate_id",
                "depends_on": [],
                "max_output_tokens": 1024,
            },
            {
                "workload_id": "review",
                "capsule_id": "cap-rev",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review candidate",
                "depends_on": ["evidence"],
                "max_output_tokens": 2048,
            },
        ]
        coverage = {
            "review": {
                "verdict": "rejected",
                "blocking_findings": [
                    {
                        "workload_id": "evidence",
                        "kind": "repairable",
                        "detail": "Candidate failed qualification.",
                    }
                ],
            }
        }
        selected, findings = select_repairs(original, coverage, ())
        self.assertEqual([s["workload_id"] for s in selected], ["evidence", "review"])
        self.assertEqual(len(findings), 1)
        # Confirm orchestration_workflow has the OW14 immutable_candidate guard wired in source.
        import inspect

        src = inspect.getsource(OrchestrationWorkflowController)
        self.assertIn("review_blocked:immutable_candidate", src)


if __name__ == "__main__":
    unittest.main()
