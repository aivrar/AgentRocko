"""Closed schema validation, safe archive unpacking, and publish checks for Rocko Apps v1."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import tarfile
from typing import Any, Mapping
import urllib.parse
import zipfile

SCHEMA_VERSION = 1
MAX_MANIFEST_BYTES = 65_536
MAX_MANIFEST_DEPTH = 12
MAX_TOOL_SCHEMA_BYTES = 8_192
MAX_TOOL_SCHEMA_DEPTH = 6
MAX_TOOLS = 64
MAX_COMPONENTS = 32
MAX_REQUIREMENTS = 128
MAX_PERMISSIONS = 16
MAX_ARCHIVE_COMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_EXPANDED_BYTES = 250 * 1024 * 1024
MAX_ARCHIVE_SINGLE_FILE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_FILES = 5_000
MAX_ARCHIVE_COMPRESSION_RATIO = 100.0
DEFAULT_TOOL_ARG_MAX_LENGTH = 16_384
MAX_TOOL_ARG_MAX_LENGTH = 2_097_152
DEFAULT_TOOL_ARG_MAX_ITEMS = 256
MAX_TOOL_ARG_MAX_ITEMS = 2_048
DEFAULT_GITHUB_TOPIC = "agent-rocko-app"

APP_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}\Z")
COMPONENT_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*\Z")
TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}\Z")
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\Z"
)
PYTHON_VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")
PINNED_REQUIREMENT_PATTERN = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]{0,127})==([A-Za-z0-9][A-Za-z0-9._+-]{0,63})\Z"
)
REPO_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,100}\Z")
COMMIT_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}\Z")
GIT_REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}\Z")
PRINTABLE_CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

PERMISSION_VOCABULARY = frozenset(
    {
        "data.read",
        "data.write",
        "workspace.read",
        "workspace.write",
        "network",
        "component.use",
        "gpu.use",
    }
)
HANDLER_VOCABULARY = frozenset({"state.get", "state.put", "state.delete", "python"})
SOURCE_KIND_VOCABULARY = frozenset({"local", "bundled", "github", "wrapped"})
SCHEMA_ALLOWED_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "minimum",
        "maximum",
        "maxLength",
        "maxItems",
        "description",
    }
)
SCHEMA_ALLOWED_TYPES = frozenset(
    {"object", "array", "string", "integer", "number", "boolean"}
)
PRIVATE_TOP_LEVEL_DIRS = frozenset(
    {
        ".venv",
        "data",
        ".rocko",
        "__pycache__",
        ".git",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "state",
        "models",
        "weights",
        "checkpoints",
        "node_modules",
        "cache",
    }
)
_EXCLUDED_ANY_DEPTH_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        ".git",
    }
)
_EXCLUDED_DISTRIBUTABLE_SUFFIXES = (".pyc", ".pyo")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35,45}\b")),
)


class RockoAppError(ValueError):
    """Typed Rocko Apps validation or runtime error with HTTP-compatible status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = dict(details) if details else {}


@dataclass(frozen=True)
class RockoAppPythonSpec:
    version: str
    entrypoint: str
    requirements: tuple[str, ...]
    allow_source_builds: bool = False

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "entrypoint": self.entrypoint,
            "requirements": list(self.requirements),
        }
        if self.allow_source_builds:
            payload["allow_source_builds"] = True
        return payload


@dataclass(frozen=True)
class RockoAppResourcesSpec:
    gpu: bool = False
    min_vram_mb: int = 0
    max_timeout_seconds: int = 3600

    def as_dict(self) -> dict[str, Any]:
        return {
            "gpu": self.gpu,
            "min_vram_mb": self.min_vram_mb,
            "max_timeout_seconds": self.max_timeout_seconds,
        }


@dataclass(frozen=True)
class RockoAppToolSpec:
    name: str
    description: str
    handler: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    permissions: tuple[str, ...]

    @property
    def read_only(self) -> bool:
        return self.handler == "state.get" or (
            self.handler == "python"
            and "data.write" not in self.permissions
            and "workspace.write" not in self.permissions
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "handler": self.handler,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "permissions": list(self.permissions),
            "read_only": self.read_only,
        }


@dataclass(frozen=True)
class RockoAppSourceSpec:
    kind: str
    repository: str | None = None
    commit: str | None = None
    upstream_repository: str | None = None
    upstream_commit: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind}
        if self.repository is not None:
            payload["repository"] = self.repository
        if self.commit is not None:
            payload["commit"] = self.commit
        if self.upstream_repository is not None:
            payload["upstream_repository"] = self.upstream_repository
        if self.upstream_commit is not None:
            payload["upstream_commit"] = self.upstream_commit
        return payload


@dataclass(frozen=True)
class RockoAppManifest:
    schema_version: int
    app_id: str
    name: str
    version: str
    description: str
    tier: int
    uses_rocko_components: tuple[str, ...]
    isolate_from_shared: bool
    python: RockoAppPythonSpec | None
    ui_entrypoint: str
    tools: tuple[RockoAppToolSpec, ...]
    permissions: tuple[str, ...]
    source: RockoAppSourceSpec
    resources: RockoAppResourcesSpec | None = None

    def tool_by_name(self, name: str) -> RockoAppToolSpec | None:
        for item in self.tools:
            if item.name == name:
                return item
        return None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "app_id": self.app_id,
            "name": self.name,
            "version": self.version,
            "tier": self.tier,
            "uses_rocko_components": list(self.uses_rocko_components),
            "isolate_from_shared": self.isolate_from_shared,
            "ui": {"entrypoint": self.ui_entrypoint},
            "tools": [
                {
                    "name": t.name,
                    "description": t.description,
                    "handler": t.handler,
                    "input_schema": t.input_schema,
                    "output_schema": t.output_schema,
                    "permissions": list(t.permissions),
                }
                for t in self.tools
            ],
            "permissions": list(self.permissions),
            "source": self.source.as_dict(),
        }
        if self.description:
            payload["description"] = self.description
        if self.python is not None:
            payload["python"] = self.python.as_dict()
        if self.resources is not None:
            payload["resources"] = self.resources.as_dict()
        return payload


