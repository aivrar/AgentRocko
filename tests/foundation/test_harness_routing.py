from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoleProfile,
    HarnessRoutingError,
    HarnessRoutingPolicy,
    HarnessSkill,
    compose_routed_model_prompt,
    default_harness_routing_policy,
    inference_team_harness_binding,
)
from agent_rocko.mediated_application_services import (
    _SPECIALIST_READ_PROJECTIONS,
    MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES,
)
from agent_rocko.model_provider import ModelMessage, ModelRoute


ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_PHASE_IDS = {
    "operation.pre-mortem.worker",
    "operation.debate.worker",
    "operation.synthesis.worker",
    "operation.ui-author.worker",
    "operation.test-author.worker",
    "operation.docs-drift.worker",
    "chat",
    "operation.application-service.worker",
    "operation.workspace-edit.worker",
    "operation.api-contract.reviewer",
    "operation.browser-control.worker",
    "operation.connector-observation.worker",
    "operation.connector.github.worker",
    "operation.context-history.worker",
    "operation.creative-effect.worker",
    "operation.completion.reviewer",
    "operation.creative.comfy-qualification.worker",
    "operation.creative.comfy.worker",
    "operation.creative.gpu-model.worker",
    "operation.creative.omni-audio.worker",
    "operation.creative.omni-capability-audit.reviewer",
    "operation.creative.omni-model.worker",
    "operation.creative.tts.worker",
    "operation.creator-orchestration.worker",
    "operation.omni-comfy-observation.worker",
    "operation.orchestration.worker",
    "operation.public-research.worker",
    "operation.reasoning.worker",
    "operation.repository-analysis.reviewer",
    "operation.repository-analysis.worker",
    "operation.repository-author.worker",
    "operation.repository-validation.worker",
    "operation.repository-self-build.worker",
    "operation.repository-specialist.worker",
    "operation.repository-tool.worker",
    "operation.repository-tool.reviewer",
    "operation.repository-locate.worker",
    "operation.persistence.reviewer",
    "operation.ui-ux.reviewer",
    "operation.specialist-review.reviewer",
    "operation.tts-observation.worker",
    "operation.vme-media-observation.worker",
    "operation.vme.critic.reviewer",
    "operation.vme.effects.worker",
    "operation.vme.local-endpoint.worker",
    "operation.vme.music-video.worker",
    "operation.vme.omni-media.worker",
    "operation.vme.tts-narration.worker",
    "operation.vme.video-direction.worker",
}
REMOVED_EFFECT_PHASE_IDS = {
    "operation.computer-control.worker",
    "operation.creator.worker",
    "operation.publication.worker",
    "operation.web-research.worker",
}
DISABLED_EFFECT_SKILL_IDS = {
    "computer.control",
    "creator.execute",
}


def _route(port: int = 18001) -> ModelRoute:
    return ModelRoute("worker.test", f"http://127.0.0.1:{port}/v1", "model")


def _policy(*, skill: HarnessSkill, selected: tuple[str, ...]) -> HarnessRoutingPolicy:
    return HarnessRoutingPolicy(
        "test.policy",
        "1.0.0",
        (
            HarnessRoleProfile(
                "worker.test",
                "1.0.0",
                "Remain inside the test role.",
                ("repository.read",),
                (skill.skill_id,),
            ),
        ),
        (skill,),
        (HarnessPhaseRoute("test.phase", "worker.test", selected),),
    )


