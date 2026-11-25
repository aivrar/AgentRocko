"""Optional-component catalog, planning, and durable installed-state authority.

This module is deliberately an authority and planner, not an installer.  It
turns the donor applications' historically eager setup work into explicit,
reviewable Agent Rocko component choices while preserving one direct AR-owned
Python environment and deduplicating compatible dependency groups.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from typing import Any, Iterator, Mapping, Sequence

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .operation_debug_log import OperationDebugLog


OPTIONAL_COMPONENT_CATALOG_SCHEMA_VERSION = "1.0.0"
OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION = "1.0.0"
EMPTY_COMPONENT_STATE_UPDATED_AT = "1970-01-01T00:00:00+00:00"
BUILT_IN_COMPONENT_OPERATION = "catalog-built-in"
MAX_OPTIONAL_COMPONENT_CATALOG_BYTES = 2 * 1024 * 1024
MAX_OPTIONAL_COMPONENT_STATE_BYTES = 2 * 1024 * 1024
MAX_ROOTFS_PROJECTION_JOURNAL_BYTES = 2 * MAX_OPTIONAL_COMPONENT_STATE_BYTES + 16384
MAX_OPTIONAL_COMPONENTS = 512
MAX_SHARED_DEPENDENCY_GROUPS = 128

_SOURCE_CATALOG_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "optional-components.json"
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_STATE_INLINE_SECRET = re.compile(
    r"(?i)\b(api[-_]?key|token|password|secret|authorization)\s*([:=])\s*([^\s,;]+)"
)
_STATE_AUTH_SECRET = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_COMPONENT_STATES = frozenset(
    {
        "absent",
        "installing",
        "installed",
        "disabled",
        "update_available",
        "updating",
        "failed",
        "removing",
    }
)
_GROUP_STATES = _COMPONENT_STATES
_QUALIFICATION_STATES = frozenset(
    {"qualified", "pending_ar_qualification", "unsupported"}
)
_TARGET_FIELDS = frozenset(
    {"version", "ref", "source", "qualification_status", "update_policy"}
)
_ESTIMATE_FIELDS = frozenset(
    {"download_bytes", "install_seconds", "build_seconds"}
)
_COMPATIBILITY_FIELDS = frozenset({"python", "environment", "notes"})
_GROUP_FIELDS = frozenset(
    {"id", "display_name", "kind", "install_scope", "target", "estimate"}
)
_COMPONENT_FIELDS = frozenset(
    {
        "id",
        "display_name",
        "kind",
        "description",
        "default_installed",
        "expensive",
        "install_method",
        "requires_build",
        "target",
        "estimate",
        "compatibility",
        "capabilities",
        "depends_on",
        "shared_dependency_groups",
        "conflicts_with",
    }
)
_STATE_ENTRY_FIELDS = frozenset(
    {
        "status",
        "installed_version",
        "installed_ref",
        "shared_dependency_groups",
        "last_operation_id",
        "failure_summary",
        "updated_at",
    }
)


class OptionalComponentCatalogError(ValueError):
    """The optional-component catalog is malformed or internally unsafe."""


class OptionalComponentPlanError(ValueError):
    """A requested component plan cannot be formed safely."""


class OptionalComponentStateError(ValueError):
    """Durable optional-component state is invalid."""


class OptionalComponentStateConflictError(OptionalComponentStateError):
    """The state changed after a caller's observed revision."""

    def __init__(self, *, current_revision: int) -> None:
        super().__init__("optional-component state changed; reload before writing")
        self.current_revision = current_revision


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _redact_state_summary(value: str | None) -> str | None:
    if value is None:
        return None
    redacted = _STATE_INLINE_SECRET.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", value
    )
    return _STATE_AUTH_SECRET.sub(lambda match: f"{match.group(1)} [REDACTED]", redacted)


def _default_catalog_path() -> Path:
    relative = Path("agent_rocko_config") / "product" / "optional-components.json"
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
    suffix = "agent_rocko_config/product/optional-components.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_CATALOG_PATH


DEFAULT_OPTIONAL_COMPONENT_CATALOG_PATH = _default_catalog_path()


