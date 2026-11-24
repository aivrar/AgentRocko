"""Independently qualify one request-bound optional-rootfs candidate.

Run this inside the imported candidate only after the existing fresh-portable
and relocated-runtime profiles have passed.  It does not load a model, use a
GPU, install a package, open a listener, or promote product files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from agent_rocko.mixed_rootfs_runtime import observe_mixed_runtime_dependencies
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.product_source import resolve_product_source_root
from agent_rocko.rootfs_component_lifecycle import (
    IMMUTABLE_BUILD_REQUEST_PATH,
    IMMUTABLE_GRAPH_RECEIPT_PATH,
    MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
    create_portable_rootfs_build_receipt,
    create_rootfs_component_qualification_evidence,
    validate_portable_rootfs_build_receipt,
    validate_portable_rootfs_build_request,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


def _load(path: Path, label: str) -> Any:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"{label} must be a real file")
    if not 1 <= path.stat().st_size <= MAX_ROOTFS_LIFECYCLE_JSON_BYTES:
        raise RuntimeError(f"{label} exceeds its byte bound")
    payload = path.read_bytes()
    return json.loads(payload)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise RuntimeError("qualification evidence parent must be a real directory")
    if path.exists() or path.is_symlink():
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise RuntimeError("qualification evidence target must be a regular file")
    payload = (
        json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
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
    finally:
        temporary.unlink(missing_ok=True)


def _profile(
    path: Path, *, qualification: str, rootfs_sha256: str
) -> Mapping[str, Any]:
    value = _load(path, qualification)
    if (
        not isinstance(value, Mapping)
        or value.get("qualification") != qualification
        or value.get("status") != "passed"
        or not isinstance(value.get("artifact"), Mapping)
        or str(value["artifact"].get("sha256", "")).lower() != rootfs_sha256
    ):
        raise RuntimeError(f"{qualification} evidence does not bind this candidate")
    return value


def _assert_graph_receipt(
    value: Any, request: Mapping[str, Any], observation: Mapping[str, Any]
) -> None:
    if not isinstance(value, Mapping) or set(value) != {
        "schema_version",
        "mode",
        "plan",
        "executed",
        "environment",
    }:
        raise RuntimeError("immutable graph receipt has an invalid shape")
    plan = value["plan"]
    environment = value["environment"]
    if not isinstance(plan, Mapping) or not isinstance(environment, Mapping):
        raise RuntimeError("immutable graph receipt omits plan or environment")
    selected = plan.get("selected_groups")
    if not isinstance(selected, list):
        raise RuntimeError("immutable graph receipt omits selected groups")
    if (
        value["schema_version"] != 1
        or value["mode"] != "execute"
        or value["executed"] is not True
        or [item.get("id") for item in selected if isinstance(item, Mapping)]
        != request["shared_python_group_ids"]
        or plan.get("plan_digest") != request["shared_python_plan_digest"]
        or environment.get("plan_digest") != request["shared_python_plan_digest"]
        or environment.get("environment_ready") is not True
        or environment.get("direct_python") is not True
        or environment.get("virtual_environment_active") is not False
        or observation.get("plan_digest") != request["shared_python_plan_digest"]
        or observation.get("environment_ready") is not True
        or observation.get("direct_python") is not True
        or observation.get("virtual_environment_active") is not False
    ):
        raise RuntimeError("immutable graph receipt or runtime observation differs")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independently bind portable profiles to one rootfs request"
    )
    parser.add_argument("--build-request", required=True, type=Path)
    parser.add_argument("--build-receipt", required=True, type=Path)
    parser.add_argument("--candidate-root", required=True, type=Path)
    parser.add_argument("--fresh-evidence", required=True, type=Path)
    parser.add_argument("--relocated-evidence", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--evidence-id", required=True)
    args = parser.parse_args(argv)

    if sys.version.split()[0] != "3.14.7":
        raise RuntimeError("rootfs component qualification requires CPython 3.14.7")
    if sys.executable != "/usr/local/bin/python3.14":
        raise RuntimeError("rootfs component qualification requires direct AR Python")
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("rootfs component qualification refuses a venv")

    request = validate_portable_rootfs_build_request(
        _load(args.build_request, "rootfs build request")
    )
    receipt = validate_portable_rootfs_build_receipt(
        _load(args.build_receipt, "rootfs build receipt")
    )
    independently_observed = create_portable_rootfs_build_receipt(
        request,
        candidate_root=args.candidate_root,
        receipt_candidate_root=receipt["candidate_root"],
        built_at_ns=receipt["built_at_ns"],
    )
    if independently_observed != receipt:
        raise RuntimeError("independent candidate hashes differ from builder receipt")

    immutable_request_path = Path(IMMUTABLE_BUILD_REQUEST_PATH)
    immutable_graph_path = Path(IMMUTABLE_GRAPH_RECEIPT_PATH)
    immutable_request = validate_portable_rootfs_build_request(
        _load(immutable_request_path, "immutable rootfs build request")
    )
    if immutable_request != request:
        raise RuntimeError("running immutable request differs from builder request")
    if _sha256(immutable_request_path) != receipt["immutable_request_sha256"]:
        raise RuntimeError(
            "running immutable request bytes differ from builder receipt"
        )
    if _sha256(immutable_graph_path) != receipt["immutable_graph_receipt_sha256"]:
        raise RuntimeError("running immutable graph receipt differs from builder receipt")

    graph = SharedPythonGraph()
    plan = graph.plan(request["shared_python_group_ids"])
    if (
        plan["execution_ready"] is not True
        or plan["plan_digest"] != request["shared_python_plan_digest"]
    ):
        raise RuntimeError("installed shared Python graph differs from request")
    observation = graph.observe(request["shared_python_group_ids"])
    graph_receipt = _load(immutable_graph_path, "immutable graph receipt")
    _assert_graph_receipt(graph_receipt, request, observation)

    dependency_observation = None
    if request["component_request"]["schema_version"] == 2:
        dependency_observation = observe_mixed_runtime_dependencies(
            request["component_request"],
            catalog=load_optional_component_catalog(),
            graph=graph,
            repository_root=resolve_product_source_root(),
        )

    installed_build_id_path = Path("/etc/agent-rocko-build-id")
    if (
        installed_build_id_path.is_symlink()
        or not installed_build_id_path.is_file()
        or not 1 <= installed_build_id_path.stat().st_size <= 257
    ):
        raise RuntimeError("running Linux build identity is missing or unsafe")
    installed_build_id = installed_build_id_path.read_text(encoding="ascii").strip()
    if installed_build_id != receipt["candidate_build_id"]:
        raise RuntimeError("running Linux build identity differs from candidate")
    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "check"],
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )
    if pip_check.returncode != 0:
        raise RuntimeError("pip check did not pass")
    fresh = _profile(
        args.fresh_evidence,
        qualification="agent-rocko-fresh-portable-rootfs",
        rootfs_sha256=receipt["rootfs_sha256"],
    )
    _profile(
        args.relocated_evidence,
        qualification="agent-rocko-relocated-portable-backend",
        rootfs_sha256=receipt["rootfs_sha256"],
    )
    cleanup = fresh.get("cleanup")
    if (
        not isinstance(cleanup, Mapping)
        or cleanup.get("open_ports") != []
        or cleanup.get("owned_process_survivors") != []
    ):
        raise RuntimeError("fresh portable evidence did not prove owned cleanup")
    evidence = create_rootfs_component_qualification_evidence(
        request,
        receipt,
        evidence_id=args.evidence_id,
        qualified_at_ns=time.time_ns(),
        python_version=sys.version.split()[0],
        python_executable=sys.executable,
        direct_python=True,
        virtual_environment_active=False,
        dependency_observation=dependency_observation,
        checks={
            "fresh_portable": True,
            "relocated_runtime": True,
            "pip_check": True,
            "graph_environment": True,
            "immutable_request": True,
            "immutable_graph_receipt": True,
            "owned_cleanup": True,
        },
    )
    _write(args.evidence, evidence)
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
