"""Frontend-neutral application-service bindings for durable Canvas state."""

from __future__ import annotations

import atexit
import hashlib
import sqlite3
import re
import threading
import weakref
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .canvas_authority import (
    CanvasAuthority,
    CanvasCancelled,
    CanvasConflict,
    CanvasError,
)
from .canvas_contracts import (
    CANVAS_READ_ACTIONS,
    MAX_CANVAS_DIRECTORY_PAGE,
    MAX_CANVAS_EVENT_PAGE,
)
from .typed_artifact_plans import compile_plan
from .canvas_preview import publish_preview
from .browser_control import BrowserControlError, _map_error
from .workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict, WorkspaceExperimentCancellationError, _identifier
from .workspace_artifact_handoff import owned_copy_workspace
from .product_artifacts import ProductArtifactConflict, ProductArtifactError, ProductArtifactCancellationError


def _require_fields(
    payload: Mapping[str, Any], *, required: set[str], optional: set[str] = set()
) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("request must be an object")
    fields = set(payload)
    missing = sorted(required - fields)
    unexpected = sorted(fields - (required | optional))
    if missing or unexpected:
        parts: list[str] = []
        if missing:
            parts.append(f"missing required fields: {', '.join(missing)}")
        if unexpected:
            parts.append(f"unsupported fields: {', '.join(unexpected)}")
        raise ValueError(f"request fields are invalid ({'; '.join(parts)})")


def _integer(
    value: Any, field: str, *, minimum: int, maximum: int | None = None
) -> int:
    if isinstance(value, str):
        if not value or value.strip() != value:
            raise ValueError(f"{field} must be an integer")
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ValueError(f"{field} must be an integer") from exc
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{field} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} must be at most {maximum}")
    return value


def _manifest_plan(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    preview = payload.get("action") == "manifest.preview"
    _require_fields(payload, required={"action", "document", "schema"}, optional={"previous"} if preview else set())
    return compile_plan(payload["document"], payload["schema"], domain="canvas_manifest",
        preview=preview, previous=payload.get("previous"))


def _boolean(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError(f"{field} must be boolean")


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be text or null")
    return value


def _require_local_first_party_ui(
    context: ApplicationServiceContext, message: str
) -> None:
    principal = context.principal
    if (
        not principal.authenticated
        or principal.remote
        or principal.transport != "http"
        or not principal.principal_id.startswith("first-party-ui:")
        or context.mediated_workload_id is not None
    ):
        raise PermissionError(message)


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, BrowserControlError):
        return _map_error(error)
    if isinstance(error, (CanvasCancelled, WorkspaceExperimentCancellationError, ProductArtifactCancellationError)):
        return ApplicationServiceError("canvases.cancelled", str(error), status=409)
    if isinstance(error, (CanvasConflict, WorkspaceExperimentConflict, ProductArtifactConflict)):
        return ApplicationServiceError("canvases.conflict", str(error), status=409)
    if isinstance(error, PermissionError):
        return ApplicationServiceError("canvases.forbidden", str(error), status=403)
    if isinstance(error, KeyError):
        return ApplicationServiceError(
            "canvases.not_found", "Canvas was not found", status=404
        )
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            "canvases.invalid_request", str(error), status=400
        )
    if isinstance(error, (CanvasError, ProductArtifactError, sqlite3.Error, OSError)):
        return ApplicationServiceError(
            "canvases.storage_failure",
            "Durable Canvas state could not be safely read or changed",
            status=500,
        )
    return ApplicationServiceError(
        "canvases.internal_failure", "Canvas processing failed", status=500
    )


_STORE_UNAVAILABLE_REASON = (
    "The saved Canvas store could not be opened at start; Canvases are unavailable "
    "until the store is repaired or removed"
)


def _store_unavailable() -> ApplicationServiceError:
    return ApplicationServiceError(
        "canvases.store_unavailable", _STORE_UNAVAILABLE_REASON, status=503
    )