def test_default_policy_progressively_discloses_only_selected_skill_instructions():
    policy = default_harness_routing_policy()
    chat = policy.bind("chat", _route(), core_system_prompt="Immutable core")
    prompt = compose_routed_model_prompt(
        chat,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "hello")),
    )

    assert len(prompt.messages) == 2
    assert prompt.messages[0].role == "system"
    assert prompt.messages[0].content.startswith("Immutable core\n\n")
    assert "role_id: orchestrator.primary" in prompt.messages[0].content
    directory = prompt.messages[0].content
    assert "orchestration.delegate" in directory
    delegate = policy.skill_map["orchestration.delegate"]
    assert delegate.instructions not in directory
    assert delegate.instructions not in "\n".join(
        message.content for message in prompt.messages
    )
    assert prompt.messages[-1] == ModelMessage("user", "hello")
    assert tuple(item.skill_id for item in chat.selected_skills) == (
        "application.services",
        "engineering.upstream-bugfix-pr",
        "omni-comfy.observe",
        "publication.execute",
        "repository.tool-inspect",
        "tts.observe",
        "vme-media.observe",
    )
    assert policy.skill_map["application.services"].instructions in "\n".join(
        message.content for message in prompt.messages
    )


def test_routed_prompt_uses_one_leading_system_envelope_for_local_chat_templates():
    binding = default_harness_routing_policy().bind(
        "operation.repository-analysis.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    prompt = compose_routed_model_prompt(
        binding,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "inspect")),
    )

    assert [message.role for message in prompt.messages] == ["system", "user"]
    assert "Agent Rocko execution role binding" in prompt.messages[0].content
    assert "Qualified skill directory metadata" in prompt.messages[0].content
    assert "Selected qualified skill instructions" in prompt.messages[0].content


def test_worker_and_reviewer_bind_distinct_roles_skills_and_authorities():
    policy = default_harness_routing_policy()
    worker = policy.bind(
        "operation.repository-analysis.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    reviewer = policy.bind(
        "operation.repository-analysis.reviewer",
        _route(18002),
        core_system_prompt="Immutable core",
    )
    worker_prompt = compose_routed_model_prompt(
        worker,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "inspect")),
    )
    reviewer_prompt = compose_routed_model_prompt(
        reviewer,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "review")),
    )

    assert worker.role.role_id == "worker.repository-analysis"
    assert [item.skill_id for item in worker.selected_skills] == [
        "repository.inspect"
    ]
    assert reviewer.role.role_id == "reviewer.independent"
    assert [item.skill_id for item in reviewer.selected_skills] == ["evidence.review"]
    assert "repository.inspect" not in "\n".join(
        message.content for message in reviewer_prompt.messages
    )
    assert "evidence.review" not in "\n".join(
        message.content for message in worker_prompt.messages
    )
    assert set(worker.role.authorities) & set(reviewer.role.authorities) == {"repository.read"}
    assert not {"artifact.propose", "evidence.propose", "repository.candidate.write",
                "repository.candidate.execute"} & set(reviewer.role.authorities)


def test_route_receipt_binds_policy_role_skills_provider_and_exact_prompt():
    binding = default_harness_routing_policy().bind(
        "operation.repository-analysis.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    prompt = compose_routed_model_prompt(
        binding,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "inspect")),
    )
    receipt = prompt.receipt()

    assert receipt["schema_version"] == "1.0.0"
    assert receipt["policy_sha256"] == binding.policy_sha256
    assert receipt["core_system_sha256"] == binding.core_system_sha256
    assert receipt["role"]["role_id"] == "worker.repository-analysis"
    assert receipt["selected_skills"][0]["skill_id"] == "repository.inspect"
    assert receipt["route"] == {
        "provider_id": "worker.test",
        "endpoint_origin": "http://127.0.0.1:18001",
        "requested_model": "model",
        "privacy": "local_only",
    }
    assert receipt["message_count"] == len(prompt.messages)
    assert receipt["message_bytes"] > 0
    assert len(receipt["message_sha256"]) == 64


def test_policy_fingerprint_is_stable_and_contains_exact_instruction_hashes():
    first = default_harness_routing_policy()
    second = default_harness_routing_policy()

    assert first.as_dict() == second.as_dict()
    assert first.policy_sha256 == second.policy_sha256
    encoded = json.dumps(first.as_dict(), sort_keys=True)
    assert first.role_map["orchestrator.primary"].instruction_sha256 in encoded
    assert first.skill_map["repository.inspect"].instruction_sha256 in encoded


