"""Bounded aggregate inference and private-worker fleet status projection.

This module reads existing owners and joins only exact public identities.  It
does not probe endpoints, refresh health, mutate queues, reserve resources, or
become a lifecycle authority.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .global_scheduler_waiting_projection import GlobalSchedulerWaitingSnapshot
from .inference_fleet_presets import InferenceFleetPresetCatalog
from .inference_team_specs import normalize_inference_model_routes
from .private_worker_lifecycle import PRIVATE_WORKER_STATES
from .resource_contracts import ResourceVector


INFERENCE_FLEET_STATUS_SCHEMA_VERSION = 1
MAX_FLEET_STATUS_PRIVATE_WORKERS = 100
MAX_FLEET_STATUS_RESOURCE_LEASES = 100
MAX_FLEET_STATUS_MODEL_ROUTES = 1024  # Includes release catalogs on primary and separate reviewer logins.


class InferenceFleetStatusError(ValueError):
    """A source projection is malformed or exceeds the aggregate status bound."""


def _identity(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 256
        or any(character in value for character in "\r\n\0")
    ):
        raise InferenceFleetStatusError(f"{field} is invalid")
    return value


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise InferenceFleetStatusError(f"{field} is invalid")
    return value


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise InferenceFleetStatusError(f"{field} is invalid")
    return value


def _optional_positive_integer(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _integer(value, field, minimum=1)


def _resource_admission(raw, *, capacity, active, available):
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != {
        "basis", "limit", "active_dispatches", "available", "reduced", "requires_fresh_headroom"
    } or raw["basis"] != "configured_ceiling_with_pressure_recovery":
        raise InferenceFleetStatusError("resource admission projection is invalid")
    limit = _integer(raw["limit"], "resource admission limit", minimum=1)
    dispatched = _integer(raw["active_dispatches"], "resource admission dispatches")
    room = _integer(raw["available"], "resource admission available")
    reduced = _boolean(raw["reduced"], "resource admission reduced")
    _boolean(raw["requires_fresh_headroom"], "resource admission headroom")
    if (limit > capacity or dispatched > active or reduced != (limit < capacity)
            or room != min(available, max(0, limit - dispatched))):
        raise InferenceFleetStatusError("resource admission projection contradicts route capacity")
    return dict(raw)


def _model_route_statuses(
    value: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Reduce private lifecycle rows to an endpoint-free capacity read plane."""

    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, Sequence)
        or len(value) > MAX_FLEET_STATUS_MODEL_ROUTES
    ):
        raise InferenceFleetStatusError("model route status page exceeds its bound")
    statuses: dict[str, dict[str, Any]] = {}
    for raw in value:
        if not isinstance(raw, Mapping):
            raise InferenceFleetStatusError("model route status must be an object")
        try:
            route_ref = _identity(raw["route_ref"], "model route status route_ref")
            status_kind = _identity(
                raw.get("status_kind", "managed_private_worker"),
                "model route status status_kind",
            )
            capacity = _integer(
                raw["capacity"], "model route status capacity", minimum=1
            )
            active = _integer(
                raw["active_invocation_count"],
                "model route status active_invocation_count",
            )
            available = _integer(
                raw["available_capacity"],
                "model route status available_capacity",
            )
            queued = _integer(
                raw["queued_invocation_count"],
                "model route status queued_invocation_count",
            )
            queueing_enabled = _boolean(
                raw["queueing_enabled"], "model route status queueing_enabled"
            )
            published = _boolean(raw["published"], "model route status published")
            state = _identity(raw["state"], "model route status state")
            capacity_state = _identity(
                raw["capacity_state"], "model route status capacity_state"
            )
            active_health = raw.get("active_health")
            if active_health is not None:
                active_health = _boolean(
                    active_health, "model route status active_health"
                )
            worker_generation = _optional_positive_integer(
                raw.get("worker_generation"),
                "model route status worker_generation",
            )
        except KeyError as error:
            raise InferenceFleetStatusError(
                "model route status fields are incomplete"
            ) from error
        if status_kind not in {
            "fixed_harness", "managed_private_worker", "endpoint_pool",
            "lmstudio_owned", "lmstudio_external", "portable_cli",
            "on_demand",
        }:
            raise InferenceFleetStatusError("model route status kind is unsupported")
        occupied = active
        activity = {}
        if status_kind == "portable_cli" and "shared_login_active_count" in raw:
            occupied = _integer(raw["shared_login_active_count"], "shared CLI login occupancy")
            if occupied < active:
                raise InferenceFleetStatusError("shared CLI login occupancy is below route activity")
            activity["shared_login_active_count"] = occupied
        free = capacity - occupied
        if status_kind == "portable_cli":
            if raw.get("model_slots") is not None:
                slots = _integer(raw["model_slots"], "model slot limit", minimum=1)
                model_active = _integer(raw["model_active_count"], "model activity")
                free = min(free, max(0, slots - model_active))
                activity.update(model_slots=slots, model_active_count=model_active)
            group = raw.get("capacity_group")
            if isinstance(group, str) and re.fullmatch(r"cli-[0-9a-f]{24}", group):
                activity["capacity_group"] = group
            if raw.get("account_access") in ("not checked yet", "call succeeded", "access refused"):
                activity["account_access"] = raw["account_access"]
                if raw.get("account_access_at_ns") is not None:
                    activity["account_access_at_ns"] = _integer(raw["account_access_at_ns"], "account access time", minimum=1)
            if type(raw.get("recommended")) is bool:
                activity["recommended"] = raw["recommended"]
            if raw.get("shared_sign_in") in ("These models share one Claude sign-in.", "These models share one Codex sign-in.",
                                             "These models share one Grok sign-in."):
                activity["shared_sign_in"] = raw["shared_sign_in"]
        if "waiting_jobs" in raw:
            activity["waiting_jobs"] = [{k: _identity(job[k], k) for k in ("owner", "purpose", "reason")}
                                        for job in raw["waiting_jobs"][:64]]
        if "active_calls" in raw:
            calls = raw["active_calls"]
            if not isinstance(calls, list) or len(calls) > 64:
                raise InferenceFleetStatusError("invalid active calls")
            facts = []
            for call in calls:
                if not isinstance(call, Mapping) or call.get("route_ref") != route_ref:
                    raise InferenceFleetStatusError("active call does not belong to this route")
                model = call.get("model")
                if not isinstance(model, str) or not model or len(model) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in model):
                    raise InferenceFleetStatusError("active call model is invalid")
                facts.append({"route_ref": route_ref, "model": model, "owner": _identity(call.get("owner"), "owner"),
                              "purpose": _identity(call.get("purpose"), "purpose")})
            activity["active_calls"] = facts
        if occupied > capacity or available > capacity or occupied + available > capacity:
            raise InferenceFleetStatusError(
                "model route status occupancy exceeds declared capacity"
            )
        # A cooling route shows no free slots on purpose, on the pool's own rows and on `model_route_cooling.overlay`.
        cooling = bool(raw.get("cooldown_seconds"))
        if published and not cooling and available != free:
            raise InferenceFleetStatusError(
                "published model route status does not account for every capacity slot"
            )
        if (
            published
            and status_kind == "managed_private_worker"
            and worker_generation is None
        ):
            raise InferenceFleetStatusError(
                "published model route status has no exact worker generation"
            )
        if status_kind != "managed_private_worker" and worker_generation is not None:
            raise InferenceFleetStatusError(
                "non-worker route must not claim a private worker generation"
            )
        if not queueing_enabled and queued != 0:
            raise InferenceFleetStatusError(
                "non-queueing model route reports queued invocations"
            )
        if capacity_state not in {"available", "saturated", "not_accepting"}:
            raise InferenceFleetStatusError(
                "model route status capacity_state is unsupported"
            )
        if capacity_state == "available" and (not published or available < 1):
            raise InferenceFleetStatusError(
                "available model route status has contradictory capacity truth"
            )
        if capacity_state == "saturated" and (
            not published or available != 0 or (free != 0 and not cooling)
        ):
            raise InferenceFleetStatusError(
                "saturated model route status has contradictory capacity truth"
            )
        if capacity_state == "not_accepting" and (published or available != 0):
            raise InferenceFleetStatusError(
                "non-accepting model route status has contradictory publication truth"
            )
        if route_ref in statuses:
            raise InferenceFleetStatusError(
                "model route statuses contain duplicate route references"
            )
        admission = _resource_admission(raw.get("resource_admission"), capacity=capacity, active=active, available=available)
        local = raw.get("local_model_admission")
        effective = available if admission is None else min(available, admission["available"])
        if local is not None:
            if not isinstance(local, Mapping) or set(local) != {
                "capacity", "active_invocation_count", "available_capacity", "resource_admission"
            }:
                raise InferenceFleetStatusError("local model admission projection is invalid")
            native_capacity = _integer(local["capacity"], "native capacity", minimum=1)
            native_active = _integer(local["active_invocation_count"], "native active")
            native_available = _integer(local["available_capacity"], "native available")
            if (native_capacity > 64 or native_active + native_available > native_capacity
                    or (published and native_active + native_available != native_capacity)):
                raise InferenceFleetStatusError("local model admission occupancy is inconsistent")
            native_admission = _resource_admission(local["resource_admission"],
                capacity=native_capacity, active=native_active, available=native_available)
            local = dict(local, resource_admission=native_admission)
            effective = min(effective, native_available)
            if native_admission is not None:
                effective = min(effective, native_admission["available"])
        if "effective_available_capacity" in raw and (
            _integer(raw["effective_available_capacity"], "effective available") != effective
        ):
            raise InferenceFleetStatusError("effective availability contradicts admission limits")
        statuses[route_ref] = {
            **activity,
            **({"local_model_admission": local} if local is not None else {}),
            **({"effective_available_capacity": effective} if local is not None or admission is not None else {}),
            **({"resource_admission": admission} if admission is not None else {}),
            "route_ref": route_ref,
            "status_kind": status_kind,
            "state": state,
            "published": published,
            "active_health": active_health,
            "worker_generation": worker_generation,
            "capacity": capacity,
            "active_invocation_count": active,
            "available_capacity": available,
            "queued_invocation_count": queued,
            "queueing_enabled": queueing_enabled,
            "capacity_state": capacity_state,
        }
    return statuses


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _attribute(value: Any, field: str) -> Any:
    result = getattr(value, field, None)
    if result is None:
        raise InferenceFleetStatusError(f"private worker {field} is unavailable")
    return result