def build_canvas_application_service_bindings(
    authority: CanvasAuthority | None,
    *,
    workspace: WorkspaceExperimentAuthority | None = None,
    fabric=None,
    previews=None,
    control_ports: Iterable[int] = (),
    live_browser: Any | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind bounded Canvas reads and mutations without assuming a frontend.

    authority is None when the saved Canvas store could not be opened at start
    (open_canvas_authority): both capabilities then report unavailable and
    their handlers fail closed with canvases.store_unavailable (HTTP 503).
    """

    if authority is not None and not isinstance(authority, CanvasAuthority):
        raise TypeError("authority must be CanvasAuthority or null")

    bound_control_ports = tuple(
        int(port)
        for port in control_ports
        if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
    )
    live_browser_lock = threading.Lock()
    live_browser_ref: list[Any] = [live_browser]

    def _live_browser():
        with live_browser_lock:
            if live_browser_ref[0] is None:
                from .windows_live_browser import WindowsLiveBrowserController
                live_browser_ref[0] = WindowsLiveBrowserController(
                    control_ports=bound_control_ports
                )
            return live_browser_ref[0]

    def _close_live_browser() -> dict[str, Any]:
        with live_browser_lock:
            ctrl = live_browser_ref[0]
            live_browser_ref[0] = None
        if ctrl is None:
            return {"closed": True, "clean": True}
        return ctrl.close()

    _closer_ref = weakref.ref(_close_live_browser)

    def _atexit_close_live_browser() -> None:
        closer = _closer_ref()
        if closer is not None:
            try:
                closer()
            except Exception:
                pass

    atexit.register(_atexit_close_live_browser)

    def read(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if authority is None:
            raise _store_unavailable()
        try:
            if not isinstance(payload, Mapping):
                raise TypeError("request must be an object")
            action = payload.get("action")
            if action == "capabilities":
                _require_fields(payload, required={"action"})
                return {"actions": list(CANVAS_READ_ACTIONS)}
            if action == "live_browser.status":
                _require_fields(payload, required={"action"})
                _require_local_first_party_ui(
                    context, "Interactive live browser status requires the local first-party UI"
                )
                return _live_browser().status()
            if action == "preview.lookup":
                _require_fields(payload, required={"action", "canvas_id", "artifact_id"})
                if previews is None:
                    raise ValueError("Managed web preview is unavailable")
                return previews.lookup(context, payload["canvas_id"], payload["artifact_id"])
            if action in {"preview.view", "preview.frame"}:
                _require_fields(payload, required={"action", "canvas_id", "artifact_id", "preview_id"})
                if previews is None:
                    raise ValueError("Managed web preview is unavailable")
                return previews.view(context, payload["canvas_id"], payload["artifact_id"],
                                     payload["preview_id"], frame=action == "preview.frame")
            if action == "inspect_workspace_file":
                _require_fields(payload, required={"action", "canvas_id", "path"}, optional={"experiment_id"})
                if workspace is None:
                    raise ValueError("Managed workspace file handoff is unavailable")
                if "workspaces:read" not in context.principal.scopes:
                    raise PermissionError("Workspace read scope is required")
                authority.read(payload["canvas_id"], principal_id=context.principal.principal_id,
                               cancel_check=lambda: context.cancelled() or context.deadline_expired())
                if "experiment_id" in payload:
                    experiment_id = _identifier(payload["experiment_id"], "experiment_id")
                    with owned_copy_workspace(workspace, fabric, experiment_id,
                                              principal_id=context.principal.principal_id) as copied:
                        return {**copied.inspect_artifact_file(payload["path"],
                            cancel_check=lambda: context.cancelled() or context.deadline_expired()),
                            "experiment_id": experiment_id}
                return workspace.inspect_artifact_file(payload["path"],
                    cancel_check=lambda: context.cancelled() or context.deadline_expired())
            if action in {"manifest.compile", "manifest.preview"}:
                return _manifest_plan(payload)
            if action == "snapshot":
                _require_fields(payload, required={"action", "canvas_id"})
                return authority.read(
                    payload["canvas_id"],
                    principal_id=context.principal.principal_id,
                    cancel_check=context.cancelled,
                ).as_dict()
            if action == "directory":
                _require_fields(
                    payload,
                    required={"action", "owner_capsule_id"},
                    optional={
                        "session_id",
                        "after_canvas_id",
                        "limit",
                        "include_deleted",
                    },
                )
                return authority.directory_page(
                    payload["owner_capsule_id"],
                    principal_id=context.principal.principal_id,
                    session_id=_optional_text(payload.get("session_id"), "session_id"),
                    after_canvas_id=_optional_text(
                        payload.get("after_canvas_id"), "after_canvas_id"
                    ),
                    limit=_integer(
                        payload.get("limit", MAX_CANVAS_DIRECTORY_PAGE),
                        "limit",
                        minimum=1,
                        maximum=MAX_CANVAS_DIRECTORY_PAGE,
                    ),
                    include_deleted=_boolean(
                        payload.get("include_deleted", False), "include_deleted"
                    ),
                    cancel_check=context.cancelled,
                ).as_dict()
            if action == "events":
                _require_fields(
                    payload,
                    required={"action", "canvas_id", "after_revision"},
                    optional={"limit", "expected_generation"},
                )
                return authority.events(
                    payload["canvas_id"],
                    principal_id=context.principal.principal_id,
                    after_revision=_integer(
                        payload["after_revision"], "after_revision", minimum=0
                    ),
                    limit=_integer(
                        payload.get("limit", MAX_CANVAS_EVENT_PAGE),
                        "limit",
                        minimum=1,
                        maximum=MAX_CANVAS_EVENT_PAGE,
                    ),
                    expected_generation=_optional_text(
                        payload.get("expected_generation"), "expected_generation"
                    ),
                    cancel_check=context.cancelled,
                ).as_dict()
            raise ValueError(
                f"Canvas read action is unsupported. Use one of: {', '.join(CANVAS_READ_ACTIONS)}"
            )
        except ApplicationServiceError:
            raise
        except MemoryError:
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if authority is None:
            raise _store_unavailable()
        try:
            if context.cancelled():
                raise CanvasCancelled("Canvas command was cancelled before execution")
            if not isinstance(payload, Mapping):
                raise TypeError("request must be an object")
            action = payload.get("action")
            if action in {"live_browser.open", "live_browser.close", "live_browser.capture"}:
                _require_local_first_party_ui(
                    context, "Interactive live browser controls require the first-party UI"
                )
                ctrl = _live_browser()
                if action == "live_browser.open":
                    _require_fields(payload, required={"action", "url"})
                    return ctrl.open_url(payload["url"])
                if action == "live_browser.close":
                    _require_fields(payload, required={"action"})
                    return ctrl.close()
                _require_fields(payload, required={"action"})
                png_bytes, page_url, page_title = ctrl.capture_png_bytes()
                manifest = authority.artifact_store.put_bytes(
                    png_bytes,
                    media_type="image/png",
                    producer="agent-rocko.live-browser",
                    provenance={"source": "windows-live-browser", "url": page_url[:512]},
                    metadata={"title": page_title[:256]},
                )
                return {
                    "artifact_id": manifest.artifact_id,
                    "bytes": manifest.size_bytes,
                    "url": page_url,
                    "title": page_title,
                    "content_exposed_as_path": False,
                }
            if action in {"local_media.library", "local_media.search", "local_media.pin"}:
                _require_local_first_party_ui(
                    context, "Local media API actions require the first-party UI"
                )
                from .local_media_client import (
                    download_media_bytes,
                    fetch_local_media_library,
                    search_local_media,
                )
                if action == "local_media.library":
                    _require_fields(payload, required={"action", "base_url"}, optional={"token", "per_page"})
                    return fetch_local_media_library(
                        payload["base_url"],
                        token=str(payload.get("token") or ""),
                        per_page=_integer(payload.get("per_page", 12), "per_page", minimum=1, maximum=30),
                    )
                if action == "local_media.search":
                    _require_fields(payload, required={"action", "base_url", "query"}, optional={"token", "kind", "sources"})
                    return search_local_media(
                        payload["base_url"],
                        token=str(payload.get("token") or ""),
                        query=str(payload["query"]),
                        kind=str(payload.get("kind") or "photo"),
                        sources=payload.get("sources") if isinstance(payload.get("sources"), Mapping) else None,
                    )
                _require_fields(payload, required={"action", "url"}, optional={"token", "title"})
                raw_bytes, media_type = download_media_bytes(
                    str(payload["url"]),
                    token=str(payload.get("token") or ""),
                )
                store = authority.artifact_store
                try:
                    manifest = store.put_bytes(
                        raw_bytes,
                        media_type=media_type,
                        producer="agent-rocko.local-media",
                        provenance={"source": "local-media-api"},
                        metadata={"title": str(payload.get("title") or "Media")[:160]},
                    )
                except ProductArtifactConflict:
                    artifact_id = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
                    existing = store.get(artifact_id)
                    if existing is None or existing.media_type != media_type:
                        raise
                    manifest = store.verify(artifact_id, cancel_check=None)
                return {
                    "artifact_id": manifest.artifact_id,
                    "media_type": manifest.media_type,
                    "bytes": manifest.size_bytes,
                    "content_exposed_as_path": False,
                }
            if action == "create_current":
                _require_fields(payload, required={"action", "name", "command_id"})
                principal = context.principal.principal_id
                if fabric is None or not principal.startswith("capsule/"):
                    raise PermissionError("Current-conversation Canvas creation requires its exact agent caller")
                capsule = fabric._chat_capsule(principal.removeprefix("capsule/"))
                return authority.create(owner_capsule_id=capsule.capsule_id,
                    session_id=capsule.session.session_id, name=payload["name"],
                    command_id=payload["command_id"], principal_id=principal).as_dict()
            if action == "preview.publish":
                _require_fields(payload, required={"action", "canvas_id", "experiment_id", "files",
                    "entrypoint", "expected_revision", "expected_change_token", "command_id", "node_id"},
                    optional={"label"})
                _integer(payload["expected_revision"], "expected_revision", minimum=1)
                return publish_preview(authority, workspace, fabric, context, payload)
            if action in {"preview.open", "preview.close", "preview.interact"}:
                if previews is None:
                    raise ValueError("Managed web preview is unavailable")
                if action == "preview.open":
                    _require_fields(payload, required={"action", "canvas_id", "artifact_id"})
                    return previews.open(context, payload["canvas_id"], payload["artifact_id"])
                if action == "preview.close":
                    _require_fields(payload, required={"action", "canvas_id", "artifact_id", "preview_id"})
                    return previews.close(context, payload["canvas_id"], payload["artifact_id"], payload["preview_id"])
                _require_fields(payload, required={"action", "canvas_id", "artifact_id", "preview_id", "ref", "interaction"},
                    optional={"text", "option", "key"})
                return previews.interact(context, {k: v for k, v in payload.items() if k != "action"})
            if action == "attach":
                _require_fields(payload, required={"action", "canvas_id", "expected_revision", "expected_change_token", "command_id", "node_id"},
                    optional={"artifact_id", "workspace_path", "expected_sha256", "label", "x", "y", "experiment_id"})
                capture = None
                path = payload.get("workspace_path")
                artifact_id = payload.get("artifact_id")
                experiment_id = (_identifier(payload["experiment_id"], "experiment_id")
                                 if "experiment_id" in payload else None)
                if experiment_id is not None and path is None:
                    raise ValueError("Workspace copy selection requires a workspace path")
                if path is not None:
                    if workspace is None or workspace.artifact_store is not authority.artifact_store:
                        raise ValueError("Managed workspace file handoff is unavailable")
                    if "workspaces:manage" not in context.principal.scopes:
                        raise PermissionError("Workspace manage scope is required for file publication")
                    digest = payload.get("expected_sha256")
                    if artifact_id is not None or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                        raise ValueError("Choose a workspace file with its reviewed SHA-256, or an artifact ID")
                    if not isinstance(path, str) or len(path.encode("utf-8")) > 1024:
                        raise ValueError("Workspace path is invalid")
                    artifact_id = "sha256:" + digest
                    def capture():
                        if experiment_id is not None:
                            with owned_copy_workspace(workspace, fabric, experiment_id,
                                                      principal_id=context.principal.principal_id) as copied:
                                copied.capture_artifact_file(path, expected_sha256=digest,
                                    cancel_check=lambda: context.cancelled() or context.deadline_expired())
                        else:
                            workspace.capture_artifact_file(path, expected_sha256=digest,
                                cancel_check=lambda: context.cancelled() or context.deadline_expired())
                elif "expected_sha256" in payload:
                    raise ValueError("Expected file SHA-256 requires a workspace path")
                node = {"schema_version": 1, "node_id": payload["node_id"], "node_kind": "artifact",
                    "reference_id": artifact_id, "reference_revision": None,
                    "label": payload.get("label", path.rsplit("/", 1)[-1] if path else "Artifact"),
                    "annotation": (f"Workspace copy {experiment_id}: {path}" if experiment_id is not None
                                   else "Workspace file: " + path if path else ""),
                    "x": payload.get("x", 24), "y": payload.get("y", 24),
                    "width": 480, "height": 320, "z_index": 0,
                    "provenance_labels": (["workspace-file", "workspace-copy"] if experiment_id is not None
                                          else ["workspace-file"] if path else []), "permission_labels": []}
                receipt = authority.apply(payload["canvas_id"], expected_revision=_integer(payload["expected_revision"], "expected_revision", minimum=1),
                    expected_change_token=payload["expected_change_token"], command_id=payload["command_id"],
                    principal_id=context.principal.principal_id, upsert_nodes=[node], prepare_artifacts=capture)
                return {**receipt.as_dict(), "node_id": payload["node_id"], "artifact_id": artifact_id,
                        "content_exposed_as_path": False,
                        **({"experiment_id": experiment_id} if experiment_id is not None else {})}
            if action in {"manifest.compile", "manifest.preview"}:
                return _manifest_plan(payload)
            if action == "create":
                _require_fields(
                    payload,
                    required={
                        "action",
                        "owner_capsule_id",
                        "session_id",
                        "name",
                        "command_id",
                    },
                    optional={"operation_id", "project_id", "canvas_id"},
                )
                return authority.create(
                    owner_capsule_id=payload["owner_capsule_id"],
                    session_id=payload["session_id"],
                    name=payload["name"],
                    command_id=payload["command_id"],
                    principal_id=context.principal.principal_id,
                    operation_id=_optional_text(
                        payload.get("operation_id"), "operation_id"
                    ),
                    project_id=_optional_text(payload.get("project_id"), "project_id"),
                    canvas_id=_optional_text(payload.get("canvas_id"), "canvas_id"),
                ).as_dict()
            if action == "apply":
                _require_fields(
                    payload,
                    required={
                        "action",
                        "canvas_id",
                        "expected_revision",
                        "expected_change_token",
                        "command_id",
                    },
                    optional={
                        "upsert_nodes",
                        "remove_node_ids",
                        "upsert_edges",
                        "remove_edge_ids",
                        "upsert_groups",
                        "remove_group_ids",
                        "name",
                        "viewport",
                    },
                )
                receipt = authority.apply(
                    payload["canvas_id"],
                    expected_revision=_integer(
                        payload["expected_revision"], "expected_revision", minimum=1
                    ),
                    expected_change_token=payload["expected_change_token"],
                    command_id=payload["command_id"],
                    principal_id=context.principal.principal_id,
                    upsert_nodes=payload.get("upsert_nodes", ()),
                    remove_node_ids=payload.get("remove_node_ids", ()),
                    upsert_edges=payload.get("upsert_edges", ()),
                    remove_edge_ids=payload.get("remove_edge_ids", ()),
                    upsert_groups=payload.get("upsert_groups", ()),
                    remove_group_ids=payload.get("remove_group_ids", ()),
                    name=_optional_text(payload.get("name"), "name"),
                    viewport=payload.get("viewport"),
                )
                if (
                    previews is not None
                    and (payload.get("remove_node_ids") or payload.get("upsert_nodes"))
                    and previews.has_sessions_for_canvas(receipt.canvas_id)
                ):
                    try:
                        updated_canvas = authority.read(
                            receipt.canvas_id,
                            principal_id=context.principal.principal_id,
                        )
                        attached = {
                            node.reference_id
                            for node in updated_canvas.nodes
                            if node.node_kind == "artifact" and node.reference_id is not None
                        }
                        previews.close_unattached_for_canvas(receipt.canvas_id, attached)
                    except Exception:
                        pass
                return receipt.as_dict()
            if action == "transition":
                _require_fields(
                    payload,
                    required={
                        "action",
                        "canvas_id",
                        "lifecycle",
                        "expected_revision",
                        "expected_change_token",
                        "command_id",
                    },
                    optional={"confirmation"},
                )
                receipt = authority.transition_lifecycle(
                    payload["canvas_id"],
                    lifecycle=payload["lifecycle"],
                    expected_revision=_integer(
                        payload["expected_revision"], "expected_revision", minimum=1
                    ),
                    expected_change_token=payload["expected_change_token"],
                    command_id=payload["command_id"],
                    principal_id=context.principal.principal_id,
                    confirmation=_optional_text(
                        payload.get("confirmation"), "confirmation"
                    ),
                )
                if previews is not None and receipt.lifecycle == "deleted":
                    previews.close_for_canvas(receipt.canvas_id)
                return receipt.as_dict()
            raise ValueError("Canvas manage action is unsupported")
        except ApplicationServiceError:
            raise
        except MemoryError:
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if authority is None:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "degraded",
                "blocked",
                False,
                reason=_STORE_UNAVAILABLE_REASON,
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
            reason="Durable bounded Canvas authority is ready",
        )

    manage.close_live_browser = _close_live_browser  # type: ignore[attr-defined]
    read.close_live_browser = _close_live_browser  # type: ignore[attr-defined]

    return (
        ApplicationServiceBinding(
            "canvases.manage", manage, lambda: status("canvases.manage")
        ),
        ApplicationServiceBinding(
            "canvases.read", read, lambda: status("canvases.read")
        ),
    )


def close_canvas_live_browser(
    bindings: Iterable[ApplicationServiceBinding],
) -> dict[str, Any]:
    """Close any live browser host lazily opened by Canvas service bindings."""
    for binding in bindings:
        closer = getattr(binding.handler, "close_live_browser", None)
        if callable(closer):
            return closer()
    return {"closed": True, "clean": True}


@dataclass
class CanvasLiveBrowserShutdownParticipant:
    bindings: tuple[ApplicationServiceBinding, ...]
    participant_id: str = "canvas-live-browser"

    def stop(self) -> dict[str, Any]:
        return close_canvas_live_browser(self.bindings)


__all__ = [
    "CanvasLiveBrowserShutdownParticipant",
    "build_canvas_application_service_bindings",
    "close_canvas_live_browser",
]
