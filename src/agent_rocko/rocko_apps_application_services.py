"""Application-service bindings for Rocko Apps v1 (apps.read and apps.actions)."""
from __future__ import annotations

from typing import Any, Mapping

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .model_read_bounds import MODEL_READ_BOUNDS, bounded_read, take_bound_fields
from .rocko_apps_contracts import RockoAppError
from .rocko_apps_host import RockoAppsHost

_HOST_UNAVAILABLE_REASON = "Rocko Apps host is not enabled in this runtime"

APPS_ACTION_NAMES = frozenset(
    {
        "preflight",
        "install_preview",
        "install",
        "update",
        "scaffold",
        "wrap_github",
        "enable",
        "disable",
        "remove",
        "invoke",
        "start_job",
        "cancel_job",
        "promote_artifact",
        "search_github",
        "publish_preview",
        "publish",
    }
)


def _require_fields(
    payload: Mapping[str, Any],
    *,
    required: set[str],
    optional: set[str] = set(),
) -> None:
    if not isinstance(payload, Mapping):
        raise RockoAppError("apps.invalid_request", "request must be an object", status=400)
    fields = set(payload)
    missing = sorted(required - fields)
    unexpected = sorted(fields - (required | optional))
    if missing or unexpected:
        parts: list[str] = []
        if missing:
            parts.append(f"missing required fields: {', '.join(missing)}")
        if unexpected:
            parts.append(f"unsupported fields: {', '.join(unexpected)}")
        raise RockoAppError(
            "apps.invalid_request",
            f"request fields are invalid ({'; '.join(parts)})",
            status=400,
        )


def _is_local_first_party_ui(context: ApplicationServiceContext) -> bool:
    principal = context.principal
    return (
        bool(principal.authenticated)
        and not principal.remote
        and principal.transport == "http"
        and principal.principal_id.startswith("first-party-ui:")
        and context.mediated_workload_id is None
    )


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


