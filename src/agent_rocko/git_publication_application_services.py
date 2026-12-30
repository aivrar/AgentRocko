"""Unified application-service bindings for reviewed Git publication plans."""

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
from .git_publication_authority import (
    GitPublicationAuthorityConflict,
    GitPublicationAuthorityError,
    GitPublicationAuthorityIntegrityError,
    ReviewedGitPublicationAuthority,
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
        return ApplicationServiceError("publications.not_found", str(error), status=404)
    if isinstance(error, GitPublicationAuthorityConflict):
        return ApplicationServiceError("publications.conflict", str(error), status=409)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError("publications.invalid_request", str(error), status=400)
    if isinstance(error, GitPublicationAuthorityError):
        return ApplicationServiceError("publications.not_ready", str(error), status=409)
    if isinstance(error, (GitPublicationAuthorityIntegrityError, sqlite3.Error, OSError)):
        return ApplicationServiceError(
            "publications.integrity_failed",
            "Reviewed publication state could not be safely processed",
            status=500,
        )
    return ApplicationServiceError(
        "publications.internal_failure", "Reviewed publication processing failed", status=500
    )


def _unavailable_bindings(reason: str) -> tuple[ApplicationServiceBinding, ...]:
    def refuse(
        _context: ApplicationServiceContext, _payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        raise ApplicationServiceError("publications.unavailable", reason, status=503)

    def bind(capability_id: str) -> ApplicationServiceBinding:
        return ApplicationServiceBinding(
            capability_id,
            refuse,
            lambda: ApplicationCapabilityStatus(
                capability_id, "unavailable", "not_installed", "deferred", False, reason=reason
            ),
        )

    return bind("publications.read"), bind("publications.manage")


def build_git_publication_application_service_bindings(
    authority: ReviewedGitPublicationAuthority | None,
    *,
    unavailable_reason: str | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind reviewed Git publication.

    authority is None when this runtime has no publication store; then
    unavailable_reason says why, both capabilities report it, and their
    handlers fail closed with publications.unavailable (HTTP 503).
    """
    if authority is None:
        if not isinstance(unavailable_reason, str) or not unavailable_reason.strip():
            raise ValueError("unavailable_reason is required without an authority")
        return _unavailable_bindings(unavailable_reason)
    if not isinstance(authority, ReviewedGitPublicationAuthority):
        raise TypeError("authority must be ReviewedGitPublicationAuthority or null")
    if unavailable_reason is not None:
        raise ValueError("unavailable_reason applies only without an authority")

    def read(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action")
            if action == "catalog":
                _fields(payload, {"action"})
                return authority.catalog()
            if action == "draft":
                _fields(payload, {"action", "draft_id"})
                return authority.get_draft(_text(payload["draft_id"], "draft_id"))
            if action == "plan":
                _fields(payload, {"action", "publication_id"})
                return authority.get_plan(
                    _text(payload["publication_id"], "publication_id")
                )
            if action == "integrity":
                _fields(payload, {"action"})
                return authority.integrity_check()
            raise ValueError("publication read action is unsupported")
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
                        "candidate_id",
                        "candidate_review_id",
                        "remote",
                        "commit_subject",
                        "commit_body",
                    },
                )
                return authority.prepare(
                    candidate_id=_text(payload["candidate_id"], "candidate_id"),
                    candidate_review_id=_text(
                        payload["candidate_review_id"], "candidate_review_id"
                    ),
                    remote=_text(payload["remote"], "remote"),
                    commit_subject=_text(payload["commit_subject"], "commit_subject"),
                    commit_body=payload["commit_body"],
                    created_by=context.principal.principal_id,
                )
            if action == "review":
                _fields(
                    payload,
                    {
                        "action",
                        "draft_id",
                        "publication_id",
                        "expected_draft_sha256",
                    },
                )
                return authority.review(
                    _text(payload["draft_id"], "draft_id"),
                    publication_id=_text(payload["publication_id"], "publication_id"),
                    expected_draft_sha256=_text(
                        payload["expected_draft_sha256"], "expected_draft_sha256"
                    ),
                    reviewed_by=context.principal.principal_id,
                )
            raise ValueError("publication manage action is unsupported")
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
                "Exact selected-path publication drafts and independent plan review are "
                "composed; commit/push/verify remain exact approval-gated mediated tools"
            ),
        )

    return (
        ApplicationServiceBinding(
            "publications.read", read, lambda: status("publications.read")
        ),
        ApplicationServiceBinding(
            "publications.manage", manage, lambda: status("publications.manage")
        ),
    )


__all__ = ["build_git_publication_application_service_bindings"]
