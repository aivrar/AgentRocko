"""Isolated core-startup qualification, distinct from installed activation.

The Windows qualifier binds a disposable import to an already hashed candidate.
This context is an input to a test, never qualification evidence or installation
authority. Ordinary startup still requires the existing durable activation proof.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .optional_components import OptionalComponentStateAuthority
from .rootfs_component_lifecycle import (
    IMMUTABLE_BUILD_REQUEST_PATH,
    IMMUTABLE_GRAPH_RECEIPT_PATH,
    MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
    reconcile_rootfs_component_state_on_startup,
    validate_portable_rootfs_build_receipt,
    validate_portable_rootfs_build_request,
)


PROFILE_PARENT = Path("/tmp")
PROFILE_ENV = "AR_FRESH_CORE_PROFILE"
PROFILE_HASH_ENV = "AR_FRESH_CORE_PROFILE_SHA256"
_DISTRO = re.compile(r"linbox-Agent_Rocko-qualify-fresh-([1-9][0-9]*-[0-9]{8}-[0-9]{6}-[0-9]{7})\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ROOT_ENV = {
    "state": "AR_STATE_ROOT", "cache": "AR_CACHE_ROOT",
    "run": "AR_RUN_ROOT", "log": "AR_LOG_ROOT",
}
_FIELDS = {
    "schema_version", "profile", "expected_distro", "rootfs_sha256",
    "rootfs_bytes", "build_receipt_path", "build_receipt_sha256",
}


def _plain_path(path: Path, *, directory: bool = False) -> None:
    if not path.is_absolute() or any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError("Fresh profile paths must be absolute and cannot contain links")
    if directory and not path.is_dir():
        raise ValueError("Fresh profile directory is missing")
    if not directory and not path.is_file():
        raise ValueError("Fresh profile input must be a regular file")


def _json_file(path: Path, expected_sha256: str | None = None) -> tuple[dict[str, Any], str]:
    _plain_path(path)
    payload = read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
    digest = hashlib.sha256(payload).hexdigest()
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str) or _SHA.fullmatch(expected_sha256) is None
        or digest != expected_sha256
    ):
        raise ValueError("Fresh profile input hash differs")
    value = loads_bounded_json(payload, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
    if not isinstance(value, dict):
        raise ValueError("Fresh profile input must be an object")
    return value, digest


def _installed_identity(path: Path) -> str:
    _plain_path(path)
    return read_bounded_bytes(path, max_bytes=257).decode("ascii").strip()


@dataclass(frozen=True)
class FreshCoreProfile:
    distro: str
    root: Path
    build_id: str
    context_sha256: str
    receipt_sha256: str
    request_sha256: str
    rootfs_bytes: int

    def roots(self) -> dict[str, Path]:
        return {name: self.root / name for name in _ROOT_ENV}

    def evidence(self) -> dict[str, Any]:
        return {
            "profile": "isolated_core_startup",
            "component_activation": "deferred_until_independent_qualification",
            "activation_qualified": False,
            "component_state_projected": False,
            "qualified_record_created": False,
            "candidate_build_id": self.build_id,
            "context_sha256": self.context_sha256,
            "build_receipt_sha256": self.receipt_sha256,
            "build_request_sha256": self.request_sha256,
            "isolated_roots": {name: str(path) for name, path in self.roots().items()},
        }


def read_fresh_core_profile(
    context_path: str | Path,
    context_sha256: str,
    *,
    environment: Mapping[str, str],
    metadata_root: str | Path = "/usr/local/share/agent-rocko",
    require_roots: bool = True,
) -> FreshCoreProfile:
    value, digest = _json_file(Path(context_path), context_sha256)
    if set(value) != _FIELDS or value["schema_version"] != 1 or value["profile"] != "isolated_core_startup":
        raise ValueError("Fresh profile context has an unsupported shape")
    distro = value["expected_distro"]
    match = _DISTRO.fullmatch(distro) if isinstance(distro, str) else None
    if match is None or environment.get("WSL_DISTRO_NAME") != distro or (
        environment.get("AR_DISTRO_NAME", distro) != distro
    ):
        raise ValueError("Fresh profile requires its exact disposable qualification distro")
    if any(value for key, value in environment.items() if (
        key.startswith("AGENT_ROCKO_") or key.startswith("AR_RECOVERY_")
    )):
        raise ValueError("Fresh profile refuses guardian or recovery launch context")
    for key in ("AR_ENABLE_MODEL_HARNESS", "AR_ENABLE_EMBEDDED_ENGINES"):
        if environment.get(key, "0").strip().lower() not in {"0", "false", "no", "off"}:
            raise ValueError("Fresh profile cannot enable model or embedded engine execution")
    if environment.get("AR_HOST", "127.0.0.1") != "127.0.0.1":
        raise ValueError("Fresh profile ingress must remain loopback")
    root = PROFILE_PARENT / ("agent-rocko-fresh-" + match.group(1))
    if root.exists():
        _plain_path(root, directory=True)
    for name, variable in _ROOT_ENV.items():
        expected = root / name
        supplied = environment.get(variable)
        if (require_roots or supplied is not None) and supplied != str(expected):
            raise ValueError("Fresh profile refuses production or mismatched runtime roots")
        if expected.exists():
            _plain_path(expected, directory=True)
        elif require_roots:
            raise ValueError("Fresh profile isolated runtime root is missing")
    receipt_value, _ = _json_file(Path(value["build_receipt_path"]), value["build_receipt_sha256"])
    receipt = validate_portable_rootfs_build_receipt(receipt_value)
    artifact_bytes = value["rootfs_bytes"]
    if isinstance(artifact_bytes, bool) or not isinstance(artifact_bytes, int) or artifact_bytes <= 0:
        raise ValueError("Fresh profile rootfs size must be positive")
    rootfs = next(row for row in receipt["candidate_manifest"]["files"] if row["relative_path"] == "linux/rootfs.tar.gz")
    if receipt["rootfs_sha256"] != value["rootfs_sha256"] or rootfs["sha256"] != value["rootfs_sha256"] or rootfs["bytes"] != artifact_bytes:
        raise ValueError("Fresh profile candidate identity differs from its build receipt")
    if environment.get("AR_BUILD_ID", receipt["candidate_build_id"]) != receipt["candidate_build_id"]:
        raise ValueError("Fresh profile active build identity differs")
    metadata = Path(metadata_root)
    request_value, _ = _json_file(metadata / Path(IMMUTABLE_BUILD_REQUEST_PATH).name, receipt["immutable_request_sha256"])
    request = validate_portable_rootfs_build_request(request_value)
    if request["request_sha256"] != receipt["build_request_sha256"] or request["component_request_sha256"] != receipt["component_request_sha256"]:
        raise ValueError("Fresh profile immutable request differs from its build receipt")
    graph, _ = _json_file(metadata / Path(IMMUTABLE_GRAPH_RECEIPT_PATH).name, receipt["immutable_graph_receipt_sha256"])
    if graph.get("executed") is not True or graph.get("plan", {}).get("plan_digest") != request["shared_python_plan_digest"] or graph.get("environment", {}).get("environment_ready") is not True:
        raise ValueError("Fresh profile immutable graph receipt differs from its request")
    return FreshCoreProfile(distro, root, receipt["candidate_build_id"], digest,
                            receipt["receipt_sha256"], request["request_sha256"], artifact_bytes)


def prepare_fresh_core_profile(
    context_path: str | Path, context_sha256: str, *, environment: dict[str, str],
    metadata_root: str | Path = "/usr/local/share/agent-rocko",
    installed_build_identity_path: str | Path = "/etc/agent-rocko-build-id",
) -> FreshCoreProfile:
    """Initialize only the disposable import's identity and private test roots."""
    profile = read_fresh_core_profile(context_path, context_sha256, environment=environment,
                                      metadata_root=metadata_root, require_roots=False)
    if profile.root.exists():
        raise ValueError("Fresh qualification profile root must be new")
    installed = Path(installed_build_identity_path)
    if installed.exists() or installed.is_symlink():
        if _installed_identity(installed) != profile.build_id:
            raise ValueError("Fresh profile installed build identity differs")
    else:
        _plain_path(installed.parent, directory=True)
        with installed.open("x", encoding="ascii") as stream:
            stream.write(profile.build_id + "\n")
    profile.root.mkdir(mode=0o700)
    for name, path in profile.roots().items():
        path.mkdir(mode=0o700)
        environment[_ROOT_ENV[name]] = str(path)
    environment["AR_BUILD_ID"] = profile.build_id
    environment[PROFILE_ENV] = str(context_path)
    environment[PROFILE_HASH_ENV] = context_sha256
    return profile


