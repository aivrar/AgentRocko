"""Reusable inference-team specifications and deterministic no-effect plans.

The catalog describes logical team topology, not live teams.  Planning binds
each role either to an already configured model route or to a caller-supplied
model plus an optional engine preset and exact resource vector.  This module
does not create capsules, install components, load models, reserve resources,
or persist a selected plan.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from typing import Any

from .application_services import load_application_service_catalog
from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .harness_routing import (
    HarnessRoutingPolicy,
    default_harness_routing_policy,
    inference_team_harness_binding,
)
from .inference_fleet_presets import InferenceFleetPresetCatalog
from .resource_authority import ResourceAuthorityState, reserve
from .resource_contracts import (
    ReservationRecord,
    ResourceBudget,
    ResourceVector,
)


INFERENCE_TEAM_SPEC_CATALOG_SCHEMA_VERSION = "1.0.0"
INFERENCE_TEAM_PLAN_ALGORITHM_VERSION = "1.1.0"
MAX_INFERENCE_TEAM_CATALOG_BYTES = 2 * 1024 * 1024
MAX_INFERENCE_TEAM_SPECS = 64
MAX_INFERENCE_TEAM_ROLE_GROUPS = 16
MAX_INFERENCE_TEAM_SEATS = 64
MAX_INFERENCE_TEAM_EDGES = 64
MAX_INFERENCE_TEAM_ROUTES = 1024

INFERENCE_TEAM_ROLE_KINDS = (
    "orchestrator",
    "planner",
    "worker",
    "coder",
    "researcher",
    "reviewer",
    "browser",
    "media",
    "auxiliary",
    "verification",
)

_SOURCE_CATALOG_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "inference-team-specs.json"
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_TEAM_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
_SEMVER = re.compile(
    r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$"
)
_ROOT_FIELDS = frozenset(
    {"schema_version", "catalog_id", "product_id", "role_kinds", "team_specs"}
)
_SPEC_FIELDS = frozenset(
    {
        "team_spec_id",
        "version",
        "display_name",
        "description",
        "topology",
        "completion_authority_role_id",
        "reviewer_independence_required",
        "default_max_parallel_tasks",
        "roles",
        "edges",
    }
)
_ROLE_FIELDS = frozenset(
    {
        "role_id",
        "role_kind",
        "min_count",
        "default_count",
        "max_count",
        "coordinator",
        "independent",
        "required_engine_capabilities",
        "required_product_capabilities",
        "preferred_preset_ids",
        "model_binding",
        "route_binding",
        "resource_binding",
    }
)
_EDGE_FIELDS = frozenset(
    {"source_role_id", "target_role_id", "relationship"}
)
_BINDING_FIELDS = frozenset(
    {"role_id", "count", "route_ref", "preset_ref", "model_ref", "resource_request"}
)
_ROUTE_FIELDS = frozenset(
    {
        "route_ref",
        "provider_id",
        "model",
        "privacy",
        "transport",
        "supported_roles",
        "capacity",
    }
)
_EDGE_RELATIONSHIPS = frozenset(
    {"delegates", "requests_verification", "requests_review", "submits_evidence", "advises"}
)
_ADMISSION_CLASSES = frozenset({"batch", "interactive", "recovery"})


class InferenceTeamSpecCatalogError(ValueError):
    """The reusable team-spec catalog is malformed or references drifted data."""


class InferenceTeamPlanError(ValueError):
    """A caller supplied an invalid inference-team planning request."""


def _default_catalog_path() -> Path:
    relative = Path("agent_rocko_config/product/inference-team-specs.json")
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
    suffix = "agent_rocko_config/product/inference-team-specs.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_CATALOG_PATH


DEFAULT_INFERENCE_TEAM_SPEC_CATALOG_PATH = _default_catalog_path()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _strict(value: Any, fields: frozenset[str], path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InferenceTeamSpecCatalogError(f"{path} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise InferenceTeamSpecCatalogError(
            f"{path} is missing required field {missing[0]!r}"
        )
    if unknown:
        raise InferenceTeamSpecCatalogError(
            f"{path} contains unknown field {unknown[0]!r}"
        )
    return value


def _identifier(value: Any, path: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise InferenceTeamSpecCatalogError(f"{path} must be a stable identifier")
    return value


def _text(value: Any, path: str, *, maximum: int = 2048) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode("utf-8")) > maximum
        or any(character in value for character in "\r\n\0")
    ):
        raise InferenceTeamSpecCatalogError(f"{path} must be bounded control-free text")
    return value


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise InferenceTeamSpecCatalogError(f"{path} must be boolean")
    return value


def _bounded_int(value: Any, path: str, *, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise InferenceTeamSpecCatalogError(
            f"{path} must be between {minimum} and {maximum}"
        )
    return value


def _identifiers(
    value: Any,
    path: str,
    *,
    maximum: int = 64,
    allow_empty: bool = False,
) -> list[str]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, list):
        raise InferenceTeamSpecCatalogError(f"{path} must be an array")
    if len(value) > maximum or (not allow_empty and not value):
        raise InferenceTeamSpecCatalogError(f"{path} has an invalid item count")
    result = [_identifier(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if len(result) != len(set(result)):
        raise InferenceTeamSpecCatalogError(f"{path} must not contain duplicates")
    return result


def _known_product_capability_ids() -> frozenset[str]:
    return frozenset(item.capability_id for item in load_application_service_catalog())


def validate_inference_team_spec_catalog(
    value: Any,
    *,
    fleet_catalog: Mapping[str, Any],
    known_product_capabilities: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate exact topology plus every engine and product-capability reference."""

    root = _strict(value, _ROOT_FIELDS, "catalog")
    if root["schema_version"] != INFERENCE_TEAM_SPEC_CATALOG_SCHEMA_VERSION:
        raise InferenceTeamSpecCatalogError("catalog schema_version is unsupported")
    if root["catalog_id"] != "agent-rocko.inference-team-specs/1":
        raise InferenceTeamSpecCatalogError("catalog catalog_id is invalid")
    if root["product_id"] != "agent-rocko":
        raise InferenceTeamSpecCatalogError("catalog product_id is invalid")
    role_kinds = _identifiers(root["role_kinds"], "catalog.role_kinds")
    if tuple(role_kinds) != INFERENCE_TEAM_ROLE_KINDS:
        raise InferenceTeamSpecCatalogError("catalog role_kinds differs from the contract")

    if not isinstance(fleet_catalog, Mapping):
        raise InferenceTeamSpecCatalogError("fleet_catalog must be an object")
    raw_presets = fleet_catalog.get("presets")
    if not isinstance(raw_presets, list):
        raise InferenceTeamSpecCatalogError("fleet_catalog presets are unavailable")
    presets = {
        item.get("preset_id"): item
        for item in raw_presets
        if isinstance(item, Mapping) and isinstance(item.get("preset_id"), str)
    }
    known_capabilities = frozenset(
        known_product_capabilities
        if known_product_capabilities is not None
        else _known_product_capability_ids()
    )

    raw_specs = root["team_specs"]
    if not isinstance(raw_specs, list) or not raw_specs:
        raise InferenceTeamSpecCatalogError("catalog team_specs must be non-empty")
    if len(raw_specs) > MAX_INFERENCE_TEAM_SPECS:
        raise InferenceTeamSpecCatalogError("catalog team spec count exceeds its bound")
    spec_ids: set[str] = set()
    for spec_index, raw_spec in enumerate(raw_specs):
        spec_path = f"catalog.team_specs[{spec_index}]"
        spec = _strict(raw_spec, _SPEC_FIELDS, spec_path)
        spec_id = _identifier(spec["team_spec_id"], f"{spec_path}.team_spec_id")
        if spec_id in spec_ids:
            raise InferenceTeamSpecCatalogError(
                f"catalog has duplicate team_spec_id {spec_id!r}"
            )
        spec_ids.add(spec_id)
        if not isinstance(spec["version"], str) or _SEMVER.fullmatch(
            spec["version"]
        ) is None:
            raise InferenceTeamSpecCatalogError(
                f"{spec_path}.version must be semantic version text"
            )
        _text(spec["display_name"], f"{spec_path}.display_name")
        _text(spec["description"], f"{spec_path}.description")
        if spec["topology"] != "review_gated_star":
            raise InferenceTeamSpecCatalogError(f"{spec_path}.topology is unsupported")
        completion_role = _identifier(
            spec["completion_authority_role_id"],
            f"{spec_path}.completion_authority_role_id",
        )
        reviewer_required = _boolean(
            spec["reviewer_independence_required"],
            f"{spec_path}.reviewer_independence_required",
        )
        _bounded_int(
            spec["default_max_parallel_tasks"],
            f"{spec_path}.default_max_parallel_tasks",
            minimum=1,
            maximum=MAX_INFERENCE_TEAM_SEATS,
        )
        raw_roles = spec["roles"]
        if not isinstance(raw_roles, list) or not raw_roles:
            raise InferenceTeamSpecCatalogError(f"{spec_path}.roles must be non-empty")
        if len(raw_roles) > MAX_INFERENCE_TEAM_ROLE_GROUPS:
            raise InferenceTeamSpecCatalogError(f"{spec_path}.roles exceeds its bound")
        roles: dict[str, Mapping[str, Any]] = {}
        max_seats = 0
        for role_index, raw_role in enumerate(raw_roles):
            role_path = f"{spec_path}.roles[{role_index}]"
            role = _strict(raw_role, _ROLE_FIELDS, role_path)
            role_id = _identifier(role["role_id"], f"{role_path}.role_id")
            if role_id in roles:
                raise InferenceTeamSpecCatalogError(
                    f"{spec_path} has duplicate role_id {role_id!r}"
                )
            roles[role_id] = role
            if role["role_kind"] not in INFERENCE_TEAM_ROLE_KINDS:
                raise InferenceTeamSpecCatalogError(
                    f"{role_path}.role_kind is unsupported"
                )
            minimum = _bounded_int(
                role["min_count"], f"{role_path}.min_count", minimum=1, maximum=32
            )
            default = _bounded_int(
                role["default_count"],
                f"{role_path}.default_count",
                minimum=minimum,
                maximum=32,
            )
            maximum = _bounded_int(
                role["max_count"],
                f"{role_path}.max_count",
                minimum=default,
                maximum=32,
            )
            max_seats += maximum
            _boolean(role["coordinator"], f"{role_path}.coordinator")
            _boolean(role["independent"], f"{role_path}.independent")
            engine_capabilities = set(
                _identifiers(
                    role["required_engine_capabilities"],
                    f"{role_path}.required_engine_capabilities",
                )
            )
            product_capabilities = _identifiers(
                role["required_product_capabilities"],
                f"{role_path}.required_product_capabilities",
                allow_empty=True,
            )
            missing_product = sorted(set(product_capabilities) - known_capabilities)
            if missing_product:
                raise InferenceTeamSpecCatalogError(
                    f"{role_path} references unknown product capability "
                    f"{missing_product[0]!r}"
                )
            preferred = _identifiers(
                role["preferred_preset_ids"], f"{role_path}.preferred_preset_ids"
            )
            for preset_id in preferred:
                preset = presets.get(preset_id)
                if preset is None:
                    raise InferenceTeamSpecCatalogError(
                        f"{role_path} references unknown preset {preset_id!r}"
                    )
                if role["role_kind"] not in preset.get("supported_roles", []):
                    raise InferenceTeamSpecCatalogError(
                        f"{role_path} preset {preset_id!r} does not support its role"
                    )
                missing_engine = sorted(
                    engine_capabilities - set(preset.get("selection_capabilities", []))
                )
                if missing_engine:
                    raise InferenceTeamSpecCatalogError(
                        f"{role_path} preset {preset_id!r} lacks capability "
                        f"{missing_engine[0]!r}"
                    )
            if role["model_binding"] != "caller_supplied":
                raise InferenceTeamSpecCatalogError(
                    f"{role_path}.model_binding must remain caller_supplied"
                )
            if role["route_binding"] != "caller_supplied_or_planned":
                raise InferenceTeamSpecCatalogError(
                    f"{role_path}.route_binding is unsupported"
                )
            if role["resource_binding"] != "caller_supplied_for_new_route":
                raise InferenceTeamSpecCatalogError(
                    f"{role_path}.resource_binding is unsupported"
                )
        if max_seats > MAX_INFERENCE_TEAM_SEATS:
            raise InferenceTeamSpecCatalogError(f"{spec_path} maximum seats exceed 64")
        coordinators = [
            role_id for role_id, role in roles.items() if role["coordinator"]
        ]
        if coordinators != [completion_role]:
            raise InferenceTeamSpecCatalogError(
                f"{spec_path} must have one completion-owning coordinator"
            )
        if reviewer_required and not any(
            role["role_kind"] == "reviewer" and role["independent"]
            for role in roles.values()
        ):
            raise InferenceTeamSpecCatalogError(
                f"{spec_path} requires an independent reviewer"
            )

        raw_edges = spec["edges"]
        if not isinstance(raw_edges, list) or not raw_edges:
            raise InferenceTeamSpecCatalogError(f"{spec_path}.edges must be non-empty")
        if len(raw_edges) > MAX_INFERENCE_TEAM_EDGES:
            raise InferenceTeamSpecCatalogError(f"{spec_path}.edges exceeds its bound")
        edges: set[tuple[str, str, str]] = set()
        reachable = {completion_role}
        for edge_index, raw_edge in enumerate(raw_edges):
            edge_path = f"{spec_path}.edges[{edge_index}]"
            edge = _strict(raw_edge, _EDGE_FIELDS, edge_path)
            source = _identifier(edge["source_role_id"], f"{edge_path}.source_role_id")
            target = _identifier(edge["target_role_id"], f"{edge_path}.target_role_id")
            relationship = edge["relationship"]
            if source not in roles or target not in roles or source == target:
                raise InferenceTeamSpecCatalogError(
                    f"{edge_path} has an invalid role reference"
                )
            if relationship not in _EDGE_RELATIONSHIPS:
                raise InferenceTeamSpecCatalogError(
                    f"{edge_path}.relationship is unsupported"
                )
            identity = (source, target, relationship)
            if identity in edges:
                raise InferenceTeamSpecCatalogError(f"{edge_path} is duplicated")
            edges.add(identity)
        while True:
            expanded = reachable | {
                target for source, target, _relationship in edges if source in reachable
            }
            if expanded == reachable:
                break
            reachable = expanded
        if reachable != set(roles):
            raise InferenceTeamSpecCatalogError(
                f"{spec_path} has roles unreachable from its coordinator"
            )
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def load_inference_team_spec_catalog(
    path: str | Path | None = None,
    *,
    fleet_catalog: Mapping[str, Any],
    known_product_capabilities: Sequence[str] | None = None,
) -> dict[str, Any]:
    selected = Path(path) if path is not None else DEFAULT_INFERENCE_TEAM_SPEC_CATALOG_PATH
    raw = read_bounded_bytes(selected, max_bytes=MAX_INFERENCE_TEAM_CATALOG_BYTES)
    try:
        value = loads_bounded_json(raw, max_bytes=MAX_INFERENCE_TEAM_CATALOG_BYTES)
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
        raise InferenceTeamSpecCatalogError(
            "inference-team spec catalog is invalid JSON"
        ) from error
    return validate_inference_team_spec_catalog(
        value,
        fleet_catalog=fleet_catalog,
        known_product_capabilities=known_product_capabilities,
    )


