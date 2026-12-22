"""Fail-closed composition for optional immutable-rootfs component changes.

The authority joins already reviewed component intent to one fixed portable
builder contract, independently qualified envelope evidence, the existing
native-guardian replacement authority, and post-activation state
reconciliation.  It never runs a command, installs into the live Python,
switches product files, or treats a host-side file switch as runtime proof.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterator

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .installed_product_replacement import (
    INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION,
    InstalledProductManifest,
    InstalledProductRecoveryHandoff,
    InstalledProductReplacementApproval,
    InstalledProductReplacementAuthority,
    InstalledProductReplacementRequest,
    PreparedInstalledProductReplacement,
    inspect_installed_product_manifest,
    load_installed_product_replacement_request,
)
from .mixed_rootfs_runtime import (
    observe_mixed_runtime_dependencies,
    validate_mixed_dependency_observation,
    verify_mixed_dependency_requirements,
)
from .optional_components import OptionalComponentStateAuthority
from .rootfs_component_replacement import (
    MAX_ROOTFS_COMPONENT_REQUEST_BYTES,
    validate_rootfs_component_replacement_request,
)
from .shared_dependency_graph import SharedPythonGraph


ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION = 1
MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION = 2
PORTABLE_ROOTFS_BUILDER_ID = "agent-rocko.portable-rootfs-builder/1"
PORTABLE_ROOTFS_BUILDER_ENTRYPOINT = "packaging/build-portable.ps1"
ROOTFS_COMPONENT_QUALIFIER_ID = "agent-rocko.rootfs-component-qualifier/1"
IMMUTABLE_ROOTFS_RUNTIME_PROVER_ID = "agent-rocko.immutable-rootfs-runtime/1"
IMMUTABLE_BUILD_REQUEST_PATH = (
    "/usr/local/share/agent-rocko/rootfs-component-build-request.json"
)
IMMUTABLE_GRAPH_RECEIPT_PATH = (
    "/usr/local/share/agent-rocko/shared-python-graph-build.json"
)
STAGED_BUILD_REQUEST_NAME = "rootfs-component-build-request.json"
STAGED_GRAPH_RECEIPT_NAME = "rootfs-component-graph-receipt.json"
MAX_ROOTFS_LIFECYCLE_JSON_BYTES = 1024 * 1024
MAX_ROOTFS_ARTIFACT_MANIFEST_BYTES = 256 * 1024

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_BUILD_ID = re.compile(r"\Abuild-([0-9a-f]{64})\Z")
_LOCK_FIELDS = frozenset({"owner_id", "relative_path", "sha256"})
_BUILD_REQUEST_FIELDS = frozenset(
    {
        "schema_version",
        "request_id",
        "builder_id",
        "builder_entrypoint",
        "component_request",
        "component_request_sha256",
        "shared_python_group_ids",
        "shared_python_plan_digest",
        "exact_lock_hashes",
        "expected_active_build_id",
        "immutable_request_path",
        "immutable_graph_receipt_path",
        "stage_only",
        "accepts_command_text",
        "live_python_mutation",
        "virtual_environment_created",
        "portable_envelope_built",
        "promotion_performed",
        "request_sha256",
    }
)
_BUILD_RECEIPT_FIELDS = frozenset(
    {
        "schema_version",
        "receipt_id",
        "builder_id",
        "build_request_sha256",
        "component_request_sha256",
        "candidate_root",
        "candidate_build_id",
        "rootfs_sha256",
        "artifact_manifest_sha256",
        "immutable_request_sha256",
        "immutable_graph_receipt_sha256",
        "candidate_manifest",
        "candidate_manifest_sha256",
        "fixed_builder_invocation",
        "arbitrary_command_text_accepted",
        "live_python_mutation",
        "virtual_environment_created",
        "portable_envelope_built",
        "promotion_performed",
        "built_at_ns",
        "receipt_sha256",
    }
)
_QUALIFICATION_FIELDS = frozenset(
    {
        "schema_version",
        "evidence_id",
        "qualifier_id",
        "builder_id",
        "build_receipt_sha256",
        "build_request_sha256",
        "component_request_sha256",
        "candidate_manifest_sha256",
        "candidate_build_id",
        "rootfs_sha256",
        "artifact_manifest_sha256",
        "immutable_request_sha256",
        "immutable_graph_receipt_sha256",
        "selected_component_ids",
        "resolved_component_ids",
        "shared_python_group_ids",
        "shared_python_plan_digest",
        "exact_lock_hashes",
        "python",
        "checks",
        "status",
        "qualified_at_ns",
        "evidence_sha256",
    }
)
_PYTHON_EVIDENCE_FIELDS = frozenset(
    {"version", "executable", "direct", "virtual_environment_active"}
)
_QUALIFICATION_CHECK_FIELDS = frozenset(
    {
        "fresh_portable",
        "relocated_runtime",
        "pip_check",
        "graph_environment",
        "immutable_request",
        "immutable_graph_receipt",
        "owned_cleanup",
    }
)
_ARTIFACT_LIFECYCLE_FIELDS = frozenset(
    {
        "schema_version",
        "builder_id",
        "build_request_sha256",
        "component_request_sha256",
        "selected_component_ids",
        "resolved_component_ids",
        "shared_python_group_ids",
        "shared_python_plan_digest",
        "exact_lock_hashes",
        "immutable_request_path",
        "immutable_request_sha256",
        "immutable_graph_receipt_path",
        "immutable_graph_receipt_sha256",
    }
)
_QUALIFIED_RECORD_FIELDS = frozenset(
    {
        "schema_version",
        "candidate_build_id",
        "rootfs_sha256",
        "candidate_manifest_sha256",
        "artifact_manifest_sha256",
        "immutable_request_sha256",
        "immutable_graph_receipt_sha256",
        "build_request",
        "build_request_sha256",
        "build_receipt",
        "build_receipt_sha256",
        "qualification_evidence",
        "qualification_evidence_sha256",
        "registered_at_ns",
        "record_sha256",
    }
)
_ACTIVE_PROJECTION_FIELDS = frozenset(
    {
        "schema_version",
        "active_build_id",
        "rootfs_sha256",
        "build_request_sha256",
        "qualification_evidence_sha256",
        "component_state_revision",
        "reconciled_at_ns",
    }
)


class RootfsComponentLifecycleError(RuntimeError):
    """The immutable-rootfs lifecycle could not prove a safe transition."""


class RootfsComponentLifecycleConflict(RootfsComponentLifecycleError):
    """Durable or observed lifecycle state belongs to different input."""


class RootfsComponentLifecycleStale(RootfsComponentLifecycleError):
    """An active build, catalog, lock, or component state changed."""


def _canonical(value: Any, *, maximum: int = MAX_ROOTFS_LIFECYCLE_JSON_BYTES) -> bytes:
    try:
        payload = json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise RootfsComponentLifecycleError(
            "rootfs lifecycle value is not bounded JSON"
        ) from error
    if not 1 <= len(payload) <= maximum:
        raise RootfsComponentLifecycleError("rootfs lifecycle JSON exceeds its bound")
    return payload


def _digest(value: Mapping[str, Any], *, digest_field: str) -> str:
    payload = {key: item for key, item in value.items() if key != digest_field}
    return hashlib.sha256(_canonical(payload)).hexdigest()


def _mapping(value: Any, fields: frozenset[str], label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f"{label} has an invalid shape")
    return value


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


def _ids(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(_identifier(item, field) for item in value)
    if len(result) > 128 or len(result) != len(set(result)):
        raise ValueError(f"{field} is outside its bound or contains duplicates")
    return result


def _locks(value: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 128:
        raise ValueError("exact_lock_hashes must be a bounded array")
    rows: list[dict[str, str]] = []
    owners: set[str] = set()
    for index, raw in enumerate(value):
        lock = _mapping(raw, _LOCK_FIELDS, f"lock {index}")
        owner_id = _identifier(lock["owner_id"], f"lock {index} owner_id")
        if owner_id in owners:
            raise ValueError("exact_lock_hashes contains a duplicate owner")
        owners.add(owner_id)
        path = PurePosixPath(lock["relative_path"])
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise ValueError("exact lock path is unsafe")
        rows.append(
            {
                "owner_id": owner_id,
                "relative_path": path.as_posix(),
                "sha256": _sha256(lock["sha256"], f"lock {index} sha256"),
            }
        )
    return tuple(rows)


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


def _real_file_under(root: Path, relative_path: str, label: str) -> Path:
    relative = PurePosixPath(relative_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise RootfsComponentLifecycleError(f"{label} path is unsafe")
    resolved_root = root.resolve(strict=True)
    current = root
    for part in relative.parts:
        current = current / part
        if _is_link(current):
            raise RootfsComponentLifecycleError(f"{label} cannot be a link or junction")
    if not current.is_file():
        raise RootfsComponentLifecycleError(f"{label} is unavailable")
    resolved = current.resolve(strict=True)
    if resolved_root not in resolved.parents:
        raise RootfsComponentLifecycleError(f"{label} escaped its root")
    return current


def _request_sha256(component_request: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        _canonical(component_request, maximum=MAX_ROOTFS_COMPONENT_REQUEST_BYTES)
    ).hexdigest()


def create_portable_rootfs_build_request(
    component_request: Mapping[str, Any],
) -> dict[str, Any]:
    """Create the deterministic, command-free input for the fixed host builder."""

    component = validate_rootfs_component_replacement_request(component_request)
    component_sha256 = _request_sha256(component)
    request: dict[str, Any] = {
        "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
        "request_id": "portable-rootfs-" + component_sha256[:32],
        "builder_id": PORTABLE_ROOTFS_BUILDER_ID,
        "builder_entrypoint": PORTABLE_ROOTFS_BUILDER_ENTRYPOINT,
        "component_request": component,
        "component_request_sha256": component_sha256,
        "shared_python_group_ids": list(component["shared_python_group_ids"]),
        "shared_python_plan_digest": component["shared_python_plan_digest"],
        "exact_lock_hashes": list(component["exact_lock_hashes"]),
        "expected_active_build_id": component["expected_active_build_id"],
        "immutable_request_path": IMMUTABLE_BUILD_REQUEST_PATH,
        "immutable_graph_receipt_path": IMMUTABLE_GRAPH_RECEIPT_PATH,
        "stage_only": False,
        "accepts_command_text": False,
        "live_python_mutation": False,
        "virtual_environment_created": False,
        "portable_envelope_built": False,
        "promotion_performed": False,
        "request_sha256": "0" * 64,
    }
    request["request_sha256"] = _digest(request, digest_field="request_sha256")
    return validate_portable_rootfs_build_request(request)


def validate_portable_rootfs_build_request(value: Any) -> dict[str, Any]:
    """Validate and detach one fixed portable builder request."""

    request = _mapping(value, _BUILD_REQUEST_FIELDS, "portable rootfs build request")
    if (
        type(request["schema_version"]) is not int
        or request["schema_version"] != ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION
    ):
        raise ValueError("portable rootfs build request version is unsupported")
    component = validate_rootfs_component_replacement_request(
        request["component_request"]
    )
    component_sha256 = _request_sha256(component)
    if request["component_request_sha256"] != component_sha256:
        raise ValueError("build request component digest differs")
    if request["request_id"] != "portable-rootfs-" + component_sha256[:32]:
        raise ValueError("build request identity differs from component request")
    if request["builder_id"] != PORTABLE_ROOTFS_BUILDER_ID:
        raise ValueError("portable rootfs builder identity is unsupported")
    if request["builder_entrypoint"] != PORTABLE_ROOTFS_BUILDER_ENTRYPOINT:
        raise ValueError("portable rootfs builder entrypoint is unsupported")
    groups = _ids(request["shared_python_group_ids"], "shared_python_group_ids")
    if groups != tuple(component["shared_python_group_ids"]):
        raise ValueError("build request groups differ from approved component request")
    if request["shared_python_plan_digest"] != component["shared_python_plan_digest"]:
        raise ValueError("build request graph digest differs from approved request")
    locks = _locks(request["exact_lock_hashes"])
    if list(locks) != component["exact_lock_hashes"]:
        raise ValueError("build request locks differ from approved component request")
    if request["expected_active_build_id"] != component["expected_active_build_id"]:
        raise ValueError("build request active build differs from approved request")
    if request["immutable_request_path"] != IMMUTABLE_BUILD_REQUEST_PATH:
        raise ValueError("immutable request path is unsupported")
    if request["immutable_graph_receipt_path"] != IMMUTABLE_GRAPH_RECEIPT_PATH:
        raise ValueError("immutable graph receipt path is unsupported")
    for field in (
        "stage_only",
        "accepts_command_text",
        "live_python_mutation",
        "virtual_environment_created",
        "portable_envelope_built",
        "promotion_performed",
    ):
        if request[field] is not False:
            raise ValueError(f"build request {field} must remain false")
    expected_digest = _digest(request, digest_field="request_sha256")
    if _sha256(request["request_sha256"], "request_sha256") != expected_digest:
        raise ValueError("portable rootfs build request digest differs")
    return json.loads(_canonical(request))


def validate_portable_rootfs_build_receipt(value: Any) -> dict[str, Any]:
    """Validate the fixed builder's claimed receipt without trusting its files yet."""

    receipt = _mapping(value, _BUILD_RECEIPT_FIELDS, "portable rootfs build receipt")
    if (
        type(receipt["schema_version"]) is not int
        or receipt["schema_version"] != ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION
    ):
        raise ValueError("portable rootfs build receipt version is unsupported")
    _identifier(receipt["receipt_id"], "receipt_id")
    if receipt["builder_id"] != PORTABLE_ROOTFS_BUILDER_ID:
        raise ValueError("portable rootfs build receipt names another builder")
    _sha256(receipt["build_request_sha256"], "build_request_sha256")
    _sha256(receipt["component_request_sha256"], "component_request_sha256")
    candidate_root = receipt["candidate_root"]
    if not isinstance(candidate_root, str) or not (
        Path(candidate_root).is_absolute()
        or PureWindowsPath(candidate_root).is_absolute()
    ):
        raise ValueError("candidate_root must be an absolute path")
    candidate_build_id = _identifier(receipt["candidate_build_id"], "candidate_build_id")
    match = _BUILD_ID.fullmatch(candidate_build_id)
    rootfs_sha256 = _sha256(receipt["rootfs_sha256"], "rootfs_sha256")
    if match is None or match.group(1) != rootfs_sha256:
        raise ValueError("candidate build identity differs from its rootfs SHA-256")
    _sha256(receipt["artifact_manifest_sha256"], "artifact_manifest_sha256")
    _sha256(receipt["immutable_request_sha256"], "immutable_request_sha256")
    _sha256(
        receipt["immutable_graph_receipt_sha256"],
        "immutable_graph_receipt_sha256",
    )
    manifest = InstalledProductManifest.from_dict(receipt["candidate_manifest"])
    if manifest.build_id != candidate_build_id:
        raise ValueError("candidate manifest build differs from receipt")
    if receipt["candidate_manifest_sha256"] != manifest.sha256():
        raise ValueError("candidate manifest digest differs")
    for field, expected in {
        "fixed_builder_invocation": True,
        "arbitrary_command_text_accepted": False,
        "live_python_mutation": False,
        "virtual_environment_created": False,
        "portable_envelope_built": True,
        "promotion_performed": False,
    }.items():
        if receipt[field] is not expected:
            raise ValueError(f"build receipt {field} has an invalid claim")
    _positive(receipt["built_at_ns"], "built_at_ns")
    expected_digest = _digest(receipt, digest_field="receipt_sha256")
    if _sha256(receipt["receipt_sha256"], "receipt_sha256") != expected_digest:
        raise ValueError("portable rootfs build receipt digest differs")
    return json.loads(_canonical(receipt))