def test_default_policy_advertises_executable_recursive_phases():
    policy = default_harness_routing_policy()

    assert policy.version == "2.170.0"  # Scoped creative-effect delegation and discovery 145.
    assert set(policy.phase_map) == PRODUCTION_PHASE_IDS
    assert {
        skill.skill_id for skill in policy.skills if not skill.enabled
    } == DISABLED_EFFECT_SKILL_IDS
    assert policy.skill_map["repository.tool-inspect"].enabled is True
    assert policy.skill_map["publication.execute"].enabled is True
    assert "operation.publication.worker" not in policy.phase_map

    browser = policy.bind(
        "operation.browser-control.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    browser_text = "\n".join(
        (
            browser.role.instructions,
            *(skill.instructions for skill in browser.selected_skills),
        )
    )
    assert "status" in browser_text
    assert "session.list" in browser_text
    assert "Never navigate" in browser_text
    assert "master/API approval" in browser_text

    for phase_id in sorted(REMOVED_EFFECT_PHASE_IDS):
        with pytest.raises(HarnessRoutingError, match="no qualified route"):
            policy.bind(phase_id, _route(), core_system_prompt="Immutable core")


def test_creative_native_routes_disclose_only_the_selected_reviewed_runbook():
    policy = default_harness_routing_policy()
    binding = policy.bind(
        "operation.vme.music-video.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    selected = tuple(item.skill_id for item in binding.selected_skills)

    assert binding.role.role_id == "worker.vme-media-observer"
    assert selected == ("vme-media.observe", "vme.music-video-plan")
    assert "vme.video-direction" in {
        item.skill_id for item in binding.available_skills
    }
    prompt = compose_routed_model_prompt(
        binding,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "plan")),
    )
    prompt_text = "\n".join(message.content for message in prompt.messages)
    assert policy.skill_map["vme.music-video-plan"].instructions in prompt_text
    assert policy.skill_map["vme.video-direction"].instructions not in prompt_text


@pytest.mark.parametrize("phase, skill, base_phase", [
    ("operation.ui-author.worker", "repository.ui-author", "operation.repository-author.worker"),
    ("operation.test-author.worker", "repository.test-author", "operation.repository-author.worker"),
    ("operation.docs-drift.worker", "repository.docs-drift", "operation.repository-tool.worker"),
    ("operation.pre-mortem.worker", "reasoning.pre-mortem", "operation.reasoning.worker"),
    ("operation.debate.worker", "reasoning.debate", "operation.reasoning.worker"),
    ("operation.synthesis.worker", "reasoning.synthesis", "operation.reasoning.worker"),
])
def test_focused_procedures_preserve_authority_and_disclose_only_selected_instructions(
    phase, skill, base_phase,
):
    policy = default_harness_routing_policy()
    binding = policy.bind(phase, _route(), core_system_prompt="Immutable core")
    base = policy.bind(base_phase, _route(), core_system_prompt="Immutable core")
    assert binding.role == base.role
    assert binding.role.authorities == base.role.authorities
    prompt = compose_routed_model_prompt(binding, (ModelMessage("user", "Assigned task"),))
    rendered = "\n".join(m.content for m in prompt.messages)
    assert policy.skill_map[skill].instructions in rendered
    for other in binding.available_skills:
        if other not in binding.selected_skills:
            assert other.instructions not in rendered
    assert "review.record" not in binding.role.authorities
    if skill.startswith("reasoning."):
        assert "tool.invoke" not in binding.role.authorities
    if "author" in phase:
        assert "repository.candidate.execute" not in binding.role.authorities


def test_creative_native_routes_never_gain_recursive_effect_authority():
    policy = default_harness_routing_policy()
    for phase in (
        "operation.creative.comfy.worker",
        "operation.creative.gpu-model.worker",
        "operation.creative.omni-audio.worker",
        "operation.creative.omni-model.worker",
        "operation.creative.tts.worker",
        "operation.vme.effects.worker",
        "operation.vme.omni-media.worker",
        "operation.vme.tts-narration.worker",
        "operation.vme.video-direction.worker",
    ):
        binding = policy.bind(phase, _route(), core_system_prompt="Immutable core")
        assert "creator.execute" not in binding.role.authorities
        assert "application.service.invoke" not in binding.role.authorities


