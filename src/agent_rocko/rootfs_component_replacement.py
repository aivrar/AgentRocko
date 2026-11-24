"""Reviewed optional-component selection for immutable rootfs replacement.

This authority closes the planning and approved host-handoff seam.  Downstream
composition lives in :mod:`agent_rocko.rootfs_component_lifecycle`; this module
never runs the portable builder, mutates the active Python installation,
prepares a guardian transaction, or promotes an envelope.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
)
from .rootfs_dependency_identity import collect_dependency_identities
from .shared_dependency_graph import SharedPythonGraph


ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION = 1
MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION = 2
MAX_ROOTFS_COMPONENT_REVIEW_BYTES = 512 * 1024
MAX_ROOTFS_COMPONENT_REQUEST_BYTES = 512 * 1024
MAX_ROOTFS_COMPONENTS = 64
MAX_ROOTFS_LOCKS = 128
_SOURCE_ROOT = Path(__file__).resolve().parents[2]
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_STATE_TOKEN = re.compile(r"\Acomponents:sha256:[0-9a-f]{24}\Z")
_REQUIREMENT = re.compile(r"\A([A-Za-z0-9][A-Za-z0-9._-]{0,127})==([^\s;]{1,128})\Z")
_ROOTFS_INSTALL_METHODS = frozenset({"python_package"})
_MIXED_ROOTFS_INSTALL_METHODS = _ROOTFS_INSTALL_METHODS | {"python_bundle"}
_REVIEW_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "catalog_fingerprint",
        "state_revision",
        "state_change_token",
        "selected_component_ids",
        "resolved_component_ids",
        "components",
        "shared_python",
        "expected_active_build_id",
        "confirmation",
        "selection_ready",
        "approval_required",
        "executes_commands",
        "automatic_execution",
        "live_python_mutation",
        "virtual_environment_created",
        "portable_envelope_built",
        "promotion_performed",
        "created_at_ns",
        "review_sha256",
    }
)
_COMPONENT_FIELDS = frozenset(
    {
        "id",
        "install_method",
        "target",
        "shared_dependency_groups",
        "runtime_root_group_id",
        "runtime_root_requirement",
    }
)
_TARGET_FIELDS = frozenset(
    {"version", "ref", "source", "qualification_status", "update_policy"}
)
_SHARED_PYTHON_FIELDS = frozenset(
    {
        "selected_group_ids",
        "plan_digest",
        "constraints_sha256",
        "activation",
        "exact_lock_hashes",
        "execution_ready",
        "executes_commands",
        "live_runtime_mutation",
        "automatic_download",
    }
)
_LOCK_FIELDS = frozenset({"owner_id", "relative_path", "sha256"})
_CONFIRMATION_FIELDS = frozenset({"required", "expensive_components", "confirmed"})
_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "request_id",
        "operation_id",
        "review_sha256",
        "catalog_fingerprint",
        "state_revision",
        "state_change_token",
        "selected_component_ids",
        "resolved_component_ids",
        "shared_python_group_ids",
        "shared_python_plan_digest",
        "exact_lock_hashes",
        "expected_active_build_id",
        "approval",
        "authorized_at_ns",
        "executes_commands",
        "portable_envelope_built",
        "replacement_prepared",
        "promotion_performed",
    }
)
_APPROVAL_FIELDS = frozenset(
    {
        "approval_id",
        "review_sha256",
        "approved_by",
        "granted_at_ns",
        "expires_at_ns",
    }
)


class RootfsComponentReplacementError(RuntimeError):
    """A rootfs component selection cannot produce an exact safe handoff."""


class RootfsComponentReplacementStale(RootfsComponentReplacementError):
    """Observed component or active-build state changed after review."""


class RootfsComponentReplacementConflict(RootfsComponentReplacementError):
    """An operation identity already belongs to different immutable input."""


def _canonical(value: Mapping[str, Any], *, maximum: int) -> bytes:
    payload = json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if not 1 <= len(payload) <= maximum:
        raise RootfsComponentReplacementError("rootfs component JSON exceeds its bound")
    return payload


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _component_ids(
    value: Any, field: str, *, allow_empty: bool = False
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(_identifier(item, field) for item in value)
    minimum = 0 if allow_empty else 1
    if not minimum <= len(result) <= MAX_ROOTFS_COMPONENTS:
        raise ValueError(f"{field} exceeds its bound")
    if len(result) != len(set(result)):
        raise ValueError(f"{field} contains duplicates")
    return result


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(callable(is_junction) and is_junction())


def _assert_no_link_ancestors(path: Path, description: str) -> None:
    current = path
    while True:
        if (current.exists() or _is_link(current)) and _is_link(current):
            raise RootfsComponentReplacementError(
                f"{description} cannot contain a link or junction"
            )
        parent = current.parent
        if parent == current:
            return
        current = parent


def _single_exact_requirement(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeError as error:
        raise RootfsComponentReplacementError(
            "component runtime roots lock must be UTF-8"
        ) from error
    requirements: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if _REQUIREMENT.fullmatch(line) is None:
            raise RootfsComponentReplacementError(
                "component runtime roots lock contains a non-exact requirement"
            )
        requirements.append(line)
    if len(requirements) != 1:
        raise RootfsComponentReplacementError(
            "component runtime must have one narrow exact root requirement"
        )
    return requirements[0]


def _review_digest(value: Mapping[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "review_sha256"}
    return hashlib.sha256(
        _canonical(payload, maximum=MAX_ROOTFS_COMPONENT_REVIEW_BYTES)
    ).hexdigest()


def _strict_object(
    value: Any, fields: frozenset[str], description: str
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f"{description} has an invalid shape")
    return value


def _dependency_identities(value: Any) -> list[dict[str, str]]:
    """Detach bounded required identities, without claiming installed bytes."""

    if not isinstance(value, list) or len(value) > MAX_ROOTFS_LOCKS:
        raise ValueError("dependency_identities must be a bounded array")
    result: list[dict[str, str]] = []
    entry_ids: set[str] = set()
    sources: set[str] = set()
    used_bytes = 2
    fields = frozenset({"entry_id", "kind", "source", "sha256"})
    kinds = frozenset({"bundled_source", "native_lock", "managed_content_lock", "native_archive_lock"})
    for index, raw in enumerate(value):
        item = _strict_object(raw, fields, f"dependency identity {index}")
        entry_id = _identifier(item["entry_id"], "dependency entry_id")
        kind = item["kind"]
        if not isinstance(kind, str) or kind not in kinds:
            raise ValueError("dependency identity kind is invalid")
        source = item["source"]
        if (
            not isinstance(source, str)
            or not source
            or len(source) > MAX_ROOTFS_COMPONENT_REVIEW_BYTES
            or "\\" in source
            or ":" in source
            or any(part in {"", ".", ".."} for part in source.split("/"))
            or any(ord(character) < 32 or ord(character) == 127 for character in source)
        ):
            raise ValueError("dependency identity source is unsafe")
        try:
            source.encode("utf-8")
        except UnicodeError as error:
            raise ValueError("dependency identity source is invalid") from error
        digest = _sha256(item["sha256"], "dependency sha256")
        if entry_id in entry_ids or source in sources:
            raise ValueError("dependency identities contain duplicate IDs or sources")
        detached = {
            "entry_id": entry_id,
            "kind": kind,
            "source": source,
            "sha256": digest,
        }
        used_bytes += len(_canonical(
            detached, maximum=MAX_ROOTFS_COMPONENT_REVIEW_BYTES
        )) + bool(result)
        if used_bytes > MAX_ROOTFS_COMPONENT_REVIEW_BYTES:
            raise ValueError("dependency identities exceed their byte bound")
        entry_ids.add(entry_id)
        sources.add(source)
        result.append(detached)
    return result


def validate_rootfs_component_replacement_review(value: Any) -> dict[str, Any]:
    """Validate and detach one exact reviewed selection."""

    mixed = (
        isinstance(value, Mapping)
        and type(value.get("schema_version")) is int
        and value["schema_version"] == MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION
    )
    fields = (
        _REVIEW_FIELDS | {"rootfs_component_ids", "dependency_identities"}
        if mixed else _REVIEW_FIELDS
    )
    review = _strict_object(value, fields, "rootfs component review")
    if not mixed and review["schema_version"] != ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION:
        raise ValueError("rootfs component review version is unsupported")
    _identifier(review["operation_id"], "operation_id")
    _sha256(review["catalog_fingerprint"], "catalog_fingerprint")
    if (
        isinstance(review["state_revision"], bool)
        or not isinstance(review["state_revision"], int)
        or review["state_revision"] < 0
    ):
        raise ValueError("state_revision must be a nonnegative integer")
    if (
        not isinstance(review["state_change_token"], str)
        or _STATE_TOKEN.fullmatch(review["state_change_token"]) is None
    ):
        raise ValueError("state_change_token is invalid")
    selected = _component_ids(
        review["selected_component_ids"],
        "selected_component_ids",
        allow_empty=True,
    )
    resolved = _component_ids(
        review["resolved_component_ids"],
        "resolved_component_ids",
        allow_empty=True,
    )
    if not set(selected) <= set(resolved):
        raise ValueError("resolved components omit a selected component")

    rootfs_ids: tuple[str, ...] = ()
    identities: list[dict[str, str]] = []
    if mixed:
        rootfs_ids = _component_ids(
            review["rootfs_component_ids"], "rootfs_component_ids", allow_empty=True
        )
        if not set(rootfs_ids) <= set(resolved):
            raise ValueError("rootfs components include an unresolved component")
        identities = _dependency_identities(review["dependency_identities"])
        if not selected and resolved:
            raise ValueError("empty selection must have an empty closure")
    components = review["components"]
    if not isinstance(components, list) or len(components) != len(resolved):
        raise ValueError("review components differ from resolved components")
    component_ids: list[str] = []
    python_component_ids: list[str] = []
    dependency_groups: set[str] = set()
    runtime_groups: set[str] = set()
    component_identities: dict[str, tuple[str, str]] = {}
    for index, raw in enumerate(components):
        component = _strict_object(raw, _COMPONENT_FIELDS, f"component {index}")
        component_id = _identifier(component["id"], f"component {index} id")
        component_ids.append(component_id)
        method = component["install_method"]
        allowed_methods = (
            _MIXED_ROOTFS_INSTALL_METHODS | {"built_in", "managed_content", "native_archive", "donor_transfer"}
            if mixed else _ROOTFS_INSTALL_METHODS
        )
        if method not in allowed_methods:
            raise ValueError("review contains a non-rootfs component lifecycle")
        target = _strict_object(
            component["target"], _TARGET_FIELDS, f"component {component_id} target"
        )
        if target["qualification_status"] != "qualified":
            raise ValueError("review contains an unqualified component target")
        if target["version"] is None and target["ref"] is None:
            raise ValueError("qualified component target has no exact identity")
        if not isinstance(target["source"], str) or not target["source"]:
            raise ValueError("qualified component target source is invalid")
        groups = _component_ids(
            component["shared_dependency_groups"],
            f"component {component_id} shared_dependency_groups",
            allow_empty=mixed and method not in _MIXED_ROOTFS_INSTALL_METHODS,
        )
        if mixed:
            dependency_groups.update(groups)
            if method not in _MIXED_ROOTFS_INSTALL_METHODS:
                if (
                    component["runtime_root_group_id"] is not None
                    or component["runtime_root_requirement"] is not None
                ):
                    raise ValueError("non-rootfs component cannot declare a Python root")
                kind = {
                    "built_in": "bundled_source",
                    "managed_content": "managed_content_lock",
                    "donor_transfer": "managed_content_lock",
                    "native_archive": "native_archive_lock",
                }[method]
                component_identities[component_id] = (kind, target["source"])
                continue
            python_component_ids.append(component_id)
        if not groups:
            raise ValueError("rootfs component has no shared Python group")
        runtime_group_id = _identifier(
            component["runtime_root_group_id"],
            f"component {component_id} runtime_root_group_id",
        )
        if runtime_group_id not in groups:
            raise ValueError("component runtime root group is not selected")
        if mixed:
            runtime_groups.add(runtime_group_id)
        requirement = component["runtime_root_requirement"]
        if method == "python_bundle":
            if requirement is not None or not isinstance(target["version"], str) or not target["version"]:
                raise ValueError("Python bundle requires a version and no singleton requirement")
            if not isinstance(target["ref"], str) or not target["ref"].startswith("sha256:"):
                raise ValueError("Python bundle requires an exact root-lock digest")
            _sha256(target["ref"][7:], "bundle root-lock digest")
            continue
        if (
            not isinstance(requirement, str)
            or _REQUIREMENT.fullmatch(requirement) is None
        ):
            raise ValueError("component runtime root requirement is not exact")
        if requirement.rsplit("==", 1)[1] != target["version"]:
            raise ValueError("component runtime root version differs from its target")
    if tuple(component_ids) != resolved:
        raise ValueError("review component order differs from resolved components")

    shared = _strict_object(
        review["shared_python"], _SHARED_PYTHON_FIELDS, "shared_python"
    )
    group_ids = _component_ids(
        shared["selected_group_ids"], "selected_group_ids", allow_empty=True
    )
    if group_ids != tuple(sorted(group_ids)):
        raise ValueError("selected_group_ids must be sorted")
    if mixed:
        if rootfs_ids != tuple(python_component_ids):
            raise ValueError("rootfs component order differs from Python component rows")
        python_groups = set(group_ids)
        if not python_groups <= dependency_groups:
            raise ValueError("shared Python groups are absent from component dependencies")
        if not runtime_groups <= python_groups:
            raise ValueError("component runtime roots are absent from the Python graph")
        native_ids: set[str] = set()
        observed_components: dict[str, tuple[str, str]] = {}
        for identity in identities:
            entry_id = identity["entry_id"]
            if identity["kind"] == "native_lock":
                if entry_id in resolved:
                    raise ValueError("native dependency identity cannot be a component ID")
                native_ids.add(entry_id)
            else:
                observed_components[entry_id] = (identity["kind"], identity["source"])
        if observed_components != component_identities:
            raise ValueError("component dependency identities differ from reviewed targets")
        if native_ids != dependency_groups - python_groups:
            raise ValueError("native dependency identities differ from component dependencies")
    _sha256(str(shared["plan_digest"]).removeprefix("sha256:"), "plan_digest")
    if not str(shared["plan_digest"]).startswith("sha256:"):
        raise ValueError("shared Python plan digest is invalid")
    _sha256(shared["constraints_sha256"], "constraints_sha256")
    if shared["activation"] != "immutable_candidate_rootfs_replacement":
        raise ValueError("shared Python activation is not immutable replacement")
    if shared["execution_ready"] is not True:
        raise ValueError("review contains an unqualified shared Python graph")
    for field in ("executes_commands", "live_runtime_mutation", "automatic_download"):
        if shared[field] is not False:
            raise ValueError(f"shared Python {field} must remain false")
    locks = shared["exact_lock_hashes"]
    if (
        not isinstance(locks, list)
        or not 1 <= len(locks) <= MAX_ROOTFS_LOCKS
        or len(locks) != len(group_ids) + 1
    ):
        raise ValueError("exact_lock_hashes must be a bounded array")
    owners: set[str] = set()
    for index, raw in enumerate(locks):
        lock = _strict_object(raw, _LOCK_FIELDS, f"lock {index}")
        owner = _identifier(lock["owner_id"], f"lock {index} owner_id")
        if owner in owners:
            raise ValueError("exact lock identities contain duplicate owners")
        owners.add(owner)
        path = PurePosixPath(lock["relative_path"])
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise ValueError("exact lock path is unsafe")
        _sha256(lock["sha256"], f"lock {index} sha256")
    if owners != {"shared-python.constraints", *group_ids}:
        raise ValueError("review omits a shared Python exact lock")
    locks_by_owner = {lock["owner_id"]: lock for lock in locks}
    for component in components:
        if component["install_method"] == "python_bundle":
            lock = locks_by_owner[component["runtime_root_group_id"]]
            if (
                component["target"]["source"] != lock["relative_path"]
                or component["target"]["ref"] != "sha256:" + lock["sha256"]
            ):
                raise ValueError("Python bundle target differs from its exact owned root lock")

    confirmation = _strict_object(
        review["confirmation"], _CONFIRMATION_FIELDS, "confirmation"
    )
    expensive = (
        _component_ids(confirmation["expensive_components"], "expensive_components")
        if confirmation["expensive_components"]
        else ()
    )
    if not set(expensive) <= set(resolved):
        raise ValueError("confirmation references an unresolved component")
    if not isinstance(confirmation["required"], bool) or not isinstance(
        confirmation["confirmed"], bool
    ):
        raise ValueError("confirmation booleans are invalid")
    if confirmation["required"] != (bool(expensive) and not confirmation["confirmed"]):
        raise ValueError("confirmation requirement is inconsistent")
    expected_ready = shared["execution_ready"] and not confirmation["required"]
    if review["selection_ready"] is not expected_ready:
        raise ValueError("selection_ready is inconsistent")
    for field, expected in {
        "approval_required": True,
        "executes_commands": False,
        "automatic_execution": False,
        "live_python_mutation": False,
        "virtual_environment_created": False,
        "portable_envelope_built": False,
        "promotion_performed": False,
    }.items():
        if review[field] is not expected:
            raise ValueError(f"{field} has an invalid authority claim")
    _identifier(review["expected_active_build_id"], "expected_active_build_id")
    _positive(review["created_at_ns"], "created_at_ns")
    digest = _sha256(review["review_sha256"], "review_sha256")
    if digest != _review_digest(review):
        raise ValueError("rootfs component review digest differs")
    return json.loads(_canonical(review, maximum=MAX_ROOTFS_COMPONENT_REVIEW_BYTES))


def validate_rootfs_component_replacement_request(value: Any) -> dict[str, Any]:
    """Validate and detach one approved complete rootfs projection request."""

    mixed = (
        isinstance(value, Mapping)
        and type(value.get("schema_version")) is int
        and value["schema_version"] == MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION
    )
    fields = (
        _REQUEST_FIELDS | {"rootfs_component_ids", "dependency_identities"}
        if mixed else _REQUEST_FIELDS
    )
    request = _strict_object(value, fields, "rootfs component request")
    if not mixed and request["schema_version"] != ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION:
        raise ValueError("rootfs component request version is unsupported")
    request_id = _identifier(request["request_id"], "request_id")
    _identifier(request["operation_id"], "operation_id")
    review_sha256 = _sha256(request["review_sha256"], "review_sha256")
    if request_id != "rootfs-component-" + review_sha256[:32]:
        raise ValueError("request_id does not bind the reviewed selection")
    _sha256(request["catalog_fingerprint"], "catalog_fingerprint")
    if (
        isinstance(request["state_revision"], bool)
        or not isinstance(request["state_revision"], int)
        or request["state_revision"] < 0
    ):
        raise ValueError("state_revision must be a nonnegative integer")
    if (
        not isinstance(request["state_change_token"], str)
        or _STATE_TOKEN.fullmatch(request["state_change_token"]) is None
    ):
        raise ValueError("state_change_token is invalid")
    selected = _component_ids(
        request["selected_component_ids"],
        "selected_component_ids",
        allow_empty=True,
    )
    resolved = _component_ids(
        request["resolved_component_ids"],
        "resolved_component_ids",
        allow_empty=True,
    )
    if not set(selected) <= set(resolved):
        raise ValueError("resolved components omit a selected component")
    groups = _component_ids(
        request["shared_python_group_ids"],
        "shared_python_group_ids",
        allow_empty=True,
    )
    if groups != tuple(sorted(groups)):
        raise ValueError("shared_python_group_ids must be sorted")
    if mixed:
        rootfs_ids = _component_ids(
            request["rootfs_component_ids"], "rootfs_component_ids", allow_empty=True
        )
        if not set(rootfs_ids) <= set(resolved):
            raise ValueError("rootfs components include an unresolved component")
        if rootfs_ids != tuple(item for item in resolved if item in set(rootfs_ids)):
            raise ValueError("rootfs component order differs from resolved components")
        identities = _dependency_identities(request["dependency_identities"])
        non_rootfs_ids = set(resolved) - set(rootfs_ids)
        component_identity_ids: set[str] = set()
        for identity in identities:
            entry_id = identity["entry_id"]
            if identity["kind"] == "native_lock":
                if entry_id in resolved or entry_id in groups:
                    raise ValueError("native identity overlaps components or Python groups")
            else:
                if entry_id not in non_rootfs_ids:
                    raise ValueError("component identity is not a resolved non-rootfs component")
                component_identity_ids.add(entry_id)
        if component_identity_ids != non_rootfs_ids:
            raise ValueError("dependency identities omit a non-rootfs component")
        if not selected and (resolved or groups or identities):
            raise ValueError("empty selection must have an empty runtime closure")
        # This is structural intent only. Consumers must independently rederive
        # catalog closure, dependency groups, and required byte identities.
    plan_digest = request["shared_python_plan_digest"]
    if not isinstance(plan_digest, str) or not plan_digest.startswith("sha256:"):
        raise ValueError("shared_python_plan_digest is invalid")
    _sha256(plan_digest.removeprefix("sha256:"), "shared_python_plan_digest")
    locks = request["exact_lock_hashes"]
    if (
        not isinstance(locks, list)
        or not 1 <= len(locks) <= MAX_ROOTFS_LOCKS
        or len(locks) != len(groups) + 1
    ):
        raise ValueError("exact_lock_hashes must cover constraints and selected groups")
    owners: set[str] = set()
    for index, raw in enumerate(locks):
        lock = _strict_object(raw, _LOCK_FIELDS, f"lock {index}")
        owner = _identifier(lock["owner_id"], f"lock {index} owner_id")
        if owner in owners:
            raise ValueError("exact lock identities contain duplicate owners")
        owners.add(owner)
        relative_path = PurePosixPath(lock["relative_path"])
        if (
            relative_path.is_absolute()
            or not relative_path.parts
            or any(part in {"", ".", ".."} for part in relative_path.parts)
        ):
            raise ValueError("exact lock path is unsafe")
        _sha256(lock["sha256"], f"lock {index} sha256")
    if owners != {"shared-python.constraints", *groups}:
        raise ValueError("exact locks differ from the selected shared Python graph")
    _identifier(request["expected_active_build_id"], "expected_active_build_id")
    approval = _strict_object(request["approval"], _APPROVAL_FIELDS, "approval")
    _identifier(approval["approval_id"], "approval_id")
    if _sha256(approval["review_sha256"], "approval review_sha256") != review_sha256:
        raise ValueError("approval does not bind the request review")
    _identifier(approval["approved_by"], "approved_by")
    granted_at_ns = _positive(approval["granted_at_ns"], "granted_at_ns")
    expires_at_ns = _positive(approval["expires_at_ns"], "expires_at_ns")
    if expires_at_ns <= granted_at_ns:
        raise ValueError("approval expiry must follow its grant")
    if request["authorized_at_ns"] != granted_at_ns:
        raise ValueError("authorized_at_ns differs from the exact approval")
    for field in (
        "executes_commands",
        "portable_envelope_built",
        "replacement_prepared",
        "promotion_performed",
    ):
        if request[field] is not False:
            raise ValueError(f"{field} has an invalid authority claim")
    return json.loads(_canonical(request, maximum=MAX_ROOTFS_COMPONENT_REQUEST_BYTES))


@dataclass(frozen=True)
class RootfsComponentReplacementApproval:
    approval_id: str
    review_sha256: str
    approved_by: str
    granted_at_ns: int
    expires_at_ns: int

    def __post_init__(self) -> None:
        _identifier(self.approval_id, "approval_id")
        _sha256(self.review_sha256, "review_sha256")
        _identifier(self.approved_by, "approved_by")
        _positive(self.granted_at_ns, "granted_at_ns")
        _positive(self.expires_at_ns, "expires_at_ns")
        if self.expires_at_ns <= self.granted_at_ns:
            raise ValueError("approval expiry must follow its grant")

    def as_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "review_sha256": self.review_sha256,
            "approved_by": self.approved_by,
            "granted_at_ns": self.granted_at_ns,
            "expires_at_ns": self.expires_at_ns,
        }


class RootfsComponentReplacementAuthority:
    """Review and authorize a path-free host build request without executing it."""

    def __init__(
        self,
        state_authority: OptionalComponentStateAuthority,
        *,
        shared_python_graph: SharedPythonGraph,
        active_build_id_provider: Callable[[], str],
        journal_root: str | Path,
        repository_root: str | Path | None = None,
        native_install_root: str | Path | None = None,
        native_lock_resolver=None,
    ) -> None:
        if not isinstance(state_authority, OptionalComponentStateAuthority):
            raise TypeError("state_authority must be OptionalComponentStateAuthority")
        if not isinstance(shared_python_graph, SharedPythonGraph):
            raise TypeError("shared_python_graph must be SharedPythonGraph")
        if not callable(active_build_id_provider):
            raise TypeError("active_build_id_provider must be callable")
        self.state_authority = state_authority
        self.native_install_root = None if native_install_root is None else Path(native_install_root)
        self.native_lock_resolver = native_lock_resolver
        self.graph = shared_python_graph
        self.active_build_id_provider = active_build_id_provider
        self.journal_root = Path(os.path.abspath(os.fspath(journal_root)))
        self.repository_root = Path(
            os.path.abspath(os.fspath(repository_root or _SOURCE_ROOT))
        )
        _assert_no_link_ancestors(self.repository_root, "repository_root")
        if _is_link(self.repository_root) or not self.repository_root.is_dir():
            raise ValueError("repository_root must be a real directory")
        self._resolved_repository_root = self.repository_root.resolve(strict=True)
        _assert_no_link_ancestors(self.journal_root, "journal_root")
        if self.journal_root.exists() and (
            _is_link(self.journal_root) or not self.journal_root.is_dir()
        ):
            raise ValueError("journal_root must be a real directory when it exists")
        self.planner = OptionalComponentPlanner(state_authority.catalog)
        self.components = {
            item["id"]: item for item in state_authority.catalog["components"]
        }
        self.catalog_groups = {
            item["id"]: item
            for item in state_authority.catalog["shared_dependency_groups"]
        }
        self._thread_lock = threading.RLock()

    def _active_build_id(self) -> str:
        return _identifier(self.active_build_id_provider(), "active build_id")

    def _lock_identity(self, owner_id: str, relative: str) -> dict[str, str]:
        owner_id = _identifier(owner_id, "lock owner_id")
        path = PurePosixPath(relative)
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise RootfsComponentReplacementError("qualified lock path is unsafe")
        parent = self.repository_root
        for part in path.parts[:-1]:
            parent = parent / part
            if _is_link(parent) or not parent.is_dir():
                raise RootfsComponentReplacementError(
                    "qualified lock parent must be a real directory"
                )
        target = parent / path.parts[-1]
        if _is_link(target) or not target.is_file():
            raise RootfsComponentReplacementError(
                f"qualified lock is unavailable: {path.as_posix()}"
            )
        resolved = target.resolve(strict=True)
        if self._resolved_repository_root not in resolved.parents:
            raise RootfsComponentReplacementError(
                "qualified lock escaped the repository"
            )
        return {
            "owner_id": owner_id,
            "relative_path": path.as_posix(),
            "sha256": _file_sha256(target),
        }

    def _create_review(
        self,
        component_ids: Sequence[str],
        *,
        expected_active_build_id: str,
        operation_id: str,
        confirmed: bool,
        created_at_ns: int,
        mixed: bool = False,
    ) -> dict[str, Any]:
        selected = _component_ids(component_ids, "component_ids", allow_empty=True)
        operation_id = _identifier(operation_id, "operation_id")
        expected_active_build_id = _identifier(
            expected_active_build_id, "expected_active_build_id"
        )
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be boolean")
        _positive(created_at_ns, "created_at_ns")
        if self._active_build_id() != expected_active_build_id:
            raise RootfsComponentReplacementStale(
                "active installed build differs from the reviewed expectation"
            )
        state = self.state_authority.observe()
        if state.get("catalog_changed") is not False:
            raise RootfsComponentReplacementStale(
                "component state belongs to another catalog fingerprint"
            )
        plan = self.planner.plan(
            selected,
            state=state,
            expensive_work_confirmed=confirmed,
        )
        resolved_components: list[Mapping[str, Any]] = []
        for component_id in plan["resolved_components"]:
            component = self.components[component_id]
            if component["target"]["qualification_status"] != "qualified":
                raise RootfsComponentReplacementError(
                    f"rootfs component is not qualified: {component_id}"
                )
            allowed_methods = (
                _MIXED_ROOTFS_INSTALL_METHODS | {"built_in", "managed_content", "native_archive", "donor_transfer"}
                if mixed else _ROOTFS_INSTALL_METHODS
            )
            if component["install_method"] not in allowed_methods:
                raise RootfsComponentReplacementError(
                    f"component does not use the qualified rootfs lifecycle: {component_id}"
                )
            if component["install_method"] == "donor_transfer" and component["compatibility"]["environment"] != "managed_content":
                raise RootfsComponentReplacementError("donor transfer dependency must be managed content")
            resolved_components.append(component)
        group_ids = tuple(
            sorted(row["id"] for row in plan["shared_dependency_groups"])
        )
        non_python = [
            group_id
            for group_id in group_ids
            if self.catalog_groups[group_id]["kind"] != "python"
        ]
        if non_python and not mixed:
            raise RootfsComponentReplacementError(
                f"rootfs selection includes a non-Python group: {non_python[0]}"
            )
        native_groups: list[Mapping[str, Any]] = []
        if mixed:
            required_groups = {
                group_id
                for component in resolved_components
                for group_id in component["shared_dependency_groups"]
            }
            if set(group_ids) != required_groups:
                raise RootfsComponentReplacementError(
                    "planned dependency groups differ from the full component closure"
                )
            for group_id in group_ids:
                catalog_group = self.catalog_groups[group_id]
                if (
                    catalog_group["target"]["qualification_status"] != "qualified"
                    or catalog_group["kind"] not in {"python", "system"}
                ):
                    raise RootfsComponentReplacementError(
                        f"mixed runtime dependency group is not qualified: {group_id}"
                    )
                if catalog_group["kind"] == "system":
                    native_groups.append(catalog_group)
            group_ids = tuple(
                group_id for group_id in group_ids
                if self.catalog_groups[group_id]["kind"] == "python"
            )
        graph_plan = self.graph.plan(group_ids)
        if graph_plan["execution_ready"] is not True:
            raise RootfsComponentReplacementError(
                "selected shared Python graph is not qualified"
            )
        constraints_lock = self._lock_identity(
            "shared-python.constraints",
            str(self.graph.config["assembly"]["constraints"]),
        )
        if (
            constraints_lock["sha256"]
            != self.graph.config["assembly"]["constraints_sha256"]
        ):
            raise RootfsComponentReplacementStale(
                "shared Python constraints changed after graph validation"
            )
        locks = [constraints_lock]
        group_locks: dict[str, dict[str, str]] = {}
        for group_id in group_ids:
            group = self.graph.groups.get(group_id)
            if group is None or group["qualification_status"] != "qualified":
                raise RootfsComponentReplacementError(
                    f"shared Python group is unavailable: {group_id}"
                )
            catalog_group = self.catalog_groups[group_id]
            catalog_target = catalog_group["target"]
            if (
                catalog_target["qualification_status"] != "qualified"
                or catalog_target["source"] != group["roots_lock"]
                or catalog_target["ref"] != f"sha256:{group['roots_lock_sha256']}"
            ):
                raise RootfsComponentReplacementError(
                    f"catalog and shared Python lock identity differ: {group_id}"
                )
            group_lock = self._lock_identity(group_id, str(group["roots_lock"]))
            if group_lock["sha256"] != group["roots_lock_sha256"]:
                raise RootfsComponentReplacementStale(
                    f"shared Python lock changed after graph validation: {group_id}"
                )
            locks.append(group_lock)
            group_locks[group_id] = group_lock

        rows: list[dict[str, Any]] = []
        for component in resolved_components:
            component_id = component["id"]
            if mixed and component["install_method"] not in _MIXED_ROOTFS_INSTALL_METHODS:
                rows.append(
                    {
                        "id": component_id,
                        "install_method": component["install_method"],
                        "target": dict(component["target"]),
                        "shared_dependency_groups": list(
                            component["shared_dependency_groups"]
                        ),
                        "runtime_root_group_id": None,
                        "runtime_root_requirement": None,
                    }
                )
                continue
            source = str(component["target"]["source"])
            candidates = []
            for group_id in component["shared_dependency_groups"]:
                group = self.graph.groups.get(group_id)
                if (
                    group is not None
                    and group_id in group_locks
                    and (
                        component_id in group["owners"]
                        if component["install_method"] == "python_bundle"
                        else tuple(group["owners"]) == (component_id,)
                    )
                    and group["roots_lock"] == source
                ):
                    candidates.append(group_id)
            if len(candidates) != 1:
                raise RootfsComponentReplacementError(
                    f"component runtime root is not represented by one narrow "
                    f"qualified graph group: {component_id}"
                )
            runtime_group_id = candidates[0]
            runtime_lock_path = self.repository_root.joinpath(
                *PurePosixPath(source).parts
            )
            target_version = component["target"]["version"]
            if component["install_method"] == "python_bundle":
                runtime_requirement = None
                if not target_version or component["target"]["ref"] != "sha256:" + group_locks[runtime_group_id]["sha256"]:
                    raise RootfsComponentReplacementError("Python bundle target differs from qualified root lock")
            else:
                runtime_requirement = _single_exact_requirement(runtime_lock_path)
                if (
                    target_version is None
                    or runtime_requirement.rsplit("==", 1)[1] != target_version
                ):
                    raise RootfsComponentReplacementError(
                        f"component runtime root differs from its qualified target: {component_id}"
                    )
            rows.append(
                {
                    "id": component_id,
                    "install_method": component["install_method"],
                    "target": dict(component["target"]),
                    "shared_dependency_groups": list(
                        component["shared_dependency_groups"]
                    ),
                    "runtime_root_group_id": runtime_group_id,
                    "runtime_root_requirement": runtime_requirement,
                }
            )

        review: dict[str, Any] = {
            "schema_version": (
                MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION
                if mixed else ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION
            ),
            "operation_id": operation_id,
            "catalog_fingerprint": self.state_authority.catalog_fingerprint,
            "state_revision": state["revision"],
            "state_change_token": state["change_token"],
            "selected_component_ids": list(selected),
            "resolved_component_ids": list(plan["resolved_components"]),
            "components": rows,
            "shared_python": {
                "selected_group_ids": list(group_ids),
                "plan_digest": graph_plan["plan_digest"],
                "constraints_sha256": graph_plan["constraints_sha256"],
                "activation": graph_plan["activation"],
                "exact_lock_hashes": locks,
                "execution_ready": graph_plan["execution_ready"],
                "executes_commands": False,
                "live_runtime_mutation": False,
                "automatic_download": False,
            },
            "expected_active_build_id": expected_active_build_id,
            "confirmation": dict(plan["confirmation"]),
            "selection_ready": graph_plan["execution_ready"]
            and not plan["confirmation"]["required"],
            "approval_required": True,
            "executes_commands": False,
            "automatic_execution": False,
            "live_python_mutation": False,
            "virtual_environment_created": False,
            "portable_envelope_built": False,
            "promotion_performed": False,
            "created_at_ns": created_at_ns,
            "review_sha256": "0" * 64,
        }
        if mixed:
            review["rootfs_component_ids"] = [
                component["id"] for component in resolved_components
                if component["install_method"] in _MIXED_ROOTFS_INSTALL_METHODS
            ]
            try:
                review["dependency_identities"] = collect_dependency_identities(
                    self.repository_root, resolved_components, native_groups
                )
            except (ValueError, OSError) as error:
                raise RootfsComponentReplacementStale(
                    "mixed runtime dependency source identities could not be validated"
                ) from error
        review["review_sha256"] = _review_digest(review)
        return validate_rootfs_component_replacement_review(review)

    def review(
        self,
        component_ids: Sequence[str],
        *,
        expected_active_build_id: str,
        operation_id: str,
        confirmed: bool,
        created_at_ns: int,
    ) -> dict[str, Any]:
        """Create an exact no-effect review; no directories are created."""

        return self._create_review(
            component_ids,
            expected_active_build_id=expected_active_build_id,
            operation_id=operation_id,
            confirmed=confirmed,
            created_at_ns=created_at_ns,
        )

    def _ensure_journal_root(self) -> None:
        _assert_no_link_ancestors(self.journal_root, "journal_root")
        self.journal_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.journal_root.lstat().st_mode
        if _is_link(self.journal_root) or stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise RootfsComponentReplacementError(
                "journal root must be a real directory"
            )

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._ensure_journal_root()
        lock_path = self.journal_root / "authority.lock"
        if lock_path.exists() or lock_path.is_symlink():
            mode = lock_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise RootfsComponentReplacementError("authority lock must be regular")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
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

    def _write_request(self, path: Path, request: Mapping[str, Any]) -> None:
        payload = _canonical(request, maximum=MAX_ROOTFS_COMPONENT_REQUEST_BYTES)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=self.journal_root
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                directory = os.open(self.journal_root, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)

    def review_dependencies(
        self,
        component_ids: Sequence[str],
        *,
        expected_active_build_id: str,
        operation_id: str,
        confirmed: bool,
        created_at_ns: int,
    ) -> dict[str, Any]:
        """Review mixed runtime intent without installing or executing anything."""

        return self._create_review(
            component_ids,
            expected_active_build_id=expected_active_build_id,
            operation_id=operation_id,
            confirmed=confirmed,
            created_at_ns=created_at_ns,
            mixed=True,
        )

    def review_expansion(
        self,
        additional_component_ids: Sequence[str],
        *,
        retained_component_ids: Sequence[str],
        expected_active_build_id: str,
        operation_id: str,
        confirmed: bool,
        created_at_ns: int,
    ) -> dict[str, Any]:
        """Review an explicit desired union; historical installs imply no intent."""
        additions = _component_ids(additional_component_ids, "additional_component_ids", allow_empty=True)
        retained = _component_ids(retained_component_ids, "retained_component_ids", allow_empty=True)
        return self.review_dependencies(
            sorted(set(additions) | set(retained)),
            expected_active_build_id=expected_active_build_id,
            operation_id=operation_id,
            confirmed=confirmed,
            created_at_ns=created_at_ns,
        )

    def review_catalog_transition(
        self,
        previous_catalog: Mapping[str, Any],
        *,
        expected_active_build_id: str,
        operation_id: str,
        created_at_ns: int,
    ) -> dict[str, Any]:
        """Review metadata adoption only; no installed rows or packages change."""
        return self._review_catalog_transition(
            previous_catalog, expected_active_build_id=expected_active_build_id,
            operation_id=operation_id, created_at_ns=created_at_ns, rootfs_upgrade=False,
        )

    def review_rootfs_catalog_upgrade(
        self, previous_catalog: Mapping[str, Any], *, expected_active_build_id: str,
        operation_id: str, created_at_ns: int,
    ) -> dict[str, Any]:
        """Review immutable-library target changes; commit requires a qualified image."""
        return self._review_catalog_transition(
            previous_catalog, expected_active_build_id=expected_active_build_id,
            operation_id=operation_id, created_at_ns=created_at_ns, rootfs_upgrade=True,
        )

    def _native_bindings(self, previous_catalog):
        from .native_installed_authority import native_catalog_bindings
        from .qualified_native_component import resolve_qualified_native_component_lock
        if self.native_install_root is None:
            raise RootfsComponentReplacementError("native catalog review requires its managed runtime root")
        return native_catalog_bindings(self.state_authority, previous_catalog, self.native_install_root,
            lock_resolver=self.native_lock_resolver or resolve_qualified_native_component_lock)

    def review_native_catalog_upgrade(self, previous_catalog, *, expected_active_build_id,
                                      operation_id, created_at_ns):
        return self._review_catalog_transition(previous_catalog,
            expected_active_build_id=expected_active_build_id, operation_id=operation_id,
            created_at_ns=created_at_ns, rootfs_upgrade=False, native_upgrade=True)

    def apply_native_catalog_upgrade(self, previous_catalog, reviewed, approval, *, observed_at_ns):
        return self._apply_catalog_transition(previous_catalog, reviewed, approval,
            observed_at_ns=observed_at_ns, native_upgrade=True)

    def _review_catalog_transition(
        self, previous_catalog: Mapping[str, Any], *, expected_active_build_id: str,
        operation_id: str, created_at_ns: int, rootfs_upgrade: bool, native_upgrade: bool = False,
    ) -> dict[str, Any]:
        _identifier(operation_id, "operation_id")
        _identifier(expected_active_build_id, "expected_active_build_id")
        _positive(created_at_ns, "created_at_ns")
        if self._active_build_id() != expected_active_build_id:
            raise RootfsComponentReplacementStale("active installed build differs from the reviewed expectation")
        review = {
            "schema_version": 1,
            "kind": "native_catalog_upgrade" if native_upgrade else ("rootfs_catalog_upgrade" if rootfs_upgrade else "catalog_transition"),
            "operation_id": operation_id,
            "expected_active_build_id": expected_active_build_id,
            "created_at_ns": created_at_ns,
            "transition": (
                self.state_authority.review_native_catalog_upgrade(previous_catalog, self._native_bindings(previous_catalog))
                if native_upgrade else (self.state_authority.review_rootfs_catalog_upgrade(previous_catalog)
                if rootfs_upgrade else self.state_authority.review_catalog_transition(previous_catalog))
            ),
            "executes_commands": False,
            "promotion_performed": False,
        }
        review["review_sha256"] = _review_digest(review)
        return review

    @staticmethod
    def _catalog_transition_review_value(reviewed: Mapping[str, Any]) -> dict[str, Any]:
        fields = frozenset({
            "schema_version", "kind", "operation_id", "expected_active_build_id",
            "created_at_ns", "transition", "executes_commands", "promotion_performed", "review_sha256",
        })
        review = dict(_strict_object(reviewed, fields, "catalog transition review"))
        if (
            type(review["schema_version"]) is not int or review["schema_version"] != 1
            or not isinstance(review["kind"], str)
            or review["kind"] not in {"catalog_transition", "rootfs_catalog_upgrade", "native_catalog_upgrade"}
            or review["executes_commands"] is not False
            or review["promotion_performed"] is not False
            or review["review_sha256"] != _review_digest(review)
        ):
            raise RootfsComponentReplacementError("catalog transition review is invalid")
        _identifier(review["operation_id"], "operation_id")
        _identifier(review["expected_active_build_id"], "expected_active_build_id")
        _positive(review["created_at_ns"], "created_at_ns")
        return review

    def apply_catalog_transition(
        self,
        previous_catalog: Mapping[str, Any],
        reviewed: Mapping[str, Any],
        approval: RootfsComponentReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        """Persist an approved transition intent, then CAS only catalog metadata."""
        return self._apply_catalog_transition(
            previous_catalog, reviewed, approval, observed_at_ns=observed_at_ns,
        )

    def apply_rootfs_catalog_upgrade(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any],
        approval: RootfsComponentReplacementApproval, *, lifecycle: Any,
        build_request: Mapping[str, Any], build_receipt: Mapping[str, Any],
        qualification_evidence: Mapping[str, Any], observed_at_ns: int,
        local_candidate_root: str | Path | None = None,
    ) -> dict[str, Any]:
        """Adopt library targets only for an exact independently qualified replacement.

        Installed rows retain their old identities until the existing runtime
        reconciliation proves the activated image. Guardian recovery remains
        able to restore the complete preceding catalog envelope.
        """
        from .rootfs_component_lifecycle import RootfsComponentLifecycleAuthority

        review = self._catalog_transition_review_value(reviewed)
        if review["kind"] != "rootfs_catalog_upgrade":
            raise RootfsComponentReplacementError("a rootfs catalog upgrade review is required")
        _positive(observed_at_ns, "observed_at_ns")
        if self._active_build_id() != review["expected_active_build_id"]:
            raise RootfsComponentReplacementStale("active installed build changed after catalog review")
        if not isinstance(lifecycle, RootfsComponentLifecycleAuthority) or lifecycle.state_authority is not self.state_authority:
            raise RootfsComponentReplacementError("catalog upgrade requires its own rootfs lifecycle authority")
        if not isinstance(approval, RootfsComponentReplacementApproval):
            raise TypeError("approval must be RootfsComponentReplacementApproval")
        if approval.review_sha256 != review["review_sha256"] or not approval.granted_at_ns <= observed_at_ns < approval.expires_at_ns:
            raise RootfsComponentReplacementError("approval does not bind an active catalog upgrade")
        updated_at = datetime.fromtimestamp(approval.granted_at_ns // 1_000_000_000, timezone.utc).isoformat(timespec="seconds")
        prospective = self.state_authority.prospective_rootfs_catalog_upgrade(
            previous_catalog, review["transition"], updated_at=updated_at,
        )
        prospective["components"].update(self.state_authority.built_in_component_entries)
        component = build_request.get("component_request", {})
        if (
            component.get("catalog_fingerprint") != prospective["catalog_fingerprint"]
            or component.get("state_revision") != prospective["revision"]
            or component.get("state_change_token") != self.state_authority._change_token(prospective)
            or component.get("expected_active_build_id") != review["expected_active_build_id"]
        ):
            raise RootfsComponentReplacementStale("qualified build request differs from prospective catalog state")
        changed = review["transition"]["rootfs_upgrade"]
        if (
            not set(changed["components"]) <= set(component.get("resolved_component_ids", []))
            or not set(changed["shared_dependency_groups"]) <= set(component.get("shared_python_group_ids", []))
        ):
            raise RootfsComponentReplacementError("qualified replacement does not cover changed installed libraries")
        request, receipt, evidence = lifecycle.review_qualification(
            build_request, build_receipt, qualification_evidence, local_candidate_root=local_candidate_root,
        )
        binding = {
            "build_request_sha256": request["request_sha256"],
            "build_receipt_sha256": receipt["receipt_sha256"],
            "qualification_evidence_sha256": evidence["evidence_sha256"],
            "candidate_build_id": receipt["candidate_build_id"],
        }
        return self._apply_catalog_transition(
            previous_catalog, review, approval, observed_at_ns=observed_at_ns,
            rootfs_upgrade=True, qualification_binding=binding,
        )

    def _apply_catalog_transition(
        self, previous_catalog: Mapping[str, Any], reviewed: Mapping[str, Any],
        approval: RootfsComponentReplacementApproval, *, observed_at_ns: int,
        rootfs_upgrade: bool = False, qualification_binding: Mapping[str, str] | None = None,
        native_upgrade: bool = False,
    ) -> dict[str, Any]:
        review = self._catalog_transition_review_value(reviewed)
        expected_kind = "native_catalog_upgrade" if native_upgrade else ("rootfs_catalog_upgrade" if rootfs_upgrade else "catalog_transition")
        if (native_upgrade and rootfs_upgrade) or review["kind"] != expected_kind:
            raise RootfsComponentReplacementError("installed library changes require a qualified rootfs or exact native catalog upgrade")
        if rootfs_upgrade and qualification_binding is None:
            raise RootfsComponentReplacementError("catalog upgrade is missing qualified replacement identity")
        _positive(observed_at_ns, "observed_at_ns")
        if not isinstance(approval, RootfsComponentReplacementApproval):
            raise TypeError("approval must be RootfsComponentReplacementApproval")
        if approval.review_sha256 != review["review_sha256"]:
            raise RootfsComponentReplacementError("approval does not bind the exact catalog transition")
        if not approval.granted_at_ns <= observed_at_ns < approval.expires_at_ns:
            raise RootfsComponentReplacementError("catalog transition approval is not active")
        if self._active_build_id() != review["expected_active_build_id"]:
            raise RootfsComponentReplacementStale("active installed build changed after catalog review")
        # The immutable intent does not assert that state committed. Retrying it
        # after interruption rechecks the exact state under its own process lock.
        receipt = {"review": review, "approval": approval.as_dict(), "state_commit": "not_asserted"}
        token = hashlib.sha256(review["operation_id"].encode("utf-8")).hexdigest()
        path = self.journal_root / f"{token}.json"
        abort_path = self.journal_root / f"{token}.catalog-abort.json"
        updated_at = datetime.fromtimestamp(approval.granted_at_ns // 1_000_000_000, timezone.utc).isoformat(timespec="seconds")
        with self._thread_lock, self._process_lock():
            if abort_path.exists() or _is_link(abort_path):
                raise RootfsComponentReplacementConflict("catalog transition was aborted")
            if rootfs_upgrade:
                binding_path = self.journal_root / f"{token}.catalog-qualification.json"
                if binding_path.exists() or _is_link(binding_path):
                    if _is_link(binding_path) or not binding_path.is_file():
                        raise RootfsComponentReplacementConflict("catalog qualification journal is unsafe")
                    if loads_bounded_json(read_bounded_bytes(binding_path, max_bytes=4096), max_bytes=4096) != dict(qualification_binding):
                        raise RootfsComponentReplacementConflict("catalog upgrade belongs to another qualified image")
                else:
                    self._write_request(binding_path, dict(qualification_binding))
            if path.exists():
                if _is_link(path) or not path.is_file():
                    raise RootfsComponentReplacementConflict("catalog transition journal is unsafe")
                existing = loads_bounded_json(
                    read_bounded_bytes(path, max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES),
                    max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES,
                )
                if existing != receipt:
                    raise RootfsComponentReplacementConflict("operation identity already belongs to another request")
            else:
                # Revalidate before recording a fresh intent. The state CAS below
                # remains authoritative if another writer wins afterward.
                current = self._review_catalog_transition(
                    previous_catalog,
                    expected_active_build_id=review["expected_active_build_id"],
                    operation_id=review["operation_id"],
                    created_at_ns=review["created_at_ns"],
                    rootfs_upgrade=rootfs_upgrade, native_upgrade=native_upgrade,
                )
                if current != review:
                    raise RootfsComponentReplacementStale("component state changed after catalog review")
                self._write_request(path, receipt)
            arguments = {
                "updated_at": updated_at,
                "recovery_build_id": review["expected_active_build_id"],
                "recovery_review_sha256": review["review_sha256"],
            }
            if native_upgrade:
                bindings = self._native_bindings(previous_catalog)
                if bindings != review["transition"].get("native_upgrade"):
                    raise RootfsComponentReplacementStale("native target proofs changed after review")
                result = self.state_authority._apply_catalog_transition(
                    previous_catalog, review["transition"], native_bindings=bindings, **arguments,
                )
            elif rootfs_upgrade:
                result = self.state_authority._apply_catalog_transition(
                    previous_catalog, review["transition"], rootfs_upgrade=True, **arguments,
                )
            else:
                result = self.state_authority.apply_catalog_transition(
                    previous_catalog, review["transition"], **arguments,
                )
        return {**result, "review_sha256": review["review_sha256"], "executes_commands": False, "promotion_performed": False}

    def abort_catalog_transition(
        self,
        previous_catalog: Mapping[str, Any],
        reviewed: Mapping[str, Any],
        approval: RootfsComponentReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        """Cancel an issued metadata transition before candidate runtime effects.

        The original approval may have expired; recovery still requires its exact
        durable intent, unchanged active generation and exact component-state CAS.
        A durable abort intent prevents replay from applying the old review again.
        """
        review = self._catalog_transition_review_value(reviewed)
        _positive(observed_at_ns, "observed_at_ns")
        if not isinstance(approval, RootfsComponentReplacementApproval):
            raise TypeError("approval must be RootfsComponentReplacementApproval")
        if approval.review_sha256 != review["review_sha256"]:
            raise RootfsComponentReplacementError("approval does not bind the exact catalog transition")
        if observed_at_ns < approval.granted_at_ns:
            raise RootfsComponentReplacementError("catalog abort predates approval")
        receipt = {"review": review, "approval": approval.as_dict(), "state_commit": "not_asserted"}
        token = hashlib.sha256(review["operation_id"].encode("utf-8")).hexdigest()
        path = self.journal_root / f"{token}.json"
        abort_path = self.journal_root / f"{token}.catalog-abort.json"
        abort = {"kind": "catalog_transition_abort", "intent": receipt, "state_commit": "not_asserted"}
        updated_at = datetime.fromtimestamp(approval.granted_at_ns // 1_000_000_000, timezone.utc).isoformat(timespec="seconds")
        with self._thread_lock, self._process_lock():
            if self._active_build_id() != review["expected_active_build_id"]:
                raise RootfsComponentReplacementStale("active installed build changed after catalog review")
            if _is_link(path) or not path.is_file():
                raise RootfsComponentReplacementConflict("catalog transition intent is unavailable")
            existing = loads_bounded_json(
                read_bounded_bytes(path, max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES),
                max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES,
            )
            if existing != receipt:
                raise RootfsComponentReplacementConflict("catalog abort differs from issued transition")
            if abort_path.exists() or _is_link(abort_path):
                if _is_link(abort_path) or not abort_path.is_file():
                    raise RootfsComponentReplacementConflict("catalog abort journal is unsafe")
                existing_abort = loads_bounded_json(
                    read_bounded_bytes(abort_path, max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES),
                    max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES,
                )
                if existing_abort != abort:
                    raise RootfsComponentReplacementConflict("catalog abort identity differs")
            else:
                self._write_request(abort_path, abort)
            result = self.state_authority.revert_catalog_transition(
                previous_catalog, review["transition"], updated_at=updated_at
            )
        return {**result, "review_sha256": review["review_sha256"], "executes_commands": False, "promotion_performed": False}

    def prepare(
        self,
        reviewed: Mapping[str, Any],
        approval: RootfsComponentReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        """Authorize one path-free host build request; execute and promote nothing."""

        review = validate_rootfs_component_replacement_review(reviewed)
        if not isinstance(approval, RootfsComponentReplacementApproval):
            raise TypeError("approval must be RootfsComponentReplacementApproval")
        _positive(observed_at_ns, "observed_at_ns")
        if review["selection_ready"] is not True:
            raise RootfsComponentReplacementError(
                "rootfs component selection still requires confirmation"
            )
        if approval.review_sha256 != review["review_sha256"]:
            raise RootfsComponentReplacementError(
                "approval does not bind the exact rootfs review"
            )
        if not approval.granted_at_ns <= observed_at_ns < approval.expires_at_ns:
            raise RootfsComponentReplacementError(
                "rootfs review approval is not active"
            )
        current = self._create_review(
            review["selected_component_ids"],
            expected_active_build_id=review["expected_active_build_id"],
            operation_id=review["operation_id"],
            confirmed=review["confirmation"]["confirmed"],
            created_at_ns=review["created_at_ns"],
            mixed=(
                review["schema_version"]
                == MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION
            ),
        )
        if current["review_sha256"] != review["review_sha256"]:
            raise RootfsComponentReplacementStale(
                "component or dependency state changed after rootfs review"
            )
        request: dict[str, Any] = {
            "schema_version": review["schema_version"],
            "request_id": "rootfs-component-" + review["review_sha256"][:32],
            "operation_id": review["operation_id"],
            "review_sha256": review["review_sha256"],
            "catalog_fingerprint": review["catalog_fingerprint"],
            "state_revision": review["state_revision"],
            "state_change_token": review["state_change_token"],
            "selected_component_ids": list(review["selected_component_ids"]),
            "resolved_component_ids": list(review["resolved_component_ids"]),
            "shared_python_group_ids": list(
                review["shared_python"]["selected_group_ids"]
            ),
            "shared_python_plan_digest": review["shared_python"]["plan_digest"],
            "exact_lock_hashes": list(review["shared_python"]["exact_lock_hashes"]),
            "expected_active_build_id": review["expected_active_build_id"],
            "approval": approval.as_dict(),
            "authorized_at_ns": approval.granted_at_ns,
            "executes_commands": False,
            "portable_envelope_built": False,
            "replacement_prepared": False,
            "promotion_performed": False,
        }
        if review["schema_version"] == MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION:
            request["rootfs_component_ids"] = list(review["rootfs_component_ids"])
            request["dependency_identities"] = [
                dict(identity) for identity in review["dependency_identities"]
            ]
        request = validate_rootfs_component_replacement_request(request)
        request_sha256 = hashlib.sha256(
            _canonical(request, maximum=MAX_ROOTFS_COMPONENT_REQUEST_BYTES)
        ).hexdigest()
        token = hashlib.sha256(review["operation_id"].encode("utf-8")).hexdigest()
        path = self.journal_root / f"{token}.json"
        with self._thread_lock:
            with self._process_lock():
                if path.exists():
                    if path.is_symlink() or not path.is_file():
                        raise RootfsComponentReplacementConflict(
                            "rootfs operation journal is unsafe"
                        )
                    existing = loads_bounded_json(
                        read_bounded_bytes(
                            path, max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES
                        ),
                        max_bytes=MAX_ROOTFS_COMPONENT_REQUEST_BYTES,
                    )
                    if not isinstance(existing, Mapping) or dict(existing) != request:
                        raise RootfsComponentReplacementConflict(
                            "operation identity already belongs to another rootfs request"
                        )
                    replayed = True
                else:
                    self._write_request(path, request)
                    replayed = False
        return {
            "request": request,
            "request_sha256": request_sha256,
            "request_id": request["request_id"],
            "replayed": replayed,
            "executes_commands": False,
            "portable_envelope_built": False,
            "replacement_prepared": False,
            "promotion_performed": False,
        }


__all__ = [
    "MAX_ROOTFS_COMPONENT_REQUEST_BYTES",
    "MAX_ROOTFS_COMPONENT_REVIEW_BYTES",
    "MIXED_ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION",
    "ROOTFS_COMPONENT_REPLACEMENT_SCHEMA_VERSION",
    "RootfsComponentReplacementApproval",
    "RootfsComponentReplacementAuthority",
    "RootfsComponentReplacementConflict",
    "RootfsComponentReplacementError",
    "RootfsComponentReplacementStale",
    "validate_rootfs_component_replacement_request",
    "validate_rootfs_component_replacement_review",
]
