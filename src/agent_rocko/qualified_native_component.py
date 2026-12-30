"""Exact-lock native archive installation through the component transaction.

This module deliberately has no downloader and no shell escape hatch. The
separate acquisition authority places the one reviewed archive in its bounded
cache first. The driver verifies every byte, extracts only the declared regular
files, requires an injected resource-governed binary probe, and delegates
atomic commit/recovery to the existing transaction authority.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextvars
import gzip
import hashlib
import json
import os
import re
import stat
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path, PurePosixPath
from sysconfig import get_path
from typing import Any, Protocol
from urllib.parse import urlparse

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes, read_bounded_json
from .component_transaction import (
    ComponentDriverError,
    MAX_MANAGED_TREE_FILES,
    ManagedTreeInstallDriver,
    _fsync_directory,
    _real_directory,
    remove_managed_directory,
)
from .global_resource_contracts import GlobalResourceRequest
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner


QUALIFIED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION = "1.0.0"
BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION = "1.1.0"
BUNDLED_NATIVE_ARTIFACT_ORIGIN = "ar-bundled://product"
MAX_NATIVE_COMPONENT_LOCK_BYTES = 256 * 1024
MAX_NATIVE_COMPONENT_ARCHIVE_BYTES = 4 * 1024**3
MAX_NATIVE_COMPONENT_TREE_BYTES = 8 * 1024**3
MAX_NATIVE_COMPONENT_ARCHIVE_MEMBERS = 4096
MAX_NATIVE_COMPONENT_PAYLOADS = 64
MAX_NATIVE_COMPONENT_PROBE_BYTES = 256 * 1024
QUALIFIED_COMPONENT_LOCK_SOURCE_PREFIX = "config/product/component-locks/"

_IDENTIFIER = re.compile(r"\A[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ARCHIVE_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._+-]{0,255}\Z")
_ARCHIVE_MEMBER_POLICIES = frozenset({"exact_members", "selected_members"})
_ARCHIVE_FORMATS = frozenset({"tar.gz", "gzip"})
_LOCK_FIELDS = frozenset(
    {
        "schema_version",
        "component_id",
        "platform",
        "architecture",
        "target",
        "artifact",
        "payloads",
        "probe",
        "qualification",
    }
)


class QualifiedNativeComponentError(ComponentDriverError):
    """An exact native component lock, artifact, or probe is invalid."""


class NativeComponentProbe(Protocol):
    """Resource-governed executable proof injected by product composition."""

    def verify(
        self,
        executable: Path,
        arguments: Sequence[str],
        *,
        expected_stdout_utf8: bytes,
        timeout_seconds: float,
        phase: str,
    ) -> Mapping[str, Any]: ...


class NativeComponentResourceRequestFactory(Protocol):
    """Build a fresh H2 request for one exact install-verification process."""

    def __call__(
        self,
        executable: Path,
        *,
        phase: str,
        timeout_seconds: float,
    ) -> GlobalResourceRequest: ...


def _canonical_json(value: Any, *, maximum: int) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise QualifiedNativeComponentError("native component value must be JSON") from error
    if len(encoded) > maximum:
        raise QualifiedNativeComponentError("native component value exceeds its byte bound")
    return encoded


def _strict(value: Any, fields: set[str] | frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(fields):
        raise QualifiedNativeComponentError(f"{label} has incorrect fields")
    return value


def _bounded_text(value: Any, label: str, maximum: int = 4096) -> str:
    if (
        not isinstance(value, str)
        or not value
        or "\x00" in value
        or len(value) > maximum
    ):
        raise QualifiedNativeComponentError(f"{label} must be bounded nonempty text")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise QualifiedNativeComponentError(f"{label} must be lowercase SHA-256")
    return value


def _positive_int(value: Any, label: str, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise QualifiedNativeComponentError(f"{label} is outside its positive bound")
    return value


def _relative_path(value: Any, label: str) -> str:
    text = _bounded_text(value, label, 1024)
    if "\\" in text or text.startswith("/"):
        raise QualifiedNativeComponentError(f"{label} must be a POSIX relative path")
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise QualifiedNativeComponentError(f"{label} contains an unsafe segment")
    if PurePosixPath(text).as_posix() != text:
        raise QualifiedNativeComponentError(f"{label} is not canonical")
    return text


def _exact_hash(path: Path, *, maximum: int) -> tuple[int, str]:
    if path.is_symlink() or not path.is_file():
        raise QualifiedNativeComponentError("native component artifact must be a regular file")
    size = path.stat().st_size
    if not 1 <= size <= maximum:
        raise QualifiedNativeComponentError("native component artifact exceeds its byte bound")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return size, digest.hexdigest()


@dataclass(frozen=True)
class NativeComponentPayload:
    archive_path: str
    install_path: str
    bytes: int
    sha256: str
    mode: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "archive_path", _relative_path(self.archive_path, "archive_path")
        )
        object.__setattr__(
            self, "install_path", _relative_path(self.install_path, "install_path")
        )
        _positive_int(self.bytes, "payload bytes", MAX_NATIVE_COMPONENT_ARCHIVE_BYTES)
        _digest(self.sha256, "payload sha256")
        if (
            isinstance(self.mode, bool)
            or not isinstance(self.mode, int)
            or not 0o400 <= self.mode <= 0o777
        ):
            raise QualifiedNativeComponentError("payload mode must be 0400..0777")

    def as_dict(self) -> dict[str, Any]:
        return {
            "archive_path": self.archive_path,
            "install_path": self.install_path,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "mode": self.mode,
        }


@dataclass(frozen=True)
class QualifiedNativeComponentLock:
    component_id: str
    platform: str
    architecture: str
    target_version: str
    target_ref: str
    artifact_file_name: str
    artifact_url: str
    artifact_bytes: int
    artifact_sha256: str
    artifact_member_policy: str
    payloads: tuple[NativeComponentPayload, ...]
    probe_executable: str
    probe_arguments: tuple[str, ...]
    probe_expected_stdout_utf8: str
    probe_timeout_seconds: float
    qualification: Mapping[str, Any]
    artifact_format: str = "tar.gz"

    def __post_init__(self) -> None:
        if _IDENTIFIER.fullmatch(self.component_id) is None:
            raise QualifiedNativeComponentError("component_id is invalid")
        if self.platform != "linux":
            raise QualifiedNativeComponentError("native component platform must be linux")
        if self.architecture not in {"x86_64", "aarch64"}:
            raise QualifiedNativeComponentError("native component architecture is unsupported")
        _bounded_text(self.target_version, "target version", 128)
        _bounded_text(self.target_ref, "target ref", 256)
        if _ARCHIVE_NAME.fullmatch(self.artifact_file_name) is None:
            raise QualifiedNativeComponentError("artifact file_name is invalid")
        artifact_url = _bounded_text(self.artifact_url, "artifact url")
        if artifact_url != BUNDLED_NATIVE_ARTIFACT_ORIGIN:
            if any(ord(ch) < 32 or ch in {"\\", "#"} for ch in artifact_url):
                raise QualifiedNativeComponentError(
                    "artifact url must be canonical HTTPS without fragments or control characters"
                )
            parsed = urlparse(artifact_url)
            try:
                port = parsed.port
            except ValueError as exc:
                raise QualifiedNativeComponentError(
                    "artifact url must be absolute HTTPS without a fragment"
                ) from exc
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or port not in {None, 443}
                or parsed.fragment
            ):
                raise QualifiedNativeComponentError(
                    "artifact url must be absolute HTTPS without a fragment"
                )
        _positive_int(
            self.artifact_bytes,
            "artifact bytes",
            MAX_NATIVE_COMPONENT_ARCHIVE_BYTES,
        )
        _digest(self.artifact_sha256, "artifact sha256")
        if self.artifact_format not in _ARCHIVE_FORMATS:
            raise QualifiedNativeComponentError(
                "native component archive format is unsupported"
            )
        if self.artifact_member_policy not in _ARCHIVE_MEMBER_POLICIES:
            raise QualifiedNativeComponentError(
                "native component archive member policy is unsupported"
            )
        if (
            not isinstance(self.payloads, tuple)
            or not 1 <= len(self.payloads) <= MAX_NATIVE_COMPONENT_PAYLOADS
            or any(not isinstance(item, NativeComponentPayload) for item in self.payloads)
        ):
            raise QualifiedNativeComponentError("payloads must be a bounded tuple")
        if sum(item.bytes for item in self.payloads) > MAX_NATIVE_COMPONENT_TREE_BYTES:
            raise QualifiedNativeComponentError(
                "native component payloads exceed the managed tree bound"
            )
        archive_paths = [item.archive_path for item in self.payloads]
        install_paths = [item.install_path for item in self.payloads]
        if len(archive_paths) != len(set(archive_paths)) or len(install_paths) != len(
            set(install_paths)
        ):
            raise QualifiedNativeComponentError("native component payload paths must be unique")
        if self.artifact_format == "gzip" and (
            len(self.payloads) != 1
            or self.artifact_member_policy != "exact_members"
        ):
            raise QualifiedNativeComponentError(
                "gzip native components require one exact payload"
            )
        object.__setattr__(
            self,
            "probe_executable",
            _relative_path(self.probe_executable, "probe executable"),
        )
        if self.probe_executable not in set(install_paths):
            raise QualifiedNativeComponentError("probe executable is not a locked payload")
        if (
            not isinstance(self.probe_arguments, tuple)
            or not 1 <= len(self.probe_arguments) <= 16
        ):
            raise QualifiedNativeComponentError("probe arguments must contain 1..16 entries")
        for argument in self.probe_arguments:
            _bounded_text(argument, "probe argument", 1024)
        _bounded_text(
            self.probe_expected_stdout_utf8, "probe expected stdout", 65_536
        )
        if (
            isinstance(self.probe_timeout_seconds, bool)
            or not isinstance(self.probe_timeout_seconds, (int, float))
            or not 0.1 <= float(self.probe_timeout_seconds) <= 60
        ):
            raise QualifiedNativeComponentError("probe timeout is outside 0.1..60 seconds")
        qualification = _strict(
            self.qualification,
            {"status", "qualified_at", "source_authority", "evidence"},
            "qualification",
        )
        if qualification["status"] != "qualified":
            raise QualifiedNativeComponentError("native component lock is not qualified")
        for field in ("qualified_at", "source_authority"):
            _bounded_text(qualification[field], f"qualification {field}")
        evidence = qualification["evidence"]
        if (
            not isinstance(evidence, list)
            or not 1 <= len(evidence) <= 32
            or any(not isinstance(item, str) or not item for item in evidence)
        ):
            raise QualifiedNativeComponentError("qualification evidence is invalid")
        object.__setattr__(self, "qualification", json.loads(json.dumps(qualification)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": (BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION
                if self.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN
                else QUALIFIED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION),
            "component_id": self.component_id,
            "platform": self.platform,
            "architecture": self.architecture,
            "target": {"version": self.target_version, "ref": self.target_ref},
            "artifact": {
                "file_name": self.artifact_file_name,
                "url": self.artifact_url,
                "bytes": self.artifact_bytes,
                "sha256": self.artifact_sha256,
                "format": self.artifact_format,
                "member_policy": self.artifact_member_policy,
            },
            "payloads": [item.as_dict() for item in self.payloads],
            "probe": {
                "executable": self.probe_executable,
                "arguments": list(self.probe_arguments),
                "expected_stdout_utf8": self.probe_expected_stdout_utf8,
                "timeout_seconds": self.probe_timeout_seconds,
            },
            "qualification": dict(self.qualification),
        }

    @property
    def lock_sha256(self) -> str:
        return hashlib.sha256(
            _canonical_json(self.as_dict(), maximum=MAX_NATIVE_COMPONENT_LOCK_BYTES)
        ).hexdigest()


def validate_qualified_native_component_lock(value: Any) -> QualifiedNativeComponentLock:
    root = _strict(value, _LOCK_FIELDS, "native component lock")
    if root["schema_version"] not in (
        QUALIFIED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION, BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION
    ):
        raise QualifiedNativeComponentError("native component lock schema is unsupported")
    target = _strict(root["target"], {"version", "ref"}, "target")
    artifact = _strict(
        root["artifact"],
        {"file_name", "url", "bytes", "sha256", "format", "member_policy"},
        "artifact",
    )
    if (root["schema_version"] == BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION) != (
        artifact["url"] == BUNDLED_NATIVE_ARTIFACT_ORIGIN
    ):
        raise QualifiedNativeComponentError("bundled artifacts require the bundled lock schema")
    if artifact["format"] not in _ARCHIVE_FORMATS:
        raise QualifiedNativeComponentError("native component archive format is unsupported")
    raw_payloads = root["payloads"]
    if not isinstance(raw_payloads, list):
        raise QualifiedNativeComponentError("payloads must be an array")
    payloads: list[NativeComponentPayload] = []
    for index, raw in enumerate(raw_payloads):
        payload = _strict(
            raw,
            {"archive_path", "install_path", "bytes", "sha256", "mode"},
            f"payloads[{index}]",
        )
        payloads.append(NativeComponentPayload(**payload))
    probe = _strict(
        root["probe"],
        {"executable", "arguments", "expected_stdout_utf8", "timeout_seconds"},
        "probe",
    )
    if not isinstance(probe["arguments"], list):
        raise QualifiedNativeComponentError("probe arguments must be an array")
    return QualifiedNativeComponentLock(
        component_id=root["component_id"],
        platform=root["platform"],
        architecture=root["architecture"],
        target_version=target["version"],
        target_ref=target["ref"],
        artifact_file_name=artifact["file_name"],
        artifact_url=artifact["url"],
        artifact_bytes=artifact["bytes"],
        artifact_sha256=artifact["sha256"],
        artifact_member_policy=artifact["member_policy"],
        payloads=tuple(payloads),
        probe_executable=probe["executable"],
        probe_arguments=tuple(probe["arguments"]),
        probe_expected_stdout_utf8=probe["expected_stdout_utf8"],
        probe_timeout_seconds=probe["timeout_seconds"],
        qualification=root["qualification"],
        artifact_format=artifact["format"],
    )


def load_qualified_native_component_lock(path: str | Path) -> QualifiedNativeComponentLock:
    selected = Path(path)
    if selected.is_symlink() or not selected.is_file():
        raise QualifiedNativeComponentError("native component lock must be a regular file")
    raw = read_bounded_bytes(selected, max_bytes=MAX_NATIVE_COMPONENT_LOCK_BYTES)
    try:
        value = loads_bounded_json(raw, max_bytes=MAX_NATIVE_COMPONENT_LOCK_BYTES)
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
        raise QualifiedNativeComponentError("native component lock is invalid JSON") from error
    return validate_qualified_native_component_lock(value)


def resolve_qualified_native_component_lock(
    source: str,
) -> tuple[Path, QualifiedNativeComponentLock]:
    """Resolve a catalog-owned lock from source checkout or installed wheel data."""

    if not isinstance(source, str) or not source.startswith(
        QUALIFIED_COMPONENT_LOCK_SOURCE_PREFIX
    ):
        raise QualifiedNativeComponentError(
            "native component lock source is outside the product catalog"
        )
    relative = PurePosixPath(source)
    if relative.is_absolute() or ".." in relative.parts:
        raise QualifiedNativeComponentError("native component lock source is unsafe")
    installed_relative = (
        Path("agent_rocko_config")
        / "product"
        / "component-locks"
        / relative.name
    )
    candidates = (
        Path(__file__).resolve().parents[2].joinpath(*relative.parts),
        Path(__file__).resolve().parent.parent / installed_relative,
        Path(get_path("data")) / installed_relative,
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return candidate.resolve(), load_qualified_native_component_lock(candidate)
    try:
        distribution_files = files("agent-rocko") or ()
    except PackageNotFoundError:
        distribution_files = ()
    suffix = str(installed_relative).replace("\\", "/")
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file() and not candidate.is_symlink():
                return candidate.resolve(), load_qualified_native_component_lock(candidate)
    raise QualifiedNativeComponentError("native component lock source is unavailable")


_NATIVE_TREE_IDENTITIES_LOCK = threading.Lock()
_NATIVE_TREE_IDENTITIES_CACHE: dict[
    tuple[str, str], dict[str, tuple[tuple[int, int, int, int, int, int], str]]
] = {}
_MAX_NATIVE_TREE_CACHE_ENTRIES = 32
_NATIVE_STAT_CACHE_MATURITY_NS = 2_000_000_000
_MAX_NATIVE_STAT_CACHE_BYTES = 16 * 1024 * 1024


def _native_hash_workers() -> int:
    return min(8, max(2, (os.cpu_count() or 4) // 2))


def _use_native_stat_cache() -> bool:
    # Windows ctime is creation time, not a mutation counter.
    return os.name == "posix"


def _native_stat_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        int(metadata.st_dev),
        int(metadata.st_ino),
        int(metadata.st_size),
        int(metadata.st_mtime_ns),
        int(metadata.st_ctime_ns) if os.name != "nt" else 0,
        int(metadata.st_mode),
    )


def _native_stat_cache_path(selected: Path, component_id: str) -> Path | None:
    if (
        not isinstance(component_id, str)
        or not component_id
        or "/" in component_id
        or "\\" in component_id
        or component_id in {".", ".."}
    ):
        return None
    if selected.parent.name == "components" and selected.name == component_id:
        return (
            selected.parent.parent
            / ".qualified-component-sources"
            / f"{component_id}.stat-cache.json"
        )
    sibling = selected.parent / ".qualified-component-sources"
    if not sibling.is_symlink() and sibling.is_dir():
        return sibling / f"{component_id}.stat-cache.json"
    return None


def _delete_native_stat_cache(
    selected: Path, component_id: str, *, lock_sha256: str | None = None
) -> None:
    resolved = str(selected.resolve(strict=False))
    with _NATIVE_TREE_IDENTITIES_LOCK:
        if lock_sha256 is not None:
            _NATIVE_TREE_IDENTITIES_CACHE.pop((resolved, lock_sha256), None)
        else:
            stale = [key for key in _NATIVE_TREE_IDENTITIES_CACHE if key[0] == resolved]
            for key in stale:
                _NATIVE_TREE_IDENTITIES_CACHE.pop(key, None)
    cache_path = _native_stat_cache_path(selected, component_id)
    if cache_path is None:
        return
    try:
        cache_dir = cache_path.parent
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            return
        cache_path.unlink(missing_ok=True)
    except OSError:
        pass


def _load_native_stat_cache(
    selected: Path,
    lock: QualifiedNativeComponentLock,
    *,
    lock_sha256: str,
    root_stat: os.stat_result,
) -> tuple[dict[str, tuple[tuple[int, int, int, int, int, int], str]], dict[str, list[Any]]] | None:
    if not _use_native_stat_cache():
        return None
    cache_path = _native_stat_cache_path(selected, lock.component_id)
    if cache_path is None:
        return None
    cache_dir = cache_path.parent
    try:
        if cache_dir.is_symlink() or not cache_dir.is_dir() or cache_path.is_symlink():
            return None
        cache_stat = cache_path.lstat()
        if not stat.S_ISREG(cache_stat.st_mode) or cache_stat.st_dev != root_stat.st_dev:
            return None
        data = read_bounded_json(cache_path, max_bytes=_MAX_NATIVE_STAT_CACHE_BYTES)
    except (BoundedJsonError, OSError, TypeError, ValueError):
        return None
    if (
        not isinstance(data, dict)
        or set(data) != {"schema_version", "component_id", "lock_sha256", "root_ino", "files"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or data["component_id"] != lock.component_id
        or data["lock_sha256"] != lock_sha256
        or type(data["root_ino"]) is not int
        or data["root_ino"] != root_stat.st_ino
        or not isinstance(data["files"], dict)
    ):
        return None
    hydrated: dict[str, tuple[tuple[int, int, int, int, int, int], str]] = {}
    normalized_files: dict[str, list[Any]] = {}
    current_dev = int(root_stat.st_dev)
    for rel, row in data["files"].items():
        if (
            not isinstance(rel, str)
            or not rel
            or not isinstance(row, list)
            or len(row) != 6
            or any(type(item) is not int for item in row[:5])
            or row[1] < 0
            or not isinstance(row[5], str)
            or _SHA256.fullmatch(row[5]) is None
        ):
            return None
        key = (current_dev, row[0], row[1], row[2], row[3], row[4])
        hydrated[rel] = (key, row[5])
        normalized_files[rel] = list(row)
    return hydrated, normalized_files


def _save_native_stat_cache(
    selected: Path,
    lock: QualifiedNativeComponentLock,
    *,
    lock_sha256: str,
    root_stat: os.stat_result,
    identities: Mapping[str, tuple[tuple[int, int, int, int, int, int], str]],
    hash_started_ns: int,
    previous_files: Mapping[str, Any] | None = None,
) -> None:
    if not _use_native_stat_cache():
        return
    cache_path = _native_stat_cache_path(selected, lock.component_id)
    if cache_path is None:
        return
    cache_dir = cache_path.parent
    try:
        if cache_dir.is_symlink():
            return
        cache_dir.mkdir(exist_ok=True, mode=0o700)
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            return
        if cache_dir.lstat().st_dev != root_stat.st_dev:
            return
        cutoff_ns = hash_started_ns - _NATIVE_STAT_CACHE_MATURITY_NS
        files_map: dict[str, list[Any]] = {}
        for rel, (key, digest) in sorted(identities.items()):
            if key[0] == int(root_stat.st_dev) and max(key[3], key[4]) < cutoff_ns:
                files_map[rel] = [
                    int(key[1]),
                    int(key[2]),
                    int(key[3]),
                    int(key[4]),
                    int(key[5]),
                    digest,
                ]
        if not files_map:
            cache_path.unlink(missing_ok=True)
            return
        if previous_files is not None and previous_files == files_map:
            return
        payload = (
            json.dumps(
                {
                    "schema_version": 1,
                    "component_id": lock.component_id,
                    "lock_sha256": lock_sha256,
                    "root_ino": int(root_stat.st_ino),
                    "files": files_map,
                },
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        if len(payload) > _MAX_NATIVE_STAT_CACHE_BYTES:
            return
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".stat-cache-", suffix=".tmp", dir=cache_dir
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, cache_path)
            _fsync_directory(cache_dir)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError:
        return


def _hash_native_file(
    path: Path,
    *,
    expected_size: int,
    cancel_check: Callable[[], bool] | None = None,
) -> str:
    from .verification_read_cache import (
        READ_CACHE_CHUNK_BYTES,
        expire_retained_file_cache,
        release_consumed_read_cache,
        retire_verified_file_cache,
    )

    if cancel_check is not None and cancel_check():
        raise QualifiedNativeComponentError("native component verification was cancelled")
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise ComponentDriverError("managed tree can contain only regular files")
    if before.st_size != expected_size:
        raise QualifiedNativeComponentError("native component file changed before verification")
    before_id = _native_stat_identity(before)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    digest = hashlib.sha256()
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if _native_stat_identity(os.fstat(stream.fileno())) != before_id:
            raise QualifiedNativeComponentError("native component file changed before verification")
        allow_retire = before.st_size >= READ_CACHE_CHUNK_BYTES
        retire_cache = allow_retire and retire_verified_file_cache(before.st_size)
        remaining = before.st_size
        retired = 0
        while True:
            if cancel_check is not None and cancel_check():
                raise QualifiedNativeComponentError("native component verification was cancelled")
            chunk = stream.read(min(1024 * 1024, remaining + 1))
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise QualifiedNativeComponentError("native component file grew during verification")
            digest.update(chunk)
            consumed = before.st_size - remaining
            if allow_retire and not retire_cache:
                retire_cache = expire_retained_file_cache(before.st_size)
            if retire_cache and consumed - retired >= READ_CACHE_CHUNK_BYTES:
                release_consumed_read_cache(stream.fileno(), retired, consumed - retired)
                retired = consumed
        consumed = before.st_size - remaining
        if retire_cache and consumed > retired:
            release_consumed_read_cache(stream.fileno(), retired, consumed - retired)
        if (
            remaining
            or _native_stat_identity(os.fstat(stream.fileno())) != before_id
            or _native_stat_identity(path.lstat()) != before_id
        ):
            raise QualifiedNativeComponentError("native component file changed during verification")
    return digest.hexdigest()


def verify_qualified_native_component_tree(
    lock: QualifiedNativeComponentLock,
    path: str | Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Verify one installed tree exactly matches its qualified native lock."""

    if not isinstance(lock, QualifiedNativeComponentLock):
        raise TypeError("lock must be a QualifiedNativeComponentLock")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or null")
    if cancel_check is not None and cancel_check():
        raise QualifiedNativeComponentError("native component verification was cancelled")
    selected = Path(path).resolve(strict=False)
    _real_directory(selected, "managed tree")
    root_stat = selected.lstat()
    lock_sha256 = lock.lock_sha256
    use_cache = _use_native_stat_cache()
    cache_key = (str(selected), lock_sha256)
    cached_identities: dict[str, tuple[tuple[int, int, int, int, int, int], str]] | None = None
    loaded_sidecar_files: dict[str, list[Any]] | None = None
    hash_started_ns = time.time_ns()
    if use_cache:
        with _NATIVE_TREE_IDENTITIES_LOCK:
            cached_identities = _NATIVE_TREE_IDENTITIES_CACHE.get(cache_key)
        if cached_identities is None:
            loaded = _load_native_stat_cache(
                selected, lock, lock_sha256=lock_sha256, root_stat=root_stat
            )
            if loaded is not None:
                cached_identities, loaded_sidecar_files = loaded

    rows: list[dict[str, Any]] = []
    identities: dict[str, tuple[tuple[int, int, int, int, int, int], str]] = {}
    pending: list[tuple[Path, str, tuple[int, int, int, int, int, int], int]] = []
    total = 0
    seen_files = 0
    try:
        for root_name, directory_names, file_names in os.walk(selected, followlinks=False):
            root = Path(root_name)
            for name in directory_names:
                if cancel_check is not None and cancel_check():
                    raise QualifiedNativeComponentError(
                        "native component verification was cancelled"
                    )
                candidate = root / name
                if candidate.is_symlink():
                    raise ComponentDriverError("managed tree cannot contain symlinks")
            for name in file_names:
                if cancel_check is not None and cancel_check():
                    raise QualifiedNativeComponentError(
                        "native component verification was cancelled"
                    )
                candidate = root / name
                metadata = candidate.lstat()
                mode = metadata.st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise ComponentDriverError("managed tree can contain only regular files")
                relative = candidate.relative_to(selected).as_posix()
                size = int(metadata.st_size)
                total += size
                if total > MAX_NATIVE_COMPONENT_TREE_BYTES:
                    raise ComponentDriverError("managed tree exceeds the byte limit")
                seen_files += 1
                if seen_files > MAX_MANAGED_TREE_FILES:
                    raise ComponentDriverError("managed tree exceeds the file limit")
                stat_key = (
                    int(metadata.st_dev),
                    int(metadata.st_ino),
                    size,
                    int(metadata.st_mtime_ns),
                    int(metadata.st_ctime_ns),
                    stat.S_IMODE(mode),
                )
                previous = (
                    cached_identities.get(relative)
                    if (use_cache and cached_identities is not None)
                    else None
                )
                if previous is not None and previous[0] == stat_key:
                    identities[relative] = (stat_key, previous[1])
                    rows.append({"path": relative, "size": size, "sha256": previous[1]})
                else:
                    pending.append((candidate, relative, stat_key, size))

        abort = threading.Event()

        def _effective_cancel() -> bool:
            return abort.is_set() or (cancel_check is not None and bool(cancel_check()))

        def _hash_one(
            item: tuple[Path, str, tuple[int, int, int, int, int, int], int]
        ) -> tuple[str, tuple[int, int, int, int, int, int], int, str]:
            file_path, relative, stat_key, size = item
            try:
                digest = _hash_native_file(
                    file_path, expected_size=size, cancel_check=_effective_cancel
                )
                after = file_path.lstat()
                after_key = (
                    int(after.st_dev),
                    int(after.st_ino),
                    int(after.st_size),
                    int(after.st_mtime_ns),
                    int(after.st_ctime_ns),
                    stat.S_IMODE(after.st_mode),
                )
                if after_key != stat_key:
                    raise QualifiedNativeComponentError(
                        "native component file changed during verification"
                    )
                return relative, stat_key, size, digest
            except BaseException:
                abort.set()
                raise

        if len(pending) >= 2:
            workers = min(_native_hash_workers(), len(pending))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="ar-native-hash"
            ) as pool:
                futures = [
                    pool.submit(contextvars.copy_context().run, _hash_one, item)
                    for item in pending
                ]
                hashed = [future.result() for future in futures]
        else:
            hashed = [_hash_one(item) for item in pending]

        for relative, stat_key, size, digest in hashed:
            identities[relative] = (stat_key, digest)
            rows.append({"path": relative, "size": size, "sha256": digest})
        rows.sort(key=lambda row: row["path"])

        expected = sorted(
            (
                {
                    "path": item.install_path,
                    "size": item.bytes,
                    "sha256": item.sha256,
                }
                for item in lock.payloads
            ),
            key=lambda row: row["path"],
        )
        if rows != expected or total != sum(item.bytes for item in lock.payloads):
            raise QualifiedNativeComponentError("native component tree differs from lock")
        if os.name != "nt":
            for payload in lock.payloads:
                target = selected.joinpath(*payload.install_path.split("/"))
                if stat.S_IMODE(target.stat().st_mode) != payload.mode:
                    raise QualifiedNativeComponentError(
                        "native component mode differs from lock"
                    )
    except BaseException:
        if not (cancel_check is not None and bool(cancel_check())):
            _delete_native_stat_cache(selected, lock.component_id, lock_sha256=lock_sha256)
        raise

    if use_cache:
        with _NATIVE_TREE_IDENTITIES_LOCK:
            if (
                len(_NATIVE_TREE_IDENTITIES_CACHE) >= _MAX_NATIVE_TREE_CACHE_ENTRIES
                and cache_key not in _NATIVE_TREE_IDENTITIES_CACHE
            ):
                _NATIVE_TREE_IDENTITIES_CACHE.pop(next(iter(_NATIVE_TREE_IDENTITIES_CACHE)))
            _NATIVE_TREE_IDENTITIES_CACHE[cache_key] = identities
        _save_native_stat_cache(
            selected,
            lock,
            lock_sha256=lock_sha256,
            root_stat=root_stat,
            identities=identities,
            hash_started_ns=hash_started_ns,
            previous_files=loaded_sidecar_files,
        )
    return rows, total


