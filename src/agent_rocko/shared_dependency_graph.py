"""Strict one-Python dependency-graph planning and runtime observation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import zipfile
from email.parser import BytesParser
from importlib import metadata
from pathlib import Path, PurePosixPath
from sysconfig import get_path
from typing import Any, Mapping, Sequence

from .bounded_json import read_bounded_json


SHARED_PYTHON_GRAPH_SCHEMA_VERSION = "1.1.0"
MAX_SHARED_PYTHON_GRAPH_BYTES = 512 * 1024
MAX_REQUIREMENTS_LOCK_BYTES = 512 * 1024
MAX_SHARED_PYTHON_GROUPS = 32
MAX_SHARED_PYTHON_ROOTS = 512
# The foundation constraint closure includes transitive dependencies for every
# optional shared group. Keep it bounded separately from owners/limitations.
MAX_REQUIREMENTS_LOCK_PINS = 1024

_SOURCE_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_GRAPH = _SOURCE_ROOT / "config/product/shared-python-graph.json"
_GROUP_ID = re.compile(r"^python\.[a-z0-9]+(?:[._-][a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REQUIREMENT = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]{0,127})==([^\s;]{1,128})$"
)
_WHEEL_FILENAME = re.compile(
    r"^([A-Za-z0-9_]+)-([A-Za-z0-9_.+]+)-"
    r"(?:py[23](?:\.py3)?-none-any|py3-none-manylinux1_x86_64|cp314-cp314-linux_x86_64|"
    r"cp314-cp314-manylinux2014_x86_64\.manylinux_2_17_x86_64|"
    r"cp314-cp314-manylinux_2_28_x86_64|"
    r"cp314-cp314-manylinux_2_(?:24|27)_x86_64\.manylinux_2_28_x86_64|"
    r"cp(?:38|310)-abi3-manylinux_2_28_x86_64|"
    r"cp(?:38|39)-abi3-manylinux_2_17_x86_64\.manylinux2014_x86_64)\.whl$"
)
_WHEEL_PREFIX = "config/product/python-wheels/"
# The qualified vLLM CUDA wheel is 300 MiB. Hashing remains streamed in 1 MiB chunks.
MAX_SHARED_PYTHON_WHEEL_BYTES = 512 * 1024 * 1024


def _payload_wheel(row: Mapping[str, Any]) -> Path | None:
    """Baby step 8 (W2): a wheel in none of the image's homes, from the payload home (store, folder, address), size-
    and hash-checked; None when AR_PAYLOAD_HOME is 0 or when the row is not a payload wheel. The caller checks the
    wheel again itself (W2a C2)."""
    from .payload_home import PayloadFile, PayloadHome, PayloadRefused, enabled
    if not enabled():
        return None
    try:
        item = PayloadFile.from_product_path(row["relative_path"], row["sha256"], row["bytes"])
    except ValueError:
        return None
    if item is None:
        return None
    try:
        return PayloadHome.from_environment(operation_log=_payload_log()).fetch(item)
    except PayloadRefused as refusal:
        prefix = f"qualified wheel is unavailable: {row['package']}. " if refusal.reason == "not_found" else ""
        raise SharedPythonGraphError(prefix + str(refusal)) from None


_PAYLOAD_LOGS: dict[Path, Any] = {}


def _payload_log() -> Any:
    """AR's main log, as cli.py opens it; one instance per folder in this process. W2a M2: another process writing
    the same folder is safe (every append, rotation and compression rename is under the folder's operations.lock
    flock; the constructor itself touches nothing on disk)."""
    try:
        root = Path(os.environ.get("AR_LOG_ROOT", "/var/log/agent-rocko"))
        if not root.is_dir() or root.is_symlink():
            return None
        if root not in _PAYLOAD_LOGS:
            from .operation_debug_log import OperationDebugLog
            _PAYLOAD_LOGS[root] = OperationDebugLog(root)
        return _PAYLOAD_LOGS[root]
    except Exception:  # noqa: BLE001 - no log is no reason to fail an install.
        return None


class SharedPythonGraphError(ValueError):
    """The shared direct-Python graph or a requested plan is unsafe."""


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _normalized_package(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _real_file(path: Path, description: str) -> Path:
    if path.is_symlink() or not path.is_file():
        raise SharedPythonGraphError(f"{description} must be a real file")
    return path


def _config_path() -> Path:
    candidates = (
        _SOURCE_GRAPH,
        Path(__file__).resolve().parent.parent
        / "agent_rocko_config/product/shared-python-graph.json",
        Path(get_path("data"))
        / "agent_rocko_config/product/shared-python-graph.json",
        Path("/usr/local/share/agent-rocko/source/config/product/shared-python-graph.json"),
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return _SOURCE_GRAPH


def _lock_path(relative: str) -> Path:
    name = Path(relative).name
    candidates = (
        _SOURCE_ROOT / relative,
        Path(get_path("data")) / "agent_rocko_requirements" / name,
        Path("/usr/local/share/agent-rocko/source") / relative,
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    raise SharedPythonGraphError(f"shared Python lock is unavailable: {name}")


def _strict_object(
    value: Any, fields: frozenset[str], description: str
) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise SharedPythonGraphError(f"{description} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise SharedPythonGraphError(f"{description} is missing {missing[0]!r}")
    if unknown:
        raise SharedPythonGraphError(f"{description} has unknown field {unknown[0]!r}")
    return value


def _bounded_text(value: Any, description: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 2048:
        raise SharedPythonGraphError(f"{description} must be bounded nonempty text")
    return value


def _text_list(value: Any, description: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_SHARED_PYTHON_ROOTS:
        raise SharedPythonGraphError(f"{description} must be a bounded array")
    result: list[str] = []
    for index, item in enumerate(value):
        text = _bounded_text(item, f"{description}[{index}]")
        if text is None:
            raise SharedPythonGraphError(f"{description}[{index}] cannot be null")
        if text in result:
            raise SharedPythonGraphError(f"{description} contains duplicate text")
        result.append(text)
    return result


def _parse_lock(path: Path, expected_sha256: str) -> dict[str, str]:
    _real_file(path, "shared Python lock")
    if _file_sha256(path) != expected_sha256:
        raise SharedPythonGraphError(f"shared Python lock hash differs: {path.name}")
    raw = path.read_bytes()
    if len(raw) > MAX_REQUIREMENTS_LOCK_BYTES:
        raise SharedPythonGraphError("shared Python lock exceeds its byte limit")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise SharedPythonGraphError("shared Python lock must be UTF-8") from exc
    result: dict[str, str] = {}
    for line_number, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _REQUIREMENT.fullmatch(line)
        if match is None:
            raise SharedPythonGraphError(
                f"{path.name}:{line_number} is not an exact package pin"
            )
        name = _normalized_package(match.group(1))
        if name in result:
            raise SharedPythonGraphError(f"{path.name} repeats package {name}")
        result[name] = match.group(2)
        if len(result) > MAX_REQUIREMENTS_LOCK_PINS:
            raise SharedPythonGraphError("shared Python lock has too many roots")
    if not result:
        raise SharedPythonGraphError("shared Python lock contains no roots")
    return result


def _validate_wheel_input(value: Any) -> dict[str, Any]:
    row = _strict_object(value, frozenset({
        "package", "version", "relative_path", "bytes", "sha256",
    }), "shared Python wheel")
    package = _bounded_text(row["package"], "wheel package")
    version = _bounded_text(row["version"], "wheel version")
    relative = _bounded_text(row["relative_path"], "wheel relative_path")
    if (package != _normalized_package(str(package))
            or _REQUIREMENT.fullmatch(f"{package}=={version}") is None):
        raise SharedPythonGraphError("wheel package/version is not an exact normalized pin")
    path = PurePosixPath(str(relative))
    match = _WHEEL_FILENAME.fullmatch(path.name)
    if (not relative or not relative.startswith(_WHEEL_PREFIX)
            or len(path.parts) != 4 or path.as_posix() != relative or match is None
            or _normalized_package(match.group(1)) != package or match.group(2) != version):
        raise SharedPythonGraphError("wheel must name its exact universal or CPython 3.14 Linux x86-64 artifact")
    if (isinstance(row["bytes"], bool) or not isinstance(row["bytes"], int)
            or not 1 <= row["bytes"] <= MAX_SHARED_PYTHON_WHEEL_BYTES
            or not isinstance(row["sha256"], str) or _SHA256.fullmatch(row["sha256"]) is None):
        raise SharedPythonGraphError("wheel bytes or SHA-256 is invalid")
    return dict(row)


def validate_shared_python_graph(value: Any) -> dict[str, Any]:
    root = _strict_object(
        value,
        frozenset({"schema_version", "product_id", "python", "assembly", "groups"}),
        "shared Python graph",
    )
    if not isinstance(root["schema_version"], str) or root["schema_version"] not in {"1.0.0", SHARED_PYTHON_GRAPH_SCHEMA_VERSION}:
        raise SharedPythonGraphError("shared Python graph version is unsupported")
    if root["product_id"] != "agent-rocko":
        raise SharedPythonGraphError("shared Python graph product is not Agent Rocko")
    python = _strict_object(
        root["python"],
        frozenset({"version", "installation_mode", "virtual_environment_policy"}),
        "shared Python graph Python policy",
    )
    if python != {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment_policy": "forbidden_for_qualified_groups",
    }:
        raise SharedPythonGraphError("shared Python graph must target direct CPython 3.14.7")
    assembly = _strict_object(
        root["assembly"],
        frozenset(
            {
                "activation",
                "live_runtime_mutation",
                "automatic_download",
                "constraints",
                "constraints_sha256",
            }
        ),
        "shared Python graph assembly",
    )
    if assembly["activation"] != "immutable_candidate_rootfs_replacement":
        raise SharedPythonGraphError("shared Python graph activation is unsupported")
    if assembly["live_runtime_mutation"] is not False:
        raise SharedPythonGraphError("live Python graph mutation must remain disabled")
    if assembly["automatic_download"] is not False:
        raise SharedPythonGraphError("automatic Python graph downloads must remain disabled")
    constraints = _bounded_text(assembly["constraints"], "constraints")
    constraints_sha256 = _bounded_text(
        assembly["constraints_sha256"], "constraints_sha256"
    )
    if constraints is None or constraints_sha256 is None:
        raise SharedPythonGraphError("constraints and constraints_sha256 cannot be null")
    if Path(constraints).is_absolute() or ".." in Path(constraints).parts:
        raise SharedPythonGraphError("constraints must be a repository-relative path")
    if _SHA256.fullmatch(constraints_sha256) is None:
        raise SharedPythonGraphError("constraints_sha256 is invalid")
    groups = root["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= MAX_SHARED_PYTHON_GROUPS:
        raise SharedPythonGraphError("shared Python groups must be a bounded array")
    seen: set[str] = set()
    for index, item in enumerate(groups):
        wheel_fields = ({"wheel_inputs"} if root["schema_version"] == "1.1.0"
                        and isinstance(item, dict) and "wheel_inputs" in item else set())
        group = _strict_object(
            item,
            frozenset(
                {
                    "id",
                    "display_name",
                    "qualification_status",
                    "roots_lock",
                    "roots_lock_sha256",
                    "owners",
                    "limitations",
                }
            ) | wheel_fields,
            f"shared Python group {index}",
        )
        group_id = _bounded_text(group["id"], f"group {index} id")
        if group_id is None:
            raise SharedPythonGraphError(f"group {index} id cannot be null")
        if _GROUP_ID.fullmatch(group_id) is None or group_id in seen:
            raise SharedPythonGraphError(f"group {index} has an invalid or duplicate id")
        seen.add(group_id)
        _bounded_text(group["display_name"], f"group {group_id} display_name")
        qualification = group["qualification_status"]
        if not isinstance(qualification, str) or qualification not in {"qualified", "pending_ar_qualification"}:
            raise SharedPythonGraphError(f"group {group_id} qualification is unsupported")
        lock = _bounded_text(group["roots_lock"], "roots_lock", nullable=True)
        lock_sha256 = _bounded_text(
            group["roots_lock_sha256"], "roots_lock_sha256", nullable=True
        )
        if qualification == "qualified":
            if lock is None or lock_sha256 is None or _SHA256.fullmatch(lock_sha256) is None:
                raise SharedPythonGraphError(f"qualified group {group_id} needs an exact lock")
            if Path(lock).is_absolute() or ".." in Path(lock).parts:
                raise SharedPythonGraphError(f"group {group_id} lock must be relative")
        elif lock is not None or lock_sha256 is not None:
            raise SharedPythonGraphError(f"pending group {group_id} cannot name a lock")
        _text_list(group["owners"], f"group {group_id} owners")
        _text_list(group["limitations"], f"group {group_id} limitations")
        wheels = group.get("wheel_inputs", [])
        if not isinstance(wheels, list) or len(wheels) > 32:
            raise SharedPythonGraphError("wheel inputs must be a bounded array")
        if wheels and qualification != "qualified":
            raise SharedPythonGraphError("pending groups cannot carry wheel inputs")
        names = [_validate_wheel_input(row)["package"] for row in wheels]
        if len(names) != len(set(names)):
            raise SharedPythonGraphError("group repeats a wheel package")
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def load_shared_python_graph(path: str | Path | None = None) -> dict[str, Any]:
    selected = _real_file(Path(path) if path is not None else _config_path(), "graph config")
    value = read_bounded_json(selected, max_bytes=MAX_SHARED_PYTHON_GRAPH_BYTES)
    return validate_shared_python_graph(value)


class SharedPythonGraph:
    """Plan exact unions and observe them without importing optional engines."""

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        self.config = validate_shared_python_graph(
            config if config is not None else load_shared_python_graph()
        )
        self.groups = {item["id"]: item for item in self.config["groups"]}
        assembly = self.config["assembly"]
        self.constraints_path = _lock_path(str(assembly["constraints"]))
        self.constraints = _parse_lock(
            self.constraints_path, str(assembly["constraints_sha256"])
        )
        self.roots: dict[str, dict[str, str]] = {}
        self.wheel_inputs: dict[str, dict[str, Any]] = {}
        for group_id, group in self.groups.items():
            if group["qualification_status"] != "qualified":
                continue
            roots = _parse_lock(
                _lock_path(str(group["roots_lock"])), str(group["roots_lock_sha256"])
            )
            for package, version in roots.items():
                constrained = self.constraints.get(package)
                if constrained != version:
                    raise SharedPythonGraphError(
                        f"{group_id} root {package} differs from the qualified constraints"
                    )
            self.roots[group_id] = roots
            for wheel in group.get("wheel_inputs", []):
                package = wheel["package"]
                if roots.get(package) != wheel["version"]:
                    raise SharedPythonGraphError("wheel input differs from its group's exact root")
                prior = self.wheel_inputs.setdefault(package, dict(wheel))
                if prior != wheel:
                    raise SharedPythonGraphError("groups disagree about an exact wheel input")

    def plan(self, group_ids: Sequence[str] | None = None) -> dict[str, Any]:
        selected = sorted(self.groups if group_ids is None else group_ids)
        if len(selected) > MAX_SHARED_PYTHON_GROUPS or len(selected) != len(set(selected)):
            raise SharedPythonGraphError("shared Python group selection is invalid")
        unknown = sorted(set(selected) - set(self.groups))
        if unknown:
            raise SharedPythonGraphError(f"unknown shared Python group: {unknown[0]}")
        if "python.vllm-runtime" in selected and "python.accelerated-inference" not in selected:
            raise SharedPythonGraphError(
                "python.vllm-runtime requires python.accelerated-inference for its exact support wheels"
            )
        packages: dict[str, str] = {}
        ownership: dict[str, list[str]] = {}
        blockers: list[dict[str, str]] = []
        group_rows: list[dict[str, Any]] = []
        for group_id in selected:
            group = self.groups[group_id]
            if group["qualification_status"] != "qualified":
                blockers.append(
                    {
                        "group_id": group_id,
                        "code": "pending_ar_qualification",
                        "message": "The group has no qualified exact CPython 3.14.7 roots lock",
                    }
                )
                roots: dict[str, str] = {}
            else:
                roots = self.roots[group_id]
            for package, version in roots.items():
                observed = packages.setdefault(package, version)
                if observed != version:
                    raise SharedPythonGraphError(
                        f"selected groups require incompatible versions of {package}"
                    )
                ownership.setdefault(package, []).append(group_id)
            group_rows.append(
                {
                    "id": group_id,
                    "qualification_status": group["qualification_status"],
                    "root_count": len(roots),
                    "owners": list(group["owners"]),
                    "limitations": list(group["limitations"]),
                }
            )
        requirements = [f"{name}=={packages[name]}" for name in sorted(packages)]
        result: dict[str, Any] = {
            "schema_version": 1,
            "product_id": "agent-rocko",
            "python": dict(self.config["python"]),
            "selected_groups": group_rows,
            "requirements": requirements,
            "unique_root_count": len(requirements),
            "deduplicated_root_count": sum(len(self.roots.get(item, {})) for item in selected)
            - len(requirements),
            "shared_roots": [
                {"package": package, "groups": ownership[package]}
                for package in sorted(ownership)
                if len(ownership[package]) > 1
            ],
            "blockers": blockers,
            "execution_ready": not blockers,
            "executes_commands": False,
            "downloads_dependencies": False,
            "activation": self.config["assembly"]["activation"],
            "live_runtime_mutation": False,
            "automatic_download": False,
            "constraints_sha256": self.config["assembly"]["constraints_sha256"],
        }
        wheels = [self.wheel_inputs[name] for name in sorted(packages)
                  if name in self.wheel_inputs]
        if wheels:
            result["wheel_inputs"] = [dict(row) for row in wheels]
        result["plan_digest"] = "sha256:" + hashlib.sha256(_canonical(result)).hexdigest()
        return result

    def verified_wheel_paths(self, plan: Mapping[str, Any]) -> dict[str, Path]:
        """Verify selected wheel bytes and metadata without importing their code."""
        selected = [item["id"] for item in plan["selected_groups"]]
        if dict(plan) != self.plan(selected):
            raise SharedPythonGraphError("wheel plan differs from the current exact graph")
        result: dict[str, Path] = {}
        for row in plan.get("wheel_inputs", []):
            relative = PurePosixPath(row["relative_path"])
            candidates = (
                (_SOURCE_ROOT, relative.parts),
                (Path(get_path("data")), ("agent_rocko_config", "product", "python-wheels", relative.name)),
                (Path("/usr/local/share/agent-rocko/source"), relative.parts),
            )
            found = None
            for root, parts in candidates:
                current = root
                for part in (None, *parts):
                    if part is not None:
                        current = current / part
                    if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
                        raise SharedPythonGraphError("wheel input traverses a link")
                if current.is_file():
                    found = current
                    break
            if found is None:
                found = _payload_wheel(row)
            if found is None:
                raise SharedPythonGraphError(f"qualified wheel is unavailable: {row['package']}")
            if (found.stat().st_size != row["bytes"]
                    or _file_sha256(found) != row["sha256"]):
                raise SharedPythonGraphError(f"qualified wheel bytes differ: {row['package']}")
            try:
                with zipfile.ZipFile(found) as wheel:
                    # A wheel owns one top-level .dist-info directory. Packages
                    # such as setuptools also carry nested metadata for their
                    # vendored dependencies; those are not this wheel's identity.
                    entries = [item for item in wheel.infolist()
                               if len(PurePosixPath(item.filename).parts) == 2
                               and item.filename.endswith(".dist-info/METADATA")]
                    if len(entries) != 1 or not 1 <= entries[0].file_size <= MAX_REQUIREMENTS_LOCK_BYTES:
                        raise SharedPythonGraphError(
                            f"wheel metadata is missing, duplicate or unbounded: {row['package']}"
                        )
                    metadata_row = BytesParser().parsebytes(wheel.read(entries[0]), headersonly=True)
                names, versions = metadata_row.get_all("Name", []), metadata_row.get_all("Version", [])
                if (len(names) != 1 or len(versions) != 1
                        or _normalized_package(names[0]) != row["package"]
                        or versions[0] != row["version"]):
                    raise SharedPythonGraphError("wheel metadata differs from its exact package/version")
            except (zipfile.BadZipFile, RuntimeError, UnicodeError) as error:
                raise SharedPythonGraphError("qualified wheel metadata is unreadable") from error
            result[row["package"]] = found.resolve(strict=True)
        return result

    def observe(self, group_ids: Sequence[str] | None = None) -> dict[str, Any]:
        plan = self.plan(group_ids)
        packages: list[dict[str, Any]] = []
        for exact in plan["requirements"]:
            package, expected = exact.split("==", 1)
            try:
                installed = metadata.version(package)
            except metadata.PackageNotFoundError:
                installed = None
            packages.append(
                {
                    "package": package,
                    "expected_version": expected,
                    "installed_version": installed,
                    "status": (
                        "missing"
                        if installed is None
                        else "matched" if installed == expected else "version_mismatch"
                    ),
                }
            )
        target_python = self.config["python"]["version"]
        active_venv = sys.prefix != sys.base_prefix or bool(os.environ.get("VIRTUAL_ENV"))
        environment_ready = (
            plan["execution_ready"]
            and sys.version.split()[0] == target_python
            and not active_venv
            and all(item["status"] == "matched" for item in packages)
        )
        return {
            "schema_version": 1,
            "plan_digest": plan["plan_digest"],
            "target_python": target_python,
            "observed_python": sys.version.split()[0],
            "direct_python": not active_venv,
            "virtual_environment_active": active_venv,
            "packages": packages,
            "environment_ready": environment_ready,
            "imports_or_models_loaded": False,
        }


__all__ = [
    "MAX_REQUIREMENTS_LOCK_BYTES",
    "MAX_SHARED_PYTHON_GRAPH_BYTES",
    "SHARED_PYTHON_GRAPH_SCHEMA_VERSION",
    "SharedPythonGraph",
    "SharedPythonGraphError",
    "load_shared_python_graph",
    "validate_shared_python_graph",
]
