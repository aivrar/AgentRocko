"""Backend-only product doctor, update projection, and diagnostic bundles."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import stat
import sys
import tempfile
import time
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as distribution_version
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .global_resource_broker import GlobalResourceBroker
from .global_resource_configuration import GlobalResourceConfiguration
from .operation_debug_log import OperationDebugLog
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
)
from .product_registry import load_product_manifest


PRODUCT_DOCTOR_SCHEMA_VERSION = 1
DIAGNOSTIC_BUNDLE_SCHEMA_VERSION = 1
MAX_DOCTOR_CHECKS = 128
MAX_DOCTOR_DETAILS_BYTES = 256 * 1024
MAX_DIAGNOSTIC_ATTACHMENTS = 32
MAX_DIAGNOSTIC_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_DIAGNOSTIC_BUNDLE_BYTES = 32 * 1024 * 1024
DOCTOR_STATUSES = ("pass", "warn", "fail", "not_applicable")
DOCTOR_MODES = ("source", "installed")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_REQUIREMENT = re.compile(r"\A([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)\Z")
_SECRET_KEY = re.compile(
    r"(?i)(?:^|[_-])(api[_-]?key|authorization|cookie|credential|password|secret|token)(?:$|[_-])"
)
_INLINE_SECRET = re.compile(
    r"(?i)\b(api[-_]?key|token|password|secret|authorization)\s*([:=])\s*([^\s,;]+)"
)
_AUTH_SECRET = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")


class ProductOperationsError(RuntimeError):
    """Base product doctor or diagnostic-bundle failure."""


def _canonical_json(value: Any, *, maximum: int = MAX_DIAGNOSTIC_ATTACHMENT_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("product operation value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise ProductOperationsError("product operation value exceeds its byte bound")
    return encoded


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _bounded_text(value: Any, field: str, maximum: int = 4096) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError(f"{field} must be bounded nonempty text")
    return value


def _safe_error(error: BaseException) -> str:
    message = str(error) or type(error).__name__
    message = _AUTH_SECRET.sub(lambda match: f"{match.group(1)} [REDACTED]", message)
    message = _INLINE_SECRET.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", message
    )
    return message[:4096]


@dataclass(frozen=True)
class DoctorRuntimeSnapshot:
    python_version: str
    executable: str
    prefix: str
    base_prefix: str
    platform_system: str
    no_user_site: bool
    installed_distributions: Mapping[str, str]

    def __post_init__(self) -> None:
        for field in (
            "python_version",
            "executable",
            "prefix",
            "base_prefix",
            "platform_system",
        ):
            _bounded_text(getattr(self, field), field)
        if not isinstance(self.no_user_site, bool):
            raise TypeError("no_user_site must be a boolean")
        if not isinstance(self.installed_distributions, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in self.installed_distributions.items()
        ):
            raise TypeError("installed_distributions must map names to versions")
        object.__setattr__(
            self,
            "installed_distributions",
            dict(sorted(self.installed_distributions.items(), key=lambda item: item[0].lower())),
        )

    @classmethod
    def observe(cls, required_distributions: Sequence[str]) -> "DoctorRuntimeSnapshot":
        installed: dict[str, str] = {}
        for name in required_distributions:
            try:
                installed[name] = distribution_version(name)
            except PackageNotFoundError:
                continue
        return cls(
            python_version=platform.python_version(),
            executable=os.path.abspath(sys.executable),
            prefix=os.path.abspath(sys.prefix),
            base_prefix=os.path.abspath(sys.base_prefix),
            platform_system=platform.system(),
            no_user_site=bool(sys.flags.no_user_site),
            installed_distributions=installed,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "python_version": self.python_version,
            "executable": self.executable,
            "prefix": self.prefix,
            "base_prefix": self.base_prefix,
            "platform_system": self.platform_system,
            "no_user_site": self.no_user_site,
            "installed_distributions": dict(self.installed_distributions),
        }


@dataclass(frozen=True)
class DoctorCheck:
    check_id: str
    category: str
    status: str
    summary: str
    details: Mapping[str, Any]

    def __post_init__(self) -> None:
        _identifier(self.check_id, "check_id")
        _identifier(self.category, "category")
        if self.status not in DOCTOR_STATUSES:
            raise ValueError("doctor status is unsupported")
        _bounded_text(self.summary, "summary")
        if not isinstance(self.details, Mapping) or any(
            not isinstance(key, str) for key in self.details
        ):
            raise TypeError("doctor details must be an object")
        normalized = dict(self.details)
        _canonical_json(normalized, maximum=MAX_DOCTOR_DETAILS_BYTES)
        object.__setattr__(self, "details", normalized)

    def as_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "category": self.category,
            "status": self.status,
            "summary": self.summary,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class DoctorReport:
    schema_version: int
    report_id: str
    mode: str
    observed_at_ns: int
    status: str
    checks: tuple[DoctorCheck, ...]

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_DOCTOR_SCHEMA_VERSION:
            raise ValueError("doctor schema version is unsupported")
        _identifier(self.report_id, "report_id")
        if self.mode not in DOCTOR_MODES:
            raise ValueError("doctor mode is unsupported")
        if (
            isinstance(self.observed_at_ns, bool)
            or not isinstance(self.observed_at_ns, int)
            or self.observed_at_ns < 1
        ):
            raise ValueError("observed_at_ns must be positive")
        if self.status not in {"pass", "warn", "fail"}:
            raise ValueError("doctor report status is unsupported")
        if (
            not isinstance(self.checks, tuple)
            or not 1 <= len(self.checks) <= MAX_DOCTOR_CHECKS
            or any(not isinstance(item, DoctorCheck) for item in self.checks)
        ):
            raise TypeError("doctor checks are invalid")
        ids = [item.check_id for item in self.checks]
        if ids != sorted(ids) or len(ids) != len(set(ids)):
            raise ValueError("doctor checks must be uniquely sorted")
        expected = (
            "fail"
            if any(item.status == "fail" for item in self.checks)
            else "warn"
            if any(item.status == "warn" for item in self.checks)
            else "pass"
        )
        if self.status != expected:
            raise ValueError("doctor aggregate status differs from checks")

    def _body(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "report_id": self.report_id,
            "mode": self.mode,
            "observed_at_ns": self.observed_at_ns,
            "status": self.status,
            "checks": [item.as_dict() for item in self.checks],
        }

    @property
    def report_sha256(self) -> str:
        return _sha256(_canonical_json(self._body()))

    def as_dict(self) -> dict[str, Any]:
        return {**self._body(), "report_sha256": self.report_sha256}


@dataclass(frozen=True)
class DiagnosticBundleReceipt:
    schema_version: int
    bundle_id: str
    path: str
    bundle_sha256: str
    bundle_bytes: int
    entry_count: int
    doctor_report_sha256: str

    def __post_init__(self) -> None:
        if self.schema_version != DIAGNOSTIC_BUNDLE_SCHEMA_VERSION:
            raise ValueError("diagnostic bundle schema version is unsupported")
        _identifier(self.bundle_id, "bundle_id")
        if not Path(self.path).is_absolute():
            raise ValueError("diagnostic bundle path must be absolute")
        if not re.fullmatch(r"[0-9a-f]{64}", self.bundle_sha256):
            raise ValueError("bundle_sha256 must be lowercase SHA-256")
        if not re.fullmatch(r"[0-9a-f]{64}", self.doctor_report_sha256):
            raise ValueError("doctor_report_sha256 must be lowercase SHA-256")
        for field in ("bundle_bytes", "entry_count"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field} must be positive")

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}


def _required_distributions(core_lock_path: Path) -> dict[str, str]:
    raw = read_bounded_bytes(core_lock_path, max_bytes=1024 * 1024).decode("utf-8")
    required: dict[str, str] = {}
    for line_number, line in enumerate(raw.splitlines(), start=1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        match = _REQUIREMENT.fullmatch(value)
        if match is None:
            raise ProductOperationsError(
                f"core lock line {line_number} is not an exact requirement"
            )
        name, version = match.groups()
        key = name.lower().replace("_", "-")
        if key in required and required[key] != version:
            raise ProductOperationsError("core lock contains a conflicting distribution")
        required[key] = version
    if not required:
        raise ProductOperationsError("core lock is empty")
    return dict(sorted(required.items()))


class ProductDoctor:
    """Read-only health projection over installed AR product authorities."""

    def __init__(
        self,
        project_root: str | Path,
        *,
        mode: str,
        state_root: str | Path,
        log_root: str | Path,
        runtime: DoctorRuntimeSnapshot | None = None,
        optional_state: OptionalComponentStateAuthority | None = None,
        resource_broker: GlobalResourceBroker | None = None,
        operation_log: OperationDebugLog | None = None,
        release_marker_path: str | Path = "/etc/agent-rocko-release",
        resource_configuration_path: str | Path | None = None,
    ) -> None:
        self.project_root = Path(os.path.abspath(os.fspath(project_root)))
        if mode not in DOCTOR_MODES:
            raise ValueError("mode must be source or installed")
        self.mode = mode
        self.state_root = Path(os.path.abspath(os.fspath(state_root)))
        self.log_root = Path(os.path.abspath(os.fspath(log_root)))
        self.product_manifest_path = self.project_root / "config/product/agent-rocko.json"
        self.distro_manifest_path = self.project_root / "packaging/linux/distro-build.json"
        self.core_lock_path = (
            self.project_root
            / "packaging/linux/requirements/qualified-core-cp314.lock"
        )
        required_names: tuple[str, ...] = ()
        if self.core_lock_path.is_file():
            required_names = tuple(_required_distributions(self.core_lock_path))
        self.runtime = runtime or DoctorRuntimeSnapshot.observe(required_names)
        if optional_state is not None and not isinstance(
            optional_state, OptionalComponentStateAuthority
        ):
            raise TypeError("optional_state must be an OptionalComponentStateAuthority or null")
        if resource_broker is not None and not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.optional_state = optional_state
        self.resource_broker = resource_broker
        self.operation_log = operation_log
        self.release_marker_path = Path(os.path.abspath(os.fspath(release_marker_path)))
        self.resource_configuration_path = Path(
            os.path.abspath(
                os.fspath(
                    resource_configuration_path
                    if resource_configuration_path is not None
                    else self.state_root / "resources" / "config.json"
                )
            )
        )

    @staticmethod
    def _check(
        check_id: str,
        category: str,
        action: Any,
    ) -> DoctorCheck:
        try:
            status, summary, details = action()
            return DoctorCheck(check_id, category, status, summary, details)
        except Exception as error:
            return DoctorCheck(
                check_id,
                category,
                "fail",
                "Check failed closed.",
                {"error_type": type(error).__name__, "error": _safe_error(error)},
            )

    def _manifests(self) -> tuple[dict[str, Any], dict[str, Any]]:
        product = load_product_manifest(self.product_manifest_path)
        distro = loads_bounded_json(
            read_bounded_bytes(self.distro_manifest_path, max_bytes=1024 * 1024),
            max_bytes=1024 * 1024,
        )
        if not isinstance(distro, Mapping):
            raise ProductOperationsError("distro manifest must be an object")
        return product, dict(distro)

    def _manifest_check(self):
        product, distro = self._manifests()
        runtime = distro.get("runtime", {})
        if (
            distro.get("distro_id") != "agent-rocko"
            or product["product"]["service_id"] != "agent_rocko"
            or product["product"]["ingress"]["port"] != 10190
            or runtime.get("python_target")
            != product["product"]["distribution"]["python"]["canonical_version"]
            or runtime.get("venv_default") is not False
            or runtime.get("qualified_foundation_lock")
            != "packaging/linux/requirements/qualified-core-cp314.lock"
        ):
            raise ProductOperationsError("product and distro manifests disagree")
        return (
            "pass",
            "Product identity, one ingress, direct Python, and lean core lock agree.",
            {
                "service_id": "agent_rocko",
                "port": 10190,
                "python_target": runtime["python_target"],
                "core_lock": runtime["qualified_foundation_lock"],
            },
        )

    def _python_check(self):
        _, distro = self._manifests()
        target = distro["runtime"]["python_target"]
        direct = self.runtime.prefix == self.runtime.base_prefix
        matches = self.runtime.python_version == target
        installed_linux = self.runtime.platform_system == "Linux"
        failures = []
        warnings = []
        if not direct:
            failures.append("runtime is inside a virtual environment")
        if not matches:
            (failures if self.mode == "installed" else warnings).append(
                f"observed Python {self.runtime.python_version}, target is {target}"
            )
        if self.mode == "installed" and not installed_linux:
            failures.append("installed distro runtime is not Linux")
        if self.mode == "installed" and not self.runtime.no_user_site:
            warnings.append("PYTHONNOUSERSITE is not active")
        status = "fail" if failures else "warn" if warnings else "pass"
        return (
            status,
            "Direct interpreter boundary verified." if status == "pass" else "Interpreter boundary needs attention.",
            {
                "target_version": target,
                "observed_version": self.runtime.python_version,
                "direct_prefix": direct,
                "platform": self.runtime.platform_system,
                "no_user_site": self.runtime.no_user_site,
                "failures": failures,
                "warnings": warnings,
            },
        )

    def _dependencies_check(self):
        required = _required_distributions(self.core_lock_path)
        observed = {
            key.lower().replace("_", "-"): value
            for key, value in self.runtime.installed_distributions.items()
        }
        missing = sorted(name for name in required if name not in observed)
        mismatched = {
            name: {"required": version, "observed": observed.get(name)}
            for name, version in required.items()
            if name in observed and observed[name] != version
        }
        status = "fail" if self.mode == "installed" and (missing or mismatched) else "warn" if missing or mismatched else "pass"
        return (
            status,
            "Lean core dependency lock matches the interpreter." if status == "pass" else "Lean core dependency lock differs from the interpreter.",
            {
                "required_count": len(required),
                "missing": missing,
                "mismatched": mismatched,
                "lock_sha256": _sha256(self.core_lock_path.read_bytes()),
            },
        )

    def _directory_check(self, path: Path, label: str):
        if not path.exists():
            return (
                "fail" if self.mode == "installed" else "warn",
                f"{label} does not exist.",
                {"exists": False},
            )
        mode = path.lstat().st_mode
        real = stat.S_ISDIR(mode) and not stat.S_ISLNK(mode)
        writable = os.access(path, os.W_OK)
        return (
            "pass" if real and writable else "fail",
            f"{label} is a real writable directory." if real and writable else f"{label} is unsafe or not writable.",
            {"exists": True, "real_directory": real, "writable": writable},
        )

    def _release_check(self):
        if self.mode != "installed":
            return (
                "not_applicable",
                "Installed release marker is not required in source mode.",
                {},
            )
        raw = read_bounded_bytes(self.release_marker_path, max_bytes=64 * 1024).decode()
        values: dict[str, str] = {}
        for line in raw.splitlines():
            if not line or "=" not in line:
                raise ProductOperationsError("release marker is malformed")
            key, value = line.split("=", 1)
            if key in values:
                raise ProductOperationsError("release marker contains a duplicate key")
            values[key] = value
        expected = {
            "AGENT_ROCKO_DISTRO_ID": "agent-rocko",
            "AGENT_ROCKO_RELEASE": "0.1.0",
            "AGENT_ROCKO_PYTHON_MODE": "direct-ar-owned-cpython-3.14.7",
            "AGENT_ROCKO_DEPENDENCY_LOCK": "qualified-core-cp314-20260828",
            "AGENT_ROCKO_PUBLIC_INGRESS": "127.0.0.1:10190",
        }
        if values != expected:
            raise ProductOperationsError("installed release marker differs from the build")
        return "pass", "Installed release marker matches the lean distro build.", values

    def _containment_check(self):
        if self.mode != "installed":
            return (
                "not_applicable",
                "Linux cgroup-v2 containment is checked in installed mode.",
                {},
            )
        candidates = (
            Path("/sys/fs/cgroup/cgroup.controllers"),
            Path("/sys/fs/cgroup/unified/cgroup.controllers"),
        )
        found = next((path for path in candidates if path.is_file()), None)
        if found is None:
            return "fail", "A cgroup-v2 hierarchy is unavailable.", {"cgroup_v2": False}
        return "pass", "A cgroup-v2 hierarchy is available.", {"cgroup_v2": True}

    def _optional_check(self):
        if self.optional_state is None:
            return (
                "not_applicable",
                "Optional-component state authority was not attached.",
                {},
            )
        state = self.optional_state.load()
        catalog = self.optional_state.catalog
        components = {item["id"]: item for item in catalog["components"]}
        groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}
        failures = sorted(
            [
                item_id
                for collection in ("components", "shared_dependency_groups")
                for item_id, item in state[collection].items()
                if item["status"] == "failed"
            ]
        )
        updates: list[str] = []
        for collection, targets in (
            ("components", components),
            ("shared_dependency_groups", groups),
        ):
            for item_id, item in state[collection].items():
                if item["status"] not in {"installed", "update_available"}:
                    continue
                target = targets[item_id]["target"]
                if (
                    item["status"] == "update_available"
                    or (target["version"] is not None and item["installed_version"] != target["version"])
                    or (target["ref"] is not None and item["installed_ref"] != target["ref"])
                ):
                    updates.append(item_id)
        warnings = []
        if state["catalog_changed"]:
            warnings.append("component catalog changed after the last state commit")
        if updates:
            warnings.append("installed optional targets have updates")
        status = "fail" if failures else "warn" if warnings else "pass"
        return (
            status,
            "Optional-component state is coherent." if status == "pass" else "Optional-component state needs attention.",
            {
                "revision": state["revision"],
                "installed_component_count": sum(
                    item["status"] in {"installed", "update_available"}
                    for item in state["components"].values()
                ),
                "failed": failures,
                "updates": sorted(updates),
                "warnings": warnings,
                "catalog_fingerprint": self.optional_state.catalog_fingerprint,
            },
        )

    def _broker_check(self):
        if self.resource_broker is None:
            return (
                "not_applicable",
                "Global resource broker was not attached.",
                {},
            )
        evidence = self.resource_broker.integrity_check()
        status = "warn" if evidence["cleanup_required_count"] else "pass"
        return (
            status,
            "Global resource broker integrity passed.",
            evidence,
        )

    def _resource_configuration_check(self):
        path = self.resource_configuration_path
        if not path.exists():
            return (
                "fail" if self.mode == "installed" else "not_applicable",
                "Global resource configuration is not initialized.",
                {"exists": False},
            )
        configuration = GlobalResourceConfiguration.from_file(path)
        required_profiles = {
            "component_download",
            "component_probe",
            "component_release",
        }
        missing = sorted(required_profiles - set(configuration.activity_resources))
        status = "fail" if missing else "pass"
        return (
            status,
            (
                "Global resource configuration and component activity profiles are valid."
                if not missing
                else "Global resource configuration lacks component activity profiles."
            ),
            {
                "exists": True,
                "broker_id": configuration.broker_id,
                "owner_instance_id": configuration.owner_instance_id,
                "lease_duration_seconds": configuration.lease_duration_seconds,
                "activity_profiles": sorted(configuration.activity_resources),
                "missing_activity_profiles": missing,
            },
        )

    def _log_check(self):
        if self.operation_log is None:
            return (
                "not_applicable",
                "Operation log was not attached.",
                {},
            )
        tail = self.operation_log.tail(limit=1)
        return (
            "pass",
            "Structured operation log is readable.",
            {"readable": True, "record_observed": bool(tail)},
        )

    def run(self, *, observed_at_ns: int | None = None) -> DoctorReport:
        observed = time.time_ns() if observed_at_ns is None else observed_at_ns
        if isinstance(observed, bool) or not isinstance(observed, int) or observed < 1:
            raise ValueError("observed_at_ns must be positive")
        checks = (
            self._check("containment.cgroup-v2", "containment", self._containment_check),
            self._check("dependencies.lean-core", "dependencies", self._dependencies_check),
            self._check("directories.logs", "filesystem", lambda: self._directory_check(self.log_root, "Log root")),
            self._check("directories.state", "filesystem", lambda: self._directory_check(self.state_root, "State root")),
            self._check("logs.operation", "observability", self._log_check),
            self._check("manifest.coherence", "product", self._manifest_check),
            self._check("optional-components.state", "components", self._optional_check),
            self._check("python.direct-runtime", "runtime", self._python_check),
            self._check("release.marker", "release", self._release_check),
            self._check("resources.global-broker", "resources", self._broker_check),
            self._check(
                "resources.global-configuration",
                "resources",
                self._resource_configuration_check,
            ),
        )
        ordered = tuple(sorted(checks, key=lambda item: item.check_id))
        status = (
            "fail"
            if any(item.status == "fail" for item in ordered)
            else "warn"
            if any(item.status == "warn" for item in ordered)
            else "pass"
        )
        body = {
            "mode": self.mode,
            "observed_at_ns": observed,
            "status": status,
            "checks": [item.as_dict() for item in ordered],
        }
        report_id = "doctor-" + _sha256(_canonical_json(body))[:40]
        report = DoctorReport(
            PRODUCT_DOCTOR_SCHEMA_VERSION,
            report_id,
            self.mode,
            observed,
            status,
            ordered,
        )
        if self.operation_log is not None:
            self.operation_log.emit(
                level="ERROR" if status == "fail" else "WARNING" if status == "warn" else "INFO",
                event_type="product.doctor.completed",
                component="product.operations",
                message="Agent Rocko product doctor completed",
                correlation={"report_id": report.report_id},
                details={
                    "mode": report.mode,
                    "status": report.status,
                    "report_sha256": report.report_sha256,
                    "check_statuses": {
                        item.check_id: item.status for item in report.checks
                    },
                },
                outcome=status,
                durable=True,
            )
        return report


class ProductUpdateProjection:
    """No-side-effect setup/update view over the existing component planner."""

    def __init__(
        self,
        state: OptionalComponentStateAuthority,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(state, OptionalComponentStateAuthority):
            raise TypeError("state must be an OptionalComponentStateAuthority")
        self.state = state
        self.planner = OptionalComponentPlanner(
            state.catalog, operation_log=operation_log
        )

    def plan(
        self,
        selected_components: Sequence[str],
        *,
        expensive_work_confirmed: bool,
    ) -> dict[str, Any]:
        return self._plan_for_state(
            selected_components,
            self.state.observe(),
            expensive_work_confirmed=expensive_work_confirmed,
        )

    def _plan_for_state(
        self,
        selected_components: Sequence[str],
        state: Mapping[str, Any],
        *,
        expensive_work_confirmed: bool,
    ) -> dict[str, Any]:
        plan = self.planner.plan(
            selected_components,
            state=state,
            expensive_work_confirmed=expensive_work_confirmed,
        )
        return {
            **plan,
            "state_change_token": state["change_token"],
            "authority": "optional-component-planner",
            "promotion_authority": "H4-qualified-component-transaction",
        }

    def installed_update_status(self) -> dict[str, Any]:
        state = self.state.observe()
        selected = sorted(
            component_id
            for component_id, item in state["components"].items()
            if item["status"] in {"installed", "update_available", "failed"}
        )
        return self._plan_for_state(selected, state, expensive_work_confirmed=False)


def _sanitize_diagnostic(value: Any, *, depth: int = 0) -> Any:
    from .operation_debug_log import is_sensitive_log_key

    if depth > 16:
        return "[TRUNCATED:DEPTH]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        result = _AUTH_SECRET.sub(
            lambda match: f"{match.group(1)} [REDACTED]", value
        )
        return _INLINE_SECRET.sub(
            lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", result
        )[:32768]
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, key in enumerate(sorted(value)):
            if index >= 10_000:
                result["__truncated__"] = True
                break
            if not isinstance(key, str):
                raise TypeError("diagnostic keys must be strings")
            result[key] = (
                "[REDACTED]"
                if is_sensitive_log_key(key)
                else _sanitize_diagnostic(value[key], depth=depth + 1)
            )
        return result
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [
            _sanitize_diagnostic(item, depth=depth + 1)
            for item in list(value)[:10_000]
        ]
    raise TypeError("diagnostic attachment contains a non-JSON value")


class DiagnosticBundleBuilder:
    """Create one bounded, redacted, content-manifested ZIP without overwrite."""

    def __init__(self, *, operation_log: OperationDebugLog | None = None) -> None:
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log

    @staticmethod
    def _zip_info(name: str) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        return info

    def build(
        self,
        output_path: str | Path,
        report: DoctorReport,
        *,
        attachments: Mapping[str, Any] | None = None,
    ) -> DiagnosticBundleReceipt:
        if not isinstance(report, DoctorReport):
            raise TypeError("report must be a DoctorReport")
        values = {} if attachments is None else dict(attachments)
        if len(values) > MAX_DIAGNOSTIC_ATTACHMENTS:
            raise ValueError("diagnostic attachment count exceeds its bound")
        exported_report = _sanitize_diagnostic(report.as_dict())
        exported_report.pop("report_sha256", None)
        exported_report["report_sha256"] = _sha256(_canonical_json(exported_report))
        entries: dict[str, bytes] = {
            "doctor-report.json": _canonical_json(exported_report),
        }
        for name, value in values.items():
            if not isinstance(name, str) or re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.json", name
            ) is None:
                raise ValueError("diagnostic attachment name is unsafe")
            if name in entries or name == "manifest.json" or "/" in name or "\\" in name:
                raise ValueError("diagnostic attachment name collides")
            entries[name] = _canonical_json(
                _sanitize_diagnostic(value), maximum=MAX_DIAGNOSTIC_ATTACHMENT_BYTES
            )
        manifest_entries = [
            {"name": name, "bytes": len(payload), "sha256": _sha256(payload)}
            for name, payload in sorted(entries.items())
        ]
        bundle_id = "diagnostic-" + _sha256(
            _canonical_json(
                {
                    "doctor_report_sha256": report.report_sha256,
                    "entries": manifest_entries,
                }
            )
        )[:40]
        manifest = {
            "schema_version": DIAGNOSTIC_BUNDLE_SCHEMA_VERSION,
            "bundle_id": bundle_id,
            "doctor_report_sha256": report.report_sha256,
            "entries": manifest_entries,
            "contains_raw_credentials": False,
            "exported_doctor_report_sha256": exported_report["report_sha256"],
            "doctor_report_redacted": exported_report["report_sha256"] != report.report_sha256,
            "redaction_policy": "structured credential fields and supported inline credential patterns",
        }
        entries["manifest.json"] = _canonical_json(manifest)
        target = Path(os.path.abspath(os.fspath(output_path)))
        if target.exists() or target.is_symlink():
            raise FileExistsError("diagnostic bundle output already exists")
        if not target.parent.is_dir() or target.parent.is_symlink():
            raise ProductOperationsError("diagnostic bundle parent must be a real directory")
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".agent-rocko-diagnostic-", suffix=".zip.tmp", dir=target.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            with zipfile.ZipFile(
                temporary,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            ) as archive:
                for name, payload in sorted(entries.items()):
                    archive.writestr(self._zip_info(name), payload)
            size = temporary.stat().st_size
            if not 1 <= size <= MAX_DIAGNOSTIC_BUNDLE_BYTES:
                raise ProductOperationsError("diagnostic bundle size is outside its bound")
            with temporary.open("r+b") as stream:
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        payload = target.read_bytes()
        receipt = DiagnosticBundleReceipt(
            DIAGNOSTIC_BUNDLE_SCHEMA_VERSION,
            bundle_id,
            str(target),
            _sha256(payload),
            len(payload),
            len(entries),
            report.report_sha256,
        )
        if self.operation_log is not None:
            self.operation_log.emit(
                level="INFO",
                event_type="product.diagnostic_bundle.created",
                component="product.operations",
                message="Bounded redacted diagnostic bundle created",
                correlation={"bundle_id": bundle_id},
                details={
                    "bundle_sha256": receipt.bundle_sha256,
                    "bundle_bytes": receipt.bundle_bytes,
                    "entry_count": receipt.entry_count,
                },
                outcome="created",
                durable=True,
            )
        return receipt


__all__ = [
    "DIAGNOSTIC_BUNDLE_SCHEMA_VERSION",
    "DOCTOR_MODES",
    "DOCTOR_STATUSES",
    "DiagnosticBundleBuilder",
    "DiagnosticBundleReceipt",
    "DoctorCheck",
    "DoctorReport",
    "DoctorRuntimeSnapshot",
    "MAX_DIAGNOSTIC_ATTACHMENT_BYTES",
    "MAX_DIAGNOSTIC_ATTACHMENTS",
    "MAX_DIAGNOSTIC_BUNDLE_BYTES",
    "PRODUCT_DOCTOR_SCHEMA_VERSION",
    "ProductDoctor",
    "ProductOperationsError",
    "ProductUpdateProjection",
]
