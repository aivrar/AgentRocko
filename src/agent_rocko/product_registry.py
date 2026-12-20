"""Bounded loader and fail-closed validator for the installed AR product manifest."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from typing import Any, Mapping, Sequence

from .bounded_json import read_bounded_json
from .contract_spine.identity import AGENT_ROCKO_SERVICE_ID


AGENT_ROCKO_DISPLAY_NAME = "Agent Rocko"
AGENT_ROCKO_DISTRO_ID = "agent-rocko"
AGENT_ROCKO_TARGET_OS = "linux"
DEFAULT_AGENT_ROCKO_HOST = "127.0.0.1"
DEFAULT_AGENT_ROCKO_PORT = 10190
PRODUCT_MANIFEST_SCHEMA_VERSION = "2.0.0"

_SOURCE_MANIFEST_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "product" / "agent-rocko.json"
)
_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_PYTHON_VERSION = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One deterministic product-manifest validation issue."""

    path: str
    code: str
    message: str


class ProductManifestValidationError(ValueError):
    """Raised when an Agent Rocko product manifest fails validation."""

    __slots__ = ("issues",)

    def __init__(self, issues: Sequence[ValidationIssue]):
        super().__init__("Agent Rocko product manifest validation failed")
        self.issues = _sorted_issues(issues)

    def as_dicts(self) -> list[dict[str, str]]:
        return [
            {"path": issue.path, "code": issue.code, "message": issue.message}
            for issue in self.issues
        ]