def inference_team_spec_catalog_fingerprint(
    catalog: Mapping[str, Any],
    *,
    fleet_catalog: Mapping[str, Any],
    known_product_capabilities: Sequence[str] | None = None,
) -> str:
    validated = validate_inference_team_spec_catalog(
        catalog,
        fleet_catalog=fleet_catalog,
        known_product_capabilities=known_product_capabilities,
    )
    return hashlib.sha256(_canonical_bytes(validated)).hexdigest()


def _request_text(value: Any, field: str, *, maximum: int = 1024) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode("utf-8")) > maximum
        or any(character in value for character in "\r\n\0")
    ):
        raise InferenceTeamPlanError(f"{field} must be bounded control-free text")
    return value


def _request_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise InferenceTeamPlanError(f"{field} must be a stable identifier")
    return value


def _resource_snapshot_state(snapshot: Mapping[str, Any]) -> ResourceAuthorityState:
    if not isinstance(snapshot, Mapping):
        raise InferenceTeamPlanError("resource snapshot must be an object")
    try:
        budget = ResourceBudget.from_dict(snapshot["budget"])
        reservations: dict[str, ReservationRecord] = {}
        leases = snapshot.get("active_leases", [])
        if not isinstance(leases, list):
            raise TypeError("active_leases must be an array")
        for lease in leases:
            receipt = lease["receipt"]
            record = ReservationRecord.from_dict(receipt["reservation_record"])
            reservations[record.record_id] = record
        return ResourceAuthorityState(budget, reservations)
    except (KeyError, TypeError, ValueError) as error:
        raise InferenceTeamPlanError("resource snapshot is invalid") from error


