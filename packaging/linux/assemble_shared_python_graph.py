"""Assemble selected qualified groups into a disposable Agent Rocko image."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from agent_rocko.shared_dependency_graph import SharedPythonGraph
from agent_rocko.rootfs_component_lifecycle import (
    validate_portable_rootfs_build_request,
)


def _groups(value: str) -> list[str]:
    groups = [item.strip() for item in value.split(",") if item.strip()]
    if len(groups) != len(set(groups)) or len(groups) > 32:
        raise ValueError("groups must contain 0..32 unique comma-separated ids")
    return groups


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_lifecycle_request(
    path: Path, graph: SharedPythonGraph, selected: Sequence[str]
) -> Mapping[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("rootfs component build request must be a real file")
    if not 1 <= path.stat().st_size <= 1024 * 1024:
        raise RuntimeError("rootfs component build request exceeds its byte bound")
    payload = path.read_bytes()
    request = validate_portable_rootfs_build_request(json.loads(payload))
    if list(selected) != request["shared_python_group_ids"]:
        raise RuntimeError("shared Python groups differ from the exact build request")
    plan = graph.plan(selected)
    if (
        plan["execution_ready"] is not True
        or plan["plan_digest"] != request["shared_python_plan_digest"]
    ):
        raise RuntimeError("shared Python graph differs from the exact build request")
    repository_root = Path(__file__).resolve().parents[2]
    resolved_root = repository_root.resolve(strict=True)
    for lock in request["exact_lock_hashes"]:
        relative = Path(*lock["relative_path"].split("/"))
        target = repository_root / relative
        current = repository_root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise RuntimeError("approved rootfs lock cannot traverse a link")
        if not target.is_file() or resolved_root not in target.resolve(strict=True).parents:
            raise RuntimeError("approved rootfs lock escaped or is unavailable")
        if _file_sha256(target) != lock["sha256"]:
            raise RuntimeError(f"approved rootfs lock changed: {lock['owner_id']}")
    return request


def _atomic_report(path: Path, value: Mapping[str, Any]) -> None:
    parent = path.parent.resolve(strict=True)
    if parent.is_symlink() or not parent.is_dir():
        raise RuntimeError("report parent must be a real directory")
    if path.exists() or path.is_symlink():
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise RuntimeError("report target must be a regular file")
    raw = (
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
        prefix=".shared-python-graph.", suffix=".tmp", dir=parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _execute(graph: SharedPythonGraph, plan: Mapping[str, Any]) -> dict[str, Any]:
    if os.name != "posix" or not sys.platform.startswith("linux"):
        raise RuntimeError("shared Python assembly executes only in Agent Rocko Linux")
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise RuntimeError("shared Python image assembly requires the image builder user")
    if os.environ.get("AR_IMAGE_BUILD") != "1":
        raise RuntimeError("shared Python assembly is restricted to disposable image builds")
    if sys.version.split()[0] != "3.14.7":
        raise RuntimeError("shared Python assembly requires direct CPython 3.14.7")
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("shared Python assembly refuses virtual environments")
    if not plan["execution_ready"]:
        raise RuntimeError("selected shared Python groups are not all qualified")
    requirements = list(plan["requirements"])
    wheels = graph.verified_wheel_paths(plan)
    # Explicit verified wheel paths cannot be substituted by an index candidate;
    # the unchanged exact constraints still govern their transitive requirements.
    requirements = [os.fspath(wheels[exact.split("==", 1)[0]])
                    if exact.split("==", 1)[0] in wheels else exact
                    for exact in requirements]
    install_command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--break-system-packages",
        "--disable-pip-version-check",
        "--no-cache-dir",
        "--constraint",
        os.fspath(graph.constraints_path),
        *requirements,
    ]
    if requirements:
        subprocess.run(install_command, check=True, shell=False)
    subprocess.run(
        [sys.executable, "-m", "pip", "check"], check=True, shell=False
    )
    observed = graph.observe(
        [item["id"] for item in plan["selected_groups"]]
    )
    if not observed["environment_ready"]:
        raise RuntimeError("assembled shared Python graph failed exact observation")
    return observed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Plan or assemble qualified one-Python groups in an AR image"
    )
    parser.add_argument("--groups", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--lifecycle-request", type=Path)
    args = parser.parse_args(argv)

    graph = SharedPythonGraph()
    selected = _groups(args.groups)
    plan = graph.plan(selected)
    if args.lifecycle_request is not None:
        if not args.execute:
            raise RuntimeError("rootfs lifecycle request requires exact image execution")
        _validate_lifecycle_request(args.lifecycle_request, graph, selected)
    result: dict[str, Any] = {
        "schema_version": 1,
        "mode": "execute" if args.execute else "plan",
        "plan": plan,
        "executed": False,
        "environment": None,
    }
    if args.execute:
        result["environment"] = _execute(graph, plan)
        result["executed"] = True
    if args.report is not None:
        _atomic_report(args.report, result)
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
