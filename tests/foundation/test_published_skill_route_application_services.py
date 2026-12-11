from __future__ import annotations

import hashlib

from agent_rocko.agent_skill_packages import PublishedAgentSkill
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.harness_routing import HarnessSkill
from agent_rocko.published_skill_route_application_services import (
    build_published_skill_route_application_service_bindings,
)
from agent_rocko.published_skill_routing import PublishedSkillRouteAuthority


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class _Resolver:
    def __init__(self) -> None:
        self.skill = HarnessSkill(
            "verified-summary",
            "sha256-123456789abc",
            "Summarize exact evidence.",
            "Use only supplied evidence.",
            ("worker.repository-analysis",),
            ("repository.read",),
        )
        self.metadata = PublishedAgentSkill(
            self.skill.skill_id,
            self.skill.version,
            self.skill.description,
            self.skill.instruction_sha256,
            "skill-package-1",
            _hash("package"),
            "learned-skill-1",
            "publication-reviewer",
            self.skill.allowed_roles,
            self.skill.required_authorities,
            (),
            (_hash("route-evidence"),),
        )

    def resolve_published(self, skill_name: str):
        return self.skill if skill_name == self.skill.skill_id else None

    def resolve_published_metadata(self, skill_name: str):
        return self.metadata if skill_name == self.metadata.skill_id else None


def _context(principal_id: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="request-one",
        principal=ApplicationPrincipal(principal_id, "internal", scopes, True, False),
    )


def test_skill_route_services_require_independent_review_and_project_effective_route(
    tmp_path,
):
    authority = PublishedSkillRouteAuthority(tmp_path, _Resolver())
    registry = build_application_service_registry(
        build_published_skill_route_application_service_bindings(authority)
    )
    author = _context("capsule/rocko", ("skills:read", "skills:manage"))
    reviewer = _context("capsule/reviewer", ("skills:read", "skills:manage"))
    draft_result = registry.invoke(
        "skills.routes.manage",
        author,
        {
            "action": "prepare",
            "draft_id": "draft.summary",
            "assignment_id": "route.summary",
            "phase": "operation.verified-summary.worker",
            "role_id": "worker.repository-analysis",
            "skill_id": "verified-summary",
            "review_evidence_sha256": _hash("route-evidence"),
        },
    )
    assert draft_result.ok
    draft = draft_result.result
    self_review = registry.invoke(
        "skills.routes.manage",
        author,
        {
            "action": "review",
            "draft_id": draft["draft_id"],
            "review_id": "review.self",
            "expected_draft_sha256": draft["draft_sha256"],
            "approved": True,
            "reason": "Should fail.",
        },
    )
    assert self_review.status == 409
    approved = registry.invoke(
        "skills.routes.manage",
        reviewer,
        {
            "action": "review",
            "draft_id": draft["draft_id"],
            "review_id": "review.independent",
            "expected_draft_sha256": draft["draft_sha256"],
            "approved": True,
            "reason": "Exact route reviewed.",
        },
    )
    assert approved.ok and approved.result["route_activated"] is True
    catalog = registry.invoke("skills.routes.read", reviewer, {"action": "catalog"})
    assert catalog.ok
    assert catalog.result["effective_route_count"] == 1
    assert catalog.result["generic_skill_execution_exposed"] is False

    denied = registry.invoke(
        "skills.routes.manage",
        _context("reader", ("skills:read",)),
        {
            "action": "prepare",
            "draft_id": "draft.denied",
            "assignment_id": "route.denied",
            "phase": "operation.denied.worker",
            "role_id": "worker.repository-analysis",
            "skill_id": "verified-summary",
            "review_evidence_sha256": _hash("route-evidence"),
        },
    )
    assert denied.status == 403

    caps = registry.invoke("skills.routes.read", reviewer, {"action": "capabilities"})
    assert caps.ok
    assert list(caps.result["actions"]) == ["capabilities", "catalog", "draft", "integrity"]

    bad_read = registry.invoke("skills.routes.read", reviewer, {})
    assert not bad_read.ok and bad_read.status == 400
    assert "supported actions: capabilities, catalog, draft, integrity" in bad_read.error_message

    bad_manage = registry.invoke("skills.routes.manage", author, {"action": "bogus"})
    assert not bad_manage.ok and bad_manage.status == 400
    assert "supported actions: prepare, review" in bad_manage.error_message