class ResourceGovernedNativeComponentProbe:
    """Prove a binary through H2's bounded, fenced, no-shell process runner."""

    def __init__(
        self,
        runner: ResourceGovernedNativeProcessRunner,
        request_factory: NativeComponentResourceRequestFactory,
    ) -> None:
        if not callable(getattr(runner, "run", None)):
            raise TypeError("runner must expose the resource-governed run contract")
        if not callable(request_factory):
            raise TypeError("request_factory must be callable")
        self.runner = runner
        self.request_factory = request_factory

    def verify(
        self,
        executable: Path,
        arguments: Sequence[str],
        *,
        expected_stdout_utf8: bytes,
        timeout_seconds: float,
        phase: str,
    ) -> Mapping[str, Any]:
        if phase not in {"prepared", "committed"}:
            raise QualifiedNativeComponentError("native component probe phase is invalid")
        if executable.is_symlink() or not executable.is_file():
            raise QualifiedNativeComponentError("native component probe executable is invalid")
        if not isinstance(expected_stdout_utf8, bytes) or not expected_stdout_utf8:
            raise QualifiedNativeComponentError("native component expected stdout is invalid")
        request = self.request_factory(
            executable,
            phase=phase,
            timeout_seconds=timeout_seconds,
        )
        if not isinstance(request, GlobalResourceRequest):
            raise QualifiedNativeComponentError("native component probe request is not H2-owned")
        result = self.runner.run(
            request,
            (str(executable), *arguments),
            cwd=executable.parent,
            timeout_seconds=timeout_seconds,
        )
        if result.status != "completed" or result.returncode != 0:
            raise QualifiedNativeComponentError("native component probe process failed")
        log_path = Path(result.log_path)
        if log_path.is_symlink() or not log_path.is_file():
            raise QualifiedNativeComponentError("native component probe log is invalid")
        output = read_bounded_bytes(log_path, max_bytes=65_536)
        if output != expected_stdout_utf8:
            raise QualifiedNativeComponentError("native component probe stdout differs from lock")
        return {
            "status": "passed",
            "phase": phase,
            "command_sha256": result.command_sha256,
            "lease_id": result.receipt.lease_id,
            "fencing_token": result.receipt.fencing_token,
            "output_bytes": len(output),
            "output_sha256": hashlib.sha256(output).hexdigest(),
            "process_log_sha256": result.log_sha256,
        }


