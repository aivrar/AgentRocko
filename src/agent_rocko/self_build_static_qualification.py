"""Host-owned static qualification checks for sealed Agent Rocko candidates.

This executable inspects candidate bytes without importing or executing candidate
Python.  It is intentionally standard-library-only so a candidate cannot replace
the checker or influence it through a dependency environment.
"""

from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
import hashlib
import json
import stat
import sys
import tokenize
import tomllib
from pathlib import Path
from typing import Any


MAX_CHECK_FILES = 50_000
MAX_CHECK_BYTES = 512 * 1024 * 1024
MAX_CHECK_FILE_BYTES = 4 * 1024 * 1024
# Source168: only the checkers write qualification results. Candidate code elsewhere that names a marker is refused.
_RESULT_MARKERS = ("ROCKO_BEHAVIOR_RESULT", "ROCKO_BEHAVIOR_ALONE", "ROCKO_BASELINE_RESULT")
_RESULT_WRITERS = frozenset("src/agent_rocko/" + name + ".py" for name in (
    "self_build_regression_checks", "self_build_behavioral_qualification", "self_build_baseline_checks",
    "self_build_static_qualification"))
_LOCK_PATHS = (
    "packaging/linux/requirements/qualified-core-cp314.lock",
    "packaging/linux/requirements/qualified-foundation-cp314.lock",
)
_REQUIRED_PATHS = (
    "pyproject.toml",
    "src/agent_rocko",
    "config/product/agent-rocko.json",
    "config/product/application-services.json",
    "contracts",
    "engines",
    "packaging",
    "native",
)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inside(root: Path, relative: str) -> Path:
    candidate = root.joinpath(*relative.split("/"))
    if candidate.is_symlink():
        raise ValueError(f"candidate path is a symlink: {relative}")
    resolved = candidate.resolve(strict=True)
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"candidate path escaped its root: {relative}")
    return resolved


