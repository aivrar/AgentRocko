"""Completion guidance reaches the primary without granting effect authority."""
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import (
    compose_routed_model_prompt,
    default_harness_routing_policy,
)
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.model_provider import ModelMessage, ModelRoute


@pytest.mark.parametrize("user_prompt", [
    "Implement only calculate(left, operator, right). Do not add a user interface.",
    "Make a calculator I can run from the command line.",
    "Make a calculator.",
])
def test_deliverable_expectations_reach_primary_without_rewriting_the_request(user_prompt):
    policy = default_harness_routing_policy()
    binding = policy.bind("chat", ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
                          core_system_prompt="Immutable core")
    user = ModelMessage("user", user_prompt)
    prompt = compose_routed_model_prompt(binding, (user,))
    instructions = prompt.messages[0].content

    assert prompt.messages[-1] == user
    assert "use the requested deliverable form" in instructions
    assert "materially change an ambiguous request" in instructions
    assert "do not add a UI to a function-only request" in instructions
    assert "For low-risk details, state a reasonable assumption and proceed" in instructions
    assert "actual entry point, a short usage example" in instructions
    assert "test and review status" in instructions
    assert "do not claim it changed the source workspace or invent a download link" in instructions
    assert "completion alone is not learning, qualification or activation" in instructions
    assert "repository.candidate.execute" not in binding.role.authorities
    assert "review.record" not in binding.role.authorities


def test_completion_guidance_is_not_injected_into_a_worker_or_reviewer_contract():
    policy = default_harness_routing_policy()
    primary = policy.role_map["orchestrator.primary"]
    assert tuple(map(int, primary.version.split('.'))) >= (1, 9, 0)  # Source191: at least the version with this guidance.
    # Source191: re-captured 2026-11-04 at role 1.19.0 (probe191b.py); the media/omni/tts reads came after 1.9.0.
    # Still exact, so any authority added to the primary role shows here.
    assert primary.authorities == (
        "application.service.invoke", "application.service.read", "conversation.read",
        "conversation.respond", "media.read", "omni.observe", "operation.plan", "publication.execute",
        "repository.read", "tool.invoke", "tts.observe", "worker.delegate",
    )
    for role in policy.roles:
        if role.role_id == primary.role_id:
            continue
        assert "do not add a UI to a function-only request" not in role.instructions
        assert "actual entry point, a short usage example" not in role.instructions


@pytest.mark.parametrize("policy_version,discovery_version", [
    ("2.68.0", 50), ("2.67.0", 49), ("2.66.0", 48), ("2.65.0", 47),
])
def test_new_guidance_selects_new_tools_without_enrolling_older_saved_bindings(
    policy_version, discovery_version,
):
    binding = default_harness_routing_policy().bind(
        "chat", ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
        core_system_prompt="Immutable core")
    binding = replace(binding, policy_version=policy_version)
    assert tool_discovery_version_for_binding(binding) == discovery_version
    assert tool_discovery_version_for_binding(replace(binding, policy_id="custom.policy")) == 1