def _normalize_routes(value: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise InferenceTeamPlanError("model routes must be an array")
    if len(value) > MAX_INFERENCE_TEAM_ROUTES:
        raise InferenceTeamPlanError("model routes exceed their bound")
    routes: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(value):
        if (not isinstance(raw, Mapping) or not _ROUTE_FIELDS <= set(raw)
                or set(raw) - _ROUTE_FIELDS - {"context_tokens", "usage_policy", "reasoning_effort",
                                               "agent_tools", "agent_tools_reason"}):  # localtools1
            raise InferenceTeamPlanError(f"model_routes[{index}] fields differ")
        context = raw.get("context_tokens")
        if 'reasoning_effort' in raw:
            effort = raw['reasoning_effort']
            if not isinstance(effort,str) or not effort or len(effort)>64 or effort.strip()!=effort:
                raise InferenceTeamPlanError('model route reasoning effort is invalid')
        if 'usage_policy' in raw and raw['usage_policy'] not in ('unknown','free_tier','trial','metered'):
            raise InferenceTeamPlanError('model route usage policy is invalid')
        if context is not None and (type(context) is not int or not 512 <= context <= 2_097_152):
            raise InferenceTeamPlanError("model route context_tokens is invalid")
        # Optional selection metadata is not part of this team's canonical
        # topology binding. Preserve existing reviewed-plan identities.
        route_ref = _request_text(raw["route_ref"], f"model_routes[{index}].route_ref")
        if route_ref in routes:
            raise InferenceTeamPlanError("model route references must be unique")
        roles = raw["supported_roles"]
        if isinstance(roles, (str, bytes, bytearray)) or not isinstance(roles, Sequence):
            raise InferenceTeamPlanError("model route supported_roles must be an array")
        normalized_roles = sorted(
            {_request_identifier(role, "model route supported role") for role in roles}
        )
        if not normalized_roles or any(
            role not in INFERENCE_TEAM_ROLE_KINDS for role in normalized_roles
        ):
            raise InferenceTeamPlanError("model route has unsupported roles")
        capacity = raw["capacity"]
        if isinstance(capacity, bool) or not isinstance(capacity, int) or not 1 <= capacity <= 64:
            raise InferenceTeamPlanError("model route capacity is invalid")
        routes[route_ref] = {
            "route_ref": route_ref,
            "provider_id": _request_text(raw["provider_id"], "model route provider_id"),
            "model": _request_text(raw["model"], "model route model"),
            "privacy": _request_text(raw["privacy"], "model route privacy"),
            "transport": _request_text(raw["transport"], "model route transport"),
            "supported_roles": normalized_roles,
            "capacity": capacity,
        }
    return routes


def normalize_inference_model_routes(
    value: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], ...]:
    """Validate and deterministically order sanitized configured model routes."""

    routes = _normalize_routes(value)
    return tuple(routes[route_ref] for route_ref in sorted(routes))