def _default_product_manifest_path() -> Path:
    """Resolve the manifest in a checkout or installed distribution."""

    relative = Path("agent_rocko_config") / "product" / "agent-rocko.json"
    candidates = (
        _SOURCE_MANIFEST_PATH,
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
    suffix = "agent_rocko_config/product/agent-rocko.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_MANIFEST_PATH


DEFAULT_PRODUCT_MANIFEST_PATH = _default_product_manifest_path()


def load_product_manifest(
    manifest_path: str | Path | None = None,
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Load the active Agent Rocko product manifest from bounded JSON."""

    path = (
        Path(manifest_path)
        if manifest_path is not None
        else DEFAULT_PRODUCT_MANIFEST_PATH
    )
    manifest = read_bounded_json(path)
    if validate:
        issues = validate_product_manifest(manifest)
        if issues:
            raise ProductManifestValidationError(issues)
    return manifest


def validate_product_manifest(value: Any) -> tuple[ValidationIssue, ...]:
    """Return every deterministic issue in an installed-product manifest."""

    issues: list[ValidationIssue] = []
    root = _object(
        issues,
        value,
        "$",
        required={"schema_version", "product"},
        allowed={"schema_version", "product"},
    )
    if root is None:
        return _sorted_issues(issues)

    _constant(
        issues,
        root.get("schema_version"),
        "$.schema_version",
        PRODUCT_MANIFEST_SCHEMA_VERSION,
    )
    product = _object(
        issues,
        root.get("product"),
        "$.product",
        required={
            "service_id",
            "display_name",
            "release_version",
            "distribution",
            "ingress",
        },
        allowed={
            "service_id",
            "display_name",
            "release_version",
            "distribution",
            "ingress",
        },
    )
    if product is None:
        return _sorted_issues(issues)

    _constant(
        issues,
        product.get("service_id"),
        "$.product.service_id",
        AGENT_ROCKO_SERVICE_ID,
    )
    _constant(
        issues,
        product.get("display_name"),
        "$.product.display_name",
        AGENT_ROCKO_DISPLAY_NAME,
    )
    _matched_string(
        issues,
        product.get("release_version"),
        "$.product.release_version",
        _SEMVER,
        "a semantic version such as '0.1.0'",
    )
    _validate_distribution(issues, product.get("distribution"))
    _validate_ingress(issues, product.get("ingress"))
    return _sorted_issues(issues)


def _validate_distribution(issues: list[ValidationIssue], value: Any) -> None:
    path = "$.product.distribution"
    distribution = _object(
        issues,
        value,
        path,
        required={"distro_id", "target_os", "packaging_status", "python"},
        allowed={"distro_id", "target_os", "packaging_status", "python"},
    )
    if distribution is None:
        return
    _constant(
        issues,
        distribution.get("distro_id"),
        f"{path}.distro_id",
        AGENT_ROCKO_DISTRO_ID,
    )
    _constant(
        issues,
        distribution.get("target_os"),
        f"{path}.target_os",
        AGENT_ROCKO_TARGET_OS,
    )
    _choice(
        issues,
        distribution.get("packaging_status"),
        f"{path}.packaging_status",
        ("preassembly", "qualified", "released"),
    )
    _validate_python(issues, distribution.get("python"))


def _validate_python(issues: list[ValidationIssue], value: Any) -> None:
    path = "$.product.distribution.python"
    python = _object(
        issues,
        value,
        path,
        required={
            "ownership",
            "installation_mode",
            "virtual_environment_policy",
            "canonical_version",
            "qualification_status",
        },
        allowed={
            "ownership",
            "installation_mode",
            "virtual_environment_policy",
            "canonical_version",
            "qualification_status",
        },
    )
    if python is None:
        return
    _constant(
        issues,
        python.get("ownership"),
        f"{path}.ownership",
        AGENT_ROCKO_SERVICE_ID,
    )
    _constant(
        issues,
        python.get("installation_mode"),
        f"{path}.installation_mode",
        "direct",
    )
    _constant(
        issues,
        python.get("virtual_environment_policy"),
        f"{path}.virtual_environment_policy",
        "none_by_default",
    )
    qualification = python.get("qualification_status")
    _choice(
        issues,
        qualification,
        f"{path}.qualification_status",
        ("dependency_qualification_required", "qualified"),
    )
    version = python.get("canonical_version")
    if version is not None:
        _matched_string(
            issues,
            version,
            f"{path}.canonical_version",
            _PYTHON_VERSION,
            "a Python major.minor or major.minor.patch version",
        )
    if qualification == "qualified" and version is None:
        _issue(
            issues,
            f"{path}.canonical_version",
            "MISSING_QUALIFIED_VALUE",
            "A qualified distro must declare its canonical Python version.",
        )


def _validate_ingress(issues: list[ValidationIssue], value: Any) -> None:
    path = "$.product.ingress"
    fields = {
        "host",
        "port",
        "public_endpoint_count",
        "implemented_protocols",
        "planned_protocols",
        "exposure",
        "authentication_policy",
    }
    ingress = _object(issues, value, path, required=fields, allowed=fields)
    if ingress is None:
        return
    _constant(
        issues,
        ingress.get("host"),
        f"{path}.host",
        DEFAULT_AGENT_ROCKO_HOST,
    )
    _integer_constant(
        issues,
        ingress.get("port"),
        f"{path}.port",
        DEFAULT_AGENT_ROCKO_PORT,
    )
    _integer_constant(
        issues,
        ingress.get("public_endpoint_count"),
        f"{path}.public_endpoint_count",
        1,
    )
    _constant(
        issues,
        ingress.get("implemented_protocols"),
        f"{path}.implemented_protocols",
        ["http"],
    )
    _constant(
        issues,
        ingress.get("planned_protocols"),
        f"{path}.planned_protocols",
        ["websocket"],
    )
    _constant(
        issues,
        ingress.get("exposure"),
        f"{path}.exposure",
        "loopback_only",
    )
    _constant(
        issues,
        ingress.get("authentication_policy"),
        f"{path}.authentication_policy",
        "required_before_non_loopback",
    )


def _object(
    issues: list[ValidationIssue],
    value: Any,
    path: str,
    *,
    required: set[str],
    allowed: set[str],
) -> Mapping[str, Any] | None:
    if not isinstance(value, dict):
        _issue(issues, path, "TYPE_MISMATCH", "Field must be a JSON object.")
        return None
    for field in sorted(required - set(value)):
        _issue(
            issues,
            f"{path}.{field}",
            "MISSING_FIELD",
            f"Missing required field '{field}'.",
        )
    for field in sorted(set(value) - allowed):
        _issue(
            issues,
            f"{path}.{field}",
            "UNKNOWN_FIELD",
            f"Unexpected field '{field}'.",
        )
    return value


def _constant(
    issues: list[ValidationIssue], value: Any, path: str, expected: Any
) -> None:
    if value != expected or isinstance(value, bool) != isinstance(expected, bool):
        _issue(
            issues,
            path,
            "INVALID_VALUE",
            f"Expected {expected!r}, got {value!r}.",
        )


def _integer_constant(
    issues: list[ValidationIssue], value: Any, path: str, expected: int
) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (
        isinstance(value, float) and (not math.isfinite(value) or not value.is_integer())
    ):
        _issue(issues, path, "TYPE_MISMATCH", "Field must be an integer.")
    elif int(value) != expected:
        _issue(
            issues,
            path,
            "INVALID_VALUE",
            f"Expected {expected!r}, got {value!r}.",
        )


def _choice(
    issues: list[ValidationIssue], value: Any, path: str, choices: tuple[str, ...]
) -> None:
    if not isinstance(value, str):
        _issue(issues, path, "TYPE_MISMATCH", "Field must be a string.")
    elif value not in choices:
        _issue(
            issues,
            path,
            "INVALID_VALUE",
            f"Field must be one of {', '.join(choices)}.",
        )


def _matched_string(
    issues: list[ValidationIssue],
    value: Any,
    path: str,
    pattern: re.Pattern[str],
    expectation: str,
) -> None:
    if not isinstance(value, str):
        _issue(issues, path, "TYPE_MISMATCH", "Field must be a string.")
    elif pattern.fullmatch(value) is None:
        _issue(
            issues,
            path,
            "INVALID_VALUE",
            f"Field must be {expectation}.",
        )


def _issue(
    issues: list[ValidationIssue], path: str, code: str, message: str
) -> None:
    issues.append(ValidationIssue(path=path, code=code, message=message))


def _sorted_issues(issues: Sequence[ValidationIssue]) -> tuple[ValidationIssue, ...]:
    return tuple(sorted(issues, key=lambda issue: (issue.path, issue.code, issue.message)))


__all__ = [
    "AGENT_ROCKO_DISPLAY_NAME",
    "AGENT_ROCKO_DISTRO_ID",
    "AGENT_ROCKO_SERVICE_ID",
    "AGENT_ROCKO_TARGET_OS",
    "DEFAULT_AGENT_ROCKO_HOST",
    "DEFAULT_AGENT_ROCKO_PORT",
    "DEFAULT_PRODUCT_MANIFEST_PATH",
    "PRODUCT_MANIFEST_SCHEMA_VERSION",
    "ProductManifestValidationError",
    "ValidationIssue",
    "load_product_manifest",
    "validate_product_manifest",
]
