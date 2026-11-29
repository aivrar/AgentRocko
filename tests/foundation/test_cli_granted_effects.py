"""Focused unit tests for cli_job_fabric.granted_effects on CLI self-build reviewers and validators."""
from types import SimpleNamespace

import pytest

from agent_rocko.cli_job_fabric import granted_effects
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.harness_settings import HarnessSettingsStore, defaults
from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
from agent_rocko.model_provider import ModelRoute


def _fabric(tmp_path, *, level, options=None, refuse=False):
    HarnessSettingsStore(tmp_path).save(
        {**defaults(), "orchestrator_level_default": level},
        expected_revision=0,
        command_id=f"level-{level}",
        actor_id="user",
    )
    capsules = [
        SimpleNamespace(capsule_id="rocko", capsule_kind="master_orchestrator", parent_capsule_id=None),
        SimpleNamespace(capsule_id="validator", capsule_kind="worker", parent_capsule_id="rocko"),
        SimpleNamespace(capsule_id="reviewer", capsule_kind="reviewer", parent_capsule_id="rocko"),
    ]

    def _task(_identity):
        if refuse:
            raise MediatedToolGrantRefused("no task")
        if options is None:
            return None
        return ("rocko", "req-1", SimpleNamespace(payload={"options": options}), "rocko")

    return SimpleNamespace(
        state_root=tmp_path,
        agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=capsules)),
        task_build_authority=SimpleNamespace(_task=_task),
        task_execution_authority=None,
    )


def _context(workload_id="w-1"):
    return SimpleNamespace(
        operation_id="op-1",
        workload=SimpleNamespace(request=SimpleNamespace(workload_id=workload_id)),
        receipt=SimpleNamespace(lease_id="lease-1", fencing_token=1),
    )


def _capsule(capsule_id):
    return SimpleNamespace(capsule_id=capsule_id)


def _binding(phase, *, review_contract=None):
    route = ModelRoute("openai.codex-cli", "https://chatgpt.com/codex-cli", "gpt-5.4", "remote_allowed")
    return default_harness_routing_policy().bind(
        phase,
        route,
        core_system_prompt="Follow exact phase rules.",
        review_contract=review_contract,
    )


@pytest.mark.parametrize("options", [
    {"max_candidates": 1},
    {"max_candidates": 0, "review_candidate_ids": ["cand-1"]},
])
def test_cli_reviewer_gets_only_review_under_full_auto(tmp_path, options):
    fabric = _fabric(tmp_path, level="full_auto", options=options)
    binding = _binding("operation.repository-analysis.reviewer", review_contract="orchestration.v2")
    assert granted_effects(fabric, _capsule("reviewer"), _context(), binding, None, None) == frozenset({
        "application.self_build.review",
    })


@pytest.mark.parametrize("level", ["ask", "read_only"])
def test_cli_reviewer_gets_no_effects_under_ask_or_read_only(tmp_path, level):
    fabric = _fabric(tmp_path, level=level, options={"max_candidates": 1, "review_candidate_ids": ["cand-1"]})
    binding = _binding("operation.repository-analysis.reviewer", review_contract="orchestration.v2")
    assert granted_effects(fabric, _capsule("reviewer"), _context(), binding, None, None) == frozenset()


def test_cli_validation_worker_gets_qualify_and_baseline_only_when_max_candidates_positive(tmp_path):
    fabric = _fabric(tmp_path, level="full_auto", options={"max_candidates": 1})
    binding = _binding("operation.repository-validation.worker")
    assert granted_effects(fabric, _capsule("validator"), _context(), binding, None, None) == frozenset({
        "application.self_build.qualify",
        "application.self_build.baseline",
    })
