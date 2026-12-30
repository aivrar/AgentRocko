"""Frontend-neutral optional-component discovery and management services."""

from __future__ import annotations

import hashlib
import inspect
import json
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from . import browser_isolated_runtime
from .endpoint_configuration_service import (
    READ_ACTIONS as ENDPOINT_READ_ACTIONS,
    EFFECT_ACTIONS as ENDPOINT_EFFECT_ACTIONS,
    handle_endpoint_configuration,
)

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .component_pack_acquisition import (
    ComponentPackAcquisitionCancelled,
    ComponentPackAcquisitionBusy,
    ComponentPackAcquisitionError,
    ComponentPackAcquisitionNotConfirmed,
    ComponentPackAcquisitionTimedOut,
    ComponentPackAcquisitionUnavailable,
    ComponentPackTransportError,
)
from .disk_space import NotEnoughDiskSpace  # storage1
from .component_packs import ComponentPackError, PythonEnvironmentNotBuilt
from .component_transaction import ComponentPlanRejectedError
from .global_scheduler_waiting_projection import GlobalSchedulerWaitingProjection
from .inference_fleet_presets import (
    INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION,
    InferenceFleetPresetCatalog,
    InferenceFleetPresetCatalogError,
    InferenceFleetPresetSelectionError,
)
from .model_read_bounds import MODEL_READ_BOUNDS, bounded_read, take_bound_fields
from .inference_fleet_status import (
    MAX_FLEET_STATUS_PRIVATE_WORKERS,
    InferenceFleetStatusError,
    InferenceFleetStatusProjection,
    fleet_status_view,
)
from .inference_model_contracts import (
    LLAMA_REASONING_EFFORTS,
    InferenceModelContractError,
    InferenceModelLaunchConfiguration,
)
from .inference_model_fleet import (
    InferenceModelFleetConflict,
    InferenceModelFleetError,
    InferenceModelFleetPreflightDeferred,
)
from .inference_model_resolution import InferenceModelResolutionError
from .inference_model_worker import InferenceModelWorkerUnavailable
from .lm_studio_application_service import (
    EFFECT_ACTIONS as LM_STUDIO_EFFECT_ACTIONS,
    READ_ACTIONS as LM_STUDIO_READ_ACTIONS,
    handle_lm_studio,
)
from .inference_team_specs import (
    INFERENCE_TEAM_PLAN_ALGORITHM_VERSION,
    InferenceTeamPlanError,
    InferenceTeamSpecCatalog,
    InferenceTeamSpecCatalogError,
)
from .inference_team_adoption import (
    InferenceTeamAdoptionAuthority,
    InferenceTeamAdoptionError,
)
from .native_component_product import NativeComponentProductError
from .optional_components import (
    MAX_OPTIONAL_COMPONENTS,
    OptionalComponentCatalogError,
    OptionalComponentPlanError,
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    OptionalComponentStateConflictError,
    OptionalComponentStateError,
)
from .product_operation_contracts import (
    MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
    ProductOperationProjectionDirectory,
)
from .shared_dependency_graph import SharedPythonGraph, SharedPythonGraphError
from .vme_media_upload import VmeMediaUploadError
from .log_failure_note import note_failure
from .harness_settings_saved import saved_row, settings_before


# read-bounds: models.fleet reads whose answer grows with the installation (model_read_bounds).
_BOUNDED_FLEET_READS = frozenset({"presets", "routes", "team_catalog", "team_status", "load_presets",
                                  "on_demand.list", "endpoints.status"})
MAX_INSTALLABILITY_BLOCKERS_PER_COMPONENT = 512
MAX_INSTALLATION_PLAN_BLOCKERS = 4096


class NativeComponentManager(Protocol):
    @property
    def qualified_component_ids(self) -> Sequence[str]: ...

    def plan(
        self, component_id: str, *, confirm_expensive: bool = False
    ) -> Mapping[str, Any]: ...

    def install(
        self,
        component_id: str,
        reviewed_bundle: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float,
    ) -> Any: ...
    def plan_release(self, component_id: str) -> Mapping[str, Any]: ...

    def release(
        self,
        component_id: str,
        reviewed_plan: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
    ) -> Any: ...


class ComponentUpdateProvider(Protocol):
    def observe(self) -> Mapping[str, Any]: ...


class GeneralComponentPackManager(Protocol):
    def installation_status(self, operation_id: str, plan_digest: str) -> Mapping[str, Any]: ...

    @property
    def qualified_pack_ids(self) -> Sequence[str]: ...

    def review(
        self,
        component_ids: Sequence[str],
        *,
        confirm_expensive: bool,
        repair_components: Sequence[str] = (),
    ) -> Mapping[str, Any]: ...

    def install(
        self,
        reviewed_bundle: Mapping[str, Any],
        *,
        accepted_license_sha256: Mapping[str, str],
        confirmed: bool,
        operation_id: str,
        cancellation_requested: Callable[[], bool] = lambda: False,
    ) -> Mapping[str, Any]: ...

    @property
    def acquisition_available(self) -> bool: ...

    def acquire(
        self,
        reviewed_bundle: Mapping[str, Any],
        *,
        accepted_license_sha256: Mapping[str, str],
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]: ...

    def recover(self) -> Sequence[Mapping[str, Any]]: ...

    def verify(
        self,
        component_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]: ...

    def set_enabled(
        self,
        component_id: str,
        *,
        enabled: bool,
        operation_id: str,
    ) -> Mapping[str, Any]: ...

    def release(
        self,
        component_id: str,
        *,
        confirmation: str,
        operation_id: str,
    ) -> Mapping[str, Any]: ...


class ResourceSnapshotProvider(Protocol):
    def snapshot(self) -> Mapping[str, Any]: ...


class PrivateWorkerReadProvider(Protocol):
    def inventory_page(
        self,
        *,
        after_worker_id: str | None = None,
        limit: int,
    ) -> Any: ...


class InferenceModelFleetProvider(Protocol):
    def plan_load(
        self, configuration: InferenceModelLaunchConfiguration
    ) -> Mapping[str, Any]: ...

    def load(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        reviewed_plan_sha256: str,
        idempotency_key: str,
        principal_id: str,
        operation_id: str,
        confirmed: bool,
        cancellation_requested: Callable[[], bool] | None = None,
        request_deadline_expired: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]: ...

    def status(self, instance_id: str) -> Mapping[str, Any]: ...

    def list_status(
        self, *, probe_health: bool = True
    ) -> Sequence[Mapping[str, Any]]: ...

    def configured_model_routes(self) -> Sequence[Mapping[str, Any]]: ...

    def release(
        self,
        instance_id: str,
        *,
        idempotency_key: str,
        operation_id: str,
        confirmed: bool,
    ) -> Mapping[str, Any]: ...


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "components.invalid_request",
            "Component request contains unsupported fields: " + ", ".join(unexpected),
            status=400,
        )


def _fleet_launch_payload(payload: Mapping[str, Any], action: str) -> Mapping[str, Any]:
    configuration = payload.get("configuration")
    if not isinstance(configuration, Mapping):
        raise ApplicationServiceError('models.fleet.invalid_request',
            f'{action} requires a configuration object. Send action and configuration; '
            'inference_model_launch is the parser type name, not a payload key. '
            'Read capabilities.local_model_load for the review/load request shapes.', status=400)
    return configuration


def _fleet_fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        guidance = (' For load, use reviewed_plan_sha256 with the plan_sha256 value returned by load_plan.'
                    if payload.get('action') == 'load' and 'plan_sha256' in unexpected else '')
        raise ApplicationServiceError(
            "models.fleet.invalid_request",
            "Fleet-preset request contains unsupported fields: "
            + ", ".join(unexpected)
            + ". Supported fields: " + ", ".join(sorted(allowed)) + guidance,
            status=400,
        )


