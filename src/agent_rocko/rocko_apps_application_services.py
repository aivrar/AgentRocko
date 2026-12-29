"""Application-service bindings for Rocko Apps v1 (apps.read and apps.actions)."""
from __future__ import annotations

from typing import Any, Mapping

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .rocko_apps_contracts import RockoAppError
from .rocko_apps_host import RockoAppsHost

_HOST_UNAVAILABLE_REASON = "Rocko Apps host is not enabled in this runtime"


def _translate(exc: Exception) -> ApplicationServiceError:
    if isinstance(exc, ApplicationServiceError):
        return exc
    if isinstance(exc, RockoAppError):
        return ApplicationServiceError(
            exc.code,
            exc.message,
            status=exc.status,
        )
    if isinstance(exc, (ValueError, TypeError)):
        return ApplicationServiceError(
            "apps.invalid_request", str(exc) or "Rocko Apps request failed", status=400
        )
    raise exc


def _strict_bool(value: Any, field: str, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise RockoAppError("apps.invalid_request", f"{field} must be a boolean")


def _actor_from_context(context: ApplicationServiceContext) -> dict[str, str]:
    pid = str(context.principal.principal_id or "local")
    if pid.startswith("capsule/"):
        cap_id = pid.split("/", 1)[1]
        label = "Rocko" if cap_id == "rocko" else cap_id
        return {"kind": "agent", "id": cap_id, "label": label}
    if context.mediated_workload_id:
        return {
            "kind": "agent",
            "id": str(context.mediated_workload_id),
            "label": str(context.mediated_workload_id),
        }
    return {"kind": "human", "id": pid, "label": "You"}


def _optional_int(value: Any, field: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise RockoAppError("apps.invalid_request", f"{field} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise RockoAppError("apps.invalid_request", f"{field} must be an integer") from exc


def build_rocko_apps_application_service_bindings(
    host: RockoAppsHost | None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Return (apps.read, apps.actions) bindings routed identically for Canvas and agents."""

    def read(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if host is None:
            raise ApplicationServiceError(
                "apps.unavailable", _HOST_UNAVAILABLE_REASON, status=503
            )
        try:
            action = str(payload.get("action") or "").strip()
            app_id = payload.get("app_id")
            if action == "jobs":
                if not app_id:
                    raise RockoAppError("apps.invalid_request", "app_id is required for action=jobs")
                return host.list_jobs(
                    app_id=str(app_id),
                    limit=_optional_int(payload.get("limit"), "limit") or 25,
                )
            if action == "job":
                job_id = str(payload.get("job_id") or "").strip()
                if not app_id or not job_id:
                    raise RockoAppError("apps.invalid_request", "app_id and job_id are required for action=job")
                return host.get_job(app_id=str(app_id), job_id=job_id)
            if app_id:
                since_rev = _optional_int(payload.get("since_revision"), "since_revision")
                return host.get_app(str(app_id), since_revision=since_rev)
            if action == "bundled":
                return {"bundled_apps": host.list_bundled_apps()}
            return host.list_apps()
        except Exception as exc:
            raise _translate(exc) from None

    def actions(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if host is None:
            raise ApplicationServiceError(
                "apps.unavailable", _HOST_UNAVAILABLE_REASON, status=503
            )
        try:
            action = str(payload.get("action") or "").strip()
            principal_id = str(context.principal.principal_id or "local")

            if action in {"preflight", "install_preview"}:
                source_kind = str(payload.get("source_kind") or "").strip()
                if not source_kind:
                    if payload.get("bundled_app_id"):
                        source_kind = "bundled"
                    elif payload.get("local_path"):
                        source_kind = "local"
                    else:
                        source_kind = "github"
                return host.preflight(
                    source_kind=source_kind,
                    principal_id=principal_id,
                    bundled_app_id=(
                        str(payload["bundled_app_id"])
                        if payload.get("bundled_app_id")
                        else None
                    ),
                    local_path=(
                        str(payload["local_path"]) if payload.get("local_path") else None
                    ),
                    repo_url=(
                        str(payload.get("repo_url") or payload.get("source") or "")
                        or None
                    ),
                    ref=(str(payload["ref"]) if payload.get("ref") else None),
                )

            if action == "install":
                plan_id = str(payload.get("plan_id") or "").strip()
                if not plan_id and payload.get("bundled_app_id"):
                    plan = host.preflight(
                        source_kind="bundled",
                        bundled_app_id=str(payload["bundled_app_id"]),
                        principal_id=principal_id,
                    )
                    plan_id = plan["plan_id"]
                if not plan_id:
                    raise RockoAppError(
                        "apps.invalid_request",
                        "plan_id is required; run preflight before install",
                    )
                return host.install(
                    plan_id=plan_id,
                    principal_id=principal_id,
                    install_packages=_strict_bool(
                        payload.get("install_packages"), "install_packages", default=True
                    ),
                )

            if action == "update":
                plan_id = str(payload.get("plan_id") or "").strip()
                if not plan_id:
                    raise RockoAppError(
                        "apps.invalid_request",
                        "plan_id is required; run preflight before update",
                    )
                return host.update(
                    plan_id=plan_id,
                    principal_id=principal_id,
                    install_packages=_strict_bool(
                        payload.get("install_packages"), "install_packages", default=True
                    ),
                )

            if action == "scaffold":
                return host.scaffold_app(
                    app_id=str(payload.get("app_id") or ""),
                    name=str(payload.get("name") or ""),
                    description=str(payload.get("description") or "A custom Rocko App."),
                    tier=int(payload.get("tier", 0)),
                    uses_rocko_components=list(payload.get("uses_rocko_components") or []),
                    python_requirements=list(payload.get("python_requirements") or []),
                    isolate_from_shared=_strict_bool(
                        payload.get("isolate_from_shared"), "isolate_from_shared", default=False
                    ),
                    principal_id=principal_id,
                )

            if action == "wrap_github":
                return host.wrap_github_repo(
                    app_id=str(payload.get("app_id") or ""),
                    name=str(payload.get("name") or ""),
                    repo_url=str(payload.get("repo_url") or ""),
                    upstream_commit=(
                        str(payload["upstream_commit"])
                        if payload.get("upstream_commit")
                        else None
                    ),
                    isolate_from_shared=_strict_bool(
                        payload.get("isolate_from_shared"), "isolate_from_shared", default=True
                    ),
                    python_requirements=list(payload.get("python_requirements") or []),
                    principal_id=principal_id,
                )

            if action in ("enable", "disable"):
                default_enabled = action == "enable"
                return host.enable(
                    app_id=str(payload.get("app_id") or ""),
                    enabled=_strict_bool(
                        payload.get("enabled"), "enabled", default=default_enabled
                    ),
                    expected_revision=_optional_int(
                        payload.get("expected_revision"), "expected_revision"
                    ),
                )

            if action == "remove":
                return host.remove(
                    app_id=str(payload.get("app_id") or ""),
                    expected_revision=_optional_int(
                        payload.get("expected_revision"), "expected_revision"
                    ),
                    keep_data=_strict_bool(payload.get("keep_data"), "keep_data", default=False),
                )

            if action == "invoke":
                return host.invoke(
                    app_id=str(payload.get("app_id") or ""),
                    tool=str(payload.get("tool") or ""),
                    arguments=payload.get("arguments")
                    if isinstance(payload.get("arguments"), Mapping)
                    else {},
                    actor=_actor_from_context(context),
                    expected_revision=_optional_int(
                        payload.get("expected_revision"), "expected_revision"
                    ),
                )

            if action == "start_job":
                raw_timeout = payload.get("timeout_seconds")
                timeout_s = float(raw_timeout) if raw_timeout not in (None, "") else None
                return host.start_job(
                    app_id=str(payload.get("app_id") or ""),
                    tool=str(payload.get("tool") or ""),
                    arguments=payload.get("arguments")
                    if isinstance(payload.get("arguments"), Mapping)
                    else {},
                    actor=_actor_from_context(context),
                    timeout_seconds=timeout_s,
                    gpu_device=(
                        str(payload["gpu_device"]) if payload.get("gpu_device") else None
                    ),
                    gpu_vram_mb=_optional_int(payload.get("gpu_vram_mb"), "gpu_vram_mb"),
                )

            if action == "cancel_job":
                return host.cancel_job(
                    app_id=str(payload.get("app_id") or ""),
                    job_id=str(payload.get("job_id") or ""),
                )

            if action == "promote_artifact":
                raw_rel = payload.get("relative_path")
                return host.promote_artifact(
                    app_id=str(payload.get("app_id") or ""),
                    relative_path="" if raw_rel is None else raw_rel,
                    media_type=payload.get("media_type"),
                    title=payload.get("title"),
                    description=payload.get("description"),
                    operation_id=payload.get("operation_id"),
                    actor=_actor_from_context(context),
                )

            if action == "search_github":
                return host.search_github_apps(
                    query=str(payload.get("query") or ""),
                    topic=str(payload.get("topic") or "agent-rocko-app"),
                    page=_optional_int(payload.get("page"), "page") or 1,
                    limit=_optional_int(payload.get("limit"), "limit") or 20,
                )

            if action == "publish_preview":
                return host.publish_preview(
                    app_id=str(payload.get("app_id") or ""),
                    repo_name=(
                        str(payload["repo_name"]) if payload.get("repo_name") else None
                    ),
                    description=(
                        str(payload["description"])
                        if payload.get("description") is not None
                        else None
                    ),
                    visibility=str(payload.get("visibility") or "private"),
                )

            if action == "publish":
                return host.publish(
                    app_id=str(payload.get("app_id") or ""),
                    repo_name=(
                        str(payload["repo_name"]) if payload.get("repo_name") else None
                    ),
                    description=(
                        str(payload["description"])
                        if payload.get("description") is not None
                        else None
                    ),
                    visibility=str(payload.get("visibility") or "private"),
                )

            raise RockoAppError("apps.invalid_request", f"Unsupported apps action: {action!r}")
        except Exception as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if host is None:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "degraded",
                "blocked",
                False,
                reason=_HOST_UNAVAILABLE_REASON,
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
            reason="Rocko Apps v1 host is ready",
        )

    return (
        ApplicationServiceBinding("apps.read", read, lambda: status("apps.read")),
        ApplicationServiceBinding("apps.actions", actions, lambda: status("apps.actions")),
    )


__all__ = ["build_rocko_apps_application_service_bindings"]