def _files(root: Path, relative: str, suffix: str) -> tuple[Path, ...]:
    start = _inside(root, relative)
    rows: list[Path] = []
    total = 0
    for path in sorted(start.rglob(f"*{suffix}")):
        metadata = path.lstat()
        mode = metadata.st_mode
        if stat.S_ISLNK(mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
            raise ValueError("candidate source contains a non-regular file")
        if not suffix and stat.S_ISDIR(mode):
            continue  # Package-data discovery includes real nested directories.
        if not stat.S_ISREG(mode):
            raise ValueError("candidate source contains a non-regular file")
        size = path.stat().st_size
        if size > MAX_CHECK_FILE_BYTES:
            raise ValueError("candidate source file exceeds the static-check limit")
        total += size
        rows.append(path)
        if len(rows) > MAX_CHECK_FILES or total > MAX_CHECK_BYTES:
            raise ValueError("candidate source exceeds the static-check limits")
    if not rows:
        raise ValueError(f"candidate contains no {suffix} files under {relative}")
    return tuple(rows)


def _dependency_lock_sha256(root: Path) -> str:
    rows = [
        {"path": relative, "sha256": _file_sha256(_inside(root, relative))}
        for relative in _LOCK_PATHS
    ]
    return hashlib.sha256(_canonical_json(rows)).hexdigest()


def _check_python(root: Path) -> dict[str, Any]:
    files = tuple(
        path
        for relative in ("src/agent_rocko", "packaging", "engines")
        for path in _files(root, relative, ".py")
    )
    # Each root is bounded independently above; enforce the combined budget
    # before reading or compiling any of the candidate's source bytes.
    if len(files) > MAX_CHECK_FILES or sum(path.stat().st_size for path in files) > MAX_CHECK_BYTES:
        raise ValueError("candidate Python exceeds the static-check limits")
    total = 0
    for path in files:
        with tokenize.open(path) as stream:
            source = stream.read()
        relative = path.relative_to(root).as_posix()
        compile(source, relative, "exec")
        if (relative.startswith("src/agent_rocko/") and relative not in _RESULT_WRITERS
                and any(marker in source for marker in _RESULT_MARKERS)):
            raise ValueError(f"candidate code outside the qualification checkers names a qualification result "
                             f"marker: {relative}")
        total += path.stat().st_size
    if len(files) > MAX_CHECK_FILES or total > MAX_CHECK_BYTES:
        raise ValueError("candidate Python exceeds the static-check limits")
    return {
        "check": "python",
        "source_roots": ["src/agent_rocko", "packaging", "engines"],
        "file_count": len(files),
        "total_bytes": total,
    }


def _check_product(
    root: Path, *, expected_dependency_lock_sha256: str
) -> dict[str, Any]:
    for relative in _REQUIRED_PATHS:
        _inside(root, relative)
    pyproject = tomllib.loads(_inside(root, "pyproject.toml").read_text("utf-8"))
    project = pyproject.get("project")
    if not isinstance(project, dict) or project.get("name") != "agent-rocko":
        raise ValueError("candidate pyproject does not identify agent-rocko")
    _check_regression_package_data(root, pyproject)

    manifest = json.loads(
        _inside(root, "config/product/agent-rocko.json").read_text("utf-8")
    )
    product = manifest.get("product") if isinstance(manifest, dict) else None
    if not isinstance(product, dict) or product.get("service_id") != "agent_rocko":
        raise ValueError("candidate product manifest has the wrong service identity")
    distribution = product.get("distribution")
    if not isinstance(distribution, dict) or distribution.get("target_os") != "linux":
        raise ValueError("candidate product manifest is not the Linux distribution")
    ingress = product.get("ingress")
    if (
        not isinstance(ingress, dict)
        or ingress.get("port") != 10190
        or ingress.get("public_endpoint_count") != 1
    ):
        raise ValueError("candidate product manifest changed the unified ingress")

    catalog = json.loads(
        _inside(root, "config/product/application-services.json").read_text("utf-8")
    )
    services = catalog.get("capabilities") if isinstance(catalog, dict) else None
    if not isinstance(services, list) or not services:
        raise ValueError("candidate application-service catalog is empty")
    capability_ids = [
        item.get("capability_id") for item in services if isinstance(item, dict)
    ]
    if len(capability_ids) != len(services) or any(
        not isinstance(item, str) or not item for item in capability_ids
    ):
        raise ValueError("candidate application-service capability IDs are invalid")
    if len(set(capability_ids)) != len(capability_ids):
        raise ValueError("candidate application-service capability IDs are duplicated")

    lock_sha256 = _dependency_lock_sha256(root)
    if lock_sha256 != expected_dependency_lock_sha256:
        raise ValueError("candidate changed the qualified dependency locks")
    return {
        "check": "product",
        "capability_count": len(capability_ids),
        "dependency_lock_sha256": lock_sha256,
    }


def _check_regression_package_data(root: Path, pyproject: dict) -> None:
    """Reject test helpers that work from source but disappear from installation.

    Use explicit setuptools package-data declarations and standard pathlib globs;
    do not import candidate setup code or infer packaging from a source checkout.
    """
    package_root = root / "src/agent_rocko"
    regression_root = package_root / "self_build_tests"
    if not regression_root.exists():
        return
    helpers = {path for path in _files(root, "src/agent_rocko/self_build_tests", "")
               if path.suffix not in {".py", ".pyc"}}
    if not helpers:
        return
    config = pyproject.get("tool", {}).get("setuptools", {})
    selected = {}
    for field in ("package-data", "exclude-package-data"):
        declarations = config.get(field, {})
        if not isinstance(declarations, dict):
            raise ValueError("setuptools package-data declarations must be tables")
        matches = set()
        for package, directory in (("agent_rocko", package_root),
                                   ("agent_rocko.self_build_tests", regression_root)):
            patterns = declarations.get(package, []) + declarations.get("*", [])
            if not isinstance(patterns, list) or len(patterns) > 256:
                raise ValueError("package-data patterns exceed the supported bound")
            for pattern in patterns:
                if (not isinstance(pattern, str) or not pattern or "\\" in pattern
                        or Path(pattern).is_absolute() or ".." in Path(pattern).parts):
                    raise ValueError("package-data pattern must stay inside its package")
                if field == "exclude-package-data":
                    matches.update(
                        path for path in helpers
                        if fnmatchcase(path.relative_to(directory).as_posix(), pattern)
                    )
                else:
                    matches.update(path for path in directory.glob(pattern) if path in helpers)
        selected[field] = matches
    missing = helpers - (selected["package-data"] - selected["exclude-package-data"])
    if missing:
        path = min(missing).relative_to(root).as_posix()
        raise ValueError(f"regression helper is missing from package-data: {path}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-root", required=True)
    parser.add_argument("--check", choices=("product", "python"), required=True)
    parser.add_argument("--expected-dependency-lock-sha256", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        requested = Path(args.candidate_root)
        if requested.is_symlink():
            raise ValueError("candidate root cannot be a symlink")
        root = requested.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("candidate root must be a real directory")
        if args.check == "python":
            details = _check_python(root)
        else:
            details = _check_product(
                root,
                expected_dependency_lock_sha256=args.expected_dependency_lock_sha256,
            )
        sys.stdout.buffer.write(
            _canonical_json({"schema_version": 1, "status": "passed", **details})
            + b"\n"
        )
        return 0
    except (OSError, UnicodeError, ValueError, SyntaxError, json.JSONDecodeError) as exc:
        sys.stdout.buffer.write(
            _canonical_json(
                {
                    "schema_version": 1,
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "message": str(exc)[:2048],
                }
            )
            + b"\n"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