def _expected_artifact_lifecycle(
    request: Mapping[str, Any],
    request_file_sha256: str,
    graph_receipt_sha256: str,
) -> dict[str, Any]:
    component = request["component_request"]
    return {
        "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
        "builder_id": PORTABLE_ROOTFS_BUILDER_ID,
        "build_request_sha256": request["request_sha256"],
        "component_request_sha256": request["component_request_sha256"],
        "selected_component_ids": list(component["selected_component_ids"]),
        "resolved_component_ids": list(component["resolved_component_ids"]),
        "shared_python_group_ids": list(component["shared_python_group_ids"]),
        "shared_python_plan_digest": component["shared_python_plan_digest"],
        "exact_lock_hashes": list(component["exact_lock_hashes"]),
        "immutable_request_path": IMMUTABLE_BUILD_REQUEST_PATH,
        "immutable_request_sha256": request_file_sha256,
        "immutable_graph_receipt_path": IMMUTABLE_GRAPH_RECEIPT_PATH,
        "immutable_graph_receipt_sha256": graph_receipt_sha256,
    }


def create_portable_rootfs_build_receipt(
    build_request: Mapping[str, Any],
    *,
    candidate_root: str | Path,
    receipt_candidate_root: str | None = None,
    built_at_ns: int,
) -> dict[str, Any]:
    """Issue the fixed builder receipt after hashing its completed candidate."""

    request = validate_portable_rootfs_build_request(build_request)
    root = Path(os.path.abspath(os.fspath(candidate_root)))
    if _is_link(root) or not root.is_dir():
        raise RootfsComponentLifecycleError(
            "portable candidate root must be a real directory"
        )
    receipt_root = str(root) if receipt_candidate_root is None else receipt_candidate_root
    if not isinstance(receipt_root, str) or not (
        Path(receipt_root).is_absolute()
        or PureWindowsPath(receipt_root).is_absolute()
    ):
        raise RootfsComponentLifecycleError(
            "receipt candidate root must be an absolute host path"
        )
    staged_request = _real_file_under(
        root, STAGED_BUILD_REQUEST_NAME, "staged build request"
    )
    staged_value = loads_bounded_json(
        read_bounded_bytes(staged_request, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
        max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
    )
    if validate_portable_rootfs_build_request(staged_value) != request:
        raise RootfsComponentLifecycleConflict(
            "staged build request differs from fixed builder input"
        )
    request_file_sha256 = _file_sha256(staged_request)
    graph_receipt_path = _real_file_under(
        root, STAGED_GRAPH_RECEIPT_NAME, "staged graph receipt"
    )
    graph_receipt_sha256 = _file_sha256(graph_receipt_path)
    artifact_path = _real_file_under(
        root, "artifact-manifest.json", "artifact manifest"
    )
    artifact_sha256 = _file_sha256(artifact_path)
    artifact = loads_bounded_json(
        read_bounded_bytes(
            artifact_path, max_bytes=MAX_ROOTFS_ARTIFACT_MANIFEST_BYTES
        ),
        max_bytes=MAX_ROOTFS_ARTIFACT_MANIFEST_BYTES,
    )
    if not isinstance(artifact, Mapping):
        raise RootfsComponentLifecycleError("artifact manifest must be an object")
    claimed_rootfs_sha256 = _sha256(str(artifact.get("rootfs_sha256", "")).lower(), "rootfs_sha256")
    candidate_build_id = "build-" + claimed_rootfs_sha256
    # Hash each envelope file once, then use the image identity from that same
    # observed manifest. Independent qualification still hashes it separately.
    manifest = inspect_installed_product_manifest(root, build_id=candidate_build_id)
    rootfs_sha256 = next(item.sha256 for item in manifest.files if item.relative_path == "linux/rootfs.tar.gz")
    if (
        artifact.get("product") != "agent-rocko"
        or str(artifact.get("rootfs_sha256", "")).lower() != rootfs_sha256
        or artifact.get("rootfs_component_lifecycle")
        != _expected_artifact_lifecycle(
            request,
            request_file_sha256,
            graph_receipt_sha256,
        )
    ):
        raise RootfsComponentLifecycleConflict(
            "artifact manifest does not bind the exact rootfs lifecycle"
        )
    receipt: dict[str, Any] = {
        "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
        "receipt_id": "portable-rootfs-receipt-" + rootfs_sha256[:32],
        "builder_id": PORTABLE_ROOTFS_BUILDER_ID,
        "build_request_sha256": request["request_sha256"],
        "component_request_sha256": request["component_request_sha256"],
        "candidate_root": receipt_root,
        "candidate_build_id": candidate_build_id,
        "rootfs_sha256": rootfs_sha256,
        "artifact_manifest_sha256": artifact_sha256,
        "immutable_request_sha256": request_file_sha256,
        "immutable_graph_receipt_sha256": graph_receipt_sha256,
        "candidate_manifest": manifest.as_dict(),
        "candidate_manifest_sha256": manifest.sha256(),
        "fixed_builder_invocation": True,
        "arbitrary_command_text_accepted": False,
        "live_python_mutation": False,
        "virtual_environment_created": False,
        "portable_envelope_built": True,
        "promotion_performed": False,
        "built_at_ns": _positive(built_at_ns, "built_at_ns"),
        "receipt_sha256": "0" * 64,
    }
    receipt["receipt_sha256"] = _digest(receipt, digest_field="receipt_sha256")
    return validate_portable_rootfs_build_receipt(receipt)


def validate_rootfs_component_qualification_evidence(value: Any) -> dict[str, Any]:
    """Validate independently produced, exact candidate qualification evidence."""

    version = value.get("schema_version") if isinstance(value, Mapping) else None
    if version == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
        if type(version) is not int:
            raise ValueError("rootfs qualification evidence version is unsupported")
        evidence = _mapping(
            value,
            _QUALIFICATION_FIELDS | {"dependency_observation"},
            "rootfs qualification evidence",
        )
        validate_mixed_dependency_observation(evidence["dependency_observation"])
    else:
        evidence = _mapping(value, _QUALIFICATION_FIELDS, "rootfs qualification evidence")
        if (
            type(evidence["schema_version"]) is not int
            or evidence["schema_version"] != ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION
        ):
            raise ValueError("rootfs qualification evidence version is unsupported")
    _identifier(evidence["evidence_id"], "evidence_id")
    if evidence["qualifier_id"] != ROOTFS_COMPONENT_QUALIFIER_ID:
        raise ValueError("rootfs qualification evidence names another qualifier")
    if evidence["builder_id"] != PORTABLE_ROOTFS_BUILDER_ID:
        raise ValueError("rootfs qualification evidence names another builder")
    if evidence["qualifier_id"] == evidence["builder_id"]:
        raise ValueError("builder and qualifier must remain independent")
    for field in (
        "build_receipt_sha256",
        "build_request_sha256",
        "component_request_sha256",
        "candidate_manifest_sha256",
        "rootfs_sha256",
        "artifact_manifest_sha256",
        "immutable_request_sha256",
        "immutable_graph_receipt_sha256",
    ):
        _sha256(evidence[field], field)
    candidate_build_id = _identifier(
        evidence["candidate_build_id"], "candidate_build_id"
    )
    match = _BUILD_ID.fullmatch(candidate_build_id)
    if match is None or match.group(1) != evidence["rootfs_sha256"]:
        raise ValueError("qualification build identity differs from rootfs SHA-256")
    selected = _ids(evidence["selected_component_ids"], "selected_component_ids")
    resolved = _ids(evidence["resolved_component_ids"], "resolved_component_ids")
    if not set(selected) <= set(resolved):
        raise ValueError("qualification resolved components omit a selection")
    groups = _ids(evidence["shared_python_group_ids"], "shared_python_group_ids")
    plan_digest = evidence["shared_python_plan_digest"]
    if not isinstance(plan_digest, str) or not plan_digest.startswith("sha256:"):
        raise ValueError("qualification graph digest is invalid")
    _sha256(plan_digest.removeprefix("sha256:"), "shared_python_plan_digest")
    locks = _locks(evidence["exact_lock_hashes"])
    if {item["owner_id"] for item in locks} != {
        "shared-python.constraints",
        *groups,
    }:
        raise ValueError("qualification locks differ from selected graph groups")
    python = _mapping(evidence["python"], _PYTHON_EVIDENCE_FIELDS, "python evidence")
    if (
        python["version"] != "3.14.7"
        or python["executable"] != "/usr/local/bin/python3.14"
        or python["direct"] is not True
        or python["virtual_environment_active"] is not False
    ):
        raise ValueError("qualification did not prove direct AR CPython 3.14.7")
    checks = _mapping(
        evidence["checks"], _QUALIFICATION_CHECK_FIELDS, "qualification checks"
    )
    if any(checks[field] is not True for field in _QUALIFICATION_CHECK_FIELDS):
        raise ValueError("rootfs qualification contains a failed required check")
    if evidence["status"] != "passed":
        raise ValueError("rootfs qualification did not pass")
    _positive(evidence["qualified_at_ns"], "qualified_at_ns")
    expected_digest = _digest(evidence, digest_field="evidence_sha256")
    if _sha256(evidence["evidence_sha256"], "evidence_sha256") != expected_digest:
        raise ValueError("rootfs qualification evidence digest differs")
    return json.loads(_canonical(evidence))


def create_rootfs_component_qualification_evidence(
    build_request: Mapping[str, Any],
    build_receipt: Mapping[str, Any],
    *,
    evidence_id: str,
    qualified_at_ns: int,
    python_version: str,
    python_executable: str,
    direct_python: bool,
    virtual_environment_active: bool,
    checks: Mapping[str, bool],
    dependency_observation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create canonical evidence from results supplied by the independent probe."""

    request = validate_portable_rootfs_build_request(build_request)
    receipt = validate_portable_rootfs_build_receipt(build_receipt)
    component = request["component_request"]
    evidence: dict[str, Any] = {
        "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
        "evidence_id": _identifier(evidence_id, "evidence_id"),
        "qualifier_id": ROOTFS_COMPONENT_QUALIFIER_ID,
        "builder_id": PORTABLE_ROOTFS_BUILDER_ID,
        "build_receipt_sha256": receipt["receipt_sha256"],
        "build_request_sha256": request["request_sha256"],
        "component_request_sha256": request["component_request_sha256"],
        "candidate_manifest_sha256": receipt["candidate_manifest_sha256"],
        "candidate_build_id": receipt["candidate_build_id"],
        "rootfs_sha256": receipt["rootfs_sha256"],
        "artifact_manifest_sha256": receipt["artifact_manifest_sha256"],
        "immutable_request_sha256": receipt["immutable_request_sha256"],
        "immutable_graph_receipt_sha256": receipt[
            "immutable_graph_receipt_sha256"
        ],
        "selected_component_ids": list(component["selected_component_ids"]),
        "resolved_component_ids": list(component["resolved_component_ids"]),
        "shared_python_group_ids": list(component["shared_python_group_ids"]),
        "shared_python_plan_digest": component["shared_python_plan_digest"],
        "exact_lock_hashes": list(component["exact_lock_hashes"]),
        "python": {
            "version": python_version,
            "executable": python_executable,
            "direct": direct_python,
            "virtual_environment_active": virtual_environment_active,
        },
        "checks": dict(checks),
        "status": "passed",
        "qualified_at_ns": _positive(qualified_at_ns, "qualified_at_ns"),
        "evidence_sha256": "0" * 64,
    }
    if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
        if dependency_observation is None:
            raise ValueError("mixed qualification requires dependency observation")
        report = validate_mixed_dependency_observation(dependency_observation)
        if report["dependency_identities"] != component["dependency_identities"]:
            raise ValueError("qualification dependency identities differ from request")
        evidence["schema_version"] = MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION
        evidence["dependency_observation"] = report
    elif dependency_observation is not None:
        raise ValueError("v1 qualification does not accept dependency observation")
    evidence["evidence_sha256"] = _digest(evidence, digest_field="evidence_sha256")
    return validate_rootfs_component_qualification_evidence(evidence)


def _running_ingress_port() -> int:
    """The port this runtime listens on (AR_PORT, set at start); a copy on another port keeps its own."""
    value = os.environ.get("AR_PORT", "")
    return int(value) if value.isascii() and value.isdigit() and 0 < int(value) < 65536 else 10190


class RootfsComponentLifecycleAuthority:
    """Compose exact rootfs evidence while keeping every effect in its owner."""

    def __init__(
        self,
        state_authority: OptionalComponentStateAuthority,
        *,
        shared_python_graph: SharedPythonGraph,
        replacement_authority: InstalledProductReplacementAuthority | None,
        active_build_id_provider: Callable[[], str],
        installed_build_id_provider: Callable[[], str],
        journal_root: str | Path,
        repository_root: str | Path,
        immutable_metadata_root: str | Path = "/usr/local/share/agent-rocko",
        runtime_observer: Callable[[Sequence[str]], Mapping[str, Any]] | None = None,
        component_state_observer: Callable[[], Mapping[str, Any]] | None = None,
        health_port: int | None = None,
    ) -> None:
        if not isinstance(state_authority, OptionalComponentStateAuthority):
            raise TypeError("state_authority must be OptionalComponentStateAuthority")
        if not isinstance(shared_python_graph, SharedPythonGraph):
            raise TypeError("shared_python_graph must be SharedPythonGraph")
        if replacement_authority is not None and not isinstance(
            replacement_authority, InstalledProductReplacementAuthority
        ):
            raise TypeError(
                "replacement_authority must be InstalledProductReplacementAuthority or null"
            )
        if not callable(active_build_id_provider) or not callable(
            installed_build_id_provider
        ):
            raise TypeError("build identity providers must be callable")
        if runtime_observer is not None and not callable(runtime_observer):
            raise TypeError("runtime_observer must be callable or null")
        if component_state_observer is not None and not callable(component_state_observer):
            raise TypeError("component_state_observer must be callable or null")
        ingress_port = _running_ingress_port()
        if health_port is None:
            health_port = ingress_port
        if isinstance(health_port, bool) or not isinstance(health_port, int):
            raise TypeError("health_port must be an integer")
        if health_port != ingress_port:
            raise ValueError("rootfs replacement must retain the one AR ingress port")
        self.state_authority = state_authority
        self.graph = shared_python_graph
        self.replacement_authority = replacement_authority
        self.active_build_id_provider = active_build_id_provider
        self.installed_build_id_provider = installed_build_id_provider
        self.runtime_observer = runtime_observer or self.graph.observe
        # A host preparing a WSL replacement reads state through the Linux
        # authority: Windows byte locks do not coordinate with Linux flock.
        self.component_state_observer = component_state_observer or state_authority.observe
        self.health_port = health_port
        self.journal_root = Path(os.path.abspath(os.fspath(journal_root)))
        self.builder_request_root = self.journal_root / "builder-requests"
        self.qualified_root = self.journal_root / "qualified"
        self.repository_root = Path(os.path.abspath(os.fspath(repository_root)))
        self.immutable_metadata_root = Path(
            os.path.abspath(os.fspath(immutable_metadata_root))
        )
        if _is_link(self.repository_root) or not self.repository_root.is_dir():
            raise ValueError("repository_root must be a real directory")
        self._resolved_repository_root = self.repository_root.resolve(strict=True)
        self._thread_lock = threading.RLock()

    def _active_build_id(self) -> str:
        return _identifier(self.active_build_id_provider(), "active_build_id")

    def _installed_build_id(self) -> str:
        return _identifier(self.installed_build_id_provider(), "installed_build_id")

    def _assert_state_and_active(self, request: Mapping[str, Any]) -> None:
        component = request["component_request"]
        state = self.component_state_observer()
        if state.get("catalog_changed") is not False:
            raise RootfsComponentLifecycleStale(
                "optional component state belongs to another catalog"
            )
        if (
            state["catalog_fingerprint"] != component["catalog_fingerprint"]
            or state["revision"] != component["state_revision"]
            or state["change_token"] != component["state_change_token"]
        ):
            raise RootfsComponentLifecycleStale(
                "optional component state changed after approval"
            )
        if self._active_build_id() != component["expected_active_build_id"]:
            raise RootfsComponentLifecycleStale(
                "active installed build changed after component approval"
            )

    def _assert_graph_and_locks(self, request: Mapping[str, Any]) -> None:
        component = request["component_request"]
        if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
            try:
                verify_mixed_dependency_requirements(
                    component,
                    catalog=self.state_authority.catalog,
                    graph=self.graph,
                    repository_root=self.repository_root,
                )
            except (ValueError, OSError) as error:
                raise RootfsComponentLifecycleStale(
                    "mixed dependency requirements changed after component approval"
                ) from error
            return
        groups = request["shared_python_group_ids"]
        graph_plan = self.graph.plan(groups)
        if (
            graph_plan["execution_ready"] is not True
            or graph_plan["plan_digest"] != request["shared_python_plan_digest"]
        ):
            raise RootfsComponentLifecycleStale(
                "shared Python graph changed after component approval"
            )
        expected_owners = {"shared-python.constraints", *groups}
        locks = request["exact_lock_hashes"]
        if {item["owner_id"] for item in locks} != expected_owners:
            raise RootfsComponentLifecycleStale(
                "approved locks differ from selected shared Python groups"
            )
        for lock in locks:
            target = _real_file_under(
                self.repository_root,
                lock["relative_path"],
                f"approved lock {lock['owner_id']}",
            )
            if _file_sha256(target) != lock["sha256"]:
                raise RootfsComponentLifecycleStale(
                    f"approved lock changed: {lock['owner_id']}"
                )

    def builder_request(
        self, component_request: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Return a fixed builder request after rechecking state, build, and locks."""

        request = create_portable_rootfs_build_request(component_request)
        self._assert_state_and_active(request)
        self._assert_graph_and_locks(request)
        return request

    def prepare_builder_handoff(
        self, component_request: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Durably publish one request and its only permitted builder arguments."""

        request = self.builder_request(component_request)
        token = hashlib.sha256(request["request_id"].encode("utf-8")).hexdigest()
        path = self.builder_request_root / f"{token}.json"
        payload = _canonical(request)
        with self._thread_lock, self._process_lock():
            if path.exists():
                if _is_link(path) or not path.is_file() or path.read_bytes() != payload:
                    raise RootfsComponentLifecycleConflict(
                        "builder request identity belongs to different input"
                    )
                replayed = True
            else:
                self._atomic_write(path, request)
                replayed = False
        file_sha256 = hashlib.sha256(payload).hexdigest()
        return {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "request": request,
            "request_path": str(path),
            "request_file_sha256": file_sha256,
            "builder_entrypoint": PORTABLE_ROOTFS_BUILDER_ENTRYPOINT,
            "fixed_argument_tokens": [
                "-RootfsBuildRequest",
                str(path),
                "-RootfsBuildRequestFileSha256",
                file_sha256,
            ],
            "replayed": replayed,
            "executes_commands": False,
            "accepts_command_text": False,
            "portable_envelope_built": False,
            "promotion_performed": False,
        }


    @staticmethod
    def _artifact_lifecycle(
        request: Mapping[str, Any],
        request_file_sha256: str,
        graph_receipt_sha256: str,
    ) -> dict[str, Any]:
        return _expected_artifact_lifecycle(
            request,
            request_file_sha256,
            graph_receipt_sha256,
        )

    def _assert_graph_receipt(
        self, value: Any, request: Mapping[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "mode",
            "plan",
            "executed",
            "environment",
        }:
            raise RootfsComponentLifecycleError(
                "shared Python graph build receipt has an invalid shape"
            )
        if value["schema_version"] != 1 or value["mode"] != "execute":
            raise RootfsComponentLifecycleError(
                "shared Python graph build receipt identity is invalid"
            )
        if value["executed"] is not True:
            raise RootfsComponentLifecycleError(
                "shared Python graph build did not complete"
            )
        plan = value["plan"]
        environment = value["environment"]
        if not isinstance(plan, Mapping) or not isinstance(environment, Mapping):
            raise RootfsComponentLifecycleError(
                "shared Python graph receipt omits plan or environment"
            )
        selected = plan.get("selected_groups")
        if not isinstance(selected, list) or any(
            not isinstance(item, Mapping) or set(item).isdisjoint({"id"})
            for item in selected
        ):
            raise RootfsComponentLifecycleError(
                "shared Python graph receipt selected groups are invalid"
            )
        if [item.get("id") for item in selected] != list(
            request["shared_python_group_ids"]
        ):
            raise RootfsComponentLifecycleError(
                "shared Python graph receipt groups differ from approved request"
            )
        if plan.get("plan_digest") != request["shared_python_plan_digest"]:
            raise RootfsComponentLifecycleError(
                "shared Python graph receipt digest differs from approved request"
            )
        if (
            plan.get("execution_ready") is not True
            or environment.get("plan_digest") != request["shared_python_plan_digest"]
            or environment.get("target_python") != "3.14.7"
            or environment.get("observed_python") != "3.14.7"
            or environment.get("direct_python") is not True
            or environment.get("virtual_environment_active") is not False
            or environment.get("environment_ready") is not True
        ):
            raise RootfsComponentLifecycleError(
                "shared Python graph receipt did not prove the exact direct runtime"
            )
        return json.loads(_canonical(value))

    def inspect_builder_receipt(
        self,
        build_request: Mapping[str, Any],
        build_receipt: Mapping[str, Any],
        *,
        local_candidate_root: str | Path | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Rehash the complete candidate and verify its immutable build metadata."""

        request = validate_portable_rootfs_build_request(build_request)
        receipt = validate_portable_rootfs_build_receipt(build_receipt)
        if (
            receipt["build_request_sha256"] != request["request_sha256"]
            or receipt["component_request_sha256"]
            != request["component_request_sha256"]
        ):
            raise RootfsComponentLifecycleConflict(
                "portable builder receipt differs from its exact request"
            )
        # A cross-OS handoff may observe the same immutable Windows envelope
        # through its WSL mount. Preserve the claimed path and rehash every file.
        candidate_root = Path(
            receipt["candidate_root"] if local_candidate_root is None else local_candidate_root
        )
        if not candidate_root.is_absolute():
            raise RootfsComponentLifecycleError("local candidate root must be absolute")
        if _is_link(candidate_root) or not candidate_root.is_dir():
            raise RootfsComponentLifecycleError(
                "portable candidate root must be a real directory"
            )
        observed_manifest = inspect_installed_product_manifest(
            candidate_root, build_id=receipt["candidate_build_id"]
        )
        claimed_manifest = InstalledProductManifest.from_dict(
            receipt["candidate_manifest"]
        )
        if observed_manifest != claimed_manifest:
            raise RootfsComponentLifecycleConflict(
                "portable candidate envelope changed after builder receipt"
            )
        identities = {
            item.relative_path: item for item in observed_manifest.files
        }
        if identities["linux/rootfs.tar.gz"].sha256 != receipt["rootfs_sha256"]:
            raise RootfsComponentLifecycleConflict(
                "portable rootfs differs from builder receipt"
            )
        if (
            identities["artifact-manifest.json"].sha256
            != receipt["artifact_manifest_sha256"]
        ):
            raise RootfsComponentLifecycleConflict(
                "portable artifact manifest differs from builder receipt"
            )
        staged_request = _real_file_under(
            candidate_root, STAGED_BUILD_REQUEST_NAME, "staged build request"
        )
        staged_request_value = loads_bounded_json(
            read_bounded_bytes(staged_request, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
            max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
        )
        if validate_portable_rootfs_build_request(staged_request_value) != request:
            raise RootfsComponentLifecycleConflict(
                "staged build request differs from approved request"
            )
        staged_request_sha256 = _file_sha256(staged_request)
        if staged_request_sha256 != receipt["immutable_request_sha256"]:
            raise RootfsComponentLifecycleConflict(
                "staged build request bytes differ from builder receipt"
            )
        graph_receipt_path = _real_file_under(
            candidate_root, STAGED_GRAPH_RECEIPT_NAME, "staged graph receipt"
        )
        if (
            _file_sha256(graph_receipt_path)
            != receipt["immutable_graph_receipt_sha256"]
        ):
            raise RootfsComponentLifecycleConflict(
                "staged graph receipt differs from builder receipt"
            )
        graph_receipt_value = loads_bounded_json(
            read_bounded_bytes(
                graph_receipt_path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES
            ),
            max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
        )
        graph_receipt = self._assert_graph_receipt(graph_receipt_value, request)
        artifact_path = _real_file_under(
            candidate_root, "artifact-manifest.json", "artifact manifest"
        )
        artifact = loads_bounded_json(
            read_bounded_bytes(
                artifact_path, max_bytes=MAX_ROOTFS_ARTIFACT_MANIFEST_BYTES
            ),
            max_bytes=MAX_ROOTFS_ARTIFACT_MANIFEST_BYTES,
        )
        if not isinstance(artifact, Mapping):
            raise RootfsComponentLifecycleError("artifact manifest must be an object")
        if artifact.get("product") != "agent-rocko":
            raise RootfsComponentLifecycleError("artifact manifest names another product")
        if str(artifact.get("rootfs_sha256", "")).lower() != receipt["rootfs_sha256"]:
            raise RootfsComponentLifecycleConflict(
                "artifact manifest rootfs identity differs from receipt"
            )
        lifecycle = _mapping(
            artifact.get("rootfs_component_lifecycle"),
            _ARTIFACT_LIFECYCLE_FIELDS,
            "artifact rootfs component lifecycle",
        )
        expected_lifecycle = self._artifact_lifecycle(
            request,
            receipt["immutable_request_sha256"],
            receipt["immutable_graph_receipt_sha256"],
        )
        if dict(lifecycle) != expected_lifecycle:
            raise RootfsComponentLifecycleConflict(
                "artifact manifest lifecycle metadata differs from exact request"
            )
        return receipt, graph_receipt

    def review_qualification(
        self,
        build_request: Mapping[str, Any],
        build_receipt: Mapping[str, Any],
        qualification_evidence: Mapping[str, Any],
        *,
        local_candidate_root: str | Path | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Require independent passed evidence for the still-exact candidate."""

        request = validate_portable_rootfs_build_request(build_request)
        receipt, _graph_receipt = self.inspect_builder_receipt(
            request, build_receipt, local_candidate_root=local_candidate_root
        )
        evidence = validate_rootfs_component_qualification_evidence(
            qualification_evidence
        )
        component = request["component_request"]
        if evidence["schema_version"] != component["schema_version"]:
            raise RootfsComponentLifecycleConflict(
                "qualification evidence version differs from component request"
            )
        if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
            try:
                expected_dependencies = verify_mixed_dependency_requirements(
                    component,
                    catalog=self.state_authority.catalog,
                    graph=self.graph,
                    repository_root=self.repository_root,
                )
            except (ValueError, OSError) as error:
                raise RootfsComponentLifecycleStale(
                    "mixed qualification dependency requirements no longer match"
                ) from error
            if evidence["dependency_observation"] != expected_dependencies:
                raise RootfsComponentLifecycleConflict(
                    "qualification dependency observation differs from required bytes"
                )
        exact = {
            "build_receipt_sha256": receipt["receipt_sha256"],
            "build_request_sha256": request["request_sha256"],
            "component_request_sha256": request["component_request_sha256"],
            "candidate_manifest_sha256": receipt["candidate_manifest_sha256"],
            "candidate_build_id": receipt["candidate_build_id"],
            "rootfs_sha256": receipt["rootfs_sha256"],
            "artifact_manifest_sha256": receipt["artifact_manifest_sha256"],
            "immutable_request_sha256": receipt["immutable_request_sha256"],
            "immutable_graph_receipt_sha256": receipt[
                "immutable_graph_receipt_sha256"
            ],
            "selected_component_ids": component["selected_component_ids"],
            "resolved_component_ids": component["resolved_component_ids"],
            "shared_python_group_ids": component["shared_python_group_ids"],
            "shared_python_plan_digest": component["shared_python_plan_digest"],
            "exact_lock_hashes": component["exact_lock_hashes"],
        }
        for field, expected in exact.items():
            if evidence[field] != expected:
                raise RootfsComponentLifecycleConflict(
                    f"qualification evidence differs at {field}"
                )
        if evidence["qualified_at_ns"] <= receipt["built_at_ns"]:
            raise RootfsComponentLifecycleConflict(
                "qualification evidence must follow the completed candidate build"
            )
        return request, receipt, evidence

    def replacement_request(
        self,
        build_request: Mapping[str, Any],
        build_receipt: Mapping[str, Any],
        qualification_evidence: Mapping[str, Any],
        *,
        requested_at_ns: int,
        health_timeout_ms: int = 900_000,
        max_restart_attempts: int = 3,
    ) -> InstalledProductReplacementRequest:
        """Compose the exact second-approval request; prepare or arm nothing."""

        request, receipt, evidence = self.review_qualification(
            build_request, build_receipt, qualification_evidence
        )
        if self.replacement_authority is None:
            raise RootfsComponentLifecycleError(
                "installed-product replacement is unavailable in this process"
            )
        self._assert_state_and_active(request)
        self._assert_graph_and_locks(request)
        _positive(requested_at_ns, "requested_at_ns")
        if requested_at_ns <= evidence["qualified_at_ns"]:
            raise RootfsComponentLifecycleError(
                "replacement request must follow independent qualification"
            )
        token = evidence["evidence_sha256"][:32]
        component = request["component_request"]
        handoff = InstalledProductRecoveryHandoff(
            INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION,
            "rootfs-handoff-" + token,
            component["operation_id"],
            "rootfs-checkpoint-" + token,
            "Approved optional-component immutable rootfs projection",
            receipt["candidate_build_id"],
            component["expected_active_build_id"],
            "rootfs-nonce-" + evidence["evidence_sha256"][:48],
            requested_at_ns,
        )
        return InstalledProductReplacementRequest(
            INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION,
            "rootfs-replace-" + token,
            self.replacement_authority.guardian_id,
            component["expected_active_build_id"],
            receipt["candidate_root"],
            InstalledProductManifest.from_dict(receipt["candidate_manifest"]),
            handoff,
            "127.0.0.1",
            self.health_port,
            health_timeout_ms,
            max_restart_attempts,
            requested_at_ns,
        )

    def _ensure_journal(self) -> None:
        for path in (
            self.journal_root,
            self.builder_request_root,
            self.qualified_root,
        ):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            if _is_link(path) or not path.is_dir():
                raise RootfsComponentLifecycleError(
                    "rootfs lifecycle journal must be a real directory"
                )

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._ensure_journal()
        path = self.journal_root / "authority.lock"
        if path.exists() or path.is_symlink():
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise RootfsComponentLifecycleError(
                    "rootfs lifecycle lock must be regular"
                )
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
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

    @staticmethod
    def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
        payload = _canonical(value)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)

    def _qualified_record(
        self,
        request: Mapping[str, Any],
        receipt: Mapping[str, Any],
        evidence: Mapping[str, Any],
        *,
        registered_at_ns: int,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "candidate_build_id": receipt["candidate_build_id"],
            "rootfs_sha256": receipt["rootfs_sha256"],
            "candidate_manifest_sha256": receipt["candidate_manifest_sha256"],
            "artifact_manifest_sha256": receipt["artifact_manifest_sha256"],
            "immutable_request_sha256": receipt["immutable_request_sha256"],
            "immutable_graph_receipt_sha256": receipt[
                "immutable_graph_receipt_sha256"
            ],
            "build_request": request,
            "build_request_sha256": request["request_sha256"],
            "build_receipt": receipt,
            "build_receipt_sha256": receipt["receipt_sha256"],
            "qualification_evidence": evidence,
            "qualification_evidence_sha256": evidence["evidence_sha256"],
            "registered_at_ns": _positive(registered_at_ns, "registered_at_ns"),
            "record_sha256": "0" * 64,
        }
        record["record_sha256"] = _digest(record, digest_field="record_sha256")
        return record

    def _record_path(self, build_id: str) -> Path:
        token = hashlib.sha256(build_id.encode("utf-8")).hexdigest()
        return self.qualified_root / f"{token}.json"

    def _write_qualified_record(self, record: Mapping[str, Any]) -> None:
        path = self._record_path(record["candidate_build_id"])
        with self._thread_lock, self._process_lock():
            if path.exists():
                if _is_link(path) or not path.is_file():
                    raise RootfsComponentLifecycleConflict(
                        "qualified projection journal is unsafe"
                    )
                existing = loads_bounded_json(
                    read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
                    max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
                )
                if existing != record:
                    raise RootfsComponentLifecycleConflict(
                        "qualified build identity belongs to different evidence"
                    )
                return
            self._atomic_write(path, record)

    def create_first_use_qualification(
        self,
        build_request: Mapping[str, Any],
        build_receipt: Mapping[str, Any],
        qualification_evidence: Mapping[str, Any],
        *,
        published_at_ns: int,
        local_candidate_root: str | Path | None = None,
    ) -> dict[str, Any]:
        """Publish genuine image proof for a separate pristine-state bootstrap."""
        from .first_use_qualification import create_first_use_qualification

        return create_first_use_qualification(
            self, build_request, build_receipt, qualification_evidence,
            published_at_ns=published_at_ns, local_candidate_root=local_candidate_root,
        )

    def register_first_use_qualification(
        self, value: Mapping[str, Any], *, local_candidate_root: str | Path,
    ) -> dict[str, Any]:
        """Register image proof only; never replay a retained-state approval."""
        from .first_use_qualification import register_first_use_qualification

        return register_first_use_qualification(
            self, value, local_candidate_root=local_candidate_root,
        )

    def register_retained_handoff(
        self,
        value: Mapping[str, Any],
        *,
        expected_record_sha256: str,
        local_candidate_root: str | Path,
    ) -> dict[str, Any]:
        """Durably retain a host-prepared proof using this OS's own filesystem.

        The caller quiesces the old app before this handoff. This is not first-use
        activation: exact retained component state, the old running/active build,
        qualified envelope, graph and locks must still match. No state projection
        or guardian arming occurs here. Existing proof bytes are never rewritten
        to substitute a platform-specific candidate path.
        """
        record = self._validate_record(value)
        if record["record_sha256"] != _sha256(expected_record_sha256, "record_sha256"):
            raise RootfsComponentLifecycleConflict("handoff record differs from host proof")
        request, _receipt, _evidence = self.review_qualification(
            record["build_request"], record["build_receipt"],
            record["qualification_evidence"], local_candidate_root=local_candidate_root,
        )
        self._assert_graph_and_locks(request)
        self._assert_state_and_active(request)
        if self._installed_build_id() != request["component_request"]["expected_active_build_id"]:
            raise RootfsComponentLifecycleStale("running build changed before proof handoff")
        self._write_qualified_record(record)
        retained = self._load_qualified_record(record["candidate_build_id"])
        if retained != record:
            raise RootfsComponentLifecycleConflict("retained handoff differs after durable write")
        return {
            "candidate_build_id": record["candidate_build_id"],
            "record_sha256": record["record_sha256"],
            "qualification_evidence_sha256": record["qualification_evidence_sha256"],
            "record_path": str(self._record_path(record["candidate_build_id"])),
            "registered": True,
            "projection_performed": False,
            "guardian_plan_armed": False,
        }

    def prepare_replacement(
        self,
        build_request: Mapping[str, Any],
        build_receipt: Mapping[str, Any],
        qualification_evidence: Mapping[str, Any],
        replacement_request: InstalledProductReplacementRequest,
        replacement_approval: InstalledProductReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        """Prepare a qualified guardian plan after the distinct second approval."""

        request, receipt, evidence = self.review_qualification(
            build_request, build_receipt, qualification_evidence
        )
        if self.replacement_authority is None:
            raise RootfsComponentLifecycleError(
                "installed-product replacement is unavailable in this process"
            )
        if not isinstance(replacement_request, InstalledProductReplacementRequest):
            raise TypeError(
                "replacement_request must be InstalledProductReplacementRequest"
            )
        if not isinstance(
            replacement_approval, InstalledProductReplacementApproval
        ):
            raise TypeError(
                "replacement_approval must be InstalledProductReplacementApproval"
            )
        expected = self.replacement_request(
            request,
            receipt,
            evidence,
            requested_at_ns=replacement_request.requested_at_ns,
            health_timeout_ms=replacement_request.health_timeout_ms,
            max_restart_attempts=replacement_request.max_restart_attempts,
        )
        if replacement_request != expected:
            raise RootfsComponentLifecycleConflict(
                "replacement request differs from qualified rootfs evidence"
            )
        if replacement_approval.granted_at_ns < replacement_request.requested_at_ns:
            raise RootfsComponentLifecycleError(
                "replacement approval cannot predate its exact request"
            )
        self._assert_state_and_active(request)
        self._assert_graph_and_locks(request)
        prepared = self.replacement_authority.prepare(
            replacement_request,
            replacement_approval,
            observed_at_ns=observed_at_ns,
        )
        record = self._qualified_record(
            request,
            receipt,
            evidence,
            registered_at_ns=evidence["qualified_at_ns"],
        )
        self._write_qualified_record(record)
        return {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "candidate_build_id": receipt["candidate_build_id"],
            "build_request_sha256": request["request_sha256"],
            "build_receipt_sha256": receipt["receipt_sha256"],
            "qualification_evidence_sha256": evidence["evidence_sha256"],
            "prepared": prepared.as_dict(),
            "replacement_prepared": True,
            "guardian_plan_armed": False,
            "promotion_performed": False,
        }

    def arm_replacement(
        self,
        prepared: PreparedInstalledProductReplacement | Mapping[str, Any],
        *,
        candidate_build_id: str,
        qualification_evidence_sha256: str,
    ) -> Path:
        """Publish only an exact prepared plan; the native guardian owns switching."""

        if isinstance(prepared, Mapping):
            if set(prepared) != {
                "transaction_id",
                "request_sha256",
                "plan_sha256",
                "request_path",
                "plan_path",
                "handoff_path",
                "promotion_performed",
            }:
                raise ValueError("prepared guardian plan has an invalid shape")
            prepared = PreparedInstalledProductReplacement(**dict(prepared))
        if self.replacement_authority is None:
            raise RootfsComponentLifecycleError(
                "installed-product replacement is unavailable in this process"
            )
        record = self._load_qualified_record(candidate_build_id)
        qualification_sha256 = _sha256(
            qualification_evidence_sha256, "qualification_evidence_sha256"
        )
        if record["qualification_evidence_sha256"] != qualification_sha256:
            raise RootfsComponentLifecycleConflict(
                "prepared plan qualification differs from durable evidence"
            )
        plan_path = Path(prepared.plan_path).resolve(strict=True)
        request_path = Path(prepared.request_path).resolve(strict=True)
        handoff_path = Path(prepared.handoff_path).resolve(strict=True)
        if (
            request_path != plan_path.parent / "request.json"
            or handoff_path != plan_path.parent / "recovery-handoff.json"
        ):
            raise RootfsComponentLifecycleConflict(
                "prepared guardian paths do not describe one transaction"
            )
        replacement_request = load_installed_product_replacement_request(request_path)
        component = record["build_request"]["component_request"]
        build_receipt = record["build_receipt"]
        token = qualification_sha256[:32]
        handoff = replacement_request.handoff
        if (
            prepared.transaction_id != "rootfs-replace-" + token
            or replacement_request.transaction_id != prepared.transaction_id
            or replacement_request.sha256() != prepared.request_sha256
            or replacement_request.guardian_id
            != self.replacement_authority.guardian_id
            or replacement_request.expected_active_build_id
            != component["expected_active_build_id"]
            or replacement_request.candidate.build_id != candidate_build_id
            or replacement_request.candidate_root != build_receipt["candidate_root"]
            or replacement_request.candidate.as_dict()
            != build_receipt["candidate_manifest"]
            or replacement_request.candidate.sha256()
            != record["candidate_manifest_sha256"]
            or handoff.handoff_id != "rootfs-handoff-" + token
            or handoff.operation_id != component["operation_id"]
            or handoff.checkpoint_id != "rootfs-checkpoint-" + token
            or handoff.reason
            != "Approved optional-component immutable rootfs projection"
            or handoff.expected_build_id != candidate_build_id
            or handoff.rollback_build_id != component["expected_active_build_id"]
            or handoff.nonce != "rootfs-nonce-" + qualification_sha256[:48]
            or replacement_request.health_host != "127.0.0.1"
            or replacement_request.health_port != self.health_port
        ):
            raise RootfsComponentLifecycleConflict(
                "prepared guardian plan differs from qualified rootfs projection"
            )
        return self.replacement_authority.arm(prepared)

    def _validate_record(self, value: Any) -> dict[str, Any]:
        record = _mapping(value, _QUALIFIED_RECORD_FIELDS, "qualified projection")
        if (
            type(record["schema_version"]) is not int
            or record["schema_version"] != ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION
        ):
            raise ValueError("qualified projection version is unsupported")
        request = validate_portable_rootfs_build_request(record["build_request"])
        receipt = validate_portable_rootfs_build_receipt(record["build_receipt"])
        evidence = validate_rootfs_component_qualification_evidence(
            record["qualification_evidence"]
        )
        for field in (
            "rootfs_sha256",
            "candidate_manifest_sha256",
            "artifact_manifest_sha256",
            "immutable_request_sha256",
            "immutable_graph_receipt_sha256",
            "build_request_sha256",
            "build_receipt_sha256",
            "qualification_evidence_sha256",
        ):
            _sha256(record[field], field)
        build_id = _identifier(record["candidate_build_id"], "candidate_build_id")
        match = _BUILD_ID.fullmatch(build_id)
        if match is None or match.group(1) != record["rootfs_sha256"]:
            raise ValueError("qualified projection build identity differs")
        if (
            record["build_request_sha256"] != request["request_sha256"]
            or record["build_receipt_sha256"] != receipt["receipt_sha256"]
            or record["qualification_evidence_sha256"]
            != evidence["evidence_sha256"]
            or receipt["build_request_sha256"] != request["request_sha256"]
            or receipt["component_request_sha256"]
            != request["component_request_sha256"]
            or evidence["build_receipt_sha256"] != receipt["receipt_sha256"]
            or record["candidate_build_id"] != evidence["candidate_build_id"]
            or record["candidate_build_id"] != receipt["candidate_build_id"]
            or record["rootfs_sha256"] != evidence["rootfs_sha256"]
            or record["rootfs_sha256"] != receipt["rootfs_sha256"]
            or record["candidate_manifest_sha256"]
            != evidence["candidate_manifest_sha256"]
            or record["candidate_manifest_sha256"]
            != receipt["candidate_manifest_sha256"]
            or record["artifact_manifest_sha256"]
            != evidence["artifact_manifest_sha256"]
            or record["artifact_manifest_sha256"]
            != receipt["artifact_manifest_sha256"]
            or record["immutable_request_sha256"]
            != evidence["immutable_request_sha256"]
            or record["immutable_request_sha256"]
            != receipt["immutable_request_sha256"]
            or record["immutable_graph_receipt_sha256"]
            != evidence["immutable_graph_receipt_sha256"]
            or record["immutable_graph_receipt_sha256"]
            != receipt["immutable_graph_receipt_sha256"]
        ):
            raise ValueError("qualified projection evidence bindings differ")
        _positive(record["registered_at_ns"], "registered_at_ns")
        component = request["component_request"]
        if evidence["schema_version"] != component["schema_version"]:
            raise ValueError("qualified projection qualification version differs")
        if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
            exact = {
                "build_request_sha256": request["request_sha256"],
                "component_request_sha256": request["component_request_sha256"],
                "selected_component_ids": component["selected_component_ids"],
                "resolved_component_ids": component["resolved_component_ids"],
                "shared_python_group_ids": component["shared_python_group_ids"],
                "shared_python_plan_digest": component["shared_python_plan_digest"],
                "exact_lock_hashes": component["exact_lock_hashes"],
            }
            for field, expected in exact.items():
                if evidence[field] != expected:
                    raise ValueError(
                        f"qualified projection mixed evidence differs at {field}"
                    )
            if (
                evidence["dependency_observation"]["dependency_identities"]
                != component["dependency_identities"]
            ):
                raise ValueError("qualified projection dependency identities differ")
            if (
                evidence["qualified_at_ns"] <= receipt["built_at_ns"]
                or record["registered_at_ns"] < evidence["qualified_at_ns"]
            ):
                raise ValueError("qualified projection mixed chronology differs")
        if record["record_sha256"] != _digest(record, digest_field="record_sha256"):
            raise ValueError("qualified projection digest differs")
        return json.loads(_canonical(record))

    def _load_qualified_record(self, build_id: str) -> dict[str, Any]:
        build_id = _identifier(build_id, "build_id")
        self._ensure_journal()
        path = self._record_path(build_id)
        if _is_link(path) or not path.is_file():
            raise RootfsComponentLifecycleError(
                "active build has no qualified rootfs projection record"
            )
        value = loads_bounded_json(
            read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
            max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
        )
        record = self._validate_record(value)
        if record["candidate_build_id"] != build_id:
            raise RootfsComponentLifecycleConflict(
                "qualified projection path contains another build"
            )
        return record

    def _read_immutable_json(self, filename: str, label: str) -> tuple[Any, str]:
        metadata_root = self.immutable_metadata_root
        if _is_link(metadata_root) or not metadata_root.is_dir():
            raise RootfsComponentLifecycleError(
                "immutable rootfs metadata root must be a real directory"
            )
        path = _real_file_under(metadata_root, filename, label)
        payload = read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
        return (
            loads_bounded_json(payload, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
            hashlib.sha256(payload).hexdigest(),
        )

    def _assert_runtime_observation(
        self, observation: Mapping[str, Any], request: Mapping[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(observation, Mapping):
            raise RootfsComponentLifecycleError(
                "runtime graph observer returned a non-object"
            )
        if (
            observation.get("plan_digest") != request["shared_python_plan_digest"]
            or observation.get("target_python") != "3.14.7"
            or observation.get("observed_python") != "3.14.7"
            or observation.get("direct_python") is not True
            or observation.get("virtual_environment_active") is not False
            or observation.get("environment_ready") is not True
            or observation.get("imports_or_models_loaded") is not False
        ):
            raise RootfsComponentLifecycleError(
                "active runtime did not prove the exact direct shared Python graph"
            )
        planned = self.graph.plan(request["shared_python_group_ids"])
        requirements = {
            requirement.split("==", 1)[0]: requirement.split("==", 1)[1]
            for requirement in planned["requirements"]
        }
        packages = observation.get("packages")
        if not isinstance(packages, list):
            raise RootfsComponentLifecycleError(
                "runtime graph observation omits its exact packages"
            )
        observed: dict[str, str] = {}
        for item in packages:
            if not isinstance(item, Mapping):
                raise RootfsComponentLifecycleError(
                    "runtime graph package observation is invalid"
                )
            package = item.get("package")
            expected = item.get("expected_version")
            if (
                not isinstance(package, str)
                or not isinstance(expected, str)
                or item.get("installed_version") != expected
                or item.get("status") != "matched"
                or package in observed
            ):
                raise RootfsComponentLifecycleError(
                    "runtime graph package observation did not match"
                )
            observed[package] = expected
        if observed != requirements:
            raise RootfsComponentLifecycleError(
                "runtime graph package set differs from the exact plan"
            )
        return json.loads(_canonical(observation))

    def _load_active_projection(self) -> Mapping[str, Any] | None:
        path = self.journal_root / "active-projection.json"
        if not path.exists():
            return None
        if _is_link(path) or not path.is_file():
            raise RootfsComponentLifecycleError(
                "active projection journal is unsafe"
            )
        value = loads_bounded_json(
            read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
            max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
        )
        projection = _mapping(value, _ACTIVE_PROJECTION_FIELDS, "active projection")
        if (
            type(projection["schema_version"]) is not int
            or projection["schema_version"] != ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION
        ):
            raise RootfsComponentLifecycleError(
                "active projection journal version is unsupported"
            )
        _identifier(projection["active_build_id"], "active_build_id")
        for field in (
            "rootfs_sha256",
            "build_request_sha256",
            "qualification_evidence_sha256",
        ):
            _sha256(projection[field], field)
        if (
            isinstance(projection["component_state_revision"], bool)
            or not isinstance(projection["component_state_revision"], int)
            or projection["component_state_revision"] < 0
        ):
            raise RootfsComponentLifecycleError(
                "active projection revision is invalid"
            )
        _positive(projection["reconciled_at_ns"], "reconciled_at_ns")
        return projection

    def reconcile_active_runtime(
        self,
        *,
        proof_id: str,
        operation_id: str,
        expected_state_revision: int,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        """Prove the running immutable generation, then atomically reconcile state.

        The same method handles forward activation, a qualified lean rebuild,
        and return to a previously qualified build after guardian rollback.
        """

        proof_id = _identifier(proof_id, "proof_id")
        _identifier(operation_id, "operation_id")
        _positive(observed_at_ns, "observed_at_ns")
        active_build_id = self._active_build_id()
        if self._installed_build_id() != active_build_id:
            raise RootfsComponentLifecycleConflict(
                "native guardian and running Linux build identities differ"
            )
        record = self._load_qualified_record(active_build_id)
        request = record["build_request"]
        component = request["component_request"]
        state = self.state_authority.observe()
        dependency_catalog = self.state_authority.catalog
        if state.get("catalog_changed") is not False:
            raise RootfsComponentLifecycleStale(
                "active runtime projection belongs to another component catalog"
            )
        if state["catalog_fingerprint"] != component["catalog_fingerprint"]:
            from .catalog_overlay import catalog_overlay_base
            try:
                receipt = loads_bounded_json(read_bounded_bytes(
                    self.state_authority.root / "catalog-overlay.json", max_bytes=65536))
                dependency_catalog = catalog_overlay_base(dependency_catalog, component, receipt)
            except (ValueError, OSError) as error:
                raise RootfsComponentLifecycleStale(
                    "active runtime projection belongs to another component catalog"
                ) from error
        if state["revision"] != expected_state_revision:
            raise RootfsComponentLifecycleStale(
                "component state changed before rootfs reconciliation"
            )
        immutable_request_value, immutable_request_file_sha256 = (
            self._read_immutable_json(
                Path(IMMUTABLE_BUILD_REQUEST_PATH).name,
                "immutable rootfs build request",
            )
        )
        immutable_request = validate_portable_rootfs_build_request(
            immutable_request_value
        )
        if immutable_request != request:
            raise RootfsComponentLifecycleConflict(
                "running immutable build request differs from qualified record"
            )
        if immutable_request_file_sha256 != record["immutable_request_sha256"]:
            raise RootfsComponentLifecycleConflict(
                "running immutable build request bytes differ from qualified record"
            )
        graph_value, graph_file_sha256 = self._read_immutable_json(
            Path(IMMUTABLE_GRAPH_RECEIPT_PATH).name,
            "immutable shared Python graph receipt",
        )
        if graph_file_sha256 != record["immutable_graph_receipt_sha256"]:
            raise RootfsComponentLifecycleConflict(
                "running immutable graph receipt differs from qualified record"
            )
        graph_receipt = self._assert_graph_receipt(graph_value, request)
        dependency_observation = None
        source_update_context = None
        if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
            try:
                from .engine_source_updates import load_engine_source_update_context
                source_update_context = load_engine_source_update_context(
                    self.state_authority.root.parent, self.immutable_metadata_root.parent.parent,
                    active_build_id, immutable_request_file_sha256)
                dependency_observation = observe_mixed_runtime_dependencies(
                    component,
                    catalog=dependency_catalog,
                    graph=self.graph,
                    repository_root=self.repository_root,
                    **({"source_update_context": source_update_context} if source_update_context else {}),
                )
            except (ValueError, OSError) as error:
                raise RootfsComponentLifecycleConflict(
                    "running mixed dependencies differ from approved requirements"
                ) from error
            if dependency_observation != record["qualification_evidence"]["dependency_observation"]:
                raise RootfsComponentLifecycleConflict(
                    "running mixed dependency observation differs from qualification"
                )
        else:
            self._assert_graph_and_locks(request)
        observation = self._assert_runtime_observation(
            self.runtime_observer(tuple(request["shared_python_group_ids"])),
            request,
        )
        previous = self._load_active_projection()
        transition = "restart_reaffirmed"
        if previous is None:
            transition = "initial_reconciliation"
        elif previous["active_build_id"] != active_build_id:
            transition = (
                "lean_reversal"
                if not component["resolved_component_ids"]
                else "active_build_reversal_or_advance"
            )
        proof: dict[str, Any] = {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "proof_id": proof_id,
            "prover_id": IMMUTABLE_ROOTFS_RUNTIME_PROVER_ID,
            "active_build_id": active_build_id,
            "installed_build_id": active_build_id,
            "rootfs_sha256": record["rootfs_sha256"],
            "build_request_sha256": request["request_sha256"],
            "component_request_sha256": request["component_request_sha256"],
            "qualification_evidence_sha256": record[
                "qualification_evidence_sha256"
            ],
            "catalog_fingerprint": component["catalog_fingerprint"],
            "selected_component_ids": list(component["selected_component_ids"]),
            "resolved_component_ids": list(component["resolved_component_ids"]),
            "shared_python_group_ids": list(component["shared_python_group_ids"]),
            "shared_python_plan_digest": component["shared_python_plan_digest"],
            "exact_lock_hashes": list(component["exact_lock_hashes"]),
            "immutable_request_sha256": immutable_request_file_sha256,
            "immutable_graph_receipt_sha256": graph_file_sha256,
            "graph_receipt_sha256": hashlib.sha256(
                _canonical(graph_receipt)
            ).hexdigest(),
            "runtime_observation_sha256": hashlib.sha256(
                _canonical(observation)
            ).hexdigest(),
            "direct_python": True,
            "virtual_environment_active": False,
            "environment_ready": True,
            "observed_at_ns": observed_at_ns,
            "proof_sha256": "0" * 64,
        }
        projection_options: dict[str, Any] = {}
        installed_component_ids = component["resolved_component_ids"]
        if component["schema_version"] == MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION:
            proof["schema_version"] = MIXED_ROOTFS_COMPONENT_QUALIFICATION_SCHEMA_VERSION
            proof["dependency_observation"] = dependency_observation
            installed_component_ids = component["rootfs_component_ids"]
            projection_options["dependency_component_ids"] = component["resolved_component_ids"]
            projection_options["verified_native_dependency_identities"] = [
                identity for identity in dependency_observation["dependency_identities"]
                if identity["kind"] == "native_lock"
            ]
        proof["proof_sha256"] = _digest(proof, digest_field="proof_sha256")
        reconciled = self.state_authority.reconcile_rootfs_projection(
            expected_revision=expected_state_revision,
            operation_id=operation_id,
            runtime_build_id=active_build_id,
            installed_component_ids=installed_component_ids,
            installed_dependency_group_ids=component["shared_python_group_ids"],
            **projection_options,
        )
        active_projection = {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "active_build_id": active_build_id,
            "rootfs_sha256": record["rootfs_sha256"],
            "build_request_sha256": request["request_sha256"],
            "qualification_evidence_sha256": record[
                "qualification_evidence_sha256"
            ],
            "component_state_revision": reconciled["revision"],
            "reconciled_at_ns": observed_at_ns,
        }
        with self._thread_lock, self._process_lock():
            self._atomic_write(
                self.journal_root / "active-projection.json", active_projection
            )
        return {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "transition": transition,
            "proof": proof,
            "component_state": reconciled,
            "promotion_performed": False,
            **({"source_update_revision": source_update_context["receipt"]["source_revision"]}
               if source_update_context else {}),
        }


def reconcile_rootfs_component_state_on_startup(
    state_authority: OptionalComponentStateAuthority,
    *,
    state_root: str | Path,
    active_build_id: str,
    installed_build_identity_path: str | Path = "/etc/agent-rocko-build-id",
    repository_root: str | Path = "/usr/local/share/agent-rocko/source",
    immutable_metadata_root: str | Path = "/usr/local/share/agent-rocko",
    observed_at_ns: int | None = None,
) -> dict[str, Any]:
    """Reconcile a lifecycle-marked generation before component consumers start.

    Legacy and original lean images have no immutable lifecycle request and are
    intentionally left untouched.  Once the marker exists, missing evidence or
    any identity/runtime mismatch fails closed so the native guardian can apply
    its normal health rollback.
    """

    if not isinstance(state_authority, OptionalComponentStateAuthority):
        raise TypeError("state_authority must be OptionalComponentStateAuthority")
    metadata_root = Path(os.path.abspath(os.fspath(immutable_metadata_root)))
    request_path = metadata_root / Path(IMMUTABLE_BUILD_REQUEST_PATH).name
    if not request_path.exists():
        if request_path.is_symlink():
            raise RootfsComponentLifecycleError(
                "immutable rootfs request marker cannot be a link"
            )
        return {
            "schema_version": ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION,
            "status": "not_applicable",
            "reason": "immutable_rootfs_component_request_absent",
            "component_state_mutated": False,
        }
    active_build_id = _identifier(active_build_id, "active_build_id")
    installed_path = Path(
        os.path.abspath(os.fspath(installed_build_identity_path))
    )
    if _is_link(installed_path) or not installed_path.is_file():
        raise RootfsComponentLifecycleError(
            "installed Linux build identity is missing or unsafe"
        )
    payload = installed_path.read_bytes()
    if not 1 <= len(payload) <= 257:
        raise RootfsComponentLifecycleError(
            "installed Linux build identity exceeds its bound"
        )
    try:
        installed_build_id = payload.decode("ascii").strip()
    except UnicodeError as error:
        raise RootfsComponentLifecycleError(
            "installed Linux build identity must be ASCII"
        ) from error
    installed_build_id = _identifier(installed_build_id, "installed_build_id")
    graph = SharedPythonGraph()
    authority = RootfsComponentLifecycleAuthority(
        state_authority,
        shared_python_graph=graph,
        replacement_authority=None,
        active_build_id_provider=lambda: active_build_id,
        installed_build_id_provider=lambda: installed_build_id,
        journal_root=Path(state_root) / "rootfs-lifecycle",
        repository_root=repository_root,
        immutable_metadata_root=metadata_root,
        runtime_observer=graph.observe,
    )
    state = state_authority.observe()
    now = time.time_ns() if observed_at_ns is None else observed_at_ns
    result = authority.reconcile_active_runtime(
        proof_id="rootfs-startup-proof-"
        + hashlib.sha256(active_build_id.encode("utf-8")).hexdigest()[:24],
        operation_id="rootfs-startup-"
        + hashlib.sha256(active_build_id.encode("utf-8")).hexdigest()[:24],
        expected_state_revision=state["revision"],
        observed_at_ns=now,
    )
    result["status"] = "reconciled"
    result["component_state_mutated"] = (
        result["component_state"]["revision"] != state["revision"]
    )
    return result


__all__ = [
    "IMMUTABLE_BUILD_REQUEST_PATH",
    "IMMUTABLE_GRAPH_RECEIPT_PATH",
    "IMMUTABLE_ROOTFS_RUNTIME_PROVER_ID",
    "MAX_ROOTFS_LIFECYCLE_JSON_BYTES",
    "PORTABLE_ROOTFS_BUILDER_ENTRYPOINT",
    "PORTABLE_ROOTFS_BUILDER_ID",
    "ROOTFS_COMPONENT_LIFECYCLE_SCHEMA_VERSION",
    "ROOTFS_COMPONENT_QUALIFIER_ID",
    "RootfsComponentLifecycleAuthority",
    "RootfsComponentLifecycleConflict",
    "RootfsComponentLifecycleError",
    "RootfsComponentLifecycleStale",
    "create_portable_rootfs_build_request",
    "create_portable_rootfs_build_receipt",
    "create_rootfs_component_qualification_evidence",
    "reconcile_rootfs_component_state_on_startup",
    "validate_portable_rootfs_build_receipt",
    "validate_portable_rootfs_build_request",
    "validate_rootfs_component_qualification_evidence",
]