def test_recursive_phase_machine_truth_matches_the_production_policy():
    ledger = json.loads(
        (
            ROOT
            / "config"
            / "product"
            / "harness-library"
            / "recursive-phase-dispositions.json"
        ).read_text(encoding="utf-8")
    )
    policy = default_harness_routing_policy()

    assert ledger["routing_policy"] == {
        "policy_id": policy.policy_id,
        "version": policy.version,
        "production_phase_ids": sorted(policy.phase_map),
    }
    assert set(ledger["dormant_effect_skill_ids"]) == DISABLED_EFFECT_SKILL_IDS
    assert {
        item["phase_id"] for item in ledger["removed_recursive_phase_routes"]
    } == REMOVED_EFFECT_PHASE_IDS
    assert REMOVED_EFFECT_PHASE_IDS.isdisjoint(policy.phase_map)
    assert ledger["qualification_boundary"][
        "production_policy_includes_former_effect_phase_names"
    ] is False
    # The specialist projection is pinned to the policy's browser.control skill;
    # the master/UI browser read set may be wider.
    browser_projection = next(
        item for item in _SPECIALIST_READ_PROJECTIONS
        if item.tool_id == "application.browser.control.observe"
    )
    assert ledger["read_plane"]["browser_observation"]["allowed_actions"] == sorted(
        browser_projection.allowed_actions
    ) == ["devices", "journal", "session.list", "status"]
    assert browser_projection.allowed_actions <= (
        MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES["browser.control"]["read_only"]
    )
    assert ledger["invariants"]["recursive_external_effect_execution_enabled"] is True
    assert ledger["invariants"]["recursive_effects_require_exact_task_grant"] is True
    assert ledger["invariants"]["owned_recursive_coordination_enabled"] is True
    assert ledger["invariants"]["ordinary_master_approval_resume_changed"] is False


def test_inference_team_role_kinds_bind_to_real_specialist_profiles():
    policy = default_harness_routing_policy()
    cases = (
        ("orchestrator", ("harness.operations",), "operation.creator-orchestration.worker"),
        ("worker", ("harness.operations",), "operation.creator-orchestration.worker"),
        ("coder", ("harness.operations",), "operation.repository-specialist.worker"),
        ("researcher", ("harness.operations",), "operation.context-history.worker"),
        ("reviewer", ("harness.operations",), "operation.specialist-review.reviewer"),
        ("verification", ("harness.operations",), "operation.specialist-review.reviewer"),
        ("browser", ("browser.control",), "operation.browser-control.worker"),
        ("media", ("tts.synthesize",), "operation.tts-observation.worker"),
        (
            "media",
            ("omni.generate", "comfy.workflows"),
            "operation.omni-comfy-observation.worker",
        ),
        (
            "media",
            ("vme.projects", "vme.render"),
            "operation.vme-media-observation.worker",
        ),
    )

    for role_kind, capabilities, phase in cases:
        resolved = inference_team_harness_binding(role_kind, capabilities)
        route = policy.phase_map[phase]
        profile = policy.role_map[route.role_id]
        assert resolved == {
            "policy_id": policy.policy_id,
            "policy_version": policy.version,
            "policy_sha256": policy.policy_sha256,
            "routing_phase": phase,
            "workload_role": (
                "reviewer" if phase.endswith(".reviewer") else "worker"
            ),
            "role_profile_id": profile.role_id,
            "role_profile_version": profile.version,
            "skill_ids": list(route.skill_ids),
        }

    with pytest.raises(ValueError, match="exactly one specialist domain"):
        inference_team_harness_binding(
            "media", ("tts.synthesize", "vme.render")
        )


