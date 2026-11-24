from __future__ import annotations

from dataclasses import replace
import hashlib
import sqlite3
from pathlib import Path

import pytest

from agent_rocko.agent_skill_packages import PublishedAgentSkill
from agent_rocko.harness_routing import (
    HarnessSkill,
    default_harness_routing_policy,
    inference_team_harness_binding,
)
from agent_rocko.model_provider import ModelRoute
from agent_rocko.published_skill_routing import (
    ActivePublishedSkillRoutingPolicy,
    PublishedSkillRouteAssignment,
    PublishedSkillRouteAuthority,
    PublishedSkillRouteIntegrityError,
    PublishedSkillRouteManifest,
    PublishedSkillRoutingError,
    compose_published_skill_routing_policy,
    load_published_skill_route_manifest,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class _Resolver:
    def __init__(self, skill: HarnessSkill, metadata: PublishedAgentSkill) -> None:
        self.skill = skill
        self.metadata = metadata
        self.active = True

    def resolve_published(self, skill_name: str):
        return self.skill if self.active and skill_name == self.skill.skill_id else None

    def resolve_published_metadata(self, skill_name: str):
        return (
            self.metadata
            if self.active and skill_name == self.metadata.skill_id
            else None
        )


def _fixture(approved_tools=()):
    skill = HarnessSkill(
        "verified-summary",
        "sha256-123456789abc",
        "Summarize exact supplied evidence.",
        "Use only supplied evidence and cite its receipt.",
        ("worker.repository-analysis",),
        ("repository.read",),
    )
    evidence = _hash("independent-route-review")
    metadata = PublishedAgentSkill(
        skill.skill_id,
        skill.version,
        skill.description,
        skill.instruction_sha256,
        "skill-package-1",
        _hash("package-manifest"),
        "learned-skill-1",
        "independent-reviewer",
        skill.allowed_roles,
        skill.required_authorities,
        tuple(approved_tools),
        (evidence,),
    )
    assignment = PublishedSkillRouteAssignment(
        "route.verified-summary",
        "operation.verified-summary.worker",
        "worker.repository-analysis",
        skill.skill_id,
        metadata.package_manifest_sha256,
        tuple(approved_tools),
        evidence,
    )
    manifest = PublishedSkillRouteManifest(
        1, "test.published-skill-routes", (assignment,)
    )
    return skill, metadata, assignment, manifest


def test_active_prompt_only_publication_adds_one_explicit_rollback_aware_phase():
    skill, metadata, _assignment, manifest = _fixture()
    resolver = _Resolver(skill, metadata)
    policy = compose_published_skill_routing_policy(
        default_harness_routing_policy(), manifest, resolver
    )
    assert isinstance(policy, ActivePublishedSkillRoutingPolicy)
    binding = policy.bind(
        "operation.verified-summary.worker",
        ModelRoute("worker", "http://127.0.0.1:18001/v1", "worker-model"),
        core_system_prompt="Agent Rocko core policy.",
    )
    assert [item.skill_id for item in binding.selected_skills] == [skill.skill_id]
    team_binding = inference_team_harness_binding(
        "coder", ("harness.operations",), routing_policy=policy
    )
    assert team_binding["policy_id"] == policy.policy_id
    assert team_binding["policy_version"] == policy.version
    assert team_binding["policy_sha256"] == policy.policy_sha256
    assert team_binding["routing_phase"] == "operation.repository-specialist.worker"
    assert skill.skill_id not in team_binding["skill_ids"]

    resolver.active = False
    with pytest.raises(PublishedSkillRoutingError, match="not active"):
        policy.bind(
            "operation.verified-summary.worker",
            ModelRoute("worker", "http://127.0.0.1:18001/v1", "worker-model"),
            core_system_prompt="Agent Rocko core policy.",
        )


@pytest.mark.parametrize(
    "phase",
    ("chat", "operation.repository-specialist.worker", "operation.verified-outline.worker"),
)
def test_rolled_back_publication_does_not_block_unrelated_phases(phase):
    skill, metadata, assignment, manifest = _fixture()
    active_skill = replace(skill, skill_id="verified-outline")
    active_metadata = replace(metadata, skill_id=active_skill.skill_id)
    active_assignment = replace(
        assignment,
        assignment_id="route.verified-outline",
        phase="operation.verified-outline.worker",
        skill_id=active_skill.skill_id,
    )
    rolled_back = _Resolver(skill, metadata)
    active = _Resolver(active_skill, active_metadata)

    class Resolver:
        def resolve_published(self, skill_id):
            return rolled_back.resolve_published(skill_id) or active.resolve_published(skill_id)

        def resolve_published_metadata(self, skill_id):
            return (
                rolled_back.resolve_published_metadata(skill_id)
                or active.resolve_published_metadata(skill_id)
            )

    resolver = Resolver()
    manifest = replace(manifest, assignments=(assignment, active_assignment))
    policy = compose_published_skill_routing_policy(
        default_harness_routing_policy(), manifest, resolver
    )
    route = ModelRoute("worker", "http://127.0.0.1:18001/v1", "worker-model")
    expected = policy.bind(phase, route, core_system_prompt="Core policy.")
    rolled_back.active = False

    assert policy.bind(phase, route, core_system_prompt="Core policy.") == expected
    with pytest.raises(PublishedSkillRoutingError, match="not active"):
        policy.bind(assignment.phase, route, core_system_prompt="Core policy.")
    with pytest.raises(PublishedSkillRoutingError, match="not active"):
        compose_published_skill_routing_policy(
            default_harness_routing_policy(), manifest, resolver
        )


def test_publication_cannot_replace_a_first_party_phase_or_route_unbound_tools():
    skill, metadata, assignment, _manifest = _fixture()
    resolver = _Resolver(skill, metadata)
    replacement = PublishedSkillRouteManifest(
        1,
        "test.replacement",
        (
            PublishedSkillRouteAssignment(
                assignment.assignment_id,
                "chat",
                assignment.role_id,
                assignment.skill_id,
                assignment.package_manifest_sha256,
                (),
                assignment.review_evidence_sha256,
            ),
        ),
    )
    with pytest.raises(PublishedSkillRoutingError, match="cannot replace"):
        compose_published_skill_routing_policy(
            default_harness_routing_policy(), replacement, resolver
        )

    tool_skill, tool_metadata, _assignment, tool_manifest = _fixture(("read_file",))
    with pytest.raises(PublishedSkillRoutingError, match="tool-bearing"):
        compose_published_skill_routing_policy(
            default_harness_routing_policy(),
            tool_manifest,
            _Resolver(tool_skill, tool_metadata),
        )


def test_shipped_manifest_is_explicit_and_empty_until_reviewed_routes_exist():
    root = Path(__file__).resolve().parents[2]
    manifest = load_published_skill_route_manifest(
        root / "config/product/published-skill-routes.json"
    )
    assert manifest.manifest_id == "agent-rocko.published-skill-routes"
    assert manifest.assignments == ()
    base = default_harness_routing_policy()
    assert compose_published_skill_routing_policy(base, manifest, object()) is base


def test_reviewed_dynamic_route_is_restart_safe_and_follows_h5_rollback(tmp_path):
    skill, metadata, assignment, _manifest = _fixture()
    resolver = _Resolver(skill, metadata)
    authority = PublishedSkillRouteAuthority(tmp_path, resolver)

    draft = authority.prepare(
        draft_id="draft.verified-summary",
        assignment_id=assignment.assignment_id,
        phase=assignment.phase,
        role_id=assignment.role_id,
        skill_id=assignment.skill_id,
        review_evidence_sha256=assignment.review_evidence_sha256,
        created_by="capsule/rocko",
        created_at_ns=1,
    )
    draft_replay = authority.prepare(
        draft_id="draft.verified-summary",
        assignment_id=assignment.assignment_id,
        phase=assignment.phase,
        role_id=assignment.role_id,
        skill_id=assignment.skill_id,
        review_evidence_sha256=assignment.review_evidence_sha256,
        created_by="capsule/rocko",
    )
    assert draft_replay["draft_sha256"] == draft["draft_sha256"]
    assert draft_replay["created_at_ns"] == 1
    assert draft_replay["replayed"] is True
    with pytest.raises(PublishedSkillRoutingError, match="cannot review"):
        authority.review(
            draft["draft_id"],
            review_id="review.self",
            expected_draft_sha256=draft["draft_sha256"],
            reviewed_by="capsule/rocko",
            approved=True,
            reason="self review is forbidden",
            reviewed_at_ns=2,
        )
    review = authority.review(
        draft["draft_id"],
        review_id="review.independent",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="capsule/reviewer",
        approved=True,
        reason="Exact prompt-only route and authority floor verified.",
        reviewed_at_ns=3,
    )
    assert review["route_activated"] is True
    restarted = PublishedSkillRouteAuthority(tmp_path, resolver)
    assert restarted.effective_manifest().assignments == (assignment,)
    assert restarted.catalog()["effective_route_count"] == 1
    assert restarted.integrity_check()["status"] == "verified"

    resolver.active = False
    assert restarted.effective_manifest().assignments == ()
    review_replay = restarted.review(
        draft["draft_id"],
        review_id="review.independent",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="capsule/reviewer",
        approved=True,
        reason="Exact prompt-only route and authority floor verified.",
    )
    assert review_replay["reviewed_at_ns"] == 3
    assert review_replay["replayed"] is True
    catalog = restarted.catalog()
    assert catalog["recorded_route_count"] == 1
    assert catalog["entries"][0]["effective"] is False


def test_dynamic_route_state_fails_closed_on_hash_tamper(tmp_path):
    skill, metadata, assignment, _manifest = _fixture()
    authority = PublishedSkillRouteAuthority(tmp_path, _Resolver(skill, metadata))
    draft = authority.prepare(
        draft_id="draft.tamper",
        assignment_id=assignment.assignment_id,
        phase=assignment.phase,
        role_id=assignment.role_id,
        skill_id=assignment.skill_id,
        review_evidence_sha256=assignment.review_evidence_sha256,
        created_by="capsule/rocko",
        created_at_ns=1,
    )
    authority.review(
        draft["draft_id"],
        review_id="review.tamper",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="capsule/reviewer",
        approved=True,
        reason="Reviewed exact route.",
        reviewed_at_ns=2,
    )
    with sqlite3.connect(authority.database_path) as connection:
        connection.execute(
            "UPDATE active_routes SET assignment_sha256=?",
            ("0" * 64,),
        )
    with pytest.raises(PublishedSkillRouteIntegrityError, match="hash mismatch"):
        authority.effective_manifest()
