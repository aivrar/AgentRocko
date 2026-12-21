"""Versioned, read-only inference-fleet preset catalog and selector.

Presets describe optional inference-engine combinations.  They never install a
component, bind a model, start a worker, reserve a port, or mutate selection
state.  Compatibility and installation truth are projected from the existing
optional-component authorities so this module cannot become a second lifecycle
owner.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from typing import Any

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .optional_components import (
    EMPTY_COMPONENT_STATE_UPDATED_AT,
    OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
    OptionalComponentPlanner,
    optional_component_catalog_fingerprint,
    validate_optional_component_catalog,
    validate_optional_component_state,
)


INFERENCE_FLEET_PRESET_CATALOG_SCHEMA_VERSION = "1.0.0"
INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION = "1.0.0"
MAX_INFERENCE_FLEET_PRESET_CATALOG_BYTES = 1024 * 1024
MAX_INFERENCE_FLEET_PRESETS = 128
MAX_INFERENCE_FLEET_SELECTION_ITEMS = 64
MAX_INFERENCE_FLEET_TASK_BYTES = 16 * 1024
MAX_INFERENCE_FLEET_CANDIDATES = 50

_SOURCE_CATALOG_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "inference-fleet-presets.json"
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SEMVER = re.compile(
    r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$"
)
_TOKEN = re.compile(r"[a-z0-9]+(?:[._+-][a-z0-9]+)*")
_ROOT_FIELDS = frozenset({"schema_version", "catalog_id", "product_id", "presets"})
_PRESET_FIELDS = frozenset(
    {
        "preset_id",
        "version",
        "display_name",
        "description",
        "component_ids",
        "supported_roles",
        "selection_capabilities",
        "task_hints",
        "selection_priority",
        "model_binding",
    }
)


class InferenceFleetPresetCatalogError(ValueError):
    """The fleet-preset catalog is malformed or has component drift."""


class InferenceFleetPresetSelectionError(ValueError):
    """A typed fleet-preset selection request is invalid."""


def _default_catalog_path() -> Path:
    relative = Path("agent_rocko_config/product/inference-fleet-presets.json")
    candidates = (
        _SOURCE_CATALOG_PATH,
        Path(__file__).resolve().parent.parent / relative,
        Path(get_path("data")) / relative,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    try:
        distribution_files = files("agent-rocko") or ()
    except PackageNotFoundError:
        distribution_files = ()
    suffix = "agent_rocko_config/product/inference-fleet-presets.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_CATALOG_PATH


DEFAULT_INFERENCE_FLEET_PRESET_CATALOG_PATH = _default_catalog_path()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _strict_object(
    value: Any, fields: frozenset[str], path: str
) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise InferenceFleetPresetCatalogError(f"{path} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise InferenceFleetPresetCatalogError(
            f"{path} is missing required field {missing[0]!r}"
        )
    if unknown:
        raise InferenceFleetPresetCatalogError(
            f"{path} contains unknown field {unknown[0]!r}"
        )
    return value


def _identifier(value: Any, path: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise InferenceFleetPresetCatalogError(f"{path} must be a stable identifier")
    return value


def _text(value: Any, path: str, *, maximum: int = 2048) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode("utf-8")) > maximum
    ):
        raise InferenceFleetPresetCatalogError(
            f"{path} must be bounded non-empty text"
        )
    return value


def _identifiers(
    value: Any,
    path: str,
    *,
    maximum: int = MAX_INFERENCE_FLEET_SELECTION_ITEMS,
) -> list[str]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, list):
        raise InferenceFleetPresetCatalogError(f"{path} must be an array")
    if not value or len(value) > maximum:
        raise InferenceFleetPresetCatalogError(f"{path} has an invalid item count")
    result = [_identifier(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if len(result) != len(set(result)):
        raise InferenceFleetPresetCatalogError(f"{path} must not contain duplicates")
    return result


def _task_hints(value: Any, path: str) -> list[str]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, list):
        raise InferenceFleetPresetCatalogError(f"{path} must be an array")
    if not value or len(value) > MAX_INFERENCE_FLEET_SELECTION_ITEMS:
        raise InferenceFleetPresetCatalogError(f"{path} has an invalid item count")
    result: list[str] = []
    for index, item in enumerate(value):
        hint = _text(item, f"{path}[{index}]", maximum=128)
        if hint != hint.casefold() or not _TOKEN.findall(hint):
            raise InferenceFleetPresetCatalogError(
                f"{path}[{index}] must be normalized lower-case search text"
            )
        result.append(hint)
    if len(result) != len(set(result)):
        raise InferenceFleetPresetCatalogError(f"{path} must not contain duplicates")
    return result


def validate_inference_fleet_preset_catalog(
    value: Any,
    *,
    optional_component_catalog: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate the exact preset schema and all optional-component references."""

    root = _strict_object(value, _ROOT_FIELDS, "catalog")
    if root["schema_version"] != INFERENCE_FLEET_PRESET_CATALOG_SCHEMA_VERSION:
        raise InferenceFleetPresetCatalogError("catalog schema_version is unsupported")
    if root["catalog_id"] != "agent-rocko.inference-fleet-presets/1":
        raise InferenceFleetPresetCatalogError("catalog catalog_id is invalid")
    if root["product_id"] != "agent-rocko":
        raise InferenceFleetPresetCatalogError("catalog product_id is invalid")

    optional_catalog = validate_optional_component_catalog(optional_component_catalog)
    components = {item["id"]: item for item in optional_catalog["components"]}
    raw_presets = root["presets"]
    if not isinstance(raw_presets, list) or not raw_presets:
        raise InferenceFleetPresetCatalogError("catalog presets must be a non-empty array")
    if len(raw_presets) > MAX_INFERENCE_FLEET_PRESETS:
        raise InferenceFleetPresetCatalogError("catalog preset count exceeds its limit")

    preset_ids: set[str] = set()
    for index, raw in enumerate(raw_presets):
        path = f"catalog.presets[{index}]"
        preset = _strict_object(raw, _PRESET_FIELDS, path)
        preset_id = _identifier(preset["preset_id"], f"{path}.preset_id")
        if preset_id in preset_ids:
            raise InferenceFleetPresetCatalogError(
                f"catalog has duplicate preset_id {preset_id!r}"
            )
        preset_ids.add(preset_id)
        if not isinstance(preset["version"], str) or _SEMVER.fullmatch(
            preset["version"]
        ) is None:
            raise InferenceFleetPresetCatalogError(
                f"{path}.version must be a stable semantic version"
            )
        _text(preset["display_name"], f"{path}.display_name")
        _text(preset["description"], f"{path}.description")
        component_ids = _identifiers(preset["component_ids"], f"{path}.component_ids")
        supported_roles = _identifiers(
            preset["supported_roles"], f"{path}.supported_roles"
        )
        selection_capabilities = _identifiers(
            preset["selection_capabilities"], f"{path}.selection_capabilities"
        )
        _task_hints(preset["task_hints"], f"{path}.task_hints")
        priority = preset["selection_priority"]
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 10:
            raise InferenceFleetPresetCatalogError(
                f"{path}.selection_priority must be between zero and ten"
            )
        if preset["model_binding"] != "caller_supplied":
            raise InferenceFleetPresetCatalogError(
                f"{path}.model_binding must remain caller_supplied"
            )
        required_capabilities: set[str] = set()
        for component_id in component_ids:
            component = components.get(component_id)
            if component is None:
                raise InferenceFleetPresetCatalogError(
                    f"{path} references unknown component {component_id!r}"
                )
            if component["kind"] != "inference-engine":
                raise InferenceFleetPresetCatalogError(
                    f"{path} component {component_id!r} is not an inference engine"
                )
            required_capabilities.update(component["capabilities"])
        missing = sorted(required_capabilities - set(selection_capabilities))
        if missing:
            raise InferenceFleetPresetCatalogError(
                f"{path} omits component capability {missing[0]!r}"
            )
        if not supported_roles:
            raise InferenceFleetPresetCatalogError(f"{path} has no supported role")

    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def load_inference_fleet_preset_catalog(
    path: str | Path | None = None,
    *,
    optional_component_catalog: Mapping[str, Any],
) -> dict[str, Any]:
    selected = (
        Path(path)
        if path is not None
        else DEFAULT_INFERENCE_FLEET_PRESET_CATALOG_PATH
    )
    raw = read_bounded_bytes(
        selected, max_bytes=MAX_INFERENCE_FLEET_PRESET_CATALOG_BYTES
    )
    try:
        value = loads_bounded_json(
            raw, max_bytes=MAX_INFERENCE_FLEET_PRESET_CATALOG_BYTES
        )
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
        raise InferenceFleetPresetCatalogError(
            "inference-fleet preset catalog is invalid JSON"
        ) from error
    return validate_inference_fleet_preset_catalog(
        value, optional_component_catalog=optional_component_catalog
    )


