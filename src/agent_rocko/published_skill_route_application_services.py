"""Unified application services for reviewed H5 skill-route activation."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .published_skill_routing import (
    PublishedSkillRouteAuthority,
    PublishedSkillRouteConflict,
    PublishedSkillRouteIntegrityError,
    PublishedSkillRoutingError,
)


def _fields(payload: Mapping[str, Any], expected: set[str]) -> None:
    if not isinstance(payload, Mapping) or set(payload) != expected:
        raise ValueError("request fields are invalid")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be nonempty text")
    return value


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, KeyError):
        return ApplicationServiceError("skill_routes.not_found", str(error), status=404)
    if isinstance(error, PublishedSkillRouteConflict):
        return ApplicationServiceError("skill_routes.conflict", str(error), status=409)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            "skill_routes.invalid_request", str(error), status=400
        )
    if isinstance(error, PublishedSkillRouteIntegrityError):
        return ApplicationServiceError(
            "skill_routes.integrity_failed",
            "Published skill route state failed integrity verification",
            status=500,
        )
    if isinstance(error, PublishedSkillRoutingError):
        return ApplicationServiceError("skill_routes.not_ready", str(error), status=409)
    if isinstance(error, (sqlite3.Error, OSError)):
        return ApplicationServiceError(
            "skill_routes.storage_failed",
            "Published skill route state could not be safely processed",
            status=500,
        )
    return ApplicationServiceError(
        "skill_routes.internal_failure",
        "Published skill route processing failed",
        status=500,
    )


def build_published_skill_route_application_service_bindings(
    authority: PublishedSkillRouteAuthority,
) -> tuple[ApplicationServiceBinding, ...]:
    if not isinstance(authority, PublishedSkillRouteAuthority):
        raise TypeError("authority must be PublishedSkillRouteAuthority")

    def read(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action")
            if action == "capabilities":
                _fields(payload, {"action"})
                return {"actions": ["capabilities", "catalog", "draft", "integrity"]}
            if action == "catalog":
                _fields(payload, {"action"})
                return authority.catalog()
            if action == "draft":
                _fields(payload, {"action", "draft_id"})
                return authority.get_draft(_text(payload["draft_id"], "draft_id"))
            if action == "integrity":
                _fields(payload, {"action"})
                return authority.integrity_check()
            raise ValueError(
                "published skill route read action is unsupported "
                "(supported actions: capabilities, catalog, draft, integrity)"
            )
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action")
            if action == "prepare":
                _fields(
                    payload,
                    {
                        "action",
                        "draft_id",
                        "assignment_id",
                        "phase",
                        "role_id",
                        "skill_id",
                        "review_evidence_sha256",
                    },
                )
                return authority.prepare(
                    draft_id=_text(payload["draft_id"], "draft_id"),
                    assignment_id=_text(payload["assignment_id"], "assignment_id"),
                    phase=_text(payload["phase"], "phase"),
                    role_id=_text(payload["role_id"], "role_id"),
                    skill_id=_text(payload["skill_id"], "skill_id"),
                    review_evidence_sha256=_text(
                        payload["review_evidence_sha256"],
                        "review_evidence_sha256",
                    ),
                    created_by=context.principal.principal_id,
                )
            if action == "review":
                _fields(
                    payload,
                    {
                        "action",
                        "draft_id",
                        "review_id",
                        "expected_draft_sha256",
                        "approved",
                        "reason",
                    },
                )
                return authority.review(
                    _text(payload["draft_id"], "draft_id"),
                    review_id=_text(payload["review_id"], "review_id"),
                    expected_draft_sha256=_text(
                        payload["expected_draft_sha256"],
                        "expected_draft_sha256",
                    ),
                    reviewed_by=context.principal.principal_id,
                    approved=payload["approved"],
                    reason=_text(payload["reason"], "reason"),
                )
            raise ValueError(
                "published skill route manage action is unsupported "
                "(supported actions: prepare, review)"
            )
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
            reason=(
                "Qualified prompt-only skills can be bound to exact worker phases after "
                "independent review; approved changes take effect on the next harness start"
            ),
        )

    return (
        ApplicationServiceBinding(
            "skills.routes.read", read, lambda: status("skills.routes.read")
        ),
        ApplicationServiceBinding(
            "skills.routes.manage", manage, lambda: status("skills.routes.manage")
        ),
    )


__all__ = ["build_published_skill_route_application_service_bindings"]
