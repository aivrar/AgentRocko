"""Owned hosted-media actions on AR's authenticated application ingress."""
from __future__ import annotations

from dataclasses import dataclass

from .application_services import (
    ApplicationCapabilityStatus, ApplicationServiceBinding, ApplicationServiceError,
)
from .distro_containment import DistroShutdownIncomplete
from .contract_spine.json_value import thaw_json_value
from .hosted_media_contracts import normalize_request
from .job_document_store import JobDocumentConflict, JobDocumentError
from .product_artifacts import ProductArtifactError
from .product_operation_contracts import normalize_product_idempotency_key


def build_hosted_media_application_service_binding(runtime):
    def handle(context, payload):
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError("media.hosted.cancelled", "Request cancelled or expired", status=408)
        owner = context.principal.principal_id
        manage_all = "media:hosted:manage-all" in context.principal.scopes
        action = payload.get("action")
        allowed = {
            "capabilities": {"action"}, "list": {"action"},
            "review": {"action", "request"},
            "submit": {"action", "request", "idempotency_key"},
            "status": {"action", "operation_id"}, "cancel": {"action", "operation_id"},
            "resume": {"action", "operation_id"},
            "remove": {"action", "operation_id", "removal_token"},
        }
        if not isinstance(action, str) or action not in allowed or set(payload) != allowed[action]:
            raise ApplicationServiceError("media.hosted.invalid_request", "Invalid hosted media action or fields")
        try:
            if action == "capabilities":
                return runtime.availability()
            if action == "list":
                result = runtime.list()
                return {**result, "jobs": [job for job in result["jobs"] if manage_all or job["owner_id"] == owner]}
            if action == "review":
                request = normalize_request(thaw_json_value(payload["request"]))
                runtime.validate_inputs(request)
                return {"request": request, "mutates": False, "billing_estimate": None}
            if action == "submit":
                return {"operation": runtime.submit(thaw_json_value(payload["request"]), owner_id=owner,
                    idempotency_key=normalize_product_idempotency_key(payload["idempotency_key"]))}
            ident = payload["operation_id"]
            job = runtime.entry(ident) if action in {"remove", "resume"} else runtime.status(ident)
            if job["owner_id"] != owner and not manage_all:
                raise KeyError(ident)
            if action == "remove":
                return runtime.remove(ident, removal_token=payload["removal_token"])
            if action == "status":
                return {"operation": job}
            return {"operation": getattr(runtime, action)(ident)}
        except KeyError:
            raise ApplicationServiceError("media.hosted.not_found", "Hosted media job not found", status=404) from None
        except JobDocumentConflict:
            raise ApplicationServiceError("media.hosted.conflict", "The job or request changed; review it again", status=409) from None
        except (TypeError, ValueError) as error:
            raise ApplicationServiceError("media.hosted.invalid_request", str(error), status=400) from None
        except (OSError, RuntimeError, JobDocumentError, ProductArtifactError):
            raise ApplicationServiceError("media.hosted.unavailable", "Hosted media storage or supervision is unavailable", status=503) from None

    def status():
        ready = runtime.runner is not None and not runtime._closed
        return ApplicationCapabilityStatus("media.hosted", "available" if ready else "degraded",
            "ready" if ready else "blocked", "qualified_with_limits", ready,
            reason="Separate provider API credentials and billing confirmation are required; provider output quality is not locally qualified.")

    return ApplicationServiceBinding("media.hosted", handle, status)


@dataclass
class HostedMediaShutdownParticipant:
    runtime: object
    participant_id: str = "resource-hosted-media"

    def stop(self):
        if not self.runtime.close():
            raise DistroShutdownIncomplete("Hosted media worker shutdown is incomplete")
        return {"stopped": True}