def test_unavailable_selected_skill_fails_when_policy_is_constructed():
    skill = HarnessSkill(
        "skill.disabled",
        "1.0.0",
        "Disabled test skill.",
        "Do a bounded test task.",
        ("worker.test",),
        ("repository.read",),
        enabled=False,
    )

    with pytest.raises(ValueError, match="unavailable skill"):
        _policy(skill=skill, selected=(skill.skill_id,))


def test_skill_cannot_expand_its_role_authority():
    skill = HarnessSkill(
        "skill.escalating",
        "1.0.0",
        "Escalating test skill.",
        "Try to write outside the role ceiling.",
        ("worker.test",),
        ("repository.write",),
    )

    with pytest.raises(ValueError, match="authority ceiling"):
        _policy(skill=skill, selected=(skill.skill_id,))


def test_incompatible_selected_skills_fail_closed():
    first = HarnessSkill(
        "skill.first",
        "1.0.0",
        "First test skill.",
        "Perform the first test action.",
        ("worker.test",),
        ("repository.read",),
        ("skill.second",),
    )
    second = HarnessSkill(
        "skill.second",
        "1.0.0",
        "Second test skill.",
        "Perform the second test action.",
        ("worker.test",),
        ("repository.read",),
    )

    with pytest.raises(ValueError, match="incompatible skills"):
        HarnessRoutingPolicy(
            "test.policy",
            "1.0.0",
            (
                HarnessRoleProfile(
                    "worker.test",
                    "1.0.0",
                    "Remain inside the test role.",
                    ("repository.read",),
                    ("skill.first", "skill.second"),
                ),
            ),
            (first, second),
            (
                HarnessPhaseRoute(
                    "test.phase",
                    "worker.test",
                    ("skill.first", "skill.second"),
                ),
            ),
        )


def test_unknown_phase_has_no_provider_fallback():
    policy = default_harness_routing_policy()

    with pytest.raises(HarnessRoutingError, match="no qualified route"):
        policy.bind("unknown.phase", _route(), core_system_prompt="Immutable core")



def test_chat_setup_guidance_offers_host_key_intake_without_manual_prerequisite():
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    from dataclasses import replace
    policy = default_harness_routing_policy()
    chat = policy.bind("chat", _route(), core_system_prompt="Immutable core")
    prompt = compose_routed_model_prompt(chat, (ModelMessage("user", "Help me connect AI"),))
    text = prompt.messages[0].content
    assert "PROVIDER_API_KEY=value" in text and "API keys file: /absolute/path.env" in text
    assert "host vaults keys before model dispatch" in text
    assert "optional manual alternative, not a prerequisite" in text
    assert "never chat" not in text and "never request, echo or put raw keys in tool arguments" in text
    assert tool_discovery_version_for_binding(chat) == 145  # Scoped creative-effect delegation and discovery 145.
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.164.0")) == 139
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.162.0")) == 137
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.159.0")) == 134
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.157.0")) == 132
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.156.0")) == 131
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.155.0")) == 130
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.150.0")) == 125
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.148.0")) == 123
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.147.0")) == 122
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.146.0")) == 121
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.145.0")) == 120
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.144.0")) == 119
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.143.0")) == 118
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.142.0")) == 117
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.141.0")) == 116
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.140.0")) == 115
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.139.0")) == 114
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.114.0")) == 89
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.109.0")) == 84
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.102.0")) == 78


def test_workspace_worker_receives_existing_verified_javascript_recipe_only_when_selected():
    policy = default_harness_routing_policy()
    worker = policy.bind("operation.workspace-edit.worker", _route(), core_system_prompt="core")
    prompt = compose_routed_model_prompt(worker, (ModelMessage("user", "Test the existing game"),))
    assert "from agent_rocko.javascript_runtime import javascript_test_command" in prompt.messages[0].content
    assert "no node on PATH" in prompt.messages[0].content
    chat = policy.bind("chat", _route(), core_system_prompt="core")
    other = compose_routed_model_prompt(chat, (ModelMessage("user", "Hello"),))
    assert "from agent_rocko.javascript_runtime import javascript_test_command" not in other.messages[0].content