def _no_duplicate_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise RockoAppError("apps.invalid_manifest", f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _check_json_depth(value: Any, *, max_depth: int, depth: int = 0) -> None:
    if depth > max_depth:
        raise RockoAppError(
            "apps.invalid_manifest", f"JSON nesting exceeds limit of {max_depth}"
        )
    if isinstance(value, dict):
        for child in value.values():
            _check_json_depth(child, max_depth=max_depth, depth=depth + 1)
    elif isinstance(value, list):
        for child in value:
            _check_json_depth(child, max_depth=max_depth, depth=depth + 1)


def parse_strict_json_bytes(
    raw: bytes, *, max_bytes: int = MAX_MANIFEST_BYTES, max_depth: int = MAX_MANIFEST_DEPTH
) -> dict[str, Any]:
    if len(raw) > max_bytes:
        raise RockoAppError(
            "apps.too_large",
            f"JSON document exceeds {max_bytes} byte limit",
            status=413,
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RockoAppError("apps.invalid_manifest", "Manifest must be valid UTF-8") from exc
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_no_duplicate_pairs_hook,
            parse_constant=lambda bad: (_ for _ in ()).throw(
                RockoAppError("apps.invalid_manifest", f"Non-finite JSON constant: {bad}")
            ),
        )
    except RockoAppError:
        raise
    except json.JSONDecodeError as exc:
        raise RockoAppError("apps.invalid_manifest", f"Malformed JSON: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise RockoAppError("apps.invalid_manifest", "Manifest root must be a JSON object")
    _check_json_depth(parsed, max_depth=max_depth)
    return parsed


def normalize_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def validate_safe_relative_path(
    raw_path: Any,
    *,
    field: str,
    prefix: str | None = None,
    suffix: str | None = None,
    max_len: int = 240,
) -> str:
    if not isinstance(raw_path, str) or not raw_path or len(raw_path) > max_len:
        raise RockoAppError("apps.invalid_manifest", f"{field} must be a bounded relative path")
    if "\\" in raw_path or raw_path.startswith("/") or "\x00" in raw_path:
        raise RockoAppError("apps.invalid_manifest", f"{field} must use forward-slash relative paths")
    if PRINTABLE_CONTROL_PATTERN.search(raw_path):
        raise RockoAppError("apps.invalid_manifest", f"{field} contains control characters")
    parts = raw_path.split("/")
    for part in parts:
        if not part or part in {".", ".."}:
            raise RockoAppError("apps.invalid_manifest", f"{field} contains invalid path segment")
        stem = part.split(".", 1)[0].upper()
        if stem in WINDOWS_RESERVED_NAMES:
            raise RockoAppError("apps.invalid_manifest", f"{field} uses reserved filename: {part}")
    normalized = "/".join(parts)
    if prefix is not None and not normalized.startswith(prefix):
        raise RockoAppError("apps.invalid_manifest", f"{field} must be located under {prefix}")
    if suffix is not None and not normalized.lower().endswith(suffix):
        raise RockoAppError("apps.invalid_manifest", f"{field} must end with {suffix}")
    return normalized


def _validate_printable_str(value: Any, *, field: str, min_len: int, max_len: int) -> str:
    if not isinstance(value, str):
        raise RockoAppError("apps.invalid_manifest", f"{field} must be a string")
    if len(value) < min_len or len(value) > max_len:
        raise RockoAppError(
            "apps.invalid_manifest", f"{field} length must be between {min_len} and {max_len}"
        )
    if PRINTABLE_CONTROL_PATTERN.search(value):
        raise RockoAppError("apps.invalid_manifest", f"{field} contains disallowed control chars")
    return value


def _validate_repo_slug(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or "/" not in value:
        raise RockoAppError("apps.invalid_manifest", f"{field} must be owner/repo")
    parts = value.split("/")
    if len(parts) != 2:
        raise RockoAppError("apps.invalid_manifest", f"{field} must be owner/repo")
    owner, repo = parts
    if (
        not REPO_SEGMENT_PATTERN.fullmatch(owner)
        or not REPO_SEGMENT_PATTERN.fullmatch(repo)
        or owner in {".", ".."}
        or repo in {".", ".."}
        or repo.lower().endswith((".", ".git"))
    ):
        raise RockoAppError("apps.invalid_manifest", f"{field} is not a valid owner/repo slug")
    return f"{owner}/{repo}"


def _validate_tool_schema(
    schema: Any, *, field: str, depth: int = 0, allow_open_objects: bool = False
) -> dict[str, Any]:
    if depth > MAX_TOOL_SCHEMA_DEPTH:
        raise RockoAppError("apps.invalid_manifest", f"{field} exceeds schema nesting limit")
    if not isinstance(schema, dict):
        raise RockoAppError("apps.invalid_manifest", f"{field} must be a JSON Schema object")
    if depth == 0:
        encoded = json.dumps(schema, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(encoded) > MAX_TOOL_SCHEMA_BYTES:
            raise RockoAppError("apps.invalid_manifest", f"{field} exceeds {MAX_TOOL_SCHEMA_BYTES} bytes")
    unknown = set(schema) - SCHEMA_ALLOWED_KEYS
    if unknown:
        raise RockoAppError(
            "apps.invalid_manifest", f"{field} contains unsupported schema keys: {sorted(unknown)[0]}"
        )
    stype = schema.get("type")
    if stype not in SCHEMA_ALLOWED_TYPES:
        raise RockoAppError("apps.invalid_manifest", f"{field}.type must be a supported JSON type")
    if depth == 0 and stype != "object":
        raise RockoAppError("apps.invalid_manifest", f"{field} root type must be 'object'")
    if stype == "object":
        additional = schema.get("additionalProperties")
        if additional is not False and not (allow_open_objects and additional is True):
            expected = "a boolean" if allow_open_objects else "false"
            raise RockoAppError(
                "apps.invalid_manifest", f"{field} object schema must set additionalProperties: {expected}"
            )
        props = schema.get("properties", {})
        if not isinstance(props, dict) or len(props) > 32:
            raise RockoAppError("apps.invalid_manifest", f"{field}.properties must be an object of <= 32 entries")
        for prop_name, prop_schema in props.items():
            if not isinstance(prop_name, str) or not prop_name or len(prop_name) > 64:
                raise RockoAppError("apps.invalid_manifest", f"{field} has invalid property name")
            _validate_tool_schema(
                prop_schema, field=f"{field}.properties.{prop_name}", depth=depth + 1,
                allow_open_objects=allow_open_objects,
            )
        req = schema.get("required")
        if req is not None:
            if not isinstance(req, list) or any(not isinstance(r, str) or r not in props for r in req):
                raise RockoAppError(
                    "apps.invalid_manifest", f"{field}.required entries must name declared properties"
                )
    elif stype == "array":
        if "maxItems" in schema:
            max_items = schema["maxItems"]
            if isinstance(max_items, bool) or not isinstance(max_items, int) or not (0 <= max_items <= MAX_TOOL_ARG_MAX_ITEMS):
                raise RockoAppError(
                    "apps.invalid_manifest",
                    f"{field}.maxItems must be an integer 0..{MAX_TOOL_ARG_MAX_ITEMS}",
                )
        if "items" in schema:
            _validate_tool_schema(
                schema["items"], field=f"{field}.items", depth=depth + 1,
                allow_open_objects=allow_open_objects,
            )
    elif stype == "string" and "maxLength" in schema:
        max_len = schema["maxLength"]
        if isinstance(max_len, bool) or not isinstance(max_len, int) or not (1 <= max_len <= MAX_TOOL_ARG_MAX_LENGTH):
            raise RockoAppError(
                "apps.invalid_manifest",
                f"{field}.maxLength must be an integer 1..{MAX_TOOL_ARG_MAX_LENGTH}",
            )
    return dict(schema)


def validate_manifest_dict(
    data: Mapping[str, Any], *, expected_app_id: str | None = None
) -> RockoAppManifest:
    if not isinstance(data, Mapping):
        raise RockoAppError("apps.invalid_manifest", "Manifest must be a JSON object")
    allowed_top = {
        "schema_version",
        "app_id",
        "name",
        "version",
        "description",
        "tier",
        "uses_rocko_components",
        "isolate_from_shared",
        "python",
        "resources",
        "ui",
        "tools",
        "permissions",
        "source",
    }
    unknown = sorted(set(data) - allowed_top)
    if unknown:
        raise RockoAppError("apps.invalid_manifest", f"Unknown manifest field: {unknown[0]}")

    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        raise RockoAppError("apps.invalid_manifest", "schema_version must be integer 1")

    app_id = data.get("app_id")
    if not isinstance(app_id, str) or not APP_ID_PATTERN.fullmatch(app_id):
        raise RockoAppError(
            "apps.invalid_manifest",
            "app_id must match ^[a-z0-9][a-z0-9-]{1,63}$",
        )
    if expected_app_id is not None and app_id != expected_app_id:
        raise RockoAppError(
            "apps.invalid_manifest",
            f"app_id '{app_id}' does not match directory name '{expected_app_id}'",
        )

    name = _validate_printable_str(data.get("name"), field="name", min_len=1, max_len=80)
    version = _validate_printable_str(data.get("version"), field="version", min_len=5, max_len=64)
    if not SEMVER_PATTERN.fullmatch(version):
        raise RockoAppError("apps.invalid_manifest", "version must be valid SemVer 2.0")
    description = ""
    if "description" in data and data["description"] is not None:
        description = _validate_printable_str(
            data["description"], field="description", min_len=1, max_len=500
        )

    tier = data.get("tier")
    if isinstance(tier, bool) or tier not in (0, 1, 2):
        raise RockoAppError("apps.invalid_manifest", "tier must be integer 0, 1, or 2")

    raw_components = data.get("uses_rocko_components")
    if not isinstance(raw_components, list) or len(raw_components) > MAX_COMPONENTS:
        raise RockoAppError(
            "apps.invalid_manifest",
            f"uses_rocko_components must be an array of 0..{MAX_COMPONENTS} IDs",
        )
    components: list[str] = []
    seen_components: set[str] = set()
    for comp in raw_components:
        if not isinstance(comp, str) or len(comp) > 128 or not COMPONENT_ID_PATTERN.fullmatch(comp):
            raise RockoAppError("apps.invalid_manifest", f"Invalid Rocko component ID: {comp!r}")
        if comp in seen_components:
            raise RockoAppError("apps.invalid_manifest", f"Duplicate Rocko component ID: {comp}")
        seen_components.add(comp)
        components.append(comp)

    isolate = data.get("isolate_from_shared")
    if not isinstance(isolate, bool):
        raise RockoAppError("apps.invalid_manifest", "isolate_from_shared must be a boolean")

    raw_python = data.get("python")
    python_spec: RockoAppPythonSpec | None = None
    if tier == 0:
        if raw_python is not None:
            raise RockoAppError("apps.invalid_manifest", "Tier 0 apps must not declare python")
        if components:
            raise RockoAppError(
                "apps.invalid_manifest", "Tier 0 apps must have empty uses_rocko_components"
            )
        if isolate:
            raise RockoAppError(
                "apps.invalid_manifest", "Tier 0 apps must set isolate_from_shared: false"
            )
    else:
        if not isinstance(raw_python, Mapping):
            raise RockoAppError("apps.invalid_manifest", f"Tier {tier} apps must declare python object")
        unknown_py = sorted(
            set(raw_python) - {"version", "entrypoint", "requirements", "allow_source_builds"}
        )
        if unknown_py:
            raise RockoAppError("apps.invalid_manifest", f"Unknown python field: {unknown_py[0]}")
        allow_source_builds = raw_python.get("allow_source_builds", False)
        if not isinstance(allow_source_builds, bool):
            raise RockoAppError(
                "apps.invalid_manifest", "python.allow_source_builds must be a boolean"
            )
        py_ver = _validate_printable_str(
            raw_python.get("version"), field="python.version", min_len=5, max_len=16
        )
        if not PYTHON_VERSION_PATTERN.fullmatch(py_ver):
            raise RockoAppError("apps.invalid_manifest", "python.version must be major.minor.patch")
        py_entry = validate_safe_relative_path(
            raw_python.get("entrypoint"),
            field="python.entrypoint",
            prefix="src/",
            suffix=".py",
        )
        raw_reqs = raw_python.get("requirements")
        if not isinstance(raw_reqs, list) or len(raw_reqs) > MAX_REQUIREMENTS:
            raise RockoAppError(
                "apps.invalid_manifest",
                f"python.requirements must be an array of 0..{MAX_REQUIREMENTS} pinned specs",
            )
        reqs: list[str] = []
        seen_dists: set[str] = set()
        for req in raw_reqs:
            if not isinstance(req, str) or len(req) < 3 or len(req) > 192:
                raise RockoAppError("apps.invalid_manifest", f"Invalid requirement string: {req!r}")
            match = PINNED_REQUIREMENT_PATTERN.fullmatch(req)
            if not match:
                raise RockoAppError(
                    "apps.invalid_manifest",
                    f"Requirement '{req}' must use exact name==version format",
                )
            norm = normalize_distribution_name(match.group(1))
            if norm in seen_dists:
                raise RockoAppError(
                    "apps.invalid_manifest", f"Duplicate requirement distribution: {norm}"
                )
            seen_dists.add(norm)
            reqs.append(req)
        if tier == 1:
            if not components:
                raise RockoAppError(
                    "apps.invalid_manifest", "Tier 1 apps must declare at least one Rocko component"
                )
            if reqs:
                raise RockoAppError(
                    "apps.invalid_manifest", "Tier 1 apps must have empty python.requirements"
                )
            if isolate:
                raise RockoAppError(
                    "apps.invalid_manifest", "Tier 1 apps must set isolate_from_shared: false"
                )
        elif tier == 2:
            if not reqs and not isolate:
                raise RockoAppError(
                    "apps.invalid_manifest", "Tier 2 apps must declare at least one python requirement unless isolate_from_shared is true"
                )
            if isolate and components:
                raise RockoAppError(
                    "apps.invalid_manifest",
                    "isolate_from_shared: true requires empty uses_rocko_components",
                )
        python_spec = RockoAppPythonSpec(
            version=py_ver,
            entrypoint=py_entry,
            requirements=tuple(reqs),
            allow_source_builds=allow_source_builds,
        )

    resources_spec: RockoAppResourcesSpec | None = None
    raw_resources = data.get("resources")
    if raw_resources is not None:
        if not isinstance(raw_resources, Mapping):
            raise RockoAppError("apps.invalid_manifest", "resources must be an object")
        unknown_res = sorted(
            set(raw_resources) - {"gpu", "min_vram_mb", "max_timeout_seconds"}
        )
        if unknown_res:
            raise RockoAppError(
                "apps.invalid_manifest", f"Unknown resources field: {unknown_res[0]}"
            )
        res_gpu = raw_resources.get("gpu", False)
        if not isinstance(res_gpu, bool):
            raise RockoAppError("apps.invalid_manifest", "resources.gpu must be a boolean")
        if res_gpu and tier == 0:
            raise RockoAppError(
                "apps.invalid_manifest", "Tier 0 apps cannot request GPU resources"
            )
        min_vram_mb = raw_resources.get("min_vram_mb", 0)
        if isinstance(min_vram_mb, bool) or not isinstance(min_vram_mb, int) or not (0 <= min_vram_mb <= 262_144):
            raise RockoAppError(
                "apps.invalid_manifest", "resources.min_vram_mb must be an integer 0..262144"
            )
        max_timeout_s = raw_resources.get("max_timeout_seconds", 3600)
        if isinstance(max_timeout_s, bool) or not isinstance(max_timeout_s, int) or not (1 <= max_timeout_s <= 86_400):
            raise RockoAppError(
                "apps.invalid_manifest",
                "resources.max_timeout_seconds must be an integer 1..86400",
            )
        resources_spec = RockoAppResourcesSpec(
            gpu=res_gpu,
            min_vram_mb=min_vram_mb,
            max_timeout_seconds=max_timeout_s,
        )

    raw_ui = data.get("ui")
    if not isinstance(raw_ui, Mapping) or set(raw_ui) != {"entrypoint"}:
        raise RockoAppError("apps.invalid_manifest", "ui must be an object with only 'entrypoint'")
    ui_entrypoint = validate_safe_relative_path(
        raw_ui.get("entrypoint"),
        field="ui.entrypoint",
        prefix="ui/",
        suffix=".html",
    )

    raw_perms = data.get("permissions")
    if not isinstance(raw_perms, list) or len(raw_perms) > MAX_PERMISSIONS:
        raise RockoAppError("apps.invalid_manifest", "permissions must be an array of <= 16 entries")
    perms: list[str] = []
    seen_perms: set[str] = set()
    for perm in raw_perms:
        if not isinstance(perm, str) or perm not in PERMISSION_VOCABULARY:
            raise RockoAppError("apps.invalid_manifest", f"Unsupported permission: {perm!r}")
        if perm in seen_perms:
            raise RockoAppError("apps.invalid_manifest", f"Duplicate permission: {perm}")
        seen_perms.add(perm)
        perms.append(perm)
    if components and "component.use" not in seen_perms:
        raise RockoAppError(
            "apps.invalid_manifest",
            "Apps using Rocko components must declare 'component.use' permission",
        )
    if resources_spec is not None and resources_spec.gpu and "gpu.use" not in seen_perms:
        raise RockoAppError(
            "apps.invalid_manifest",
            "Apps requesting GPU resources must declare 'gpu.use' permission",
        )

    raw_tools = data.get("tools")
    if not isinstance(raw_tools, list) or not (1 <= len(raw_tools) <= MAX_TOOLS):
        raise RockoAppError("apps.invalid_manifest", f"tools must contain 1..{MAX_TOOLS} entries")
    tools: list[RockoAppToolSpec] = []
    seen_tools: set[str] = set()
    for idx, item in enumerate(raw_tools):
        if not isinstance(item, Mapping):
            raise RockoAppError("apps.invalid_manifest", f"tools[{idx}] must be an object")
        expected_tool_keys = {
            "name",
            "description",
            "handler",
            "input_schema",
            "output_schema",
            "permissions",
        }
        unknown_tool_keys = sorted(set(item) - expected_tool_keys)
        if unknown_tool_keys:
            raise RockoAppError(
                "apps.invalid_manifest",
                f"tools[{idx}] has unknown field: {unknown_tool_keys[0]}",
            )
        tname = item.get("name")
        if not isinstance(tname, str) or not TOOL_NAME_PATTERN.fullmatch(tname):
            raise RockoAppError("apps.invalid_manifest", f"tools[{idx}].name is invalid")
        if tname in seen_tools:
            raise RockoAppError("apps.invalid_manifest", f"Duplicate tool name: {tname}")
        seen_tools.add(tname)
        tdesc = _validate_printable_str(
            item.get("description"), field=f"tools[{idx}].description", min_len=1, max_len=300
        )
        handler = item.get("handler")
        if not isinstance(handler, str) or handler not in HANDLER_VOCABULARY:
            raise RockoAppError("apps.invalid_manifest", f"tools[{idx}].handler is unsupported")
        if tier == 0 and handler == "python":
            raise RockoAppError(
                "apps.invalid_manifest", "Tier 0 apps cannot declare python tool handlers"
            )
        tperms_raw = item.get("permissions")
        if not isinstance(tperms_raw, list):
            raise RockoAppError("apps.invalid_manifest", f"tools[{idx}].permissions must be an array")
        tperms: list[str] = []
        seen_tperms: set[str] = set()
        for tp in tperms_raw:
            if not isinstance(tp, str) or tp not in seen_perms:
                raise RockoAppError(
                    "apps.invalid_manifest",
                    f"tools[{idx}] permission {tp!r} must be declared in app permissions",
                )
            if tp in seen_tperms:
                raise RockoAppError(
                    "apps.invalid_manifest", f"tools[{idx}] has duplicate permission {tp}"
                )
            seen_tperms.add(tp)
            tperms.append(tp)
        if handler == "state.get" and "data.read" not in seen_tperms:
            raise RockoAppError(
                "apps.invalid_manifest",
                f"tools[{idx}] handler state.get requires 'data.read' permission",
            )
        if handler in {"state.put", "state.delete"} and "data.write" not in seen_tperms:
            raise RockoAppError(
                "apps.invalid_manifest",
                f"tools[{idx}] handler {handler} requires 'data.write' permission",
            )
        in_schema = _validate_tool_schema(
            item.get("input_schema"), field=f"tools[{idx}].input_schema"
        )
        out_schema = _validate_tool_schema(
            item.get("output_schema"), field=f"tools[{idx}].output_schema", allow_open_objects=True
        )
        tools.append(
            RockoAppToolSpec(
                name=tname,
                description=tdesc,
                handler=handler,
                input_schema=in_schema,
                output_schema=out_schema,
                permissions=tuple(tperms),
            )
        )

    raw_source = data.get("source")
    if not isinstance(raw_source, Mapping):
        raise RockoAppError("apps.invalid_manifest", "source must be an object")
    kind = raw_source.get("kind")
    if kind not in SOURCE_KIND_VOCABULARY:
        raise RockoAppError("apps.invalid_manifest", "source.kind must be local, bundled, github, or wrapped")
    if kind in {"local", "bundled"}:
        if set(raw_source) != {"kind"}:
            raise RockoAppError("apps.invalid_manifest", f"source kind '{kind}' allows only 'kind'")
        source_spec = RockoAppSourceSpec(kind=kind)
    elif kind == "github":
        if set(raw_source) != {"kind", "repository", "commit"}:
            raise RockoAppError(
                "apps.invalid_manifest", "github source requires only kind, repository, commit"
            )
        repo = _validate_repo_slug(raw_source.get("repository"), field="source.repository")
        commit = raw_source.get("commit")
        if not isinstance(commit, str) or not COMMIT_SHA_PATTERN.fullmatch(commit):
            raise RockoAppError("apps.invalid_manifest", "source.commit must be 40 lowercase hex chars")
        source_spec = RockoAppSourceSpec(kind=kind, repository=repo, commit=commit)
    else:
        allowed_wrapped = {
            "kind",
            "repository",
            "commit",
            "upstream_repository",
            "upstream_commit",
        }
        if not set(raw_source).issubset(allowed_wrapped) or not {
            "kind",
            "upstream_repository",
            "upstream_commit",
        }.issubset(set(raw_source)):
            raise RockoAppError(
                "apps.invalid_manifest",
                "wrapped source requires upstream_repository and upstream_commit",
            )
        up_repo = _validate_repo_slug(
            raw_source.get("upstream_repository"), field="source.upstream_repository"
        )
        up_commit = raw_source.get("upstream_commit")
        if not isinstance(up_commit, str) or not COMMIT_SHA_PATTERN.fullmatch(up_commit):
            raise RockoAppError(
                "apps.invalid_manifest", "source.upstream_commit must be 40 lowercase hex chars"
            )
        repo = (
            _validate_repo_slug(raw_source.get("repository"), field="source.repository")
            if "repository" in raw_source
            else None
        )
        commit = None
        if "commit" in raw_source:
            cval = raw_source.get("commit")
            if not isinstance(cval, str) or not COMMIT_SHA_PATTERN.fullmatch(cval):
                raise RockoAppError(
                    "apps.invalid_manifest", "source.commit must be 40 lowercase hex chars"
                )
            commit = cval
        source_spec = RockoAppSourceSpec(
            kind=kind,
            repository=repo,
            commit=commit,
            upstream_repository=up_repo,
            upstream_commit=up_commit,
        )

    return RockoAppManifest(
        schema_version=SCHEMA_VERSION,
        app_id=app_id,
        name=name,
        version=version,
        description=description,
        tier=tier,
        uses_rocko_components=tuple(components),
        isolate_from_shared=isolate,
        python=python_spec,
        ui_entrypoint=ui_entrypoint,
        tools=tuple(tools),
        permissions=tuple(perms),
        source=source_spec,
        resources=resources_spec,
    )


def load_manifest_file(
    manifest_path: Path, *, expected_app_id: str | None = None
) -> RockoAppManifest:
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise RockoAppError("apps.invalid_manifest", "rocko-app.json is missing or not a regular file")
    data = parse_strict_json_bytes(manifest_path.read_bytes())
    return validate_manifest_dict(data, expected_app_id=expected_app_id)


def parse_github_app_url(raw_url: str, *, ref_override: str | None = None) -> tuple[str, str, str | None]:
    """Parse canonical HTTPS https://github.com/<owner>/<repo>[/tree/<ref>]."""
    if not isinstance(raw_url, str) or not raw_url.strip() or len(raw_url) > 2048:
        raise RockoAppError("apps.invalid_request", "GitHub repository URL must be a bounded HTTPS URL")
    parsed = urllib.parse.urlsplit(raw_url.strip())
    if parsed.scheme != "https" or parsed.hostname not in {"github.com", "www.github.com"}:
        raise RockoAppError("apps.invalid_request", "Only https://github.com/<owner>/<repo> URLs are allowed")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or (parsed.port not in (None, 443)):
        raise RockoAppError("apps.invalid_request", "GitHub URL must not contain credentials, query, port, or fragment")
    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) < 2:
        raise RockoAppError("apps.invalid_request", "GitHub URL must include owner and repository")
    owner, repo = segments[0], segments[1]
    if repo.lower().endswith(".git"):
        raise RockoAppError("apps.invalid_request", "Remove trailing .git suffix from GitHub URL")
    _validate_repo_slug(f"{owner}/{repo}", field="source")
    url_ref: str | None = None
    if len(segments) == 2:
        pass
    elif len(segments) >= 4 and segments[2] == "tree":
        url_ref = "/".join(segments[3:])
    else:
        raise RockoAppError(
            "apps.invalid_request",
            "GitHub URL must be https://github.com/<owner>/<repo> or .../tree/<ref>",
        )
    final_ref = (ref_override or "").strip() or url_ref
    if final_ref is not None:
        if not GIT_REF_PATTERN.fullmatch(final_ref) or ".." in final_ref.split("/"):
            raise RockoAppError("apps.invalid_request", "Invalid Git ref")
    return owner, repo, final_ref


def _should_skip_distributable_dir(rel_root: Path, dirname: str) -> bool:
    if dirname in _EXCLUDED_ANY_DEPTH_DIRS or dirname.startswith("tmp_test_"):
        return True
    if rel_root == Path(".") and dirname in PRIVATE_TOP_LEVEL_DIRS:
        return True
    return False


def _should_skip_distributable_file(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith(_EXCLUDED_DISTRIBUTABLE_SUFFIXES)


def compute_directory_digest(app_dir: Path) -> str:
    """Deterministic SHA-256 content digest over distributable files only."""
    hasher = hashlib.sha256()
    entries: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(app_dir, followlinks=False):
        rel_root = Path(root).relative_to(app_dir)
        dirs[:] = sorted(
            d for d in dirs if not _should_skip_distributable_dir(rel_root, d)
        )
        for fname in sorted(files):
            if _should_skip_distributable_file(fname):
                continue
            fpath = Path(root) / fname
            if fpath.is_symlink():
                continue
            rel_posix = fpath.relative_to(app_dir).as_posix()
            entries.append((rel_posix, fpath))
    for rel_posix, fpath in sorted(entries, key=lambda pair: pair[0]):
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(hashlib.sha256(fpath.read_bytes()).digest())
        hasher.update(b"\n")
    return hasher.hexdigest()


def collect_distributable_files(app_dir: Path) -> list[tuple[str, bytes]]:
    """Return sorted (posix_path, bytes) for distributable app files only."""
    result: list[tuple[str, bytes]] = []
    total_bytes = 0
    for root, dirs, files in os.walk(app_dir, followlinks=False):
        rel_root = Path(root).relative_to(app_dir)
        dirs[:] = sorted(
            d for d in dirs if not _should_skip_distributable_dir(rel_root, d)
        )
        for fname in sorted(files):
            if _should_skip_distributable_file(fname):
                continue
            fpath = Path(root) / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if len(result) >= MAX_ARCHIVE_FILES:
                raise RockoAppError(
                    "apps.too_large",
                    f"Distributable file count exceeds {MAX_ARCHIVE_FILES} file limit",
                    status=413,
                )
            size = fpath.stat().st_size
            if size > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                raise RockoAppError(
                    "apps.too_large",
                    f"Distributable file too large: {fpath.relative_to(app_dir).as_posix()}",
                    status=413,
                )
            total_bytes += size
            if total_bytes > MAX_ARCHIVE_EXPANDED_BYTES:
                raise RockoAppError(
                    "apps.too_large",
                    "Distributable tree exceeds maximum byte limit",
                    status=413,
                )
            rel_posix = fpath.relative_to(app_dir).as_posix()
            result.append((rel_posix, fpath.read_bytes()))
    result.sort(key=lambda item: item[0])
    return result


def scan_distributable_files_for_secrets(files: list[tuple[str, bytes]]) -> list[dict[str, str]]:
    """Scan distributable text files for leaked tokens/keys; blocks publish if non-empty."""
    findings: list[dict[str, str]] = []
    for rel_path, raw in files:
        base_name = rel_path.rsplit("/", 1)[-1].lower()
        if base_name == ".env" or base_name.startswith(".env."):
            findings.append({"path": rel_path, "kind": "dotenv_file"})
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for kind, pattern in _SECRET_PATTERNS:
            if pattern.search(text):
                findings.append({"path": rel_path, "kind": kind})
    return findings


def _normalize_archive_member_path(raw_name: str, *, strip_root: str | None) -> str | None:
    cleaned = raw_name.replace("\\", "/")
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise RockoAppError("apps.unsafe_archive", f"Archive contains absolute path: {raw_name}")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if not parts:
        return None
    if any(p == ".." for p in parts):
        raise RockoAppError("apps.unsafe_archive", f"Archive contains path traversal: {raw_name}")
    if strip_root is not None:
        if parts[0] != strip_root:
            raise RockoAppError("apps.unsafe_archive", "Archive root wrapper mismatch")
        parts = parts[1:]
        if not parts:
            return None
    if parts[0] in PRIVATE_TOP_LEVEL_DIRS:
        raise RockoAppError(
            "apps.unsafe_archive",
            f"Archive must not contain host-private directory '{parts[0]}'",
        )
    for part in parts:
        if part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            raise RockoAppError("apps.unsafe_archive", f"Archive uses reserved filename: {part}")
    return PurePosixPath(*parts).as_posix()


def extract_safe_archive(archive_bytes: bytes, dest_dir: Path, *, kind: str = "tar.gz") -> dict[str, int]:
    """Safely unpack a GitHub tarball or zip into dest_dir with strict bounds."""
    compressed_size = len(archive_bytes)
    if compressed_size == 0 or compressed_size > MAX_ARCHIVE_COMPRESSED_BYTES:
        raise RockoAppError(
            "apps.too_large",
            f"Archive size {compressed_size} exceeds {MAX_ARCHIVE_COMPRESSED_BYTES} bytes",
            status=413,
        )
    dest_dir.mkdir(parents=True, exist_ok=True)
    seen_paths: set[str] = set()
    file_count = 0
    total_expanded = 0

    if kind == "tar.gz":
        try:
            tf = tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz")
        except tarfile.TarError as exc:
            raise RockoAppError("apps.unsafe_archive", f"Invalid tar.gz archive: {exc}") from exc
        with tf:
            members = tf.getmembers()
            top_dirs = {
                m.name.replace("\\", "/").lstrip("./").split("/", 1)[0]
                for m in members
                if m.name.replace("\\", "/").lstrip("./")
            }
            strip_root = next(iter(top_dirs)) if len(top_dirs) == 1 else None
            for member in members:
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise RockoAppError(
                        "apps.unsafe_archive",
                        f"Archive contains disallowed link or special file: {member.name}",
                    )
                if member.isdir():
                    continue
                if not member.isfile():
                    raise RockoAppError(
                        "apps.unsafe_archive",
                        f"Archive contains non-regular member: {member.name}",
                    )
                rel = _normalize_archive_member_path(member.name, strip_root=strip_root)
                if rel is None:
                    continue
                low = rel.lower()
                if low in seen_paths:
                    raise RockoAppError("apps.unsafe_archive", f"Duplicate archive path: {rel}")
                seen_paths.add(low)
                file_count += 1
                if file_count > MAX_ARCHIVE_FILES:
                    raise RockoAppError("apps.too_large", "Archive exceeds maximum file count", status=413)
                if member.size > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                    raise RockoAppError("apps.too_large", f"Archive file too large: {rel}", status=413)
                total_expanded += member.size
                if total_expanded > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise RockoAppError("apps.too_large", "Archive exceeds expanded byte limit", status=413)
                if total_expanded > max(1024 * 1024, compressed_size * MAX_ARCHIVE_COMPRESSION_RATIO):
                    raise RockoAppError("apps.unsafe_archive", "Archive compression ratio exceeds safe bound")
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                data = extracted.read(MAX_ARCHIVE_SINGLE_FILE_BYTES + 1)
                if len(data) > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                    raise RockoAppError("apps.too_large", f"Archive file too large: {rel}", status=413)
                target = dest_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    elif kind == "zip":
        try:
            zf = zipfile.ZipFile(io.BytesIO(archive_bytes))
        except zipfile.BadZipFile as exc:
            raise RockoAppError("apps.unsafe_archive", f"Invalid zip archive: {exc}") from exc
        with zf:
            infos = zf.infolist()
            top_dirs = {
                info.filename.replace("\\", "/").lstrip("./").split("/", 1)[0]
                for info in infos
                if info.filename.replace("\\", "/").lstrip("./")
            }
            strip_root = next(iter(top_dirs)) if len(top_dirs) == 1 else None
            for info in infos:
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise RockoAppError(
                        "apps.unsafe_archive", f"Zip archive contains symlink: {info.filename}"
                    )
                rel = _normalize_archive_member_path(info.filename, strip_root=strip_root)
                if rel is None:
                    continue
                low = rel.lower()
                if low in seen_paths:
                    raise RockoAppError("apps.unsafe_archive", f"Duplicate archive path: {rel}")
                seen_paths.add(low)
                file_count += 1
                if file_count > MAX_ARCHIVE_FILES:
                    raise RockoAppError("apps.too_large", "Archive exceeds maximum file count", status=413)
                if info.file_size > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                    raise RockoAppError("apps.too_large", f"Archive file too large: {rel}", status=413)
                ratio_limit = max(1024 * 1024, compressed_size * MAX_ARCHIVE_COMPRESSION_RATIO)
                remaining_total = MAX_ARCHIVE_EXPANDED_BYTES - total_expanded
                remaining_ratio = int(ratio_limit) - total_expanded
                read_budget = min(MAX_ARCHIVE_SINGLE_FILE_BYTES, remaining_total, remaining_ratio)
                if read_budget < 0:
                    raise RockoAppError("apps.unsafe_archive", "Archive compression ratio exceeds safe bound")
                chunks: list[bytes] = []
                entry_bytes = 0
                with zf.open(info, "r") as zfp:
                    while True:
                        chunk = zfp.read(min(65_536, read_budget - entry_bytes + 1))
                        if not chunk:
                            break
                        entry_bytes += len(chunk)
                        if entry_bytes > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                            raise RockoAppError("apps.too_large", f"Archive file too large: {rel}", status=413)
                        if total_expanded + entry_bytes > MAX_ARCHIVE_EXPANDED_BYTES:
                            raise RockoAppError("apps.too_large", "Archive exceeds expanded byte limit", status=413)
                        if total_expanded + entry_bytes > ratio_limit:
                            raise RockoAppError("apps.unsafe_archive", "Archive compression ratio exceeds safe bound")
                        chunks.append(chunk)
                total_expanded += entry_bytes
                data = b"".join(chunks)
                target = dest_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    else:
        raise RockoAppError("apps.unsafe_archive", f"Unsupported archive kind: {kind}")

    return {"files": file_count, "expanded_bytes": total_expanded, "compressed_bytes": compressed_size}


def validate_tool_arguments(schema: Mapping[str, Any], value: Any, *, path: str = "arguments") -> Any:
    """Minimal closed JSON Schema validator matching rocko-app.json tool schema subset."""
    stype = schema.get("type")
    if stype == "object":
        if not isinstance(value, Mapping):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be an object")
        props = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(props))
            if extra:
                raise RockoAppError(
                    "apps.invalid_arguments", f"{path} contains unexpected field: {extra[0]}"
                )
        for req in schema.get("required") or ():
            if req not in value:
                raise RockoAppError("apps.invalid_arguments", f"{path}.{req} is required")
        out: dict[str, Any] = {}
        for key, item in value.items():
            sub_schema = props.get(key)
            out[key] = (
                validate_tool_arguments(sub_schema, item, path=f"{path}.{key}")
                if isinstance(sub_schema, Mapping)
                else item
            )
        return out
    if stype == "array":
        if not isinstance(value, list):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be an array")
        if "maxItems" in schema:
            max_items = min(MAX_TOOL_ARG_MAX_ITEMS, int(schema["maxItems"]))
        else:
            max_items = DEFAULT_TOOL_ARG_MAX_ITEMS
        if len(value) > max_items:
            raise RockoAppError("apps.invalid_arguments", f"{path} exceeds array size limit")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            return [
                validate_tool_arguments(item_schema, elem, path=f"{path}[{i}]")
                for i, elem in enumerate(value)
            ]
        return list(value)
    if stype == "string":
        if not isinstance(value, str):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be a string")
        if "maxLength" in schema:
            max_len = min(MAX_TOOL_ARG_MAX_LENGTH, int(schema["maxLength"]))
        else:
            max_len = DEFAULT_TOOL_ARG_MAX_LENGTH
        if len(value) > max_len:
            raise RockoAppError("apps.invalid_arguments", f"{path} exceeds maxLength {max_len}")
        if "enum" in schema and value not in schema["enum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be one of {schema['enum']}")
        return value
    if stype == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be an integer")
        if "minimum" in schema and value < schema["minimum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be <= {schema['maximum']}")
        if "enum" in schema and value not in schema["enum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be one of {schema['enum']}")
        return value
    if stype == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be a number")
        if "minimum" in schema and value < schema["minimum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise RockoAppError("apps.invalid_arguments", f"{path} must be <= {schema['maximum']}")
        return value
    if stype == "boolean":
        if not isinstance(value, bool):
            raise RockoAppError("apps.invalid_arguments", f"{path} must be a boolean")
        return value
    return value


__all__ = [
    "APP_ID_PATTERN",
    "DEFAULT_GITHUB_TOPIC",
    "HANDLER_VOCABULARY",
    "MAX_MANIFEST_BYTES",
    "PERMISSION_VOCABULARY",
    "PRIVATE_TOP_LEVEL_DIRS",
    "RockoAppError",
    "RockoAppManifest",
    "RockoAppPythonSpec",
    "RockoAppSourceSpec",
    "RockoAppToolSpec",
    "SCHEMA_VERSION",
    "collect_distributable_files",
    "compute_directory_digest",
    "extract_safe_archive",
    "load_manifest_file",
    "normalize_distribution_name",
    "parse_github_app_url",
    "parse_strict_json_bytes",
    "scan_distributable_files_for_secrets",
    "validate_manifest_dict",
    "validate_safe_relative_path",
    "validate_tool_arguments",
]