class QualifiedNativeArchiveInstallDriver(ManagedTreeInstallDriver):
    """Install one exact native tar.gz only after a qualified binary probe."""

    _tree_bytes_limit = MAX_NATIVE_COMPONENT_TREE_BYTES

    def __init__(
        self,
        *,
        lock: QualifiedNativeComponentLock,
        archive_path: str | Path,
        install_root: str | Path,
        probe: NativeComponentProbe,
        installed_catalog=None,
        operation_id=None,
    ) -> None:
        if not isinstance(lock, QualifiedNativeComponentLock):
            raise TypeError("lock must be a QualifiedNativeComponentLock")
        if probe is None or not callable(getattr(probe, "verify", None)):
            raise TypeError("a resource-governed native component probe is required")
        if (installed_catalog is None) != (operation_id is None):
            raise ValueError("installed native authority needs catalog and operation together")
        self.installed_catalog = installed_catalog
        self.operation_id = operation_id
        self.lock = lock
        self.archive_path = Path(archive_path).resolve(strict=False)
        self.probe = probe
        resolved_install = Path(install_root).resolve(strict=False)
        self.qualified_source_root = resolved_install / ".qualified-component-sources"
        self.qualified_source = self.qualified_source_root / lock.lock_sha256
        super().__init__(
            driver_key=f"component:{lock.component_id}",
            install_root=resolved_install,
            sources={lock.component_id: self.qualified_source},
        )

    def generation_binding(self, state):
        from .native_installed_authority import native_generation_binding
        return native_generation_binding(state, self.lock, self.install_root)

    def for_receipt(self, receipt, *, transaction_id, operation_id):
        digest = receipt.get("installed_native_authority_sha256")
        if digest is None:
            self._verify_receipt_lock(receipt)
            return self
        from .native_installed_authority import NativeInstalledAuthorityStore
        value, _component, lock = NativeInstalledAuthorityStore(self.install_root).read(digest)
        if (value["transaction_id"] != transaction_id or value["operation_id"] != operation_id
                or receipt.get("transaction_id") != transaction_id
                or receipt.get("id") != lock.component_id
                or lock.component_id != self.lock.component_id):
            raise QualifiedNativeComponentError("native recovery authority differs from its transaction")
        driver = QualifiedNativeArchiveInstallDriver(lock=lock, archive_path=self.archive_path,
            install_root=self.install_root, probe=self.probe,
            installed_catalog=value["catalog"], operation_id=operation_id)
        driver._verify_receipt_lock(receipt)
        return driver

    def _verify_artifact(self) -> None:
        if self.archive_path.name != self.lock.artifact_file_name:
            raise QualifiedNativeComponentError("artifact filename differs from its lock")
        size, digest = _exact_hash(
            self.archive_path, maximum=MAX_NATIVE_COMPONENT_ARCHIVE_BYTES
        )
        if size != self.lock.artifact_bytes or digest != self.lock.artifact_sha256:
            raise QualifiedNativeComponentError("artifact bytes or SHA-256 differ from lock")

    def _verify_locked_tree(self, path: Path) -> None:
        verify_qualified_native_component_tree(self.lock, path)

    def _extract_qualified_source(self, destination: Path) -> None:
        if self.lock.artifact_format == "gzip":
            self._extract_gzip_source(destination)
            self._verify_locked_tree(destination)
            return
        expected = {item.archive_path: item for item in self.lock.payloads}
        try:
            with tarfile.open(self.archive_path, mode="r:gz") as archive:
                members = archive.getmembers()
                if not 1 <= len(members) <= MAX_NATIVE_COMPONENT_ARCHIVE_MEMBERS:
                    raise QualifiedNativeComponentError("archive member count differs from lock")
                names = [member.name for member in members]
                if (
                    len(names) != len(set(names))
                    or any(
                        not isinstance(name, str)
                        or not name
                        or "\x00" in name
                        or len(name) > 1024
                        for name in names
                    )
                ):
                    raise QualifiedNativeComponentError("archive member names are invalid")
                actual_names = set(names)
                expected_names = set(expected)
                if self.lock.artifact_member_policy == "exact_members":
                    allowed_directories = {
                        parent.as_posix()
                        for name in expected_names
                        for parent in PurePosixPath(name).parents
                        if parent != PurePosixPath(".")
                    }
                    file_names = set()
                    for member in members:
                        path = PurePosixPath(member.name)
                        if (
                            "\\" in member.name
                            or path.is_absolute()
                            or ".." in path.parts
                            or path.as_posix() != member.name
                            or path == PurePosixPath(".")
                        ):
                            raise QualifiedNativeComponentError(
                                "archive member names are invalid"
                            )
                        if member.isdir() and member.name in allowed_directories:
                            continue
                        if not member.isreg():
                            raise QualifiedNativeComponentError(
                                "archive contains undeclared or nonregular members"
                            )
                        file_names.add(member.name)
                    if file_names != expected_names:
                        raise QualifiedNativeComponentError(
                            "archive contains undeclared members"
                        )
                elif not expected_names.issubset(actual_names):
                    raise QualifiedNativeComponentError(
                        "archive omits a locked selected member"
                    )
                members_by_name = {member.name: member for member in members}
                for archive_path, payload in expected.items():
                    member = members_by_name[archive_path]
                    if not member.isfile() or member.size != payload.bytes:
                        raise QualifiedNativeComponentError(
                            "archive member type or size differs from lock"
                        )
                    target = destination.joinpath(*payload.install_path.split("/"))
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    if target.exists() or target.is_symlink():
                        raise QualifiedNativeComponentError("archive payload target is not empty")
                    source = archive.extractfile(member)
                    if source is None:
                        raise QualifiedNativeComponentError("archive payload cannot be read")
                    digest = hashlib.sha256()
                    written = 0
                    descriptor = os.open(
                        target,
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                        payload.mode,
                    )
                    try:
                        with os.fdopen(descriptor, "wb") as stream:
                            while chunk := source.read(1024 * 1024):
                                written += len(chunk)
                                if written > payload.bytes:
                                    raise QualifiedNativeComponentError(
                                        "archive payload exceeded its lock"
                                    )
                                digest.update(chunk)
                                stream.write(chunk)
                            stream.flush()
                            os.fsync(stream.fileno())
                    finally:
                        source.close()
                    os.chmod(target, payload.mode)
                    if written != payload.bytes or digest.hexdigest() != payload.sha256:
                        raise QualifiedNativeComponentError(
                            "archive payload bytes or SHA-256 differ from lock"
                        )
        except (OSError, tarfile.TarError) as error:
            raise QualifiedNativeComponentError("native component archive is invalid") from error
        self._verify_locked_tree(destination)

    def _extract_gzip_source(self, destination: Path) -> None:
        payload = self.lock.payloads[0]
        target = destination.joinpath(*payload.install_path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists() or target.is_symlink():
            raise QualifiedNativeComponentError("archive payload target is not empty")
        digest = hashlib.sha256()
        written = 0
        descriptor = os.open(
            target,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            payload.mode,
        )
        try:
            with gzip.open(self.archive_path, mode="rb") as source:
                with os.fdopen(descriptor, "wb") as stream:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > payload.bytes:
                            raise QualifiedNativeComponentError(
                                "archive payload exceeded its lock"
                            )
                        digest.update(chunk)
                        stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
        except (OSError, EOFError, gzip.BadGzipFile) as error:
            raise QualifiedNativeComponentError(
                "native component archive is invalid"
            ) from error
        os.chmod(target, payload.mode)
        if written != payload.bytes or digest.hexdigest() != payload.sha256:
            raise QualifiedNativeComponentError(
                "archive payload bytes or SHA-256 differ from lock"
            )

    def _ensure_qualified_source(self) -> None:
        if self.qualified_source_root.is_symlink():
            raise QualifiedNativeComponentError("qualified source root cannot be a symlink")
        self.qualified_source_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.qualified_source.is_symlink():
            raise QualifiedNativeComponentError("qualified source cannot be a symlink")
        source_exists = self.qualified_source.exists()
        if source_exists:
            if not self.qualified_source.is_dir():
                raise QualifiedNativeComponentError("qualified source must be a directory")
            try:
                self._verify_locked_tree(self.qualified_source)
            except ComponentDriverError:
                # Rebuild the extracted cache from the verified archive.
                pass
            else:
                return
        temporary = Path(
            tempfile.mkdtemp(prefix=".native-source-", dir=self.qualified_source_root)
        )
        try:
            self._extract_qualified_source(temporary)
            if source_exists:
                remove_managed_directory(self.qualified_source, self.qualified_source_root)
            os.replace(temporary, self.qualified_source)
        finally:
            if temporary.exists() or temporary.is_symlink():
                remove_managed_directory(temporary, self.qualified_source_root)

    def _verify_step(self, step: Mapping[str, Any]) -> None:
        if step.get("category") != "component" or step.get("id") != self.lock.component_id:
            raise QualifiedNativeComponentError("transaction step differs from native lock")
        target = step.get("target")
        if not isinstance(target, Mapping) or (
            target.get("version") != self.lock.target_version
            or target.get("ref") != self.lock.target_ref
        ):
            raise QualifiedNativeComponentError("transaction target differs from native lock")

    def _verify_receipt_lock(self, receipt: Mapping[str, Any]) -> None:
        if (
            receipt.get("qualified_lock_sha256") != self.lock.lock_sha256
            or receipt.get("artifact_sha256") != self.lock.artifact_sha256
        ):
            raise QualifiedNativeComponentError("transaction receipt differs from native lock")

    def _probe(self, root: Path, phase: str) -> dict[str, Any]:
        executable = root.joinpath(*self.lock.probe_executable.split("/"))
        result = self.probe.verify(
            executable,
            self.lock.probe_arguments,
            expected_stdout_utf8=self.lock.probe_expected_stdout_utf8.encode("utf-8"),
            timeout_seconds=float(self.lock.probe_timeout_seconds),
            phase=phase,
        )
        if not isinstance(result, Mapping):
            raise QualifiedNativeComponentError("native component probe returned no receipt")
        detached = json.loads(
            _canonical_json(dict(result), maximum=MAX_NATIVE_COMPONENT_PROBE_BYTES)
        )
        if detached.get("status") != "passed":
            raise QualifiedNativeComponentError("native component binary probe did not pass")
        return detached

    def initialize(
        self,
        *,
        transaction_id: str,
        step: Mapping[str, Any],
    ) -> dict[str, Any]:
        self._verify_step(step)
        self._verify_artifact()
        self._ensure_qualified_source()
        value = super().initialize(transaction_id=transaction_id, step=step)
        value["qualified_lock_sha256"] = self.lock.lock_sha256
        value["artifact_sha256"] = self.lock.artifact_sha256
        if self.installed_catalog is not None:
            from .native_installed_authority import NativeInstalledAuthorityStore
            value["installed_native_authority_sha256"] = NativeInstalledAuthorityStore(self.install_root).retain(
                catalog=self.installed_catalog, lock=self.lock, transaction_id=transaction_id,
                operation_id=self.operation_id)
        value["prepared_probe"] = None
        return value

    def prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        self._verify_receipt_lock(receipt)
        value = super().prepare(receipt)
        self._verify_locked_tree(Path(value["stage_path"]))
        value["prepared_probe"] = self._probe(Path(value["stage_path"]), "prepared")
        return value

    def verify_prepared(self, receipt: Mapping[str, Any]) -> None:
        self._verify_receipt_lock(receipt)
        super().verify_prepared(receipt)
        self._verify_locked_tree(Path(str(receipt["stage_path"])))
        probe = receipt.get("prepared_probe")
        if not isinstance(probe, Mapping) or probe.get("status") != "passed":
            raise QualifiedNativeComponentError("prepared binary has no passing probe")

    def verify_committed(self, receipt: Mapping[str, Any]) -> None:
        self._verify_receipt_lock(receipt)
        super().verify_committed(receipt)
        target = Path(str(receipt["target_path"]))
        self._verify_locked_tree(target)
        self._probe(target, "committed")

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        self._verify_receipt_lock(receipt)
        _delete_native_stat_cache(
            self.install_root / "components" / self.lock.component_id,
            self.lock.component_id,
        )
        return super().rollback(receipt)

    def cleanup(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        self._verify_receipt_lock(receipt)
        return super().cleanup(receipt)


__all__ = [
    "MAX_NATIVE_COMPONENT_ARCHIVE_BYTES",
    "MAX_NATIVE_COMPONENT_ARCHIVE_MEMBERS",
    "MAX_NATIVE_COMPONENT_LOCK_BYTES",
    "MAX_NATIVE_COMPONENT_PAYLOADS",
    "NativeComponentPayload",
    "NativeComponentProbe",
    "NativeComponentResourceRequestFactory",
    "QUALIFIED_COMPONENT_LOCK_SOURCE_PREFIX",
    "QUALIFIED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION",
    "QualifiedNativeArchiveInstallDriver",
    "QualifiedNativeComponentError",
    "QualifiedNativeComponentLock",
    "ResourceGovernedNativeComponentProbe",
    "load_qualified_native_component_lock",
    "resolve_qualified_native_component_lock",
    "validate_qualified_native_component_lock",
    "verify_qualified_native_component_tree",
]