def _strict_object(value: Any, fields: frozenset[str], path: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise OptionalComponentCatalogError(f"{path} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise OptionalComponentCatalogError(f"{path} is missing {missing[0]!r}")
    if unknown:
        raise OptionalComponentCatalogError(f"{path} has unknown field {unknown[0]!r}")
    return value


def _identifier(value: Any, path: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise OptionalComponentCatalogError(f"{path} must be a stable identifier")
    return value


def _text(value: Any, path: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise OptionalComponentCatalogError(f"{path} must be bounded non-empty text")
    return value


def _string_list(value: Any, path: str, *, identifiers: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise OptionalComponentCatalogError(f"{path} must be an array")
    if len(value) > MAX_OPTIONAL_COMPONENTS:
        raise OptionalComponentCatalogError(f"{path} exceeds the item limit")
    result: list[str] = []
    for index, item in enumerate(value):
        parsed = _identifier(item, f"{path}[{index}]") if identifiers else _text(
            item, f"{path}[{index}]"
        )
        if parsed is None:
            raise OptionalComponentCatalogError(f"{path}[{index}] cannot be null")
        if parsed in result:
            raise OptionalComponentCatalogError(f"{path} contains duplicate {parsed!r}")
        result.append(parsed)
    return result


def _validate_target(value: Any, path: str) -> None:
    target = _strict_object(value, _TARGET_FIELDS, path)
    version = _text(target["version"], f"{path}.version", nullable=True)
    ref = _text(target["ref"], f"{path}.ref", nullable=True)
    _text(target["source"], f"{path}.source")
    qualification = target["qualification_status"]
    if qualification not in _QUALIFICATION_STATES:
        raise OptionalComponentCatalogError(
            f"{path}.qualification_status is unsupported"
        )
    if target["update_policy"] not in {"pinned", "explicit_check"}:
        raise OptionalComponentCatalogError(f"{path}.update_policy is unsupported")
    if qualification == "qualified" and version is None and ref is None:
        raise OptionalComponentCatalogError(
            f"{path} needs a version or ref when it is qualified"
        )


def _validate_estimate(value: Any, path: str) -> None:
    estimate = _strict_object(value, _ESTIMATE_FIELDS, path)
    for field in sorted(_ESTIMATE_FIELDS):
        item = estimate[field]
        if item is not None and (
            isinstance(item, bool) or not isinstance(item, int) or item < 0
        ):
            raise OptionalComponentCatalogError(
                f"{path}.{field} must be a non-negative integer or null"
            )


def _validate_compatibility(value: Any, path: str) -> None:
    compatibility = _strict_object(value, _COMPATIBILITY_FIELDS, path)
    isolated = compatibility["environment"] == "isolated_python"
    if isolated and re.fullmatch(r"3\.(?:12|13|14)\.\d{1,2}", str(compatibility["python"])) is None:
        raise OptionalComponentCatalogError(f"{path}.python must be an exact supported CPython")
    if not isolated and compatibility["python"] != "3.14.7":
        raise OptionalComponentCatalogError(f"{path}.python must be '3.14.7'")
    if compatibility["environment"] not in {
        "shared_python",
        "isolated_python",
        "shared_node_runtime",
        "native_executable",
        "managed_content",
    }:
        raise OptionalComponentCatalogError(f"{path}.environment is unsupported")
    _text(compatibility["notes"], f"{path}.notes")


def validate_optional_component_catalog(value: Any) -> dict[str, Any]:
    """Validate and return a detached optional-component catalog."""

    root_fields = frozenset(
        {
            "schema_version",
            "product_id",
            "python",
            "shared_dependency_groups",
            "components",
        }
    )
    root = _strict_object(value, root_fields, "catalog")
    if root["schema_version"] != OPTIONAL_COMPONENT_CATALOG_SCHEMA_VERSION:
        raise OptionalComponentCatalogError("catalog schema_version is unsupported")
    if root["product_id"] != "agent-rocko":
        raise OptionalComponentCatalogError("catalog product_id must be 'agent-rocko'")
    python = _strict_object(
        root["python"],
        frozenset(
            {"version", "installation_mode", "virtual_environment_policy"}
        ),
        "catalog.python",
    )
    if python != {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment_policy": "none_by_default",
    }:
        raise OptionalComponentCatalogError(
            "catalog Python policy must use AR direct CPython 3.14.7 without a default venv"
        )

    groups = root["shared_dependency_groups"]
    components = root["components"]
    if not isinstance(groups, list) or len(groups) > MAX_SHARED_DEPENDENCY_GROUPS:
        raise OptionalComponentCatalogError(
            "catalog.shared_dependency_groups must be a bounded array"
        )
    if not isinstance(components, list) or len(components) > MAX_OPTIONAL_COMPONENTS:
        raise OptionalComponentCatalogError("catalog.components must be a bounded array")

    group_ids: set[str] = set()
    for index, raw_group in enumerate(groups):
        path = f"catalog.shared_dependency_groups[{index}]"
        group = _strict_object(raw_group, _GROUP_FIELDS, path)
        group_id = _identifier(group["id"], f"{path}.id")
        if group_id in group_ids:
            raise OptionalComponentCatalogError(f"duplicate dependency group {group_id!r}")
        group_ids.add(group_id)
        _text(group["display_name"], f"{path}.display_name")
        if group["kind"] not in {"python", "system", "node", "native"}:
            raise OptionalComponentCatalogError(f"{path}.kind is unsupported")
        if group["install_scope"] != "shared_once":
            raise OptionalComponentCatalogError(
                f"{path}.install_scope must be 'shared_once'"
            )
        _validate_target(group["target"], f"{path}.target")
        _validate_estimate(group["estimate"], f"{path}.estimate")

    component_ids: set[str] = set()
    references: dict[str, tuple[list[str], list[str], list[str]]] = {}
    for index, raw_component in enumerate(components):
        path = f"catalog.components[{index}]"
        component = _strict_object(raw_component, _COMPONENT_FIELDS, path)
        component_id = _identifier(component["id"], f"{path}.id")
        if component_id in component_ids:
            raise OptionalComponentCatalogError(f"duplicate component {component_id!r}")
        component_ids.add(component_id)
        _text(component["display_name"], f"{path}.display_name")
        _text(component["description"], f"{path}.description")
        _identifier(component["kind"], f"{path}.kind")
        if not isinstance(component["default_installed"], bool):
            raise OptionalComponentCatalogError(
                f"{path}.default_installed must be boolean"
            )
        if not isinstance(component["expensive"], bool):
            raise OptionalComponentCatalogError(f"{path}.expensive must be boolean")
        if component["install_method"] not in {
            "python_package",
            "python_bundle",
            "isolated_python",
            "managed_content",
            "git_checkout",
            "source_build",
            "node_package",
            "native_archive",
            "donor_transfer",
            "built_in",
        }:
            raise OptionalComponentCatalogError(f"{path}.install_method is unsupported")
        if not isinstance(component["requires_build"], bool):
            raise OptionalComponentCatalogError(f"{path}.requires_build must be boolean")
        _validate_target(component["target"], f"{path}.target")
        _validate_estimate(component["estimate"], f"{path}.estimate")
        _validate_compatibility(component["compatibility"], f"{path}.compatibility")
        if (component["install_method"] == "isolated_python") != (component["compatibility"]["environment"] == "isolated_python"):
            raise OptionalComponentCatalogError(f"{path} isolated Python ownership must be explicit")
        if component["install_method"] == "isolated_python" and component["shared_dependency_groups"]:
            raise OptionalComponentCatalogError(f"{path} isolated Python must own its complete closure")
        built_in = component["install_method"] == "built_in"
        if component["default_installed"] is not built_in:
            raise OptionalComponentCatalogError(
                f"{path}.default_installed must be true only for a built-in component"
            )
        if built_in and (
            component["expensive"]
            or component["requires_build"]
            or component["target"]["qualification_status"] != "qualified"
            or (
                component["target"]["version"] is None
                and component["target"]["ref"] is None
            )
        ):
            raise OptionalComponentCatalogError(
                f"{path} built-in component must be qualified, exact, inexpensive, and build-free"
            )
        _string_list(component["capabilities"], f"{path}.capabilities", identifiers=True)
        dependencies = _string_list(
            component["depends_on"], f"{path}.depends_on", identifiers=True
        )
        dependency_groups = _string_list(
            component["shared_dependency_groups"],
            f"{path}.shared_dependency_groups",
            identifiers=True,
        )
        conflicts = _string_list(
            component["conflicts_with"], f"{path}.conflicts_with", identifiers=True
        )
        references[component_id] = (dependencies, dependency_groups, conflicts)

    for component_id, (dependencies, dependency_groups, conflicts) in references.items():
        for dependency in dependencies:
            if dependency not in component_ids:
                raise OptionalComponentCatalogError(
                    f"component {component_id!r} references unknown dependency {dependency!r}"
                )
            if dependency == component_id:
                raise OptionalComponentCatalogError(
                    f"component {component_id!r} cannot depend on itself"
                )
        for group_id in dependency_groups:
            if group_id not in group_ids:
                raise OptionalComponentCatalogError(
                    f"component {component_id!r} references unknown group {group_id!r}"
                )
        for conflict in conflicts:
            if conflict not in component_ids:
                raise OptionalComponentCatalogError(
                    f"component {component_id!r} references unknown conflict {conflict!r}"
                )
            if conflict == component_id:
                raise OptionalComponentCatalogError(
                    f"component {component_id!r} cannot conflict with itself"
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(component_id: str) -> None:
        if component_id in visiting:
            raise OptionalComponentCatalogError(
                f"component dependency cycle includes {component_id!r}"
            )
        if component_id in visited:
            return
        visiting.add(component_id)
        for dependency in references[component_id][0]:
            visit(dependency)
        visiting.remove(component_id)
        visited.add(component_id)

    for component_id in sorted(component_ids):
        visit(component_id)
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def load_optional_component_catalog(
    path: str | Path | None = None,
) -> dict[str, Any]:
    """Load the strict catalog from source or an installed distribution."""

    selected = Path(path) if path is not None else DEFAULT_OPTIONAL_COMPONENT_CATALOG_PATH
    raw = read_bounded_bytes(selected, max_bytes=MAX_OPTIONAL_COMPONENT_CATALOG_BYTES)
    try:
        value = loads_bounded_json(raw, max_bytes=MAX_OPTIONAL_COMPONENT_CATALOG_BYTES)
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
        raise OptionalComponentCatalogError("optional-component catalog is invalid JSON") from error
    return validate_optional_component_catalog(value)


def optional_component_catalog_fingerprint(catalog: Mapping[str, Any]) -> str:
    validated = validate_optional_component_catalog(catalog)
    raw = json.dumps(
        validated, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _built_in_component_state_entries(
    catalog: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Project immutable bundled services as installed without a fake installer."""

    result: dict[str, dict[str, Any]] = {}
    for component in catalog["components"]:
        if component["install_method"] != "built_in":
            continue
        target = component["target"]
        result[component["id"]] = {
            "status": "installed",
            "installed_version": target["version"],
            "installed_ref": target["ref"],
            "shared_dependency_groups": list(component["shared_dependency_groups"]),
            "last_operation_id": BUILT_IN_COMPONENT_OPERATION,
            "failure_summary": None,
            "updated_at": EMPTY_COMPONENT_STATE_UPDATED_AT,
        }
    return result


def _state_entry(value: Any, path: str, *, group: bool) -> dict[str, Any]:
    optional = {"installed_native_authority_sha256"} if not group else set()
    if (not isinstance(value, dict) or not _STATE_ENTRY_FIELDS <= set(value)
            or set(value) - _STATE_ENTRY_FIELDS - optional):
        raise OptionalComponentStateError(f"{path} must have the exact state fields")
    if "installed_native_authority_sha256" in value:
        digest = value["installed_native_authority_sha256"]
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise OptionalComponentStateError(f"{path}.installed_native_authority_sha256 is invalid")
    statuses = _GROUP_STATES if group else _COMPONENT_STATES
    if value["status"] not in statuses:
        raise OptionalComponentStateError(f"{path}.status is unsupported")
    for field in ("installed_version", "installed_ref", "last_operation_id", "failure_summary"):
        item = value[field]
        if item is not None and (
            not isinstance(item, str) or not item.strip() or len(item) > 2048
        ):
            raise OptionalComponentStateError(f"{path}.{field} must be bounded text or null")
    if not isinstance(value["updated_at"], str) or not value["updated_at"]:
        raise OptionalComponentStateError(f"{path}.updated_at must be text")
    groups = value["shared_dependency_groups"]
    if not isinstance(groups, list) or len(groups) > MAX_SHARED_DEPENDENCY_GROUPS:
        raise OptionalComponentStateError(
            f"{path}.shared_dependency_groups must be a bounded array"
        )
    for item in groups:
        if not isinstance(item, str) or _IDENTIFIER.fullmatch(item) is None:
            raise OptionalComponentStateError(
                f"{path}.shared_dependency_groups contains an invalid identifier"
            )
    if len(groups) != len(set(groups)):
        raise OptionalComponentStateError(
            f"{path}.shared_dependency_groups contains duplicates"
        )
    return dict(value)


def validate_optional_component_state(value: Any) -> dict[str, Any]:
    """Validate and detach the persistent installed-state envelope."""

    fields = {
        "schema_version",
        "product_id",
        "revision",
        "updated_at",
        "catalog_fingerprint",
        "components",
        "shared_dependency_groups",
    }
    if not isinstance(value, dict) or set(value) != fields:
        raise OptionalComponentStateError("state envelope has incorrect fields")
    if value["schema_version"] != OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION:
        raise OptionalComponentStateError("state schema_version is unsupported")
    if value["product_id"] != "agent-rocko":
        raise OptionalComponentStateError("state product_id must be 'agent-rocko'")
    revision = value["revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise OptionalComponentStateError("state revision must be non-negative")
    if not isinstance(value["updated_at"], str) or not value["updated_at"]:
        raise OptionalComponentStateError("state updated_at must be text")
    if not isinstance(value["catalog_fingerprint"], str) or _SHA256.fullmatch(
        value["catalog_fingerprint"]
    ) is None:
        raise OptionalComponentStateError("state catalog_fingerprint must be SHA-256")
    for field, maximum, group in (
        ("components", MAX_OPTIONAL_COMPONENTS, False),
        ("shared_dependency_groups", MAX_SHARED_DEPENDENCY_GROUPS, True),
    ):
        entries = value[field]
        if not isinstance(entries, dict) or len(entries) > maximum:
            raise OptionalComponentStateError(f"state {field} must be a bounded object")
        for entry_id, entry in entries.items():
            if not isinstance(entry_id, str) or _IDENTIFIER.fullmatch(entry_id) is None:
                raise OptionalComponentStateError(f"state {field} has invalid identifier")
            _state_entry(entry, f"state.{field}.{entry_id}", group=group)
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _json_bytes(value: Mapping[str, Any], *, max_bytes: int = MAX_OPTIONAL_COMPONENT_STATE_BYTES) -> bytes:
    try:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise OptionalComponentStateError("state must contain JSON values") from error
    if len(raw) > max_bytes:
        raise OptionalComponentStateError("state exceeds the persistence limit")
    return raw


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class OptionalComponentStateAuthority:
    """CAS-protected, atomic installed/update state below AR's state root."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        catalog: Mapping[str, Any] | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.state_root = Path(state_root).resolve(strict=False)
        self.root = self.state_root / "components"
        self.path = self.root / "installed-state.json"
        self.lock_path = self.root / "installed-state.lock"
        self.catalog = validate_optional_component_catalog(
            catalog if catalog is not None else load_optional_component_catalog()
        )
        self.catalog_fingerprint = optional_component_catalog_fingerprint(self.catalog)
        self.component_ids = {item["id"] for item in self.catalog["components"]}
        self.built_in_component_entries = _built_in_component_state_entries(
            self.catalog
        )
        self.group_ids = {
            item["id"] for item in self.catalog["shared_dependency_groups"]
        }
        self.operation_log = operation_log
        self._lock = threading.RLock()

    @classmethod
    def from_environment(
        cls,
        *,
        catalog: Mapping[str, Any] | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> "OptionalComponentStateAuthority":
        default_root: str | Path = (
            "/var/lib/agent-rocko" if os.name == "posix" else Path.cwd() / "state"
        )
        return cls(
            os.environ.get("AR_STATE_ROOT", str(default_root)),
            catalog=catalog,
            operation_log=operation_log,
        )

    def _empty_state(self) -> dict[str, Any]:
        return {
            "schema_version": OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
            "product_id": "agent-rocko",
            "revision": 0,
            "updated_at": EMPTY_COMPONENT_STATE_UPDATED_AT,
            "catalog_fingerprint": self.catalog_fingerprint,
            "components": json.loads(
                json.dumps(self.built_in_component_entries, ensure_ascii=False)
            ),
            "shared_dependency_groups": {},
        }

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise OptionalComponentStateError("component state root must be a real directory")
        if self.path.exists() or self.path.is_symlink():
            state_mode = self.path.lstat().st_mode
            if stat.S_ISLNK(state_mode) or not stat.S_ISREG(state_mode):
                raise OptionalComponentStateError("component state must be a regular file")

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._ensure_root()
        if self.lock_path.exists() or self.lock_path.is_symlink():
            lock_mode = self.lock_path.lstat().st_mode
            if stat.S_ISLNK(lock_mode) or not stat.S_ISREG(lock_mode):
                raise OptionalComponentStateError("component state lock must be regular")
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    def _read_unlocked(self, *, project_built_ins: bool = True) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        raw = read_bounded_bytes(self.path, max_bytes=MAX_OPTIONAL_COMPONENT_STATE_BYTES)
        try:
            value = loads_bounded_json(raw, max_bytes=MAX_OPTIONAL_COMPONENT_STATE_BYTES)
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
            raise OptionalComponentStateError("component state is invalid JSON") from error
        state = validate_optional_component_state(value)
        unknown_components = sorted(set(state["components"]) - self.component_ids)
        unknown_groups = sorted(
            set(state["shared_dependency_groups"]) - self.group_ids
        )
        if unknown_components or unknown_groups:
            unknown = (unknown_components + unknown_groups)[0]
            raise OptionalComponentStateError(
                f"component state references unknown catalog identifier {unknown!r}"
            )
        # Older state files can predate an AR-owned service becoming explicit
        # catalog truth. Project the immutable built-in state deterministically;
        # no installer or live mutation is involved.
        if project_built_ins:
            state["components"].update(
                json.loads(json.dumps(self.built_in_component_entries, ensure_ascii=False))
            )
        return state

    def _require_current_catalog(self, state: Mapping[str, Any]) -> None:
        if state["catalog_fingerprint"] != self.catalog_fingerprint:
            raise OptionalComponentStateError(
                "catalog changed; an explicit reviewed catalog transition is required"
            )

    def _catalog_transition_review(
        self, previous_catalog: Mapping[str, Any], state: Mapping[str, Any],
        *, rootfs_upgrade: bool = False, native_bindings: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if native_bindings is not None and (rootfs_upgrade or not isinstance(native_bindings, Mapping)):
            raise OptionalComponentStateError("native and rootfs target modes cannot be combined")
        consumed_native = set()
        previous = validate_optional_component_catalog(previous_catalog)
        source_fingerprint = optional_component_catalog_fingerprint(previous)
        if state["catalog_fingerprint"] != source_fingerprint:
            raise OptionalComponentStateError("previous catalog differs from installed state")
        if source_fingerprint == self.catalog_fingerprint:
            raise OptionalComponentStateError("catalog transition requires a changed catalog")
        for key in set(previous) - {"components", "shared_dependency_groups"}:
            if previous[key] != self.catalog[key]:
                raise OptionalComponentStateError("catalog transition cannot change runtime metadata")
        prior = {
            collection: {row["id"]: row for row in previous[collection]}
            for collection in ("components", "shared_dependency_groups")
        }
        target = {
            collection: {row["id"]: row for row in self.catalog[collection]}
            for collection in prior
        }
        retained = {collection: set() for collection in prior}
        for collection in prior:
            if set(prior[collection]) - set(target[collection]):
                raise OptionalComponentStateError("catalog transition cannot remove definitions")
            if set(state[collection]) - set(prior[collection]):
                raise OptionalComponentStateError("previous catalog does not cover installed state")
            for entry_id, entry in state[collection].items():
                if entry["status"] in {"installing", "updating", "removing"}:
                    raise OptionalComponentStateError("catalog transition requires idle component state")
                if entry["status"] != "absent" and not (
                    entry["status"] == "failed"
                    and entry["installed_version"] is None
                    and entry["installed_ref"] is None
                ):
                    retained[collection].add(entry_id)
                retained["shared_dependency_groups"].update(entry["shared_dependency_groups"])
        # Built-ins are projected on read even when an older persisted envelope
        # lacks their rows. A metadata transition cannot introduce installed code.
        retained["components"].update(
            entry_id for entry_id, entry in prior["components"].items()
            if entry["install_method"] == "built_in"
        )
        for entry_id, entry in target["components"].items():
            if entry["install_method"] == "built_in":
                if prior["components"].get(entry_id) != entry:
                    raise OptionalComponentStateError("catalog transition cannot change built-in components")
                retained["components"].add(entry_id)
        pending = list(retained["components"])
        while pending:
            entry = prior["components"][pending.pop()]
            retained["shared_dependency_groups"].update(entry["shared_dependency_groups"])
            for dependency in entry["depends_on"]:
                if dependency not in retained["components"]:
                    retained["components"].add(dependency)
                    pending.append(dependency)
        changes = {}
        upgraded = {collection: [] for collection in prior}
        for collection in prior:
            for entry_id in retained[collection]:
                if prior[collection].get(entry_id) != target[collection].get(entry_id):
                    before, after = prior[collection][entry_id], target[collection][entry_id]
                    # Only the catalog offer moves to Runtime updates. Keep an installed legacy archive's
                    # receipt and executable untouched during the reviewed metadata transition.
                    if (collection == "components" and entry_id in {"cli.codex", "cli.grok"}
                            and before["install_method"] == "native_archive"
                            and before["target"]["source"] == f"config/product/component-locks/{entry_id}-linux-x86_64.json"
                            and after["target"] == {
                                "version": None, "ref": "latest-stable", "update_policy": "explicit_check",
                                "qualification_status": "pending_ar_qualification",
                                "source": "https://pypi.org/pypi/openai-codex/json" if entry_id == "cli.codex" else "https://x.ai/cli/stable"}
                            and after["install_method"] == ("isolated_python" if entry_id == "cli.codex" else "native_archive")
                            and all(before[k] == after[k] for k in before if k not in {
                                "install_method", "target", "display_name", "description", "estimate", "compatibility"})):
                        continue
                    allowed_fields = {"target"}
                    if collection == "components":
                        supported = before["install_method"] in {"python_package", "python_bundle"}
                        allowed_fields.add("shared_dependency_groups")
                    else:
                        supported = before["kind"] == "python"
                    unchanged_structure = {
                        key: value for key, value in before.items() if key not in allowed_fields
                    } == {key: value for key, value in after.items() if key not in allowed_fields}
                    native_allowed = False
                    binding = None if native_bindings is None else native_bindings.get(entry_id)
                    if collection == "components" and binding is not None:
                        native_allowed = self._native_target_change(before, after, state[collection][entry_id], binding)
                        if native_allowed:
                            consumed_native.add(entry_id)
                    if not (native_allowed or (
                        rootfs_upgrade and supported and unchanged_structure
                        and after["target"]["qualification_status"] == "qualified"
                    )):
                        raise OptionalComponentStateError(
                            f"catalog transition would change retained definition {entry_id!r}"
                        )
                    upgraded[collection].append(entry_id)
            changes[collection] = {
                "added": sorted(set(target[collection]) - set(prior[collection])),
                "changed_uninstalled": sorted(
                    entry_id for entry_id in prior[collection]
                    if prior[collection][entry_id] != target[collection][entry_id]
                    and entry_id not in retained[collection]
                ),
            }
        rows = {collection: state[collection] for collection in prior}
        result = {
            "source_catalog_fingerprint": source_fingerprint,
            "target_catalog_fingerprint": self.catalog_fingerprint,
            "state_revision": state["revision"],
            "state_updated_at": state["updated_at"],
            "state_change_token": self._change_token(state),
            "state_rows_sha256": hashlib.sha256(_json_bytes(rows)).hexdigest(),
            "changes": changes,
        }
        if rootfs_upgrade:
            result["rootfs_upgrade"] = {
                collection: sorted(entries) for collection, entries in upgraded.items()
            }
        if native_bindings is not None:
            if consumed_native != set(native_bindings):
                raise OptionalComponentStateError("native target proofs differ from retained changes")
            result["native_upgrade"] = dict(native_bindings)
        return result

    @staticmethod
    def _native_target_change(before, after, installed, binding):
        if (not isinstance(binding, Mapping) or set(binding) != {
                "installed_native_authority_sha256", "offered_lock_sha256", "download_bytes"}
                or before["install_method"] != "native_archive" or before["kind"] != "inference-engine"
                or after["target"]["qualification_status"] != "qualified"
                or before["target"]["update_policy"] != after["target"]["update_policy"]):
            return False
        if any(not isinstance(binding.get(key), str) or not _SHA256.fullmatch(binding[key])
               for key in ("installed_native_authority_sha256", "offered_lock_sha256")):
            return False
        if (binding["installed_native_authority_sha256"] != installed.get("installed_native_authority_sha256")
                or isinstance(binding["download_bytes"], bool) or not isinstance(binding["download_bytes"], int)
                or binding["download_bytes"] != after["estimate"]["download_bytes"]):
            return False
        def structure(component):
            result = json.loads(json.dumps(component))
            result.pop("target")
            result.pop("description")
            result["estimate"].pop("download_bytes")
            result["estimate"].pop("install_seconds")
            result["compatibility"].pop("notes")
            return result
        return structure(before) == structure(after)

    def review_native_catalog_upgrade(self, previous_catalog, native_bindings):
        with self._lock, self._process_lock():
            if not self.path.exists():
                raise OptionalComponentStateError("native catalog upgrade requires persisted prior state")
            return self._catalog_transition_review(previous_catalog,
                self._read_unlocked(project_built_ins=False), native_bindings=native_bindings)

    def review_catalog_transition(self, previous_catalog: Mapping[str, Any]) -> dict[str, Any]:
        """Review metadata only, preserving the exact persisted component rows."""
        with self._lock:
            if not self.path.exists():
                raise OptionalComponentStateError("catalog transition requires persisted prior state")
            with self._process_lock():
                state = self._read_unlocked(project_built_ins=False)
                return self._catalog_transition_review(previous_catalog, state)

    def review_rootfs_catalog_upgrade(self, previous_catalog: Mapping[str, Any]) -> dict[str, Any]:
        """Review future immutable-library targets without changing installed identities."""
        with self._lock, self._process_lock():
            if not self.path.exists():
                raise OptionalComponentStateError("catalog upgrade requires persisted prior state")
            state = self._read_unlocked(project_built_ins=False)
            return self._catalog_transition_review(previous_catalog, state, rootfs_upgrade=True)

    def prospective_rootfs_catalog_upgrade(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any], *, updated_at: str,
    ) -> dict[str, Any]:
        """Return a builder-only state copy; write neither installed state nor journals."""
        if not isinstance(updated_at, str) or not updated_at:
            raise OptionalComponentStateError("upgrade updated_at must be text")
        with self._lock, self._process_lock():
            state = self._read_unlocked(project_built_ins=False)
            if state["catalog_fingerprint"] == self.catalog_fingerprint:
                if state["revision"] != reviewed.get("state_revision", -2) + 1 or state["updated_at"] != updated_at:
                    raise OptionalComponentStateConflictError(current_revision=state["revision"])
                source = dict(state)
                source.update(catalog_fingerprint=reviewed["source_catalog_fingerprint"],
                              revision=reviewed["state_revision"], updated_at=reviewed["state_updated_at"])
                if self._catalog_transition_review(previous_catalog, source, rootfs_upgrade=True) != dict(reviewed):
                    raise OptionalComponentStateConflictError(current_revision=state["revision"])
                return state
            current = self._catalog_transition_review(previous_catalog, state, rootfs_upgrade=True)
            if current != dict(reviewed):
                raise OptionalComponentStateConflictError(current_revision=state["revision"])
            state["catalog_fingerprint"] = self.catalog_fingerprint
            state["revision"] += 1
            state["updated_at"] = updated_at
            return state

    def apply_catalog_transition(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any], *, updated_at: str,
        recovery_build_id: str | None = None, recovery_review_sha256: str | None = None,
    ) -> dict[str, Any]:
        return self._apply_catalog_transition(
            previous_catalog, reviewed, updated_at=updated_at,
            recovery_build_id=recovery_build_id, recovery_review_sha256=recovery_review_sha256,
        )

    def _apply_catalog_transition(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any], *, updated_at: str,
        recovery_build_id: str | None = None, recovery_review_sha256: str | None = None,
        rootfs_upgrade: bool = False, native_bindings: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """CAS commit for the replacement authority's explicitly approved review.

        Exact replay is allowed only while the just-transitioned state is still
        unchanged. This recovers a crash after state commit and before response.
        """
        if not isinstance(updated_at, str) or not updated_at:
            raise OptionalComponentStateError("transition updated_at must be text")
        if (recovery_build_id is None) != (recovery_review_sha256 is None):
            raise OptionalComponentStateError("catalog recovery requires both identities")
        if recovery_build_id is not None:
            self._projection_journal_path(recovery_build_id)
            if not isinstance(recovery_review_sha256, str) or not _SHA256.fullmatch(recovery_review_sha256):
                raise OptionalComponentStateError("catalog recovery review identity is invalid")
        with self._lock:
            with self._process_lock():
                state = self._read_unlocked(project_built_ins=False)
                recovery_path = self.root / "catalog-recovery.json"
                recovery = self._read_catalog_recovery(recovery_path) if recovery_build_id is not None else None
                same_recovery = recovery is not None and (
                    recovery["prior_build_id"], recovery["review_sha256"]
                ) == (recovery_build_id, recovery_review_sha256)
                if same_recovery and recovery["aborted"]:
                    raise OptionalComponentStateError("catalog transition was aborted during recovery")

                def remember(before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
                    if recovery_build_id is None:
                        return
                    projected = json.loads(_json_bytes(after))
                    projected["components"].update(self.built_in_component_entries)
                    record = {
                        "schema_version": 1, "prior_build_id": recovery_build_id,
                        "review_sha256": recovery_review_sha256, "before": before, "after": after,
                        "observed_after_change_token": self._change_token(projected), "aborted": False,
                        "built_in_projection": self.built_in_component_entries,
                    }
                    overlay_path = self.root / "catalog-overlay.json"
                    if overlay_path.exists():
                        record["catalog_overlay_sha256"] = hashlib.sha256(
                            read_bounded_bytes(overlay_path, max_bytes=65536)).hexdigest()
                    if same_recovery:
                        if recovery != record:
                            raise OptionalComponentStateError("catalog recovery snapshot differs")
                    else:
                        self._atomic_write_bytes(recovery_path, _json_bytes(record, max_bytes=MAX_ROOTFS_PROJECTION_JOURNAL_BYTES))

                if state["catalog_fingerprint"] == self.catalog_fingerprint:
                    if (
                        reviewed.get("target_catalog_fingerprint") != self.catalog_fingerprint
                        or state["revision"] != reviewed.get("state_revision", -2) + 1
                        or state["updated_at"] != updated_at
                    ):
                        raise OptionalComponentStateConflictError(current_revision=state["revision"])
                    source = dict(state)
                    source["catalog_fingerprint"] = reviewed["source_catalog_fingerprint"]
                    source["revision"] = reviewed["state_revision"]
                    source["updated_at"] = reviewed["state_updated_at"]
                    current = self._catalog_transition_review(previous_catalog, source, rootfs_upgrade=rootfs_upgrade, native_bindings=native_bindings)
                    if current != dict(reviewed):
                        raise OptionalComponentStateConflictError(current_revision=state["revision"])
                    remember(source, state)
                    return {"state": state, "replayed": True}
                current = self._catalog_transition_review(previous_catalog, state, rootfs_upgrade=rootfs_upgrade, native_bindings=native_bindings)
                if current != dict(reviewed):
                    raise OptionalComponentStateConflictError(current_revision=state["revision"])
                before = json.loads(_json_bytes(state))
                state["catalog_fingerprint"] = self.catalog_fingerprint
                state["revision"] += 1
                state["updated_at"] = updated_at
                remember(before, state)
                self._atomic_write(state)
                return {"state": state, "replayed": False}

    def _read_catalog_recovery(self, path: Path) -> dict[str, Any] | None:
        if not path.exists() and not path.is_symlink():
            return None
        if path.is_symlink() or not path.is_file():
            raise OptionalComponentStateError("catalog recovery journal is unsafe")
        maximum = MAX_ROOTFS_PROJECTION_JOURNAL_BYTES
        value = loads_bounded_json(read_bounded_bytes(path, max_bytes=maximum), max_bytes=maximum)
        if (
            not isinstance(value, dict)
            or set(value) - {"catalog_overlay_sha256"} != {"schema_version", "prior_build_id", "review_sha256", "before", "after", "observed_after_change_token", "built_in_projection", "aborted"}
            or ("catalog_overlay_sha256" in value and (not isinstance(value["catalog_overlay_sha256"], str)
                or not _SHA256.fullmatch(value["catalog_overlay_sha256"])))
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or type(value["aborted"]) is not bool
            or not isinstance(value["review_sha256"], str) or not _SHA256.fullmatch(value["review_sha256"])
            or not isinstance(value["observed_after_change_token"], str)
            or not re.fullmatch(r"components:sha256:[0-9a-f]{24}", value["observed_after_change_token"])
        ):
            raise OptionalComponentStateError("catalog recovery journal is invalid")
        self._projection_journal_path(value["prior_build_id"])
        before = validate_optional_component_state(value["before"])
        after = validate_optional_component_state(value["after"])
        if not isinstance(value["built_in_projection"], dict):
            raise OptionalComponentStateError("catalog recovery built-in projection is invalid")
        _json_bytes(before)
        _json_bytes(after)
        if (
            after["revision"] != before["revision"] + 1
            or before["catalog_fingerprint"] == after["catalog_fingerprint"]
            or before["components"] != after["components"]
            or before["shared_dependency_groups"] != after["shared_dependency_groups"]
        ):
            raise OptionalComponentStateError("catalog recovery journal must describe metadata only")
        return value

    def revert_catalog_transition(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any], *, updated_at: str
    ) -> dict[str, Any]:
        """Undo only the exact metadata CAS, before any subsequent state writes.

        The replacement authority durably fences the original operation before
        calling this. This is not rollback of an activated runtime or its effects.
        """
        with self._lock:
            with self._process_lock():
                state = self._read_unlocked(project_built_ins=False)
                source = dict(state)
                replayed = state["catalog_fingerprint"] == reviewed.get("source_catalog_fingerprint")
                if not replayed:
                    if (
                        state["catalog_fingerprint"] != self.catalog_fingerprint
                        or reviewed.get("target_catalog_fingerprint") != self.catalog_fingerprint
                        or state["revision"] != reviewed.get("state_revision", -2) + 1
                        or state["updated_at"] != updated_at
                    ):
                        raise OptionalComponentStateConflictError(current_revision=state["revision"])
                    source["catalog_fingerprint"] = reviewed["source_catalog_fingerprint"]
                    source["revision"] = reviewed["state_revision"]
                    source["updated_at"] = reviewed["state_updated_at"]
                if self._catalog_transition_review(
                    previous_catalog, source, rootfs_upgrade="rootfs_upgrade" in reviewed,
                    native_bindings=reviewed.get("native_upgrade"),
                ) != dict(reviewed):
                    raise OptionalComponentStateConflictError(current_revision=state["revision"])
                if not replayed:
                    self._atomic_write(source)
                return {"state": source, "replayed": replayed}

    def load(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_root()
            with self._process_lock():
                state = self._read_unlocked()
        state["catalog_changed"] = (
            state["catalog_fingerprint"] != self.catalog_fingerprint
        )
        state["change_token"] = self._change_token(state)
        return state

    def observe(self) -> dict[str, Any]:
        """Read installed state without creating storage when none exists yet."""
        with self._lock:
            if not self.path.exists():
                if self.path.is_symlink():
                    raise OptionalComponentStateError(
                        "component state must be a regular file"
                    )
                state = self._empty_state()
                state["catalog_changed"] = False
                state["change_token"] = self._change_token(state)
                return state
        return self.load()

    @staticmethod
    def _change_token(state: Mapping[str, Any]) -> str:
        persisted = {
            key: value
            for key, value in state.items()
            if key not in {"catalog_changed", "change_token"}
        }
        return f"components:sha256:{hashlib.sha256(_json_bytes(persisted)).hexdigest()[:24]}"

    def _atomic_write(self, state: Mapping[str, Any]) -> None:
        raw = _json_bytes(validate_optional_component_state(state))
        self._atomic_write_bytes(self.path, raw)

    def _atomic_write_bytes(self, path: Path, raw: bytes) -> None:
        self._ensure_root()
        if path.parent != self.root or path.is_symlink():
            raise OptionalComponentStateError("component journal path is unsafe")
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".installed-state.", suffix=".tmp", dir=self.root
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
            os.replace(temporary, path)
            _fsync_directory(self.root)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _projection_journal_path(self, build_id: str) -> Path:
        if not isinstance(build_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", build_id):
            raise OptionalComponentStateError("projection build identity is invalid")
        return self.root / "rootfs-projection.json"

    def _read_projection_journal(self, path: Path) -> dict[str, Any] | None:
        if not path.exists() and not path.is_symlink():
            return None
        if path.is_symlink() or not path.is_file():
            raise OptionalComponentStateError("rootfs projection journal is unsafe")
        maximum = MAX_ROOTFS_PROJECTION_JOURNAL_BYTES
        value = loads_bounded_json(read_bounded_bytes(path, max_bytes=maximum), max_bytes=maximum)
        if (
            not isinstance(value, dict)
            or set(value) != {"schema_version", "build_id", "operation_id", "before", "after", "aborted"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["build_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", value["build_id"])
            or type(value["aborted"]) is not bool
            or not isinstance(value["operation_id"], str)
            or not 1 <= len(value["operation_id"]) <= 2048
        ):
            raise OptionalComponentStateError("rootfs projection journal is invalid")
        before = validate_optional_component_state(value["before"])
        after = validate_optional_component_state(value["after"])
        _json_bytes(before)
        _json_bytes(after)
        if (
            after["revision"] != before["revision"] + 1
            or before["catalog_fingerprint"] != after["catalog_fingerprint"]
        ):
            raise OptionalComponentStateError("rootfs projection journal state differs")
        return value

    def revert_rootfs_projection(self, *, build_id: str) -> dict[str, Any]:
        """Undo only an unchanged startup projection, never later user effects.

        The lifecycle caller must establish the stopped candidate's identity.
        Ordinary writes or a different startup snapshot require explicit recovery.
        """
        path = self._projection_journal_path(build_id)
        with self._lock, self._process_lock():
            journal = self._read_projection_journal(path)
            if journal is None or journal["build_id"] != build_id:
                raise OptionalComponentStateError("rootfs projection has no recovery journal")
            self._require_current_catalog(journal["after"])
            state = self._read_unlocked(project_built_ins=False)
            if state not in (journal["before"], journal["after"]):
                raise OptionalComponentStateConflictError(current_revision=state["revision"])
            # Write the fence first; a crash cannot permit the same generation to
            # reapply a startup projection while recovery is only partly complete.
            if not journal["aborted"]:
                journal["aborted"] = True
                self._atomic_write_bytes(path, _json_bytes(journal, max_bytes=MAX_ROOTFS_PROJECTION_JOURNAL_BYTES))
            replayed = state == journal["before"]
            if not replayed:
                self._atomic_write(journal["before"])
            return {"state": journal["before"], "replayed": replayed}

    def record_component_state(
        self,
        component_id: str,
        *,
        status: str,
        expected_revision: int,
        installed_version: str | None = None,
        installed_ref: str | None = None,
        shared_dependency_groups: Sequence[str] = (),
        operation_id: str | None = None,
        failure_summary: str | None = None,
    ) -> dict[str, Any]:
        return self._record_state(
            collection="components",
            entry_id=component_id,
            status=status,
            expected_revision=expected_revision,
            installed_version=installed_version,
            installed_ref=installed_ref,
            shared_dependency_groups=shared_dependency_groups,
            operation_id=operation_id,
            failure_summary=failure_summary,
        )

    def record_dependency_group_state(
        self,
        group_id: str,
        *,
        status: str,
        expected_revision: int,
        installed_version: str | None = None,
        installed_ref: str | None = None,
        operation_id: str | None = None,
        failure_summary: str | None = None,
    ) -> dict[str, Any]:
        return self._record_state(
            collection="shared_dependency_groups",
            entry_id=group_id,
            status=status,
            expected_revision=expected_revision,
            installed_version=installed_version,
            installed_ref=installed_ref,
            shared_dependency_groups=(),
            operation_id=operation_id,
            failure_summary=failure_summary,
        )

    def apply_install_transaction(
        self,
        *,
        expected_revision: int,
        operation_id: str,
        component_updates: Mapping[str, Mapping[str, Any]],
        dependency_group_updates: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Atomically commit every verified target from one install transaction."""

        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise OptionalComponentStateError("expected_revision must be an integer")
        if not isinstance(operation_id, str) or not operation_id.strip() or len(operation_id) > 2048:
            raise OptionalComponentStateError("operation_id must be bounded text")
        if not isinstance(component_updates, Mapping) or not isinstance(
            dependency_group_updates, Mapping
        ):
            raise OptionalComponentStateError("transaction updates must be mappings")
        if not component_updates and not dependency_group_updates:
            raise OptionalComponentStateError("install transaction has no state updates")

        components_by_id = {item["id"]: item for item in self.catalog["components"]}
        groups_by_id = {
            item["id"]: item for item in self.catalog["shared_dependency_groups"]
        }

        def validated_update(
            entry_id: str,
            raw: Mapping[str, Any],
            *,
            catalog_entry: Mapping[str, Any],
            component: bool,
        ) -> dict[str, Any]:
            required = {"installed_version", "installed_ref", "shared_dependency_groups"}
            optional = ({"installed_native_authority_sha256"}
                        if component and catalog_entry["install_method"] == "native_archive" else set())
            if (not isinstance(raw, Mapping) or not required <= set(raw)
                    or set(raw) - required - optional):
                raise OptionalComponentStateError(
                    f"transaction update {entry_id!r} has incorrect fields"
                )
            target = catalog_entry["target"]
            if target["qualification_status"] != "qualified":
                raise OptionalComponentStateError(
                    f"transaction target {entry_id!r} is not qualified"
                )
            version = raw["installed_version"]
            ref = raw["installed_ref"]
            if version != target["version"] or ref != target["ref"]:
                raise OptionalComponentStateError(
                    f"transaction target {entry_id!r} differs from the catalog"
                )
            groups = raw["shared_dependency_groups"]
            if not isinstance(groups, list) or any(
                not isinstance(item, str) for item in groups
            ):
                raise OptionalComponentStateError(
                    f"transaction groups for {entry_id!r} must be an array"
                )
            expected_groups = (
                catalog_entry["shared_dependency_groups"] if component else []
            )
            if groups != expected_groups:
                raise OptionalComponentStateError(
                    f"transaction groups for {entry_id!r} differ from the catalog"
                )
            result = {
                "status": "installed",
                "installed_version": version,
                "installed_ref": ref,
                "shared_dependency_groups": list(groups),
                "last_operation_id": operation_id,
                "failure_summary": None,
                "updated_at": "",
            }
            if "installed_native_authority_sha256" in raw:
                digest = raw["installed_native_authority_sha256"]
                if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
                    raise OptionalComponentStateError("installed native authority digest is invalid")
                result["installed_native_authority_sha256"] = digest
            return result

        prepared_components: dict[str, dict[str, Any]] = {}
        for component_id, update in component_updates.items():
            if component_id not in components_by_id:
                raise OptionalComponentStateError(
                    f"unknown catalog identifier {component_id!r}"
                )
            if component_id in self.built_in_component_entries:
                raise OptionalComponentStateError(
                    f"built-in component state is immutable: {component_id!r}"
                )
            prepared_components[component_id] = validated_update(
                component_id,
                update,
                catalog_entry=components_by_id[component_id],
                component=True,
            )
        prepared_groups: dict[str, dict[str, Any]] = {}
        for group_id, update in dependency_group_updates.items():
            if group_id not in groups_by_id:
                raise OptionalComponentStateError(
                    f"unknown catalog identifier {group_id!r}"
                )
            prepared_groups[group_id] = validated_update(
                group_id,
                update,
                catalog_entry=groups_by_id[group_id],
                component=False,
            )

        now = _utc_now()
        for entry in [*prepared_components.values(), *prepared_groups.values()]:
            entry["updated_at"] = now

        @contextmanager
        def logged() -> Iterator[None]:
            if self.operation_log is None:
                yield
                return
            with self.operation_log.operation(
                event_type="components.state.transaction",
                component="optional-components",
                message="Optional component state transaction",
                correlation={"operation_id": operation_id},
                details={
                    "expected_revision": expected_revision,
                    "components": sorted(prepared_components),
                    "dependency_groups": sorted(prepared_groups),
                },
            ):
                yield

        with logged(), self._lock:
            self._ensure_root()
            with self._process_lock():
                state = self._read_unlocked()
                self._require_current_catalog(state)
                if state["revision"] != expected_revision:
                    raise OptionalComponentStateConflictError(
                        current_revision=int(state["revision"])
                    )
                state["components"].update(prepared_components)
                state["shared_dependency_groups"].update(prepared_groups)
                state["revision"] = int(state["revision"]) + 1
                state["updated_at"] = now
                state["catalog_fingerprint"] = self.catalog_fingerprint
                self._atomic_write(state)
        return self.load()

    def reconcile_rootfs_projection(
        self,
        *,
        expected_revision: int,
        operation_id: str,
        installed_component_ids: Sequence[str],
        installed_dependency_group_ids: Sequence[str],
        dependency_component_ids: Sequence[str] | None = None,
        verified_native_dependency_identities: Sequence[Mapping[str, str]] | None = None,
        runtime_build_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically replace only the immutable-rootfs component projection.

        This is deliberately not an installer.  A caller must first prove the
        active immutable runtime through the rootfs lifecycle authority.  The
        method gives that authority one CAS write for install, lean reversal,
        or guardian rollback while preserving unrelated native/content entries.

        dependency_component_ids explicitly supplies the complete component
        dependency closure from a versioned lifecycle request. The caller must
        first prove the immutable generation and its exact runtime groups.
        This internal projection neither installs nor proves that generation,
        and runtime proof never establishes managed-content or native-archive
        payload installation.
        None retains the legacy installed-component/group relation.

        Version 2 callers may also supply native lock identities from their
        verified dependency observation. Only the proved media group is updated,
        in the same transaction as Python; omitted native proof preserves state.
        """

        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise OptionalComponentStateError("expected_revision must be an integer")
        if (
            not isinstance(operation_id, str)
            or not operation_id.strip()
            or len(operation_id) > 2048
        ):
            raise OptionalComponentStateError("operation_id must be bounded text")

        def identifiers(value: Sequence[str], field: str) -> tuple[str, ...]:
            if isinstance(value, (str, bytes, bytearray)) or not isinstance(
                value, Sequence
            ):
                raise OptionalComponentStateError(f"{field} must be an array")
            result = tuple(value)
            if any(not isinstance(item, str) for item in result):
                raise OptionalComponentStateError(f"{field} must contain identifiers")
            if len(result) != len(set(result)):
                raise OptionalComponentStateError(f"{field} contains duplicates")
            return result

        installed_components = identifiers(
            installed_component_ids, "installed_component_ids"
        )
        installed_groups = identifiers(
            installed_dependency_group_ids, "installed_dependency_group_ids"
        )
        components_by_id = {item["id"]: item for item in self.catalog["components"]}
        groups_by_id = {
            item["id"]: item for item in self.catalog["shared_dependency_groups"]
        }
        # Managed content and native archives own their payload state separately,
        # even when execution depends on shared Python packages in the rootfs.
        rootfs_components = {
            component_id: component
            for component_id, component in components_by_id.items()
            if component["install_method"] in {"python_package", "python_bundle"}
        }
        # Lean reconciliation also clears runtime groups previously proved
        # for built-in or managed-content dependencies, but never system groups.
        rootfs_groups = {
            group_id
            for component in components_by_id.values()
            for group_id in component["shared_dependency_groups"]
            if groups_by_id[group_id]["kind"] == "python"
        }
        unknown_components = sorted(set(installed_components) - set(rootfs_components))
        unknown_groups = sorted(set(installed_groups) - rootfs_groups)
        if unknown_components:
            raise OptionalComponentStateError(
                f"component is not rootfs managed: {unknown_components[0]!r}"
            )
        if unknown_groups:
            raise OptionalComponentStateError(
                f"dependency group is not rootfs managed: {unknown_groups[0]!r}"
            )
        if dependency_component_ids is None:
            if any(rootfs_components[component_id]["install_method"] == "python_bundle" for component_id in installed_components):
                raise OptionalComponentStateError("Python bundles require an explicit mixed dependency closure")
            required_groups = {
                group_id
                for component_id in installed_components
                for group_id in rootfs_components[component_id]["shared_dependency_groups"]
            }
        else:
            if isinstance(dependency_component_ids, (str, bytes, bytearray)) or not isinstance(
                dependency_component_ids, Sequence
            ):
                raise OptionalComponentStateError("dependency_component_ids must be an array")
            if len(dependency_component_ids) > len(components_by_id):
                raise OptionalComponentStateError("dependency_component_ids exceeds catalog bound")
            dependency_components = identifiers(
                dependency_component_ids, "dependency_component_ids"
            )
            closure = set(dependency_components)
            for component_id in dependency_components:
                component = components_by_id.get(component_id)
                if component is None:
                    raise OptionalComponentStateError(
                        f"unknown dependency component: {component_id!r}"
                    )
                if component["install_method"] not in {
                    "python_package", "python_bundle", "built_in", "managed_content", "native_archive", "donor_transfer", "isolated_python"
                }:
                    raise OptionalComponentStateError(
                        f"unsupported dependency component method: {component_id!r}"
                    )
                if component["install_method"] == "donor_transfer" and component["compatibility"]["environment"] != "managed_content":
                    raise OptionalComponentStateError("donor transfer dependency must be managed content")
                if component["target"]["qualification_status"] != "qualified":
                    raise OptionalComponentStateError(
                        f"dependency component is not qualified: {component_id!r}"
                    )
                if not set(component["depends_on"]) <= closure:
                    raise OptionalComponentStateError(
                        f"incomplete dependency component closure: {component_id!r}"
                    )
                if set(component["conflicts_with"]) & closure:
                    raise OptionalComponentStateError(
                        f"conflicting dependency components: {component_id!r}"
                    )
            required_components = closure & set(rootfs_components)
            if set(installed_components) != required_components:
                raise OptionalComponentStateError(
                    "installed components differ from the dependency closure Python components"
                )
            required_groups = {
                group_id
                for component_id in dependency_components
                for group_id in components_by_id[component_id]["shared_dependency_groups"]
                if groups_by_id[group_id]["kind"] == "python"
            }
        if set(installed_groups) != required_groups:
            raise OptionalComponentStateError(
                "installed dependency groups differ from the complete rootfs projection"
            )

        installed_native_groups: set[str] = set()
        if verified_native_dependency_identities is not None:
            if dependency_component_ids is None:
                raise OptionalComponentStateError(
                    "native projection requires an explicit dependency closure"
                )
            identities = verified_native_dependency_identities
            if isinstance(identities, (str, bytes, bytearray)) or not isinstance(
                identities, Sequence
            ):
                raise OptionalComponentStateError("native identities must be an array")
            if len(identities) > 1:
                raise OptionalComponentStateError("native identities exceeds supported bound")
            required_native_groups = {
                group_id
                for component_id in dependency_components
                for group_id in components_by_id[component_id]["shared_dependency_groups"]
                if groups_by_id[group_id]["kind"] == "system"
            }
            for identity in identities:
                if (
                    not isinstance(identity, Mapping)
                    or set(identity) != {"entry_id", "kind", "source", "sha256"}
                    or any(not isinstance(value, str) for value in identity.values())
                    or identity["entry_id"] != "system.media-core"
                    or identity["kind"] != "native_lock"
                    or not _SHA256.fullmatch(identity["sha256"])
                ):
                    raise OptionalComponentStateError("unsupported native dependency identity")
                group_id = identity["entry_id"]
                group = groups_by_id.get(group_id)
                if (
                    group is None
                    or group["kind"] != "system"
                    or group["target"]["qualification_status"] != "qualified"
                    or group["target"]["source"] != identity["source"]
                    or group["target"]["ref"] != "sha256:" + identity["sha256"]
                ):
                    raise OptionalComponentStateError(
                        "native dependency identity differs from the qualified catalog target"
                    )
                installed_native_groups.add(group_id)
            if installed_native_groups != required_native_groups:
                raise OptionalComponentStateError(
                    "native dependency identities differ from the dependency closure"
                )

        now = _utc_now()
        journal_path = (
            self._projection_journal_path(runtime_build_id)
            if runtime_build_id is not None else None
        )

        def entry(
            *,
            status: str,
            target: Mapping[str, Any] | None,
            shared_groups: Sequence[str],
        ) -> dict[str, Any]:
            if status == "installed":
                if target is None or target["qualification_status"] != "qualified":
                    raise OptionalComponentStateError(
                        "rootfs projection contains an unqualified installed target"
                    )
                if target["version"] is None and target["ref"] is None:
                    raise OptionalComponentStateError(
                        "rootfs projection installed target has no exact identity"
                    )
                version = target["version"]
                ref = target["ref"]
            else:
                version = None
                ref = None
            return {
                "status": status,
                "installed_version": version,
                "installed_ref": ref,
                "shared_dependency_groups": list(shared_groups),
                "last_operation_id": operation_id,
                "failure_summary": None,
                "updated_at": now,
            }

        component_projection = {
            component_id: entry(
                status=(
                    "installed"
                    if component_id in installed_components
                    else "absent"
                ),
                target=(
                    component["target"]
                    if component_id in installed_components
                    else None
                ),
                shared_groups=(
                    component["shared_dependency_groups"]
                    if component_id in installed_components
                    else ()
                ),
            )
            for component_id, component in rootfs_components.items()
        }
        group_projection = {
            group_id: entry(
                status="installed" if group_id in installed_groups else "absent",
                target=(groups_by_id[group_id]["target"] if group_id in installed_groups else None),
                shared_groups=(),
            )
            for group_id in rootfs_groups
        }
        group_projection.update({
            group_id: entry(
                status="installed", target=groups_by_id[group_id]["target"], shared_groups=(),
            )
            for group_id in installed_native_groups
        })

        @contextmanager
        def logged() -> Iterator[None]:
            if self.operation_log is None:
                yield
                return
            with self.operation_log.operation(
                event_type="components.state.rootfs_projection",
                component="optional-components",
                message="Immutable rootfs component projection reconciliation",
                correlation={"operation_id": operation_id},
                details={
                    "expected_revision": expected_revision,
                    "installed_components": sorted(installed_components),
                    "installed_dependency_groups": sorted(
                        set(installed_groups) | installed_native_groups
                    ),
                },
            ):
                yield

        with logged(), self._lock:
            self._ensure_root()
            with self._process_lock():
                state = self._read_unlocked(project_built_ins=False)
                before = json.loads(_json_bytes(state))
                state["components"].update(
                    json.loads(json.dumps(self.built_in_component_entries, ensure_ascii=False))
                )
                self._require_current_catalog(state)
                if state["revision"] != expected_revision:
                    raise OptionalComponentStateConflictError(
                        current_revision=int(state["revision"])
                    )
                journal = (
                    self._read_projection_journal(journal_path)
                    if journal_path is not None else None
                )
                if journal is not None and journal["build_id"] != runtime_build_id:
                    # Only the latest generation's projection is recoverable.
                    # Returning to a qualified older build starts a new record;
                    # it must not be confused with that build's historical CAS.
                    journal = None
                if journal is not None and journal["aborted"]:
                    raise OptionalComponentStateError("rootfs projection was aborted")

                def same_projection(
                    collection: Mapping[str, Any], projection: Mapping[str, Any]
                ) -> bool:
                    for item_id, expected in projection.items():
                        observed = collection.get(item_id)
                        if not isinstance(observed, Mapping):
                            return False
                        for field in (
                            "status",
                            "installed_version",
                            "installed_ref",
                            "shared_dependency_groups",
                        ):
                            if observed.get(field) != expected[field]:
                                return False
                    return True

                if same_projection(
                    state["components"], component_projection
                ) and same_projection(
                    state["shared_dependency_groups"], group_projection
                ):
                    state["catalog_changed"] = (
                        state["catalog_fingerprint"] != self.catalog_fingerprint
                    )
                    state["change_token"] = self._change_token(state)
                    return state
                state["components"].update(component_projection)
                state["shared_dependency_groups"].update(group_projection)
                state["revision"] = int(state["revision"]) + 1
                state["updated_at"] = now
                state["catalog_fingerprint"] = self.catalog_fingerprint
                if journal_path is not None:
                    if journal is not None:
                        # Recover a crash between durable intent and state CAS.
                        # Reuse its exact timestamp, preserving the recorded CAS.
                        retry = json.loads(_json_bytes(state))
                        retry["updated_at"] = journal["after"]["updated_at"]
                        for collection in ("components", "shared_dependency_groups"):
                            projection = component_projection if collection == "components" else group_projection
                            for item_id in projection:
                                retry[collection][item_id]["updated_at"] = journal["after"][collection][item_id]["updated_at"]
                        if before != journal["before"] or retry != journal["after"]:
                            raise OptionalComponentStateConflictError(current_revision=before["revision"])
                        state = journal["after"]
                    else:
                        journal = {
                            "schema_version": 1, "build_id": runtime_build_id,
                            "operation_id": operation_id, "before": before,
                            "after": state, "aborted": False,
                        }
                        self._atomic_write_bytes(journal_path, _json_bytes(journal, max_bytes=MAX_ROOTFS_PROJECTION_JOURNAL_BYTES))
                self._atomic_write(state)
        return self.load()

    def _record_state(
        self,
        *,
        collection: str,
        entry_id: str,
        status: str,
        expected_revision: int,
        installed_version: str | None,
        installed_ref: str | None,
        shared_dependency_groups: Sequence[str],
        operation_id: str | None,
        failure_summary: str | None,
    ) -> dict[str, Any]:
        valid_ids = self.component_ids if collection == "components" else self.group_ids
        statuses = _COMPONENT_STATES if collection == "components" else _GROUP_STATES
        if entry_id not in valid_ids:
            raise OptionalComponentStateError(f"unknown catalog identifier {entry_id!r}")
        if collection == "components" and entry_id in self.built_in_component_entries:
            raise OptionalComponentStateError(
                f"built-in component state is immutable: {entry_id!r}"
            )
        if status not in statuses:
            raise OptionalComponentStateError(f"unsupported component status {status!r}")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise OptionalComponentStateError("expected_revision must be an integer")
        groups = list(shared_dependency_groups)
        if any(group not in self.group_ids for group in groups) or len(groups) != len(set(groups)):
            raise OptionalComponentStateError("shared dependency groups are invalid")
        for label, item in (
            ("installed_version", installed_version),
            ("installed_ref", installed_ref),
            ("operation_id", operation_id),
            ("failure_summary", failure_summary),
        ):
            if item is not None and (
                not isinstance(item, str) or not item.strip() or len(item) > 2048
            ):
                raise OptionalComponentStateError(f"{label} must be bounded text or null")
        if status == "absent" and (installed_version is not None or installed_ref is not None):
            raise OptionalComponentStateError("absent state cannot retain an installed target")
        if status == "installed" and installed_version is None and installed_ref is None:
            raise OptionalComponentStateError("installed state needs a version or ref")
        failure_summary = _redact_state_summary(failure_summary)
        now = _utc_now()

        @contextmanager
        def logged() -> Iterator[None]:
            if self.operation_log is None:
                yield
                return
            with self.operation_log.operation(
                event_type="components.state.write",
                component="optional-components",
                message="Optional component state write",
                correlation={"component_id": entry_id, "operation_id": operation_id},
                details={
                    "collection": collection,
                    "status": status,
                    "expected_revision": expected_revision,
                    "failure_summary": failure_summary,
                },
            ):
                yield

        with logged(), self._lock:
            self._ensure_root()
            with self._process_lock():
                state = self._read_unlocked()
                self._require_current_catalog(state)
                if state["revision"] != expected_revision:
                    raise OptionalComponentStateConflictError(
                        current_revision=int(state["revision"])
                    )
                state[collection][entry_id] = {
                    "status": status,
                    "installed_version": installed_version,
                    "installed_ref": installed_ref,
                    "shared_dependency_groups": groups,
                    "last_operation_id": operation_id,
                    "failure_summary": failure_summary,
                    "updated_at": now,
                }
                state["revision"] = int(state["revision"]) + 1
                state["updated_at"] = now
                state["catalog_fingerprint"] = self.catalog_fingerprint
                self._atomic_write(state)
        return self.load()


def _target_matches(entry: Mapping[str, Any], target: Mapping[str, Any]) -> bool:
    version = target["version"]
    ref = target["ref"]
    return (
        entry.get("status") == "installed"
        and (version is None or entry.get("installed_version") == version)
        and (ref is None or entry.get("installed_ref") == ref)
    )


class OptionalComponentPlanner:
    """Create a no-side-effect, deduplicated install/update plan."""

    def __init__(
        self,
        catalog: Mapping[str, Any] | None = None,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.catalog = validate_optional_component_catalog(
            catalog if catalog is not None else load_optional_component_catalog()
        )
        self.components = {item["id"]: item for item in self.catalog["components"]}
        self.groups = {
            item["id"]: item for item in self.catalog["shared_dependency_groups"]
        }
        self.fingerprint = optional_component_catalog_fingerprint(self.catalog)
        self.operation_log = operation_log

    def _resolve(self, selected: Sequence[str]) -> list[str]:
        if isinstance(selected, (str, bytes)):
            raise OptionalComponentPlanError("selected components must be an array")
        requested: list[str] = []
        for component_id in selected:
            if component_id not in self.components:
                raise OptionalComponentPlanError(
                    f"unknown optional component {component_id!r}"
                )
            if component_id not in requested:
                requested.append(component_id)
        resolved: list[str] = []
        visited: set[str] = set()

        def visit(component_id: str) -> None:
            if component_id in visited:
                return
            for dependency in self.components[component_id]["depends_on"]:
                visit(dependency)
            visited.add(component_id)
            resolved.append(component_id)

        for component_id in requested:
            visit(component_id)
        selected_set = set(resolved)
        for component_id in resolved:
            for conflict in self.components[component_id]["conflicts_with"]:
                if conflict in selected_set:
                    raise OptionalComponentPlanError(
                        f"optional components {component_id!r} and {conflict!r} conflict"
                    )
        return resolved

    @staticmethod
    def _action(
        target: Mapping[str, Any],
        state_entry: Mapping[str, Any] | None,
        *,
        repair: bool = False,
    ) -> tuple[str, list[str]]:
        if target["qualification_status"] != "qualified":
            return "blocked_unqualified", [
                f"target is {target['qualification_status'].replace('_', ' ')}"
            ]
        if state_entry is None or state_entry.get("status") == "absent":
            return "install", []
        if repair:
            return "update", ["explicit integrity repair requested"]
        if _target_matches(state_entry, target):
            return "unchanged", []
        if state_entry.get("status") == "disabled" and (
            (target["version"] is None or state_entry.get("installed_version") == target["version"])
            and (target["ref"] is None or state_entry.get("installed_ref") == target["ref"])
        ):
            return "enable", []
        return "update", []

    def plan(
        self,
        selected: Sequence[str],
        *,
        state: Mapping[str, Any] | None = None,
        expensive_work_confirmed: bool = False,
        repair_components: Sequence[str] = (),
        native_generations: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        resolved = self._resolve(selected)
        if isinstance(repair_components, (str, bytes)):
            raise OptionalComponentPlanError("repair components must be an array")
        requested_repairs = set(repair_components)
        if not requested_repairs <= set(resolved):
            raise OptionalComponentPlanError("repair components must be selected components")
        if state is None:
            state_value = {
                "schema_version": OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
                "product_id": "agent-rocko",
                "revision": 0,
                "updated_at": EMPTY_COMPONENT_STATE_UPDATED_AT,
                "catalog_fingerprint": self.fingerprint,
                "components": _built_in_component_state_entries(self.catalog),
                "shared_dependency_groups": {},
            }
        else:
            state_value = {
                key: value
                for key, value in state.items()
                if key not in {"catalog_changed", "change_token"}
            }
        state_value = validate_optional_component_state(state_value)
        generations = {}
        if native_generations is not None:
            if not isinstance(native_generations, Mapping) or not set(native_generations) <= set(resolved):
                raise OptionalComponentPlanError("native generations must select resolved components")
            for component_id, binding in native_generations.items():
                fields = {"installed_native_authority_sha256", "installed_lock_sha256", "offered_lock_sha256"}
                entry = state_value["components"].get(component_id, {})
                if (self.components[component_id]["install_method"] != "native_archive"
                        or not isinstance(binding, Mapping) or set(binding) != fields
                        or binding["offered_lock_sha256"] is None
                        or any(value is not None and (not isinstance(value, str) or _SHA256.fullmatch(value) is None)
                               for value in binding.values())
                        or (binding["installed_lock_sha256"] is None) != (binding["installed_native_authority_sha256"] is None)
                        or binding["installed_native_authority_sha256"] != entry.get("installed_native_authority_sha256")):
                    raise OptionalComponentPlanError("native generation binding is invalid")
                generations[component_id] = dict(binding)

        required_group_ids: list[str] = []
        for component_id in resolved:
            for group_id in self.components[component_id]["shared_dependency_groups"]:
                if group_id not in required_group_ids:
                    required_group_ids.append(group_id)

        group_rows: list[dict[str, Any]] = []
        blocked_groups: set[str] = set()
        for group_id in required_group_ids:
            group = self.groups[group_id]
            action, reasons = self._action(
                group["target"], state_value["shared_dependency_groups"].get(group_id)
            )
            if action == "blocked_unqualified":
                blocked_groups.add(group_id)
            group_rows.append(
                {
                    "id": group_id,
                    "display_name": group["display_name"],
                    "kind": group["kind"],
                    "action": action,
                    "target": dict(group["target"]),
                    "estimate": dict(group["estimate"]),
                    "blocked_reasons": reasons,
                }
            )

        component_rows: list[dict[str, Any]] = []
        confirmation_components: list[str] = []
        for component_id in resolved:
            component = self.components[component_id]
            action, reasons = self._action(
                component["target"],
                state_value["components"].get(component_id),
                repair=component_id in requested_repairs,
            )
            binding = generations.get(component_id)
            if (action == "unchanged" and binding is not None
                    and binding["installed_lock_sha256"] is not None
                    and binding["installed_lock_sha256"] != binding["offered_lock_sha256"]):
                action = "update"
                reasons.append("installed native generation differs from the qualified offer")
            missing_groups = [
                group_id
                for group_id in component["shared_dependency_groups"]
                if group_id in blocked_groups
            ]
            if missing_groups:
                action = "blocked_unqualified"
                reasons.append(
                    "unqualified shared dependency groups: " + ", ".join(missing_groups)
                )
            requires_confirmation = component["expensive"] and action in {
                "install",
                "update",
            }
            if requires_confirmation:
                confirmation_components.append(component_id)
            component_rows.append(
                {
                    "id": component_id,
                    "display_name": component["display_name"],
                    "kind": component["kind"],
                    "install_method": component["install_method"],
                    "action": action,
                    "target": dict(component["target"]),
                    "estimate": dict(component["estimate"]),
                    "expensive": component["expensive"],
                    "requires_build": component["requires_build"],
                    "requires_confirmation": requires_confirmation,
                    "shared_dependency_groups": list(
                        component["shared_dependency_groups"]
                    ),
                    "blocked_reasons": reasons,
                }
            )

        cost_rows = [
            row
            for row in [*group_rows, *component_rows]
            if row["action"] in {"install", "update"}
        ]
        totals: dict[str, int] = {}
        unknown: dict[str, int] = {}
        for field in sorted(_ESTIMATE_FIELDS):
            known = [row["estimate"][field] for row in cost_rows if row["estimate"][field] is not None]
            totals[field] = sum(known)
            unknown[field] = len(cost_rows) - len(known)

        blocked_rows = [
            row
            for row in [*group_rows, *component_rows]
            if row["action"] == "blocked_unqualified"
        ]
        update_requirements = [
            {
                "id": row["id"],
                "action": row["action"],
                "required_version": row["target"]["version"],
                "required_ref": row["target"]["ref"],
                "qualification_status": row["target"]["qualification_status"],
                "reason": (
                    "; ".join(row["blocked_reasons"])
                    if row["blocked_reasons"]
                    else "installed target differs from the catalog target"
                ),
            }
            for row in [*group_rows, *component_rows]
            if row["action"] in {"update", "blocked_unqualified"}
        ]
        confirmation_required = bool(confirmation_components) and not expensive_work_confirmed
        plan = {
            "schema_version": "1.0.0",
            "catalog_fingerprint": self.fingerprint,
            "state_revision": state_value["revision"],
            "selected_components": list(dict.fromkeys(selected)),
            "resolved_components": resolved,
            "shared_dependency_groups": group_rows,
            "components": component_rows,
            "estimated_cost": {"known_totals": totals, "unknown_counts": unknown},
            "confirmation": {
                "required": confirmation_required,
                "expensive_components": confirmation_components,
                "confirmed": expensive_work_confirmed,
            },
            "build_update_requirements": update_requirements,
            "blocked": bool(blocked_rows),
            "execution_ready": not blocked_rows and not confirmation_required,
            "executes_commands": False,
            "repair_components": sorted(requested_repairs),
        }
        if native_generations is not None:
            plan["native_generations"] = generations
        digest_payload = json.dumps(
            plan,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        plan["plan_digest"] = "sha256:" + hashlib.sha256(digest_payload).hexdigest()
        if self.operation_log is not None:
            self.operation_log.emit(
                level="INFO",
                event_type="components.plan.created",
                component="optional-components",
                message="Optional component install/update plan created",
                correlation={"state_revision": state_value["revision"]},
                details={
                    "selected_components": list(dict.fromkeys(selected)),
                    "resolved_components": resolved,
                    "dependency_groups": required_group_ids,
                    "blocked": plan["blocked"],
                    "confirmation_required": confirmation_required,
                    "estimated_cost": plan["estimated_cost"],
                },
                outcome="planned",
                durable=True,
            )
        return plan


__all__ = [
    "DEFAULT_OPTIONAL_COMPONENT_CATALOG_PATH",
    "EMPTY_COMPONENT_STATE_UPDATED_AT",
    "MAX_OPTIONAL_COMPONENT_CATALOG_BYTES",
    "MAX_OPTIONAL_COMPONENT_STATE_BYTES",
    "OPTIONAL_COMPONENT_CATALOG_SCHEMA_VERSION",
    "OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION",
    "OptionalComponentCatalogError",
    "OptionalComponentPlanError",
    "OptionalComponentPlanner",
    "OptionalComponentStateAuthority",
    "OptionalComponentStateConflictError",
    "OptionalComponentStateError",
    "load_optional_component_catalog",
    "optional_component_catalog_fingerprint",
    "validate_optional_component_catalog",
    "validate_optional_component_state",
]