def _fleet_text(value: Any, name: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ApplicationServiceError(
            "models.fleet.invalid_request",
            f"{name} must be bounded text",
            status=400,
        )
    return value


def _fleet_boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ApplicationServiceError(
            "models.fleet.invalid_request", f"{name} must be boolean", status=400
        )
    return value


def validate_model_route_release_request(payload: Mapping[str, Any]) -> None:
    """Pure release-envelope check shared by the API and preapproval adapter."""
    from .inference_model_fleet import InferenceModelFleetError, _identity
    _fleet_fields(payload, {"action", "instance_id", "idempotency_key", "confirmed"})
    try:
        _identity(_fleet_text(payload.get("instance_id"), "instance_id"), "instance_id")
        if _fleet_boolean(payload.get("confirmed"), "confirmed") is not True:
            raise InferenceModelFleetError("model release requires explicit confirmation")
        if "idempotency_key" in payload:
            _identity(_fleet_text(payload["idempotency_key"], "idempotency_key"), "idempotency_key")
    except InferenceModelFleetError as error:
        raise ApplicationServiceError("models.fleet.invalid_request", str(error), status=400) from error


# ctxfit1: a load refused for its reviewed plan says how to get one (try 64 lost five minutes on the bare words).
_LOAD_PLAN_HINT = "; call load_plan first and pass its plan_sha256 here"


def _fleet_sha256(value: Any, name: str, *, hint: str = "") -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 64:
        raise ApplicationServiceError(
            "models.fleet.invalid_request", f"{name} must be bounded text{hint}", status=400)
    selected = value
    if len(selected) != 64 or any(
        character not in "0123456789abcdef" for character in selected
    ):
        raise ApplicationServiceError(
            "models.fleet.invalid_request",
            f"{name} must be lowercase SHA-256{hint}",
            status=400,
        )
    return selected


def _text(value: Any, name: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ApplicationServiceError(
            "components.invalid_request", f"{name} must be bounded text", status=400
        )
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ApplicationServiceError(
            "components.invalid_request", f"{name} must be boolean", status=400
        )
    return value


def _component_ids(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ApplicationServiceError(
            "components.invalid_request", "component_ids must be an array", status=400
        )
    if len(value) > MAX_OPTIONAL_COMPONENTS:
        raise ApplicationServiceError(
            "components.invalid_request", "component_ids exceeds its bound", status=400
        )
    result = [_text(item, "component_id") for item in value]
    if len(result) != len(set(result)):
        raise ApplicationServiceError(
            "components.invalid_request", "component_ids must be unique", status=400
        )
    return result


def _public_install_receipt(value: Any) -> Mapping[str, Any]:
    raw = value.as_dict() if callable(getattr(value, "as_dict", None)) else value
    if not isinstance(raw, Mapping):
        raise TypeError("native component manager returned a non-object receipt")
    result = dict(raw)
    if "artifact_path" in result:
        result["artifact_path"] = None
        result["artifact_path_redacted"] = True
    return result


def _plain_json_object(value: Mapping[str, Any], name: str) -> dict[str, Any]:
    """Return the mutable JSON shape expected by native lifecycle validators.

    Application service requests are recursively frozen after ingress so handlers
    cannot mutate shared request state.  Native reviewed plans are subsequently
    compared with freshly generated JSON plans, whose arrays are lists.  Restore
    only that ordinary JSON representation at this explicit boundary.
    """

    def clone(item: Any) -> Any:
        if isinstance(item, Mapping):
            result: dict[str, Any] = {}
            for key, nested in item.items():
                if not isinstance(key, str):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        f"{name} contains a non-text object key",
                        status=400,
                    )
                result[key] = clone(nested)
            return result
        if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
            return [clone(nested) for nested in item]
        if item is None or isinstance(item, (str, bool, int, float)):
            return item
        raise ApplicationServiceError(
            "components.invalid_request",
            f"{name} contains a non-JSON value",
            status=400,
        )

    cloned = clone(value)
    if not isinstance(cloned, dict):
        raise AssertionError("mapping JSON clone did not return an object")
    return cloned


def _payload_states(native_manager: Any, pack_manager: Any) -> dict[str, Any]:
    """Baby step 8 (W2a C5): {"payload_states": {component_id: {"state", "words"}}} for components whose bundled
    files the payload home would provide; nothing when there are none (the capabilities read as before). Stat calls
    only. A failure here never fails the catalog."""
    from .payload_home import STATE_WORDS
    states: dict[str, str] = {}
    for manager, attribute in ((native_manager, "payload_states"), (pack_manager, "payload_pack_states")):
        source = getattr(manager, attribute, None) if manager is not None else None
        try:
            found = source() if callable(source) else source
            states.update({key: value for key, value in dict(found or {}).items() if value in STATE_WORDS})
        except Exception:  # noqa: BLE001
            continue
    if not states:
        return {}
    return {"payload_states": {key: {"state": value, "words": STATE_WORDS[value]}
                               for key, value in sorted(states.items())}}


def _manager_identifiers(
    value: Any,
    *,
    attribute: str,
    known_ids: frozenset[str],
) -> frozenset[str]:
    raw = getattr(value, attribute, None)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise TypeError(f"{attribute} must be an identifier sequence")
    if len(raw) > len(known_ids):
        raise TypeError(f"{attribute} exceeds the catalog identifier bound")
    identifiers: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item or len(item) > 256:
            raise TypeError(f"{attribute} contains an invalid identifier")
        identifiers.append(item)
    if len(identifiers) != len(set(identifiers)):
        raise TypeError(f"{attribute} must not contain duplicates")
    unknown = sorted(set(identifiers) - known_ids)
    if unknown:
        raise TypeError(
            f"{attribute} contains unknown identifiers: {', '.join(unknown)}"
        )
    return frozenset(identifiers)


def _installed_target_matches(
    entry: Mapping[str, Any] | None, target: Mapping[str, Any]
) -> bool:
    if entry is None or entry.get("status") != "installed":
        return False
    version = target["version"]
    ref = target["ref"]
    return bool(
        (version is None or entry.get("installed_version") == version)
        and (ref is None or entry.get("installed_ref") == ref)
    )


def _activatable_group_ids(pack_manager: Any) -> frozenset[str]:
    source = getattr(pack_manager, "shared_group_activations", None)
    found = source() if callable(source) else None
    return frozenset(found) if isinstance(found, Mapping) else frozenset()


def _component_installability_projection(
    catalog: Mapping[str, Any],
    state: Mapping[str, Any],
    *,
    qualified_native_ids: frozenset[str],
    qualified_pack_ids: frozenset[str],
    shared_python_group_ids: frozenset[str],
    native_driver_composed: bool,
    pack_driver_composed: bool,
    isolated_python_driver_composed: bool = False,
    activatable_group_ids: frozenset[str] = frozenset(),
    isolated_ready_ids: frozenset[str] = frozenset(),
) -> dict[str, dict[str, Any]]:
    """Project executable lifecycle truth without probing or mutating runtimes."""

    components = {item["id"]: item for item in catalog["components"]}
    groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}
    installed_components = state["components"]
    installed_groups = state["shared_dependency_groups"]
    resolved: dict[str, dict[str, Any]] = {}
    resolving: set[str] = set()

    def blocker(code: str, subject_id: str) -> dict[str, str]:
        return {"code": code, "subject_id": subject_id}

    def resolve(component_id: str) -> dict[str, Any]:
        existing = resolved.get(component_id)
        if existing is not None:
            return existing
        if component_id in resolving:
            # Catalog validation should reject cycles. Keep this read plane fail-closed
            # if a corrupt in-memory catalog reaches it anyway.
            return {
                "status": "blocked",
                "lifecycle": "unavailable",
                "action_required": True,
                "qualified_lock_available": False,
                "driver_available": False,
                "shared_groups_ready": False,
                "blockers": [blocker("dependency_cycle", component_id)],
                "omitted_blocker_count": 0,
                "automatic_execution": False,
            }
        resolving.add(component_id)
        component = components[component_id]
        target = component["target"]
        action_required = not _installed_target_matches(
            installed_components.get(component_id), target
        )
        install_method = component["install_method"]
        if install_method == "built_in":
            lifecycle = "built_in"
            lock_available = True
            driver_available = True
            action_required = False
        elif install_method == "native_archive":
            lifecycle = "native_archive"
            lock_available = component_id in qualified_native_ids
            driver_available = native_driver_composed and lock_available
        elif component_id in qualified_pack_ids:
            lifecycle = "component_pack"
            lock_available = True
            driver_available = pack_driver_composed and (
                install_method != "isolated_python" or isolated_python_driver_composed
            )
        elif target["qualification_status"] == "qualified":
            lifecycle = "candidate_rootfs"
            lock_available = False
            driver_available = False
        else:
            lifecycle = "unavailable"
            lock_available = False
            driver_available = False

        blockers: list[dict[str, str]] = []
        if target["qualification_status"] != "qualified":
            blockers.append(blocker("target_not_qualified", component_id))
        if action_required and not lock_available:
            blockers.append(blocker("qualified_component_lock_missing", component_id))
        if action_required and lock_available and not driver_available:
            blockers.append(blocker("lifecycle_driver_unavailable", component_id))
        if action_required and lifecycle == "candidate_rootfs":
            blockers.append(
                blocker("whole_product_replacement_driver_unavailable", component_id)
            )

        shared_groups_ready = True
        for group_id in component["shared_dependency_groups"]:
            group = groups[group_id]
            group_target = group["target"]
            group_satisfied = _installed_target_matches(
                installed_groups.get(group_id), group_target
            )
            if group_target["qualification_status"] != "qualified":
                shared_groups_ready = False
                blockers.append(
                    blocker("shared_dependency_group_not_qualified", group_id)
                )
                continue
            if group["kind"] == "python" and group_id not in shared_python_group_ids:
                shared_groups_ready = False
                blockers.append(
                    blocker("shared_dependency_group_not_in_build_graph", group_id)
                )
                continue
            can_activate = (
                lifecycle in {"component_pack", "built_in"}
                and group_id in activatable_group_ids
            )
            if not group_satisfied and group_id not in qualified_pack_ids and not can_activate:
                shared_groups_ready = False
                blockers.append(
                    blocker("shared_dependency_activation_unavailable", group_id)
                )

        for dependency_id in component["depends_on"]:
            dependency = resolve(dependency_id)
            if dependency["status"] != "ready":
                blockers.append(blocker("dependency_not_installable", dependency_id))
                if components[dependency_id]["install_method"] == "built_in":
                    blockers.extend(dependency["blockers"])

        # Preserve first-cause order while preventing repeated blocker noise.
        unique_blockers: list[dict[str, str]] = []
        seen_blockers: set[tuple[str, str]] = set()
        for item in blockers:
            key = (item["code"], item["subject_id"])
            if key not in seen_blockers:
                seen_blockers.add(key)
                unique_blockers.append(item)
        omitted_blocker_count = max(
            len(unique_blockers) - MAX_INSTALLABILITY_BLOCKERS_PER_COMPONENT,
            0,
        )
        visible_blockers = unique_blockers[:MAX_INSTALLABILITY_BLOCKERS_PER_COMPONENT]
        result = {
            "status": "ready" if not unique_blockers else "blocked",
            "lifecycle": lifecycle,
            "action_required": action_required,
            "qualified_lock_available": lock_available,
            "driver_available": driver_available,
            "shared_groups_ready": shared_groups_ready,
            "blockers": visible_blockers,
            "omitted_blocker_count": omitted_blocker_count,
            "automatic_execution": False,
        }
        if component_id in isolated_ready_ids:
            # A verified runtime beside AR serves this component; installed state is left as it is.
            result.update(status="ready", action_required=False, shared_groups_ready=True,
                          blockers=[], omitted_blocker_count=0)
        resolving.remove(component_id)
        resolved[component_id] = result
        return result

    for entry_id in components:
        resolve(entry_id)
    return resolved


def _isolated_ready_component_ids() -> frozenset[str]:
    runtime, _reason = browser_isolated_runtime.discover()
    return frozenset() if runtime is None else frozenset({browser_isolated_runtime.COMPONENT_ID})


def _plan_with_installability(
    plan: Mapping[str, Any],
    installability: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    result = dict(plan)
    selection_ready = bool(result["execution_ready"])
    rows: list[dict[str, Any]] = []
    remaining_detail_budget = MAX_INSTALLATION_PLAN_BLOCKERS
    for component_id in result["resolved_components"]:
        row = {"id": component_id, **dict(installability[component_id])}
        all_row_blockers = list(row["blockers"])
        row["blockers"] = all_row_blockers[:remaining_detail_budget]
        row["omitted_blocker_count"] = int(row["omitted_blocker_count"]) + (
            len(all_row_blockers) - len(row["blockers"])
        )
        remaining_detail_budget -= len(row["blockers"])
        rows.append(row)
    blockers: list[dict[str, Any]] = []
    omitted_blocker_count = sum(int(row["omitted_blocker_count"]) for row in rows)
    for row in rows:
        for item in row["blockers"]:
            if len(blockers) < MAX_INSTALLATION_PLAN_BLOCKERS:
                blockers.append({"component_id": row["id"], **dict(item)})
            else:
                omitted_blocker_count += 1
    installability_blocked = any(row["status"] != "ready" for row in rows)
    installation_ready = selection_ready and not installability_blocked
    result["selection_ready"] = selection_ready
    result["installation"] = {
        "ready": installation_ready,
        "automatic_execution": False,
        "components": rows,
        "blockers": blockers,
        "omitted_blocker_count": omitted_blocker_count,
    }
    result["blocked"] = bool(result["blocked"] or installability_blocked)
    result["execution_ready"] = installation_ready
    digest_value = {key: value for key, value in result.items() if key != "plan_digest"}
    digest_payload = json.dumps(
        digest_value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    result["plan_digest"] = "sha256:" + hashlib.sha256(digest_payload).hexdigest()
    return result


def _first_run_projection(
    catalog: Mapping[str, Any],
    state: Mapping[str, Any],
    installability: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    installed = state["components"]
    offers = []
    remaining_detail_budget = MAX_INSTALLATION_PLAN_BLOCKERS
    for component in catalog["components"]:
        if component["install_method"] == "built_in":
            continue
        entry = installed.get(component["id"])
        component_installability = dict(installability[component["id"]])
        all_component_blockers = list(component_installability["blockers"])
        component_installability["blockers"] = all_component_blockers[
            :remaining_detail_budget
        ]
        component_installability["omitted_blocker_count"] = int(
            component_installability["omitted_blocker_count"]
        ) + (len(all_component_blockers) - len(component_installability["blockers"]))
        remaining_detail_budget -= len(component_installability["blockers"])
        offers.append(
            {
                "id": component["id"],
                "display_name": component["display_name"],
                "kind": component["kind"],
                "description": component["description"],
                "installed_status": "absent" if entry is None else entry["status"],
                "selected_by_default": False,
                "starts_automatically": False,
                "activation_policy": "on_demand",
                "expensive": component["expensive"],
                "requires_build": component["requires_build"],
                "install_method": component["install_method"],
                "target": dict(component["target"]),
                "estimate": dict(component["estimate"]),
                "compatibility": dict(component["compatibility"]),
                "depends_on": list(component["depends_on"]),
                "shared_dependency_groups": list(component["shared_dependency_groups"]),
                "capabilities": list(component["capabilities"]),
                "installability": component_installability,
                "license": {
                    "status": "unknown",
                    "identifier": None,
                    "acceptance_required": None,
                },
                "hardware": {"status": "unknown", "requirements": []},
                "cost": {
                    "status": "unknown",
                    "estimated_microunits": None,
                },
            }
        )
    return {
        "schema_version": 1,
        "product_id": "agent-rocko",
        "base_install": "lean",
        "python": dict(catalog["python"]),
        "unselected_downloads_or_starts": False,
        "explicit_selection_required": True,
        "offers": offers,
        "shared_dependency_groups": [
            dict(item) for item in catalog["shared_dependency_groups"]
        ],
        "state_revision": state["revision"],
        "catalog_changed": state["catalog_changed"],
        "restart_needed": _python_restart_needed(),
    }


def _python_restart_needed() -> bool:
    """Baby step 8 (W5): the selected Python environment is not the one this server started in."""
    from .python_environment_use import restart_needed
    try:
        return restart_needed()
    except Exception as error:
        note_failure("components.python_restart_check_failed",
                     "Whether the selected Python environment needs a restart could not be checked, so none is shown.",
                     component="component_application_services", error=error,
                     code="components.python_restart_check_failed")
        return False


def _application_error(error: Exception) -> ApplicationServiceError:
    from .component_setup_jobs import ComponentSetupBusy
    if isinstance(error, ComponentSetupBusy):
        return ApplicationServiceError('components.busy', str(error), status=409)
    from .upstream_component_releases import UpstreamReleaseUnavailable
    if isinstance(error, UpstreamReleaseUnavailable):
        if error.reason == "cancelled":
            return ApplicationServiceError("components.cancelled", str(error), status=409)
        if error.reason != "lookup_failed":
            return ApplicationServiceError("components.upstream_not_supported", str(error), status=409)
        return ApplicationServiceError(
            "components.upstream_unavailable", str(error), status=503
        )
    if isinstance(error, ApplicationServiceError):
        return error
    from .job_document_store import JobDocumentConflict
    if isinstance(error, PermissionError):
        return ApplicationServiceError("components.forbidden", str(error), status=403)
    if isinstance(error, JobDocumentConflict):
        return ApplicationServiceError("components.revision_conflict", str(error), status=409)
    if isinstance(error, VmeMediaUploadError):
        return ApplicationServiceError(
            error.code.replace("vme.", "components."), str(error), status=error.status
        )
    from .native_component_usage import NativeComponentInUse
    from .component_transaction import ComponentExecutionLockBusy
    if isinstance(error, (NativeComponentInUse, ComponentExecutionLockBusy)):
        return ApplicationServiceError("components.busy", str(error), status=409)
    if isinstance(error, OptionalComponentStateConflictError):
        return ApplicationServiceError(
            "components.revision_conflict", str(error), status=409
        )
    if isinstance(error, ComponentPackAcquisitionBusy):
        return ApplicationServiceError("components.busy", str(error), status=409)
    if isinstance(error, ComponentPackAcquisitionCancelled):
        if getattr(error, "cleanup_incomplete", False):
            return ApplicationServiceError("components.cleanup_incomplete", "Download cancellation reached the operation but cleanup is incomplete; reconcile before retrying", status=409)
        return ApplicationServiceError("components.cancelled", str(error), status=409)
    if isinstance(error, ComponentPackAcquisitionNotConfirmed):
        return ApplicationServiceError(
            "components.confirmation_required", str(error), status=409
        )
    if isinstance(error, ComponentPackAcquisitionUnavailable):
        return ApplicationServiceError(
            "components.pack_acquisition_unavailable", str(error), status=503
        )
    if isinstance(error, ComponentPackAcquisitionTimedOut):
        return ApplicationServiceError(
            "components.pack_acquisition_timeout", error.public_message, status=503
        )
    if isinstance(error, ComponentPackAcquisitionError):
        return ApplicationServiceError(
            "components.pack_acquisition_failed",
            error.public_message if isinstance(error, (ComponentPackTransportError, NotEnoughDiskSpace))
            else "Qualified component-pack acquisition failed",
            status=503,
        )
    if isinstance(error, PythonEnvironmentNotBuilt):
        return ApplicationServiceError("components.python_environment_not_built", str(error), status=503)
    if isinstance(
        error,
        (
            OptionalComponentCatalogError,
            OptionalComponentPlanError,
            OptionalComponentStateError,
            SharedPythonGraphError,
            NativeComponentProductError,
            ComponentPackError,
            ComponentPlanRejectedError,
            TypeError,
            ValueError,
        ),
    ):
        return ApplicationServiceError(
            "components.request_rejected", str(error), status=409
        )
    return ApplicationServiceError(
        "components.operation_failed", "Component operation failed", status=503
    )


# planfix1: said only when at least one listed route has worker_images.
IMAGE_WORKER_WORDS = (" A worker on a route marked worker_images makes pictures itself with AR's image tools: plan a "
                      "page and its picture as ONE worker step on that route, name the picture's path (.png) in "
                      "editable_paths with the page, ask for the picture in the goal, and start ComfyUI before that "
                      "step (the worker cannot start it); don't make the picture yourself first.")
# imgfix4 (A): with "A worker's image tool starts ComfyUI when none is running" on (the default), the worker's tool
# starts it, so the lead plans the one step and starts nothing; the words above stay for the setting off.
IMAGE_WORKER_SELF_START_WORDS = (" A worker on a route marked worker_images makes pictures itself with AR's image "
                                 "tools, and its image tool starts ComfyUI itself when none is running: plan a page "
                                 "and its picture as ONE worker step on that route, name the picture's path (.png) in "
                                 "editable_paths with the page and ask for the picture in the goal. Do not start "
                                 "ComfyUI first and don't make the picture yourself.")


def image_worker_words(worker_comfy_starts) -> str:
    """imgfix4 (A): the lead's image words for the setting as it is at this read; unreadable reads as off."""
    try:
        starts = worker_comfy_starts is not None and worker_comfy_starts() is True
    except Exception as error:
        note_failure("models.worker_comfy_start_setting_failed",
                     "The setting for whether a worker's image tool starts ComfyUI itself could not be read, so it is treated as off.",
                     component="component_application_services", error=error,
                     code="models.worker_comfy_start_setting_unreadable")
        starts = False
    return IMAGE_WORKER_SELF_START_WORDS if starts else IMAGE_WORKER_WORDS


def build_component_application_service_bindings(
    state_authority: OptionalComponentStateAuthority,
    *,
    native_manager: NativeComponentManager | None = None,
    upstream_update_provider: ComponentUpdateProvider | None = None,
    pack_manager: GeneralComponentPackManager | None = None,
    component_setup_jobs: Any | None = None,
    runtime_updates: Any | None = None,
    model_harness: Any | None = None,
    resource_provider: ResourceSnapshotProvider | None = None,
    private_worker_provider: PrivateWorkerReadProvider | None = None,
    model_fleet_manager: InferenceModelFleetProvider | None = None,
    lm_studio_manager: Any | None = None,
    native_cli_auth: Any | None = None,
    lm_studio_unavailable_reason: str | None = None,
    model_route_resolver: Any | None = None,
    endpoint_configuration_manager: Any | None = None,
    team_adoption_authority: InferenceTeamAdoptionAuthority | None = None,
    capability_status_provider: (
        Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]] | None
    ) = None,
    operation_directory: ProductOperationProjectionDirectory | None = None,
    image_worker_routes: Callable[[], Any] | None = None,
    mediated_image_routes: Callable[[Any], Any] | None = None,  # imgroute1: marks from the listing's own rows.
    worker_comfy_starts: Callable[[], bool] | None = None,  # imgfix4 (A): the setting, read when the words are built.
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind read/planning and the qualified native lifecycle to the catalog."""

    if not isinstance(state_authority, OptionalComponentStateAuthority):
        raise TypeError("state_authority must be OptionalComponentStateAuthority")
    if native_manager is not None:
        for name in ("plan", "install", "plan_release", "release"):
            if not callable(getattr(native_manager, name, None)):
                raise TypeError(
                    "native_manager does not implement the required protocol"
                )
    if upstream_update_provider is not None and not callable(
        getattr(upstream_update_provider, "observe", None)
    ):
        raise TypeError("upstream_update_provider does not implement observe")
    if pack_manager is not None:
        for name in (
            "review",
            "acquire",
            "install",
            "recover",
            "verify",
            "set_enabled",
            "release",
        ):
            if not callable(getattr(pack_manager, name, None)):
                raise TypeError("pack_manager does not implement the required protocol")
    if resource_provider is not None and not callable(
        getattr(resource_provider, "snapshot", None)
    ):
        raise TypeError("resource_provider does not implement snapshot")
    if private_worker_provider is not None and not callable(
        getattr(private_worker_provider, "inventory_page", None)
    ):
        raise TypeError("private_worker_provider has no bounded inventory read plane")
    if model_fleet_manager is not None:
        for name in (
            "plan_load",
            "load",
            "status",
            "list_status",
            "configured_model_routes",
            "release",
        ):
            if not callable(getattr(model_fleet_manager, name, None)):
                raise TypeError(
                    "model_fleet_manager does not implement the required protocol"
                )
    if team_adoption_authority is not None and not isinstance(
        team_adoption_authority, InferenceTeamAdoptionAuthority
    ):
        raise TypeError(
            "team_adoption_authority must be InferenceTeamAdoptionAuthority or null"
        )
    if capability_status_provider is not None and not callable(
        capability_status_provider
    ):
        raise TypeError("capability_status_provider must be callable or null")
    if operation_directory is not None and not isinstance(
        operation_directory, ProductOperationProjectionDirectory
    ):
        raise TypeError(
            "operation_directory must be ProductOperationProjectionDirectory or null"
        )
    planner = OptionalComponentPlanner(
        state_authority.catalog,
        operation_log=state_authority.operation_log,
    )
    native_generations_provider = getattr(native_manager, "generation_bindings", None)
    fleet_presets = InferenceFleetPresetCatalog(
        optional_component_catalog=state_authority.catalog,
        native_generations_provider=(
            native_generations_provider if callable(native_generations_provider) else None
        ),
    )
    harness_runtime = (
        None if model_harness is None else getattr(model_harness, "runtime", None)
    )
    team_specs = InferenceTeamSpecCatalog(
        fleet_presets,
        routing_policy=(
            None
            if harness_runtime is None
            else getattr(harness_runtime, "routing_policy", None)
        ),
    )
    if (
        team_adoption_authority is not None
        and team_adoption_authority.routing_policy.as_dict()
        != team_specs.routing_policy.as_dict()
    ):
        raise TypeError(
            "team planning and adoption routing policies must be identical"
        )
    fleet_status = InferenceFleetStatusProjection(fleet_presets)
    scheduler_waiting = (
        None
        if operation_directory is None
        else GlobalSchedulerWaitingProjection(operation_directory)
    )
    python_graph = SharedPythonGraph()
    catalog_components = {
        item["id"]: item for item in state_authority.catalog["components"]
    }
    catalog_groups = {
        item["id"]: item for item in state_authority.catalog["shared_dependency_groups"]
    }
    known_catalog_ids = frozenset({*catalog_components, *catalog_groups})
    qualified_native_ids = (
        frozenset()
        if native_manager is None
        else _manager_identifiers(
            native_manager,
            attribute="qualified_component_ids",
            known_ids=frozenset(catalog_components),
        )
    )
    for component_id in qualified_native_ids:
        component = catalog_components[component_id]
        if (
            component["install_method"] != "native_archive"
            or component["target"]["qualification_status"] != "qualified"
        ):
            raise TypeError(
                "qualified_component_ids must identify qualified native archives"
            )
    qualified_pack_ids = (
        frozenset()
        if pack_manager is None
        else _manager_identifiers(
            pack_manager,
            attribute="qualified_pack_ids",
            known_ids=known_catalog_ids,
        )
    )
    for entry_id in qualified_pack_ids:
        entry = catalog_components.get(entry_id, catalog_groups.get(entry_id))
        if entry is None or entry["target"]["qualification_status"] != "qualified":
            raise TypeError(
                "qualified_pack_ids must identify qualified catalog entries"
            )
    pack_acquisition_available = False
    if pack_manager is not None:
        raw_acquisition_available = pack_manager.acquisition_available
        if not isinstance(raw_acquisition_available, bool):
            raise TypeError("pack_manager.acquisition_available must be boolean")
        pack_acquisition_available = raw_acquisition_available
    shared_python_group_ids = frozenset(python_graph.roots)

    def selected_read_view():
        releases = getattr(runtime_updates, "latest_releases", None)
        return (state_authority.catalog, state_authority.observe()) if releases is None else releases.scopes.read_view(state_authority)

    def selected_presets():
        catalog, state = selected_read_view()
        presets = fleet_presets if catalog is state_authority.catalog else InferenceFleetPresetCatalog(
            optional_component_catalog=catalog,
            catalog=fleet_presets.catalog,
            native_generations_provider=(
                native_generations_provider if callable(native_generations_provider) else None
            ),
        )
        return presets, state

    def installability_for(state: Mapping[str, Any], catalog=None) -> dict[str, dict[str, Any]]:
        selected_native = frozenset() if catalog is None else frozenset(row["id"] for row in catalog["components"]
            if row["install_method"] == "native_archive" and row["target"]["source"] == "config/product/component-locks/optional-release.json")
        return _component_installability_projection(
            state_authority.catalog if catalog is None else catalog,
            state,
            qualified_native_ids=qualified_native_ids | selected_native,
            qualified_pack_ids=qualified_pack_ids,
            shared_python_group_ids=shared_python_group_ids,
            native_driver_composed=native_manager is not None,
            pack_driver_composed=pack_manager is not None,
            isolated_python_driver_composed=getattr(pack_manager, "isolated_python_available", False) is True,
            activatable_group_ids=_activatable_group_ids(pack_manager),
            isolated_ready_ids=_isolated_ready_component_ids(),
        )

    def configured_model_routes() -> list[dict[str, Any]]:
        if model_route_resolver is not None:
            return [dict(item) for item in model_route_resolver.configured_model_routes()]
        routes = []
        if model_harness is not None:
            runtime = getattr(model_harness, "runtime", None)
            for role in ("worker", "reviewer"):
                participant = getattr(runtime, role, None)
                if role == "reviewer" and participant is None:
                    continue
                route = getattr(participant, "route", None)
                if route is None:
                    raise TypeError("configured model harness route is unavailable")
                capacity = getattr(model_harness, f"{role}_capacity", 1)
                if (
                    isinstance(capacity, bool)
                    or not isinstance(capacity, int)
                    or not 1 <= capacity <= 64
                ):
                    raise TypeError(
                        f"configured model harness {role} capacity is invalid"
                    )
                routes.append(
                    {
                        "route_ref": f"model-route:{role}",
                        "provider_id": route.provider_id,
                        "model": route.model,
                        "privacy": route.privacy,
                        "transport": type(participant).__name__,
                        "supported_roles": (
                            ["reviewer"]
                            if role == "reviewer"
                            else [
                                "orchestrator",
                                "planner",
                                "worker",
                                "coder",
                                "researcher",
                                "browser",
                                "media",
                                "auxiliary",
                                "verification",
                            ]
                        ),
                        "capacity": capacity,
                        "context_tokens": getattr(participant, "context_tokens", None),
                    }
                )
        if model_fleet_manager is not None:
            routes.extend(
                dict(item) for item in model_fleet_manager.configured_model_routes()
            )
        route_refs = [item.get("route_ref") for item in routes]
        if len(route_refs) != len(set(route_refs)):
            raise TypeError("configured model route references must be unique")
        return routes

    def model_route_statuses() -> list[dict[str, Any]]:
        resolved_statuses = getattr(model_route_resolver, "route_statuses", None)
        if callable(resolved_statuses):
            return [dict(item) for item in resolved_statuses()]
        statuses: list[dict[str, Any]] = []
        if model_harness is not None:
            fixed_statuses = getattr(model_harness, "fixed_route_statuses", None)
            if callable(fixed_statuses):
                statuses.extend(dict(item) for item in fixed_statuses())
        # Aggregate status is a hot read plane.  Occupancy and publication
        # truth are manager-owned and require no endpoint probe; active health
        # remains explicit unknown until a caller requests the route-specific
        # health read.
        if model_fleet_manager is not None:
            statuses.extend(
                dict(item)
                for item in model_fleet_manager.list_status(probe_health=False)
            )
        route_refs = [item.get("route_ref") for item in statuses]
        if len(route_refs) != len(set(route_refs)):
            raise TypeError("model route status references must be unique")
        return statuses

    def private_worker_inventory() -> tuple[Sequence[Any], int | None, bool]:
        if private_worker_provider is None:
            return (), None, False
        page = private_worker_provider.inventory_page(
            after_worker_id=None,
            limit=MAX_FLEET_STATUS_PRIVATE_WORKERS,
        )
        return page.workers, page.revision, page.has_more

    def capability_evidence(
        capability_ids: Sequence[str],
    ) -> Mapping[str, Mapping[str, Any]]:
        if capability_status_provider is None:
            raise InferenceTeamAdoptionError(
                "application capability readiness provider is unavailable"
            )
        return capability_status_provider(tuple(sorted(set(capability_ids))))

    def team_plan(payload: Mapping[str, Any]) -> dict[str, Any]:
        result = team_specs.plan(
            team_spec_ref=payload.get("team_spec_ref", ""),
            team_name=payload.get("team_name", ""),
            role_bindings=payload.get("role_bindings", ()),
            resource_admission_class=payload.get("resource_admission_class", "batch"),
            component_state=state_authority.observe(),
            model_routes=configured_model_routes(),
            resource_snapshot=(
                None if resource_provider is None else resource_provider.snapshot()
            ),
        )
        existing_route_apply = (
            team_adoption_authority is not None
            and capability_status_provider is not None
            and result["status"] == "review_ready"
            and result["summary"]["new_route_groups"] == 0
        )
        result["apply_available"] = existing_route_apply
        result["apply_gap"] = (
            None
            if existing_route_apply
            else (
                "New local routes require qualified component installation, exact "
                "model-worker generations, H2 leases, and rollback"
                if result["summary"]["new_route_groups"]
                else "Inference-team adoption authority is not composed"
            )
        )
        return result

    def catalog_plan(component_ids, state, *, confirmed=False):
        # Use the same state snapshot and exact native locks as installation.
        # Managers without native generation support retain their old read path.
        read_generations = getattr(native_manager, "generation_bindings", None)
        generations = (read_generations(planner._resolve(component_ids), state)
                       if callable(read_generations) else None)
        return planner.plan(component_ids, state=state,
                            expensive_work_confirmed=confirmed,
                            native_generations=generations or None)

    def plan(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        component_ids = _component_ids(payload.get("component_ids", []))
        confirmed = payload.get("confirm_expensive", False)
        _boolean(confirmed, "confirm_expensive")
        state = state_authority.observe()
        reviewed = catalog_plan(component_ids, state, confirmed=confirmed)
        return _plan_with_installability(reviewed, installability_for(state))

    def read_handle(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "first_run")
            from .runtime_update_service import READ_ACTIONS as UPDATE_READ, handle_runtime_update
            if action in UPDATE_READ:
                return handle_runtime_update(_context, payload, runtime_updates)
            if action == "capabilities":
                _fields(payload, {"action"})
                current_installability = installability_for(state_authority.observe())
                return {
                    "schema_version": 1,
                    "read_actions": [
                        "availability",
                        "capabilities",
                        "first_run",
                        "pack_acquisition_progress",
                        "pack_installation_status",
                        "setup_list",
                        "setup_status",
                        "catalog",
                        "dependency_graph",
                        "state",
                        "plan",
                        "updates",
                        "runtime_updates",
                        "runtime_update_status",
                        "runtime_update_check",
                    ],
                    "manage_actions": [
                        "plan",
                        "pack_review",
                        "pack_acquire",
                        "pack_file_upload",
                        "pack_install",
                        "setup_start",
                        "setup_cancel",
                        "setup_remove",
                        "pack_recover",
                        "pack_verify",
                        "pack_disable",
                        "pack_enable",
                        "pack_release",
                        "native_review",
                        "native_install",
                        "native_release_plan",
                        "native_release",
                        "runtime_update_check",
                        "runtime_cli_update",
                        "runtime_cli_switch_back",
                        "runtime_native_install",
                        "runtime_update_cancel",
                        "runtime_update_remove",
                    ],
                    "base_is_lean": True,
                    "one_python_default": True,
                    "automatic_expensive_work": False,
                    "native_execution_available": bool(qualified_native_ids),
                    "qualified_native_component_ids": sorted(qualified_native_ids),
                    "current_native_component_ids": sorted(component_id for component_id in catalog_components
                        if getattr(runtime_updates, "latest_releases", None) is not None
                        and runtime_updates.latest_releases.supports(component_id)
                        and catalog_components[component_id]["install_method"] == "native_archive"),
                    "current_python_component_ids": sorted(component_id for component_id in catalog_components
                        if getattr(runtime_updates, "latest_releases", None) is not None
                        and runtime_updates.latest_releases.supports(component_id)
                        and catalog_components[component_id]["install_method"] != "native_archive"
                        and runtime_updates.latest_releases.scopes.pack_manager_factory is not None),
                    "general_pack_lifecycle_available": pack_manager is not None,
                    "general_pack_acquisition_available": (pack_acquisition_available),
                    "general_python_source_and_model_drivers_qualified": (
                        bool(qualified_pack_ids)
                    ),
                    "qualified_general_pack_ids": (sorted(qualified_pack_ids)),
                    "unavailable_bundled_pack_ids": list(getattr(pack_manager, "unavailable_bundled_pack_ids", ())),
                    "qualified_shared_python_build_groups": sorted(python_graph.roots),
                    "installation_ready_component_ids": sorted(
                        component_id
                        for component_id, item in current_installability.items()
                        if item["status"] == "ready"
                    ),
                    "whole_product_replacement_installation_available": False,
                    **_payload_states(native_manager, pack_manager),  # Baby step 8 (W2a C5)
                }
            if action == "availability":
                _fields(payload, {"action", "query", "limit"})
                query = payload.get("query", "")
                limit = payload.get("limit", 50)
                if not isinstance(query, str) or len(query) > 256:
                    raise ValueError("query must be bounded text")
                if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
                    raise ValueError("limit must be between 1 and 100")
                catalog, state = selected_read_view()
                projection = _first_run_projection(catalog, state, installability_for(state, catalog))
                offers = [item for item in projection["offers"]
                          if query.casefold() in (item["id"] + " " + item["display_name"]).casefold()]
                return {"components": [
                    {key: item[key] for key in ("id", "display_name", "installed_status", "installability")}
                    for item in offers[:limit]
                ], "total": len(offers), "truncated": len(offers) > limit,
                    "automatic_execution": False}
            if action == "first_run":
                _fields(payload, {"action"})
                catalog, state = selected_read_view()
                return _first_run_projection(catalog, state, installability_for(state, catalog))
            if action in {"setup_list", "setup_status"}:
                return setup_read(payload)
            if action == "pack_installation_status":
                _fields(payload, {"action", "operation_id", "plan_digest"})
                if pack_manager is None:
                    raise ApplicationServiceError("components.pack_unavailable", "Component pack manager is unavailable", status=503)
                return pack_manager.installation_status(
                    _text(payload.get("operation_id"), "operation_id", maximum=128),
                    _text(payload.get("plan_digest"), "plan_digest", maximum=71),
                )
            if action == "pack_acquisition_progress":
                _fields(payload, {"action", "review_sha256", "operation_id"})
                if pack_manager is None or not pack_acquisition_available:
                    return {"state": "inactive"}
                review_sha256 = _text(payload.get("review_sha256"), "review_sha256", maximum=64)
                operation_id = _text(payload.get("operation_id"), "operation_id", maximum=128)
                return pack_manager.acquisition_progress(review_sha256, operation_id)
            if action == "catalog":
                _fields(payload, {"action"})
                return {
                    "catalog": state_authority.catalog,
                    "catalog_fingerprint": state_authority.catalog_fingerprint,
                }
            if action == "dependency_graph":
                _fields(payload, {"action", "group_ids", "include_environment"})
                raw_group_ids = payload.get("group_ids")
                group_ids = (
                    None if raw_group_ids is None else _component_ids(raw_group_ids)
                )
                include_environment = payload.get("include_environment", True)
                _boolean(include_environment, "include_environment")
                planned_graph = python_graph.plan(group_ids)
                return {
                    "graph": python_graph.config,
                    "plan": planned_graph,
                    "environment": (
                        python_graph.observe(group_ids) if include_environment else None
                    ),
                    "build_only_assembly": True,
                    "live_runtime_mutation": False,
                }
            if action == "state":
                _fields(payload, {"action"})
                return state_authority.observe()
            if action == "plan":
                _fields(payload, {"action", "component_ids", "confirm_expensive"})
                return plan(payload)
            if action == "updates":
                _fields(payload, {"action", "component_ids"})
                state = state_authority.observe()
                requested = payload.get("component_ids")
                if requested is None:
                    component_ids = sorted(
                        component_id
                        for component_id, entry in state["components"].items()
                        if entry["status"] != "absent"
                        and catalog_components[component_id]["install_method"]
                        != "built_in"
                    )
                else:
                    component_ids = _component_ids(requested)
                update_plan = catalog_plan(component_ids, state)
                return {
                    "schema_version": 1,
                    "checked_components": component_ids,
                    "catalog_changed": state["catalog_changed"],
                    "state_revision": state["revision"],
                    "requirements": update_plan["build_update_requirements"],
                    "plan_digest": update_plan["plan_digest"],
                    "automatic_execution": False,
                    "upstream_cli_updates": (
                        None
                        if upstream_update_provider is None
                        else dict(upstream_update_provider.observe())
                    ),
                }
            raise ApplicationServiceError(
                "components.action_unsupported",
                "Component read action is unsupported",
                status=400,
            )
        except Exception as exc:
            raise _application_error(exc) from None

    def fleet_handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        # read-bounds: a model's read of a list that grows with the installation gets a bounded answer (short rows,
        # pages, one whole row by id); pages and API callers that send no bound field get the answer as before.
        action = payload.get("action", "presets")
        if not isinstance(action, str):
            raise ApplicationServiceError(
                "models.fleet.invalid_request",
                "action must be text",
                status=400,
            )
        model_read = (context.mediated_workload_id is not None
                      or context.principal.principal_id.startswith("capsule/"))
        if model_read and action == "lmstudio.status" and not {"view", "instance_id", "before_rowid"} & set(payload):
            payload = {**payload, "view": "compact"}  # The bounded LM Studio read it already has.
        if action not in _BOUNDED_FLEET_READS:
            return _fleet_answer(context, payload)
        payload, request = take_bound_fields(payload)
        answer = _fleet_answer(context, payload)
        if action == "routes" and isinstance(answer, Mapping):
            # routes answers in three shapes: the agent's short list, planning, or the full inventory.
            view = answer.get("view")
            action = None if "selection" in answer else "routes" if view == "short" else (
                "routes.planning" if view == "planning" else "routes.full")
        bound = None if action is None else MODEL_READ_BOUNDS[("models.fleet", action)]
        if bound is None:
            if request:
                raise ApplicationServiceError("models.fleet.invalid_request",
                                              "A route selection answers within its 16 candidates; send no offset, "
                                              "list, item or whole", status=400)
            return answer
        try:
            return bounded_read(bound, answer, request, model_read=model_read)
        except LookupError as exc:
            raise ApplicationServiceError("models.fleet.item_not_found", str(exc), status=404) from None
        except ValueError as exc:
            raise ApplicationServiceError("models.fleet.invalid_request", str(exc), status=400) from None

    def _fleet_answer(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "presets")
            if isinstance(action, str) and action.startswith("on_demand."):
                from .on_demand_models import handle_on_demand
                return handle_on_demand(getattr(model_route_resolver, "on_demand", None), context,
                                        _plain_json_object(payload, "On-demand setup request"))
            if isinstance(action, str) and action.startswith("endpoints."):
                request = _plain_json_object(payload, "Endpoint settings request")
                if action != "endpoints.harness_save":
                    return handle_endpoint_configuration(endpoint_configuration_manager, context, request)
                # set1: the save's own row (what changed, by name); the command_id, which the caller types, is not in it.
                before = settings_before(getattr(endpoint_configuration_manager, "harness_settings", None))
                principal_id = getattr(getattr(context, "principal", None), "principal_id", "") or ""
                chat_fabric = getattr(endpoint_configuration_manager, "chat_fabric", None)
                if principal_id.startswith("capsule/") and chat_fabric is not None and isinstance(before, Mapping):
                    from .harness_settings import normalize_settings
                    from .mediated_tool_contracts import MediatedToolGrantRefused, MediatedToolPermissionDenied
                    from .orchestrator_levels import check_sub_orchestrator_scope, governing
                    try:
                        caller_orq = governing(chat_fabric, principal_id.removeprefix("capsule/"))
                        after_settings = normalize_settings(request.get("settings"))
                        check_sub_orchestrator_scope(chat_fabric, caller_orq, before.get("settings") or {}, after_settings)
                    except (MediatedToolGrantRefused, MediatedToolPermissionDenied) as exc:
                        raise ApplicationServiceError("models.permission_denied", str(exc), status=403) from exc
                    except (TypeError, ValueError, KeyError):
                        pass
                result = handle_endpoint_configuration(endpoint_configuration_manager, context, request)
                saved_row({"request_id": context.request_id, "operation_id": context.operation_id,
                           "workload_id": context.mediated_workload_id},
                          before, result.get("saved") if isinstance(result, Mapping) else None)
                # perm-levels: one row per permission level the save changed, and the same in the answer.
                from .orchestrator_levels import level_rows, remember_saved
                remember_saved(result.get("saved") if isinstance(result, Mapping) else None)  # The new last good read.
                levels = level_rows(context, before, result.get("saved") if isinstance(result, Mapping) else None)
                if levels:
                    result = {**result, "permission_levels_changed": levels}
                return result
            if isinstance(action, str) and action.startswith("cli.auth."):
                from .native_cli_auth_service import handle_cli_auth
                return handle_cli_auth(native_cli_auth, context, payload)
            if isinstance(action, str) and action.startswith("lmstudio."):
                return handle_lm_studio(lm_studio_manager, context,
                                       _plain_json_object(payload, "LM Studio request"),
                                       unavailable_reason=lm_studio_unavailable_reason)
            if action == "capabilities":
                _fleet_fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "actions": [
                        *ENDPOINT_READ_ACTIONS,
                        *ENDPOINT_EFFECT_ACTIONS,
                        "cli.auth.status", "cli.auth.offer", "cli.auth.start", "cli.auth.cancel", "cli.auth.complete",
                        *LM_STUDIO_READ_ACTIONS,
                        *LM_STUDIO_EFFECT_ACTIONS,
                        "capabilities",
                        "presets",
                        "load_presets",
                        "select",
                        "status",
                        "load_plan",
                        "load",
                        "load_preset_save",
                        "on_demand.list", "on_demand.plan", "on_demand.save", "on_demand.remove",
                        "load_preset_delete",
                        "routes",
                        "route_status",
                        "route_release",
                        "team_catalog",
                        "team_plan",
                        "team_apply",
                        "team_status",
                        "team_release",
                    ],
                    "versioned_catalog": True,
                    "deterministic_selection": True,
                    "selection_algorithm_version": (
                        INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION
                    ),
                    "read_only": False,
                    "read_only_actions": [
                        *ENDPOINT_READ_ACTIONS,
                        "cli.auth.status",
                        "cli.auth.offer",
                        *LM_STUDIO_READ_ACTIONS,
                        "capabilities",
                        "presets",
                        "load_presets",
                        "on_demand.list", "on_demand.plan",
                        "select",
                        "status",
                        "load_plan",
                        "routes",
                        "route_status",
                        "team_catalog",
                        "team_plan",
                        "team_status",
                    ],
                    "effectful_actions": [
                        *ENDPOINT_EFFECT_ACTIONS,
                        "cli.auth.start", "cli.auth.cancel", "cli.auth.complete",
                        *LM_STUDIO_EFFECT_ACTIONS,
                        "load",
                        "load_preset_save",
                        "on_demand.save", "on_demand.remove",
                        "load_preset_delete",
                        "route_release",
                        "team_apply",
                        "team_release",
                    ],
                    "versioned_team_catalog": True,
                    "deterministic_team_plan": True,
                    "team_plan_algorithm_version": (
                        INFERENCE_TEAM_PLAN_ALGORITHM_VERSION
                    ),
                    "model_binding": "caller_supplied",
                    "local_model_load": {
                        "review_request": {"action": "load_plan", "configuration": "<complete launch configuration>"},
                        "load_request": {"action": "load", "configuration": "<same reviewed configuration>",
                            "reviewed_plan_sha256": "<plan.plan_sha256>", "idempotency_key": "<stable unique command>", "confirmed": True},
                        "release_request": {"action": "route_release", "instance_id": "<exact owned instance_id>", "confirmed": True},
                        "release_identity": "An omitted idempotency_key uses a host-generated key scoped to the authenticated caller, request, action and exact instance. Explicit keys are preserved. Confirmation and normal approval remain required.",
                        "guidance": "The payload key is configuration. inference_model_launch in parser errors "
                            "names the configuration type, not another payload field. Review first; preserve "
                            "the returned exact configuration and plan identity for loading. For CPU-only llama.cpp, "
                            "choose batch_size=256 for more responsive progress/cancellation; keep explicit saved settings exact.",
                    },
                    "on_demand_setups": {
                        "read": {"action": "on_demand.list"},
                        "review": {"action": "on_demand.plan", "name": "<name>", "recipe": {
                            "backend": "local", "configuration": "<same exact configuration as load_plan>", "idle_seconds": 600}},
                        "enable": {"action": "on_demand.save", "name": "<review.name>", "recipe": "<review.recipe>",
                            "reviewed_sha256": "<review.reviewed_sha256>", "expected_revision": "<list.revision>",
                            "command_id": "<stable unique command>", "confirmed": True},
                        "lmstudio_recipe": {"backend": "lmstudio", "model_key": "<downloaded key>",
                            "config": "<explicit load config>", "resources": "<same residency reservations as lmstudio.load>", "idle_seconds": 600},
                        "guidance": "Review then explicitly enable once. Saving and discovery do not load. Select the returned route_ref for an agent or agent profile; its first message loads through the existing owner. Idle unload and shutdown release memory. Resources and exact model/engine identity are checked on every cold load. No automatic downloads or eviction of other models. An uncertain LM Studio load blocks duplicate loading until inspected.",
                    },
                    "native_vision_load_example": {
                        "capability_id": "contracts.read",
                        "action": "examples",
                        "example_id": "inference-llama-cpp-vision-load-plan",
                    },
                    "native_reasoning_effort": {
                        "preset_refs": ["local.llama-cpp-stock-next"],
                        "configuration_field": "engine_options.reasoning_effort",
                        "optional": True,
                        "engine_levels": sorted(LLAMA_REASONING_EFFORTS),
                        "guidance": "Omit to preserve the model template default. Requires tool_template "
                            "and reasoning on or auto. Effort is a template control, separate from the "
                            "hard reasoning_budget token cap. Accepted levels depend on the model "
                            "template; an unsupported level can fail template application. Never "
                            "assume a lower effort improves total task time or quality.",
                    },
                    "route_discovery": {
                        "planning_query": {"action": "routes", "view": "planning"},
                        "full_inventory_query": {"action": "routes"},
                        "guidance": "Use planning for configured route choices and owner snapshots; "
                            "full inventory retains stopped and unpublished local instances. "
                            "Neither view reserves capacity or proves model quality.",
                    },
                    "aggregate_status_available": True,
                    "aggregate_status_active_probes": False,
                    "aggregate_status_known_gaps": [
                        "configured_route_active_health",
                        "private_worker_live_queue_pressure",
                    ]
                    + (
                        []
                        if scheduler_waiting is not None
                        else ["global_scheduler_durable_frontier_coverage"]
                    ),
                    "global_scheduler_waiting_projection_available": (
                        scheduler_waiting is not None
                    ),
                    "global_scheduler_waiting_page_limit": (
                        MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE
                    ),
                    "global_resource_broker_queue_available": False,
                    "global_resource_broker_queue_history_available": False,
                    "component_lifecycle_authority": "components.manage",
                    "private_worker_lifecycle_separate": model_fleet_manager is None,
                    "preset_load_available": model_fleet_manager is not None,
                    "preset_load_gap": (
                        None
                        if model_fleet_manager is not None
                        else "No transactional preset-to-model/private-worker generation "
                        "adoption authority is composed"
                    ),
                    "team_apply_available": (
                        team_adoption_authority is not None
                        and capability_status_provider is not None
                    ),
                    "team_apply_scope": "review_ready_existing_routes_only",
                    "team_apply_gap": (
                        "New local route apply still requires model workers, component "
                        "locks, H2 leases, and rollback"
                    ),
                }
            if action == "presets":
                _fleet_fields(payload, {"action"})
                presets, state = selected_presets()
                return presets.project(state=state)
            if action == "select":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "task_description",
                        "required_capabilities",
                        "required_roles",
                        "candidate_limit",
                    },
                )
                presets, selected_state = selected_presets()
                return presets.select(
                    task_description=payload.get("task_description", ""),
                    required_capabilities=payload.get("required_capabilities", ()),
                    required_roles=payload.get("required_roles", ()),
                    candidate_limit=payload.get("candidate_limit", 10),
                    state=selected_state,
                )
            if action in {"load_presets", "load_preset_save", "load_preset_delete"}:
                fields = {"action"} if action == "load_presets" else {"action", "name", "expected_sha256", "confirmed"}
                if action == "load_preset_save":
                    fields.add("configuration")
                _fleet_fields(payload, fields)
                if model_fleet_manager is None:
                    raise ApplicationServiceError("models.fleet.load_unavailable", "Saved load setups are unavailable", status=503)
                if action == "load_presets":
                    return model_fleet_manager.load_presets(principal_id=context.principal.principal_id)
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("models.fleet.cancelled", "Saved setup change was cancelled", status=409)
                arguments = {"principal_id":context.principal.principal_id,
                             "name":payload.get("name"), "expected_sha256":payload.get("expected_sha256"),
                             "confirmed":_fleet_boolean(payload.get("confirmed"), "confirmed")}
                if action == "load_preset_save":
                    return model_fleet_manager.save_load_preset(InferenceModelLaunchConfiguration.from_dict(payload.get("configuration")), **arguments)
                return model_fleet_manager.delete_load_preset(**arguments)
            if action == "load_plan":
                _fleet_fields(payload, {"action", "configuration"})
                if model_fleet_manager is None:
                    raise ApplicationServiceError(
                        "models.fleet.load_unavailable",
                        "Local model-route load authority is unavailable",
                        status=503,
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "models.fleet.cancelled",
                        "Model-route load plan was cancelled before resolution",
                        status=409,
                    )
                configuration = InferenceModelLaunchConfiguration.from_dict(
                    _fleet_launch_payload(payload, "load_plan")
                )
                plan_load = model_fleet_manager.plan_load
                try:
                    params = inspect.signature(plan_load).parameters
                    supports_cancel = "cancel_check" in params or any(
                        param.kind is inspect.Parameter.VAR_KEYWORD
                        for param in params.values()
                    )
                except (TypeError, ValueError):
                    supports_cancel = False
                if supports_cancel:
                    return plan_load(
                        configuration,
                        cancel_check=lambda: context.cancelled() or context.deadline_expired(),
                    )
                return plan_load(configuration)
            if action == "load":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "configuration",
                        "reviewed_plan_sha256",
                        "idempotency_key",
                        "confirmed",
                    },
                )
                if model_fleet_manager is None:
                    raise ApplicationServiceError(
                        "models.fleet.load_unavailable",
                        "Local model-route load authority is unavailable",
                        status=503,
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "models.fleet.cancelled",
                        "Model-route load was cancelled before effects",
                        status=409,
                    )
                configuration = InferenceModelLaunchConfiguration.from_dict(
                    _fleet_launch_payload(payload, "load")
                )
                return model_fleet_manager.load(
                    configuration,
                    reviewed_plan_sha256=_fleet_sha256(
                        payload.get("reviewed_plan_sha256"),
                        "reviewed_plan_sha256",
                        hint=_LOAD_PLAN_HINT,
                    ),
                    idempotency_key=_fleet_text(
                        payload.get("idempotency_key"), "idempotency_key"
                    ),
                    principal_id=context.principal.principal_id,
                    operation_id=context.operation_id or context.request_id,
                    confirmed=_fleet_boolean(payload.get("confirmed"), "confirmed"),
                    cancellation_requested=context.cancelled,
                    request_deadline_expired=context.deadline_expired,
                )
            if action == "routes":
                _fleet_fields(payload, {"action", "selection", "view"})
                # The full inventory is too large for a tool result, so an agent's plain read gets the short list.
                agent_read = (context.principal.principal_id.startswith("capsule/")
                              and "view" not in payload and "selection" not in payload)
                view = payload.get("view", "full")
                if (not isinstance(view, str) or view not in {"full", "planning"}
                        or (view == "planning" and "selection" in payload)):
                    raise ApplicationServiceError(
                        "models.fleet.invalid_request",
                        "Choose full or planning view; explicit selection is separate from planning inventory",
                        status=400,
                    )
                if agent_read:
                    statuses = {row["route_ref"]: row for row in model_route_statuses()}
                    # planfix1: the routes that can run a worker with AR's image tools now (read at this call).
                    try:
                        pictures = frozenset(image_worker_routes() or ()) if image_worker_routes is not None else frozenset()
                    except Exception as error:
                        note_failure("models.worker_image_routes_failed",
                                     "The routes that can make pictures could not be read, so they are not marked as picture-capable.",
                                     component="component_application_services", error=error,
                                     code="models.worker_image_routes_unreadable",
                                     correlation={"request_id": context.request_id})
                        pictures = frozenset()
                    rows = configured_model_routes()  # imgroute1 fix round (2): one read, for the rows and their marks.
                    try:
                        pictures |= (frozenset(mediated_image_routes(rows) or ())
                                     if mediated_image_routes is not None else frozenset())
                    except Exception as error:
                        note_failure("models.mediated_image_routes_failed",
                                     "The hosted routes that can make pictures could not be read, so they are not marked as picture-capable.",
                                     component="component_application_services", error=error,
                                     code="models.mediated_image_routes_unreadable",
                                     correlation={"request_id": context.request_id})
                        pass
                    listed = [{
                            **{key: row[key] for key in ("route_ref", "provider_id", "model", "context_tokens", "usage_policy",
                                                         "reasoning_effort")  # imgroute1: why a route is text-only
                               if key in row},
                            **{key: statuses[row["route_ref"]][key]
                               for key in ("capacity_state", "available_capacity", "cooldown_seconds", "cli_tools")
                               if key in statuses.get(row["route_ref"], ())},
                            **_route_account(row.get("provider_id"), row.get("model")),  # Source332a
                            **({"worker_images": True} if row.get("route_ref") in pictures else {}),
                        } for row in rows]
                    return {
                        "schema_version": 1, "view": "short",
                        "routes": listed,
                        "configuration_error": getattr(model_route_resolver, "endpoint_pool_error", None),
                        "private_endpoints_exposed": False,
                        "guidance": "Configured routes, not a reservation. On an endpoint: route, only usage_policy free_tier "
                            "or trial is free. metered, unknown or no label may cost money and asks first. "
                            "cooldown_seconds means that login is rate limited, failed twice in a row, or has run out; "
                            "held says why and until when (the person's local time). account is what is known of the "
                            "account: a balance with the time it was read, or Claude's limit use and reset. "
                            "To move an agent, read orchestrators.read model_selection, then use orchestrators.manage model_select."
                            + (image_worker_words(worker_comfy_starts)
                               if any(row.get("worker_images") for row in listed) else ""),
                    }
                if view == "planning":
                    routes = configured_model_routes()
                    refs = {row["route_ref"] for row in routes}
                    statuses = model_route_statuses()
                    matching = [row for row in statuses if row["route_ref"] in refs]
                    return {
                        "schema_version": 1, "view": "planning",
                        "configured_routes": routes, "route_statuses": matching,
                        "omitted_unconfigured_status_count": len(statuses) - len(matching),
                        "configuration_error": getattr(model_route_resolver, "endpoint_pool_error", None),
                        "private_endpoints_exposed": False, "active_probes_performed": False,
                        "reservation_created": False,
                        "guidance": "These are configured choices and owner snapshots, not a reservation "
                            "or model-quality assessment. Missing status or health remains unknown. "
                            "Use per-request context and current resource admission when planning; "
                            "dispatch still checks availability. Read routes without view for the "
                            "full local instance inventory, including unpublished history.",
                    }
                if "selection" in payload:
                    from .model_route_selection import normalize_selection, select_model_route
                    # Validate before observing owners; no inference, load,
                    # endpoint probe or resource reservation for selection.
                    try:
                        criteria = normalize_selection(payload["selection"])
                    except ValueError as exc:
                        raise ApplicationServiceError(
                            "models.fleet.invalid_request", str(exc), status=400
                        ) from None
                    return {"schema_version": 1, "private_endpoints_exposed": False,
                            "selection": select_model_route(criteria,
                                routes=configured_model_routes(), statuses=model_route_statuses())}
                return {
                    "schema_version": 1,
                    "routes": (
                        []
                        if model_fleet_manager is None
                        # A listing must not make one blocking health GET per worker.
                        else [dict(item) for item in model_fleet_manager.list_status(probe_health=False)]
                    ),
                    "configured_routes": configured_model_routes(),
                    "lmstudio_routes": (
                        [] if lm_studio_manager is None
                        else lm_studio_manager.route_statuses()
                    ),
                    "configuration_error": getattr(model_route_resolver, "endpoint_pool_error", None),
                    "private_endpoints_exposed": False,
                }
            if action == "route_status":
                _fleet_fields(payload, {"action", "instance_id", "include_configuration"})
                include_configuration = _fleet_boolean(
                    payload.get("include_configuration", False), "include_configuration"
                )
                if model_fleet_manager is None:
                    raise ApplicationServiceError(
                        "models.fleet.load_unavailable",
                        "Local model-route load authority is unavailable",
                        status=503,
                    )
                try:
                    return model_fleet_manager.status(
                        _fleet_text(payload.get("instance_id"), "instance_id"),
                        **({"include_configuration": True} if include_configuration else {}),
                    )
                except KeyError:
                    raise ApplicationServiceError(
                        "models.fleet.route_not_found",
                        "Local model route was not found",
                        status=404,
                    ) from None
            if action == "route_release":
                validate_model_route_release_request(payload)
                if model_fleet_manager is None:
                    raise ApplicationServiceError(
                        "models.fleet.load_unavailable",
                        "Local model-route load authority is unavailable",
                        status=503,
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "models.fleet.cancelled",
                        "Model-route release was cancelled before effects",
                        status=409,
                    )
                instance_id = _fleet_text(payload.get("instance_id"), "instance_id")
                # Bookkeeping is derived only from authenticated request identity
                # and the exact approved target. This is the declared API default,
                # like operation_id below; it never changes the requested effect.
                default_key = "model-release-" + hashlib.sha256(json.dumps({
                    "principal": context.principal.principal_id, "request_id": context.request_id,
                    "action": "route_release", "instance_id": instance_id,
                }, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
                try:
                    return model_fleet_manager.release(
                        instance_id,
                        idempotency_key=_fleet_text(
                            payload.get("idempotency_key", default_key), "idempotency_key"
                        ),
                        operation_id=context.operation_id or context.request_id,
                        confirmed=_fleet_boolean(payload.get("confirmed"), "confirmed"),
                    )
                except KeyError:
                    raise ApplicationServiceError(
                        "models.fleet.route_not_found",
                        "Local model route was not found",
                        status=404,
                    ) from None
            if action == "status":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "scheduler_after_operation_id",
                        "scheduler_limit",
                        # L3: summary, detail (route_ref, preset_id or worker_id), page (section, offset), full.
                        "view", "route_ref", "preset_id", "worker_id", "section", "offset",
                    },
                )
                scheduler_after_operation_id = payload.get(
                    "scheduler_after_operation_id"
                )
                if scheduler_after_operation_id is not None:
                    scheduler_after_operation_id = _fleet_text(
                        scheduler_after_operation_id,
                        "scheduler_after_operation_id",
                    )
                # The model's bounded result must leave room for routes, GPU
                # resources and presets. Scheduler history remains pageable;
                # UI callers and explicit page sizes keep their existing bounds.
                scheduler_limit = payload.get(
                    "scheduler_limit",
                    1 if context.mediated_workload_id is not None
                    else MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE,
                )
                if (
                    isinstance(scheduler_limit, bool)
                    or not isinstance(scheduler_limit, int)
                    or not 1
                    <= scheduler_limit
                    <= MAX_PRODUCT_OPERATION_DIRECTORY_PAGE_SIZE
                ):
                    raise ApplicationServiceError(
                        "models.fleet.invalid_request",
                        "scheduler_limit is outside the operation-directory page bound",
                        status=400,
                    )
                workers, worker_revision, workers_have_more = private_worker_inventory()
                presets, selected_state = selected_presets()
                current_fleet_status = fleet_status if presets is fleet_presets else InferenceFleetStatusProjection(presets)
                if scheduler_waiting is None:
                    scheduler_waiting_snapshot = None
                else:
                    try:
                        scheduler_waiting_snapshot = scheduler_waiting.project(
                            observed_at_ns=max(time.time_ns(), 1),
                            after_operation_id=scheduler_after_operation_id,
                            limit=scheduler_limit,
                        ).as_dict()
                    except ValueError as exc:
                        raise ApplicationServiceError(
                            "models.fleet.invalid_request",
                            str(exc),
                            status=400,
                        ) from None
                whole = current_fleet_status.project(
                    component_state=selected_state,
                    model_routes=configured_model_routes(),
                    model_route_statuses=model_route_statuses(),
                    private_workers=workers,
                    private_worker_revision=worker_revision,
                    private_workers_have_more=workers_have_more,
                    resource_snapshot=(
                        None
                        if resource_provider is None
                        else resource_provider.snapshot()
                    ),
                    scheduler_waiting_snapshot=scheduler_waiting_snapshot,
                )
                # L3: the whole answer outgrew a model's tool result, so a model (or an agent's own read) gets the
                # bounded summary unless it names a view; the Models page asks for view full.
                model_read = (context.mediated_workload_id is not None
                              or context.principal.principal_id.startswith("capsule/"))
                try:
                    return fleet_status_view(whole, payload, default_view="summary" if model_read else "full")
                except LookupError as exc:
                    raise ApplicationServiceError("models.fleet.status_not_found", str(exc), status=404) from None
                except ValueError as exc:
                    raise ApplicationServiceError("models.fleet.invalid_request", str(exc), status=400) from None
            if action == "team_catalog":
                _fleet_fields(payload, {"action"})
                return team_specs.project(
                    component_state=state_authority.observe(),
                    model_routes=configured_model_routes(),
                )
            if action == "team_plan":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "team_spec_ref",
                        "team_name",
                        "role_bindings",
                        "resource_admission_class",
                    },
                )
                return team_plan(payload)
            if action == "team_apply":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "team_spec_ref",
                        "team_name",
                        "role_bindings",
                        "resource_admission_class",
                        "reviewed_plan_sha256",
                        "idempotency_key",
                        "confirmed",
                    },
                )
                if team_adoption_authority is None:
                    raise InferenceTeamAdoptionError(
                        "inference-team adoption authority is unavailable"
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "models.fleet.cancelled",
                        "Inference-team apply was cancelled before effects",
                        status=409,
                    )
                reviewed_sha256 = _text(
                    payload.get("reviewed_plan_sha256"),
                    "reviewed_plan_sha256",
                    maximum=64,
                )
                if len(reviewed_sha256) != 64 or any(
                    character not in "0123456789abcdef" for character in reviewed_sha256
                ):
                    raise ApplicationServiceError(
                        "models.fleet.invalid_request",
                        "reviewed_plan_sha256 must be lowercase SHA-256",
                        status=400,
                    )
                current_plan = team_plan(payload)
                if current_plan["plan_sha256"] != reviewed_sha256:
                    raise InferenceTeamAdoptionError(
                        "reviewed team plan is stale or differs from current truth"
                    )
                required_capabilities = sorted(
                    {
                        capability_id
                        for role in current_plan["roles"]
                        for capability_id in role["required_product_capabilities"]
                    }
                )
                return team_adoption_authority.apply(
                    current_plan,
                    capability_evidence=capability_evidence(required_capabilities),
                    idempotency_key=_text(
                        payload.get("idempotency_key"),
                        "idempotency_key",
                        maximum=256,
                    ),
                    principal_id=context.principal.principal_id,
                    operation_id=context.operation_id or context.request_id,
                    confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                )
            if action == "team_status":
                _fleet_fields(payload, {"action", "adoption_id"})
                if team_adoption_authority is None:
                    raise InferenceTeamAdoptionError(
                        "inference-team adoption authority is unavailable"
                    )
                adoption_id = _text(
                    payload.get("adoption_id"), "adoption_id", maximum=256
                )
                required = team_adoption_authority.required_capability_ids(adoption_id)
                return team_adoption_authority.status(
                    adoption_id,
                    model_routes=configured_model_routes(),
                    current_capability_evidence=(
                        None
                        if capability_status_provider is None
                        else capability_evidence(required)
                    ),
                )
            if action == "team_release":
                _fleet_fields(
                    payload,
                    {
                        "action",
                        "adoption_id",
                        "idempotency_key",
                        "confirmed",
                    },
                )
                if team_adoption_authority is None:
                    raise InferenceTeamAdoptionError(
                        "inference-team adoption authority is unavailable"
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "models.fleet.cancelled",
                        "Inference-team release was cancelled before effects",
                        status=409,
                    )
                return team_adoption_authority.release(
                    _text(payload.get("adoption_id"), "adoption_id", maximum=256),
                    idempotency_key=_text(
                        payload.get("idempotency_key"),
                        "idempotency_key",
                        maximum=256,
                    ),
                    operation_id=context.operation_id or context.request_id,
                    confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                )
            raise ApplicationServiceError(
                "models.fleet.action_unsupported",
                "Fleet-preset action is unsupported",
                status=400,
            )
        except ApplicationServiceError:
            raise
        except InferenceFleetPresetSelectionError as exc:
            raise ApplicationServiceError(
                "models.fleet.invalid_request", str(exc), status=400
            ) from None
        except InferenceTeamPlanError as exc:
            raise ApplicationServiceError(
                "models.fleet.invalid_request", str(exc), status=400
            ) from None
        except InferenceModelContractError as exc:
            raise ApplicationServiceError(
                "models.fleet.invalid_request", str(exc), status=400
            ) from None
        except InferenceModelFleetPreflightDeferred as exc:
            raise ApplicationServiceError(
                "models.fleet.load_preflight_deferred", str(exc), status=409
            ) from None
        except InferenceModelFleetConflict as exc:
            raise ApplicationServiceError(
                "models.fleet.route_conflict", str(exc), status=409
            ) from None
        except (InferenceModelFleetError, InferenceModelResolutionError, InferenceModelWorkerUnavailable) as exc:
            raise ApplicationServiceError(
                "models.fleet.route_unavailable", str(exc), status=409
            ) from None
        except InferenceFleetStatusError as exc:
            raise ApplicationServiceError(
                "models.fleet.request_rejected", str(exc), status=409
            ) from None
        except KeyError:
            raise ApplicationServiceError(
                "models.fleet.adoption_not_found",
                "Inference-team adoption was not found",
                status=404,
            ) from None
        except InferenceTeamAdoptionError as exc:
            raise ApplicationServiceError(
                "models.fleet.adoption_conflict", str(exc), status=409
            ) from None
        except (
            InferenceFleetPresetCatalogError,
            InferenceTeamSpecCatalogError,
            OptionalComponentCatalogError,
            OptionalComponentPlanError,
            OptionalComponentStateError,
        ) as exc:
            raise ApplicationServiceError(
                "models.fleet.request_rejected", str(exc), status=409
            ) from None
        except Exception as exc:
            raise ApplicationServiceError(
                "models.fleet.operation_failed",
                "Fleet-preset projection failed",
                status=503,
            ) from exc

    def reviewed_pack_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve a compact, exact review without storing or trusting a new plan."""
        bundle = payload.get("reviewed_bundle")
        reference = payload.get("review_reference")
        if (bundle is None) == (reference is None):
            raise ApplicationServiceError(
                "components.invalid_request", "Supply exactly one reviewed_bundle or review_reference", status=400
            )
        if bundle is not None:
            if not isinstance(bundle, Mapping):
                raise ApplicationServiceError("components.invalid_request", "reviewed_bundle must be an object", status=400)
            return _plain_json_object(bundle, "reviewed_bundle")
        if not isinstance(reference, Mapping):
            raise ApplicationServiceError("components.invalid_request", "review_reference must be an object", status=400)
        _fields(reference, {"review_sha256", "component_ids", "confirm_expensive", "repair_components"})
        digest = _text(reference.get("review_sha256"), "review_sha256", maximum=64)
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ApplicationServiceError("components.invalid_request", "review_sha256 must be a lowercase SHA-256", status=400)
        if pack_manager is None:
            raise ApplicationServiceError("components.pack_unavailable", "Qualified general component packs are unavailable", status=503)
        current = pack_manager.review(
            _component_ids(reference.get("component_ids", [])),
            confirm_expensive=_boolean(reference.get("confirm_expensive", False), "confirm_expensive"),
            repair_components=_component_ids(reference.get("repair_components", [])),
        )
        if current.get("review_sha256") != digest:
            raise ApplicationServiceError(
                "components.review_changed", "The package review changed. Review it again before downloading or installing.", status=409
            )
        return _plain_json_object(current, "reviewed_bundle")

    def setup_read(payload):
        action = payload.get("action")
        _fields(payload, {"action", "job_id"} if action == "setup_status" else {"action"})
        if component_setup_jobs is None:
            raise ApplicationServiceError("components.setup_unavailable", "Background component setup is unavailable", status=503)
        if action == "setup_list":
            return component_setup_jobs.list()
        return component_setup_jobs.status(_text(payload.get("job_id"), "job_id", maximum=80))

    def manage_handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action")
            from .runtime_update_service import MANAGE_ACTIONS as UPDATE_MANAGE, handle_runtime_update
            if action in UPDATE_MANAGE:
                return handle_runtime_update(context, payload, runtime_updates)
            if action in {"setup_list", "setup_status"}:
                return setup_read(payload)
            if action in {"setup_start", "setup_cancel", "setup_remove"}:
                if component_setup_jobs is None:
                    raise ApplicationServiceError("components.setup_unavailable", "Background component setup is unavailable", status=503)
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("components.cancelled", "Setup request expired before admission", status=409)
                owner = context.principal.principal_id
                if action == "setup_start":
                    _fields(payload, {"action", "review_reference", "accepted_license_sha256", "confirmed", "operation_id"})
                    reference = _plain_json_object(payload.get("review_reference"), "review_reference")
                    accepted = _plain_json_object(payload.get("accepted_license_sha256"), "accepted_license_sha256")
                    return component_setup_jobs.submit_reference(reference,
                        resolve=lambda: reviewed_pack_bundle(payload), accepted_license_sha256=accepted,
                        confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                        idempotency_key=_text(payload.get("operation_id"), "operation_id", maximum=128),
                        owner_id=owner, cancelled=lambda: context.cancelled() or context.deadline_expired(),
                        origin=component_setup_jobs.delivery.origin(context) if component_setup_jobs.delivery is not None else None)
                _fields(payload, {"action", "job_id", "revision"} if action == "setup_remove" else {"action", "job_id"})
                job_id = _text(payload.get("job_id"), "job_id", maximum=80)
                if action == "setup_cancel":
                    return component_setup_jobs.cancel(job_id, owner_id=owner)
                return component_setup_jobs.remove(job_id, owner_id=owner, revision=payload.get("revision"))
            if action == "plan":
                _fields(payload, {"action", "component_ids", "confirm_expensive"})
                return plan(payload)
            if action == "pack_review":
                _fields(
                    payload,
                    {
                        "action",
                        "component_ids",
                        "confirm_expensive",
                        "repair_components",
                        "summary",
                    },
                )
                summary = _boolean(payload.get("summary", False), "summary")
                if pack_manager is None:
                    raise ApplicationServiceError(
                        "components.pack_unavailable",
                        "Qualified general component packs are unavailable",
                        status=503,
                    )
                current_releases = getattr(runtime_updates, "latest_releases", None)
                if current_releases is not None:
                    for component_id in _component_ids(payload.get("component_ids", [])):
                        current_releases.check_bundled_install(component_id)
                reviewed = dict(
                    pack_manager.review(
                        _component_ids(payload.get("component_ids", [])),
                        confirm_expensive=_boolean(
                            payload.get("confirm_expensive", False),
                            "confirm_expensive",
                        ),
                        repair_components=_component_ids(
                            payload.get("repair_components", [])
                        ),
                        cancel_check=lambda: context.cancelled() or context.deadline_expired(),
                    )
                )
                if not summary:
                    return reviewed
                # Keep the complete review authoritative. The summary can be
                # used only through the existing exact-reference revalidation.
                return {
                    **reviewed,
                    "packs": [{key: value for key, value in pack.items() if key != "files"}
                              for pack in reviewed["packs"]],
                    "summary": True,
                    "file_inventory_included": False,
                    "review_reference": {
                        "review_sha256": reviewed["review_sha256"],
                        "component_ids": _component_ids(payload.get("component_ids", [])),
                        "confirm_expensive": _boolean(payload.get("confirm_expensive", False), "confirm_expensive"),
                        "repair_components": _component_ids(payload.get("repair_components", [])),
                    },
                }
            if action == "pack_recover":
                _fields(payload, {"action"})
                if pack_manager is None:
                    raise ApplicationServiceError(
                        "components.pack_unavailable",
                        "Qualified general component packs are unavailable",
                        status=503,
                    )
                return {"recoveries": [dict(item) for item in pack_manager.recover()]}
            if action == "pack_acquire":
                _fields(
                    payload,
                    {
                        "action",
                        "reviewed_bundle",
                        "review_reference",
                        "accepted_license_sha256",
                        "confirmed",
                        "operation_id",
                        "timeout_seconds",
                    },
                )
                if pack_manager is None:
                    raise ApplicationServiceError(
                        "components.pack_unavailable",
                        "Qualified general component packs are unavailable",
                        status=503,
                    )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "components.cancelled",
                        "Component-pack acquisition was cancelled before effects",
                        status=409,
                    )
                confirmed = _boolean(payload.get("confirmed"), "confirmed")
                if not confirmed:
                    raise ApplicationServiceError(
                        "components.confirmation_required",
                        "Component-pack acquisition requires explicit confirmation",
                        status=409,
                    )
                reviewed_bundle = reviewed_pack_bundle(payload)
                accepted = payload.get("accepted_license_sha256")
                if (
                    not isinstance(reviewed_bundle, Mapping)
                    or not isinstance(accepted, Mapping)
                    or any(
                        not isinstance(key, str) or not isinstance(value, str)
                        for key, value in accepted.items()
                    )
                ):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "Pack review and license acceptance must be objects",
                        status=400,
                    )
                timeout = payload.get("timeout_seconds", 300)
                if (
                    isinstance(timeout, bool)
                    or not isinstance(timeout, (int, float))
                    or not 1 <= float(timeout) <= 1800
                ):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "timeout_seconds is outside 1..1800",
                        status=400,
                    )
                if context.deadline_monotonic_ns is not None:
                    remaining = (context.deadline_monotonic_ns - time.monotonic_ns()) / 1_000_000_000
                    timeout = min(float(timeout), remaining - 5)
                    if timeout < 1:
                        raise ApplicationServiceError(
                            "components.pack_acquisition_timeout",
                            "Too little request time remains to start a download and return its cleanup result. Retry with a longer request timeout.",
                            status=409,
                        )
                return dict(
                    pack_manager.acquire(
                        reviewed_bundle,
                        accepted_license_sha256=dict(accepted),
                        confirmed=True,
                        operation_id=_text(
                            payload.get("operation_id"),
                            "operation_id",
                            maximum=128,
                        ),
                        timeout_seconds=float(timeout),
                        cancellation_requested=(
                            lambda: context.cancelled() or context.deadline_expired()
                        ),
                    )
                )
            if action == "pack_file_upload":
                _fields(payload, {
                    "action", "phase", "entry_id", "file_index", "lock_sha256", "upload_id",
                    "reviewed_bundle", "accepted_license_sha256", "confirmed", "offset",
                    "data_base64", "chunk_sha256",
                })
                if pack_manager is None or not callable(getattr(pack_manager, "upload_file", None)):
                    raise ApplicationServiceError("components.pack_unavailable", "Local package files are unavailable", status=503)

                def check_upload_active() -> None:
                    if context.cancelled() or context.deadline_expired():
                        raise ApplicationServiceError("components.cancelled", "Local file import was cancelled", status=409)

                return pack_manager.upload_file(
                    _plain_json_object(payload, "upload"), principal_id=context.principal.principal_id,
                    check_active=check_upload_active,
                )
            if action in {
                "pack_install",
                "pack_verify",
                "pack_disable",
                "pack_enable",
                "pack_release",
            }:
                if pack_manager is None:
                    raise ApplicationServiceError(
                        "components.pack_unavailable",
                        "Qualified general component packs are unavailable",
                        status=503,
                    )
                component_id = (
                    None
                    if action == "pack_install"
                    else _text(payload.get("component_id"), "component_id")
                )
                def _verify_pack(target_manager: Any, target_id: str) -> dict[str, Any]:
                    def _cancel_check() -> bool:
                        return bool(context.cancelled() or context.deadline_expired())

                    if _cancel_check():
                        raise ApplicationServiceError(
                            "components.cancelled",
                            "Component-pack verification was cancelled",
                            status=409,
                        )
                    verify_fn = target_manager.verify
                    accepts_cancel = False
                    try:
                        params = inspect.signature(verify_fn).parameters
                        accepts_cancel = "cancel_check" in params or any(
                            param.kind == inspect.Parameter.VAR_KEYWORD
                            for param in params.values()
                        )
                    except (TypeError, ValueError):
                        accepts_cancel = False
                    try:
                        if accepts_cancel:
                            return dict(verify_fn(target_id, cancel_check=_cancel_check))
                        return dict(verify_fn(target_id))
                    except Exception:
                        if _cancel_check():
                            raise ApplicationServiceError(
                                "components.cancelled",
                                "Component-pack verification was cancelled",
                                status=409,
                            ) from None
                        raise

                current_releases = getattr(runtime_updates, "latest_releases", None)
                if component_id is not None and current_releases is not None and current_releases.scopes.selected(component_id) is not None:
                    scopes = current_releases.scopes
                    if action == "pack_release":
                        _fields(payload, {"action", "component_id", "confirmation", "operation_id"})
                        return dict(scopes.release_pack(component_id, base_manager=pack_manager,
                            confirmation=_text(payload.get("confirmation"), "confirmation", maximum=512),
                            operation_id=_text(payload.get("operation_id"), "operation_id", maximum=128)))
                    with scopes.selected_pack_manager(component_id, base_manager=pack_manager) as selected_pack:
                        if action == "pack_verify":
                            _fields(payload, {"action", "component_id"})
                            return _verify_pack(selected_pack, component_id)
                        if action in {"pack_disable", "pack_enable"}:
                            _fields(payload, {"action", "component_id", "operation_id"})
                            return dict(selected_pack.set_enabled(component_id, enabled=action == "pack_enable",
                                operation_id=_text(payload.get("operation_id"), "operation_id", maximum=128)))
                if action == "pack_verify":
                    _fields(payload, {"action", "component_id"})
                    return _verify_pack(pack_manager, component_id)
                if action in {"pack_disable", "pack_enable"}:
                    _fields(payload, {"action", "component_id", "operation_id"})
                    operation_id = _text(payload.get("operation_id"), "operation_id", maximum=128)
                    if action == "pack_enable" and getattr(pack_manager, "python_environments", None) is not None:
                        entry = state_authority.observe()["components"].get(component_id, {})
                        if any(group.startswith("python.") for group in entry.get("shared_dependency_groups", ())):
                            if component_setup_jobs is None:
                                raise ApplicationServiceError("components.setup_unavailable",
                                    "Background component setup is unavailable", status=503)
                            return component_setup_jobs.submit_enable(component_id, idempotency_key=operation_id,
                                owner_id=context.principal.principal_id,
                                cancelled=lambda: context.cancelled() or context.deadline_expired())
                    return dict(
                        pack_manager.set_enabled(
                            component_id,
                            enabled=action == "pack_enable",
                            operation_id=operation_id,
                        )
                    )
                if action == "pack_release":
                    _fields(
                        payload,
                        {"action", "component_id", "confirmation", "operation_id"},
                    )
                    return dict(
                        pack_manager.release(
                            component_id,
                            confirmation=_text(
                                payload.get("confirmation"),
                                "confirmation",
                                maximum=512,
                            ),
                            operation_id=_text(
                                payload.get("operation_id"),
                                "operation_id",
                                maximum=128,
                            ),
                        )
                    )
                _fields(
                    payload,
                    {
                        "action",
                        "reviewed_bundle",
                        "review_reference",
                        "accepted_license_sha256",
                        "confirmed",
                        "operation_id",
                    },
                )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("components.cancelled", "Component-pack installation was cancelled before effects", status=409)
                reviewed_bundle = reviewed_pack_bundle(payload)
                accepted = payload.get("accepted_license_sha256")
                if (
                    not isinstance(reviewed_bundle, Mapping)
                    or not isinstance(accepted, Mapping)
                    or any(
                        not isinstance(key, str) or not isinstance(value, str)
                        for key, value in accepted.items()
                    )
                ):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "Pack review and license acceptance must be objects",
                        status=400,
                    )
                return dict(
                    pack_manager.install(
                        reviewed_bundle,
                        cancellation_requested=lambda: context.cancelled() or context.deadline_expired(),
                        accepted_license_sha256=dict(accepted),
                        confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                        operation_id=_text(
                            payload.get("operation_id"),
                            "operation_id",
                            maximum=128,
                        ),
                    )
                )
            if native_manager is None:
                raise ApplicationServiceError(
                    "components.native_unavailable",
                    "Qualified native component execution is unavailable",
                    status=503,
                )
            component_id = _text(payload.get("component_id"), "component_id")
            if action == "native_review":
                _fields(
                    payload,
                    {"action", "component_id", "confirm_expensive", "release_target", "release_ref"},
                )
                current_releases = getattr(runtime_updates, "latest_releases", None)
                release_target = payload.get("release_target")
                if release_target is None:
                    release_target = "latest" if current_releases is not None and current_releases.supports(component_id) else "bundled"
                if not isinstance(release_target, str) or release_target not in {"latest", "bundled"}:
                    raise ValueError("release_target must be latest or bundled")
                confirm_expensive = _boolean(payload.get("confirm_expensive", False), "confirm_expensive")
                if release_target == "latest":
                    if current_releases is None:
                        raise ApplicationServiceError("components.latest_unavailable",
                            "Current upstream installation is unavailable in this runtime", status=503)
                    definition = catalog_components.get(component_id)
                    if definition is None:
                        raise ValueError("Unknown optional native component")
                    if definition["expensive"] and not confirm_expensive:
                        raise ValueError("Confirm this optional component's potentially expensive preparation before reviewing it")
                    owner = context.principal.principal_id
                    if owner.startswith("first-party-ui:"):
                        owner = "user"
                    ref = payload.get("release_ref")
                    if ref is not None:
                        ref = _text(ref, "release_ref", maximum=128)
                    review = current_releases.review(owner_id=owner,
                        operation_id=context.operation_id or context.request_id, component_id=component_id,
                        ref=ref, cancelled=lambda: context.cancelled() or context.deadline_expired())
                    return current_releases.bundle(review)
                if payload.get("release_ref") is not None:
                    raise ValueError("A release_ref requires a current upstream review")
                if current_releases is not None:
                    current_releases.check_bundled_install(component_id)
                return dict(native_manager.plan(component_id, confirm_expensive=confirm_expensive))
            if action == "native_release_plan":
                _fields(payload, {"action", "component_id"})
                current_releases = getattr(runtime_updates, "latest_releases", None)
                return dict(native_manager.plan_release(component_id) if current_releases is None else
                    current_releases.scopes.plan_native_release(component_id, base_manager=native_manager))
            if action == "native_install":
                _fields(
                    payload,
                    {
                        "action",
                        "component_id",
                        "reviewed_bundle",
                        "review_reference",
                        "confirmed",
                        "operation_id",
                        "timeout_seconds",
                        "prepared_review_sha256",
                        "accepted_license_sha256",
                        "license_acceptances",
                    },
                )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "components.cancelled",
                        "Component installation was cancelled before effects",
                        status=409,
                    )
                has_bundle = "reviewed_bundle" in payload and payload.get("reviewed_bundle") is not None
                has_reference = "review_reference" in payload and payload.get("review_reference") is not None
                if ("reviewed_bundle" in payload and "review_reference" in payload) or (has_bundle == has_reference):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "Supply exactly one of reviewed_bundle or review_reference",
                        status=400,
                    )
                if has_reference:
                    current_releases = getattr(runtime_updates, "latest_releases", None)
                    if current_releases is None:
                        raise ApplicationServiceError(
                            "components.latest_unavailable",
                            "Current upstream installation is unavailable in this runtime",
                            status=503,
                        )
                    reference = _text(payload.get("review_reference"), "review_reference", maximum=96)
                    owner = (
                        "user"
                        if context.principal.principal_id.startswith("first-party-ui:")
                        else context.principal.principal_id
                    )
                    try:
                        body = current_releases.check_install(reference, owner_id=owner)
                    except KeyError:
                        raise ValueError("Saved optional release review was not found") from None
                    reviewed = current_releases.bundle(current_releases._view(reference, body))
                    if reviewed.get("component_id") != component_id:
                        raise ValueError("Review reference belongs to a different component")
                else:
                    reviewed = payload.get("reviewed_bundle")
                    if not isinstance(reviewed, Mapping):
                        raise ApplicationServiceError(
                            "components.invalid_request",
                            "reviewed_bundle must be an object",
                            status=400,
                        )
                if "license_acceptances" in payload and "accepted_license_sha256" in payload:
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "Supply at most one of accepted_license_sha256 or license_acceptances",
                        status=400,
                    )
                accepted_licenses: dict[str, str] | None = None
                if "license_acceptances" in payload:
                    raw_acceptances = payload.get("license_acceptances")
                    if (
                        not isinstance(raw_acceptances, Sequence)
                        or isinstance(raw_acceptances, (str, bytes))
                        or len(raw_acceptances) > 64
                    ):
                        raise ApplicationServiceError(
                            "components.invalid_request",
                            "license_acceptances must be a bounded array",
                            status=400,
                        )
                    accepted_licenses = {}
                    for item in raw_acceptances:
                        if not isinstance(item, Mapping):
                            raise ApplicationServiceError(
                                "components.invalid_request",
                                "license_acceptances items must be objects",
                                status=400,
                            )
                        _fields(item, {"license_id", "sha256"})
                        license_id = _text(item.get("license_id"), "license_id", maximum=192)
                        digest = _text(item.get("sha256"), "sha256", maximum=64)
                        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                            raise ApplicationServiceError(
                                "components.invalid_request",
                                "license_acceptances sha256 must be lowercase SHA-256",
                                status=400,
                            )
                        if license_id in accepted_licenses:
                            raise ApplicationServiceError(
                                "components.invalid_request",
                                "license_acceptances must not repeat a license_id",
                                status=400,
                            )
                        accepted_licenses[license_id] = digest
                elif "accepted_license_sha256" in payload:
                    raw_accepted = payload.get("accepted_license_sha256")
                    if not isinstance(raw_accepted, Mapping):
                        raise ApplicationServiceError(
                            "components.invalid_request",
                            "accepted_license_sha256 must be an object",
                            status=400,
                        )
                    accepted_licenses = _plain_json_object(raw_accepted, "accepted_license_sha256")
                from .native_install_limits import native_install_timeout_limit
                maximum = native_install_timeout_limit(reviewed, prepared_review_sha256=payload.get("prepared_review_sha256"))
                timeout = payload.get("timeout_seconds", 300)
                if (
                    isinstance(timeout, bool)
                    or not isinstance(timeout, (int, float))
                    or not 1 <= float(timeout) <= maximum
                ):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        f"timeout_seconds is outside 1..{maximum}",
                        status=400,
                    )
                if reviewed.get("schema_version") == 3:
                    upstream = reviewed.get("upstream_review")
                    preparation = upstream.get("preparation") if isinstance(upstream, Mapping) else None
                    from .python_release_preparation import PACK_PREPARATION_RECIPES
                    if "timeout_seconds" not in payload and isinstance(preparation, Mapping):
                        if (
                            preparation.get("recipe") in PACK_PREPARATION_RECIPES
                            or preparation.get("may_compile") is True
                        ):
                            timeout = 1800
                        elif (
                            preparation.get("runtime_asset") is not None
                            or (
                                isinstance(preparation.get("download_bytes_upper_bound"), int)
                                and preparation["download_bytes_upper_bound"] > 512 * 1024**2
                            )
                        ):
                            timeout = 1200
                    stage2_fields: dict[str, Any] = {}
                    if "prepared_review_sha256" in payload or accepted_licenses is not None:
                        if accepted_licenses is None:
                            raise ApplicationServiceError(
                                "components.invalid_request",
                                "prepared_review_sha256 requires accepted_license_sha256 or license_acceptances",
                                status=400,
                            )
                        if "prepared_review_sha256" not in payload or payload.get("prepared_review_sha256") is None:
                            raise ApplicationServiceError(
                                "components.invalid_request",
                                "license acceptances require prepared_review_sha256",
                                status=400,
                            )
                        stage2_fields = {
                            "prepared_review_sha256": payload.get("prepared_review_sha256"),
                            "accepted_license_sha256": accepted_licenses,
                        }
                    return handle_runtime_update(context, {
                        "action": "runtime_native_install", "component_id": component_id,
                        "reviewed_bundle": _plain_json_object(reviewed, "reviewed_bundle"),
                        "confirmed": _boolean(payload.get("confirmed"), "confirmed"),
                        "operation_id": _text(payload.get("operation_id"), "operation_id", maximum=128),
                        "timeout_seconds": timeout,
                        **stage2_fields,
                    }, runtime_updates)
                current_releases = getattr(runtime_updates, "latest_releases", None)
                if current_releases is not None:
                    current_releases.check_bundled_install(component_id)
                return _public_install_receipt(
                    native_manager.install(
                        component_id,
                        _plain_json_object(reviewed, "reviewed_bundle"),
                        confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                        operation_id=_text(
                            payload.get("operation_id"), "operation_id", maximum=128
                        ),
                        timeout_seconds=float(timeout),
                    )
                )
            if action == "native_release":
                _fields(
                    payload,
                    {
                        "action",
                        "component_id",
                        "reviewed_plan",
                        "confirmed",
                        "operation_id",
                    },
                )
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError(
                        "components.cancelled",
                        "Component release was cancelled before effects",
                        status=409,
                    )
                reviewed = payload.get("reviewed_plan")
                if not isinstance(reviewed, Mapping):
                    raise ApplicationServiceError(
                        "components.invalid_request",
                        "reviewed_plan must be an object",
                        status=400,
                    )
                current_releases = getattr(runtime_updates, "latest_releases", None)
                release_native = native_manager.release if current_releases is None else (
                    lambda component, plan, **kwargs: current_releases.scopes.release_native(
                        component, plan, base_manager=native_manager, **kwargs))
                receipt = release_native(
                    component_id,
                    _plain_json_object(reviewed, "reviewed_plan"),
                    confirmed=_boolean(payload.get("confirmed"), "confirmed"),
                    operation_id=_text(
                        payload.get("operation_id"), "operation_id", maximum=128
                    ),
                )
                return _public_install_receipt(receipt)
            raise ApplicationServiceError(
                "components.action_unsupported",
                "Component management action is unsupported",
                status=400,
            )
        except Exception as exc:
            raise _application_error(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if capability_id == "models.fleet":
            return ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Versioned fleet discovery, deterministic planning, aggregate "
                    "status, and reviewed existing-route team adoption are available"
                ),
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Catalog, first-run choices, planning, state, and update visibility are "
                "available; qualified general-pack acquisition is a separate confirmed "
                "cache action and never installs or activates content"
            ),
        )

    return (
        ApplicationServiceBinding(
            "components.read", read_handle, lambda: status("components.read")
        ),
        ApplicationServiceBinding(
            "components.manage", manage_handle, lambda: status("components.manage")
        ),
        ApplicationServiceBinding(
            "models.fleet", fleet_handle, lambda: status("models.fleet")
        ),
    )


__all__ = [
    "GeneralComponentPackManager",
    "NativeComponentManager",
    "build_component_application_service_bindings",
]


def _route_account(provider_id, model=None):
    """Source332a (items 2, 4 and 5): what Rocko's short models list says about a route's login (or its model, review
    F2) and account."""
    try:
        from .account_facts import note
        from .model_route_cooling import held_note
        found = {"held": held_note(provider_id, model), "account": note(provider_id)} if provider_id else {}
        return {key: value for key, value in found.items() if value}
    except Exception:
        return {}