def _optional_arguments_mapping(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    raw_args = payload.get("arguments")
    if raw_args is None:
        return {}
    if not isinstance(raw_args, Mapping):
        raise RockoAppError("apps.invalid_request", "arguments must be a JSON object", status=400)
    return raw_args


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
            if not isinstance(payload, Mapping):
                raise RockoAppError("apps.invalid_request", "request must be an object")
            action = str(payload.get("action") or "").strip()
            app_id = payload.get("app_id")
            if action == "jobs":
                _require_fields(payload, required={"action", "app_id"}, optional={"limit"})
                if not app_id:
                    raise RockoAppError("apps.invalid_request", "app_id is required for action=jobs")
                return host.list_jobs(
                    app_id=str(app_id),
                    limit=_optional_int(payload.get("limit"), "limit") or 25,
                )
            if action == "job":
                _require_fields(payload, required={"action", "app_id", "job_id"})
                job_id = str(payload.get("job_id") or "").strip()
                if not app_id or not job_id:
                    raise RockoAppError("apps.invalid_request", "app_id and job_id are required for action=job")
                return host.get_job(app_id=str(app_id), job_id=job_id)
            if action == "bundled":
                _require_fields(payload, required={"action"})
                return {"bundled_apps": host.list_bundled_apps()}
            if action:
                raise RockoAppError("apps.invalid_request", f"Unsupported apps.read action: {action!r}")
            if app_id:
                _require_fields(payload, required=set(), optional={"action", "app_id", "since_revision"})
                since_rev = _optional_int(payload.get("since_revision"), "since_revision")
                return host.get_app(str(app_id), since_revision=since_rev)
            stripped, bound_request = take_bound_fields(payload)
            _require_fields(stripped, required=set(), optional={"action", "app_id", "since_revision"})
            listed = host.list_apps()
            if context.principal.remote:
                listed = {k: v for k, v in listed.items() if k != "apps_root"}
            model_read = context.mediated_workload_id is not None
            try:
                return bounded_read(
                    MODEL_READ_BOUNDS[("apps.read", None)],
                    listed,
                    bound_request,
                    model_read=model_read,
                )
            except LookupError as exc:
                raise RockoAppError("apps.not_found", str(exc), status=404) from None
            except ValueError as exc:
                raise RockoAppError("apps.invalid_request", str(exc), status=400) from None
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
            if not isinstance(payload, Mapping):
                raise RockoAppError("apps.invalid_request", "request must be an object")
            action = payload.get("action")
            if not isinstance(action, str) or action not in APPS_ACTION_NAMES:
                raise RockoAppError("apps.action_unsupported", f"Unsupported apps action: {action!r}")
            principal_id = str(context.principal.principal_id or "local")

            if action in {"preflight", "install_preview"}:
                _require_fields(
                    payload,
                    required={"action"},
                    optional={
                        "source_kind",
                        "bundled_app_id",
                        "local_path",
                        "repo_url",
                        "source",
                        "ref",
                    },
                )
                source_kind = str(payload.get("source_kind") or "").strip()
                if not source_kind:
                    if payload.get("bundled_app_id"):
                        source_kind = "bundled"
                    elif payload.get("local_path"):
                        source_kind = "local"
                    else:
                        source_kind = "github"
                if (source_kind == "local" or payload.get("local_path")) and not _is_local_first_party_ui(context):
                    raise RockoAppError(
                        "apps.forbidden",
                        "Local filesystem app staging requires the local first-party UI",
                        status=403,
                    )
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
                _require_fields(
                    payload,
                    required={"action"},
                    optional={"plan_id", "bundled_app_id", "install_packages"},
                )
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
                _require_fields(
                    payload,
                    required={"action", "plan_id"},
                    optional={"install_packages"},
                )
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
                _require_fields(
                    payload,
                    required={"action", "app_id"},
                    optional={
                        "name",
                        "description",
                        "tier",
                        "uses_rocko_components",
                        "python_requirements",
                        "isolate_from_shared",
                    },
                )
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
                _require_fields(
                    payload,
                    required={"action", "app_id", "repo_url"},
                    optional={
                        "name",
                        "upstream_commit",
                        "isolate_from_shared",
                        "python_requirements",
                    },
                )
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
                _require_fields(
                    payload,
                    required={"action", "app_id"},
                    optional={"enabled", "expected_revision"},
                )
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
                _require_fields(
                    payload,
                    required={"action", "app_id"},
                    optional={"expected_revision", "keep_data"},
                )
                return host.remove(
                    app_id=str(payload.get("app_id") or ""),
                    expected_revision=_optional_int(
                        payload.get("expected_revision"), "expected_revision"
                    ),
                    keep_data=_strict_bool(payload.get("keep_data"), "keep_data", default=False),
                )

            if action == "invoke":
                _require_fields(
                    payload,
                    required={"action", "app_id", "tool"},
                    optional={"arguments", "expected_revision"},
                )
                return host.invoke(
                    app_id=str(payload.get("app_id") or ""),
                    tool=str(payload.get("tool") or ""),
                    arguments=_optional_arguments_mapping(payload),
                    actor=_actor_from_context(context),
                    expected_revision=_optional_int(
                        payload.get("expected_revision"), "expected_revision"
                    ),
                )

            if action == "start_job":
                _require_fields(
                    payload,
                    required={"action", "app_id", "tool"},
                    optional={"arguments", "timeout_seconds", "gpu_device", "gpu_vram_mb"},
                )
                raw_timeout = payload.get("timeout_seconds")
                timeout_s = float(raw_timeout) if raw_timeout not in (None, "") else None
                return host.start_job(
                    app_id=str(payload.get("app_id") or ""),
                    tool=str(payload.get("tool") or ""),
                    arguments=_optional_arguments_mapping(payload),
                    actor=_actor_from_context(context),
                    timeout_seconds=timeout_s,
                    gpu_device=(
                        str(payload["gpu_device"]) if payload.get("gpu_device") else None
                    ),
                    gpu_vram_mb=_optional_int(payload.get("gpu_vram_mb"), "gpu_vram_mb"),
                )

            if action == "cancel_job":
                _require_fields(payload, required={"action", "app_id", "job_id"})
                return host.cancel_job(
                    app_id=str(payload.get("app_id") or ""),
                    job_id=str(payload.get("job_id") or ""),
                )

            if action == "promote_artifact":
                _require_fields(
                    payload,
                    required={"action", "app_id", "relative_path"},
                    optional={"media_type", "title", "description", "operation_id"},
                )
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
                _require_fields(
                    payload,
                    required={"action"},
                    optional={"query", "topic", "page", "limit"},
                )
                return host.search_github_apps(
                    query=str(payload.get("query") or ""),
                    topic=str(payload.get("topic") or "agent-rocko-app"),
                    page=_optional_int(payload.get("page"), "page") or 1,
                    limit=_optional_int(payload.get("limit"), "limit") or 20,
                )

            if action == "publish_preview":
                _require_fields(
                    payload,
                    required={"action", "app_id"},
                    optional={"repo_name", "description", "visibility"},
                )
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
                _require_fields(
                    payload,
                    required={"action", "app_id"},
                    optional={"repo_name", "description", "visibility"},
                )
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
        ApplicationServiceBinding(
            "apps.actions",
            actions,
            lambda: status("apps.actions"),
            actions=APPS_ACTION_NAMES,
        ),
    )


__all__ = ["APPS_ACTION_NAMES", "build_rocko_apps_application_service_bindings"]
