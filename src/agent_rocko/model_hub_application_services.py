"""Frontend-neutral application services for the unified Model Hub."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .hugging_face_access import require_local_ui
from .model_hub_removal import HubModelRemoval
from .model_hub import (
    ModelHubConflict,
    ModelHubDownloadManager,
    ModelHubUnavailable,
    model_info,
    model_card,
    search_models,
)


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    if not isinstance(payload, Mapping) or not set(payload).issubset(allowed):
        raise ValueError("request fields are invalid")


def _text(value: Any, name: str, maximum: int = 1024) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or any(ord(character) < 32 for character in value)
    ):
        raise ValueError(f"{name} must be bounded text")
    return value


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, ModelHubConflict):
        return ApplicationServiceError("models.hub.conflict", str(error), status=409)
    if isinstance(error, ModelHubUnavailable):
        return ApplicationServiceError(
            "models.hub.remote_unavailable", str(error), status=503
        )
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            "models.hub.invalid_request", str(error), status=400
        )
    return ApplicationServiceError(
        "models.hub.internal_failure", "Model Hub processing failed", status=500
    )


def build_model_hub_application_service_bindings(
    manager: ModelHubDownloadManager, *, removal: HubModelRemoval | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    if not isinstance(manager, ModelHubDownloadManager):
        raise TypeError("manager must be ModelHubDownloadManager")

    def read(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "models.hub.cancelled", "Model Hub read was cancelled", status=409
                )
            action = payload.get("action", "status")
            if action == "credential_status":
                _fields(payload, {"action"})
                if manager.hugging_face_access is None:
                    raise ModelHubUnavailable("Hugging Face credential authority is unavailable")
                return manager.hugging_face_access.status()
            if action == "status":
                _fields(payload, {"action"})
                downloads = manager.downloads()
                inventory = manager.inventory(limit=50)
                return {
                    "schema_version": 1,
                    "source": "live_huggingface",
                    "remote_search_available": True,
                    "repository_browser_available": True,
                    "download_authority_available": True,
                    "active_downloads": downloads["active"],
                    "queue_depth": downloads["queue_depth"],
                    "queue_max": downloads["queue_max"],
                    "worker_count": downloads["worker_count"],
                    "local_model_count": inventory["returned"],
                    "single_copy_shared_cache": True,
                    "automatic_load": False,
                    "automatic_engine_install": False,
                    "private_path_exposed": False,
                }
            if action == "search":
                _fields(payload, {"action", "query", "model_type", "sort", "limit"})
                token = (
                    manager.hugging_face_access.token()
                    if manager.hugging_face_access is not None else None
                )
                query = payload.get("query", "")
                model_type = payload.get("model_type", "gguf")
                sort = payload.get("sort", "downloads")
                if not isinstance(query, str):
                    raise ValueError("query must be a string")
                if not isinstance(model_type, str):
                    raise ValueError("model_type must be a string")
                if not isinstance(sort, str):
                    raise ValueError("sort must be a string")
                return search_models(
                    query,
                    model_type=model_type,
                    sort=sort,
                    limit=payload.get("limit", 20),
                    **({"token": token} if token is not None else {}),
                )
            if action == "info":
                _fields(payload, {"action", "repository_id", "revision"})
                repository_id = _text(payload.get("repository_id"), "repository_id", 192)
                token = (
                    manager.hugging_face_access.token()
                    if manager.hugging_face_access is not None else None
                )
                return model_info(
                    repository_id,
                    **({"token": token} if token is not None else {}),
                    **({"revision_ref": _text(payload["revision"], "revision", 128)} if "revision" in payload else {}),
                )
            if action == "model_card":
                _fields(payload, {"action", "repository_id", "revision"})
                token = manager.hugging_face_access.token() if manager.hugging_face_access is not None else None
                return model_card(_text(payload.get("repository_id"), "repository_id", 192),
                                  _text(payload.get("revision"), "revision", 40), token=token)
            if action == "remove_review":
                _fields(payload, {"action", "binding", "receipt_id"})
                if removal is None:
                    raise ModelHubUnavailable("Model removal owners are unavailable")
                return removal.run(context, payload, review=True)
            if action == "downloads":
                _fields(payload, {"action"})
                return manager.downloads()
            if action == "inventory":
                _fields(payload, {"action", "limit", "repository_id", "cursor"})
                options = {key: payload[key] for key in ("limit", "repository_id", "cursor") if key in payload}
                return manager.inventory(**options)
            if action == "download_review":
                _fields(payload, {"action", "repository_id", "filenames", "snapshot", "revision"})
                filenames = payload.get("filenames")
                if (
                    isinstance(filenames, (str, bytes, bytearray))
                    or not isinstance(filenames, Sequence)
                ):
                    raise ValueError("filenames must be an array")
                snapshot = payload.get("snapshot", False)
                if not isinstance(snapshot, bool):
                    raise ValueError("snapshot must be boolean")
                return manager.review(
                    _text(payload.get("repository_id"), "repository_id", 192),
                    list(filenames),
                    snapshot=snapshot,
                    **({"revision_ref": _text(payload["revision"], "revision", 128)} if "revision" in payload else {}),
                )
            if action == "url_review":
                _fields(payload, {"action", "url", "filename", "maximum_bytes", "sha256", "timeout_seconds"})
                return manager.review_url(
                    _text(payload.get("url"), "url", 8192),
                    _text(payload.get("filename"), "filename", 255),
                    maximum_bytes=payload.get("maximum_bytes"),
                    sha256=payload.get("sha256"),
                    timeout_seconds=payload.get("timeout_seconds", 3600),
                )
            raise ValueError("Model Hub read action is unsupported")
        except ApplicationServiceError:
            raise
        except Exception as error:
            raise _translate(error) from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError(
                    "models.hub.cancelled",
                    "Model Hub effect was cancelled before it started",
                    status=409,
                )
            action = payload.get("action")
            if action == "credential_save":
                require_local_ui(context)
                _fields(payload, {"action", "token"})
                if manager.hugging_face_access is None:
                    raise ModelHubUnavailable("Hugging Face credential authority is unavailable")
                return manager.hugging_face_access.save(payload.get("token"))
            if action == "credential_clear":
                require_local_ui(context)
                _fields(payload, {"action"})
                if manager.hugging_face_access is None:
                    raise ModelHubUnavailable("Hugging Face credential authority is unavailable")
                return manager.hugging_face_access.clear()
            if action == "download":
                _fields(
                    payload,
                    {"action", "reviewed_plan_sha256", "confirmed"},
                )
                return manager.start(
                    _text(
                        payload.get("reviewed_plan_sha256"),
                        "reviewed_plan_sha256",
                        64,
                    ),
                    confirmed=payload.get("confirmed") is True,
                )
            if action == "remove":
                from .storage_application_services import approved_model_call, page_session
                if not (page_session(context) or approved_model_call(context)):
                    raise ApplicationServiceError("models.hub.approval_required",
                        "Remove a download from the Model Library or approve Rocko's removal card.", status=403)
                _fields(payload, {"action", "binding", "receipt_id", "also_remove_references", "review_sha256"})
                if removal is None:
                    raise ModelHubUnavailable("Model removal owners are unavailable")
                return removal.run(context, payload, review=False)
            if action == "cancel":
                _fields(payload, {"action", "download_id"})
                return manager.cancel(
                    _text(payload.get("download_id"), "download_id", 80)
                )
            raise ValueError("Model Hub management action is unsupported")
        except ApplicationServiceError:
            raise
        except Exception as error:
            raise _translate(error) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Live Hugging Face discovery and the TQ-derived bounded, resumable, "
                "single-copy download authority are available"
            ),
        )

    return (
        ApplicationServiceBinding(
            "models.hub.read", read, lambda: status("models.hub.read")
        ),
        ApplicationServiceBinding(
            "models.hub.manage", manage, lambda: status("models.hub.manage")
        ),
    )


__all__ = ["build_model_hub_application_service_bindings"]
