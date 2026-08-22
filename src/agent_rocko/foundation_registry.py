"""Filesystem-only loader and validator for the F0 foundation registry."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


PathLike = Union[str, Path]


@dataclass(frozen=True)
class ValidationIssue:
    """Field-specific, deterministic validation issue."""

    path: str
    code: str
    message: str


class FoundationRegistryValidationError(ValueError):
    """Raised when registry validation fails."""

    __slots__ = ("issues",)

    def __init__(self, issues: Sequence[ValidationIssue]):
        super().__init__("Foundation registry validation failed")
        self.issues: Tuple[ValidationIssue, ...] = tuple(_sorted_issues(issues))

    def as_dicts(self) -> List[Dict[str, str]]:
        return [
            {"path": issue.path, "code": issue.code, "message": issue.message}
            for issue in self.issues
        ]


DEFAULT_REGISTRY_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "foundation"
    / "service-registry.json"
)

EXPECTED_SCHEMA_VERSION = "1.0.0"
REQUIRED_TOP_LEVEL = {"schema_version", "services"}
ALLOWED_TOP_LEVEL = frozenset({"schema_version", "services", "notes"})
EXPECTED_SERVICES = ("tq", "omni", "tts", "video_maker")
REQUIRED_SERVICE_FIELDS = frozenset(
    {
        "identity",
        "display_name",
        "runtime_type",
        "preferred_port",
        "authoritative_plan_source",
        "integration_mode",
        "isolation_policy",
        "resolution_status",
    }
)
ALLOWED_SERVICE_FIELDS = frozenset(REQUIRED_SERVICE_FIELDS | {"notes"})
RESOLUTION_STATUSES = frozenset({"resolved", "unresolved"})
INTEGRATION_MODE_REQUIRED = "typed_adapter"
ISOLATION_POLICY_REQUIRED = "preserve_runtime"


def load_foundation_registry(
    registry_path: Optional[PathLike] = None,
    *,
    validate: bool = True,
) -> Dict[str, Any]:
    """Load the foundation registry JSON from disk.

    If ``validate`` is true, validation is run before the registry is returned.
    """

    path = Path(registry_path) if registry_path is not None else DEFAULT_REGISTRY_PATH
    with path.open("r", encoding="utf-8") as handle:
        registry = json.load(handle)

    if validate:
        issues = validate_f0_registry(registry)
        if issues:
            raise FoundationRegistryValidationError(issues)

    return registry


def load_f0_registry(
    registry_path: Optional[PathLike] = None,
    *,
    validate: bool = True,
) -> Dict[str, Any]:
    """Backward-compatible alias for :func:`load_foundation_registry`."""
    return load_foundation_registry(registry_path=registry_path, validate=validate)


def load_registry(
    registry_path: Optional[PathLike] = None,
    *,
    validate: bool = True,
) -> Dict[str, Any]:
    """Compatibility alias for :func:`load_f0_registry`."""
    return load_f0_registry(registry_path=registry_path, validate=validate)


def validate_f0_registry(registry: Any) -> Tuple[ValidationIssue, ...]:
    """Validate the registry payload and return deterministic field-level issues."""

    issues: List[ValidationIssue] = []

    if not isinstance(registry, dict):
        return _sorted_issues(
            (
                ValidationIssue(
                    path="$",
                    code="TYPE_MISMATCH",
                    message="Foundation registry must be a JSON object.",
                ),
            )
        )

    _report_unknown_fields(
        issues=issues,
        data=registry,
        allowed=ALLOWED_TOP_LEVEL,
        path="$",
        label="root",
    )

    schema_version = registry.get("schema_version")
    if schema_version is None:
        _issue(
            issues,
            "$.schema_version",
            "MISSING_FIELD",
            "Missing required field 'schema_version'.",
        )
    elif not isinstance(schema_version, str):
        _issue(
            issues,
            "$.schema_version",
            "TYPE_MISMATCH",
            "Field 'schema_version' must be a string.",
        )
    elif schema_version != EXPECTED_SCHEMA_VERSION:
        _issue(
            issues,
            "$.schema_version",
            "INVALID_VALUE",
            f"Expected schema_version '{EXPECTED_SCHEMA_VERSION}', got {schema_version!r}.",
        )

    services = registry.get("services")
    if services is None:
        _issue(
            issues,
            "$.services",
            "MISSING_FIELD",
            "Missing required field 'services'.",
        )
        return _sorted_issues(issues)
    if not isinstance(services, dict):
        _issue(
            issues,
            "$.services",
            "TYPE_MISMATCH",
            "Field 'services' must be an object.",
        )
        return _sorted_issues(issues)

    _validate_services_map(issues, services)

    return _sorted_issues(issues)


def _validate_services_map(
    issues: List[ValidationIssue],
    services: Mapping[str, Any],
) -> None:
    service_keys = set(services.keys())
    expected = set(EXPECTED_SERVICES)

    for missing in sorted(expected - service_keys):
        _issue(
            issues,
            "$.services",
            "MISSING_FIELD",
            f"Missing service entry '{missing}'.",
        )
    for extra in sorted(service_keys - expected):
        _issue(
            issues,
            f"$.services.{extra}",
            "SERVICE_KEY_DRIFT",
            f"Unexpected service key '{extra}'.",
        )

    identity_values: Dict[str, List[str]] = {}
    resolved_port_values: Dict[int, List[str]] = {}

    for service_key in sorted(services):
        service_path = f"$.services.{service_key}"
        service_data = services[service_key]
        if not isinstance(service_data, dict):
            _issue(
                issues,
                service_path,
                "TYPE_MISMATCH",
                "Service entry must be an object.",
            )
            continue

        _report_unknown_fields(
            issues=issues,
            data=service_data,
            allowed=ALLOWED_SERVICE_FIELDS,
            path=service_path,
            label=f"service '{service_key}'",
        )

        for field_name in REQUIRED_SERVICE_FIELDS:
            if field_name not in service_data:
                _issue(
                    issues,
                    f"{service_path}.{field_name}",
                    "MISSING_FIELD",
                    f"Missing required field '{field_name}'.",
                )

        identity_value, identity_resolution = _validate_traced_string(
            issues=issues,
            payload=service_data.get("identity"),
            path=f"{service_path}.identity",
            allow_unresolved=False,
            expected_const=None,
            kind="service identity",
        )
        _validate_traced_string(
            issues=issues,
            payload=service_data.get("display_name"),
            path=f"{service_path}.display_name",
            allow_unresolved=False,
            kind="display name",
        )
        _validate_traced_string(
            issues=issues,
            payload=service_data.get("runtime_type"),
            path=f"{service_path}.runtime_type",
            allow_unresolved=False,
            kind="runtime type",
        )

        preferred_port_value, preferred_port_resolution = _validate_traced_integer(
            issues=issues,
            payload=service_data.get("preferred_port"),
            path=f"{service_path}.preferred_port",
            allow_unresolved=True,
        )
        _validate_plan_reference(
            issues=issues,
            payload=service_data.get("authoritative_plan_source"),
            path=f"{service_path}.authoritative_plan_source",
            kind="authoritative plan source",
        )
        integration_mode_value, _ = _validate_traced_string(
            issues=issues,
            payload=service_data.get("integration_mode"),
            path=f"{service_path}.integration_mode",
            allow_unresolved=False,
            kind="integration mode",
        )
        if (
            integration_mode_value is not None
            and integration_mode_value != INTEGRATION_MODE_REQUIRED
        ):
            _issue(
                issues,
                f"{service_path}.integration_mode.value",
                "INVALID_INTEGRATION_MODE",
                f"Expected integration mode '{INTEGRATION_MODE_REQUIRED}'.",
            )

        isolation_policy_value, _ = _validate_traced_string(
            issues=issues,
            payload=service_data.get("isolation_policy"),
            path=f"{service_path}.isolation_policy",
            allow_unresolved=False,
            kind="isolation policy",
        )
        if (
            isolation_policy_value is not None
            and isolation_policy_value != ISOLATION_POLICY_REQUIRED
        ):
            _issue(
                issues,
                f"{service_path}.isolation_policy.value",
                "INVALID_ISOLATION_POLICY",
                f"Expected isolation policy '{ISOLATION_POLICY_REQUIRED}'.",
            )
        _validate_traced_string(
            issues=issues,
            payload=service_data.get("resolution_status"),
            path=f"{service_path}.resolution_status",
            allow_unresolved=False,
            kind="resolution status",
        )

        if identity_resolution is not None and identity_resolution != "resolved":
            _issue(
                issues,
                f"{service_path}.identity.resolution.status",
                "UNRESOLVED_VALUE_NOT_ALLOWED",
                "Identity must resolve to a concrete value.",
            )
        if identity_value is not None:
            if identity_value != service_key:
                _issue(
                    issues,
                    f"{service_path}.identity.value",
                    "SERVICE_KEY_DRIFT",
                    f"Service key '{service_key}' does not match identity '{identity_value}'.",
                )
            identity_values.setdefault(identity_value, []).append(service_key)

        if (
            preferred_port_value is not None
            and preferred_port_resolution == "resolved"
        ):
            resolved_port_values.setdefault(preferred_port_value, []).append(service_key)

    _report_duplicate_identities(issues, identity_values)
    _report_duplicate_ports(issues, resolved_port_values)


def _validate_plan_reference(
    issues: List[ValidationIssue],
    payload: Any,
    path: str,
    *,
    kind: str,
) -> None:
    if not isinstance(payload, dict):
        if payload is None:
            _issue(
                issues,
                path,
                "MISSING_FIELD",
                f"Missing required field '{path.split('.')[-1]}'.",
            )
        else:
            _issue(
                issues,
                path,
                "TYPE_MISMATCH",
                f"{kind} must be an object.",
            )
        return

    _report_unknown_fields(
        issues=issues,
        data=payload,
        allowed=frozenset({"plan_path", "section", "comment"}),
        path=path,
        label=kind,
    )
    _require_non_empty_str(
        issues=issues,
        data=payload,
        field="plan_path",
        path=path,
        label=f"{kind} plan_path",
    )
    _require_non_empty_str(
        issues=issues,
        data=payload,
        field="section",
        path=path,
        label=f"{kind} section",
    )
    if "comment" in payload and not isinstance(payload.get("comment"), str):
        _issue(
            issues,
            f"{path}.comment",
            "TYPE_MISMATCH",
            f"{kind} comment must be a string.",
        )


def _validate_traced_string(
    issues: List[ValidationIssue],
    payload: Any,
    path: str,
    *,
    allow_unresolved: bool,
    kind: str,
    expected_const: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    return _validate_traced_scalar(
        issues=issues,
        payload=payload,
        path=path,
        kind=kind,
        expected_type=str,
        allow_unresolved=allow_unresolved,
        expected_const=expected_const,
    )


def _validate_traced_integer(
    issues: List[ValidationIssue],
    payload: Any,
    path: str,
    *,
    allow_unresolved: bool,
) -> Tuple[Optional[int], Optional[str]]:
    return _validate_traced_scalar(
        issues=issues,
        payload=payload,
        path=path,
        kind="integer",
        expected_type=int,
        allow_unresolved=allow_unresolved,
    )


def _validate_traced_scalar(
    issues: List[ValidationIssue],
    payload: Any,
    path: str,
    *,
    kind: str,
    expected_type: type,
    allow_unresolved: bool,
    expected_const: Optional[Any] = None,
) -> Tuple[Optional[Any], Optional[str]]:
    if payload is None:
        _issue(
            issues,
            path,
            "MISSING_FIELD",
            f"Missing required field '{path.split('.')[-1]}'.",
        )
        return None, None
    if not isinstance(payload, dict):
        _issue(
            issues,
            path,
            "TYPE_MISMATCH",
            f"{kind.capitalize()} field must be an object.",
        )
        return None, None

    for field in ("value", "source", "resolution"):
        if field not in payload:
            _issue(
                issues,
                f"{path}.{field}",
                "MISSING_FIELD",
                f"Missing required field '{path.split('.')[-1]}.{field}'.",
            )

    _report_unknown_fields(
        issues=issues,
        data=payload,
        allowed=frozenset({"value", "source", "resolution", "resolution", "source"}),
        path=path,
        label=f"{kind} traced field",
    )

    value = payload.get("value")
    if value is not None and (
        not isinstance(value, expected_type) or (expected_type is int and isinstance(value, bool))
    ):
        _issue(
            issues,
            f"{path}.value",
            "TYPE_MISMATCH",
            f"{kind.capitalize()} value must be of type {expected_type.__name__}.",
        )
        return None, None

    if expected_type is str and isinstance(value, str) and value == "":
        _issue(
            issues,
            f"{path}.value",
            "INVALID_VALUE",
            f"{kind.capitalize()} value must be non-empty.",
        )
    if expected_type is int and isinstance(value, int) and not (1 <= value <= 65535):
        _issue(
            issues,
            f"{path}.value",
            "INVALID_VALUE",
            f"{kind.capitalize()} value must be an integer between 1 and 65535.",
        )
    if expected_const is not None and value != expected_const:
        _issue(
            issues,
            f"{path}.value",
            "INVALID_VALUE",
            f"{kind.capitalize()} value must be '{expected_const}'.",
        )

    resolution = payload.get("resolution")
    resolution_status = _validate_resolution(
        issues=issues,
        payload=resolution,
        path=path,
        allow_unresolved=allow_unresolved,
    )
    _validate_plan_reference(
        issues=issues,
        payload=payload.get("source"),
        path=f"{path}.source",
        kind=f"{kind} source",
    )

    return value, resolution_status

def _validate_resolution(
    issues: List[ValidationIssue],
    payload: Any,
    path: str,
    *,
    allow_unresolved: bool,
) -> Optional[str]:
    if payload is None:
        _issue(
            issues,
            f"{path}.resolution",
            "MISSING_FIELD",
            "Missing required resolution field.",
        )
        return None
    if not isinstance(payload, dict):
        _issue(
            issues,
            f"{path}.resolution",
            "TYPE_MISMATCH",
            "Resolution must be an object.",
        )
        return None

    _report_unknown_fields(
        issues=issues,
        data=payload,
        allowed=frozenset({"status", "source", "reason"}),
        path=f"{path}.resolution",
        label="resolution",
    )
    status = payload.get("status")
    if status is None:
        _issue(
            issues,
            f"{path}.resolution.status",
            "MISSING_FIELD",
            "Missing required field 'resolution.status'.",
        )
        return None
    if status not in RESOLUTION_STATUSES:
        _issue(
            issues,
            f"{path}.resolution.status",
            "INVALID_VALUE",
            "Resolution status must be 'resolved' or 'unresolved'.",
        )
        return None

    _validate_plan_reference(
        issues=issues,
        payload=payload.get("source"),
        path=f"{path}.resolution.source",
        kind="resolution source",
    )

    if status == "resolved":
        if "reason" in payload:
            _issue(
                issues,
                f"{path}.resolution.reason",
                "EXTRA_FIELD",
                "Resolved values must not include a reason.",
            )
    else:
        if not allow_unresolved:
            _issue(
                issues,
                f"{path}.resolution.status",
                "UNRESOLVED_VALUE_NOT_ALLOWED",
                "Unresolved values are not allowed for this field.",
            )
        reason = payload.get("reason")
        if reason is None:
            _issue(
                issues,
                f"{path}.resolution.reason",
                "MISSING_FIELD",
                "Unresolved values must include a reason.",
            )
        elif not isinstance(reason, str) or reason == "":
            _issue(
                issues,
                f"{path}.resolution.reason",
                "INVALID_VALUE",
                "Unresolved reason must be a non-empty string.",
            )

    return status


def _require_non_empty_str(
    issues: List[ValidationIssue],
    data: Mapping[str, Any],
    field: str,
    path: str,
    label: str,
) -> None:
    value = data.get(field)
    if value is None:
        _issue(
            issues,
            f"{path}.{field}",
            "MISSING_FIELD",
            f"Missing required field '{label}'.",
        )
        return
    if not isinstance(value, str):
        _issue(
            issues,
            f"{path}.{field}",
            "TYPE_MISMATCH",
            f"{label} must be a string.",
        )
        return
    if value == "":
        _issue(
            issues,
            f"{path}.{field}",
            "INVALID_VALUE",
            f"{label} must be non-empty.",
        )


def _report_unknown_fields(
    issues: List[ValidationIssue],
    data: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    path: str,
    label: str,
) -> None:
    for key in sorted(data):
        if key not in allowed:
            _issue(
                issues,
                path,
                "EXTRA_FIELD",
                f"{label.capitalize()} has unexpected field '{key}'.",
            )


def _report_duplicate_identities(
    issues: List[ValidationIssue],
    identities: Mapping[str, List[str]],
) -> None:
    for identity, services in identities.items():
        if len(services) <= 1:
            continue
        sorted_services = sorted(services)
        first = sorted_services[0]
        for service_key in sorted_services[1:]:
            _issue(
                issues,
                f"$.services.{service_key}.identity.value",
                "DUPLICATE_IDENTITY",
                f"Identity '{identity}' also used by service '{first}'.",
            )


def _report_duplicate_ports(
    issues: List[ValidationIssue],
    ports: Mapping[int, List[str]],
) -> None:
    for port, services in ports.items():
        if len(services) <= 1:
            continue
        sorted_services = sorted(services)
        first = sorted_services[0]
        for service_key in sorted_services[1:]:
            _issue(
                issues,
                f"$.services.{service_key}.preferred_port.value",
                "DUPLICATE_PORT",
                f"Resolved preferred port {port} also used by service '{first}'.",
            )


def _issue(issues: List[ValidationIssue], path: str, code: str, message: str) -> None:
    issues.append(ValidationIssue(path=path, code=code, message=message))


def _sorted_issues(issues: Sequence[ValidationIssue]) -> Tuple[ValidationIssue, ...]:
    return tuple(sorted(issues, key=lambda issue: (issue.path, issue.code, issue.message)))


def validate_registry(registry: Any) -> Tuple[ValidationIssue, ...]:
    """Compatibility alias for :func:`validate_f0_registry`."""
    return validate_f0_registry(registry)


__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "FoundationRegistryValidationError",
    "ValidationIssue",
    "load_foundation_registry",
    "load_f0_registry",
    "load_registry",
    "validate_f0_registry",
    "validate_registry",
]