def fresh_core_profile_from_environment(
    environment: Mapping[str, str], *,
    metadata_root: str | Path = "/usr/local/share/agent-rocko",
    installed_build_identity_path: str | Path = "/etc/agent-rocko-build-id",
) -> FreshCoreProfile | None:
    path, digest = environment.get(PROFILE_ENV), environment.get(PROFILE_HASH_ENV)
    if path is None and digest is None:
        return None
    if not path or not digest:
        raise ValueError("Fresh profile requires both context and exact context hash")
    profile = read_fresh_core_profile(path, digest, environment=environment, metadata_root=metadata_root)
    installed = Path(installed_build_identity_path)
    if _installed_identity(installed) != profile.build_id:
        raise ValueError("Fresh profile installed build identity differs")
    return profile


def reconcile_component_startup(
    state_authority: OptionalComponentStateAuthority, *,
    profile: FreshCoreProfile | None = None, **startup: Any,
) -> dict[str, Any]:
    if profile is None:
        return reconcile_rootfs_component_state_on_startup(state_authority, **startup)
    if not isinstance(profile, FreshCoreProfile) or Path(startup["state_root"]) != profile.roots()["state"] or startup["active_build_id"] != profile.build_id:
        raise ValueError("Fresh profile differs from startup composition")
    state = state_authority.observe()
    if state["shared_dependency_groups"] or (Path(startup["state_root"]) / "rootfs-lifecycle").exists():
        raise ValueError("Fresh core profile cannot reuse component activation state")
    return {"schema_version": 1, "status": "activation_deferred",
            "component_state_mutated": False, "qualification_scope": profile.evidence()}
