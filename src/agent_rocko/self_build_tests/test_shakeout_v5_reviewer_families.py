"""Shakeout v5 Bug 2: Antigravity cross-family review independence and own-mode preservation."""

from __future__ import annotations

import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko.cli_job_fabric import same_provider
from agent_rocko.model_provider import (
    ModelRoute,
    antigravity_cross_family_review_permitted,
    antigravity_model_family,
    model_identities_overlap,
    review_identities_conflict,
    review_refusal,
    shared_review_sign_in,
)
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController


def _agy(model: str) -> ModelRoute:
    return ModelRoute("google.antigravity-cli", "https://antigravity.google/cli", model, "remote_allowed")


def _cli(provider_id: str, endpoint: str, model: str) -> ModelRoute:
    return ModelRoute(provider_id, endpoint, model, "remote_allowed")


class ShakeoutV5ReviewerFamiliesTests(unittest.TestCase):
    def test_antigravity_known_family_matrix_permits_distinct_families(self):
        representatives = {
            "gemini-4-neon": "gemini-4-neon-high",
            "gemini-helium": "gemini-helium-high",
            "gemini-4-carbon": "gemini-4-carbon-medium",
            "gemini-4-hydrogen": "gemini-4-hydrogen-low",
            "claude": "claude-opus-5-5-high",
        }
        for family, model in representatives.items():
            self.assertEqual(antigravity_model_family(model), family)

        for (fam_a, mod_a), (fam_b, mod_b) in itertools.combinations(representatives.items(), 2):
            with self.subTest(pair=(fam_a, fam_b)):
                left = _agy(mod_a).review_identity
                right = _agy(mod_b).review_identity
                self.assertTrue(antigravity_cross_family_review_permitted(left, right))
                self.assertIsNone(shared_review_sign_in(left, right))
                self.assertFalse(review_identities_conflict(left, right))
                self.assertIsNone(review_refusal(left, right))
                self.assertFalse(model_identities_overlap(left, right))

    def test_effort_suffixes_and_same_family_models_conflict(self):
        same_family_pairs = [
            ("gemini-4-neon-low", "gemini-4-neon-high", "gemini-4-neon"),
            ("gemini-4-neon", "gemini-4-neon-xhigh", "gemini-4-neon"),
            ("gemini-helium-medium", "gemini-helium-high", "gemini-helium"),
            ("gemini-helium-low", "gemini-helium-xhigh", "gemini-helium"),
            ("gemini-4-carbon-low", "gemini-4-carbon-high", "gemini-4-carbon"),
            ("gemini-4-hydrogen-medium", "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen"),
            ("claude-opus-5-5-high", "claude-sonnet-4-6-low", "claude"),
            ("claude-high", "claude-low", "claude"),
            ("gemini-4-neon-high", "gemini-4-neon-high", "gemini-4-neon"),
        ]
        for left_model, right_model, expected_family in same_family_pairs:
            with self.subTest(pair=(left_model, right_model)):
                left = _agy(left_model).review_identity
                right = _agy(right_model).review_identity
                self.assertFalse(antigravity_cross_family_review_permitted(left, right))
                self.assertEqual(shared_review_sign_in(left, right), "Antigravity")
                self.assertTrue(review_identities_conflict(left, right))
                refusal = review_refusal(left, right)
                self.assertIsNotNone(refusal)
                self.assertIn(expected_family, refusal)
                self.assertIn("Antigravity model family", refusal)
                # Retry logic stays unchanged: distinct effort strings do not overlap; identical ones do.
                self.assertEqual(model_identities_overlap(left, right), left_model == right_model)

    def test_unknown_configured_default_and_orchestrator_conflict(self):
        unmapped = [
            "configured-default",
            "gemini-pro-orchestrator",
            "gemini-pro-orchestrator-neon",
            "gemini-pro-orchestrator-carbon",
            "gemini-3-flash",
            "gemini-4-neon-max",
            "gemini-4-neon-high-low",
            "unknown-custom-model",
        ]
        neon = _agy("gemini-4-neon-high").review_identity
        for model in unmapped:
            with self.subTest(model=model):
                self.assertIsNone(antigravity_model_family(model))
                other = _agy(model).review_identity
                self.assertFalse(antigravity_cross_family_review_permitted(neon, other))
                self.assertEqual(shared_review_sign_in(neon, other), "Antigravity")
                self.assertTrue(review_identities_conflict(neon, other))
                refusal = review_refusal(neon, other)
                self.assertIsNotNone(refusal)
                self.assertIn("known", refusal)
                self.assertIn("Antigravity model families", refusal)

        # Retry overlap with configured-default stays True (unchanged).
        self.assertTrue(model_identities_overlap(neon, _agy("configured-default").review_identity))
        self.assertFalse(model_identities_overlap(neon, _agy("gemini-pro-orchestrator-neon").review_identity))

    def test_other_cli_sign_ins_stay_unchanged(self):
        providers = [
            ("anthropic.claude-sdk", "https://api.anthropic.com", "Claude", "claude-opus-4-6", "claude-sonnet-4-6"),
            ("openai.codex-cli", "https://api.openai.com", "Codex", "gpt-5.4", "o3"),
            ("xai.grok-cli", "https://api.x.ai", "Grok", "grok-4", "grok-3"),
            # Antigravity model names on another CLI provider must NOT bypass that provider's sign-in rule.
            ("openai.codex-cli", "https://api.openai.com", "Codex", "gemini-4-neon-high", "gemini-helium-high"),
        ]
        for pid, endpoint, label, mod_a, mod_b in providers:
            with self.subTest(provider=pid, pair=(mod_a, mod_b)):
                left = _cli(pid, endpoint, mod_a).review_identity
                right = _cli(pid, endpoint, mod_b).review_identity
                self.assertFalse(antigravity_cross_family_review_permitted(left, right))
                self.assertEqual(shared_review_sign_in(left, right), label)
                self.assertTrue(review_identities_conflict(left, right))
                self.assertEqual(
                    review_refusal(left, right),
                    f"Both models use the same {label} sign-in; connect another provider for an independent review.",
                )
                self.assertFalse(model_identities_overlap(left, right))
                self.assertTrue(
                    model_identities_overlap(left, _cli(pid, endpoint, "configured-default").review_identity)
                )

    def test_plan_independence_and_accurate_reviewer_conflict_text(self):
        specs = [
            {"workload_id": "author-1", "capsule_id": "cap-author", "role": "worker", "depends_on": []},
            {"workload_id": "review-1", "capsule_id": "cap-review", "role": "reviewer", "depends_on": ["author-1"]},
        ]
        # Permitted cross-family Antigravity pair passes primary plan independence.
        compatible_routes = {
            ("cap-author", "worker"): _agy("gemini-4-neon-high"),
            ("cap-review", "reviewer"): _agy("gemini-helium-high"),
        }
        plan_ok = OrchestrationWorkflowController._primary_review_independence(specs, compatible_routes)
        self.assertEqual(plan_ok["status"], "compatible")
        self.assertEqual(plan_ok["conflict_count"], 0)

        # Same-family Antigravity pair conflicts and produces accurate conflict text.
        conflict_routes = {
            ("cap-author", "worker"): _agy("gemini-4-neon-high"),
            ("cap-review", "reviewer"): _agy("gemini-4-neon-low"),
        }
        plan_bad = OrchestrationWorkflowController._primary_review_independence(specs, conflict_routes)
        self.assertEqual(plan_bad["status"], "conflicts")
        self.assertEqual(plan_bad["conflict_count"], 1)

        wf = OrchestrationWorkflowController.__new__(OrchestrationWorkflowController)
        wf.fabric = SimpleNamespace(model_route_execution_resolver=None)
        pair = {"workload_id": "author-1", "reviewer_workload_id": "review-1"}

        # Without connected alternatives: accurate Antigravity family wording, not "uses the same model".
        text_no_others = wf._reviewer_conflict_text(pair, specs, conflict_routes, {})
        self.assertIn("reviewer_not_independent:", text_no_others)
        self.assertIn("gemini-4-neon", text_no_others)
        self.assertIn("Antigravity model family", text_no_others)
        self.assertNotIn("uses the same model", text_no_others)
        self.assertIn("No workflow was queued and no provider was called.", text_no_others)

        # With connected Helium route: suggests that connected route.
        with patch.object(
            OrchestrationWorkflowController,
            "_independent_reviewer_routes",
            return_value=[("model-route:cli/agy-helium", "gemini-helium-high")],
        ):
            text_with_others = wf._reviewer_conflict_text(pair, specs, conflict_routes, {})
        self.assertIn("model-route:cli/agy-helium (gemini-helium-high)", text_with_others)
        self.assertIn("gemini-4-neon", text_with_others)

        # Non-Antigravity shared sign-in keeps exact existing refusal text.
        claude_routes = {
            ("cap-author", "worker"): _cli("anthropic.claude-sdk", "https://api.anthropic.com", "claude-opus-4-6"),
            ("cap-review", "reviewer"): _cli("anthropic.claude-sdk", "https://api.anthropic.com", "claude-sonnet-4-6"),
        }
        claude_text = wf._reviewer_conflict_text(pair, specs, claude_routes, {})
        self.assertEqual(
            claude_text,
            "reviewer_not_independent: Both models use the same Claude sign-in; connect another provider for an independent review.",
        )

    def test_orchestrator_fabric_mode_selection_keeps_own_for_antigravity_cross_family(self):
        from agent_rocko.orchestrator_fabric import _reviewer_should_move_to_ar

        # Permitted Antigravity pair stays in own mode (critical for own_tools_only Antigravity).
        helium = _agy("gemini-helium-high").review_identity
        neon = _agy("gemini-4-neon-high").review_identity
        self.assertIsNone(review_refusal(helium, neon))
        self.assertTrue(same_provider(helium, neon))
        self.assertFalse(_reviewer_should_move_to_ar(helium, neon))

        # Other known Antigravity cross-family pair (claude vs carbon) also stays in own mode.
        claude_agy = _agy("claude-opus-5-5-high").review_identity
        carbon = _agy("gemini-4-carbon-medium").review_identity
        self.assertIsNone(review_refusal(claude_agy, carbon))
        self.assertFalse(_reviewer_should_move_to_ar(claude_agy, carbon))

        # Conflicting Antigravity pair is refused before mode selection.
        neon_low = _agy("gemini-4-neon-low").review_identity
        refused = review_refusal(neon_low, neon)
        self.assertIsNotNone(refused)
        self.assertIn("gemini-4-neon", refused)
        self.assertTrue(_reviewer_should_move_to_ar(neon_low, neon))

        # Other same-provider pairs (non-Antigravity) still switch to ar mode.
        openai_a = ModelRoute("openai", "http://127.0.0.1:8080/v1", "model-a", "local_only").review_identity
        openai_b = ModelRoute("openai", "http://127.0.0.1:8080/v1", "model-b", "local_only").review_identity
        self.assertIsNone(review_refusal(openai_b, openai_a))
        self.assertTrue(_reviewer_should_move_to_ar(openai_b, openai_a))

        # Different providers stay in own mode.
        self.assertFalse(_reviewer_should_move_to_ar(openai_b, neon))


if __name__ == "__main__":
    unittest.main()