def _worker_readiness(state: str, *, supports_load: bool) -> tuple[str, bool]:
    if state == "loaded":
        return "request_ready", True
    if state == "ready":
        return ("model_not_loaded", False) if supports_load else ("request_ready", True)
    if state == "busy":
        return "busy_capacity_unknown", False
    if state == "loading":
        return "loading", False
    if state in {"degraded", "failed", "quarantined"}:
        return "unhealthy", False
    if state in {"draining", "unloading", "stopping", "stopped"}:
        return "not_accepting", False
    return "lifecycle_not_ready", False


def _worker_domain(capability_id: str) -> str:
    prefix = capability_id.split(".", 1)[0]
    if prefix in {"tts", "omni", "comfy", "vme"}:
        return "creative"
    if prefix in {"models", "inference", "harness"}:
        return "inference"
    return "application"


def _resource_lease(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise InferenceFleetStatusError("resource lease must be an object")
    receipt = raw.get("receipt")
    if not isinstance(receipt, Mapping):
        raise InferenceFleetStatusError("resource lease receipt is unavailable")
    request = receipt.get("request")
    if not isinstance(request, Mapping):
        raise InferenceFleetStatusError("resource lease request is unavailable")
    admission = request.get("admission_class")
    requested = request.get("requested")
    if not isinstance(admission, Mapping) or not isinstance(requested, Mapping):
        raise InferenceFleetStatusError("resource lease admission data is unavailable")
    try:
        vector = ResourceVector.from_dict(requested)
        return {
            "lease_id": _identity(receipt["lease_id"], "resource lease_id"),
            "operation_id": _identity(request["operation_id"], "resource operation_id"),
            "workload_id": _identity(request["workload_id"], "resource workload_id"),
            **({"owner_instance_id": _identity(request["owner_instance_id"], "resource owner")}
               if "owner_instance_id" in request else {}),
            "workload_kind": _identity(
                request["workload_kind"], "resource workload_kind"
            ),
            "admission_class": _identity(admission["name"], "resource admission_class"),
            "status": _identity(raw["status"], "resource lease status"),
            "broker_revision": _integer(
                receipt["broker_revision"], "resource broker revision", minimum=1
            ),
            "expires_at_ns": _integer(
                receipt["expires_at_ns"], "resource expiry", minimum=1
            ),
            "requested": vector.as_dict(),
        }
    except (KeyError, TypeError, ValueError) as error:
        raise InferenceFleetStatusError("resource lease fields are invalid") from error


def _sum_vectors(vectors: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    scalar_fields = (
        "cpu_millicores",
        "ram_bytes",
        "process_slots",
        "io_read_bytes_per_second",
        "io_write_bytes_per_second",
        "network_receive_bytes_per_second",
        "network_send_bytes_per_second",
    )
    result: dict[str, Any] = {field: 0 for field in scalar_fields}
    result["vram_bytes_by_device"] = {}
    result["provider_slots_by_provider"] = {}
    for raw in vectors:
        vector = ResourceVector.from_dict(raw)
        value = vector.as_dict()
        for field in scalar_fields:
            result[field] += value[field]
        for field in ("vram_bytes_by_device", "provider_slots_by_provider"):
            for identity, amount in value[field].items():
                result[field][identity] = result[field].get(identity, 0) + amount
    result["vram_bytes_by_device"] = dict(
        sorted(result["vram_bytes_by_device"].items())
    )
    result["provider_slots_by_provider"] = dict(
        sorted(result["provider_slots_by_provider"].items())
    )
    return result


def _pressure(total: Mapping[str, Any], reserved: Mapping[str, Any]) -> dict[str, Any]:
    total_vector = ResourceVector.from_dict(total).as_dict()
    reserved_vector = ResourceVector.from_dict(reserved).as_dict()
    ratios: dict[str, int | None] = {}
    scalar_fields = (
        "cpu_millicores",
        "ram_bytes",
        "process_slots",
        "io_read_bytes_per_second",
        "io_write_bytes_per_second",
        "network_receive_bytes_per_second",
        "network_send_bytes_per_second",
    )
    for field in scalar_fields:
        ceiling = total_vector[field]
        used = reserved_vector[field]
        ratios[field] = (
            None
            if ceiling == 0 and used
            else 0
            if ceiling == 0
            else min(2_000_000, used * 1_000_000 // ceiling)
        )
    for field in ("vram_bytes_by_device", "provider_slots_by_provider"):
        identities = sorted(set(total_vector[field]) | set(reserved_vector[field]))
        for identity in identities:
            ceiling = total_vector[field].get(identity, 0)
            used = reserved_vector[field].get(identity, 0)
            ratios[f"{field}:{identity}"] = (
                None
                if ceiling == 0 and used
                else 0
                if ceiling == 0
                else min(2_000_000, used * 1_000_000 // ceiling)
            )
    numeric = [value for value in ratios.values() if value is not None]
    maximum = max(numeric, default=0)
    state = (
        "over_budget"
        if any(value is None or value > 1_000_000 for value in ratios.values())
        else "critical"
        if maximum >= 900_000
        else "elevated"
        if maximum >= 750_000
        else "nominal"
    )
    return {
        "state": state,
        "maximum_reserved_ratio_millionths": maximum,
        "reserved_ratio_millionths_by_dimension": dict(sorted(ratios.items())),
        "basis": "active_h2_reservations_over_total_budget",
        "live_usage_included": False,
        "admission_class_reserves_applied": False,
    }


class InferenceFleetStatusProjection:
    """Join exact fleet sources without owning or refreshing any of them."""

    def __init__(self, fleet_presets: InferenceFleetPresetCatalog) -> None:
        if not isinstance(fleet_presets, InferenceFleetPresetCatalog):
            raise TypeError("fleet_presets must be InferenceFleetPresetCatalog")
        self.fleet_presets = fleet_presets

    def project(
        self,
        *,
        component_state: Mapping[str, Any] | None,
        model_routes: Sequence[Mapping[str, Any]],
        model_route_statuses: Sequence[Mapping[str, Any]] = (),
        private_workers: Sequence[Any] = (),
        private_worker_revision: int | None = None,
        private_workers_have_more: bool = False,
        resource_snapshot: Mapping[str, Any] | None = None,
        scheduler_waiting_snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if (
            isinstance(private_workers, (str, bytes, bytearray))
            or not isinstance(private_workers, Sequence)
            or len(private_workers) > MAX_FLEET_STATUS_PRIVATE_WORKERS
        ):
            raise InferenceFleetStatusError("private worker page exceeds its bound")
        if private_worker_revision is not None and (
            isinstance(private_worker_revision, bool)
            or not isinstance(private_worker_revision, int)
            or private_worker_revision < 1
        ):
            raise InferenceFleetStatusError("private worker revision is invalid")
        if not isinstance(private_workers_have_more, bool):
            raise InferenceFleetStatusError("private worker has_more must be boolean")
        if scheduler_waiting_snapshot is None:
            scheduler_waiting = {
                "authority_available": False,
                "reason": "global_scheduler_projection_not_configured",
                "broker_queue_available": False,
                "broker_queue_history_available": False,
                "admission_history_included": False,
                "performs_admission": False,
                "mutates_state": False,
            }
        else:
            try:
                scheduler = GlobalSchedulerWaitingSnapshot.from_dict(
                    scheduler_waiting_snapshot
                )
            except (TypeError, ValueError) as error:
                raise InferenceFleetStatusError(
                    "global scheduler waiting projection is invalid"
                ) from error
            scheduler_waiting = {
                "authority_available": True,
                **scheduler.as_dict(),
            }

        preset_projection = self.fleet_presets.project(state=component_state)
        route_statuses = _model_route_statuses(model_route_statuses)
        routes = []
        for route in normalize_inference_model_routes(model_routes):
            status = route_statuses.get(route["route_ref"])
            if status is None:
                routes.append(
                    {
                        **route,
                        "endpoint_included": False,
                        "health_state": "not_observed",
                        "request_readiness_state": "configured_unverified",
                        "queue_pressure_state": "unavailable",
                        "route_lifecycle_state": "not_observed",
                        "route_status_kind": "not_observed",
                        "route_published": None,
                        "worker_generation": None,
                        "active_invocation_count": None,
                        "available_capacity": None,
                        "queued_invocation_count": None,
                        "queueing_enabled": None,
                        "occupancy_ratio_millionths": None,
                        "route_lifecycle_resource_lease": "not_declared",
                    }
                )
                continue
            if status["capacity"] != route["capacity"]:
                raise InferenceFleetStatusError(
                    "configured model route capacity differs from live route status"
                )
            health_state = (
                "not_observed"
                if status["active_health"] is None
                else "healthy"
                if status["active_health"]
                else "unhealthy"
            )
            saturated_pressure = "saturated_queueing" if status["queueing_enabled"] else "saturated_rejecting"
            recovery = status.get("resource_admission")
            if status.get("local_model_admission") is not None:
                recovery = status["local_model_admission"]["resource_admission"]
            if not status["published"]:
                readiness_state = "not_accepting"
                queue_pressure_state = "not_accepting"
            elif status["active_health"] is False:
                readiness_state = "unhealthy"
                queue_pressure_state = (
                    saturated_pressure
                    if status["capacity_state"] == "saturated"
                    else "capacity_available"
                )
            elif recovery is not None and recovery["available"] == 0 and recovery["reduced"]:
                readiness_state = "resource_recovery_wait"
                queue_pressure_state = "resource_recovery_rejecting"
            elif (status["capacity_state"] == "saturated"
                  or status.get("effective_available_capacity") == 0):
                readiness_state = "saturated"
                queue_pressure_state = saturated_pressure
            else:
                readiness_state = (
                    "request_ready"
                    if status["active_health"] is True
                    else "capacity_available_health_unobserved"
                )
                queue_pressure_state = "capacity_available"
            routes.append(
                {
                    **route,
                    "endpoint_included": False,
                    "health_state": health_state,
                    "request_readiness_state": readiness_state,
                    "queue_pressure_state": queue_pressure_state,
                    "route_lifecycle_state": status["state"],
                    "route_status_kind": status["status_kind"],
                    "route_published": status["published"],
                    "worker_generation": status["worker_generation"],
                    "active_invocation_count": status["active_invocation_count"],
                    **{k: status[k] for k in ("active_calls", "waiting_jobs", "shared_login_active_count", "model_slots",
                        "model_active_count", "shared_sign_in", "capacity_group", "account_access", "account_access_at_ns", "recommended") if k in status},
                    "available_capacity": status["available_capacity"],
                    **({"resource_admission": status["resource_admission"]} if "resource_admission" in status else {}),
                    **({"local_model_admission": status["local_model_admission"]} if "local_model_admission" in status else {}),
                    **({"effective_available_capacity": status["effective_available_capacity"]} if "effective_available_capacity" in status else {}),
                    "queued_invocation_count": status["queued_invocation_count"],
                    "queueing_enabled": status["queueing_enabled"],
                    "occupancy_ratio_millionths": (
                        status["active_invocation_count"]
                        * 1_000_000
                        // status["capacity"]
                    ),
                    "route_lifecycle_resource_lease": "not_declared",
                }
            )

        resource_leases: list[dict[str, Any]] = []
        all_resource_leases: list[dict[str, Any]] = []
        resource: dict[str, Any]
        if resource_snapshot is None:
            resource = {
                "authority_available": False,
                "active_leases": [],
                "active_leases_have_more": False,
                "reservation_pressure": {
                    "state": "unavailable",
                    "basis": "resource_broker_not_configured",
                },
            }
        else:
            if not isinstance(resource_snapshot, Mapping):
                raise InferenceFleetStatusError("resource snapshot must be an object")
            raw_leases = resource_snapshot.get("active_leases")
            if not isinstance(raw_leases, list):
                raise InferenceFleetStatusError(
                    "resource active_leases must be an array"
                )
            all_resource_leases = [_resource_lease(item) for item in raw_leases]
            all_resource_leases.sort(key=lambda item: item["lease_id"])
            lease_ids = [item["lease_id"] for item in all_resource_leases]
            if len(set(lease_ids)) != len(lease_ids):
                raise InferenceFleetStatusError(
                    "resource active_leases contain duplicate lease identities"
                )
            resource_leases = all_resource_leases[:MAX_FLEET_STATUS_RESOURCE_LEASES]
            reserved = _sum_vectors([item["requested"] for item in all_resource_leases])
            try:
                budget = resource_snapshot["budget"]
                total = ResourceVector.from_dict(budget["total"]).as_dict()
                broker_id = _identity(resource_snapshot["broker_id"], "broker_id")
                revision = _integer(resource_snapshot["revision"], "broker revision")
                active_count = _integer(
                    resource_snapshot.get("active_count"), "active_count"
                )
            except (KeyError, TypeError, ValueError) as error:
                raise InferenceFleetStatusError(
                    "resource broker summary is invalid"
                ) from error
            if active_count != len(all_resource_leases):
                raise InferenceFleetStatusError(
                    "resource active_count does not match active_leases"
                )
            resource = {
                "authority_available": True,
                "broker_id": broker_id,
                "revision": revision,
                "budget_sha256": resource_snapshot.get("budget_sha256"),
                "active_count": active_count,
                "cleanup_required_count": _integer(
                    resource_snapshot.get("cleanup_required_count"),
                    "cleanup_required_count",
                ),
                "active_process_count": _integer(
                    resource_snapshot.get("active_process_count"),
                    "active_process_count",
                ),
                "active_activity_count": _integer(
                    resource_snapshot.get("active_activity_count"),
                    "active_activity_count",
                ),
                "total_resources": total,
                "reserved_resources": reserved,
                "reservation_pressure": _pressure(total, reserved),
                "active_leases": resource_leases,
                "active_leases_have_more": len(raw_leases)
                > MAX_FLEET_STATUS_RESOURCE_LEASES,
                # H2 is deliberately an immediate admission authority, not a
                # second queue.  Durable waiting work belongs to the global
                # scheduler and is joined below rather than inferred here.
                "queue_owner": "global_scheduler",
                "broker_is_queue": False,
                "queue_pressure_state": (
                    "unavailable_scheduler_projection"
                    if not scheduler_waiting["authority_available"]
                    or not scheduler_waiting.get("coverage_complete", False)
                    else "waiting_for_admission"
                    if scheduler_waiting["ready_but_unadmitted_count"] > 0
                    else "no_ready_work_waiting"
                ),
                "ready_but_unadmitted_count": (
                    None
                    if not scheduler_waiting["authority_available"]
                    else scheduler_waiting["ready_but_unadmitted_count"]
                ),
                "durable_waiting_coverage_complete": bool(
                    scheduler_waiting["authority_available"]
                    and scheduler_waiting.get("coverage_complete", False)
                ),
            }

        leases_by_operation: dict[str, list[str]] = {}
        for lease in all_resource_leases:
            leases_by_operation.setdefault(lease["operation_id"], []).append(
                lease["lease_id"]
            )
        workers: list[dict[str, Any]] = []
        for worker in private_workers:
            definition = _attribute(worker, "definition")
            state = _identity(_attribute(worker, "state"), "private worker state")
            if state not in PRIVATE_WORKER_STATES:
                raise InferenceFleetStatusError("private worker state is unsupported")
            supports_load = _boolean(
                _attribute(definition, "supports_load"),
                "private worker supports_load",
            )
            readiness_state, request_ready = _worker_readiness(
                state, supports_load=supports_load
            )
            operation_id = _identity(
                _attribute(worker, "operation_id"), "private worker operation_id"
            )
            worker_id = _identity(
                _attribute(definition, "worker_id"), "private worker_id"
            )
            component_id = _identity(
                _attribute(definition, "component_id"),
                "private worker component_id",
            )
            capability_id = _identity(
                _attribute(definition, "capability_id"),
                "private worker capability_id",
            )
            workers.append(
                {
                    "worker_id": worker_id,
                    "component_id": component_id,
                    "capability_id": capability_id,
                    "fleet_domain": _worker_domain(capability_id),
                    "generation": _integer(
                        _attribute(worker, "generation"),
                        "private worker generation",
                        minimum=1,
                    ),
                    "operation_id": operation_id,
                    "state": state,
                    "request_readiness_state": readiness_state,
                    "request_ready": request_ready,
                    "ready_observed_at_ns": _optional_positive_integer(
                        getattr(worker, "ready_observed_at_ns", None),
                        "private worker ready_observed_at_ns",
                    ),
                    "heartbeat_at_ns": _optional_positive_integer(
                        getattr(worker, "heartbeat_at_ns", None),
                        "private worker heartbeat_at_ns",
                    ),
                    "updated_at_ns": _integer(
                        _attribute(worker, "updated_at_ns"),
                        "private worker updated_at_ns",
                        minimum=1,
                    ),
                    "warm_policy": _identity(
                        _attribute(definition, "warm_policy"),
                        "private worker warm_policy",
                    ),
                    "supports_load": supports_load,
                    "supports_unload": _boolean(
                        _attribute(definition, "supports_unload"),
                        "private worker supports_unload",
                    ),
                    "supports_cancel": _boolean(
                        _attribute(definition, "supports_cancel"),
                        "private worker supports_cancel",
                    ),
                    "cleanup_verified": _boolean(
                        _attribute(worker, "cleanup_verified"),
                        "private worker cleanup_verified",
                    ),
                    "has_failure": getattr(worker, "failure_code", None) is not None,
                    "listener_lease_id": _identity(
                        _attribute(worker, "lease_id"),
                        "private worker listener lease_id",
                    ),
                    "matching_operation_resource_lease_ids": sorted(
                        leases_by_operation.get(operation_id, [])
                    ),
                    "private_endpoint_included": False,
                    "process_identity_included": False,
                    # Private workers own lifecycle, not a hidden request
                    # queue.  Route occupancy/queue truth is projected in the
                    # configured-model-route section above.
                    "queue_pressure_state": "owned_by_configured_model_route",
                }
            )
        workers.sort(key=lambda item: (item["worker_id"], item["generation"]))

        qualification_counts: dict[str, int] = {}
        installation_counts: dict[str, int] = {}
        for preset in preset_projection["presets"]:
            qualification_counts[preset["qualification_state"]] = (
                qualification_counts.get(preset["qualification_state"], 0) + 1
            )
            installation_counts[preset["installation_state"]] = (
                installation_counts.get(preset["installation_state"], 0) + 1
            )
        ready_workers = sum(worker["request_ready"] for worker in workers)
        if ready_workers:
            readiness = "partially_ready"
        elif routes:
            readiness = "unknown_route_health"
        else:
            readiness = "no_request_ready_capacity_observed"
        source_fingerprints = {
            "preset_catalog": self.fleet_presets.catalog_fingerprint,
            "component_state_change_token": preset_projection[
                "component_state_change_token"
            ],
            "model_routes": hashlib.sha256(_canonical_bytes(routes)).hexdigest(),
            "model_route_statuses": hashlib.sha256(
                _canonical_bytes(
                    [route_statuses[key] for key in sorted(route_statuses)]
                )
            ).hexdigest(),
            "private_workers": hashlib.sha256(
                _canonical_bytes(
                    {
                        "revision": private_worker_revision,
                        "has_more": private_workers_have_more,
                        "workers": workers,
                    }
                )
            ).hexdigest(),
            "resources": hashlib.sha256(_canonical_bytes(resource)).hexdigest(),
            "global_scheduler_waiting": hashlib.sha256(
                _canonical_bytes(scheduler_waiting)
            ).hexdigest(),
        }
        known_incomplete_dimensions = []
        if not scheduler_waiting["authority_available"] or not scheduler_waiting.get(
            "coverage_complete", False
        ):
            known_incomplete_dimensions.append(
                "global_scheduler_durable_frontier_coverage"
            )
        if any(route["health_state"] == "not_observed" for route in routes):
            known_incomplete_dimensions.append("configured_route_active_health")
        if any(route["active_invocation_count"] is None for route in routes):
            known_incomplete_dimensions.append(
                "configured_route_live_occupancy_for_uninstrumented_routes"
            )
        return {
            "schema_version": INFERENCE_FLEET_STATUS_SCHEMA_VERSION,
            "projection_id": "agent-rocko.inference-fleet-status/1",
            "source_fingerprints": source_fingerprints,
            "projection_sha256": hashlib.sha256(
                _canonical_bytes(source_fingerprints)
            ).hexdigest(),
            "request_readiness_state": readiness,
            "engine_presets": {
                "catalog_fingerprint": preset_projection["catalog_fingerprint"],
                "component_state_change_token": preset_projection[
                    "component_state_change_token"
                ],
                "preset_count": preset_projection["preset_count"],
                "qualification_counts": dict(sorted(qualification_counts.items())),
                "installation_counts": dict(sorted(installation_counts.items())),
                "presets": preset_projection["presets"],
            },
            "configured_model_routes": routes,
            "configured_model_route_count": len(routes),
            "model_route_status_count": len(route_statuses),
            "unmatched_model_route_status_count": len(
                set(route_statuses) - {route["route_ref"] for route in routes}
            ),
            "private_workers": workers,
            "private_worker_count_in_page": len(workers),
            "private_worker_revision": private_worker_revision,
            "private_workers_have_more": private_workers_have_more,
            "request_ready_private_worker_count": ready_workers,
            "resources": resource,
            "global_scheduler_waiting": scheduler_waiting,
            "known_incomplete_dimensions": known_incomplete_dimensions,
            "secrets_included": False,
            "private_endpoints_included": False,
            "active_health_probes_performed": False,
            "executes_commands": False,
            "mutates_state": False,
            "starts_models": False,
            "reserves_resources": False,
        }


# L3 (live 2026-11-23): the whole status grows with the installation (every preset, route, worker and lease) and
# outgrew the model's 64 KiB tool result. A caller picks a view: summary (bounded on any installation), detail of
# one route, engine preset or worker, a page of one list, or full (the Models page's own read).
FLEET_STATUS_VIEWS = ("summary", "detail", "page", "full")
FLEET_STATUS_PAGE_SECTIONS = ("routes", "presets", "workers", "leases")
FLEET_STATUS_SUMMARY_LIST_LIMIT = 10
FLEET_STATUS_SUMMARY_BYTES = 24 * 1024
FLEET_STATUS_PAGE_BYTES = 32 * 1024
FLEET_STATUS_PAGE_ITEMS = 50
_WORKER_PROBLEM_STATES = frozenset({"degraded", "quarantined", "failed"})
_ROUTE_PROBLEM_STATES = frozenset({"unhealthy", "resource_recovery_wait", "saturated"})
FLEET_STATUS_DETAIL_WORDS = (
    'Detail: {"action":"status","view":"detail","route_ref":"<route_ref>"} (one model route), '
    '"preset_id":"<preset_id>" (one engine preset) or "worker_id":"<worker_id>" (one private worker); '
    '{"action":"status","view":"page","section":"routes|presets|workers|leases","offset":0} '
    'for one page of a list (follow next_offset).')


def _encoded_size(value: Any) -> int:
    return len(_canonical_bytes(value))


# L3 review 2: one row can itself be larger than a page (a lease's per-device map, a long route or preset row), so a
# page or detail answer bounds each row it returns by its measured size. Identity and state stay; the largest other
# fields become short markers, named in the row's `omitted`; a row still too big keeps only its small identity and
# state fields. Rows within their budget are returned untouched.
_ROW_KEEP_FIELDS = ("route_ref", "preset_id", "worker_id", "lease_id", "operation_id", "generation", "provider_id",
                    "model", "component_id", "capability_id", "state", "status", "request_readiness_state",
                    "health_state", "installation_state", "qualification_state", "request_ready", "has_failure")
_MARKER_ENTRY_BYTES = 200
_MARKER_ENTRIES = 3
_OMITTED_NAMES = 32
FLEET_STATUS_DETAIL_BYTES = 32 * 1024
_MIN_ROW_BYTES = 1024


def _marker(value: Any) -> Any:
    """A short stand-in for an oversized field: its size, and for a map or list its count and first few entries."""
    def small(entry):
        return entry if _encoded_size(entry) <= _MARKER_ENTRY_BYTES else "(left out)"

    if isinstance(value, Mapping):
        return {"omitted_bytes": _encoded_size(value), "count": len(value),
                "first": {str(key)[:64]: small(entry) for key, entry in list(value.items())[:_MARKER_ENTRIES]}}
    if isinstance(value, (list, tuple)):
        return {"omitted_bytes": _encoded_size(value), "count": len(value),
                "first": [small(entry) for entry in list(value)[:_MARKER_ENTRIES]]}
    if isinstance(value, str):
        return {"omitted_bytes": _encoded_size(value), "start": value[:_MARKER_ENTRY_BYTES // 2]}
    return {"omitted_bytes": _encoded_size(value)}


def _omitted_names(names: list[str]) -> dict[str, Any]:
    shown = [name[:64] for name in names[:_OMITTED_NAMES]]
    return {"omitted": shown, **({"omitted_more": len(names) - len(shown)} if len(names) > len(shown) else {})}


def _bounded_row(row: Any, budget: int, keep: Sequence[str] = _ROW_KEEP_FIELDS,
                 keep_bytes: int = _MARKER_ENTRY_BYTES) -> Any:
    """`row` itself when its encoded size is within `budget`; else a bounded form that names what was cut. `keep`
    names the fields cut last (identity and state); in step 2 one of them stays when it is at most `keep_bytes`."""
    if _encoded_size(row) <= budget:
        return row
    if not isinstance(row, Mapping):
        return {"omitted": ["(whole row)"], "omitted_bytes": _encoded_size(row)}
    bounded = {str(key): value for key, value in row.items()}
    cut: list[str] = []
    # 1. The largest fields that are not identity or state, one at a time, until the row fits.
    for key in sorted((key for key in bounded if key not in keep),
                      key=lambda key: _encoded_size(bounded[key]), reverse=True):
        bounded[key] = _marker(bounded[key])
        cut.append(key)
        if _encoded_size({**bounded, **_omitted_names(cut)}) <= budget:
            return {**bounded, **_omitted_names(cut)}
    # 2. Still too big: only the small identity and state fields, and the names of everything else.
    kept = {key: bounded[key] for key in keep
            if key in bounded and _encoded_size(bounded[key]) <= keep_bytes}
    names = [str(key) for key in row if str(key) not in kept]
    reduced = {**kept, **_omitted_names(names)}
    if _encoded_size(reduced) <= budget:
        return reduced
    # 3. Last resort (only for a budget below a few KiB): a fixed-size answer.
    return {"omitted": ["(whole row)"], "omitted_bytes": _encoded_size(row)}


def _bounded_items(envelope: dict[str, Any], items: Sequence[Any], budget: int) -> int:
    """Append items to envelope["items"] while the encoded envelope stays within `budget`; the first item is always
    returned, bounded to the room left. Returns how many items were taken."""
    used = _encoded_size(envelope)
    for index, item in enumerate(items):
        room = budget - used - 1  # One separating comma.
        if envelope["items"] and _encoded_size(item) > room:
            return index
        if not envelope["items"]:
            item = _bounded_row(item, max(room, _MIN_ROW_BYTES))
        envelope["items"].append(item)
        used += _encoded_size(item) + (1 if index else 0)
    return len(items)


def _section_items(full: Mapping[str, Any], section: str) -> list[Any]:
    if section == "routes":
        return list(full["configured_model_routes"])
    if section == "presets":
        return list(full["engine_presets"]["presets"])
    if section == "workers":
        return list(full["private_workers"])
    return list(full["resources"].get("active_leases", []))


def _counts(rows, field) -> dict[str, int]:
    found: dict[str, int] = {}
    for row in rows:
        key = str(row.get(field))
        found[key] = found.get(key, 0) + 1
    return dict(sorted(found.items()))


def _fleet_status_summary(full: Mapping[str, Any]) -> dict[str, Any]:
    routes = full["configured_model_routes"]
    workers = full["private_workers"]
    presets = full["engine_presets"]
    resources = full["resources"]
    scheduler = full["global_scheduler_waiting"]

    def route_row(route):
        row = {key: route.get(key) for key in ("route_ref", "provider_id", "model", "request_readiness_state",
                                               "active_invocation_count", "queued_invocation_count", "capacity")}
        if route.get("waiting_jobs"):
            row["waiting_jobs"] = route["waiting_jobs"][:4]
        if route.get("active_calls"):
            row["active_calls"] = route["active_calls"][:4]
        for key in ("account_access", "account_access_at_ns"):
            if key in route:
                row[key] = route[key]
        return row

    def worker_row(worker):
        return {key: worker.get(key) for key in ("worker_id", "generation", "component_id", "state",
                                                 "request_readiness_state", "has_failure")}

    lists = {
        "running": [route_row(route) for route in routes
                    if (route.get("active_invocation_count") or 0) > 0
                    or (route.get("queued_invocation_count") or 0) > 0],
        "loaded_routes": [route_row(route) for route in routes if route.get("route_published") is True],
        "loaded_workers": [worker_row(worker) for worker in workers if worker.get("request_ready") is True],
        "problem_routes": [route_row(route) for route in routes
                           if route.get("health_state") == "unhealthy"
                           or route.get("request_readiness_state") in _ROUTE_PROBLEM_STATES],
        "problem_workers": [worker_row(worker) for worker in workers
                            if worker.get("has_failure") or worker.get("state") in _WORKER_PROBLEM_STATES],
        "problem_presets": [{key: preset.get(key) for key in ("preset_id", "qualification_state",
                                                               "installation_state")}
                            for preset in presets["presets"]
                            if preset.get("qualification_state") == "catalog_changed"
                            or preset.get("installation_state") == "partial"],
    }
    pressure = resources.get("reservation_pressure") or {}
    result = {
        "schema_version": full["schema_version"],
        "projection_id": full["projection_id"],
        "view": "summary",
        "projection_sha256": full["projection_sha256"],
        "request_readiness_state": full["request_readiness_state"],
        "counts": {
            "engine_presets": presets["preset_count"],
            "engine_presets_by_qualification": presets["qualification_counts"],
            "engine_presets_by_installation": presets["installation_counts"],
            "configured_model_routes": full["configured_model_route_count"],
            "model_routes_by_readiness": _counts(routes, "request_readiness_state"),
            "model_route_statuses": full["model_route_status_count"],
            "private_workers_in_page": full["private_worker_count_in_page"],
            "private_workers_have_more": full["private_workers_have_more"],
            "private_workers_by_state": _counts(workers, "state"),
            "request_ready_private_workers": full["request_ready_private_worker_count"],
            "resource_leases": resources.get("active_count", len(resources.get("active_leases", []))),
        },
        "resources": {
            "authority_available": resources.get("authority_available"),
            "cleanup_required_count": resources.get("cleanup_required_count"),
            "reservation_pressure_state": pressure.get("state"),
            "maximum_reserved_ratio_millionths": pressure.get("maximum_reserved_ratio_millionths"),
            "ready_but_unadmitted_count": resources.get("ready_but_unadmitted_count"),
        },
        # Bounded by the caller's scheduler_limit (1 for a model unless it asks for more); pages as before.
        "global_scheduler_waiting": scheduler,
        "known_incomplete_dimensions": full["known_incomplete_dimensions"],
        "detail_requests": FLEET_STATUS_DETAIL_WORDS,
        "mutates_state": False,
        "starts_models": False,
    }
    limit = FLEET_STATUS_SUMMARY_LIST_LIMIT
    while True:
        for name, rows in lists.items():
            result[name] = rows[:limit]
            result[name + "_more"] = max(0, len(rows) - limit)
        if _encoded_size(result) <= FLEET_STATUS_SUMMARY_BYTES:
            return result
        if limit == 0:
            break
        limit //= 2

    coordinates = scheduler.get("source_coordinates", [])
    shown = len(coordinates)
    while shown:
        shown //= 2
        result["global_scheduler_waiting"] = {
            **scheduler,
            "source_coordinates": coordinates[:shown],
            "source_coordinates_omitted": len(coordinates) - shown,
        }
        if _encoded_size(result) <= FLEET_STATUS_SUMMARY_BYTES:
            break
    return result


def fleet_status_view(full: Mapping[str, Any], payload: Mapping[str, Any], *, default_view: str) -> dict[str, Any]:
    """L3: one view of a whole InferenceFleetStatusProjection.project() answer. ValueError names a bad request."""
    view = payload.get("view", default_view)
    if view not in FLEET_STATUS_VIEWS:
        raise ValueError("view is one of " + ", ".join(FLEET_STATUS_VIEWS))
    named = [key for key in ("route_ref", "preset_id", "worker_id") if key in payload]
    if view != "detail" and named:
        raise ValueError(named[0] + ' needs "view":"detail"')
    if view != "page" and ("section" in payload or "offset" in payload):
        raise ValueError('section and offset need "view":"page"')
    if view == "full":
        return dict(full)
    if view == "summary":
        return _fleet_status_summary(full)
    if view == "detail":
        if len(named) != 1 or not isinstance(payload[named[0]], str) or not payload[named[0]]:
            raise ValueError("detail takes exactly one of route_ref, preset_id or worker_id")
        key, wanted = named[0], payload[named[0]]
        section = {"route_ref": "routes", "preset_id": "presets", "worker_id": "workers"}[key]
        found = [item for item in _section_items(full, section) if item.get(key) == wanted]
        if not found:
            raise LookupError(f"No {key} {wanted!r} in the fleet status")
        detail = {"schema_version": full["schema_version"], "view": "detail", "projection_sha256":
                  full["projection_sha256"], key: str(wanted)[:256], "items": [], "items_more": 0,
                  "mutates_state": False}
        taken = _bounded_items(detail, found, FLEET_STATUS_DETAIL_BYTES - 32)  # Room for items_more's digits.
        detail["items_more"] = len(found) - taken
        return detail
    section = payload.get("section")
    if section not in FLEET_STATUS_PAGE_SECTIONS:
        raise ValueError("section is one of " + ", ".join(FLEET_STATUS_PAGE_SECTIONS))
    offset = payload.get("offset", 0)
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset is a non-negative integer")
    items = _section_items(full, section)
    page = {"schema_version": full["schema_version"], "view": "page", "section": section,
            "projection_sha256": full["projection_sha256"], "total": len(items), "offset": offset,
            "items": [], "next_offset": None, "mutates_state": False}
    # 32 bytes of room for next_offset's digits.
    end = offset + _bounded_items(page, items[offset:offset + FLEET_STATUS_PAGE_ITEMS], FLEET_STATUS_PAGE_BYTES - 32)
    page["next_offset"] = end if end < len(items) else None
    return page


__all__ = [
    "FLEET_STATUS_DETAIL_WORDS",
    "FLEET_STATUS_VIEWS",
    "INFERENCE_FLEET_STATUS_SCHEMA_VERSION",
    "InferenceFleetStatusError",
    "InferenceFleetStatusProjection",
    "MAX_FLEET_STATUS_MODEL_ROUTES",
    "MAX_FLEET_STATUS_PRIVATE_WORKERS",
    "MAX_FLEET_STATUS_RESOURCE_LEASES",
    "fleet_status_view",
]