class InferenceTeamSpecCatalog:
    """Strict reusable team catalog composed with the fleet-preset authority."""

    def __init__(
        self,
        fleet_presets: InferenceFleetPresetCatalog,
        *,
        catalog: Mapping[str, Any] | None = None,
        known_product_capabilities: Sequence[str] | None = None,
        routing_policy: HarnessRoutingPolicy | None = None,
    ) -> None:
        if not isinstance(fleet_presets, InferenceFleetPresetCatalog):
            raise TypeError("fleet_presets must be InferenceFleetPresetCatalog")
        if routing_policy is not None and not isinstance(
            routing_policy, HarnessRoutingPolicy
        ):
            raise TypeError("routing_policy must be a HarnessRoutingPolicy or null")
        self.fleet_presets = fleet_presets
        self.routing_policy = (
            default_harness_routing_policy()
            if routing_policy is None
            else routing_policy
        )
        self.known_product_capabilities = frozenset(
            known_product_capabilities
            if known_product_capabilities is not None
            else _known_product_capability_ids()
        )
        self.catalog = (
            load_inference_team_spec_catalog(
                fleet_catalog=fleet_presets.catalog,
                known_product_capabilities=self.known_product_capabilities,
            )
            if catalog is None
            else validate_inference_team_spec_catalog(
                catalog,
                fleet_catalog=fleet_presets.catalog,
                known_product_capabilities=self.known_product_capabilities,
            )
        )
        self.catalog_fingerprint = inference_team_spec_catalog_fingerprint(
            self.catalog,
            fleet_catalog=fleet_presets.catalog,
            known_product_capabilities=self.known_product_capabilities,
        )
        self._specs = {item["team_spec_id"]: item for item in self.catalog["team_specs"]}
        self._raw_presets = {
            item["preset_id"]: item for item in fleet_presets.catalog["presets"]
        }

    def _spec(self, team_spec_ref: str) -> Mapping[str, Any]:
        reference = _request_text(team_spec_ref, "team_spec_ref", maximum=256)
        if "@" not in reference:
            raise InferenceTeamPlanError("team_spec_ref must include an exact version")
        spec_id, version = reference.rsplit("@", 1)
        spec = self._specs.get(spec_id)
        if spec is None or spec["version"] != version:
            raise InferenceTeamPlanError("team_spec_ref is unknown")
        return spec

    def project(
        self,
        *,
        component_state: Mapping[str, Any] | None = None,
        model_routes: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        fleet = self.fleet_presets.project(state=component_state)
        public_presets = {item["preset_id"]: item for item in fleet["presets"]}
        routes = _normalize_routes(model_routes)
        specs: list[dict[str, Any]] = []
        for catalog_spec in sorted(
            self.catalog["team_specs"], key=lambda item: item["team_spec_id"]
        ):
            spec = deepcopy(catalog_spec)
            public_roles = []
            all_roles_have_qualified_candidate = True
            for role in spec["roles"]:
                candidates = []
                for preset_id in role["preferred_preset_ids"]:
                    preset = public_presets[preset_id]
                    candidates.append(
                        {
                            "preset_ref": preset["preset_ref"],
                            "qualification_state": preset["qualification_state"],
                            "installation_state": preset["installation_state"],
                            "qualification_blockers": list(
                                preset["qualification_blockers"]
                            ),
                        }
                    )
                role_has_qualified = any(
                    item["qualification_state"] == "qualified" for item in candidates
                )
                all_roles_have_qualified_candidate &= role_has_qualified
                public_roles.append(
                    {
                        **dict(role),
                        "compatible_preset_candidates": candidates,
                        "qualified_engine_candidate_available": role_has_qualified,
                    }
                )
            specs.append(
                {
                    **{key: value for key, value in spec.items() if key != "roles"},
                    "team_spec_ref": f"{spec['team_spec_id']}@{spec['version']}",
                    "roles": public_roles,
                    "qualification_state": (
                        "qualified_structure"
                        if all_roles_have_qualified_candidate
                        else "engine_qualification_required"
                    ),
                    "product_capability_declarations_verified": True,
                    "request_ready": False,
                    "request_readiness_reason": (
                        "Reusable topology does not bind live routes, models, or resources"
                    ),
                }
            )
        return {
            "schema_version": INFERENCE_TEAM_SPEC_CATALOG_SCHEMA_VERSION,
            "catalog_id": self.catalog["catalog_id"],
            "catalog_fingerprint": self.catalog_fingerprint,
            "fleet_catalog_fingerprint": self.fleet_presets.catalog_fingerprint,
            "component_state_change_token": fleet["component_state_change_token"],
            "team_spec_count": len(specs),
            "team_specs": specs,
            "configured_model_routes": list(routes.values()),
            "configured_model_route_count": len(routes),
            "live_logical_teams_included": False,
            "secrets_included": False,
            "executes_commands": False,
            "mutates_state": False,
            "starts_models": False,
        }

    def plan(
        self,
        *,
        team_spec_ref: str,
        team_name: str,
        role_bindings: Sequence[Mapping[str, Any]] = (),
        resource_admission_class: str = "batch",
        component_state: Mapping[str, Any] | None = None,
        model_routes: Sequence[Mapping[str, Any]] = (),
        resource_snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return one deterministic plan without persisting or adopting it."""

        spec = self._spec(team_spec_ref)
        name = _request_text(team_name, "team_name", maximum=64)
        if _TEAM_NAME.fullmatch(name) is None:
            raise InferenceTeamPlanError("team_name contains unsupported characters")
        if (
            not isinstance(resource_admission_class, str)
            or resource_admission_class not in _ADMISSION_CLASSES
        ):
            raise InferenceTeamPlanError("resource_admission_class is unsupported")
        if (
            isinstance(role_bindings, (str, bytes, bytearray))
            or not isinstance(role_bindings, Sequence)
            or len(role_bindings) > MAX_INFERENCE_TEAM_ROLE_GROUPS
        ):
            raise InferenceTeamPlanError("role_bindings must be a bounded array")
        role_specs = {item["role_id"]: item for item in spec["roles"]}
        bindings: dict[str, Mapping[str, Any]] = {}
        for index, raw in enumerate(role_bindings):
            if not isinstance(raw, Mapping):
                raise InferenceTeamPlanError(f"role_bindings[{index}] must be an object")
            unknown = sorted(set(raw) - _BINDING_FIELDS)
            if unknown:
                raise InferenceTeamPlanError(
                    f"role_bindings[{index}] contains unsupported field {unknown[0]!r}"
                )
            role_id = _request_identifier(
                raw.get("role_id"), f"role_bindings[{index}].role_id"
            )
            if role_id not in role_specs:
                raise InferenceTeamPlanError(f"unknown role_id {role_id!r}")
            if role_id in bindings:
                raise InferenceTeamPlanError("role_bindings role_id must be unique")
            bindings[role_id] = raw

        routes = _normalize_routes(model_routes)
        # Keep selection-only metadata outside the canonical route binding,
        # while still checking compatibility before offering team adoption.
        selection_routes = {row["route_ref"]: row for row in model_routes}
        route_seats: dict[str, int] = {}
        fleet_projection = self.fleet_presets.project(state=component_state)
        public_presets = {
            item["preset_ref"]: item for item in fleet_projection["presets"]
        }
        blockers: list[str] = []
        warnings: list[str] = []
        actions: list[dict[str, Any]] = []
        roles: list[dict[str, Any]] = []
        component_ids: set[str] = set()
        resource_requests: list[tuple[str, ResourceVector]] = []

        for role_id, role_spec in role_specs.items():
            binding = bindings.get(role_id, {})
            count = binding.get("count", role_spec["default_count"])
            if (
                isinstance(count, bool)
                or not isinstance(count, int)
                or not role_spec["min_count"] <= count <= role_spec["max_count"]
            ):
                raise InferenceTeamPlanError(
                    f"role {role_id!r} count is outside its catalog range"
                )
            route_ref = binding.get("route_ref")
            preset_ref = binding.get("preset_ref")
            model_ref = binding.get("model_ref")
            resource_request = binding.get("resource_request")
            role_blockers: list[str] = []
            resolved: dict[str, Any] = {
                "role_id": role_id,
                "role_kind": role_spec["role_kind"],
                "count": count,
                "coordinator": role_spec["coordinator"],
                "independent": role_spec["independent"],
                "required_product_capabilities": list(
                    role_spec["required_product_capabilities"]
                ),
                "product_capability_declarations_verified": True,
                "harness_routing": inference_team_harness_binding(
                    role_spec["role_kind"],
                    role_spec["required_product_capabilities"],
                    routing_policy=self.routing_policy,
                ),
            }
            if route_ref is not None:
                route_ref = _request_text(route_ref, f"role {role_id} route_ref")
                if any(value is not None for value in (preset_ref, model_ref, resource_request)):
                    raise InferenceTeamPlanError(
                        f"role {role_id!r} existing route cannot also request a new route"
                    )
                route = routes.get(route_ref)
                if route is None:
                    role_blockers.append(f"role:{role_id}:model_route_unknown:{route_ref}")
                    resolved.update({"binding_mode": "existing_route", "route_ref": route_ref})
                else:
                    from .model_route_selection import require_agent_tool_support

                    try:
                        require_agent_tool_support(
                            selection_routes[route_ref],
                            role_spec["required_product_capabilities"],
                        )
                    except ValueError as error:
                        role_blockers.append(
                            f"role:{role_id}:agent_tools_unsupported:{route_ref}:"
                            + getattr(error, "blocker", "DeepSeek agent tools require reasoning Off")
                        )
                    if role_spec["role_kind"] not in route["supported_roles"]:
                        role_blockers.append(
                            f"role:{role_id}:route_role_unsupported:{route_ref}"
                        )
                    route_seats[route_ref] = route_seats.get(route_ref, 0) + count
                    resolved.update(
                        {
                            "binding_mode": "adopt_existing_route",
                            "route": route,
                            "model_binding": "existing_route",
                        }
                    )
                    actions.append(
                        {
                            "action": "adopt_existing_model_route",
                            "role_id": role_id,
                            "route_ref": route_ref,
                            "count": count,
                            "owned_after_apply": False,
                        }
                    )
            else:
                resolved["binding_mode"] = "plan_new_local_route"
                if preset_ref is None:
                    role_blockers.append(f"role:{role_id}:preset_ref_required")
                    resolved["compatible_preset_refs"] = [
                        f"{preset_id}@{self._raw_presets[preset_id]['version']}"
                        for preset_id in role_spec["preferred_preset_ids"]
                    ]
                else:
                    preset_ref = _request_text(
                        preset_ref, f"role {role_id} preset_ref", maximum=256
                    )
                    preset = public_presets.get(preset_ref)
                    if preset is None:
                        role_blockers.append(
                            f"role:{role_id}:preset_ref_unknown:{preset_ref}"
                        )
                    else:
                        raw_preset = self._raw_presets[preset["preset_id"]]
                        if role_spec["role_kind"] not in preset["supported_roles"]:
                            role_blockers.append(
                                f"role:{role_id}:preset_role_unsupported:{preset_ref}"
                            )
                        missing_engine = sorted(
                            set(role_spec["required_engine_capabilities"])
                            - set(preset["selection_capabilities"])
                        )
                        role_blockers.extend(
                            f"role:{role_id}:engine_capability_missing:{capability}"
                            for capability in missing_engine
                        )
                        if preset["qualification_state"] != "qualified":
                            role_blockers.append(
                                f"role:{role_id}:preset_{preset['qualification_state']}"
                            )
                        component_ids.update(raw_preset["component_ids"])
                        resolved["preset"] = preset
                if model_ref is None:
                    role_blockers.append(f"role:{role_id}:model_ref_required")
                else:
                    resolved["model_ref"] = _request_text(
                        model_ref, f"role {role_id} model_ref", maximum=1024
                    )
                if resource_request is None:
                    role_blockers.append(f"role:{role_id}:resource_request_required")
                else:
                    try:
                        vector = ResourceVector.from_dict(resource_request)
                    except (TypeError, ValueError) as error:
                        raise InferenceTeamPlanError(
                            f"role {role_id!r} resource_request is invalid"
                        ) from error
                    if not any(
                        (
                            vector.cpu_millicores,
                            vector.ram_bytes,
                            vector.process_slots,
                            vector.io_read_bytes_per_second,
                            vector.io_write_bytes_per_second,
                            vector.network_receive_bytes_per_second,
                            vector.network_send_bytes_per_second,
                            *vector.vram_bytes_by_device.values(),
                            *vector.provider_slots_by_provider.values(),
                        )
                    ):
                        raise InferenceTeamPlanError(
                            f"role {role_id!r} resource_request must be non-zero"
                        )
                    resolved["resource_request"] = vector.as_dict()
                    resource_requests.append((role_id, vector))
                actions.append(
                    {
                        "action": "plan_new_local_model_route",
                        "role_id": role_id,
                        "preset_ref": preset_ref,
                        "model_ref": resolved.get("model_ref"),
                        "count": count,
                        "owned_after_apply": True,
                    }
                )
            resolved["blockers"] = sorted(set(role_blockers))
            blockers.extend(role_blockers)
            roles.append(resolved)

        total_seats = sum(role["count"] for role in roles)
        if total_seats > MAX_INFERENCE_TEAM_SEATS:
            raise InferenceTeamPlanError("planned team seats exceed 64")
        if spec["reviewer_independence_required"]:
            non_reviewer_routes: set[str] = set()
            non_reviewer_models: set[tuple[str, str]] = set()
            non_reviewer_planned: set[tuple[str, str]] = set()
            for role in roles:
                if role["role_kind"] == "reviewer":
                    continue
                bound_route = role.get("route")
                if isinstance(bound_route, Mapping) and isinstance(bound_route.get("route_ref"), str):
                    non_reviewer_routes.add(bound_route["route_ref"])
                    if isinstance(bound_route.get("provider_id"), str) and isinstance(bound_route.get("model"), str):
                        non_reviewer_models.add((bound_route["provider_id"], bound_route["model"]))
                elif isinstance(role.get("route_ref"), str):
                    non_reviewer_routes.add(role["route_ref"])
                preset_obj = role.get("preset")
                preset_key = preset_obj.get("preset_ref") if isinstance(preset_obj, Mapping) else None
                model_key = role.get("model_ref")
                if isinstance(preset_key, str) and isinstance(model_key, str):
                    non_reviewer_planned.add((preset_key, model_key))
            for role in roles:
                if role["role_kind"] != "reviewer" or not role["independent"]:
                    continue
                indep_blocker: str | None = None
                bound_route = role.get("route")
                if isinstance(bound_route, Mapping) and isinstance(bound_route.get("route_ref"), str):
                    r_ref = bound_route["route_ref"]
                    r_pair = (bound_route.get("provider_id"), bound_route.get("model"))
                    if r_ref in non_reviewer_routes or r_pair in non_reviewer_models:
                        indep_blocker = f"role:{role['role_id']}:reviewer_not_independent:{r_ref}"
                elif isinstance(role.get("route_ref"), str) and role["route_ref"] in non_reviewer_routes:
                    indep_blocker = f"role:{role['role_id']}:reviewer_not_independent:{role['route_ref']}"
                else:
                    preset_obj = role.get("preset")
                    preset_key = preset_obj.get("preset_ref") if isinstance(preset_obj, Mapping) else None
                    model_key = role.get("model_ref")
                    if isinstance(preset_key, str) and isinstance(model_key, str) and (preset_key, model_key) in non_reviewer_planned:
                        indep_blocker = f"role:{role['role_id']}:reviewer_not_independent:{preset_key}:{model_key}"
                if indep_blocker is not None:
                    role["blockers"] = sorted({*role["blockers"], indep_blocker})
                    blockers.append(indep_blocker)
        for route_ref, requested in sorted(route_seats.items()):
            capacity = routes[route_ref]["capacity"]
            if requested > capacity:
                blockers.append(
                    f"model_route:{route_ref}:capacity_exceeded:{requested}>{capacity}"
                )

        component_plan = None
        approvals_required: list[str] = []
        if component_ids:
            component_plan = self.fleet_presets.plan_components(
                sorted(component_ids), state=component_state
            )
            if component_plan["confirmation"]["required"]:
                approvals_required.append("optional_component_expensive_work_confirmation")
            if component_plan["blocked"]:
                blockers.append("optional_component_plan_blocked")

        resource_preview: dict[str, Any]
        if resource_requests and resource_snapshot is None:
            blockers.append("resource_broker_snapshot_unavailable")
            resource_preview = {
                "status": "unavailable",
                "reason": "No authoritative H2 snapshot was supplied",
                "reservations": [],
            }
        elif resource_requests and resource_snapshot is not None:
            state = _resource_snapshot_state(resource_snapshot)
            snapshot_sha256 = hashlib.sha256(
                _canonical_bytes(resource_snapshot)
            ).hexdigest()
            reservations = []
            for role_id, vector in resource_requests:
                request_id = "team-preview-" + hashlib.sha256(
                    _canonical_bytes(
                        {
                            "catalog_fingerprint": self.catalog_fingerprint,
                            "team_spec_ref": team_spec_ref,
                            "team_name": name,
                            "role_id": role_id,
                            "resource_snapshot_sha256": snapshot_sha256,
                            "requested": vector.as_dict(),
                        }
                    )
                ).hexdigest()[:24]
                decision, next_state = reserve(
                    state,
                    {
                        "request_id": request_id,
                        "admission_class": {"name": resource_admission_class},
                        "requested": vector.as_dict(),
                    },
                )
                reservations.append(
                    {
                        "role_id": role_id,
                        "request_id": request_id,
                        "admitted_in_preview": decision.admitted,
                        "reason": decision.reason,
                        "requested": vector.as_dict(),
                    }
                )
                if decision.admitted:
                    state = next_state
                else:
                    blockers.append(
                        f"role:{role_id}:resource_conflict:{decision.reason or 'rejected'}"
                    )
            resource_preview = {
                "status": (
                    "admissible" if all(item["admitted_in_preview"] for item in reservations)
                    else "conflict"
                ),
                "broker_id": resource_snapshot.get("broker_id"),
                "broker_revision": resource_snapshot.get("revision"),
                "resource_snapshot_sha256": snapshot_sha256,
                "admission_class": resource_admission_class,
                "reservations": reservations,
                "provider_quota_or_workspace_locks_evaluated": False,
                "note": (
                    "Apply must recheck the exact broker revision and atomically admit "
                    "full provider quota and workspace constraints"
                ),
            }
        else:
            resource_preview = {
                "status": "not_required_for_existing_routes",
                "reservations": [],
            }

        blockers = sorted(set(blockers))
        warnings = sorted(
            set(
                warnings
                + [
                    "Product capability readiness is rechecked by the application registry at apply time",
                    "Route availability is leased at dispatch time; this plan checks declared capacity only",
                ]
            )
        )
        status = (
            "blocked"
            if blockers
            else "approval_required"
            if approvals_required
            else "review_ready"
        )
        semantic_plan = {
            "plan_algorithm_version": INFERENCE_TEAM_PLAN_ALGORITHM_VERSION,
            "catalog_fingerprint": self.catalog_fingerprint,
            "fleet_catalog_fingerprint": self.fleet_presets.catalog_fingerprint,
            "component_state_change_token": fleet_projection[
                "component_state_change_token"
            ],
            "team_spec_ref": team_spec_ref,
            "team_name": name,
            "topology": spec["topology"],
            "completion_authority_role_id": spec[
                "completion_authority_role_id"
            ],
            "reviewer_independence_required": spec[
                "reviewer_independence_required"
            ],
            "default_max_parallel_tasks": spec["default_max_parallel_tasks"],
            "roles": roles,
            "edges": deepcopy(spec["edges"]),
            "actions": actions,
            "component_plan": component_plan,
            "resource_preview": resource_preview,
            "blockers": blockers,
            "approvals_required": approvals_required,
            "warnings": warnings,
        }
        plan_sha256 = hashlib.sha256(_canonical_bytes(semantic_plan)).hexdigest()
        return {
            "schema_version": 1,
            "plan_id": "team-plan-" + plan_sha256[:24],
            "plan_sha256": plan_sha256,
            "status": status,
            **semantic_plan,
            "summary": {
                "role_groups": len(roles),
                "seats": total_seats,
                "existing_route_groups": sum(
                    role["binding_mode"] == "adopt_existing_route" for role in roles
                ),
                "new_route_groups": sum(
                    role["binding_mode"] == "plan_new_local_route" for role in roles
                ),
                "blocker_count": len(blockers),
                "approval_count": len(approvals_required),
            },
            "rollback_scope": {
                "existing_routes_owned": False,
                "new_routes_owned_after_apply": True,
                "release_only_owned_resource_leases": True,
                "stop_only_owned_model_workers": True,
                "shared_component_installs_automatically_removed": False,
                "logical_team_membership_owned_by_agent_graph": True,
            },
            "apply_available": False,
            "apply_gap": (
                "No transaction yet binds a reviewed plan to agent-graph capsules, "
                "component locks, model workers, and H2 leases with rollback"
            ),
            "plan_persisted": False,
            "executes_commands": False,
            "mutates_state": False,
            "installs_components": False,
            "starts_models": False,
            "reserves_resources": False,
            "creates_logical_team": False,
        }


__all__ = [
    "DEFAULT_INFERENCE_TEAM_SPEC_CATALOG_PATH",
    "INFERENCE_TEAM_PLAN_ALGORITHM_VERSION",
    "INFERENCE_TEAM_ROLE_KINDS",
    "INFERENCE_TEAM_SPEC_CATALOG_SCHEMA_VERSION",
    "InferenceTeamPlanError",
    "InferenceTeamSpecCatalog",
    "InferenceTeamSpecCatalogError",
    "inference_team_spec_catalog_fingerprint",
    "load_inference_team_spec_catalog",
    "normalize_inference_model_routes",
    "validate_inference_team_spec_catalog",
]