def inference_fleet_preset_catalog_fingerprint(
    catalog: Mapping[str, Any],
    *,
    optional_component_catalog: Mapping[str, Any],
) -> str:
    validated = validate_inference_fleet_preset_catalog(
        catalog, optional_component_catalog=optional_component_catalog
    )
    return hashlib.sha256(_canonical_bytes(validated)).hexdigest()


def _selection_identifiers(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise InferenceFleetPresetSelectionError(f"{field} must be an array")
    if len(value) > MAX_INFERENCE_FLEET_SELECTION_ITEMS:
        raise InferenceFleetPresetSelectionError(f"{field} exceeds its item limit")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or _IDENTIFIER.fullmatch(item) is None:
            raise InferenceFleetPresetSelectionError(
                f"{field} must contain stable identifiers"
            )
        if item not in result:
            result.append(item)
    return tuple(sorted(result))


def _normalized_tokens(value: str) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(value.casefold()))


def _hint_matches(tokens: tuple[str, ...], hint: str) -> bool:
    expected = _normalized_tokens(hint)
    if not expected or len(expected) > len(tokens):
        return False
    width = len(expected)
    return any(tokens[index : index + width] == expected for index in range(len(tokens) - width + 1))


class InferenceFleetPresetCatalog:
    """Read-only preset projection joined to optional-component truth."""

    def __init__(
        self,
        *,
        optional_component_catalog: Mapping[str, Any],
        catalog: Mapping[str, Any] | None = None,
        native_generations_provider: Any = None,
    ) -> None:
        self.optional_component_catalog = validate_optional_component_catalog(
            optional_component_catalog
        )
        self.catalog = (
            load_inference_fleet_preset_catalog(
                optional_component_catalog=self.optional_component_catalog
            )
            if catalog is None
            else validate_inference_fleet_preset_catalog(
                catalog,
                optional_component_catalog=self.optional_component_catalog,
            )
        )
        self.catalog_fingerprint = inference_fleet_preset_catalog_fingerprint(
            self.catalog,
            optional_component_catalog=self.optional_component_catalog,
        )
        self.component_catalog_fingerprint = optional_component_catalog_fingerprint(
            self.optional_component_catalog
        )
        self.compatibility_fingerprint = hashlib.sha256(
            _canonical_bytes(
                {
                    "component_catalog_fingerprint": self.component_catalog_fingerprint,
                    "preset_catalog_fingerprint": self.catalog_fingerprint,
                }
            )
        ).hexdigest()
        self._components = {
            item["id"]: item for item in self.optional_component_catalog["components"]
        }
        self._groups = {
            item["id"]: item
            for item in self.optional_component_catalog["shared_dependency_groups"]
        }
        self._planner = OptionalComponentPlanner(self.optional_component_catalog)
        self._native_generations_provider = native_generations_provider

    def _state(self, state: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool, str]:
        if state is None:
            value = {
                "schema_version": OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
                "product_id": "agent-rocko",
                "revision": 0,
                "updated_at": EMPTY_COMPONENT_STATE_UPDATED_AT,
                "catalog_fingerprint": self.component_catalog_fingerprint,
                "components": {},
                "shared_dependency_groups": {},
            }
            return validate_optional_component_state(value), False, "components:empty"
        normalized = {
            key: item
            for key, item in state.items()
            if key not in {"catalog_changed", "change_token"}
        }
        validated = validate_optional_component_state(normalized)
        catalog_changed = bool(
            state.get("catalog_changed", False)
            or validated["catalog_fingerprint"] != self.component_catalog_fingerprint
        )
        token = state.get("change_token")
        if not isinstance(token, str) or not token:
            token = "components:sha256:" + hashlib.sha256(
                _canonical_bytes(validated)
            ).hexdigest()[:24]
        return validated, catalog_changed, token

    def _project_preset(
        self,
        preset: Mapping[str, Any],
        *,
        state: Mapping[str, Any],
    ) -> dict[str, Any]:
        component_rows: list[dict[str, Any]] = []
        group_ids: set[str] = set()
        qualification_states: list[str] = []
        statuses: list[str] = []
        qualification_blockers: list[str] = []
        if preset["preset_id"] == "local.strata-qwen36":
            # A newly exposed family cannot inherit the old two-shard model's
            # qualification merely because both use the same installed engine.
            qualification_states.append("pending_ar_qualification")
            qualification_blockers.append("preset:local.strata-qwen36:pending_model_qualification")
        installed_drift = False
        for component_id in preset["component_ids"]:
            component = self._components[component_id]
            qualification = component["target"]["qualification_status"]
            current = state["components"].get(component_id)
            status = "absent" if current is None else current["status"]
            if status == "installed" and (
                any(component["target"][key] is not None
                    and current.get("installed_" + key) != component["target"][key]
                    for key in ("version", "ref"))
                or set(current.get("shared_dependency_groups", ()))
                != set(component["shared_dependency_groups"])
            ):
                installed_drift = True
                qualification_blockers.append(f"component:{component_id}:installed_target_changed")
            qualification_states.append(qualification)
            statuses.append(status)
            if qualification != "qualified":
                qualification_blockers.append(
                    f"component:{component_id}:{qualification}"
                )
            group_ids.update(component["shared_dependency_groups"])
            component_rows.append(
                {
                    "component_id": component_id,
                    "display_name": component["display_name"],
                    "qualification_status": qualification,
                    "installation_status": status,
                    "target_version": component["target"]["version"],
                    "target_ref": component["target"]["ref"],
                    "environment": component["compatibility"]["environment"],
                }
            )
        group_rows: list[dict[str, Any]] = []
        for group_id in sorted(group_ids):
            group = self._groups[group_id]
            qualification = group["target"]["qualification_status"]
            current = state["shared_dependency_groups"].get(group_id)
            status = "absent" if current is None else current["status"]
            if status == "installed" and any(
                group["target"][key] is not None
                and current.get("installed_" + key) != group["target"][key]
                for key in ("version", "ref")
            ):
                installed_drift = True
                qualification_blockers.append(f"dependency_group:{group_id}:installed_target_changed")
            qualification_states.append(qualification)
            statuses.append(status)
            if qualification != "qualified":
                qualification_blockers.append(
                    f"dependency_group:{group_id}:{qualification}"
                )
            group_rows.append(
                {
                    "group_id": group_id,
                    "display_name": group["display_name"],
                    "qualification_status": qualification,
                    "installation_status": status,
                    "install_scope": group["install_scope"],
                }
            )
        if installed_drift:
            qualification_state = "catalog_changed"
        elif "unsupported" in qualification_states:
            qualification_state = "unsupported"
        elif "pending_ar_qualification" in qualification_states:
            qualification_state = "pending_ar_qualification"
        else:
            qualification_state = "qualified"
        installed_count = sum(status == "installed" for status in statuses)
        if installed_count == len(statuses):
            installation_state = "installed"
        elif installed_count:
            installation_state = "partial"
        else:
            installation_state = "absent"
        # Contracts also reference team specs, which import this catalog.
        # Read the shared launch mapping only when projecting, after imports.
        from .inference_model_contracts import _PRESET_RUNTIME
        return {
            "preset_id": preset["preset_id"],
            "version": preset["version"],
            "preset_ref": f"{preset['preset_id']}@{preset['version']}",
            "launch": ({"preset_ref": preset["preset_id"],
                "engine": _PRESET_RUNTIME[preset["preset_id"]][0],
                "runtime_build": _PRESET_RUNTIME[preset["preset_id"]][1]}
                if preset["preset_id"] in _PRESET_RUNTIME else None),
            "display_name": preset["display_name"],
            "description": preset["description"],
            "component_ids": list(preset["component_ids"]),
            "supported_roles": sorted(preset["supported_roles"]),
            "selection_capabilities": sorted(preset["selection_capabilities"]),
            "model_binding": preset["model_binding"],
            "selection_priority": preset["selection_priority"],
            "components": component_rows,
            "shared_dependency_groups": group_rows,
            "qualification_state": qualification_state,
            "qualification_blockers": qualification_blockers,
            "installation_state": installation_state,
            "request_ready": False,
            "request_readiness_reason": (
                "Preset metadata does not bind a model or own a private-worker route"
            ),
        }

    def project(self, *, state: Mapping[str, Any] | None = None) -> dict[str, Any]:
        state_value, catalog_changed, change_token = self._state(state)
        presets = [
            self._project_preset(
                preset,
                state=state_value,
            )
            for preset in sorted(self.catalog["presets"], key=lambda item: item["preset_id"])
        ]
        return {
            "schema_version": INFERENCE_FLEET_PRESET_CATALOG_SCHEMA_VERSION,
            "catalog_id": self.catalog["catalog_id"],
            "catalog_fingerprint": self.catalog_fingerprint,
            "component_catalog_fingerprint": self.component_catalog_fingerprint,
            "compatibility_fingerprint": self.compatibility_fingerprint,
            "selection_algorithm_version": INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION,
            "component_state_revision": state_value["revision"],
            "component_state_change_token": change_token,
            "component_catalog_changed": catalog_changed,
            "preset_count": len(presets),
            "presets": presets,
            "executes_commands": False,
            "mutates_state": False,
            "starts_models": False,
        }

    def plan_components(
        self,
        component_ids: Sequence[str],
        *,
        state: Mapping[str, Any] | None = None,
        native_generations: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Preview exact component work for a composed caller without effects."""

        state_value, _catalog_changed, _change_token = self._state(state)
        resolved_generations = native_generations
        if resolved_generations is None and callable(self._native_generations_provider):
            resolved_generations = self._native_generations_provider(
                self._planner._resolve(component_ids),
                state_value,
            )
        return self._planner.plan(
            component_ids,
            state=state_value,
            expensive_work_confirmed=False,
            native_generations=resolved_generations or None,
        )

    def select(
        self,
        *,
        task_description: str = "",
        required_capabilities: Sequence[str] = (),
        required_roles: Sequence[str] = (),
        candidate_limit: int = 10,
        state: Mapping[str, Any] | None = None,
        native_generations: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Recommend one preset deterministically without selecting or loading it."""

        if not isinstance(task_description, str) or len(
            task_description.encode("utf-8")
        ) > MAX_INFERENCE_FLEET_TASK_BYTES:
            raise InferenceFleetPresetSelectionError(
                "task_description must be bounded text"
            )
        required_caps = set(
            _selection_identifiers(required_capabilities, "required_capabilities")
        )
        required_role_set = set(
            _selection_identifiers(required_roles, "required_roles")
        )
        if (
            isinstance(candidate_limit, bool)
            or not isinstance(candidate_limit, int)
            or not 1 <= candidate_limit <= MAX_INFERENCE_FLEET_CANDIDATES
        ):
            raise InferenceFleetPresetSelectionError(
                "candidate_limit is outside its bounded range"
            )
        projection = self.project(state=state)
        raw_by_id = {item["preset_id"]: item for item in self.catalog["presets"]}
        task_tokens = _normalized_tokens(task_description)
        candidates: list[dict[str, Any]] = []
        for public in projection["presets"]:
            raw = raw_by_id[public["preset_id"]]
            capabilities = set(public["selection_capabilities"])
            roles = set(public["supported_roles"])
            missing_capabilities = sorted(required_caps - capabilities)
            missing_roles = sorted(required_role_set - roles)
            matched_hints = sorted(
                hint for hint in raw["task_hints"] if _hint_matches(task_tokens, hint)
            )
            explicit_capability_score = 100 * len(required_caps & capabilities)
            explicit_role_score = 50 * len(required_role_set & roles)
            task_hint_score = 25 * len(matched_hints)
            qualification_score = {
                "qualified": 10,
                "pending_ar_qualification": 0,
                "catalog_changed": -50,
                "unsupported": -100,
            }[public["qualification_state"]]
            installation_score = (
                10
                if public["installation_state"] == "installed"
                else 3
                if public["installation_state"] == "partial"
                else 0
            )
            priority_score = public["selection_priority"]
            score = (
                explicit_capability_score
                + explicit_role_score
                + task_hint_score
                + qualification_score
                + installation_score
                + priority_score
            )
            candidates.append(
                {
                    "preset": public,
                    "eligible": not missing_capabilities and not missing_roles,
                    "score": score,
                    "score_terms": {
                        "explicit_capabilities": explicit_capability_score,
                        "explicit_roles": explicit_role_score,
                        "task_hints": task_hint_score,
                        "qualification": qualification_score,
                        "installation": installation_score,
                        "catalog_priority": priority_score,
                    },
                    "matched_task_hints": matched_hints,
                    "missing_capabilities": missing_capabilities,
                    "missing_roles": missing_roles,
                }
            )
        candidates.sort(
            key=lambda item: (
                not item["eligible"],
                -item["score"],
                item["preset"]["preset_id"],
                item["preset"]["version"],
            )
        )
        recommendation = next((item for item in candidates if item["eligible"]), None)
        if recommendation is None:
            status = "no_match"
            component_plan = None
        else:
            qualification = recommendation["preset"]["qualification_state"]
            status = {
                "qualified": "ok",
                "pending_ar_qualification": "qualification_required",
                "catalog_changed": "catalog_changed",
                "unsupported": "unsupported",
            }[qualification]
            component_plan = self.plan_components(
                recommendation["preset"]["component_ids"],
                state=state,
                native_generations=native_generations,
            )
        decision_payload = {
            "selection_algorithm_version": INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION,
            "catalog_fingerprint": self.catalog_fingerprint,
            "component_catalog_fingerprint": self.component_catalog_fingerprint,
            "component_state_change_token": projection["component_state_change_token"],
            "task_description_sha256": hashlib.sha256(
                task_description.encode("utf-8")
            ).hexdigest(),
            "required_capabilities": sorted(required_caps),
            "required_roles": sorted(required_role_set),
            "candidates": [
                {
                    "preset_ref": item["preset"]["preset_ref"],
                    "eligible": item["eligible"],
                    "score": item["score"],
                    "matched_task_hints": item["matched_task_hints"],
                    "missing_capabilities": item["missing_capabilities"],
                    "missing_roles": item["missing_roles"],
                }
                for item in candidates
            ],
        }
        return {
            "schema_version": 1,
            "status": status,
            "selection_mode": "deterministic_read_only_recommendation",
            "selection_algorithm_version": INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION,
            "required_capabilities": sorted(required_caps),
            "required_roles": sorted(required_role_set),
            "task_description_sha256": decision_payload["task_description_sha256"],
            "recommendation": recommendation,
            "best_candidate": candidates[0] if candidates else None,
            "candidates": candidates[:candidate_limit],
            "candidates_total": len(candidates),
            "component_plan": component_plan,
            "decision_sha256": hashlib.sha256(
                _canonical_bytes(decision_payload)
            ).hexdigest(),
            "selected_preset_persisted": False,
            "executes_commands": False,
            "mutates_state": False,
            "starts_models": False,
            "reserves_resources": False,
        }


__all__ = [
    "DEFAULT_INFERENCE_FLEET_PRESET_CATALOG_PATH",
    "INFERENCE_FLEET_PRESET_CATALOG_SCHEMA_VERSION",
    "INFERENCE_FLEET_SELECTION_ALGORITHM_VERSION",
    "InferenceFleetPresetCatalog",
    "InferenceFleetPresetCatalogError",
    "InferenceFleetPresetSelectionError",
    "inference_fleet_preset_catalog_fingerprint",
    "load_inference_fleet_preset_catalog",
    "validate_inference_fleet_preset_catalog",
]
