"""Unified application-service bindings for headless ComfyUI capabilities."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import inspect
import json
import logging
import sqlite3
import time
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .comfy_api import ComfyApiError, ComfyWorkflowValidationError
from .comfy_bridge import bridge_workflow_nodes
from .comfy_model_bindings import ComfyModelBindings
from .comfy_requirements import workflow_requirements
from .comfy_templates import ComfyTemplateCatalog
from .product_source import resolve_product_source_root
from .comfy_start_options import startup_catalog
from .model_hub import ModelHubError
from .comfy_symbolic_compiler import ComfyPlanCompilationError
from .comfy_workflow_catalog import (
    ComfyWorkflowCatalog,
    ComfyWorkflowCatalogConflict,
    ComfyWorkflowCatalogError,
)
from .comfy_workflow_parameters import (
    ComfyWorkflowParameterCancelled,
    ComfyWorkflowParameterConflict,
    materialize_comfy_catalog_workflow,
)
from .comfy_workflow_runtime import (
    ComfyWorkflowConflict,
    ComfyWorkflowRuntime,
    ComfyWorkflowRuntimeError,
)
from .comfy_private_supervisor import (
    COMFY_DEFAULT_PORT_MAX,
    COMFY_DEFAULT_PORT_MIN,
    COMFY_VRAM_MODES,
    COMFY_PRECISIONS,
    COMFY_PREVIEW_METHODS,
    ComfyAdmissionRefused,
    ComfyLaunchConfiguration,
    ComfyInstanceUnknownError,
    ComfySupervisorDirectory,
    ComfySupervisorError,
    check_launch_shape,
    choose_comfy_gpu,
    comfy_gpu_choices,
    no_gpu_words,
    shared_comfy_vram_reserve,
)
from .product_operation_contracts import normalize_product_idempotency_key
from .log_failure_note import note_failure


def _text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value:
        raise ApplicationServiceError("comfy.invalid_request", f"{field} is required")
    return value


def _idempotency_key(payload: Mapping[str, Any]) -> str:
    try:
        return normalize_product_idempotency_key(payload.get("idempotency_key"))
    except ValueError as exc:
        raise ApplicationServiceError(
            "comfy.invalid_request",
            "idempotency_key must be bounded control-free text",
        ) from exc


def _optional_text(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is not None and (not isinstance(value, str) or not value):
        raise ApplicationServiceError(
            "comfy.invalid_request", f"{field} must be non-empty text or null"
        )
    return value


def _boolean(payload: Mapping[str, Any], field: str, default: bool) -> bool:
    value = payload.get(field, default)
    if not isinstance(value, bool):
        raise ApplicationServiceError(
            "comfy.invalid_request", f"{field} must be boolean"
        )
    return value


def _integer(
    payload: Mapping[str, Any], field: str, default: int, *, minimum: int, maximum: int
) -> int:
    value = payload.get(field, default)
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ApplicationServiceError(
                "comfy.invalid_request", f"{field} must be an integer"
            ) from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "comfy.invalid_request", f"{field} is outside its allowed range"
        )
    return value


def _operation_ids(payload: Mapping[str, Any]) -> tuple[str, ...]:
    identities = payload.get("operation_ids")
    if (not isinstance(identities, (list, tuple)) or not 1 <= len(identities) <= 25
            or any(not isinstance(item, str) or not item for item in identities)
            or len(set(identities)) != len(identities)):
        raise ApplicationServiceError("comfy.invalid_request", "Choose 1 to 25 distinct Comfy operation IDs")
    return tuple(identities)


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    if set(payload) - allowed:
        raise ApplicationServiceError(
            "comfy.invalid_request", "Comfy request contains unsupported fields. "
            "Supported fields for this action: " + ", ".join(sorted(allowed))
        )


def _ensure_context_active(context: ApplicationServiceContext) -> None:
    if context.deadline_expired():
        raise ApplicationServiceError(
            "comfy.deadline_exceeded",
            "Comfy workflow request deadline expired",
            status=408,
        )
    if context.cancelled():
        raise ApplicationServiceError(
            "comfy.cancelled",
            "Comfy workflow request was cancelled",
            status=409,
        )


_HOST_FAILURE_LOG = logging.getLogger(__name__ + ".host_failure")


def _private_failure(error, context, *, step="dispatch", started_ns=None):
    """Private bounded evidence only; never serialize the exception or payload."""
    from .model_http_control import HTTPExecutionStopped
    classes = {sqlite3.OperationalError: "sqlite_operational", sqlite3.DatabaseError: "sqlite_database",
               TimeoutError: "timeout", OSError: "os_error", RuntimeError: "runtime_error",
               ComfyApiError: "comfy_api", ComfyWorkflowRuntimeError: "comfy_runtime",
               HTTPExecutionStopped: "http_stopped"}
    try:
        now = time.monotonic_ns()
        value = {"cause": classes.get(type(error), "unknown"),
                 "request_sha256": hashlib.sha256(context.request_id.encode()).hexdigest() if context else None,
                 "step": step if step in {"dispatch", "wait_validation", "wait_ownership", "wait_runtime", "wait_final_context"} else "dispatch",
                 "dispatch_elapsed_ns": min(max(now-started_ns, 0), 86400_000_000_000) if started_ns is not None else None,
                 "deadline_expired_at_translation": context.deadline_expired(now_ns=now) if context else None}
        _HOST_FAILURE_LOG.warning("comfy.host_failure %s", json.dumps(value, sort_keys=True, separators=(",", ":")))
    except Exception:
        # Diagnostics must never replace the original public failure.
        pass


def _translate(error: BaseException, context=None, *, step="dispatch", started_ns=None) -> ApplicationServiceError:
    if isinstance(error, KeyError):
        return ApplicationServiceError(
            "comfy.operation_not_found",
            "Comfy operation or reusable workflow was not found",
            status=404,
        )
    if isinstance(error, ComfyWorkflowCatalogConflict):
        return ApplicationServiceError("comfy.conflict", str(error), status=409)
    if isinstance(error, ComfyWorkflowParameterConflict):
        return ApplicationServiceError("comfy.conflict", str(error), status=409)
    if isinstance(error, ComfyWorkflowParameterCancelled):
        return ApplicationServiceError("comfy.cancelled", str(error), status=409)
    if isinstance(error, ComfySupervisorError):
        return ApplicationServiceError("comfy.placement_unavailable", str(error), status=409)
    if isinstance(error, ComfyWorkflowConflict):
        return ApplicationServiceError("comfy.conflict", str(error), status=409)
    if isinstance(error, ComfyWorkflowValidationError):
        return ApplicationServiceError("comfy.workflow_invalid", str(error), status=400)
    if isinstance(error, ComfyPlanCompilationError):
        return ApplicationServiceError(
            "comfy.plan_invalid",
            str(error) + ": " + "; ".join(error.errors[:16]),
            status=400,
            diagnostic_cause=error,  # imgfix6 (C): its type, frames and error count for the row; no message.
        )
    if isinstance(error, ComfyApiError):
        return ApplicationServiceError("comfy.upstream_failed", str(error), status=502)
    if isinstance(error, (TypeError, ValueError)):
        # imgfix6 (C): the registry row gets the error's type and frames (message omitted), never its words.
        return ApplicationServiceError("comfy.invalid_request", str(error), status=400, diagnostic_cause=error)
    if isinstance(error, ModelHubError):
        return ApplicationServiceError("comfy.model_unavailable", str(error), status=409)
    if isinstance(error, ComfyWorkflowRuntimeError):
        return ApplicationServiceError("comfy.runtime_failed", str(error), status=500)
    if isinstance(error, ComfyWorkflowCatalogError):
        return ApplicationServiceError("comfy.catalog_failed", str(error), status=500)
    from .component_transaction import ComponentExecutionLockBusy
    if isinstance(error, ComponentExecutionLockBusy):
        return ApplicationServiceError(
            "comfy.conflict",
            "ComfyUI runtime verification or startup is already in progress; try again once it completes",
            status=409,
        )
    from .model_http_control import HTTPExecutionStopped
    if isinstance(error, HTTPExecutionStopped):
        if error.reason == "timeout":
            return ApplicationServiceError("comfy.deadline_exceeded", "Comfy workflow request deadline expired", status=408)
        return ApplicationServiceError("comfy.cancelled", "Comfy workflow request was cancelled", status=409)
    note_failure("comfy.request_failed_unexpectedly",
                 "A Comfy request failed in a way AR did not expect; the person is told only that processing failed.",
                 component="comfy_application_services", error=error, code="comfy.internal_failure",
                 correlation={"request_id": getattr(context, "request_id", None)})
    _private_failure(error, context, step=step, started_ns=started_ns)
    return ApplicationServiceError(
        "comfy.internal_failure", "Comfy workflow processing failed", status=500
    )


def _probe_seedvr2_instance(runtime: ComfyWorkflowRuntime, requested_instance_id: str | None) -> dict[str, Any]:
    """Read-only probe for SeedVR2 custom nodes and local weights on a running ComfyUI instance."""
    try:
        instances = list(runtime.list_instances())
    except Exception:
        instances = []
    chosen = None
    if requested_instance_id:
        for item in instances:
            if getattr(item, "instance_id", None) == requested_instance_id:
                chosen = item
                break
    elif instances:
        chosen = instances[0]
    if chosen is None:
        return {"available": False, "instance_id": requested_instance_id, "nodes": (), "weights": ()}
    chosen_id = getattr(chosen, "instance_id", requested_instance_id)
    found_nodes: list[str] = []
    try:
        search = runtime.search_nodes(
            instance_id=chosen_id,
            query="SeedVR2",
            exact=False,
            include_schema=False,
            limit=50,
        )
        for row in (search.get("nodes") or search.get("matches") or ()):
            if isinstance(row, Mapping):
                name = row.get("class_type") or row.get("name") or row.get("id")
                if isinstance(name, str):
                    found_nodes.append(name)
            elif isinstance(row, str):
                found_nodes.append(row)
    except Exception:
        found_nodes = []
    found_weights: list[str] = []
    for folder in ("SEEDVR2", "seedvr2", "diffusion_models", "vae"):
        try:
            res = runtime.search_models(instance_id=chosen_id, folder=folder, query="", limit=100)
            for row in (res.get("models") or res.get("matches") or ()):
                if isinstance(row, Mapping):
                    mname = row.get("name") or row.get("filename") or row.get("path")
                    if isinstance(mname, str):
                        found_weights.append(mname)
                elif isinstance(row, str):
                    found_weights.append(row)
        except Exception:
            continue
    return {
        "available": True,
        "instance_id": chosen_id,
        "nodes": tuple(dict.fromkeys(found_nodes)),
        "weights": tuple(dict.fromkeys(found_weights)),
    }


# The actions workflows() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
COMFY_WORKFLOW_ACTIONS = frozenset({
    "analyze", "cancel", "cancel_batch", "catalog_delete", "catalog_events", "catalog_get", "catalog_list",
    "catalog_materialize", "catalog_save", "catalog_search", "clear_pending", "compile", "events",
    "forget_history", "free_memory", "history", "placement", "preview", "queue", "requirements",
    "seedvr2_plan", "status", "submit", "template_get", "template_list", "wait",
})


# The actions manage() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
COMFY_MANAGE_ACTIONS = frozenset({
    "discover", "extension_cancel", "extension_dependencies", "extension_discard", "extension_install",
    "extension_install_review", "extension_job", "extension_jobs", "extension_lifecycle_apply",
    "extension_lifecycle_review", "extension_prepare", "extension_publications", "extension_recover",
    "extension_result", "extension_review", "extension_rollback", "extension_rollback_review", "extension_search",
    "extension_snapshot_discard", "extension_snapshot_review", "extension_toggle", "extension_verify",
    "extensions", "instances", "model_assets", "model_bind", "model_catalog_search", "model_search",
    "model_unbind", "node_search", "start", "start_options", "stop", "stop_all", "supervisor_status",
})


def build_comfy_application_service_bindings(
    runtime: ComfyWorkflowRuntime,
    *,
    supervisors: ComfySupervisorDirectory | None = None,
    catalog: ComfyWorkflowCatalog | None = None,
    model_bindings: ComfyModelBindings | None = None,
    templates: ComfyTemplateCatalog | None = None,
    fabric=None,
    completion_delivery=None,
    browser=None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind the reviewed Comfy surface without exposing a generic proxy."""

    if not isinstance(runtime, ComfyWorkflowRuntime):
        raise TypeError("runtime must be ComfyWorkflowRuntime")
    if supervisors is not None and not isinstance(
        supervisors, ComfySupervisorDirectory
    ):
        raise TypeError("supervisors must be ComfySupervisorDirectory or null")
    if catalog is not None and not isinstance(catalog, ComfyWorkflowCatalog):
        raise TypeError("catalog must be ComfyWorkflowCatalog or null")
    if model_bindings is not None and not isinstance(model_bindings, ComfyModelBindings):
        raise TypeError('model_bindings must be ComfyModelBindings or null')
    if supervisors is not None and model_bindings is not None:
        supervisors.configure_model_bindings(model_bindings)
    if fabric is not None and model_bindings is not None:
        fabric.comfy_model_binding_preview = model_bindings.permits_automatic

    def _broker():
        # gpufix1: AR's broker, for what it holds on each card (None without the supervisors).
        return None if supervisors is None else supervisors.resource_broker

    def job_owner(context, operation_id, *, control=False):
        owner = runtime.operation_owner(operation_id)
        actor = context.principal.principal_id
        if actor == owner:
            return owner
        if (fabric is not None and context.principal.authenticated and not actor.startswith('capsule/')
                and owner.startswith('capsule/')):
            permissions = ('read_content', 'control_lifecycle') if control else ('read_content',)
            try:
                if all(fabric.capsule_permission_allowed(principal_id=actor,
                        capsule_id=owner.removeprefix('capsule/'), permission=permission) for permission in permissions):
                    return owner
            except KeyError:
                pass
        raise KeyError('Comfy job is not accessible to this principal')

    def manage(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in COMFY_MANAGE_ACTIONS:
                raise ApplicationServiceError(
                    "comfy.action_unsupported", "Comfy management action is unsupported"
                )
            if action == "extension_verify":
                _fields(payload, {"action", "operation_id", "transaction_id", "instance_id", "node_classes"})
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                from .comfy_extension_verification import verify_extension_nodes
                return verify_extension_nodes(supervisors, _text(payload, "operation_id"),
                    _text(payload, "transaction_id"), _text(payload, "instance_id"), payload.get("node_classes"),
                    check_active=lambda: _ensure_context_active(_context))
            if action in {"extension_install_review", "extension_install", "extension_publications", "extension_recover",
                          "extension_rollback_review", "extension_rollback", "extension_snapshot_review", "extension_snapshot_discard"}:
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                _ensure_context_active(_context)
                publication = supervisors.extension_publication
                if action == "extension_publications":
                    _fields(payload, {"action"})
                    return publication.history()
                if action in {"extension_install_review", "extension_install"}:
                    fields = {"action", "operation_id", "name", "enabled"}
                    if action == "extension_install":
                        fields.update({"expected_sha256", "confirmed"})
                    _fields(payload, fields)
                    arguments = {"enabled": _boolean(payload, "enabled", False),
                                 "check_active": lambda: _ensure_context_active(_context)}
                    if action == "extension_install":
                        arguments.update(expected_sha256=_text(payload, "expected_sha256"), confirmed=_boolean(payload, "confirmed", False))
                    return supervisors.publish_extension(_text(payload, "operation_id"), _text(payload, "name"), **arguments)
                fields = {"action", "transaction_id"}
                if action == "extension_recover":
                    fields.add("confirmed")
                elif action in {"extension_rollback", "extension_snapshot_discard"}:
                    fields.update({"expected_sha256", "confirmed"})
                _fields(payload, fields)
                transaction_id = _text(payload, "transaction_id")
                arguments = {"check_active": lambda: _ensure_context_active(_context)}
                if action in {"extension_rollback_review", "extension_snapshot_review"}:
                    return (publication.rollback_review if action == "extension_rollback_review" else publication.discard_review)(transaction_id, **arguments)
                with supervisors.extension_change(recovery=action == "extension_recover"):
                    if action == "extension_recover":
                        return publication.recover(transaction_id=transaction_id, confirmed=_boolean(payload, "confirmed", False))
                    return (publication.rollback if action == "extension_rollback" else publication.discard)(transaction_id,
                        expected_sha256=_text(payload, "expected_sha256"), confirmed=_boolean(payload, "confirmed", False), **arguments)
            if action in {"extension_prepare", "extension_jobs", "extension_job", "extension_result", "extension_cancel", "extension_discard"}:
                if supervisors is None or supervisors.extension_jobs is None:
                    raise ComfySupervisorError("Extension preparation authority is unavailable")
                _ensure_context_active(_context)
                jobs = supervisors.extension_jobs
                if action == "extension_prepare":
                    _fields(payload, {"action", "repository", "ref", "extras", "expected_nodes", "package_name", "idempotency_key"})
                    return jobs.submit(_text(payload, "repository"), ref=_optional_text(payload, "ref"),
                        extras=payload.get("extras", []), idempotency_key=_idempotency_key(payload),
                        expected_nodes=payload.get("expected_nodes", []),
                        package_name=_optional_text(payload, "package_name"),
                        owner_id=_context.principal.principal_id)
                if action == "extension_jobs":
                    _fields(payload, {"action"})
                    return jobs.list()
                _fields(payload, {"action", "operation_id", "removal_token"} if action == "extension_discard" else {"action", "operation_id"})
                operation_id = _text(payload, "operation_id")
                if action == "extension_discard":
                    return jobs.remove(operation_id, removal_token=_text(payload, "removal_token"))
                return {"extension_job": jobs.status, "extension_result": jobs.result,
                        "extension_cancel": jobs.cancel}[action](operation_id)
            if action == "extension_dependencies":
                _fields(payload, {"action", "name", "extras"})
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                return supervisors.inspect_extension_dependencies(
                    _text(payload, "name"), extras=payload.get("extras", []),
                    check_active=lambda: _ensure_context_active(_context))
            if action == "model_catalog_search":
                _fields(payload, {"action", "query", "category", "refresh", "limit", "offset"})
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                return supervisors.model_catalog.search(_text(payload, "query"), category=_optional_text(payload, "category"),
                    refresh=_boolean(payload, "refresh", False), limit=_integer(payload, "limit", 20, minimum=1, maximum=50),
                    offset=_integer(payload, "offset", 0, minimum=0, maximum=12000),
                    check_active=lambda: _ensure_context_active(_context))
            if action == "extension_search":
                _fields(payload, {"action", "query", "node_class", "refresh", "limit"})
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                return supervisors.extension_catalog.search(
                    _text(payload, "query"), node_class=_optional_text(payload, "node_class"),
                    refresh=_boolean(payload, "refresh", False),
                    limit=_integer(payload, "limit", 20, minimum=1, maximum=50),
                    check_active=lambda: _ensure_context_active(_context))
            if action in {"extension_lifecycle_review", "extension_lifecycle_apply"}:
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                fields = {"action", "name", "operation"}
                if action == "extension_lifecycle_apply":
                    fields.update({"expected_sha256", "confirmed"})
                _fields(payload, fields)
                _ensure_context_active(_context)
                arguments = {"check_active": lambda: _ensure_context_active(_context)}
                if action == "extension_lifecycle_apply":
                    arguments.update(expected_sha256=_text(payload, "expected_sha256"),
                                     confirmed=_boolean(payload, "confirmed", False))
                    return supervisors.change_extension_lifecycle(
                        _text(payload, "name"), _text(payload, "operation"), **arguments)
                return supervisors.review_extension_lifecycle(
                    _text(payload, "name"), _text(payload, "operation"), **arguments)
            if action in {"extensions", "extension_review", "extension_toggle"}:
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                _ensure_context_active(_context)
                if action == "extensions":
                    _fields(payload, {"action"})
                    return supervisors.extension_inventory()
                fields = {"action", "name", "enabled"}
                if action == "extension_toggle":
                    fields.update({"expected_sha256", "confirmed"})
                _fields(payload, fields)
                arguments = {"check_active": lambda: _ensure_context_active(_context)}
                if action == "extension_toggle":
                    arguments.update(expected_sha256=_text(payload, "expected_sha256"),
                                     confirmed=_boolean(payload, "confirmed", False))
                    return supervisors.change_extension(_text(payload, "name"),
                        _boolean(payload, "enabled", True), **arguments)
                return supervisors.review_extension(_text(payload, "name"),
                    _boolean(payload, "enabled", True), **arguments)
            if action in {"model_assets", "model_bind", "model_unbind"}:
                if model_bindings is None:
                    raise ApplicationServiceError("comfy.models_unavailable", "Comfy model bindings are unavailable", status=503)
                _ensure_context_active(_context)
                check_active = lambda: _ensure_context_active(_context)
                if action == "model_assets":
                    _fields(payload, {"action"})
                    return model_bindings.inventory()
                if action == "model_bind":
                    _fields(payload, {"action", "category", "source", "dry_run"})
                    return model_bindings.bind(_text(payload, "category"), payload.get("source"),
                                               dry_run=_boolean(payload, "dry_run", True), check_active=check_active)
                _fields(payload, {"action", "binding_id"})
                if supervisors is None:
                    raise ComfySupervisorError("Comfy supervisor authority is unavailable")
                return supervisors.remove_model_binding(model_bindings, _text(payload, "binding_id"), check_active=check_active)
            if action == "instances":
                _fields(payload, {"action"})
                return {
                    "instances": [item.as_dict() for item in runtime.list_instances()]
                }
            if action == "discover":
                _fields(payload, {"action", "instance_id"})
                return runtime.discover(_optional_text(payload, "instance_id"))
            if action == "node_search":
                _fields(
                    payload,
                    {
                        "action",
                        "instance_id",
                        "query",
                        "exact",
                        "include_schema",
                        "limit",
                    },
                )
                return runtime.search_nodes(
                    instance_id=_text(payload, "instance_id"),
                    query=_text(payload, "query"),
                    exact=_boolean(payload, "exact", False),
                    include_schema=_boolean(payload, "include_schema", False),
                    limit=_integer(payload, "limit", 50, minimum=1, maximum=200),
                )
            if action == "model_search":
                _fields(
                    payload,
                    {"action", "instance_id", "folder", "query", "limit"},
                )
                query = payload.get("query", "")
                if not isinstance(query, str):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "query must be text"
                    )
                return runtime.search_models(
                    instance_id=_text(payload, "instance_id"),
                    folder=_text(payload, "folder"),
                    query=query,
                    limit=_integer(payload, "limit", 100, minimum=1, maximum=200),
                )
            if action == "start_options":
                _fields(payload, {"action"})
                # gpufix1: the cards as they are now, and how a start takes one by itself.
                return {**startup_catalog(), **comfy_gpu_choices(_broker()),
                    # imgfix4 (B): the managed ports a start may name (a port outside is refused with this range).
                    "port_pool": {"first": COMFY_DEFAULT_PORT_MIN, "last": COMFY_DEFAULT_PORT_MAX},
                    "gpu_default_rule": (
                    "A start that leaves out gpu_uuids and vram_budget_mb_by_gpu and is not vram_mode cpu takes "
                    "the card with the most room now (room_mb: free memory, less what AR holds, less 1 GiB); its "
                    "budget is that room and AR's admission still decides. Name gpu_uuids to choose a card."),
                    "configuration_choices": {
                    "vram_mode": list(COMFY_VRAM_MODES),
                    "precision": list(COMFY_PRECISIONS),
                    "preview_method": list(COMFY_PREVIEW_METHODS),
                }, "vram_budget_rule": "Stock Comfy applies one shared reserve to all GPUs. Use compatible unused headroom; dry-run checks the reserve before launch.",
                    "memory_mode_guidance": "Normal is the default GPU memory-management mode. Lowvram/novram can trade speed for less VRAM and place text encoding on CPU. In the installed CLIPLoader, device=cpu forces CPU encoding even in normal mode; device=default lets the engine place it. Prefer default with normal when reviewed free headroom supports the model; use CPU/offload when the budget requires it. Inspect the live node choices and actual device logs. Do not increase resource reservations or change another request's instance to force a faster mode.",
                    "precision_guidance": "Prefer precision=auto (the default) unless a specific model requires an override. Setting precision=fp16 inherits --fp16-vae as well as UNet/text-encoder precision and can produce solid-black or NaN images on SDXL/SDXL-Turbo VAEs; if you need fp16 UNet, keep precision=auto or explicitly set startup_options.vae_precision=fp32."}
            if action == "start":
                _fields(payload, {"action", "configuration", "dry_run"})
                configuration_value = payload.get("configuration")
                if not isinstance(configuration_value, Mapping):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "configuration must be an object"
                    )
                # imgfix4 fix round (1): the shape first (fields, kinds, every entry), so a missing field is never
                # answered by the card choice (no_gpu_free) and a wrong kind is never replaced before it is seen.
                check_launch_shape(configuration_value)
                gpu_taken = {}
                # Fix round (4): an empty gpu_uuids with no budgets is a card left out, not a refusal.
                if (configuration_value.get("gpu_uuids") in (None, [], ())
                        and configuration_value.get("vram_budget_mb_by_gpu") in (None, {})
                        and configuration_value.get("vram_mode", "normal") != "cpu"):
                    saved = getattr(supervisors, "saved_launch", lambda _id: None)(
                        configuration_value.get("instance_id"))
                    if saved is not None and saved.gpu_uuids:
                        # Fix round (2): this instance id is bound to a launch: its card and budget, so a repeat is
                        # the identical request it was, never a second pick that the binding refuses.
                        configuration_value = {**configuration_value, "gpu_uuids": list(saved.gpu_uuids),
                                               "vram_budget_mb_by_gpu": dict(saved.vram_budget_mb_by_gpu)}
                        gpu_taken = {"gpu_taken": {"uuid": saved.gpu_uuids[0],
                                                   "budget_mb": saved.vram_budget_mb_by_gpu.get(saved.gpu_uuids[0]),
                                                   "kept": "this instance's saved launch"}}
                    else:
                        # gpufix1: no card named, not cpu: the card with the most room at this moment.
                        choices = comfy_gpu_choices(_broker())
                        taken = choose_comfy_gpu(choices)
                        if taken is None:
                            raise ApplicationServiceError("comfy.no_gpu_free", no_gpu_words(choices), status=409)
                        configuration_value = {**configuration_value, "gpu_uuids": [taken["uuid"]],
                                               "vram_budget_mb_by_gpu": {taken["uuid"]: taken["room_mb"]}}
                        gpu_taken = {"gpu_taken": {"uuid": taken["uuid"], "name": taken["name"],
                                                   "vram_free_mb": taken["vram_free_mb"],
                                                   "budget_mb": taken["room_mb"]}}
                configuration = ComfyLaunchConfiguration.from_dict(configuration_value)
                dry_run = _boolean(payload, "dry_run", True)
                if dry_run:
                    return {
                        "status": "planned",
                        "configuration": configuration.as_dict(),
                        "loads_weights": False,
                        "starts_process": False,
                        "requires_h2": bool(configuration.gpu_uuids),
                        "reserve_vram_gib": shared_comfy_vram_reserve(configuration),
                        **gpu_taken,
                    }
                if supervisors is None:
                    raise ApplicationServiceError(
                        "comfy.lifecycle_unavailable",
                        "Comfy private supervisor is not composed",
                        status=503,
                    )
                _ensure_context_active(_context)
                cancel_check = lambda: _context.cancelled() or _context.deadline_expired()
                start_params = inspect.signature(supervisors.start).parameters
                if "cancel_check" in start_params or any(
                    param.kind == inspect.Parameter.VAR_KEYWORD
                    for param in start_params.values()
                ):
                    instance = supervisors.start(configuration, cancel_check=cancel_check)
                else:
                    instance = supervisors.start(configuration)
                return {"status": "ready", "instance": instance.as_dict(), **gpu_taken}
            if action == "stop":
                _fields(payload, {"action", "instance_id"})
                if supervisors is None:
                    raise ApplicationServiceError(
                        "comfy.lifecycle_unavailable",
                        "Comfy private supervisor is not composed",
                        status=503,
                    )
                return supervisors.stop(_text(payload, "instance_id"))
            if action == "stop_all":
                _fields(payload, {"action", "confirmation"})
                if payload.get("confirmation") != "stop-all-comfy":
                    raise ApplicationServiceError(
                        "comfy.confirmation_required",
                        "Exact Comfy stop-all confirmation is required",
                        status=409,
                    )
                if supervisors is None:
                    raise ApplicationServiceError(
                        "comfy.lifecycle_unavailable",
                        "Comfy private supervisor is not composed",
                        status=503,
                    )
                return supervisors.stop_all()
            if action == "supervisor_status":
                _fields(payload, {"action", "after_worker_id"})
                cursor = payload.get("after_worker_id")
                if cursor is not None:
                    cursor = _text(payload, "after_worker_id")
                return {
                    "supervisors": [] if supervisors is None else list(supervisors.status()),
                    "worker_inventory": ({"workers": [], "next_worker_id": None,
                                          "has_more": False, "revision": None}
                                         if supervisors is None else
                                         supervisors.worker_inventory(after_worker_id=cursor)),
                }
            raise ApplicationServiceError(
                "comfy.action_unsupported", "Comfy management action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except Exception as exc:
            if _context.deadline_expired() or _context.cancelled():
                from .component_transaction import ComponentDriverError
                from .product_artifacts import ProductArtifactCancellationError
                if isinstance(exc, (ProductArtifactCancellationError, ComponentDriverError)):
                    _ensure_context_active(_context)
            if isinstance(exc, ComfyInstanceUnknownError):
                raise ApplicationServiceError(
                    "comfy.instance_unknown", str(exc), status=404
                ) from None
            if isinstance(exc, ComfyAdmissionRefused):  # imgfix3 (A): its own code, with the broker's words.
                raise ApplicationServiceError(
                    "comfy.admission_refused", str(exc), status=409
                ) from None
            if isinstance(exc, ComfySupervisorError):
                raise ApplicationServiceError(
                    "comfy.lifecycle_failed", str(exc), status=409
                ) from None
            raise _translate(exc, _context) from None

    def workflows(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        nonlocal templates
        dispatch_started_ns = time.monotonic_ns()
        failure_step = "dispatch"
        try:
            action = _text(payload, "action")
            if not isinstance(action, str) or action not in COMFY_WORKFLOW_ACTIONS:
                raise ApplicationServiceError(
                    "comfy.action_unsupported", "Comfy workflow action is unsupported"
                )
            if action in {"template_list", "template_get"}:
                _ensure_context_active(context)
                if templates is None:
                    templates = ComfyTemplateCatalog(supervisors.source_root if supervisors else
                                                    resolve_product_source_root() / "engines/comfy/upstream")
                if action == "template_list":
                    _fields(payload, {"action", "query", "after_template_id", "limit"})
                    return templates.list(query=payload.get("query", ""),
                                          after=_optional_text(payload, "after_template_id"),
                                          limit=_integer(payload, "limit", 100, minimum=1, maximum=100))
                _fields(payload, {"action", "template_id", "include_document", "export_api",
                                  "instance_id", "expected_document_sha256"})
                template_id = _text(payload, "template_id")
                detail = templates.get(template_id,
                                       include_document=_boolean(payload, "include_document", False))
                if _boolean(payload, "export_api", False):
                    from .comfy_template_export import compile_installed_template
                    detail["export"] = compile_installed_template(context, catalog=templates,
                        template_id=template_id, expected_sha256=_text(payload, "expected_document_sha256"),
                        instance_id=_optional_text(payload, "instance_id"), runtime=runtime, browser=browser)
                    _ensure_context_active(context)
                    detail["network_used"] = True
                elif "instance_id" in payload or "expected_document_sha256" in payload:
                    raise ApplicationServiceError("comfy.invalid_request", "Export fields require export_api=true")
                return detail
            if action in {"analyze", "requirements"}:
                _fields(
                    payload,
                    {"action", "workflow", "instance_id", "require_live"},
                )
                workflow = payload.get("workflow")
                if not isinstance(workflow, Mapping):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "workflow must be a JSON object"
                    )
                _ensure_context_active(context)
                report = runtime.analyze(
                    workflow,
                    instance_id=_optional_text(payload, "instance_id"),
                    require_live=_boolean(payload, "require_live", False),
                )
                if action == "analyze":
                    return report
                _ensure_context_active(context)
                inventory = model_bindings.inventory() if model_bindings else {
                    "bindings": [], "available": [], "has_more": False,
                    "available_for_review": False,
                }
                return workflow_requirements(report, inventory)
            if action == "placement":
                _fields(payload, {"action", "workflow", "policy", "instance_id"})
                _ensure_context_active(context)
                result = runtime.placement(payload.get("workflow"), payload.get("policy"),
                                           instance_id=_optional_text(payload, "instance_id"))
                _ensure_context_active(context)
                return result
            if action == "compile":
                _fields(payload, {"action", "plan", "instance_id"})
                plan = payload.get("plan")
                if not isinstance(plan, Mapping):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "plan must be a JSON object"
                    )
                return runtime.compile(
                    plan,
                    instance_id=_optional_text(payload, "instance_id"),
                )
            if action == "catalog_list":
                _fields(payload, {"action", "after_workflow_id", "limit"})
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                return catalog.list(
                    after_workflow_id=_optional_text(payload, "after_workflow_id"),
                    limit=_integer(payload, "limit", 100, minimum=1, maximum=100),
                )
            if action == "catalog_search":
                _fields(
                    payload,
                    {"action", "query", "tags", "after_workflow_id", "limit"},
                )
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                query = payload.get("query", "")
                if not isinstance(query, str):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "query must be text"
                    )
                tags = payload.get("tags", ())
                if not isinstance(tags, (list, tuple)):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "tags must be an array"
                    )
                _ensure_context_active(context)

                def search_cancel_check() -> bool:
                    _ensure_context_active(context)
                    return False

                result = catalog.search(
                    query=query,
                    tags=tags,
                    after_workflow_id=_optional_text(payload, "after_workflow_id"),
                    limit=_integer(payload, "limit", 100, minimum=1, maximum=100),
                    cancel_check=search_cancel_check,
                )
                _ensure_context_active(context)
                return result
            if action == "catalog_get":
                _fields(payload, {"action", "workflow_id", "include_workflow"})
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                return catalog.get(
                    _text(payload, "workflow_id"),
                    include_workflow=_boolean(payload, "include_workflow", True),
                )
            if action == "catalog_materialize":
                _fields(
                    payload,
                    {
                        "action",
                        "workflow_id",
                        "expected_revision",
                        "expected_change_token",
                        "bindings",
                    },
                )
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                workflow_id = _text(payload, "workflow_id")
                expected_revision = _integer(
                    payload,
                    "expected_revision",
                    0,
                    minimum=1,
                    maximum=2**63 - 1,
                )
                expected_change_token = _text(payload, "expected_change_token")
                _ensure_context_active(context)
                source = catalog.get(workflow_id, include_workflow=True)
                _ensure_context_active(context)
                try:
                    result = materialize_comfy_catalog_workflow(
                        source,
                        workflow_id=workflow_id,
                        expected_revision=expected_revision,
                        expected_change_token=expected_change_token,
                        bindings=payload.get("bindings"),
                        cancel_check=lambda: context.cancelled()
                        or context.deadline_expired(),
                    )
                except ComfyWorkflowParameterCancelled:
                    _ensure_context_active(context)
                    raise
                _ensure_context_active(context)
                return result
            if action == "catalog_save":
                _fields(
                    payload,
                    {
                        "action",
                        "workflow_id",
                        "name",
                        "description",
                        "tags",
                        "placement_policy",
                        "workflow",
                        "expected_revision",
                        "idempotency_key",
                    },
                )
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                workflow = payload.get("workflow")
                if not isinstance(workflow, Mapping):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "workflow must be a JSON object"
                    )
                tags = payload.get("tags", ())
                if not isinstance(tags, (list, tuple)):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "tags must be an array"
                    )
                description = payload.get("description", "")
                if not isinstance(description, str):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "description must be text"
                    )
                return catalog.save(
                    workflow_id=_text(payload, "workflow_id"),
                    owner_id=context.principal.principal_id,
                    name=_text(payload, "name"),
                    description=description,
                    tags=tags,
                    workflow=workflow,
                    placement_policy=payload.get("placement_policy"),
                    expected_revision=_integer(
                        payload,
                        "expected_revision",
                        0,
                        minimum=0,
                        maximum=2**63 - 1,
                    ),
                    idempotency_key=_idempotency_key(payload),
                )
            if action == "catalog_delete":
                _fields(
                    payload,
                    {
                        "action",
                        "workflow_id",
                        "expected_revision",
                        "idempotency_key",
                        "confirmation",
                    },
                )
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                return catalog.delete(
                    workflow_id=_text(payload, "workflow_id"),
                    expected_revision=_integer(
                        payload,
                        "expected_revision",
                        1,
                        minimum=1,
                        maximum=2**63 - 1,
                    ),
                    idempotency_key=_idempotency_key(payload),
                    confirmation=_text(payload, "confirmation"),
                )
            if action == "catalog_events":
                _fields(
                    payload,
                    {"action", "workflow_id", "after_revision", "limit"},
                )
                if catalog is None:
                    raise ApplicationServiceError(
                        "comfy.catalog_unavailable",
                        "Reusable Comfy workflow catalog is not composed",
                        status=503,
                    )
                return catalog.events(
                    _text(payload, "workflow_id"),
                    after_revision=_integer(
                        payload,
                        "after_revision",
                        0,
                        minimum=0,
                        maximum=2**63 - 1,
                    ),
                    limit=_integer(payload, "limit", 100, minimum=1, maximum=1000),
                )
            if action == "seedvr2_plan":
                _fields(
                    payload,
                    {
                        "action",
                        "source_artifact_id",
                        "media_kind",
                        "model",
                        "target_short_edge",
                        "batch_size",
                        "max_frames",
                        "blocks_to_swap",
                        "seed",
                        "color_correction",
                        "tiled_vae",
                        "instance_id",
                    },
                )
                from .comfy_seedvr2 import plan_seedvr2_upscale
                requested_instance = _optional_text(payload, "instance_id")
                probe = _probe_seedvr2_instance(runtime, requested_instance)
                return plan_seedvr2_upscale(
                    payload,
                    artifact_store=getattr(runtime, "artifacts", None),
                    available_nodes=probe["nodes"],
                    available_weights=probe["weights"],
                    instance_id=probe["instance_id"],
                    instance_available=probe["available"],
                )
            if action == "submit":
                _fields(
                    payload,
                    {
                        "action",
                        "workflow",
                        "plan",
                        "operation_id",
                        "idempotency_key",
                        "instance_id",
                        "input_artifacts",
                        "placement_policy",
                    },
                )
                if ("plan" in payload) == ("workflow" in payload):
                    raise ApplicationServiceError(
                        "comfy.invalid_request", "Supply exactly one of plan or workflow"
                    )
                operation_id = _text(payload, "operation_id")
                idempotency_key = _idempotency_key(payload)
                instance_id = _optional_text(payload, "instance_id")
                symbolic_request_sha256 = None
                if "plan" in payload:
                    plan = payload["plan"]
                    if not isinstance(plan, Mapping):
                        raise ApplicationServiceError(
                            "comfy.invalid_request", "plan must be a JSON object"
                        )
                    _ensure_context_active(context)
                    symbolic_request_sha256 = runtime.symbolic_request_sha256(plan, instance_id=instance_id,
                        input_artifacts=payload.get('input_artifacts'), placement_policy=payload.get('placement_policy'))
                    saved = runtime.symbolic_replay(operation_id, owner_id=context.principal.principal_id,
                        idempotency_key=idempotency_key, request_sha256=symbolic_request_sha256,
                        bridge_authorized='omni:invoke' in context.principal.scopes)
                    if saved is not None:
                        return {'operation': saved.as_dict()}
                    compiled = runtime.compile(plan, instance_id=instance_id)
                    _ensure_context_active(context)
                    workflow = compiled["workflow"]
                    instance_id = compiled["instance"]["instance_id"]
                else:
                    workflow = payload["workflow"]
                    if not isinstance(workflow, Mapping):
                        raise ApplicationServiceError(
                            "comfy.invalid_request", "workflow must be a JSON object"
                        )
                bridge_nodes = bridge_workflow_nodes(workflow)
                if bridge_nodes and "omni:invoke" not in context.principal.scopes:
                    raise ApplicationServiceError(
                        "comfy.bridge_forbidden", "Omni bridge workflows require omni:invoke", status=403,
                    )
                from .comfy_seedvr2 import (
                    SEEDVR2_MODEL_PRESETS,
                    check_seedvr2_readiness,
                    seedvr2_workflow_nodes,
                )
                seedvr2_nodes = seedvr2_workflow_nodes(workflow)
                if seedvr2_nodes:
                    probe = _probe_seedvr2_instance(runtime, instance_id)
                    matched_preset = None
                    for node in workflow.values():
                        if isinstance(node, Mapping) and node.get("class_type") == "SeedVR2LoadDiTModel":
                            mname = str((node.get("inputs") or {}).get("model") or "")
                            for candidate in SEEDVR2_MODEL_PRESETS.values():
                                if candidate.dit_filename == mname:
                                    matched_preset = candidate
                                    break
                    blockers = check_seedvr2_readiness(
                        available_nodes=probe["nodes"],
                        available_weights=probe["weights"],
                        preset=matched_preset,
                        instance_available=probe["available"],
                    )
                    if blockers:
                        raise ApplicationServiceError(
                            "comfy.seedvr2_not_ready",
                            blockers[0]["message"],
                            status=409,
                        )
                snapshot = runtime.submit(
                    workflow,
                    operation_id=operation_id,
                    owner_id=context.principal.principal_id,
                    idempotency_key=idempotency_key,
                    instance_id=instance_id,
                    input_artifacts=payload.get("input_artifacts"),
                    placement_policy=payload.get("placement_policy"),
                    bridge_authorized=bool(bridge_nodes),
                    check_active=lambda: _ensure_context_active(context),
                    symbolic_request_sha256=symbolic_request_sha256,
                    chat_delivery_origin=None if completion_delivery is None else completion_delivery.origin(context),
                )
                if completion_delivery is not None:
                    completion_delivery.track(operation_id)
                return {"operation": snapshot.as_dict()}
            if action == "history":
                _fields(payload, {"action", "after_document_id", "limit", "compact", "newest_first", "operation_id"})
                return runtime.history(after_document_id=_optional_text(payload, "after_document_id"),
                    limit=_integer(payload, "limit", 10, minimum=1, maximum=25),
                    compact=_boolean(payload, "compact", False),
                    newest_first=_boolean(payload, "newest_first", False),
                    operation_id=_optional_text(payload, "operation_id"))
            if action == "wait":
                from .model_http_control import HTTPExecutionStopped

                failure_step = "wait_validation"
                _fields(payload, {"action", "operation_id", "timeout_seconds", "poll_interval_seconds"})
                _ensure_context_active(context)
                timeout_seconds = _integer(payload, 'timeout_seconds', 20, minimum=1, maximum=600)
                interval = payload.get('poll_interval_seconds', 2)
                if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 0.5 <= interval <= 10:
                    raise ValueError('Comfy wait poll interval must be 0.5-10s')
                operation_id = _text(payload, "operation_id")
                failure_step = "wait_ownership"
                owner = job_owner(context, operation_id)
                failure_step = "wait_runtime"
                try:
                    result = runtime.wait(operation_id,
                        timeout_seconds=timeout_seconds,
                        poll_interval_seconds=interval,
                        cancellation=context.effective_cancellation,
                        owner_id=owner)
                except HTTPExecutionStopped:
                    _ensure_context_active(context)
                    raise
                failure_step = "wait_final_context"
                _ensure_context_active(context)
                return result
            if action == "preview":
                _fields(payload, {"action", "operation_id", "generation"})
                return runtime.preview(_text(payload, "operation_id"),
                    owner_id=job_owner(context, _text(payload, 'operation_id')),
                    generation=_optional_text(payload, "generation"),
                    check_active=lambda: _ensure_context_active(context))
            if action == "status":
                _fields(payload, {"action", "operation_id", "refresh"})
                operation_id = _text(payload, "operation_id")
                refresh = _boolean(payload, 'refresh', True)
                job_owner(context, operation_id, control=refresh)
                _ensure_context_active(context)
                snapshot = (
                    runtime.refresh(operation_id)
                    if refresh
                    else runtime.operation(operation_id)
                )
                return {"operation": snapshot.as_dict()}
            if action == "cancel":
                _fields(payload, {"action", "operation_id"})
                operation_id = _text(payload, 'operation_id')
                job_owner(context, operation_id, control=True)
                _ensure_context_active(context)
                snapshot = runtime.cancel(operation_id)
                return {"operation": snapshot.as_dict()}
            if action == "queue":
                _fields(payload, {"action", "operation_ids"})
                identities = _operation_ids(payload)
                for operation_id in identities:
                    job_owner(context, operation_id)
                return runtime.queue_observations(identities,
                    check_active=lambda: _ensure_context_active(context))
            if action == "free_memory":
                _fields(payload, {"action", "instance_id", "unload_models", "free_memory"})
                _ensure_context_active(context)
                return runtime.free_memory(_optional_text(payload, "instance_id"),
                    unload_models=_boolean(payload, "unload_models", True),
                    free_memory=_boolean(payload, "free_memory", True),
                    check_active=lambda: _ensure_context_active(context))
            if action in {"cancel_batch", "clear_pending", "forget_history"}:
                _fields(payload, {"action", "operation_ids"})
                identities = _operation_ids(payload)
                # Resolve every AR-owned identity before the first effect. Each
                # cancellation still uses the existing exact-prompt/generation
                # fence, including its dedicated-instance-only fallback. The
                # batch never widens that scope to a global queue clear.
                for operation_id in identities:
                    _ensure_context_active(context)
                    job_owner(context, operation_id, control=True)
                results = []
                for operation_id in identities:
                    _ensure_context_active(context)
                    try:
                        if action == "clear_pending":
                            outcome = runtime.clear_pending(operation_id, check_active=lambda: _ensure_context_active(context))
                            operation = None
                        elif action == "forget_history":
                            outcome = runtime.forget_history(operation_id, check_active=lambda: _ensure_context_active(context))
                            operation = None
                        else:
                            operation = runtime.cancel(operation_id)
                    except MemoryError:
                        raise
                    except Exception as exc:
                        error = exc if isinstance(exc, ApplicationServiceError) else _translate(exc)
                        results.append({"operation_id": operation_id, "operation": None,
                            "error": {"code": error.code, "message": str(error), "status": error.status},
                            **({"cleared": False, "reason": "failed"} if action == "clear_pending" else
                               {"forgotten": False, "reason": "failed"} if action == "forget_history" else {})})
                    else:
                        results.append({"operation_id": operation_id, "error": None,
                            **(outcome if action in {"clear_pending", "forget_history"} else {"operation": operation.as_dict()})})
                return {"results": results}
            if action == "events":
                _fields(
                    payload,
                    {"action", "operation_id", "after_cursor", "limit", "generation"},
                )
                operation_id = _text(payload, 'operation_id')
                job_owner(context, operation_id)
                page = runtime.events(
                    operation_id,
                    after_cursor=_integer(
                        payload, "after_cursor", 0, minimum=0, maximum=2**63 - 1
                    ),
                    limit=_integer(payload, "limit", 1000, minimum=1, maximum=10_000),
                    generation=_optional_text(payload, "generation"),
                )
                return {"event_page": page.as_dict()}
            raise ApplicationServiceError(
                "comfy.action_unsupported", "Comfy workflow action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc, context, step=failure_step, started_ns=dispatch_started_ns) from None

    def stream_workflows(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            _fields(payload, {"operation_id", "after_cursor", "limit", "generation"})
            operation_id = _text(payload, 'operation_id')
            job_owner(context, operation_id)
            page = runtime.events(
                operation_id,
                after_cursor=_integer(
                    payload, "after_cursor", 0, minimum=0, maximum=2**63 - 1
                ),
                limit=_integer(payload, "limit", 1000, minimum=1, maximum=10_000),
                generation=_optional_text(payload, "generation"),
            )
            delivered = 0
            if page.replacement_snapshot is not None:
                if emit(
                    ApplicationServiceStreamEvent(
                        1,
                        "comfy.workflow.snapshot_replaced",
                        {"operation": page.replacement_snapshot.as_dict()},
                    )
                ):
                    delivered = 1
            else:
                for sequence, event in enumerate(page.events, 1):
                    if context.cancelled() or context.deadline_expired():
                        break
                    if not emit(
                        ApplicationServiceStreamEvent(
                            sequence, "comfy.workflow.event", event.as_dict()
                        )
                    ):
                        break
                    delivered = sequence
            return {
                "generation": page.generation,
                "next_cursor": page.next_cursor,
                "has_more": page.has_more,
                "delivered_events": delivered,
            }
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        ready = runtime.list_instances()
        if ready:
            return ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Headless ComfyUI access is ready; GPU/model and perceptual "
                    "qualification remain workflow-specific"
                ),
                instance_ids=tuple(item.instance_id for item in ready),
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "degraded",
            "stopped",
            "qualified_with_limits",
            True,
            reason=(
                "Reusable catalog, no-effect materialization, durable analyze, and "
                "history remain available; submission requires an installed and "
                "ready private ComfyUI instance"
            ),
        )

    return (
        ApplicationServiceBinding(
            "comfy.manage",
            manage,
            lambda: status("comfy.manage"),
            actions=COMFY_MANAGE_ACTIONS,
        ),
        ApplicationServiceBinding(
            "comfy.workflows",
            workflows,
            lambda: status("comfy.workflows"),
            stream_workflows,
            actions=COMFY_WORKFLOW_ACTIONS,
        ),
    )


__all__ = ["build_comfy_application_service_bindings"]
