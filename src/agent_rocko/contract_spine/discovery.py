"""Runtime contract helpers for AppHub discovery-v2 records."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..bounded_json import BoundedJsonError, read_bounded_json
from .identity import (
    ALLOWED_SERVICE_IDS,
    BuildIdentity,
    InstanceIdentity,
    ServiceIdentity,
)

PathLike = str | os.PathLike[str]

SCHEMA_VERSION = 2
DISCOVERY_ENDPOINT_ROLES = ("primary", "loopback", "wsl", "lan")
DISCOVERY_ENDPOINT_SCHEMES = ("http", "https")
MAX_DISCOVERY_RECORD_BYTES = 1_048_576


class DiscoveryValidationError(ValueError):
    """Raised when a discovery payload or published record fails validation."""

    def __init__(self, issues: Sequence[str]) -> None:
        super().__init__("Discovery validation failed")
        self.issues = tuple(issues)


@dataclass(frozen=True)
class DiscoveryEndpoint:
    """A deterministic endpoint entry in an AppHub discovery-v2 record."""

    role: str
    host: str
    port: int
    scheme: str = "http"
    url_path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        endpoint: dict[str, Any] = {
            "role": self.role,
            "host": self.host,
            "port": self.port,
            "scheme": self.scheme,
        }
        if self.url_path is not None:
            endpoint["url_path"] = self.url_path
        return endpoint

    def __post_init__(self) -> None:
        _raise_for_issues(
            _validate_discovery_endpoint(self.as_dict(), index=0, validate_role=True)
        )


@dataclass(frozen=True)
class DiscoveryRecord:
    """Structured discovery-v2 record payload."""

    service: ServiceIdentity
    build: BuildIdentity
    instance_id: str
    pid: int
    endpoints: Sequence[DiscoveryEndpoint]
    token_file: str
    schema_version: int = SCHEMA_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service": {"service_id": self.service.service_id},
            "build": {
                "service_id": self.build.service_id,
                "build_id": self.build.build_id,
            },
            "instance_id": self.instance_id,
            "pid": self.pid,
            "endpoints": [endpoint.as_dict() for endpoint in self.endpoints],
            "auth": {"token_file": self.token_file},
        }

    def __post_init__(self) -> None:
        _raise_for_issues(validate_discovery_record(self.as_dict()))


def validate_discovery_record(
    value: Any,
    *,
    registry_directory: PathLike | None = None,
) -> tuple[str, ...]:
    """Validate a discovery-v2 payload and return deterministic issues."""

    record = _coerce_discovery_mapping(value)
    if record is None:
        return ("$: discovery record must be a JSON object",)
    value = record

    if any(not isinstance(field, str) for field in value.keys()):
        return ("$: discovery record field names must be strings",)

    allowed = {"schema_version", "service", "build", "instance_id", "pid", "endpoints", "auth"}
    issues: list[str] = []
    for field in sorted(set(value) - allowed):
        issues.append(f"$.{field}: unexpected field")
    for field in ("schema_version", "service", "build", "instance_id", "pid", "endpoints", "auth"):
        if field not in value:
            issues.append(f"$.{field}: is required")

    if "schema_version" in value:
        schema_version = value["schema_version"]
        if not isinstance(schema_version, int) or isinstance(schema_version, bool):
            issues.append("$.schema_version: must be an integer")
        elif schema_version != SCHEMA_VERSION:
            issues.append(f"$.schema_version: expected {SCHEMA_VERSION}, got {schema_version!r}")

    service = value.get("service")
    build = value.get("build")
    service_fields = _coerce_service_fields(service, path="$.service")
    if service_fields is None:
        issues.append("$.service: must be a service identity object")
    else:
        service_values, service_validation = service_fields
        issues.extend(service_validation)
        service_fields = service_values

    build_fields = _coerce_build_fields(build, path="$.build")
    if build_fields is None:
        issues.append("$.build: must be a build identity object")
    else:
        build_values, build_validation = build_fields
        issues.extend(build_validation)
        build_fields = build_values

    if isinstance(value.get("instance_id"), str):
        if value["instance_id"] == "":
            issues.append("$.instance_id: must be a non-empty string")
    else:
        issues.append("$.instance_id: must be a non-empty string")

    pid = value.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool):
        issues.append("$.pid: must be an integer")
    elif pid < 1:
        issues.append("$.pid: must be greater than zero")

    endpoints = value.get("endpoints")
    if not isinstance(endpoints, Sequence) or isinstance(endpoints, str):
        issues.append("$.endpoints: must be an array")
    else:
        if len(endpoints) == 0:
            issues.append("$.endpoints: must include at least one endpoint")
        has_primary = False
        role_indexes: dict[object, int] = {}
        for index, endpoint in enumerate(endpoints):
            endpoint_issues = _validate_discovery_endpoint(endpoint, index=index, validate_role=True)
            issues.extend(endpoint_issues)
            if isinstance(endpoint, Mapping) and endpoint.get("role") == "primary":
                has_primary = True
            role = endpoint.get("role") if isinstance(endpoint, Mapping) else None
            if role is not None:
                try:
                    if role in role_indexes:
                        issues.append(
                            f"$.endpoints[{index}].role: duplicate endpoint role '{role}', first seen at $.endpoints[{role_indexes[role]}]"
                        )
                    else:
                        role_indexes[role] = index
                except TypeError:
                    pass
        if isinstance(endpoints, Sequence) and len(endpoints) > 0 and not has_primary:
            issues.append("$.endpoints: at least one endpoint must be role 'primary'")

    auth = value.get("auth")
    if not isinstance(auth, Mapping):
        if auth is None:
            issues.append("$.auth: must be an object")
        else:
            issues.append("$.auth: must be an object")
    else:
        if any(not isinstance(field, str) for field in auth.keys()):
            issues.append("$.auth: field names must be strings")
        for field in sorted(set(auth) - {"token_file"}):
            issues.append(f"$.auth.{field}: unexpected field")
        if "token_file" not in auth:
            issues.append("$.auth.token_file: is required")
        else:
            token_issues = _validate_token_file_reference(
                auth.get("token_file"),
                registry_directory=registry_directory,
                path="$.auth.token_file",
            )
            issues.extend(token_issues)

    if _has_service_build_mismatch(service_fields, build_fields, issues):
        issues.append("$.build.service_id: must equal $.service.service_id")

    return tuple(issues)


def canonicalize_discovery_record(
    value: Any,
    *,
    registry_directory: PathLike | None = None,
) -> dict[str, Any]:
    """Return canonical discovery-v2 payload with defaults applied."""

    if not isinstance(value, Mapping):
        value = _coerce_discovery_mapping(value)
        if value is None:
            raise DiscoveryValidationError(("discovery record must be a JSON object",))

    issues = validate_discovery_record(value, registry_directory=registry_directory)
    if issues:
        raise DiscoveryValidationError(issues)

    service = _coerce_service_fields(value["service"], path="$.service")
    build = _coerce_build_fields(value["build"], path="$.build")
    if service is None or build is None:
        raise DiscoveryValidationError(("unable to canonicalize identity fields",))
    service_fields, _ = service
    build_fields, _ = build

    endpoints: list[dict[str, Any]] = []
    for endpoint in value["endpoints"]:
        endpoint_fields = dict(endpoint)
        if "scheme" not in endpoint_fields or endpoint_fields["scheme"] is None:
            endpoint_fields["scheme"] = "http"
        if "url_path" not in endpoint_fields:
            endpoint_fields.pop("url_path", None)
        canonical_endpoint = {
            "role": endpoint_fields["role"],
            "host": endpoint_fields["host"],
            "port": int(endpoint_fields["port"]),
            "scheme": endpoint_fields["scheme"],
        }
        if endpoint_fields.get("url_path") is not None:
            canonical_endpoint["url_path"] = endpoint_fields["url_path"]
        endpoints.append(canonical_endpoint)

    return {
        "schema_version": SCHEMA_VERSION,
        "service": {"service_id": service_fields["service_id"]},
        "build": {
            "service_id": build_fields["service_id"],
            "build_id": build_fields["build_id"],
        },
        "instance_id": value["instance_id"],
        "pid": int(value["pid"]),
        "endpoints": endpoints,
        "auth": {"token_file": value["auth"]["token_file"]},
    }


def canonical_discovery_json(
    value: Any,
    *,
    registry_directory: PathLike | None = None,
) -> str:
    """Serialize a discovery record using deterministic JSON formatting."""

    return json.dumps(
        canonicalize_discovery_record(value, registry_directory=registry_directory),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def deterministic_record_name(
    service_id: str,
    build_id: str,
    instance_id: str,
) -> str:
    """Deterministically name a discovery record file."""

    payload = json.dumps(
        {
            "service_id": service_id,
            "build_id": build_id,
            "instance_id": instance_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{service_id}-{digest[:32]}.json"


def resolve_token_file_path(
    registry_directory: PathLike,
    token_file: str,
) -> Path:
    """
    Resolve an auth token_file relative to ``registry_directory`` and enforce containment.

    Raises ``DiscoveryValidationError`` if the path would escape the registry directory.
    """

    issues = _validate_token_file_reference(
        token_file,
        registry_directory=registry_directory,
        path="$.auth.token_file",
    )
    if issues:
        raise DiscoveryValidationError(issues)

    directory = _as_path(registry_directory)
    directory = directory.resolve()
    resolved = (directory / token_file).resolve()
    if not _is_within_directory(resolved, directory):
        raise DiscoveryValidationError(("$.auth.token_file: must resolve within registry directory",))
    return resolved


def publish_discovery_record(
    registry_directory: PathLike,
    record: Any,
) -> Path:
    """Publish a discovery record atomically via same-directory temporary write + ``os.replace``."""

    directory = _as_path(registry_directory)
    directory.mkdir(parents=True, exist_ok=True)
    canonical = canonicalize_discovery_record(record, registry_directory=directory)
    _ = resolve_token_file_path(directory, canonical["auth"]["token_file"])

    target = _record_path(directory, canonical)
    serialized = canonical_discovery_json(canonical)
    temp_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(directory),
        prefix=".tmp-discovery-",
        suffix=".json",
        delete=False,
        newline="\n",
    )
    temp_path = Path(temp_file.name)
    try:
        with temp_file:
            temp_file.write(serialized)
        os.replace(temp_path, target)
    except Exception:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise

    return target


def unpublish_discovery_record(
    registry_directory: PathLike,
    service: ServiceIdentity | BuildIdentity | InstanceIdentity | Mapping[str, Any] | str,
    build: BuildIdentity | Mapping[str, Any] | str,
    instance_id: str,
    pid: int,
) -> bool:
    """
    Unpublish only when service/build/instance identity and PID match the record.

    Returns ``True`` only when a matching record was removed.
    """

    if not isinstance(pid, int) or isinstance(pid, bool):
        raise TypeError("pid must be an integer")

    directory = _as_path(registry_directory)
    requested = _coerce_identity_fields(service, build, instance_id)
    if requested is None:
        raise DiscoveryValidationError(("identity arguments are invalid",))

    target = _record_path(
        directory,
        {
            "service": {"service_id": requested["service_id"]},
            "build": {
                "service_id": requested["service_id"],
                "build_id": requested["build_id"],
            },
            "instance_id": requested["instance_id"],
        },
    )
    if not target.exists():
        return False

    try:
        payload = read_bounded_json(
            target,
            max_bytes=MAX_DISCOVERY_RECORD_BYTES,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, BoundedJsonError) as exc:
        raise DiscoveryValidationError(
            ("published discovery record cannot be read safely",)
        ) from exc

    issues = validate_discovery_record(payload, registry_directory=directory)
    if issues:
        raise DiscoveryValidationError(issues)

    if (
        payload["service"]["service_id"] != requested["service_id"]
        or payload["build"]["service_id"] != requested["service_id"]
        or payload["build"]["build_id"] != requested["build_id"]
        or payload["instance_id"] != requested["instance_id"]
        or int(payload["pid"]) != pid
    ):
        return False

    target.unlink()
    return True


def _as_path(value: PathLike) -> Path:
    return value if isinstance(value, Path) else Path(value)


def _coerce_discovery_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        candidate = as_dict()
        if isinstance(candidate, Mapping):
            return candidate
    return None


def _is_within_directory(candidate: Path, directory: Path) -> bool:
    if hasattr(candidate, "is_relative_to"):
        return candidate.is_relative_to(directory)
    candidate_parts = candidate.resolve().parts
    directory_parts = directory.resolve().parts
    return candidate_parts[: len(directory_parts)] == directory_parts


def _coerce_service_fields(
    value: Any,
    *,
    path: str,
) -> tuple[dict[str, str], tuple[str, ...]] | None:
    if isinstance(value, ServiceIdentity):
        return {"service_id": value.service_id}, ()

    if not isinstance(value, Mapping):
        return None

    if any(not isinstance(field, str) for field in value):
        return None

    data = dict(value)
    issues: list[str] = []
    if "service_id" not in data:
        issues.append(f"{path}.service_id: is required")
        return {"service_id": ""}, tuple(issues)

    for field in data:
        if field != "service_id":
            issues.append(f"{path}.{field}: unexpected field")

    service_id = data.get("service_id")
    if not isinstance(service_id, str) or not service_id:
        issues.append(f"{path}.service_id: must be a non-empty string")
    elif service_id not in ALLOWED_SERVICE_IDS:
        allowed = ", ".join(ALLOWED_SERVICE_IDS)
        issues.append(f"{path}.service_id: must be one of {allowed}")

    if issues:
        return None
    return {"service_id": service_id}, ()


def _coerce_build_fields(
    value: Any,
    *,
    path: str,
) -> tuple[dict[str, str], tuple[str, ...]] | None:
    if isinstance(value, BuildIdentity):
        return {
            "service_id": value.service_id,
            "build_id": value.build_id,
        }, ()

    if not isinstance(value, Mapping):
        return None

    if any(not isinstance(field, str) for field in value):
        return None

    data = dict(value)
    issues: list[str] = []
    if "service_id" not in data:
        issues.append(f"{path}.service_id: is required")
    if "build_id" not in data:
        issues.append(f"{path}.build_id: is required")

    for field in data:
        if field not in ("service_id", "build_id"):
            issues.append(f"{path}.{field}: unexpected field")

    if issues:
        return None

    service_id = data.get("service_id")
    build_id = data.get("build_id")
    if not isinstance(service_id, str) or not service_id:
        issues.append(f"{path}.service_id: must be a non-empty string")
    elif service_id not in ALLOWED_SERVICE_IDS:
        allowed = ", ".join(ALLOWED_SERVICE_IDS)
        issues.append(f"{path}.service_id: must be one of {allowed}")

    if not isinstance(build_id, str) or not build_id:
        issues.append(f"{path}.build_id: must be a non-empty string")

    if issues:
        return None
    return {"service_id": service_id, "build_id": build_id}, ()


def _coerce_identity_fields(
    service: ServiceIdentity | BuildIdentity | InstanceIdentity | Mapping[str, Any] | str,
    build: BuildIdentity | Mapping[str, Any] | str,
    instance_id: str,
) -> dict[str, str] | None:
    if isinstance(service, InstanceIdentity):
        return {
            "service_id": service.service_id,
            "build_id": service.build_id,
            "instance_id": service.instance_id,
        }

    if isinstance(service, str):
        service_id = service
        if not isinstance(service_id, str) or service_id not in ALLOWED_SERVICE_IDS:
            return None
        if isinstance(build, str):
            build_id = build
            if not isinstance(build_id, str) or not build_id:
                return None
        elif isinstance(build, BuildIdentity):
            build_id = build.build_id
            if build.service_id != service_id:
                return None
        else:
            return None
        if not isinstance(instance_id, str) or not instance_id:
            return None
        return {"service_id": service_id, "build_id": build_id, "instance_id": instance_id}

    if isinstance(service, ServiceIdentity):
        service_id = service.service_id
        if isinstance(build, str):
            build_id = build
            if not isinstance(build_id, str) or not build_id:
                return None
        elif isinstance(build, BuildIdentity):
            build_id = build.build_id
            if build.service_id != service_id:
                return None
        elif isinstance(build, Mapping):
            if build.get("service_id") != service_id or not isinstance(build.get("build_id"), str):
                return None
            build_id = build.get("build_id")
            if not build_id:
                return None
        else:
            return None
        if not isinstance(instance_id, str) or not instance_id:
            return None
        return {"service_id": service_id, "build_id": build_id, "instance_id": instance_id}

    if isinstance(service, Mapping):
        if not isinstance(service.get("service_id"), str):
            return None
        if not isinstance(instance_id, str) or not instance_id:
            return None
        service_id = service.get("service_id")
        if service_id not in ALLOWED_SERVICE_IDS:
            return None
        if isinstance(build, str):
            build_id = build
            if not isinstance(build_id, str) or not build_id:
                return None
        elif isinstance(build, BuildIdentity):
            build_id = build.build_id
            if build.service_id != service_id:
                return None
        elif isinstance(build, Mapping):
            if build.get("service_id") != service_id or not isinstance(build.get("build_id"), str):
                return None
            build_id = build.get("build_id")
            if not build_id:
                return None
        else:
            return None
        return {"service_id": service_id, "build_id": build_id, "instance_id": instance_id}

    if isinstance(service, BuildIdentity):
        return {
            "service_id": service.service_id,
            "build_id": service.build_id,
            "instance_id": instance_id if isinstance(instance_id, str) else "",
        }

    return None


def _validate_token_file_reference(
    token_file: Any,
    *,
    registry_directory: PathLike | None,
    path: str,
) -> tuple[str, ...]:
    if not isinstance(token_file, str) or not token_file:
        return (f"{path}: must be a non-empty string",)

    if token_file.startswith(("/", "\\")):
        return (f"{path}: must be a relative path",)

    if re.match(r"^[A-Za-z]:[\\\\/]", token_file):
        return (f"{path}: must be a relative path",)

    if "\x00" in token_file:
        return (f"{path}: contains an invalid null byte",)

    parts = [part for part in re.split(r"[\\/]", token_file) if part not in ("", ".")]
    if any(part == ".." for part in parts):
        return (f"{path}: contains path traversal",)

    if registry_directory is not None:
        directory = _as_path(registry_directory)
        resolved = (directory.resolve() / token_file).resolve()
        if not _is_within_directory(resolved, directory.resolve()):
            return (f"{path}: must resolve within registry directory",)

    return ()


def _validate_discovery_endpoint(
    value: Any,
    *,
    index: int,
    validate_role: bool,
) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return (f"$.endpoints[{index}]: must be an object",)

    if any(not isinstance(field, str) for field in value):
        return (f"$.endpoints[{index}]: field names must be strings",)

    issues: list[str] = []
    for field in sorted(set(value) - {"role", "host", "port", "scheme", "url_path"}):
        issues.append(f"$.endpoints[{index}].{field}: unexpected field")

    if "role" not in value:
        issues.append(f"$.endpoints[{index}].role: is required")
    if "host" not in value:
        issues.append(f"$.endpoints[{index}].host: is required")
    if "port" not in value:
        issues.append(f"$.endpoints[{index}].port: is required")

    role = value.get("role")
    if role is None:
        issues.append(f"$.endpoints[{index}].role: is required")
    elif not isinstance(role, str):
        issues.append(f"$.endpoints[{index}].role: must be a string")
    elif validate_role and role not in DISCOVERY_ENDPOINT_ROLES:
        options = ", ".join(DISCOVERY_ENDPOINT_ROLES)
        issues.append(
            f"$.endpoints[{index}].role: invalid role '{role}', must be one of {options}"
        )

    host = value.get("host")
    if not isinstance(host, str):
        issues.append(f"$.endpoints[{index}].host: must be a non-empty string")
    elif host == "":
        issues.append(f"$.endpoints[{index}].host: must be a non-empty string")

    port = value.get("port")
    if not isinstance(port, int) or isinstance(port, bool):
        issues.append(f"$.endpoints[{index}].port: must be an integer")
    elif not (1 <= port <= 65535):
        issues.append(f"$.endpoints[{index}].port: must be between 1 and 65535")

    scheme = value.get("scheme")
    if scheme is not None:
        if not isinstance(scheme, str):
            issues.append(f"$.endpoints[{index}].scheme: must be a string")
        elif scheme not in DISCOVERY_ENDPOINT_SCHEMES:
            options = ", ".join(DISCOVERY_ENDPOINT_SCHEMES)
            issues.append(
                f"$.endpoints[{index}].scheme: invalid value '{scheme}', must be one of {options}"
            )

    url_path = value.get("url_path")
    if url_path is not None and (not isinstance(url_path, str) or url_path == ""):
        issues.append(f"$.endpoints[{index}].url_path: must be a non-empty string when present")

    return tuple(issues)


def _has_service_build_mismatch(
    service_fields: dict[str, str] | None,
    build_fields: dict[str, str] | None,
    issues: list[str],
) -> bool:
    if service_fields is None or build_fields is None:
        return False
    return service_fields.get("service_id") != build_fields.get("service_id")


def _record_path(directory: PathLike, canonical_record: Mapping[str, Any]) -> Path:
    directory_path = _as_path(directory)
    filename = deterministic_record_name(
        canonical_record["service"]["service_id"],
        canonical_record["build"]["build_id"],
        canonical_record["instance_id"],
    )
    return directory_path / filename


def _raise_for_issues(issues: Sequence[str]) -> None:
    if issues:
        raise DiscoveryValidationError(tuple(issues))


__all__ = [
    "SCHEMA_VERSION",
    "DISCOVERY_ENDPOINT_ROLES",
    "DISCOVERY_ENDPOINT_SCHEMES",
    "DiscoveryEndpoint",
    "DiscoveryRecord",
    "DiscoveryValidationError",
    "canonical_discovery_json",
    "canonicalize_discovery_record",
    "deterministic_record_name",
    "publish_discovery_record",
    "resolve_token_file_path",
    "unpublish_discovery_record",
    "validate_discovery_record",
]
