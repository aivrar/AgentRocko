"""External final-image proof delivery for a genuinely new component state.

The sidecar preserves the build request as image provenance. Its old installed
state, approval and build identity are never treated as approval of this new
state. Normal startup remains responsible for observing and projecting the
running image after this module registers independently qualified evidence.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .optional_components import OptionalComponentStateAuthority
from .rootfs_component_lifecycle import (
    IMMUTABLE_BUILD_REQUEST_PATH,
    IMMUTABLE_GRAPH_RECEIPT_PATH,
    MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
    RootfsComponentLifecycleAuthority,
    RootfsComponentLifecycleConflict,
    RootfsComponentLifecycleError,
    _canonical,
    _digest,
    _mapping,
    _positive,
)
from .shared_dependency_graph import SharedPythonGraph

SIDECAR_NAME = "rootfs-component-first-use.json"
SIDECAR_PURPOSE = "pristine_component_image_bootstrap"
_FIELDS = {"schema_version", "purpose", "qualified_record", "sidecar_sha256"}


def _validate(authority: RootfsComponentLifecycleAuthority, value: Any) -> dict[str, Any]:
    sidecar = _mapping(value, _FIELDS, "first-use qualification sidecar")
    if type(sidecar["schema_version"]) is not int or sidecar["schema_version"] != 1 or sidecar["purpose"] != SIDECAR_PURPOSE:
        raise RootfsComponentLifecycleError("first-use qualification sidecar has an unsupported purpose")
    authority._validate_record(sidecar["qualified_record"])
    if sidecar["sidecar_sha256"] != _digest(sidecar, digest_field="sidecar_sha256"):
        raise RootfsComponentLifecycleConflict("first-use sidecar digest differs")
    return dict(sidecar)


def create_first_use_qualification(
    authority: RootfsComponentLifecycleAuthority,
    build_request: Mapping[str, Any],
    build_receipt: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
    *,
    published_at_ns: int,
    local_candidate_root: str | Path | None = None,
) -> dict[str, Any]:
    """Rehash the qualified envelope before producing its portable sidecar."""
    request, receipt, evidence = authority.review_qualification(
        build_request, build_receipt, qualification_evidence,
        local_candidate_root=local_candidate_root,
    )
    _positive(published_at_ns, "published_at_ns")
    if published_at_ns < evidence["qualified_at_ns"]:
        raise RootfsComponentLifecycleConflict("first-use publication predates independent qualification")
    value = {
        "schema_version": 1,
        "purpose": SIDECAR_PURPOSE,
        "qualified_record": authority._qualified_record(
            request, receipt, evidence, registered_at_ns=published_at_ns,
        ),
        "sidecar_sha256": "0" * 64,
    }
    value["sidecar_sha256"] = _digest(value, digest_field="sidecar_sha256")
    return _validate(authority, value)


def read_first_use_qualification(path: Path) -> dict[str, Any]:
    if not path.is_absolute() or any(parent.is_symlink() for parent in (path, *path.parents)) or not path.is_file():
        raise RootfsComponentLifecycleError("first-use qualification sidecar is missing or unsafe")
    value = loads_bounded_json(read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
                              max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
    if not isinstance(value, dict):
        raise RootfsComponentLifecycleError("first-use qualification sidecar must be an object")
    return value


def publish_first_use_qualification(candidate_root: Path, value: Mapping[str, Any]) -> Path:
    """Deliver beside, never inside or by editing, the already-qualified image."""
    if not candidate_root.is_absolute() or any(parent.is_symlink() for parent in (candidate_root, *candidate_root.parents)) or not candidate_root.is_dir():
        raise RootfsComponentLifecycleError("first-use publication requires a real candidate directory")
    path = candidate_root / SIDECAR_NAME
    descriptor, temporary_name = tempfile.mkstemp(prefix=".first-use-qualification.", dir=candidate_root)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(_canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        if os.name != "nt":
            directory = os.open(candidate_root, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def register_first_use_qualification(
    authority: RootfsComponentLifecycleAuthority,
    value: Mapping[str, Any],
    *,
    local_candidate_root: str | Path,
) -> dict[str, Any]:
    sidecar = _validate(authority, value)
    record = sidecar["qualified_record"]
    build_id = record["candidate_build_id"]
    if authority._active_build_id() != build_id or authority._installed_build_id() != build_id:
        raise RootfsComponentLifecycleConflict("first-use proof differs from the running image")
    authority.review_qualification(
        record["build_request"], record["build_receipt"], record["qualification_evidence"],
        local_candidate_root=local_candidate_root,
    )
    for filename, expected_hash, expected_value in (
        (Path(IMMUTABLE_BUILD_REQUEST_PATH).name, record["immutable_request_sha256"], record["build_request"]),
        (Path(IMMUTABLE_GRAPH_RECEIPT_PATH).name, record["immutable_graph_receipt_sha256"], None),
    ):
        installed_value, installed_hash = authority._read_immutable_json(filename, "first-use immutable metadata")
        if installed_hash != expected_hash or (expected_value is not None and installed_value != expected_value):
            raise RootfsComponentLifecycleConflict("first-use proof differs from installed immutable metadata")

    state = authority.state_authority
    # The state owner lock excludes any component installation between proving
    # a pristine schema and publishing its first qualified record. No projection
    # or model/package state is manufactured here.
    with state._lock, state._process_lock():
        record_path = authority._record_path(build_id)
        if record_path.exists() or record_path.is_symlink():
            if authority._load_qualified_record(build_id) != record:
                raise RootfsComponentLifecycleConflict("first-use image already has different qualified evidence")
            return {"status": "already_registered", "candidate_build_id": build_id,
                    "record_sha256": record["record_sha256"], "component_state_mutated": False}
        if state.path.exists() or state.path.is_symlink():
            raise RootfsComponentLifecycleConflict("first-use bootstrap refuses prior component state")
        baseline = state._read_unlocked()
        if baseline != state._empty_state() or baseline["revision"] != 0 or baseline["shared_dependency_groups"]:
            raise RootfsComponentLifecycleConflict("first-use bootstrap requires the catalog's pristine built-in state")
        if baseline["catalog_fingerprint"] != record["build_request"]["component_request"]["catalog_fingerprint"]:
            raise RootfsComponentLifecycleConflict("first-use bootstrap belongs to another catalog")
        if authority._active_build_id() != build_id or authority._installed_build_id() != build_id:
            raise RootfsComponentLifecycleConflict("running image changed before first-use registration")
        if authority._load_active_projection() is not None:
            raise RootfsComponentLifecycleConflict("first-use bootstrap refuses prior runtime projection")
        if authority.qualified_root.exists() and any(authority.qualified_root.iterdir()):
            raise RootfsComponentLifecycleConflict("first-use bootstrap refuses prior qualified installation")
        authority._write_qualified_record(record)
    retained = authority._load_qualified_record(build_id)
    if retained != record:
        raise RootfsComponentLifecycleConflict("first-use proof differs after durable registration")
    return {"status": "registered", "candidate_build_id": build_id,
            "record_sha256": record["record_sha256"], "component_state_mutated": False,
            "projection_performed": False, "retained_approval_replayed": False}


def bootstrap_first_use_qualification(
    *, envelope_root: Path, expected_build_id: str,
    state_root: Path = Path("/var/lib/agent-rocko"),
    installed_identity_path: Path = Path("/etc/agent-rocko-build-id"),
    metadata_root: Path = Path("/usr/local/share/agent-rocko"),
    repository_root: Path = Path("/usr/local/share/agent-rocko/source"),
) -> dict[str, Any]:
    """Called only by the guarded host, before the normal installed start script."""
    request_path = metadata_root / Path(IMMUTABLE_BUILD_REQUEST_PATH).name
    if not request_path.exists() and not request_path.is_symlink():
        return {"status": "not_applicable", "component_state_mutated": False}
    if installed_identity_path.is_symlink() or not installed_identity_path.is_file():
        raise RootfsComponentLifecycleError("first-use bootstrap requires a verified installed identity")
    installed_id = read_bounded_bytes(installed_identity_path, max_bytes=257).decode("ascii").strip()
    if installed_id != expected_build_id:
        raise RootfsComponentLifecycleConflict("first-use bootstrap identity differs from guarded launch")
    graph = SharedPythonGraph()
    authority = RootfsComponentLifecycleAuthority(
        OptionalComponentStateAuthority(state_root), shared_python_graph=graph,
        replacement_authority=None, active_build_id_provider=lambda: expected_build_id,
        installed_build_id_provider=lambda: installed_id,
        journal_root=state_root / "rootfs-lifecycle", repository_root=repository_root,
        immutable_metadata_root=metadata_root,
    )
    record_path = authority._record_path(expected_build_id)
    if record_path.exists() or record_path.is_symlink():
        record = authority._load_qualified_record(expected_build_id)
        return {"status": "already_registered", "candidate_build_id": expected_build_id,
                "record_sha256": record["record_sha256"], "component_state_mutated": False}
    value = read_first_use_qualification(envelope_root / SIDECAR_NAME)
    return authority.register_first_use_qualification(value, local_candidate_root=envelope_root)
