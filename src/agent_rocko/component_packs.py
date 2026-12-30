"""Qualified shared-blob component packs for non-native optional content.

The base distro never mutates its direct Python graph at runtime.  This module
installs qualified source, model, custom-node, and media content as immutable
managed views over the existing product artifact CAS.  Python/rootfs packs use
the same lock and review contract but remain build-only candidate inputs.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import contextvars
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from sysconfig import get_path
from typing import Any, Protocol

from .bounded_json import read_bounded_bytes, read_bounded_json
from .component_pack_acquisition import (
    ComponentPackAcquisitionCancelled,
    ComponentPackAcquisitionError,
    ComponentPackAcquisitionReceipt,
    ComponentPackAcquisitionUnavailable,
    QualifiedComponentPackAcquirer,
    qualified_bundled_pack_source,
    qualified_pack_source,
)
from .component_transaction import (
    ComponentDriverError,
    ComponentPlanRejectedError,
    ComponentTransactionExecutor,
    ComponentTransactionJournalStore,
    _fsync_directory,
    _inside,
    component_execution_lock,
    remove_managed_directory,
)
from .operation_debug_log import OperationDebugLog
from .log_failure_note import note_failure
from .global_resource_contracts import GlobalResourceRequest
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
)
from .product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactCancellationError,
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .vme_media_upload import VmeMediaUploadStore


COMPONENT_PACK_LOCK_SCHEMA_VERSION = 1
MAX_COMPONENT_PACK_LOCK_BYTES = 4 * 1024 * 1024
MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_COMPONENT_PACK_FILES = 4096
MAX_COMPONENT_PACK_LICENSES = 128
MAX_COMPONENT_PACK_FILE_BYTES = 64 * 1024 * 1024 * 1024
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MEDIA_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")
_FILE_ROLES = frozenset(
    {
        "python-wheel",
        "source",
        "model",
        "content",
        "native-library",
        "custom-node",
        "license",
        "sbom",
    }
)
_ACTIVATIONS = frozenset({"managed_content_view", "immutable_rootfs_replacement", "isolated_python_runtime", "native_inference_runtime"})
_INSTALLED_PACK_MANIFEST_FIELDS = frozenset(
    {
        "schema_version",
        "entry_id",
        "lock_sha256",
        "qualification_evidence_sha256",
        "files",
    }
)
_INSTALLED_PACK_FILE_FIELDS = frozenset(
    {
        "relative_path",
        "sha256",
        "size_bytes",
        "artifact_id",
        "transaction_reference_id",
        "permanent_reference_id",
        "role",
        "license_id",
        "media_type",
        "source_uri_sha256",
        "executable",
        "projection_storage",
    }
)
_RESERVED_PACK_PATHS = frozenset({"pack-manifest.json"})
_PROJECTION_STORAGE = frozenset({"shared-hardlink", "isolated-copy"})


class PythonEnvironmentNotBuilt(ComponentDriverError):
    """Baby step 8 (W4): the install committed; its Python environment was refused (plain words for the person)."""


_VERIFIED_PACK_FILE_LOCK = threading.Lock()
_VERIFIED_PACK_FILE_CACHE: dict[str, tuple[tuple[int, int, int, int, int, int], str]] = {}
_MAX_VERIFIED_PACK_FILE_CACHE_ENTRIES = 8192
_PACK_STAT_CACHE_MATURITY_NS = 2_000_000_000
_MAX_PACK_STAT_CACHE_BYTES = 16 * 1024 * 1024
_PACK_PARALLEL_VERIFY_MIN_BYTES = 4 * 1024 * 1024


def _pack_verify_workers() -> int:
    return min(8, max(2, (os.cpu_count() or 4) // 2))


def _use_pack_stat_cache() -> bool:
    # Windows ctime is creation time, not a metadata mutation counter.
    return os.name == "posix"


def _pack_stat_cache_dir(install_root: Path) -> Path:
    return Path(install_root) / ".component-pack-verify"


def _pack_stat_cache_path(install_root: Path, component_id: str) -> Path:
    return _pack_stat_cache_dir(install_root) / f"{component_id}.stat-cache.json"


def _unlink_pack_stat_cache(install_root: Path, component_id: str) -> None:
    try:
        cache_dir = _pack_stat_cache_dir(install_root)
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            return
        _pack_stat_cache_path(install_root, component_id).unlink(missing_ok=True)
    except OSError:
        pass


def _clear_pack_stat_cache(install_root: Path, component_id: str) -> None:
    _unlink_pack_stat_cache(install_root, component_id)
    try:
        prefix = str((Path(install_root) / "components" / component_id).resolve(strict=False))
        prefix_sep = prefix + os.sep
        with _VERIFIED_PACK_FILE_LOCK:
            stale = [
                key
                for key in _VERIFIED_PACK_FILE_CACHE
                if key == prefix or key.startswith(prefix_sep)
            ]
            for key in stale:
                _VERIFIED_PACK_FILE_CACHE.pop(key, None)
    except OSError:
        pass


def _load_pack_stat_cache(
    install_root: Path,
    component_id: str,
    *,
    lock_sha256: str,
    manifest_sha256: str,
) -> tuple[int, dict[str, tuple[int, int, int, int]]] | None:
    if not _use_pack_stat_cache():
        return None
    cache_dir = _pack_stat_cache_dir(install_root)
    cache_path = _pack_stat_cache_path(install_root, component_id)
    try:
        if cache_dir.is_symlink() or not cache_dir.is_dir() or cache_path.is_symlink():
            return None
        cache_stat = cache_path.lstat()
        if not stat.S_ISREG(cache_stat.st_mode):
            return None
        data = read_bounded_json(cache_path, max_bytes=_MAX_PACK_STAT_CACHE_BYTES)
    except (OSError, TypeError, ValueError):
        return None
    if (
        not isinstance(data, dict)
        or set(data) != {"schema_version", "lock_sha256", "manifest_sha256", "blobs"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or data["lock_sha256"] != lock_sha256
        or data["manifest_sha256"] != manifest_sha256
        or not isinstance(data["blobs"], dict)
    ):
        return None
    blobs: dict[str, tuple[int, int, int, int]] = {}
    for artifact_id, entry in data["blobs"].items():
        if (
            not isinstance(artifact_id, str)
            or not isinstance(entry, list)
            or len(entry) != 4
            or any(type(item) is not int for item in entry)
            or entry[1] < 1
        ):
            return None
        blobs[artifact_id] = (entry[0], entry[1], entry[2], entry[3])
    return int(cache_stat.st_dev), blobs


def _save_pack_stat_cache(
    install_root: Path,
    component_id: str,
    *,
    lock_sha256: str,
    manifest_sha256: str,
    artifact_store: ProductArtifactStore,
    artifact_ids: Sequence[str],
    verify_started_ns: int,
    previous_blobs: Mapping[str, tuple[int, int, int, int]] | None = None,
) -> None:
    if not _use_pack_stat_cache() or not artifact_store.read_only_blobs:
        return
    cache_dir = _pack_stat_cache_dir(install_root)
    try:
        if cache_dir.is_symlink():
            return
        cache_dir.mkdir(exist_ok=True, mode=0o700)
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            return
        cache_dir_dev = cache_dir.lstat().st_dev
        cutoff_ns = verify_started_ns - _PACK_STAT_CACHE_MATURITY_NS
        blobs: dict[str, tuple[int, int, int, int]] = {}
        for artifact_id in artifact_ids:
            if artifact_id in blobs:
                continue
            try:
                manifest = artifact_store.require(artifact_id)
                blob_stat = (artifact_store.root / manifest.relative_path).lstat()
            except (KeyError, OSError):
                continue
            if (
                stat.S_ISLNK(blob_stat.st_mode)
                or not stat.S_ISREG(blob_stat.st_mode)
                or blob_stat.st_dev != cache_dir_dev
                or blob_stat.st_size != manifest.size_bytes
                or max(blob_stat.st_mtime_ns, blob_stat.st_ctime_ns) >= cutoff_ns
                or not artifact_store._cached_blob_is_verified(
                    manifest, artifact_store._blob_stat_identity(blob_stat)
                )
            ):
                continue
            blobs[artifact_id] = (
                int(blob_stat.st_ino),
                int(blob_stat.st_size),
                int(blob_stat.st_mtime_ns),
                int(blob_stat.st_ctime_ns),
            )
        if not blobs:
            _unlink_pack_stat_cache(install_root, component_id)
            return
        if previous_blobs is not None and dict(previous_blobs) == blobs:
            return
        payload = (
            json.dumps(
                {
                    "schema_version": 1,
                    "lock_sha256": lock_sha256,
                    "manifest_sha256": manifest_sha256,
                    "blobs": {aid: list(values) for aid, values in sorted(blobs.items())},
                },
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        if len(payload) > _MAX_PACK_STAT_CACHE_BYTES:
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
            os.replace(temporary, _pack_stat_cache_path(install_root, component_id))
            _fsync_directory(cache_dir)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError:
        return


def _pack_file_stat_key(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
        stat.S_IMODE(metadata.st_mode),
    )


class ComponentPackError(RuntimeError):
    """A qualified component pack cannot be reviewed or materialized safely."""


class ComponentPackArtifactProvider(Protocol):
    def resolve(self, file_entry: Mapping[str, Any], *, cancelled: Callable[[], bool] | None = None) -> Path: ...


class ComponentPackAcquisitionRequestFactory(Protocol):
    def __call__(
        self,
        reviewed_bundle_sha256: str,
        operation_id: str,
        unique_bytes: int,
        timeout_seconds: float,
    ) -> GlobalResourceRequest: ...


def _canonical(value: Any) -> bytes:
    try:
        raw = json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ComponentPackError("component pack contains invalid JSON") from exc
    if len(raw) > MAX_COMPONENT_PACK_LOCK_BYTES:
        raise ComponentPackError("component pack exceeds its byte bound")
    return raw


def _installed_manifest_bytes(value: Any) -> bytes:
    """Serialize the generated install manifest under its own reviewed bound."""

    try:
        raw = json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ComponentPackError(
            "installed pack manifest contains invalid JSON"
        ) from exc
    if len(raw) > MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES:
        raise ComponentPackError("installed pack manifest exceeds its byte bound")
    return raw


def _text(value: Any, field: str, *, maximum: int = 2048) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ComponentPackError(f"{field} must be bounded nonempty text")
    return value


def _identifier(value: Any, field: str) -> str:
    result = _text(value, field, maximum=256)
    if _IDENTIFIER.fullmatch(result) is None:
        raise ComponentPackError(f"{field} is not a stable identifier")
    return result


def _sha256(value: Any, field: str) -> str:
    result = _text(value, field, maximum=64)
    if _SHA256.fullmatch(result) is None:
        raise ComponentPackError(f"{field} must be lowercase SHA-256")
    return result


def _relative_path(value: Any, field: str) -> str:
    text = _text(value, field, maximum=1024)
    path = PurePosixPath(text)
    if (
        path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in path.parts)
        or "\\" in text
    ):
        raise ComponentPackError(f"{field} must be a safe relative POSIX path")
    normalized = path.as_posix()
    if normalized.casefold() in _RESERVED_PACK_PATHS:
        raise ComponentPackError(f"{field} is reserved for pack metadata")
    if normalized != text:
        raise ComponentPackError(f"{field} must use canonical POSIX path spelling")
    return normalized


def validate_component_pack_lock(value: Any) -> dict[str, Any]:
    """Validate and detach one exact, independently qualified pack lock."""

    fields = {
        "schema_version",
        "entry_id",
        "entry_category",
        "version",
        "ref",
        "activation",
        "python",
        "files",
        "licenses",
        "sbom",
        "qualification_evidence_sha256",
        "gpu_execution_required",
    }
    isolated = isinstance(value, dict) and value.get("activation") in {"isolated_python_runtime", "native_inference_runtime"}
    if isolated:
        fields.add("isolated_runtime")
    if not isinstance(value, dict) or set(value) != fields:
        raise ComponentPackError("component pack lock fields are incorrect")
    if value["schema_version"] != COMPONENT_PACK_LOCK_SCHEMA_VERSION:
        raise ComponentPackError("component pack lock version is unsupported")
    _identifier(value["entry_id"], "entry_id")
    if value["entry_category"] not in {"component", "dependency_group"}:
        raise ComponentPackError("entry_category is unsupported")
    version = value["version"]
    ref = value["ref"]
    if version is not None:
        _text(version, "version")
    if ref is not None:
        _text(ref, "ref")
    if version is None and ref is None:
        raise ComponentPackError("component pack needs a version or ref")
    if value["activation"] not in _ACTIVATIONS:
        raise ComponentPackError("component pack activation is unsupported")
    if not isolated and value["python"] != {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment": False,
    }:
        raise ComponentPackError("component pack must target direct CPython 3.14.7")
    if not isinstance(value["gpu_execution_required"], bool):
        raise ComponentPackError("gpu_execution_required must be boolean")
    _sha256(value["qualification_evidence_sha256"], "qualification evidence")

    licenses = value["licenses"]
    if (
        not isinstance(licenses, list)
        or not 1 <= len(licenses) <= MAX_COMPONENT_PACK_LICENSES
    ):
        raise ComponentPackError("component pack licenses must be a bounded array")
    license_ids: set[str] = set()
    for index, item in enumerate(licenses):
        if not isinstance(item, dict) or set(item) != {
            "id",
            "spdx_expression",
            "acceptance_required",
            "notice_sha256",
        }:
            raise ComponentPackError(f"license {index} fields are incorrect")
        license_id = _identifier(item["id"], f"license {index} id")
        if license_id in license_ids:
            raise ComponentPackError("component pack repeats a license id")
        license_ids.add(license_id)
        _text(item["spdx_expression"], f"license {license_id} SPDX", maximum=512)
        if not isinstance(item["acceptance_required"], bool):
            raise ComponentPackError("license acceptance_required must be boolean")
        if item["notice_sha256"] is not None:
            _sha256(item["notice_sha256"], f"license {license_id} notice")

    files = value["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_COMPONENT_PACK_FILES:
        raise ComponentPackError("component pack files must be a bounded array")
    paths: set[str] = set()
    content: set[tuple[str, int]] = set()
    for index, item in enumerate(files):
        if not isinstance(item, dict) or set(item) != {
            "relative_path",
            "sha256",
            "size_bytes",
            "media_type",
            "role",
            "license_id",
            "source_uri",
            "executable",
        }:
            raise ComponentPackError(f"pack file {index} fields are incorrect")
        relative = _relative_path(item["relative_path"], f"pack file {index} path")
        if relative in paths:
            raise ComponentPackError("component pack repeats a file path")
        paths.add(relative)
        digest = _sha256(item["sha256"], f"pack file {index} sha256")
        size = item["size_bytes"]
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or not 1 <= size <= MAX_COMPONENT_PACK_FILE_BYTES
        ):
            raise ComponentPackError("pack file size is outside its bound")
        content.add((digest, size))
        media_type = _text(item["media_type"], f"pack file {index} media type")
        if _MEDIA_TYPE.fullmatch(media_type) is None:
            raise ComponentPackError("pack file media type is invalid")
        if item["role"] not in _FILE_ROLES:
            raise ComponentPackError("pack file role is unsupported")
        if item["license_id"] not in license_ids:
            raise ComponentPackError("pack file refers to an unknown license")
        _text(item["source_uri"], f"pack file {index} source URI", maximum=4096)
        if not isinstance(item["executable"], bool):
            raise ComponentPackError("pack file executable must be boolean")
    sbom = value["sbom"]
    if not isinstance(sbom, dict) or set(sbom) != {"format", "file", "sha256"}:
        raise ComponentPackError("component pack SBOM fields are incorrect")
    if sbom["format"] not in {"cyclonedx-json", "spdx-json"}:
        raise ComponentPackError("component pack SBOM format is unsupported")
    sbom_file = _relative_path(sbom["file"], "SBOM file")
    sbom_sha256 = _sha256(sbom["sha256"], "SBOM sha256")
    if not any(
        item["relative_path"] == sbom_file
        and item["sha256"] == sbom_sha256
        and item["role"] == "sbom"
        for item in files
    ):
        raise ComponentPackError("component pack SBOM is not an exact pack file")
    if isolated:
        if value["activation"] == "native_inference_runtime":
            from .native_inference_runtime import validate_spec
        else:
            from .isolated_python_runtime import validate_spec
        try:
            validate_spec(value["isolated_runtime"], files=files, python=value["python"])
        except (ComponentDriverError, TypeError, KeyError) as exc:
            raise ComponentPackError(str(exc)) from exc
        owners = {"vllm": {"inference.vllm", "inference.vllm-isolated", "inference.hyperqwen"}, "comfyui": {"omni.comfyui"}}
        engine = value["isolated_runtime"]["engine"]
        if "post_install" in value["isolated_runtime"] and value["entry_id"] != "inference.hyperqwen":
            raise ComponentPackError("source patches belong only to the HyperQwen runtime")
        if value["entry_category"] != "component" or value["entry_id"] not in owners.get(engine, {"inference." + engine}):
            raise ComponentPackError("isolated runtime ownership differs from its engine")
        if any(path == "runtime-request.json" or path.split("/")[0] in {"runtime", ".assembly-cache"} for path in paths):
            raise ComponentPackError("isolated runtime input uses a reserved assembly path")
    return json.loads(_canonical(value))


def component_pack_lock_sha256(lock: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        _canonical(validate_component_pack_lock(dict(lock)))
    ).hexdigest()


def _pack_file_records(
    lock: Mapping[str, Any],
    *,
    transaction_id: str,
    projection_storage: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Derive recoverable per-file identity from the authoritative pack lock."""

    if re.fullmatch(r"tx-[0-9a-f]{32}", transaction_id) is None:
        raise ComponentPackError("pack transaction identity is invalid")
    entry_id = str(lock["entry_id"])
    lock_sha256 = component_pack_lock_sha256(lock)
    files = lock["files"]
    if projection_storage is not None and len(projection_storage) != len(files):
        raise ComponentPackError("pack projection result count differs")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(files):
        row = {
            "relative_path": item["relative_path"],
            "sha256": item["sha256"],
            "size_bytes": item["size_bytes"],
            "artifact_id": f"sha256:{item['sha256']}",
            "transaction_reference_id": (
                f"pack-tx:{transaction_id}:{entry_id}:{index}"
            ),
            "permanent_reference_id": f"pack:{entry_id}:{lock_sha256[:24]}:{index}",
            "role": item["role"],
            "license_id": item["license_id"],
            "media_type": item["media_type"],
            "source_uri_sha256": hashlib.sha256(
                item["source_uri"].encode("utf-8")
            ).hexdigest(),
            "executable": item["executable"],
        }
        if projection_storage is not None:
            storage = projection_storage[index]
            if storage not in _PROJECTION_STORAGE:
                raise ComponentPackError("pack projection storage is invalid")
            row["projection_storage"] = storage
        result.append(row)
    return result


def _pack_manifest_value(
    lock: Mapping[str, Any],
    *,
    transaction_id: str,
    projection_storage: Sequence[str],
    cas: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1 if cas is None else 2,
        **({"cas": cas} if cas is not None else {}),
        "entry_id": lock["entry_id"],
        "lock_sha256": component_pack_lock_sha256(lock),
        "qualification_evidence_sha256": lock["qualification_evidence_sha256"],
        "files": _pack_file_records(
            lock,
            transaction_id=transaction_id,
            projection_storage=projection_storage,
        ),
    }


def _pack_manifest_max_bytes(lock: Mapping[str, Any], *, cas: str | None = None) -> int:
    transaction_id = "tx-" + ("0" * 32)
    candidates = (
        _pack_manifest_value(
            lock,
            transaction_id=transaction_id,
            projection_storage=[storage] * len(lock["files"]),
            cas=cas,
        )
        for storage in sorted(_PROJECTION_STORAGE)
    )
    return max(len(_installed_manifest_bytes(candidate)) for candidate in candidates)


def _pack_tree_limits(
    lock: Mapping[str, Any], *, installed_manifest_bytes: int
) -> tuple[int, int]:
    """Return exact pack-driver limits, including the generated manifest file."""

    if (
        isinstance(installed_manifest_bytes, bool)
        or not isinstance(installed_manifest_bytes, int)
        or not 1
        <= installed_manifest_bytes
        <= MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES
    ):
        raise ComponentPackError("installed pack manifest byte count is invalid")
    return (
        len(lock["files"]) + 1,
        sum(item["size_bytes"] for item in lock["files"]) + installed_manifest_bytes,
    )


def _pack_file_digest(
    path: Path, *, expected_sha256: str | None = None,
    artifact_store: ProductArtifactStore | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> str:
    if artifact_store is not None and artifact_store.read_only_blobs and expected_sha256 is not None:
        try:
            shared = artifact_store.verify_shared_file(
                f"sha256:{expected_sha256}", path, cancel_check=cancel_check
            )
        except ProductArtifactCancellationError as exc:
            raise ComponentDriverError("component pack file read was cancelled or timed out") from exc
        except (ProductArtifactError, OSError, KeyError) as exc:
            raise ComponentDriverError("pack shared file verification failed") from exc
        if shared is not None:
            return shared.sha256
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if cancel_check is not None and cancel_check():
                raise ComponentDriverError("component pack file read was cancelled or timed out")
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _pack_tree_fingerprint(
    path: Path,
    lock: Mapping[str, Any],
    *,
    artifact_store: ProductArtifactStore | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[str, int, int]:
    """Stream and fingerprint one exact pack tree under reviewed pack bounds."""

    if not path.exists() or path.is_symlink() or not path.is_dir():
        raise ComponentDriverError("pack tree must be a real directory")
    expected = {
        item["relative_path"]: (item["size_bytes"], item["sha256"], item["executable"])
        for item in lock["files"]
    }
    expected["pack-manifest.json"] = (None, None, False)
    expected_directories: set[str] = {"."}
    for relative_path in expected:
        parent = PurePosixPath(relative_path).parent
        while parent.as_posix() != ".":
            expected_directories.add(parent.as_posix())
            parent = parent.parent
    observed: list[dict[str, Any]] = []
    observed_directories: set[str] = set()
    total = 0
    manifest_size: int | None = None
    for root_name, directory_names, file_names in os.walk(path, followlinks=False):
        root = Path(root_name)
        root_relative = root.relative_to(path).as_posix()
        if root_relative == "." and lock["activation"] in {"isolated_python_runtime", "native_inference_runtime"}:
            # Verified separately against the assembled runtime manifest.
            directory_names[:] = [name for name in directory_names if name != "runtime"]
            file_names[:] = [name for name in file_names if name != "runtime-request.json"]
        observed_directories.add(root_relative)
        if root_relative not in expected_directories:
            raise ComponentDriverError("pack tree contains an unreviewed directory")
        for name in directory_names:
            candidate = root / name
            if candidate.is_symlink():
                raise ComponentDriverError("pack tree cannot contain symlinks")
            relative_directory = candidate.relative_to(path).as_posix()
            if relative_directory not in expected_directories:
                raise ComponentDriverError("pack tree contains an unreviewed directory")
        for name in file_names:
            candidate = root / name
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ComponentDriverError("pack tree can contain only regular files")
            relative = candidate.relative_to(path).as_posix()
            expectation = expected.get(relative)
            if expectation is None:
                raise ComponentDriverError("pack tree contains an unreviewed file")
            size = candidate.stat().st_size
            expected_size, expected_sha256, executable = expectation
            if expected_size is None:
                if not 1 <= size <= MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES:
                    raise ComponentDriverError(
                        "installed pack manifest size is invalid"
                    )
                manifest_size = size
            elif size != expected_size:
                raise ComponentDriverError("pack tree file size differs from its lock")
            sha256 = _pack_file_digest(candidate, expected_sha256=expected_sha256,
                artifact_store=artifact_store, cancel_check=cancel_check)
            if expected_sha256 is not None and sha256 != expected_sha256:
                raise ComponentDriverError(
                    "pack tree file digest differs from its lock"
                )
            if os.name != "nt":
                expected_mode = (
                    0o500 if executable and expected_size is not None else 0o400
                )
                if stat.S_IMODE(mode) != expected_mode:
                    raise ComponentDriverError("pack tree file mode differs")
            total += size
            observed.append({"path": relative, "size": size, "sha256": sha256})
            if len(observed) > len(expected):
                raise ComponentDriverError("pack tree exceeds its reviewed file count")
    if set(item["path"] for item in observed) != set(expected):
        raise ComponentDriverError("pack tree is missing a reviewed file")
    if observed_directories != expected_directories:
        raise ComponentDriverError("pack tree is missing a reviewed directory")
    if manifest_size is None:
        raise ComponentDriverError("installed pack manifest is unavailable")
    maximum_files, exact_bytes = _pack_tree_limits(
        lock,
        installed_manifest_bytes=manifest_size,
    )
    if len(observed) != maximum_files or total != exact_bytes:
        raise ComponentDriverError("pack tree size differs from its reviewed bounds")
    observed.sort(key=lambda item: item["path"])
    fingerprint = hashlib.sha256()
    for row in observed:
        fingerprint.update(_canonical(row))
    return fingerprint.hexdigest(), total, len(observed)


def load_component_pack_lock(path: str | Path) -> dict[str, Any]:
    value = read_bounded_json(Path(path), max_bytes=MAX_COMPONENT_PACK_LOCK_BYTES)
    return validate_component_pack_lock(value)


def load_component_pack_locks(
    directory: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Load every real lock in a bounded product lock directory."""

    if directory is None:
        candidates = (
            Path(__file__).resolve().parents[2] / "config/product/component-packs",
            Path(get_path("data")) / "agent_rocko_config/product/component-packs",
            Path("/usr/local/share/agent-rocko/source/config/product/component-packs"),
        )
        selected = next((item for item in candidates if item.exists()), candidates[0])
    else:
        selected = Path(directory)
    if selected.exists() and (selected.is_symlink() or not selected.is_dir()):
        raise ComponentPackError("component pack lock root must be a real directory")
    paths = sorted(selected.glob("*.json"))
    if directory is None:
        resources = Path(__file__).with_name('creator_data') / 'component-packs'
        if resources.exists():
            if resources.is_symlink() or resources.parent.is_symlink() or not resources.is_dir():
                raise ComponentPackError('source-owned pack root must be a regular package directory')
            paths.extend(sorted(resources.glob('*.json')))
    if len(paths) > 512:
        raise ComponentPackError("component pack lock root exceeds its file bound")
    result: dict[str, dict[str, Any]] = {}
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ComponentPackError("component pack lock must be a real file")
        lock = load_component_pack_lock(path)
        entry_id = lock["entry_id"]
        if entry_id in result:
            if directory is None and result[entry_id] == lock:
                continue  # A later full build may incorporate the same source-owned lock.
            raise ComponentPackError("component pack lock root repeats an entry")
        result[entry_id] = lock
    return result


def _pack_artifact_store(
    record: Mapping[str, Any],
    pack_store: ProductArtifactStore,
    legacy_store: ProductArtifactStore | None,
) -> ProductArtifactStore:
    """Resolve the recorded authority, never fall back after failed integrity."""
    if "cas" not in record:
        if legacy_store is None and pack_store.read_only_blobs:
            raise ComponentPackError("legacy component pack CAS authority is unavailable")
        return legacy_store if legacy_store is not None else pack_store
    if record["cas"] != "pack" or not pack_store.read_only_blobs:
        raise ComponentPackError("component pack CAS authority is invalid")
    return pack_store


def component_pack_artifact_stores(
    state_root: Path, *, product_store: ProductArtifactStore | None = None,
) -> tuple[ProductArtifactStore, ProductArtifactStore]:
    """Use one portable storage composition in the app and updater workers."""
    return (
        ProductArtifactStore(state_root / "component-pack-views/.component-pack-cas", read_only_blobs=True),
        product_store if product_store is not None else ProductArtifactStore(state_root / "artifacts"),
    )


def _validated_installed_pack_manifest(
    root: Path,
    *,
    entry_id: str,
    artifact_store: ProductArtifactStore,
    legacy_artifact_store: ProductArtifactStore | None = None,
    expected_lock: Mapping[str, Any] | None = None,
    validate_live_artifacts: bool = True,
    cancel_check: Callable[[], bool] | None = None,
    preverified_stat_cache: tuple[int, Mapping[str, tuple[int, int, int, int]], int] | None = None,
) -> dict[str, Any]:
    """Reconstruct one installed pack identity before destructive cleanup.

    An update may legitimately replace a lock that is no longer in the active
    lock catalog, so its prior manifest is validated from its deterministic
    self-identity.  A release additionally supplies the current authoritative
    lock and therefore gets an exact lock-to-manifest comparison.
    """

    normalized_entry_id = _identifier(entry_id, "installed pack entry_id")
    if root.is_symlink() or not root.is_dir():
        raise ComponentPackError("installed pack root is unsafe")
    manifest_path = root / "pack-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ComponentPackError("installed pack manifest is unavailable")
    try:
        manifest = read_bounded_json(
            manifest_path, max_bytes=MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES
        )
    except (OSError, TypeError, ValueError) as exc:
        raise ComponentPackError("installed pack manifest is invalid") from exc
    if (
        not isinstance(manifest, dict)
        or set(manifest) != (
            _INSTALLED_PACK_MANIFEST_FIELDS
            | ({"cas"} if manifest.get("schema_version") == 2 else set())
        )
    ):
        raise ComponentPackError("installed pack manifest fields are invalid")
    if manifest["schema_version"] not in (1, 2):
        raise ComponentPackError("installed pack manifest version is unsupported")
    artifact_store = _pack_artifact_store(
        manifest, artifact_store, legacy_artifact_store
    )
    if manifest["entry_id"] != normalized_entry_id:
        raise ComponentPackError("installed pack manifest entry identity differs")
    lock_sha256 = _sha256(manifest["lock_sha256"], "installed pack lock_sha256")
    qualification_evidence_sha256 = _sha256(
        manifest["qualification_evidence_sha256"],
        "installed pack qualification evidence",
    )

    authoritative_lock: dict[str, Any] | None = None
    if expected_lock is not None:
        authoritative_lock = validate_component_pack_lock(dict(expected_lock))
        if authoritative_lock["entry_id"] != normalized_entry_id:
            raise ComponentPackError("installed pack authoritative entry differs")
        if component_pack_lock_sha256(authoritative_lock) != lock_sha256:
            raise ComponentPackError("installed pack lock differs")
        if (
            authoritative_lock["qualification_evidence_sha256"]
            != qualification_evidence_sha256
        ):
            raise ComponentPackError("installed pack qualification evidence differs")

    files = manifest["files"]
    if (
        not isinstance(files, list)
        or not 1 <= len(files) <= MAX_COMPONENT_PACK_FILES
        or (
            authoritative_lock is not None
            and len(files) != len(authoritative_lock["files"])
        )
    ):
        raise ComponentPackError("installed pack file manifest is invalid")

    observed_paths: set[str] = set()
    observed_transaction_references: set[str] = set()
    observed_permanent_references: set[str] = set()
    transaction_id: str | None = None
    verified_artifacts: dict[str, Any] = {}
    references_by_artifact: dict[str, tuple[ProductArtifactReference, ...]] = {}
    normalized_files: list[dict[str, Any]] = []
    live_checks: list[tuple[str, str, int, str]] = []
    unique_artifact_ids: list[str] = []
    seen_artifact_ids: set[str] = set()
    for index, raw_file in enumerate(files):
        if (
            not isinstance(raw_file, dict)
            or set(raw_file) != _INSTALLED_PACK_FILE_FIELDS
        ):
            raise ComponentPackError("installed pack file manifest fields are invalid")
        relative_path = _relative_path(
            raw_file["relative_path"], f"installed pack file {index} path"
        )
        if (
            relative_path != raw_file["relative_path"]
            or relative_path in observed_paths
        ):
            raise ComponentPackError("installed pack file path identity is invalid")
        observed_paths.add(relative_path)
        sha256 = _sha256(raw_file["sha256"], f"installed pack file {index} sha256")
        size_bytes = raw_file["size_bytes"]
        if (
            isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or not 1 <= size_bytes <= MAX_COMPONENT_PACK_FILE_BYTES
        ):
            raise ComponentPackError("installed pack file size is invalid")
        artifact_id = _text(
            raw_file["artifact_id"], f"installed pack file {index} artifact_id"
        )
        if artifact_id != f"sha256:{sha256}":
            raise ComponentPackError("installed pack artifact identity differs")
        transaction_reference_id = _text(
            raw_file["transaction_reference_id"],
            f"installed pack file {index} transaction reference",
        )
        transaction_match = re.fullmatch(
            rf"pack-tx:(tx-[0-9a-f]{{32}}):"
            rf"{re.escape(normalized_entry_id)}:{index}",
            transaction_reference_id,
        )
        if transaction_match is None:
            raise ComponentPackError("installed pack transaction reference is invalid")
        observed_transaction_id = transaction_match.group(1)
        if transaction_id is None:
            transaction_id = observed_transaction_id
        elif transaction_id != observed_transaction_id:
            raise ComponentPackError("installed pack transaction identity differs")
        if transaction_reference_id in observed_transaction_references:
            raise ComponentPackError("installed pack repeats a transaction reference")
        observed_transaction_references.add(transaction_reference_id)
        permanent_reference_id = _text(
            raw_file["permanent_reference_id"],
            f"installed pack file {index} permanent reference",
        )
        expected_permanent_reference_id = (
            f"pack:{normalized_entry_id}:{lock_sha256[:24]}:{index}"
        )
        if permanent_reference_id != expected_permanent_reference_id:
            raise ComponentPackError("installed pack permanent reference is invalid")
        if permanent_reference_id in observed_permanent_references:
            raise ComponentPackError("installed pack repeats a permanent reference")
        observed_permanent_references.add(permanent_reference_id)
        role = raw_file["role"]
        if role not in _FILE_ROLES:
            raise ComponentPackError("installed pack file role is invalid")
        license_id = _identifier(
            raw_file["license_id"], f"installed pack file {index} license_id"
        )
        media_type = _text(
            raw_file["media_type"], f"installed pack file {index} media type"
        )
        if _MEDIA_TYPE.fullmatch(media_type) is None:
            raise ComponentPackError("installed pack file media type is invalid")
        source_uri_sha256 = _sha256(
            raw_file["source_uri_sha256"],
            f"installed pack file {index} source URI identity",
        )
        executable = raw_file["executable"]
        if not isinstance(executable, bool):
            raise ComponentPackError("installed pack executable policy is invalid")
        projection_storage = raw_file["projection_storage"]
        if projection_storage not in _PROJECTION_STORAGE:
            raise ComponentPackError("installed pack projection storage is invalid")

        expected_file = (
            None if authoritative_lock is None else authoritative_lock["files"][index]
        )
        if expected_file is not None and (
            relative_path != expected_file["relative_path"]
            or sha256 != expected_file["sha256"]
            or size_bytes != expected_file["size_bytes"]
            or role != expected_file["role"]
            or license_id != expected_file["license_id"]
            or media_type != expected_file["media_type"]
            or source_uri_sha256
            != hashlib.sha256(expected_file["source_uri"].encode("utf-8")).hexdigest()
            or executable is not expected_file["executable"]
        ):
            raise ComponentPackError(
                "installed pack file differs from its current lock"
            )

        if validate_live_artifacts:
            live_checks.append((artifact_id, sha256, size_bytes, permanent_reference_id))
            if artifact_id not in seen_artifact_ids:
                seen_artifact_ids.add(artifact_id)
                unique_artifact_ids.append(artifact_id)

        normalized_files.append(dict(raw_file))

    if validate_live_artifacts:
        if (
            preverified_stat_cache is not None
            and _use_pack_stat_cache()
            and artifact_store.read_only_blobs
        ):
            cache_dev, sidecar_blobs, verify_started_ns = preverified_stat_cache
            cutoff_ns = verify_started_ns - _PACK_STAT_CACHE_MATURITY_NS
            for aid in unique_artifact_ids:
                cached_tuple = sidecar_blobs.get(aid)
                if cached_tuple is None:
                    continue
                try:
                    candidate = artifact_store.require(aid)
                    blob_stat = (artifact_store.root / candidate.relative_path).lstat()
                except (KeyError, OSError):
                    continue
                if (
                    not stat.S_ISLNK(blob_stat.st_mode)
                    and stat.S_ISREG(blob_stat.st_mode)
                    and blob_stat.st_dev == cache_dev
                    and blob_stat.st_size == candidate.size_bytes
                    and (
                        int(blob_stat.st_ino),
                        int(blob_stat.st_size),
                        int(blob_stat.st_mtime_ns),
                        int(blob_stat.st_ctime_ns),
                    )
                    == cached_tuple
                    and max(blob_stat.st_mtime_ns, blob_stat.st_ctime_ns) < cutoff_ns
                ):
                    artifact_store._remember_verified_blob(
                        candidate, artifact_store._blob_stat_identity(blob_stat)
                    )
                    verified_artifacts[aid] = candidate

        to_verify = [aid for aid in unique_artifact_ids if aid not in verified_artifacts]
        if to_verify:
            abort = threading.Event()

            def _effective_cancel() -> bool:
                return abort.is_set() or (cancel_check is not None and bool(cancel_check()))

            def _verify_one_artifact(aid: str) -> tuple[str, Any]:
                try:
                    if cancel_check is not None and _effective_cancel():
                        raise ProductArtifactCancellationError(
                            "artifact verification was cancelled"
                        )
                    art = (
                        artifact_store.verify(aid)
                        if cancel_check is None
                        else artifact_store.verify(aid, cancel_check=_effective_cancel)
                    )
                    return aid, art
                except ProductArtifactCancellationError:
                    abort.set()
                    raise
                except (KeyError, RuntimeError, TypeError, ValueError) as exc:
                    abort.set()
                    raise ComponentPackError(
                        "installed pack CAS artifact identity is invalid"
                    ) from exc
                except BaseException:
                    abort.set()
                    raise

            size_by_artifact = {aid: sz for aid, _sha, sz, _ref in live_checks}
            total_verify_bytes = sum(size_by_artifact.get(aid, 0) for aid in to_verify)
            if len(to_verify) >= 2 and total_verify_bytes >= _PACK_PARALLEL_VERIFY_MIN_BYTES:
                workers = min(_pack_verify_workers(), len(to_verify))
                with ThreadPoolExecutor(
                    max_workers=workers, thread_name_prefix="ar-pack-cas"
                ) as pool:
                    futures = [
                        pool.submit(
                            contextvars.copy_context().run, _verify_one_artifact, aid
                        )
                        for aid in to_verify
                    ]
                    for future in futures:
                        aid, art = future.result()
                        verified_artifacts[aid] = art
            else:
                for aid in to_verify:
                    verified_id, art = _verify_one_artifact(aid)
                    verified_artifacts[verified_id] = art

        for artifact_id, sha256, size_bytes, permanent_reference_id in live_checks:
            artifact = verified_artifacts[artifact_id]
            if (
                artifact.artifact_id != artifact_id
                or artifact.sha256 != sha256
                or artifact.size_bytes != size_bytes
            ):
                raise ComponentPackError("installed pack CAS artifact identity differs")
            references = references_by_artifact.get(artifact_id)
            if references is None:
                try:
                    references = artifact_store.references(artifact_id)
                except (KeyError, RuntimeError, TypeError, ValueError) as exc:
                    raise ComponentPackError(
                        "installed pack artifact references are invalid"
                    ) from exc
                references_by_artifact[artifact_id] = references
            matching_references = tuple(
                reference
                for reference in references
                if reference.reference_id == permanent_reference_id
            )
            if len(matching_references) != 1:
                raise ComponentPackError(
                    "installed pack permanent reference is missing"
                )
            reference = matching_references[0]
            if (
                reference.artifact_id != artifact_id
                or reference.owner_kind != "component"
                or reference.owner_id != normalized_entry_id
                or reference.purpose != "installed-component-pack"
                or reference.retain_until_ns is not None
            ):
                raise ComponentPackError("installed pack permanent reference differs")

    result = dict(manifest)
    result["files"] = normalized_files
    return json.loads(_installed_manifest_bytes(result))


class QualifiedPackCacheProvider:
    """Resolve exact cached downloads or immutable AR-bundled pack files."""

    def __init__(
        self,
        cache_root: str | Path,
        *,
        bundled_roots: Sequence[str | Path] = (),
        payload_home: Any = None,
    ) -> None:
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.bundled_roots = tuple(
            Path(root).resolve(strict=False) for root in bundled_roots
        )
        # Baby step 8 (W2): None when AR_PAYLOAD_HOME is 0; asked only when the bundled roots lack a file.
        self.payload_home = payload_home

    @staticmethod
    def _is_link(path: Path) -> bool:
        return path.is_symlink() or (
            hasattr(path, "is_junction") and path.is_junction()
        )

    def _payload_file(self, source: Any, file_entry: Mapping[str, Any]) -> Any:
        from .payload_home import PayloadFile
        try:
            return PayloadFile.from_product_path(source.relative_path, file_entry.get("sha256"),
                                                 file_entry.get("size_bytes"))
        except ValueError:
            return None

    def _resolve_bundled(self, file_entry: Mapping[str, Any], *, fetch: bool = False,
                         cancelled: Callable[[], bool] | None = None) -> Path | None:
        """The bundled file, as before. Baby step 8 (W2): when the bundled roots lack it and the payload home is on,
        the store's or the payload folder's copy (fetch=False: located by size only; fetch=True: copied into the
        store and checked). None for an ar-bundled source the payload home could still fetch from its address."""
        source_uri = file_entry.get("source_uri")
        try:
            source = qualified_bundled_pack_source(source_uri)
        except ComponentPackAcquisitionError:
            if isinstance(source_uri, str) and source_uri.startswith("ar-bundled:"):
                raise ComponentPackError("bundled pack source URI is invalid")
            return None
        in_image = self._image_file(source)
        if in_image is not None:
            return in_image
        item = self._payload_file(source, file_entry) if self.payload_home is not None else None
        if item is not None:
            from .payload_home import PayloadRefused
            if fetch:
                try:
                    return self.payload_home.fetch(item, cancelled)  # W2b: the install's cancel, when it has one.
                except PayloadRefused as refusal:
                    prefix = "bundled pack source is unavailable: " if refusal.reason == "not_found" else ""
                    raise ComponentPackError(prefix + str(refusal)) from None
            located = self.payload_home.locate(item)
            if located is not None or self.payload_home.address is not None:
                return located
        raise ComponentPackError("bundled pack source is unavailable")

    def payload_state(self, file_entry: Mapping[str, Any]) -> str | None:
        """Baby step 8 (W2a C5): what the payload home would provide for an ar-bundled file that is in none of the
        image's homes (payload_home.STATE_WORDS); None when the home is off, the file is in the image, or it is not a
        payload file. Stat calls only."""
        if self.payload_home is None:
            return None
        try:
            source = qualified_bundled_pack_source(file_entry.get("source_uri"))
        except ComponentPackAcquisitionError:
            return None
        item = self._payload_file(source, file_entry)
        if item is None or self._image_file(source) is not None:
            return None
        return self.payload_home.state(item)

    def _image_file(self, source: Any) -> Path | None:
        """The file in one of the image's bundled roots, or None. A link on the way is refused."""
        for configured_root in self.bundled_roots:
            if self._is_link(configured_root) or not configured_root.is_dir():
                continue
            try:
                root = configured_root.resolve(strict=True)
            except FileNotFoundError:
                continue
            candidate = root.joinpath(*PurePosixPath(source.relative_path).parts)
            current = root
            unsafe = False
            for part in PurePosixPath(source.relative_path).parts:
                current = current / part
                if self._is_link(current):
                    unsafe = True
                    break
            if unsafe:
                raise ComponentPackError("bundled pack source traverses a link")
            try:
                resolved = candidate.resolve(strict=True)
            except FileNotFoundError:
                continue
            if not resolved.is_relative_to(root) or not stat.S_ISREG(
                resolved.lstat().st_mode
            ):
                raise ComponentPackError("bundled pack source escaped its root")
            return resolved
        return None

    def resolve(self, file_entry: Mapping[str, Any], *, cancelled: Callable[[], bool] | None = None) -> Path:
        bundled = self._resolve_bundled(file_entry, fetch=True, cancelled=cancelled)
        if bundled is not None:
            return bundled
        digest = _sha256(file_entry.get("sha256"), "pack file sha256")
        candidates = (
            self.cache_root / "sha256" / digest[:2] / digest,
            self.cache_root / "sha256" / digest,
            self.cache_root / digest,
        )
        for candidate in candidates:
            if candidate.is_file() and not candidate.is_symlink():
                return candidate.resolve(strict=True)
        raise ComponentPackError(f"qualified pack blob is not acquired: {digest}")


class MappingPackArtifactProvider:
    """Explicit artifact map used by builders and deterministic qualification."""

    def __init__(self, paths_by_sha256: Mapping[str, str | Path]) -> None:
        self.paths = {
            _sha256(digest, "artifact map sha256"): Path(path).resolve(strict=False)
            for digest, path in paths_by_sha256.items()
        }

    def resolve(self, file_entry: Mapping[str, Any], *,
                cancelled: Callable[[], bool] | None = None) -> Path:  # W2b: a local map has nothing to wait on.
        digest = _sha256(file_entry.get("sha256"), "pack file sha256")
        try:
            path = self.paths[digest]
        except KeyError as exc:
            raise ComponentPackError(f"pack artifact is unavailable: {digest}") from exc
        if path.is_symlink() or not path.is_file():
            raise ComponentPackError("pack artifact source must be a real file")
        return path.resolve(strict=True)


MIN_PACK_CACHE_RELEASE_BYTES = 8 * 1024 * 1024


def _release_pack_read_cache(path: Path) -> None:
    """Advise away finished large input reads, never data or live model memory.

    Installation retains a download, a CAS blob and a final projection. Input
    copies are released after copying; the final projection after transaction
    verification and cleanup, so idle packs do not retain several model sizes
    in Linux/WSL's page cache. This optional kernel
    hint issues no explicit fsync or deletion; reclamation is advisory. It
    cannot fail an installation on unsupported platforms/filesystems.
    """
    advise = getattr(os, "posix_fadvise", None)
    advice = getattr(os, "POSIX_FADV_DONTNEED", None)
    if advise is None or advice is None:
        return
    try:
        if path.is_symlink() or path.stat().st_size < MIN_PACK_CACHE_RELEASE_BYTES:
            return
        descriptor = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            metadata = os.fstat(descriptor)
            if stat.S_ISREG(metadata.st_mode) and metadata.st_size >= MIN_PACK_CACHE_RELEASE_BYTES:
                advise(descriptor, 0, 0, advice)
        finally:
            os.close(descriptor)
    except OSError as error:
        note_failure("component.pack_cache_release_failed",
                     "The page-cache release hint for a finished pack file failed, so idle model bytes may "
                     "stay cached.",
                     component="component_packs", error=error, code="component.pack_cache_release_failed",
                     kind="resource")
        pass


class SharedBlobPackInstallDriver:
    """Transactional isolated pack projection backed by the immutable product CAS."""

    activation = "managed_content_view"

    def __init__(
        self,
        *,
        driver_key: str,
        install_root: str | Path,
        locks: Mapping[str, Mapping[str, Any]],
        artifact_store: ProductArtifactStore,
        artifact_provider: ComponentPackArtifactProvider,
        legacy_artifact_store: ProductArtifactStore | None = None,
    ) -> None:
        self.driver_key = _text(driver_key, "driver_key")
        self.install_root = Path(install_root).resolve(strict=False)
        self.locks = {
            entry_id: validate_component_pack_lock(dict(lock))
            for entry_id, lock in locks.items()
        }
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if not callable(getattr(artifact_provider, "resolve", None)):
            raise TypeError("artifact_provider does not implement resolve")
        self.artifact_store = artifact_store
        self.legacy_artifact_store = legacy_artifact_store
        if legacy_artifact_store is not None and (
            not isinstance(legacy_artifact_store, ProductArtifactStore)
            or legacy_artifact_store.root == artifact_store.root
        ):
            raise TypeError("legacy_artifact_store must be a distinct ProductArtifactStore")
        self.artifact_provider = artifact_provider
        self.transaction_root = self.install_root / ".component-transactions"

    def _lock(self, entry_id: str) -> dict[str, Any]:
        try:
            return self.locks[entry_id]
        except KeyError as exc:
            raise ComponentDriverError("component pack lock is unavailable") from exc

    def initialize(
        self, *, transaction_id: str, step: Mapping[str, Any]
    ) -> dict[str, Any]:
        entry_id = str(step["id"])
        lock = self._lock(entry_id)
        if lock["activation"] != self.activation:
            raise ComponentDriverError(
                "immutable-rootfs packs must be assembled into a candidate image"
            )
        if lock["entry_category"] != step["category"]:
            raise ComponentDriverError("pack lock category differs from the plan")
        if (
            lock["version"] != step["target"]["version"]
            or lock["ref"] != step["target"]["ref"]
        ):
            raise ComponentDriverError("pack lock target differs from the plan")
        category = (
            "components" if step["category"] == "component" else "dependency-groups"
        )
        step_root = self.transaction_root / transaction_id / category / entry_id
        target = self.install_root / category / entry_id
        stage = step_root / "stage"
        backup = step_root / "backup"
        for candidate, label in (
            (step_root, "transaction step"),
            (target, "pack target"),
            (stage, "pack stage"),
            (backup, "pack backup"),
        ):
            _inside(candidate, self.install_root, label)
        previous_manifest_sha256: str | None = None
        initial_target_present = target.exists() or target.is_symlink()
        if initial_target_present:
            try:
                previous = _validated_installed_pack_manifest(
                    target,
                    entry_id=entry_id,
                    artifact_store=self.artifact_store,
                    legacy_artifact_store=self.legacy_artifact_store,
                )
            except ComponentPackError as exc:
                raise ComponentDriverError(
                    "installed pack manifest integrity is invalid"
                ) from exc
            previous_manifest_sha256 = hashlib.sha256(
                _installed_manifest_bytes(previous)
            ).hexdigest()
        created_at_ns = max(time.time_ns(), 1)
        lock_sha256 = component_pack_lock_sha256(lock)
        cas = "pack" if self.artifact_store.read_only_blobs else None
        installed_manifest_max_bytes = _pack_manifest_max_bytes(lock, cas=cas)
        return {
            **({"cas": cas} if cas is not None else {}),
            "driver_key": self.driver_key,
            "transaction_id": transaction_id,
            "category": step["category"],
            "id": entry_id,
            "lock_sha256": lock_sha256,
            "step_root": str(step_root),
            "stage_path": str(stage),
            "target_path": str(target),
            "backup_path": str(backup),
            "file_count": len(lock["files"]),
            "logical_bytes": sum(item["size_bytes"] for item in lock["files"]),
            "previous_manifest_sha256": previous_manifest_sha256,
            "installed_manifest_max_bytes": installed_manifest_max_bytes,
            "installed_manifest_sha256": None,
            "tree_sha256": None,
            "tree_file_count": 0,
            "total_bytes": 0,
            "shared_projection_files": 0,
            "isolated_copy_files": 0,
            "isolated_copy_bytes": 0,
            "initial_target_present": initial_target_present,
            "had_previous": False,
            "created_at_ns": created_at_ns,
            "status": "initialized",
        }

    def _paths(self, receipt: Mapping[str, Any]) -> tuple[Path, Path, Path, Path]:
        _pack_artifact_store(receipt, self.artifact_store, self.legacy_artifact_store)
        if receipt.get("driver_key") != self.driver_key:
            raise ComponentDriverError("receipt belongs to another pack driver")
        entry_id = str(receipt.get("id", ""))
        lock = self._lock(entry_id)
        if receipt.get("lock_sha256") != component_pack_lock_sha256(lock):
            raise ComponentDriverError("receipt pack lock changed")
        transaction_id = str(receipt.get("transaction_id", ""))
        if re.fullmatch(r"tx-[0-9a-f]{32}", transaction_id) is None:
            raise ComponentDriverError("receipt transaction identity is invalid")
        category = (
            "components"
            if receipt.get("category") == "component"
            else "dependency-groups"
        )
        expected_step = (
            self.transaction_root / transaction_id / category / entry_id
        ).resolve(strict=False)
        step_root = _inside(
            Path(str(receipt["step_root"])), self.install_root, "pack step"
        )
        stage = _inside(
            Path(str(receipt["stage_path"])), self.install_root, "pack stage"
        )
        target = _inside(
            Path(str(receipt["target_path"])), self.install_root, "pack target"
        )
        backup = _inside(
            Path(str(receipt["backup_path"])), self.install_root, "pack backup"
        )
        if (
            step_root != expected_step
            or stage != step_root / "stage"
            or backup != step_root / "backup"
        ):
            raise ComponentDriverError("pack receipt paths are not canonical")
        if target != (self.install_root / category / entry_id).resolve(strict=False):
            raise ComponentDriverError("pack target is not canonical")
        return step_root, stage, target, backup

    @staticmethod
    def _hash_file(path: Path, *, cancel_check=None) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while True:
                if cancel_check is not None and cancel_check():
                    raise ComponentDriverError("component pack file read was cancelled or timed out")
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def _load_projection_manifest(
        self,
        root: Path,
        lock: Mapping[str, Any],
        *,
        transaction_id: str,
        cas: str | None = None,
    ) -> dict[str, Any]:
        manifest_path = root / "pack-manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise ComponentDriverError("installed pack manifest is unavailable")
        try:
            manifest = read_bounded_json(
                manifest_path,
                max_bytes=MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES,
            )
            if not isinstance(manifest, dict) or not isinstance(
                manifest.get("files"), list
            ):
                raise ComponentPackError("installed pack manifest shape is invalid")
            projection_storage = [
                item.get("projection_storage") if isinstance(item, dict) else None
                for item in manifest["files"]
            ]
            expected = _pack_manifest_value(
                lock,
                transaction_id=transaction_id,
                projection_storage=projection_storage,
                cas=cas,
            )
        except (ComponentPackError, OSError, TypeError, ValueError) as exc:
            raise ComponentDriverError("installed pack manifest is invalid") from exc
        if _installed_manifest_bytes(manifest) != _installed_manifest_bytes(expected):
            raise ComponentDriverError("installed pack manifest differs from its lock")
        return manifest

    def _verify_projection_relationships(
        self,
        root: Path,
        lock: Mapping[str, Any],
        manifest: Mapping[str, Any],
    ) -> None:
        for file_entry, installed_file in zip(
            lock["files"], manifest["files"], strict=True
        ):
            target = root.joinpath(*PurePosixPath(file_entry["relative_path"]).parts)
            if target.is_symlink() or not target.is_file():
                raise ComponentDriverError("pack projection file is unavailable")
            projection = self._projection_path(file_entry)
            storage = installed_file["projection_storage"]
            if storage == "shared-hardlink":
                if (
                    projection.is_symlink()
                    or not projection.is_file()
                    or not os.path.samefile(target, projection)
                ):
                    raise ComponentDriverError(
                        "pack shared projection relationship differs"
                    )
            elif storage == "isolated-copy":
                if (
                    projection.exists()
                    and not projection.is_symlink()
                    and projection.is_file()
                    and os.path.samefile(target, projection)
                ):
                    raise ComponentDriverError(
                        "pack isolated projection relationship differs"
                    )
            else:
                raise ComponentDriverError("pack projection storage is invalid")

    def _remove_reference(self, reference_id: str, artifact_id: str, *, store=None) -> None:
        try:
            (self.artifact_store if store is None else store).remove_reference(
                reference_id,
                expected_artifact_id=artifact_id,
            )
        except KeyError:
            return

    def _ensure_reference(self, reference: ProductArtifactReference, *, store=None) -> None:
        try:
            (self.artifact_store if store is None else store).ensure_reference(reference)
        except ProductArtifactConflict as exc:
            raise ComponentDriverError("pack reference identity conflicts") from exc

    @property
    def _projection_root(self) -> Path:
        return self.install_root / ".component-pack-blobs" / "sha256"

    def _projection_path(self, file_entry: Mapping[str, Any]) -> Path:
        digest = _sha256(file_entry["sha256"], "pack projection sha256")
        suffix = "x" if file_entry["executable"] else "r"
        return self._projection_root / digest[:2] / f"{digest}-{suffix}"

    def _hardlink_supported(self) -> bool:
        self._projection_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self._projection_root.is_symlink() or not self._projection_root.is_dir():
            raise ComponentDriverError("pack projection root is unsafe")
        descriptor, source_name = tempfile.mkstemp(
            prefix=".hardlink-probe-", dir=self._projection_root
        )
        source = Path(source_name)
        target = source.with_suffix(".link")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(b"\0")
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(source, target, follow_symlinks=False)
            except (NotImplementedError, OSError):
                return False
            return (
                target.is_file()
                and not target.is_symlink()
                and os.path.samefile(source, target)
            )
        finally:
            for candidate in (target, source):
                try:
                    candidate.unlink()
                except FileNotFoundError:
                    pass

    def _storage_preflight(
        self,
        lock: Mapping[str, Any],
        *,
        hardlink_supported: bool,
        installed_manifest_bytes: int,
        store: ProductArtifactStore | None = None,
    ) -> dict[str, int]:
        store = self.artifact_store if store is None else store
        unique_blobs: dict[str, int] = {}
        unique_projections: dict[tuple[str, bool], int] = {}
        logical_bytes = 0
        for item in lock["files"]:
            digest = item["sha256"]
            size = item["size_bytes"]
            logical_bytes += size
            existing_size = unique_blobs.setdefault(digest, size)
            if existing_size != size:
                raise ComponentDriverError("pack digest has inconsistent sizes")
            unique_projections.setdefault((digest, item["executable"]), size)

        missing_cas_bytes = 0
        for digest, size in unique_blobs.items():
            try:
                artifact = store.require(f"sha256:{digest}")
            except KeyError:
                missing_cas_bytes += size
            else:
                if artifact.sha256 != digest or artifact.size_bytes != size:
                    raise ComponentDriverError("pack CAS identity differs")

        cas_device = store.root.stat().st_dev
        install_device = self.install_root.stat().st_dev
        missing_projection_bytes = 0
        for (digest, executable), size in unique_projections.items():
            projection = self._projection_path(
                {"sha256": digest, "executable": executable}
            )
            if projection.exists() or projection.is_symlink():
                mode = projection.lstat().st_mode
                if (
                    stat.S_ISLNK(mode)
                    or not stat.S_ISREG(mode)
                    or projection.stat().st_size != size
                ):
                    raise ComponentDriverError("pack shared projection is unsafe")
            else:
                share_cas = (
                    os.name != "nt" and hardlink_supported and not executable
                    and store.read_only_blobs and cas_device == install_device
                )
                if share_cas:
                    blob = store.blob_root / digest[:2] / digest
                    if blob.exists() or blob.is_symlink():
                        mode = blob.lstat().st_mode
                        share_cas = stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o400
                if not share_cas:
                    missing_projection_bytes += size

        isolated_copy_bytes = 0 if hardlink_supported else logical_bytes
        install_bytes = (
            missing_projection_bytes + isolated_copy_bytes + installed_manifest_bytes
        )
        if cas_device == install_device:
            required = missing_cas_bytes + install_bytes
            if shutil.disk_usage(self.install_root).free < required:
                raise ComponentDriverError("component pack needs more free disk space")
        else:
            if shutil.disk_usage(store.root).free < missing_cas_bytes:
                raise ComponentDriverError(
                    "component pack CAS needs more free disk space"
                )
            if shutil.disk_usage(self.install_root).free < install_bytes:
                raise ComponentDriverError(
                    "component pack projection needs more free disk space"
                )
        return {
            "missing_cas_bytes": missing_cas_bytes,
            "missing_projection_bytes": missing_projection_bytes,
            "isolated_copy_bytes": isolated_copy_bytes,
            "required_new_disk_bytes": missing_cas_bytes + install_bytes,
        }

    def _artifact_for(
        self,
        source: Path,
        file_entry: Mapping[str, Any],
        *,
        store: ProductArtifactStore | None = None,
    ) -> Any:
        store = self.artifact_store if store is None else store
        artifact_id = f"sha256:{file_entry['sha256']}"
        try:
            artifact = store.verify(artifact_id)
        except KeyError:
            try:
                artifact = store.put_file(
                    source,
                    media_type="application/octet-stream",
                    producer="shared-content-addressed-blob",
                    provenance={},
                    metadata={},
                    expected_sha256=file_entry["sha256"],
                    expected_size_bytes=file_entry["size_bytes"],
                )
            except ProductArtifactConflict as error:
                try:
                    artifact = store.verify(artifact_id)
                except KeyError:
                    raise ComponentDriverError("pack source differs from its exact lock") from error
        if (
            artifact.artifact_id != artifact_id
            or artifact.sha256 != file_entry["sha256"]
            or artifact.size_bytes != file_entry["size_bytes"]
        ):
            raise ComponentDriverError("pack CAS identity differs from its lock")
        return artifact

    def _ensure_shared_projection(
        self,
        blob: Path,
        file_entry: Mapping[str, Any],
    ) -> Path:
        projection = self._projection_path(file_entry)
        projection.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if projection.parent.is_symlink() or not projection.parent.is_dir():
            raise ComponentDriverError("pack projection directory is unsafe")
        expected_mode = 0o500 if file_entry["executable"] else 0o400
        if projection.exists() or projection.is_symlink():
            mode = projection.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ComponentDriverError("pack shared projection is unsafe")
            if (
                projection.stat().st_size != file_entry["size_bytes"]
                or self._hash_file(projection) != file_entry["sha256"]
            ):
                raise ComponentDriverError("pack shared projection failed integrity")
            if os.name != "nt" and stat.S_IMODE(mode) != expected_mode:
                raise ComponentDriverError("pack shared projection mode differs")
            return projection

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{file_entry['sha256']}.", suffix=".tmp", dir=projection.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            # Never chmod a CAS inode to make it suitable for another variant.
            # Product Media remains 0600; only already read-only pack blobs
            # with precisely matching permissions can share the projection.
            mode = blob.lstat().st_mode
            if (
                os.name != "nt" and stat.S_ISREG(mode)
                and stat.S_IMODE(mode) == expected_mode
                and blob.stat().st_dev == projection.parent.stat().st_dev
            ):
                temporary.unlink()
                try:
                    os.link(blob, temporary, follow_symlinks=False)
                except (NotImplementedError, OSError):
                    pass
                else:
                    if projection.exists() or projection.is_symlink():
                        raise ComponentDriverError("pack shared projection appeared concurrently")
                    os.replace(temporary, projection)
                    _fsync_directory(projection.parent)
                    return projection
            copied_digest = hashlib.sha256()
            copied_bytes = 0
            with blob.open("rb") as source, temporary.open("wb") as output:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    copied_bytes += len(chunk)
                    if copied_bytes > file_entry["size_bytes"]:
                        raise ComponentDriverError("pack projection copy exceeds its lock")
                    output.write(chunk)
                    copied_digest.update(chunk)
                output.flush()
                os.fsync(output.fileno())
            if os.name != "nt":
                temporary.chmod(expected_mode)
            if (
                copied_bytes != file_entry["size_bytes"]
                or temporary.stat().st_size != file_entry["size_bytes"]
                or copied_digest.hexdigest() != file_entry["sha256"]
            ):
                raise ComponentDriverError("pack projection copy failed integrity")
            if projection.exists() or projection.is_symlink():
                raise ComponentDriverError(
                    "pack shared projection appeared concurrently"
                )
            os.replace(temporary, projection)
            _fsync_directory(projection.parent)
            return projection
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _project_file(
        self,
        projection: Path,
        target: Path,
        file_entry: Mapping[str, Any],
        *,
        hardlink_supported: bool,
    ) -> str:
        if target.exists() or target.is_symlink():
            raise ComponentDriverError("pack projection target already exists")
        if hardlink_supported:
            try:
                os.link(projection, target, follow_symlinks=False)
            except (NotImplementedError, OSError):
                pass
            else:
                return "shared-hardlink"
        required = file_entry["size_bytes"]
        if shutil.disk_usage(target.parent).free < required:
            raise ComponentDriverError("pack isolated projection needs more disk space")
        try:
            shutil.copyfile(projection, target, follow_symlinks=False)
        except OSError as exc:
            raise ComponentDriverError(
                "pack file could not be projected from shared storage"
            ) from exc
        if os.name != "nt":
            target.chmod(0o500 if file_entry["executable"] else 0o400)
        return "isolated-copy"

    def _cleanup_unused_projections(
        self,
        files: Sequence[Mapping[str, Any]],
        *,
        strict: bool = True,
    ) -> list[str]:
        retained: list[str] = []
        variants = {(item["sha256"], item["executable"]) for item in files}
        for digest, executable in sorted(variants):
            projection = self._projection_path(
                {"sha256": digest, "executable": executable}
            )
            if not projection.exists() and not projection.is_symlink():
                continue
            mode = projection.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                if strict:
                    raise ComponentDriverError("pack shared projection is unsafe")
                retained.append(str(projection))
                continue
            cas_links = 0
            for store in (self.artifact_store, self.legacy_artifact_store):
                if store is None:
                    continue
                blob = store.blob_root / digest[:2] / digest
                if blob.is_file() and not blob.is_symlink() and os.path.samefile(blob, projection):
                    cas_links += 1
            if projection.stat().st_nlink == 1 + cas_links:
                try:
                    projection.unlink()
                    _fsync_directory(projection.parent)
                except OSError as error:
                    if strict:
                        raise
                    if os.path.lexists(projection):
                        note_failure("component.projection_not_removed",
                                     "A shared model file could not be deleted when a component was released, so it "
                                     "stays on disk.",
                                     component="component_packs", error=error, code="component.projection_not_removed")
                    else:
                        note_failure("component.projection_delete_unsynced",
                                     "A shared model file was deleted when a component was released, but its folder "
                                     "could not be synced, so the delete may not survive a power loss.",
                                     component="component_packs", error=error,
                                     code="component.projection_delete_unsynced")
                    retained.append(str(projection))
                    continue
                try:
                    projection.parent.rmdir()
                except OSError:
                    pass
        return retained

    def prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        store = _pack_artifact_store(value, self.artifact_store, self.legacy_artifact_store)
        _step_root, stage, _target, backup = self._paths(value)
        if (
            stage.exists()
            or stage.is_symlink()
            or backup.exists()
            or backup.is_symlink()
        ):
            raise ComponentDriverError("pack staging paths are not empty")
        lock = self._lock(str(value["id"]))
        records = _pack_file_records(
            lock,
            transaction_id=str(value["transaction_id"]),
        )
        if len(records) != value.get("file_count"):
            raise ComponentDriverError("pack receipt file count differs")
        projection_results: list[str] = []
        artifacts_by_id: dict[str, Any] = {}
        try:
            stage.mkdir(parents=True, exist_ok=False, mode=0o700)
            hardlink_supported = self._hardlink_supported()
            storage = self._storage_preflight(
                lock,
                hardlink_supported=hardlink_supported,
                installed_manifest_bytes=int(value["installed_manifest_max_bytes"]),
                store=store,
            )
            for index, (file_entry, receipt_file) in enumerate(
                zip(lock["files"], records, strict=True)
            ):
                cancelled = getattr(self, "_file_cancellation", None)  # W2b: set by the Python-runtime pack driver.
                source = (self.artifact_provider.resolve(file_entry) if cancelled is None
                          else self.artifact_provider.resolve(file_entry, cancelled=cancelled))
                if source.is_symlink() or not source.is_file():
                    raise ComponentDriverError("pack source is not a real file")
                # A verified CAS hit is authoritative; otherwise the import
                # hashes while copying and refuses mismatched bytes before
                # publication. Do not hash the same source once more up front.
                if source.stat().st_size != file_entry["size_bytes"]:
                    raise ComponentDriverError(
                        "pack source differs from its exact lock"
                    )
                blob: Path | None = None
                try:
                    artifact_id = receipt_file["artifact_id"]
                    try:
                        artifact = artifacts_by_id.get(artifact_id)
                        if artifact is None:
                            artifact = self._artifact_for(source, file_entry, store=store)
                            artifacts_by_id[artifact_id] = artifact
                    finally:
                        # Import is finished before the next large copy begins.
                        _release_pack_read_cache(source)
                    blob = store.root / artifact.relative_path
                    transaction_reference = ProductArtifactReference(
                        receipt_file["transaction_reference_id"],
                        artifact.artifact_id,
                        "component",
                        str(value["transaction_id"]),
                        "component-pack-transaction",
                        int(value["created_at_ns"]) + index,
                        None,
                    )
                    self._ensure_reference(transaction_reference, store=store)
                    target = stage.joinpath(
                        *PurePosixPath(file_entry["relative_path"]).parts
                    )
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    projection = self._ensure_shared_projection(blob, file_entry)
                    projection_results.append(
                        self._project_file(
                            projection,
                            target,
                            file_entry,
                            hardlink_supported=hardlink_supported,
                        )
                    )
                finally:
                    if blob is not None:
                        _release_pack_read_cache(blob)
            manifest_value = _pack_manifest_value(
                lock,
                transaction_id=str(value["transaction_id"]),
                projection_storage=projection_results,
                cas=value.get("cas"),
            )
            manifest_bytes = _installed_manifest_bytes(manifest_value)
            if len(manifest_bytes) > int(value["installed_manifest_max_bytes"]):
                raise ComponentDriverError("installed pack manifest preflight differs")
            manifest_path = stage / "pack-manifest.json"
            with manifest_path.open("xb") as stream:
                stream.write(manifest_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                manifest_path.chmod(0o400)
            tree_sha256, total, tree_file_count = _pack_tree_fingerprint(stage, lock, artifact_store=store,
                cancel_check=getattr(self, "_file_cancellation", None))
            value["installed_manifest_sha256"] = hashlib.sha256(
                manifest_bytes
            ).hexdigest()
            value["tree_sha256"] = tree_sha256
            value["tree_file_count"] = tree_file_count
            value["total_bytes"] = total
            value["shared_projection_files"] = projection_results.count(
                "shared-hardlink"
            )
            value["isolated_copy_files"] = projection_results.count("isolated-copy")
            value["isolated_copy_bytes"] = sum(
                file_entry["size_bytes"]
                for file_entry, result in zip(
                    lock["files"], projection_results, strict=True
                )
                if result == "isolated-copy"
            )
            value["required_new_disk_bytes"] = storage["required_new_disk_bytes"]
            value["status"] = "prepared"
            return value
        except BaseException:
            if stage.exists() or stage.is_symlink():
                remove_managed_directory(stage, self.install_root)
            for file_entry in records:
                self._remove_reference(
                    file_entry["transaction_reference_id"],
                    file_entry["artifact_id"],
                    store=store,
                )
            self._cleanup_unused_projections(lock["files"])
            raise

    def verify_prepared(self, receipt: Mapping[str, Any]) -> None:
        _step, stage, _target, _backup = self._paths(receipt)
        lock = self._lock(str(receipt["id"]))
        tree_sha256, total, count = _pack_tree_fingerprint(stage, lock, artifact_store=
            _pack_artifact_store(receipt, self.artifact_store, self.legacy_artifact_store),
            cancel_check=getattr(self, "_file_cancellation", None))
        if (
            tree_sha256 != receipt.get("tree_sha256")
            or total != receipt.get("total_bytes")
            or count != receipt.get("tree_file_count")
        ):
            raise ComponentDriverError("prepared pack view changed")
        manifest = self._load_projection_manifest(
            stage,
            lock,
            transaction_id=str(receipt["transaction_id"]),
            cas=receipt.get("cas"),
        )
        self._verify_projection_relationships(stage, lock, manifest)

    def commit(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        _clear_pack_stat_cache(self.install_root, str(value["id"]))
        _step, stage, target, backup = self._paths(value)
        self.verify_prepared(value)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if backup.exists() or backup.is_symlink():
            raise ComponentDriverError("pack backup already exists")
        had_previous = target.exists()
        if had_previous is not bool(value.get("initial_target_present")):
            raise ComponentDriverError("pack target changed during preparation")
        if had_previous:
            if target.is_symlink() or not target.is_dir():
                raise ComponentDriverError("existing pack target is unsafe")
            os.replace(target, backup)
        try:
            os.replace(stage, target)
        except BaseException:
            if backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
        _fsync_directory(target.parent)
        value["had_previous"] = had_previous
        value["status"] = "committed"
        return value

    def verify_committed(self, receipt: Mapping[str, Any]) -> None:
        _step, _stage, target, _backup = self._paths(receipt)
        lock = self._lock(str(receipt["id"]))
        tree_sha256, total, count = _pack_tree_fingerprint(target, lock, artifact_store=
            _pack_artifact_store(receipt, self.artifact_store, self.legacy_artifact_store),
            cancel_check=getattr(self, "_file_cancellation", None))
        if (
            tree_sha256 != receipt.get("tree_sha256")
            or total != receipt.get("total_bytes")
            or count != receipt.get("tree_file_count")
        ):
            raise ComponentDriverError("committed pack view changed")
        manifest = self._load_projection_manifest(
            target,
            lock,
            transaction_id=str(receipt["transaction_id"]),
            cas=receipt.get("cas"),
        )
        self._verify_projection_relationships(target, lock, manifest)

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        _clear_pack_stat_cache(self.install_root, str(value["id"]))
        store = _pack_artifact_store(value, self.artifact_store, self.legacy_artifact_store)
        _step, stage, target, backup = self._paths(value)
        lock = self._lock(str(value["id"]))
        records = _pack_file_records(
            lock,
            transaction_id=str(value["transaction_id"]),
        )
        if backup.exists() or backup.is_symlink():
            if backup.is_symlink() or not backup.is_dir():
                raise ComponentDriverError("pack backup is unsafe")
            if target.exists():
                remove_managed_directory(target, self.install_root)
            os.replace(backup, target)
            _fsync_directory(target.parent)
        elif (
            target.exists()
            and not stage.exists()
            and not value.get("initial_target_present")
        ):
            remove_managed_directory(target, self.install_root)
        if stage.exists() or stage.is_symlink():
            remove_managed_directory(stage, self.install_root)
        for file_entry in records:
            self._remove_reference(
                file_entry["transaction_reference_id"], file_entry["artifact_id"], store=store
            )
        self._cleanup_unused_projections(lock["files"])
        value["status"] = "rolled_back"
        return value

    def cleanup(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        store = _pack_artifact_store(value, self.artifact_store, self.legacy_artifact_store)
        step_root, stage, target, backup = self._paths(value)
        lock = self._lock(str(value["id"]))
        records = _pack_file_records(
            lock,
            transaction_id=str(value["transaction_id"]),
        )
        if value.get("status") == "rolled_back":
            # Rollback restored the former view. Never publish references to
            # the rejected replacement or discard the former view's references.
            if value.get("initial_target_present"):
                prior = _validated_installed_pack_manifest(target, entry_id=str(value["id"]),
                    artifact_store=self.artifact_store,
                    legacy_artifact_store=self.legacy_artifact_store)
                if hashlib.sha256(_installed_manifest_bytes(prior)).hexdigest() != value.get("previous_manifest_sha256"):
                    raise ComponentDriverError("rolled-back pack identity differs from the previous view")
            elif target.exists() or target.is_symlink():
                raise ComponentDriverError("rolled-back new pack still has a target")
            if backup.exists() or backup.is_symlink():
                raise ComponentDriverError("rolled-back pack still has a backup")
            if step_root.exists():
                remove_managed_directory(step_root, self.install_root)
            value["status"] = "cleaned"
            return value
        previous: dict[str, Any] | None = None
        if value.get("had_previous"):
            try:
                previous = _validated_installed_pack_manifest(
                    backup,
                    entry_id=str(value["id"]),
                    artifact_store=self.artifact_store,
                    legacy_artifact_store=self.legacy_artifact_store,
                    validate_live_artifacts=False,
                )
            except ComponentPackError as exc:
                raise ComponentDriverError(
                    "prior installed pack manifest integrity changed before cleanup"
                ) from exc
            previous_sha256 = hashlib.sha256(
                _installed_manifest_bytes(previous)
            ).hexdigest()
            previous_references = [
                {
                    "reference_id": item["permanent_reference_id"],
                    "artifact_id": item["artifact_id"],
                }
                for item in previous["files"]
            ]
            if previous_sha256 != value.get("previous_manifest_sha256"):
                raise ComponentDriverError(
                    "prior installed pack identity changed before cleanup"
                )
        else:
            previous_references = []
        if (
            not value.get("had_previous")
            and value.get("previous_manifest_sha256") is not None
        ):
            raise ComponentDriverError("pack receipt has unexpected prior identity")
        new_reference_ids: set[str] = set()
        for index, file_entry in enumerate(records):
            permanent_id = file_entry["permanent_reference_id"]
            new_reference_ids.add(permanent_id)
            artifact = store.require(file_entry["artifact_id"])
            self._ensure_reference(
                ProductArtifactReference(
                    permanent_id,
                    artifact.artifact_id,
                    "component",
                    str(value["id"]),
                    "installed-component-pack",
                    artifact.created_at_ns + index,
                    None,
                ),
                store=store,
            )
        previous_store = (
            None if previous is None else
            _pack_artifact_store(previous, self.artifact_store, self.legacy_artifact_store)
        )
        for prior in previous_references:
            if previous_store is not store or prior["reference_id"] not in new_reference_ids:
                self._remove_reference(prior["reference_id"], prior["artifact_id"], store=previous_store)
        retained_legacy_artifacts = []
        if previous_store is not None and previous_store is not store:
            for artifact_id in sorted({item["artifact_id"] for item in previous_references}):
                try:
                    previous_store.delete(artifact_id, confirmation=f"delete:{artifact_id}")
                except (KeyError, ProductArtifactConflict):
                    retained_legacy_artifacts.append(artifact_id)
        value["retained_legacy_artifact_ids"] = retained_legacy_artifacts
        for file_entry in records:
            self._remove_reference(
                file_entry["transaction_reference_id"], file_entry["artifact_id"], store=store
            )
        for candidate in (stage, backup):
            if candidate.exists() or candidate.is_symlink():
                remove_managed_directory(candidate, self.install_root)
        if previous is not None:
            self._cleanup_unused_projections(previous["files"])
        self._cleanup_unused_projections(lock["files"])
        if step_root.exists():
            remove_managed_directory(step_root, self.install_root)
        for directory in (
            step_root.parent,
            self.transaction_root / str(value["transaction_id"]),
        ):
            if directory.exists() and directory.is_dir() and not directory.is_symlink():
                try:
                    directory.rmdir()
                except OSError:
                    pass
        # Verification has finished. Retaining an entire idle model here can
        # consume Windows headroom even when WSL reports it as reclaimable.
        for file_entry in lock["files"]:
            _release_pack_read_cache(target.joinpath(*PurePosixPath(file_entry["relative_path"]).parts))
        value["status"] = "cleaned"
        return value


class SharedGroupActivationDriver:
    """Records a shared dependency group AR can activate. Owns no files on disk."""

    def __init__(self, kind: str, evidence_for):
        self.driver_key = f"dependency-kind:{kind}"
        self._evidence_for = evidence_for

    def initialize(self, *, transaction_id: str, step: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "transaction_id": transaction_id,
            "id": step["id"],
            "target": dict(step["target"]),
            "evidence_sha256": None,
            "status": "initialized",
        }

    def prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        evidence = self._evidence_for(receipt["id"])
        if evidence is None:
            raise ComponentDriverError(f"shared group {receipt['id']} cannot be activated here")
        return {**receipt, "evidence_sha256": evidence["evidence_sha256"], "status": "prepared"}

    def verify_prepared(self, receipt: Mapping[str, Any]) -> None:
        if not receipt.get("evidence_sha256"):
            raise ComponentDriverError("shared group activation has no evidence")

    verify_committed = verify_prepared

    def commit(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        return {**receipt, "status": "committed"}

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        return {**receipt, "status": "rolled_back"}

    def cleanup(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        return {**receipt, "status": "cleaned"}


class QualifiedComponentPackManager:
    """Review, install, recover, and inspect qualified general component packs."""

    def __init__(
        self,
        *,
        state_authority: OptionalComponentStateAuthority,
        artifact_store: ProductArtifactStore,
        install_root: str | Path,
        locks: Mapping[str, Mapping[str, Any]],
        artifact_provider: ComponentPackArtifactProvider,
        operation_log: OperationDebugLog,
        acquirer: QualifiedComponentPackAcquirer | None = None,
        acquisition_request_factory: (
            ComponentPackAcquisitionRequestFactory | None
        ) = None,
        python_assembler=None,
        legacy_artifact_store: ProductArtifactStore | None = None,
    ) -> None:
        if not isinstance(state_authority, OptionalComponentStateAuthority):
            raise TypeError("state_authority must be OptionalComponentStateAuthority")
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog")
        if (acquirer is None) != (acquisition_request_factory is None):
            raise TypeError(
                "acquirer and acquisition_request_factory must be composed together"
            )
        if acquirer is not None and not isinstance(
            acquirer, QualifiedComponentPackAcquirer
        ):
            raise TypeError("acquirer must be QualifiedComponentPackAcquirer")
        if acquisition_request_factory is not None and not callable(
            acquisition_request_factory
        ):
            raise TypeError("acquisition_request_factory must be callable")
        self.state_authority = state_authority
        self.artifact_store = artifact_store
        self.legacy_artifact_store = legacy_artifact_store
        self.install_root = Path(install_root).resolve(strict=False)
        self.locks = {
            entry_id: validate_component_pack_lock(dict(lock))
            for entry_id, lock in locks.items()
        }
        self.artifact_provider = artifact_provider
        self.operation_log = operation_log
        self.acquirer = acquirer
        self.acquisition_request_factory = acquisition_request_factory
        self.python_assembler = python_assembler
        self._upload_lock = threading.Lock()
        self._file_uploads: VmeMediaUploadStore | None = None
        self.planner = OptionalComponentPlanner(
            state_authority.catalog, operation_log=operation_log
        )

    @property
    def qualified_pack_ids(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.locks) - set(self.unavailable_bundled_pack_ids)))

    @property
    def payload_pack_states(self) -> dict[str, str]:
        """Baby step 8 (W2a C5): for each pack with a file the payload home would provide, the least ready state
        among them (payload_home.STATE_WORDS). Stat calls only: no network, no hashing."""
        payload_state = getattr(self.artifact_provider, "payload_state", None)
        if payload_state is None:
            return {}
        order = ("in_store", "folder_unhashed", "address_only", "missing")
        states = {}
        for entry_id, lock in self.locks.items():
            for row in lock["files"]:
                try:
                    state = payload_state(row)
                except (ComponentPackError, OSError):
                    state = "missing"
                if state is not None and order.index(state) >= order.index(states.get(entry_id, "in_store")):
                    states[entry_id] = state
        return states

    @property
    def unavailable_bundled_pack_ids(self) -> tuple[str, ...]:
        if not isinstance(self.artifact_provider, QualifiedPackCacheProvider):
            return ()
        missing = []
        for entry_id, lock in self.locks.items():
            for row in lock["files"]:
                if not row["source_uri"].startswith("ar-bundled:"):
                    continue
                try:
                    path = self.artifact_provider._resolve_bundled(row)
                    if path is None and getattr(self.artifact_provider, "payload_home", None) is not None:
                        continue  # Baby step 8 (W2): the payload address will be asked at install.
                    if path is None or path.stat().st_size != row["size_bytes"]:
                        raise ComponentPackError("bundled pack source is unavailable")
                except (ComponentPackError, OSError):
                    missing.append(entry_id)
                    break
        return tuple(sorted(missing))

    @property
    def isolated_python_available(self) -> bool:
        return self.python_assembler is not None

    @property
    def acquisition_available(self) -> bool:
        return (
            self.acquirer is not None and self.acquisition_request_factory is not None
        )

    def setup_download_timeout_seconds(self) -> float:
        """Fit a background acquisition inside its configured lease and cleanup."""
        lease_ns = getattr(self.acquisition_request_factory, "lease_duration_ns", None)
        if type(lease_ns) is not int or lease_ns < 6_000_000_000:
            raise ComponentPackAcquisitionUnavailable(
                "background setup needs a download lease with time for cleanup"
            )
        return min(1800.0, (lease_ns - 5_000_000_000) / 1_000_000_000)

    def acquisition_progress(
        self, reviewed_bundle_sha256: str, operation_id: str
    ) -> dict[str, Any]:
        """Return only the active reviewed download's bounded counters."""

        if self.acquirer is None:
            return {"state": "inactive"}
        return self.acquirer.progress_snapshot(reviewed_bundle_sha256, operation_id)

    def upload_file(
        self, payload: Mapping[str, Any], *, principal_id: str,
        check_active: Callable[[], None],
    ) -> dict[str, Any]:
        """Import one exact qualified file, without installing or running it."""
        if self.acquirer is None:
            raise ComponentPackAcquisitionUnavailable("package acquisition is unavailable")
        phase = payload.get("phase")
        if phase not in {"begin", "chunk", "status", "finish", "abort"}:
            raise ComponentPlanRejectedError("unknown package upload phase")
        entry_id = _text(payload.get("entry_id"), "entry_id")
        lock = self.locks.get(entry_id)
        index = payload.get("file_index")
        if (lock is None or lock["activation"] not in {"managed_content_view", "isolated_python_runtime", "native_inference_runtime"}
                or payload.get("lock_sha256") != component_pack_lock_sha256(lock)
                or type(index) is not int or not 0 <= index < len(lock["files"])):
            raise ComponentPlanRejectedError("package file selection is stale or invalid")
        selected = lock["files"][index]
        qualified_pack_source(selected["source_uri"])
        owner = hashlib.sha256(_canonical([principal_id, entry_id, payload["lock_sha256"], index])).hexdigest()
        upload_id = payload.get("upload_id")
        check_active()
        if phase == "begin":
            if payload.get("confirmed") is not True:
                raise ComponentPlanRejectedError("local file import requires confirmation")
            bundle = self._current_review(payload.get("reviewed_bundle"))
            if (not bundle["acquisition_ready"]
                    or not any(pack["entry_id"] == entry_id for pack in bundle["packs"])
                    or payload.get("accepted_license_sha256") != bundle["required_license_acceptances"]):
                raise ComponentPlanRejectedError("local file import needs the exact review and licenses")
        with self._upload_lock:
            if self._file_uploads is None:
                self._file_uploads = VmeMediaUploadStore(
                    self.acquirer.cache_root / ".uploads", self.artifact_store,
                    allowed_media_types=frozenset(f["media_type"] for pack in self.locks.values() for f in pack["files"]),
                    signature_matches=lambda _kind, _prefix: True,  # Exact whole-file digest is checked below.
                )
            uploads = self._file_uploads
        if phase == "begin":
            return uploads.begin(owner, upload_id, selected["media_type"], selected["size_bytes"])
        if phase == "chunk":
            return uploads.append(owner, upload_id, payload.get("offset"), payload.get("data_base64"),
                                  payload.get("chunk_sha256"), check_active=check_active)
        if phase == "status":
            return uploads.status(owner, upload_id)
        if phase == "abort":
            return uploads.abort(owner, upload_id)
        def publish_file(path: Path) -> str:
            self.acquirer.import_local_blob(
                path, selected, cancellation_requested=lambda: uploads._cancelled(check_active),
            )
            return "sha256:" + selected["sha256"]

        result = uploads.finish(owner, upload_id, check_active=check_active, publish_file=publish_file)
        return {**result, "verified": True, "entry_id": entry_id, "file_index": index}

    def _driver(self, entry_id: str, *, cancellation_requested=lambda: False) -> SharedBlobPackInstallDriver:
        lock = self.locks[entry_id]
        factory = SharedBlobPackInstallDriver
        extra = {}
        if lock["activation"] in {"isolated_python_runtime", "native_inference_runtime"}:
            from .isolated_python_runtime import python_pack_driver
            factory = python_pack_driver
            extra = {"assembler": self.python_assembler, "cancellation_requested": cancellation_requested}
            if lock["activation"] == "native_inference_runtime":
                from . import native_inference_runtime
                extra["runtime_api"] = native_inference_runtime
        return factory(
            **extra,
            driver_key=f"{lock['entry_category']}:{entry_id}",
            install_root=self.install_root,
            locks=self.locks,
            artifact_store=self.artifact_store,
            legacy_artifact_store=self.legacy_artifact_store,
            artifact_provider=self.artifact_provider,
        )

    def shared_group_activations(self) -> dict[str, dict[str, str]]:
        """Shared dependency groups this installation can activate on demand."""
        probe = getattr(getattr(self, "python_environments", None), "available_groups", None)
        if not callable(probe):
            return {}  # Not wired: preserve exact fail-closed behaviour.
        available = probe()
        result: dict[str, dict[str, str]] = {}
        for group_id, group in self.planner.groups.items():
            target = group["target"]
            if target["qualification_status"] != "qualified":
                continue
            if group["kind"] == "python":
                found = available.get(group_id)
                if found is None or found["ref"] != target["ref"]:
                    continue
                kind, digest = "python_environment", found["evidence_sha256"]
            elif group_id == "system.media-core":
                from .mixed_rootfs_runtime import observe_system_media_core
                try:
                    digest = observe_system_media_core(
                        group,
                        repository_roots=(
                            Path(__file__).resolve().parents[2],
                            Path("/usr/local/share/agent-rocko/source"),
                        ),
                    )
                except (OSError, ValueError):
                    continue
                kind = "verified_image_tools"
            else:
                continue
            result[group_id] = {
                "entry_id": group_id,
                "activation": kind,
                "evidence_sha256": digest,
            }
        return result

    def _drivers(self, *, cancellation_requested=lambda: False) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for entry_id, lock in self.locks.items():
            category = lock["entry_category"]
            driver_key = f"{category}:{entry_id}"
            result[driver_key] = self._driver(entry_id, cancellation_requested=cancellation_requested)
        for kind in ("python", "system"):
            driver = SharedGroupActivationDriver(
                kind, lambda group_id: self.shared_group_activations().get(group_id)
            )
            result[driver.driver_key] = driver
        return result

    @staticmethod
    def _bundle_sha256(value: Mapping[str, Any]) -> str:
        payload = {key: item for key, item in value.items() if key != "review_sha256"}
        return hashlib.sha256(_canonical(payload)).hexdigest()

    @staticmethod
    def _storage_review(locks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        unique_blobs: dict[str, int] = {}
        unique_projections: dict[tuple[str, bool], int] = {}
        logical_bytes = 0
        manifest_bytes = 0
        file_count = 0
        for lock in locks:
            manifest_bytes += _pack_manifest_max_bytes(lock)
            for item in lock["files"]:
                file_count += 1
                logical_bytes += item["size_bytes"]
                existing = unique_blobs.setdefault(item["sha256"], item["size_bytes"])
                if existing != item["size_bytes"]:
                    raise ComponentPackError("pack digest has inconsistent sizes")
                unique_projections.setdefault(
                    (item["sha256"], item["executable"]), item["size_bytes"]
                )
        from .isolated_python_runtime import assembly_disk_allowance
        expansion = sum(lock.get("isolated_runtime", {}).get("max_expanded_bytes", 0) for lock in locks)
        assembly = sum(assembly_disk_allowance(lock["isolated_runtime"]) for lock in locks if "isolated_runtime" in lock)
        cas_bytes = sum(unique_blobs.values())
        projection_bytes = sum(unique_projections.values())
        return {
            "shared_blob_store": True,
            "projection_strategy": "canonical-mode-hardlink-with-isolated-copy-fallback",
            "file_instances": file_count,
            "logical_view_bytes": logical_bytes,
            "unique_cas_blob_bytes": cas_bytes,
            "unique_canonical_projection_bytes": projection_bytes,
            "installed_manifest_bytes_upper_bound": manifest_bytes,
            **({"isolated_runtime_expansion_bytes_upper_bound": expansion,
                "isolated_runtime_assembly_bytes_upper_bound": assembly} if expansion else {}),
            "best_case_new_disk_bytes": cas_bytes + projection_bytes + manifest_bytes
            + assembly,
            "worst_case_new_disk_bytes": cas_bytes
            + projection_bytes
            + logical_bytes
            + manifest_bytes
            + assembly,
            "isolated_copy_fallback_bytes_upper_bound": logical_bytes,
        }

    def review(
        self,
        component_ids: Sequence[str],
        *,
        confirm_expensive: bool,
        repair_components: Sequence[str] = (),
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        plan = self.planner.plan(
            component_ids,
            state=self.state_authority.observe(),
            expensive_work_confirmed=confirm_expensive,
            repair_components=repair_components,
        )
        required_entries = [
            row
            for row in [*plan["shared_dependency_groups"], *plan["components"]]
            if row["action"] in {"install", "update"}
        ]
        blockers = []
        acquisition_blockers = []
        packs = []
        required_acceptances: dict[str, str] = {}
        https_file_count = 0
        bundled_file_count = 0
        activations = (
            self.shared_group_activations()
            if any(row["id"] not in self.locks for row in required_entries)
            else {}
        )
        activated = []
        for row in required_entries:
            lock = self.locks.get(row["id"])
            if lock is None:
                if row["id"] in activations:
                    activated.append(activations[row["id"]])
                else:
                    blockers.append({"entry_id": row["id"], "code": "pack.lock_missing"})
                continue
            if (
                lock["version"] != row["target"]["version"]
                or lock["ref"] != row["target"]["ref"]
            ):
                blockers.append({"entry_id": row["id"], "code": "pack.target_mismatch"})
                continue
            if lock["activation"] in {"isolated_python_runtime", "native_inference_runtime"}:
                if self.python_assembler is None:
                    blockers.append({"entry_id": row["id"], "code": "pack.runtime_assembler_unavailable"})
            elif lock["activation"] != "managed_content_view":
                blockers.append({"entry_id": row["id"], "code": "pack.build_only"})
            for license_value in lock["licenses"]:
                if license_value["acceptance_required"]:
                    acceptance_sha256 = hashlib.sha256(
                        _canonical(license_value)
                    ).hexdigest()
                    existing = required_acceptances.setdefault(
                        license_value["id"], acceptance_sha256
                    )
                    if existing != acceptance_sha256:
                        blockers.append(
                            {"entry_id": row["id"], "code": "pack.license_conflict"}
                        )
            reviewed_files = []
            for file_index, file_entry in enumerate(lock["files"]):
                if cancel_check is not None and cancel_check():
                    raise ComponentDriverError("component pack review was cancelled or timed out")
                source_uri = file_entry["source_uri"]
                source_origin = None
                try:
                    source = qualified_pack_source(source_uri)
                    source_origin = source.origin
                    https_file_count += 1
                except ComponentPackAcquisitionError:
                    try:
                        bundled = qualified_bundled_pack_source(source_uri)
                    except ComponentPackAcquisitionError:
                        acquisition_blockers.append(
                            {
                                "entry_id": row["id"],
                                "relative_path": file_entry["relative_path"],
                                "code": "pack.source_not_qualified_https",
                            }
                        )
                    else:
                        source_origin = bundled.origin
                        try:
                            # Baby step 8 (W2a C5): a file the payload home will provide is not copied or hashed
                            # here; the catalog says its state in plain words and the install checks it.
                            payload_state = getattr(self.artifact_provider, "payload_state", lambda entry: None)(
                                file_entry)
                            if payload_state == "missing":
                                raise ComponentPackError("bundled pack source is unavailable")
                            bundled_path = (None if payload_state is not None
                                            else self.artifact_provider.resolve(file_entry))
                            if bundled_path is None:
                                pass
                            elif (
                                bundled_path.is_symlink()
                                or not bundled_path.is_file()
                                or bundled_path.stat().st_size
                                != file_entry["size_bytes"]
                                or SharedBlobPackInstallDriver._hash_file(
                                    bundled_path, **({"cancel_check": cancel_check} if cancel_check is not None else {}))
                                != file_entry["sha256"]
                            ):
                                raise ComponentPackError(
                                    "bundled pack source differs from its lock"
                                )
                        except (OSError, ComponentPackError):
                            blockers.append(
                                {
                                    "entry_id": row["id"],
                                    "code": "pack.bundled_source_unavailable_or_mismatched",
                                }
                            )
                        else:
                            bundled_file_count += 1
                reviewed_files.append(
                    {
                        "file_index": file_index,
                        "relative_path": file_entry["relative_path"],
                        "role": file_entry["role"],
                        "sha256": file_entry["sha256"],
                        "size_bytes": file_entry["size_bytes"],
                        "media_type": file_entry["media_type"],
                        "license_id": file_entry["license_id"],
                        "executable": file_entry["executable"],
                        "source_origin": source_origin,
                        "source_uri_sha256": hashlib.sha256(
                            source_uri.encode("utf-8")
                        ).hexdigest(),
                    }
                )
            packs.append(
                {
                    "entry_id": row["id"],
                    "lock_sha256": component_pack_lock_sha256(lock),
                    "activation": lock["activation"],
                    "file_count": len(lock["files"]),
                    "total_bytes": sum(item["size_bytes"] for item in lock["files"]),
                    "sbom": dict(lock["sbom"]),
                    "gpu_execution_required": lock["gpu_execution_required"],
                    "files": reviewed_files,
                }
            )
        bundle = {
            "schema_version": 1,
            "component_plan": plan,
            "packs": packs,
            "required_license_acceptances": required_acceptances,
            "blockers": blockers,
            "acquisition_blockers": acquisition_blockers,
            "execution_ready": plan["execution_ready"] and not blockers,
            "acquisition_required": https_file_count > 0,
            "acquisition_ready": (
                https_file_count > 0
                and plan["execution_ready"]
                and not blockers
                and not acquisition_blockers
            ),
            "https_file_count": https_file_count,
            "bundled_file_count": bundled_file_count,
            "automatic_execution": False,
            "live_python_mutation": False,
            "gpu_execution_performed": False,
            "storage_preflight": self._storage_review(
                [self.locks[pack["entry_id"]] for pack in packs]
            ),
        }
        if activated:
            bundle["shared_group_activations"] = activated
        bundle["review_sha256"] = self._bundle_sha256(bundle)
        return bundle

    def _current_review(self, reviewed_bundle: Mapping[str, Any], *, cancel_check=None) -> dict[str, Any]:
        if not isinstance(reviewed_bundle, Mapping):
            raise TypeError("reviewed_bundle must be an object")
        bundle = json.loads(_canonical(dict(reviewed_bundle)))
        if bundle.get("review_sha256") != self._bundle_sha256(bundle):
            raise ComponentPlanRejectedError("component pack review digest differs")
        plan = bundle.get("component_plan")
        if not isinstance(plan, dict):
            raise ComponentPlanRejectedError("component pack review plan is invalid")
        selected = plan.get("selected_components")
        repairs = plan.get("repair_components")
        confirmation = plan.get("confirmation")
        if (
            not isinstance(selected, list)
            or any(not isinstance(item, str) for item in selected)
            or not isinstance(repairs, list)
            or any(not isinstance(item, str) for item in repairs)
            or not isinstance(confirmation, dict)
            or not isinstance(confirmation.get("confirmed"), bool)
        ):
            raise ComponentPlanRejectedError("component pack review inputs are invalid")
        current = self.review(
            selected,
            confirm_expensive=confirmation["confirmed"],
            repair_components=repairs,
            **({"cancel_check": cancel_check} if cancel_check is not None else {}),
        )
        if current["review_sha256"] != bundle["review_sha256"] or _canonical(
            current
        ) != _canonical(bundle):
            raise ComponentPlanRejectedError(
                "component pack review is stale or differs from current locks"
            )
        return current

    def _installed_storage_report(self, entry_ids: Sequence[str], *, cancel_check=None) -> dict[str, Any]:
        storage_modes: set[str] = set()
        logical_bytes = 0
        isolated_copy_bytes = 0
        file_count = 0
        for entry_id in entry_ids:
            if cancel_check is not None and cancel_check():
                raise ComponentDriverError("component pack storage report was cancelled or timed out")
            lock = self.locks[entry_id]
            category = (
                "components"
                if lock["entry_category"] == "component"
                else "dependency-groups"
            )
            manifest = _validated_installed_pack_manifest(
                self.install_root / category / entry_id,
                entry_id=entry_id,
                artifact_store=self.artifact_store,
                legacy_artifact_store=self.legacy_artifact_store,
                expected_lock=lock,
                cancel_check=cancel_check,
            )
            self._driver(entry_id)._verify_projection_relationships(
                self.install_root / category / entry_id,
                lock,
                manifest,
            )
            for item in manifest["files"]:
                file_count += 1
                logical_bytes += item["size_bytes"]
                storage_modes.add(item["projection_storage"])
                if item["projection_storage"] == "isolated-copy":
                    isolated_copy_bytes += item["size_bytes"]
        if not storage_modes:
            projection_storage = "none"
        elif storage_modes == {"shared-hardlink"}:
            projection_storage = "shared-hardlink"
        elif storage_modes == {"isolated-copy"}:
            projection_storage = "isolated-copy"
        else:
            projection_storage = "mixed"
        return {
            "shared_blob_store": True,
            "shared_projection_store": isolated_copy_bytes == 0,
            "projection_storage": projection_storage,
            "projected_file_count": file_count,
            "logical_view_bytes": logical_bytes,
            "isolated_copy_bytes": isolated_copy_bytes,
        }

    def acquire(
        self,
        reviewed_bundle: Mapping[str, Any],
        *,
        accepted_license_sha256: Mapping[str, str],
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float = 300,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        """Acquire exact reviewed files only; installation is a later action."""

        if not isinstance(confirmed, bool) or not confirmed:
            raise ComponentPlanRejectedError(
                "component pack acquisition needs explicit confirmation"
            )
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if cancellation_requested is not None and cancellation_requested():
            raise ComponentPackAcquisitionCancelled(
                "component-pack acquisition was cancelled before effects"
            )
        operation_id = _text(operation_id, "operation_id", maximum=128)
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= float(timeout_seconds) <= 1800
        ):
            raise ComponentPlanRejectedError(
                "component pack acquisition timeout is outside 1..1800"
            )
        bundle = self._current_review(reviewed_bundle)
        if cancellation_requested is not None and cancellation_requested():
            raise ComponentPackAcquisitionCancelled(
                "component-pack acquisition was cancelled before effects"
            )
        if bundle.get("acquisition_ready") is not True:
            raise ComponentPlanRejectedError(
                "component pack review is not ready for acquisition"
            )
        required = bundle.get("required_license_acceptances")
        if (
            not isinstance(required, dict)
            or not isinstance(accepted_license_sha256, Mapping)
            or dict(accepted_license_sha256) != required
        ):
            raise ComponentPlanRejectedError(
                "component pack license acceptance differs"
            )
        if not self.acquisition_available:
            raise ComponentPackAcquisitionUnavailable(
                "qualified component-pack acquisition is not composed"
            )
        locks = []
        for pack in bundle["packs"]:
            entry_id = pack["entry_id"]
            lock = self.locks.get(entry_id)
            if lock is None or component_pack_lock_sha256(lock) != pack["lock_sha256"]:
                raise ComponentPlanRejectedError(
                    "component pack lock changed after review"
                )
            locks.append(lock)
        unique_blobs: dict[str, int] = {}
        for lock in locks:
            for file_entry in lock["files"]:
                try:
                    qualified_pack_source(file_entry["source_uri"])
                except ComponentPackAcquisitionError:
                    qualified_bundled_pack_source(file_entry["source_uri"])
                    continue
                digest = file_entry["sha256"]
                size = file_entry["size_bytes"]
                existing = unique_blobs.setdefault(digest, size)
                if existing != size:
                    raise ComponentPlanRejectedError(
                        "component pack digest has inconsistent byte counts"
                    )
        unique_bytes = sum(unique_blobs.values())
        if cancellation_requested is not None and cancellation_requested():
            raise ComponentPackAcquisitionCancelled(
                "component-pack acquisition was cancelled before effects"
            )
        request = self.acquisition_request_factory(
            bundle["review_sha256"],
            operation_id,
            unique_bytes,
            float(timeout_seconds),
        )
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError(
                "acquisition_request_factory must return GlobalResourceRequest"
            )
        if request.operation_id != operation_id:
            raise ComponentPlanRejectedError(
                "component-pack H2 request operation attribution differs"
            )
        receipt: ComponentPackAcquisitionReceipt = self.acquirer.acquire(
            locks,
            request,
            reviewed_bundle_sha256=bundle["review_sha256"],
            confirmed=True,
            timeout_seconds=float(timeout_seconds),
            cancellation_requested=cancellation_requested,
        )
        return {
            **receipt.as_dict(),
            "license_acceptance_sha256": dict(required),
            "installation_performed": False,
        }

    def installation_status(self, operation_id: str, plan_digest: str) -> dict[str, Any]:
        """Observe a recorded transaction, without replaying/recovering any effect."""
        if not isinstance(operation_id, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", operation_id) is None:
            raise ComponentPlanRejectedError("operation_id is invalid")
        if not isinstance(plan_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", plan_digest) is None:
            raise ComponentPlanRejectedError("plan_digest is invalid")
        matches = [item for item in ComponentTransactionJournalStore(self.state_authority.state_root).list()
                   if item["operation_id"] == operation_id]
        result = {"operation_id": operation_id, "plan_digest": plan_digest,
                  "transaction_id": None, "phase": "unknown", "steps_completed": 0, "steps_total": 0}
        if not matches:
            # No journal can mean dispatch has not arrived yet. Never report
            # this as failed/finished or authorize an automatic retry.
            return result
        if len(matches) != 1 or matches[0]["plan_digest"] != plan_digest:
            raise ComponentPlanRejectedError("installation identity differs from the recorded transaction")
        journal = matches[0]
        return {**result, "transaction_id": journal["transaction_id"], "phase": journal["phase"],
                "steps_completed": sum(step["status"] in {"verified", "cleaned", "rolled_back"}
                                       for step in journal["steps"]),
                "steps_total": len(journal["steps"])}

    def install(
        self,
        reviewed_bundle: Mapping[str, Any],
        *,
        accepted_license_sha256: Mapping[str, str],
        confirmed: bool,
        operation_id: str,
        cancellation_requested=lambda: False,
    ) -> Mapping[str, Any]:
        if not isinstance(confirmed, bool) or not confirmed:
            raise ComponentPlanRejectedError(
                "component pack install needs confirmation"
            )
        if not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable")
        if not isinstance(operation_id, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", operation_id) is None:
            raise ComponentPlanRejectedError("operation_id is invalid")
        # Stop an expensive Python install before re-hashing its review or
        # creating a transaction. This is a start check, not mid-install eviction.
        packs = reviewed_bundle.get("packs", ()) if isinstance(reviewed_bundle, Mapping) else ()
        if self.python_assembler is not None and isinstance(packs, (list, tuple)):
            for pack in packs:
                entry_id = pack.get("entry_id") if isinstance(pack, Mapping) else None
                if (isinstance(entry_id, str)
                        and self.locks.get(entry_id, {}).get("activation") in {"isolated_python_runtime", "native_inference_runtime"}):
                    self.python_assembler.preflight(cancellation_requested)
                    break
        def read_phase(phase):
            if self.python_assembler is None:
                return nullcontext(cancellation_requested)
            timeout = max((lock.get("isolated_runtime", {}).get("timeout_seconds", 300)
                           for lock in self.locks.values()), default=300)
            return self.python_assembler.file_phase(
                {"operation_id": operation_id, "id": "component-packs"}, phase=phase,
                timeout_seconds=timeout, cancellation_requested=cancellation_requested)

        with read_phase("install_review") as cancelled:
            bundle = self._current_review(reviewed_bundle, cancel_check=cancelled)
        if bundle.get("execution_ready") is not True or bundle.get("blockers"):
            raise ComponentPlanRejectedError("component pack review is blocked")
        required = bundle.get("required_license_acceptances")
        if (
            not isinstance(required, dict)
            or not isinstance(accepted_license_sha256, Mapping)
            or dict(accepted_license_sha256) != required
        ):
            raise ComponentPlanRejectedError(
                "component pack license acceptance differs"
            )
        for pack in bundle.get("packs", ()):
            entry_id = pack.get("entry_id") if isinstance(pack, Mapping) else None
            if isinstance(entry_id, str) and entry_id:
                _clear_pack_stat_cache(self.install_root, entry_id)
        executor = ComponentTransactionExecutor(
            state_authority=self.state_authority,
            operation_log=self.operation_log,
            drivers=self._drivers(cancellation_requested=cancellation_requested),
        )
        result = executor.execute(bundle["component_plan"], operation_id=operation_id)
        # The journal is authoritative now. A refused/cancelled summary must
        # never relabel the committed transaction or trigger its rollback.
        from .resource_governed_execution import GlobalResourceAdmissionDenied
        from .global_resource_broker import GlobalResourceBrokerError
        try:
            # An empty no-change plan has no files to read and no new journal.
            phase = read_phase("install_storage_report") if bundle["packs"] else nullcontext(None)
            with phase as cancelled:
                storage_report = self._installed_storage_report(
                    [pack["entry_id"] for pack in bundle["packs"]], cancel_check=cancelled)
        except (ComponentDriverError, ComponentPackError, ProductArtifactError,
                GlobalResourceAdmissionDenied, GlobalResourceBrokerError, OSError) as error:
            raise ComponentDriverError(
                f"Installation {operation_id} completed; storage report is unavailable. "
                "Check installation status before retrying any install action.") from error
        self._activate_python_environment(f"Installation {operation_id} completed", cancellation_requested)
        return {
            **result,
            "review_sha256": bundle["review_sha256"],
            "license_acceptance_sha256": dict(required),
            **storage_report,
            "live_python_mutation": False,
            "gpu_execution_performed": False,
        }

    def recover(self) -> list[dict[str, Any]]:
        transactions = ComponentTransactionExecutor(
            state_authority=self.state_authority,
            operation_log=self.operation_log,
            drivers=self._drivers(),
        ).recover_incomplete()
        with component_execution_lock(self.state_authority.root):
            releases = self._recover_releases()
        return [*transactions, *releases]

    def verify(self, component_id: str, *, cancel_check=None) -> dict[str, Any]:
        component_id = _identifier(component_id, "component_id")
        lock = self.locks.get(component_id)
        if lock is None:
            raise KeyError(component_id)
        target = self.install_root / "components" / component_id
        if target.is_symlink() or not target.is_dir():
            _clear_pack_stat_cache(self.install_root, component_id)
            raise ComponentPackError("installed pack view is unavailable")
        verify_started_ns = time.time_ns()
        lock_sha256 = component_pack_lock_sha256(lock)
        use_stat_cache = _use_pack_stat_cache()
        manifest_sha256: str | None = None
        loaded_sidecar: tuple[int, dict[str, tuple[int, int, int, int]]] | None = None
        if use_stat_cache and self.artifact_store.read_only_blobs:
            manifest_path = target / "pack-manifest.json"
            if not manifest_path.is_symlink() and manifest_path.is_file():
                try:
                    manifest_bytes = read_bounded_bytes(
                        manifest_path, max_bytes=MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES
                    )
                    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
                    loaded_sidecar = _load_pack_stat_cache(
                        self.install_root,
                        component_id,
                        lock_sha256=lock_sha256,
                        manifest_sha256=manifest_sha256,
                    )
                except (OSError, TypeError, ValueError):
                    manifest_sha256 = None
                    loaded_sidecar = None
        preverified_stat_cache = (
            (loaded_sidecar[0], loaded_sidecar[1], verify_started_ns)
            if loaded_sidecar is not None
            else None
        )
        try:
            manifest = _validated_installed_pack_manifest(
                target,
                entry_id=component_id,
                artifact_store=self.artifact_store,
                legacy_artifact_store=self.legacy_artifact_store,
                expected_lock=lock,
                cancel_check=cancel_check,
                preverified_stat_cache=preverified_stat_cache,
            )
            pack_store = _pack_artifact_store(
                manifest, self.artifact_store, self.legacy_artifact_store
            )
            try:
                self._driver(component_id)._verify_projection_relationships(
                    target,
                    lock,
                    manifest,
                )
            except ComponentDriverError as exc:
                raise ComponentPackError("installed pack file is unavailable") from exc
            runtime_proof = {}
            if lock["activation"] in {"isolated_python_runtime", "native_inference_runtime"}:
                from .isolated_python_runtime import read_assembly_proof, verify_runtime
                if lock["activation"] == "native_inference_runtime":
                    from .native_inference_runtime import verify_runtime
                assembly = read_assembly_proof(self.install_root, lock)
                runtime_proof, _ = verify_runtime(
                    target,
                    lock,
                    expected_manifest_sha256=assembly["manifest_sha256"],
                    cancellation_requested=cancel_check or (lambda: False),
                )
            pending: list[tuple[Path, str, tuple[int, int, int, int, int, int], str]] = []
            checked = 0
            for file_entry in lock["files"]:
                if cancel_check is not None and cancel_check():
                    raise ComponentDriverError(
                        "component pack file read was cancelled or timed out"
                    )
                path = target.joinpath(*PurePosixPath(file_entry["relative_path"]).parts)
                if path.is_symlink() or not path.is_file():
                    raise ComponentPackError("installed pack file is unavailable")
                metadata = path.lstat()
                if metadata.st_size != file_entry["size_bytes"]:
                    raise ComponentPackError(
                        "installed pack file failed integrity verification"
                    )
                stat_key = _pack_file_stat_key(metadata)
                cache_key = str(path.resolve()) if use_stat_cache else ""
                if use_stat_cache:
                    with _VERIFIED_PACK_FILE_LOCK:
                        cached_entry = _VERIFIED_PACK_FILE_CACHE.get(cache_key)
                    if (
                        cached_entry is not None
                        and cached_entry[0] == stat_key
                        and cached_entry[1] == file_entry["sha256"]
                    ):
                        checked += 1
                        continue
                    if pack_store.read_only_blobs:
                        try:
                            shared = pack_store.verify_shared_file(
                                f"sha256:{file_entry['sha256']}",
                                path,
                                cancel_check=cancel_check,
                            )
                        except ProductArtifactCancellationError:
                            raise
                        except (ProductArtifactError, OSError, KeyError) as exc:
                            raise ComponentPackError(
                                "installed pack file failed integrity verification"
                            ) from exc
                        if (
                            shared is not None
                            and shared.sha256 == file_entry["sha256"]
                            and shared.size_bytes == file_entry["size_bytes"]
                        ):
                            with _VERIFIED_PACK_FILE_LOCK:
                                if (
                                    len(_VERIFIED_PACK_FILE_CACHE)
                                    >= _MAX_VERIFIED_PACK_FILE_CACHE_ENTRIES
                                    and cache_key not in _VERIFIED_PACK_FILE_CACHE
                                ):
                                    _VERIFIED_PACK_FILE_CACHE.pop(
                                        next(iter(_VERIFIED_PACK_FILE_CACHE))
                                    )
                                _VERIFIED_PACK_FILE_CACHE[cache_key] = (
                                    stat_key,
                                    shared.sha256,
                                )
                            checked += 1
                            continue
                pending.append((path, cache_key, stat_key, file_entry["sha256"]))

            abort = threading.Event()

            def _effective_cancel() -> bool:
                return abort.is_set() or (cancel_check is not None and bool(cancel_check()))

            def _verify_one(
                item: tuple[Path, str, tuple[int, int, int, int, int, int], str]
            ) -> tuple[str, tuple[int, int, int, int, int, int], str]:
                file_path, cache_key, stat_key, expected_sha256 = item
                try:
                    digest = SharedBlobPackInstallDriver._hash_file(
                        file_path, cancel_check=_effective_cancel
                    )
                    after = file_path.lstat()
                    if digest != expected_sha256 or _pack_file_stat_key(after) != stat_key:
                        raise ComponentPackError(
                            "installed pack file failed integrity verification"
                        )
                    return cache_key, stat_key, digest
                except BaseException:
                    abort.set()
                    raise

            if len(pending) >= 4:
                # hashlib.sha256 releases the GIL; bounded parallel reads accelerate multi-GB wheel verification.
                with ThreadPoolExecutor(
                    max_workers=_pack_verify_workers(), thread_name_prefix="ar-pack-hash"
                ) as pool:
                    futures = [
                        pool.submit(contextvars.copy_context().run, _verify_one, item)
                        for item in pending
                    ]
                    verified = [future.result() for future in futures]
            else:
                verified = [_verify_one(item) for item in pending]
            if use_stat_cache and verified:
                with _VERIFIED_PACK_FILE_LOCK:
                    for cache_key, stat_key, digest in verified:
                        if (
                            len(_VERIFIED_PACK_FILE_CACHE)
                            >= _MAX_VERIFIED_PACK_FILE_CACHE_ENTRIES
                            and cache_key not in _VERIFIED_PACK_FILE_CACHE
                        ):
                            _VERIFIED_PACK_FILE_CACHE.pop(
                                next(iter(_VERIFIED_PACK_FILE_CACHE))
                            )
                        _VERIFIED_PACK_FILE_CACHE[cache_key] = (stat_key, digest)
            checked += len(verified)
            if use_stat_cache and pack_store.read_only_blobs and manifest_sha256 is not None:
                _save_pack_stat_cache(
                    self.install_root,
                    component_id,
                    lock_sha256=lock_sha256,
                    manifest_sha256=manifest_sha256,
                    artifact_store=pack_store,
                    artifact_ids=[item["artifact_id"] for item in manifest["files"]],
                    verify_started_ns=verify_started_ns,
                    previous_blobs=None if loaded_sidecar is None else loaded_sidecar[1],
                )
        except BaseException as exc:
            is_cancelled = isinstance(exc, ProductArtifactCancellationError) or (
                cancel_check is not None and bool(cancel_check())
            )
            if not is_cancelled:
                _clear_pack_stat_cache(self.install_root, component_id)
            raise
        return {
            "component_id": component_id,
            "lock_sha256": lock_sha256,
            "verified_files": checked,
            **({"isolated_runtime": runtime_proof} if runtime_proof else {}),
            "integrity": "verified",
            "shared_blob_store": True,
            "shared_projection_store": all(
                item["projection_storage"] == "shared-hardlink"
                for item in manifest["files"]
            ),
            "projection_storage": (
                "shared-hardlink"
                if all(
                    item["projection_storage"] == "shared-hardlink"
                    for item in manifest["files"]
                )
                else "isolated-copy-or-mixed"
            ),
            "isolated_copy_bytes": sum(
                item["size_bytes"]
                for item in manifest["files"]
                if item["projection_storage"] == "isolated-copy"
            ),
        }

    def _activate_python_environment(self, completed: str, cancelled=None, *, state=None) -> None:
        activation = getattr(self, "python_environments", None)
        if activation is None:
            return
        from .python_environment import EnvironmentError_
        from .python_environment_use import EnvironmentUnavailable

        try:
            activation.run(self.state_authority.observe if state is None else state, cancelled=cancelled)
        except (EnvironmentError_, EnvironmentUnavailable) as refusal:
            raise PythonEnvironmentNotBuilt(
                f"{completed}; its Python environment was not built: {refusal}"
            ) from None

    def set_enabled(
        self,
        component_id: str,
        *,
        enabled: bool,
        operation_id: str,
        cancellation_requested=lambda: False,
    ) -> dict[str, Any]:
        component_id = _identifier(component_id, "component_id")
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be boolean")
        _text(operation_id, "operation_id", maximum=128)
        with component_execution_lock(self.state_authority.root):
            state = self.state_authority.load()
            entry = state["components"].get(component_id)
            if entry is None or entry["status"] not in {"installed", "disabled"}:
                raise ComponentPackError("component pack is not installed")
            if enabled:
                self.verify(component_id, cancel_check=cancellation_requested)
            if cancellation_requested():
                raise ComponentPackError("Component activation was cancelled before its state changed")
            target_status = "installed" if enabled else "disabled"
            groups = entry["shared_dependency_groups"]
            changed = entry["status"] != target_status
            if enabled and changed and any(group.startswith("python.") for group in groups):
                prospective = {**state, "components": {**state["components"],
                    component_id: {**entry, "status": "installed"}}}
                self._activate_python_environment(f"Component {component_id} remains disabled",
                                                  cancellation_requested, state=prospective)
            if cancellation_requested():
                raise ComponentPackError("Component activation was cancelled before its state changed")
            if changed:
                state = self.state_authority.record_component_state(
                    component_id,
                    status=target_status,
                    expected_revision=state["revision"],
                    installed_version=entry["installed_version"],
                    installed_ref=entry["installed_ref"],
                    shared_dependency_groups=groups,
                    operation_id=operation_id,
                )
        if changed:
            self.operation_log.emit(
                level="INFO",
                event_type="components.pack.enabled" if enabled else "components.pack.disabled",
                component="component-packs",
                message="Changed optional component pack activation policy.",
                correlation={"component_id": component_id, "operation_id": operation_id},
                details={"enabled": enabled, "state_revision": state["revision"]},
                outcome=target_status,
                durable=True,
            )
        return {
            "component_id": component_id,
            "status": target_status,
            "state_revision": state["revision"],
            "changed": changed,
        }

    @property
    def _release_root(self) -> Path:
        return self.install_root / ".component-releases"

    @staticmethod
    def _operation_id(value: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value or "") is None:
            raise ComponentPackError("operation_id is invalid")
        return value

    def _write_release(self, journal: Mapping[str, Any]) -> None:
        self._release_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self._release_root.is_symlink() or not self._release_root.is_dir():
            raise ComponentPackError("component release journal root is unsafe")
        operation_id = self._operation_id(str(journal["operation_id"]))
        target = self._release_root / f"{operation_id}.json"
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".component-release-", suffix=".tmp", dir=self._release_root
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(_canonical(dict(journal)))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            _fsync_directory(self._release_root)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _finish_release_cleanup(self, journal: dict[str, Any]) -> dict[str, Any]:
        component_id = _identifier(journal.get("component_id"), "component_id")
        operation_id = self._operation_id(str(journal.get("operation_id", "")))
        lock = self.locks.get(component_id)
        if lock is None:
            raise ComponentPackError("component release lock is unavailable")
        lock_sha256 = component_pack_lock_sha256(lock)
        if journal.get("lock_sha256") != lock_sha256:
            raise ComponentPackError("component release lock identity differs")
        expected_target = (self.install_root / "components" / component_id).resolve(
            strict=False
        )
        expected_quarantine = (
            self._release_root / f"{operation_id}.quarantine"
        ).resolve(strict=False)
        target = _inside(
            Path(str(journal.get("target_path", ""))),
            self.install_root,
            "release target",
        )
        quarantine = _inside(
            Path(str(journal.get("quarantine_path", ""))),
            self.install_root,
            "release quarantine",
        )
        if target != expected_target or quarantine != expected_quarantine:
            raise ComponentPackError("component release paths are not canonical")
        manifest = _validated_installed_pack_manifest(
            quarantine,
            entry_id=component_id,
            artifact_store=self.artifact_store,
            legacy_artifact_store=self.legacy_artifact_store,
            expected_lock=lock,
            # The state-committed journal pins the complete manifest hash.
            # An interrupted cleanup may already have dropped some references
            # or blobs, so replay must not require them to still exist.
            validate_live_artifacts=False,
        )
        if (
            journal.get("installed_manifest_sha256")
            != hashlib.sha256(_installed_manifest_bytes(manifest)).hexdigest()
        ):
            raise ComponentPackError("component release manifest identity differs")
        store = _pack_artifact_store(manifest, self.artifact_store, self.legacy_artifact_store)
        artifact_ids: set[str] = set()
        for item in manifest["files"]:
            reference_id = _text(item["permanent_reference_id"], "reference_id")
            artifact_id = _text(item["artifact_id"], "artifact_id")
            artifact_ids.add(artifact_id)
            try:
                store.remove_reference(
                    reference_id,
                    expected_artifact_id=artifact_id,
                )
            except KeyError:
                pass
        retained = []
        for artifact_id in sorted(artifact_ids):
            try:
                store.delete(
                    artifact_id,
                    confirmation=f"delete:{artifact_id}",
                )
            except (KeyError, ProductArtifactConflict):
                retained.append(artifact_id)
        if quarantine.exists() or quarantine.is_symlink():
            remove_managed_directory(quarantine, self.install_root)
        driver = self._driver(component_id)
        retained_projections = driver._cleanup_unused_projections(
            manifest["files"], strict=False
        )
        _clear_pack_stat_cache(self.install_root, component_id)
        from .isolated_python_runtime import delete_runtime_stat_cache
        delete_runtime_stat_cache(self.install_root, component_id)
        journal["phase"] = "completed"
        journal["retained_shared_artifact_ids"] = sorted(set(retained))
        journal["retained_projection_count"] = len(retained_projections)
        journal["completed_at_ns"] = max(time.time_ns(), journal["started_at_ns"] + 1)
        self._write_release(journal)
        return journal

    def _recover_releases(self) -> list[dict[str, Any]]:
        if not self._release_root.exists():
            return []
        if self._release_root.is_symlink() or not self._release_root.is_dir():
            raise ComponentPackError("component release journal root is unsafe")
        outcomes = []
        for path in sorted(self._release_root.glob("*.json")):
            journal = read_bounded_json(path, max_bytes=MAX_COMPONENT_PACK_LOCK_BYTES)
            if not isinstance(journal, dict) or journal.get("phase") in {
                "completed",
                "rolled_back",
            }:
                continue
            component_id = _identifier(journal.get("component_id"), "component_id")
            with self._runtime_mutation_guard(component_id):
                state = self.state_authority.load()
                entry = state["components"].get(component_id)
                target = _inside(
                    Path(journal["target_path"]), self.install_root, "release target"
                )
                quarantine = _inside(
                    Path(journal["quarantine_path"]),
                    self.install_root,
                    "release quarantine",
                )
                if entry is not None and entry["status"] != "absent":
                    if quarantine.exists() and not target.exists():
                        os.replace(quarantine, target)
                        _fsync_directory(target.parent)
                    journal["phase"] = "rolled_back"
                    journal["completed_at_ns"] = max(time.time_ns(), 1)
                    self._write_release(journal)
                    outcome = "rolled_back_after_restart"
                else:
                    self._finish_release_cleanup(journal)
                    outcome = "completed_after_restart"
            outcomes.append(
                {"operation_id": journal["operation_id"], "outcome": outcome}
            )
        return outcomes

    def _runtime_mutation_guard(self, component_id):
        lock = self.locks.get(component_id)
        if lock is None or lock["activation"] not in {"isolated_python_runtime", "native_inference_runtime"}:
            return nullcontext()
        from .native_component_usage import native_component_mutation_guard
        return native_component_mutation_guard(self.install_root, component_id, allow_releases=True)

    def release(
        self,
        component_id: str,
        *,
        confirmation: str,
        operation_id: str,
    ) -> dict[str, Any]:
        component_id = _identifier(component_id, "component_id")
        operation_id = self._operation_id(operation_id)
        lock = self.locks.get(component_id)
        if lock is None:
            raise KeyError(component_id)
        lock_sha256 = component_pack_lock_sha256(lock)
        if confirmation != f"remove:{component_id}:{lock_sha256}":
            raise ComponentPackError("component removal requires exact confirmation")
        with component_execution_lock(self.state_authority.root):
            self._recover_releases()
            with self._runtime_mutation_guard(component_id):
                state = self.state_authority.load()
                entry = state["components"].get(component_id)
                if entry is None or entry["status"] not in {"installed", "disabled"}:
                    if entry is None or entry["status"] == "absent":
                        journal_path = self._release_root / f"{operation_id}.json"
                        if journal_path.is_file() and not journal_path.is_symlink():
                            journal = read_bounded_json(
                                journal_path, max_bytes=MAX_COMPONENT_PACK_LOCK_BYTES
                            )
                            if (
                                isinstance(journal, dict)
                                and journal.get("phase") == "completed"
                                and journal.get("component_id") == component_id
                                and journal.get("operation_id") == operation_id
                                and journal.get("lock_sha256") == lock_sha256
                                and isinstance(journal.get("state_revision"), int)
                                and not isinstance(journal.get("state_revision"), bool)
                                and isinstance(journal.get("retained_shared_artifact_ids"), list)
                                and isinstance(journal.get("retained_projection_count"), int)
                                and not isinstance(journal.get("retained_projection_count"), bool)
                            ):
                                return {
                                    "component_id": component_id,
                                    "status": "absent",
                                    "operation_id": operation_id,
                                    "state_revision": journal["state_revision"],
                                    "retained_shared_artifact_ids": journal[
                                        "retained_shared_artifact_ids"
                                    ],
                                    "retained_projection_count": journal[
                                        "retained_projection_count"
                                    ],
                                    "shared_blob_removal": True,
                                }
                    raise ComponentPackError("component pack is not installed")
                dependents = []
                for catalog_entry in self.state_authority.catalog["components"]:
                    dependent_state = state["components"].get(catalog_entry["id"])
                    if (
                        component_id in catalog_entry["depends_on"]
                        and dependent_state is not None
                        and dependent_state["status"] in {"installed", "disabled"}
                    ):
                        dependents.append(catalog_entry["id"])
                if dependents:
                    raise ComponentPackError(
                        "component pack is required by installed dependents: "
                        + ", ".join(sorted(dependents))
                    )
                target_candidate = self.install_root / "components" / component_id
                _inside(target_candidate, self.install_root, "release target")
                if target_candidate.is_symlink() or not target_candidate.is_dir():
                    raise ComponentPackError("installed pack view is unavailable")
                target = target_candidate.resolve(strict=True)
                manifest = _validated_installed_pack_manifest(
                    target,
                    entry_id=component_id,
                    artifact_store=self.artifact_store,
                    legacy_artifact_store=self.legacy_artifact_store,
                    expected_lock=lock,
                )
                quarantine = (self._release_root / f"{operation_id}.quarantine").resolve(
                    strict=False
                )
                _inside(quarantine, self.install_root, "release quarantine")
                if quarantine.exists() or quarantine.is_symlink():
                    raise ComponentPackError("component release quarantine already exists")
                started = max(time.time_ns(), 1)
                journal = {
                    "schema_version": 1,
                    "operation_id": operation_id,
                    "component_id": component_id,
                    "lock_sha256": lock_sha256,
                    "target_path": str(target),
                    "quarantine_path": str(quarantine),
                    "installed_manifest_sha256": hashlib.sha256(
                        _installed_manifest_bytes(manifest)
                    ).hexdigest(),
                    "state_revision": state["revision"],
                    "phase": "prepared",
                    "started_at_ns": started,
                    "completed_at_ns": None,
                    "retained_shared_artifact_ids": [],
                    "retained_projection_count": 0,
                }
                self._write_release(journal)
                _clear_pack_stat_cache(self.install_root, component_id)
                from .isolated_python_runtime import delete_runtime_stat_cache
                delete_runtime_stat_cache(self.install_root, component_id)
                os.replace(target, quarantine)
                _fsync_directory(target.parent)
                journal["phase"] = "view_removed"
                self._write_release(journal)
                try:
                    updated = self.state_authority.record_component_state(
                        component_id,
                        status="absent",
                        expected_revision=state["revision"],
                        operation_id=operation_id,
                    )
                except BaseException:
                    if quarantine.exists() and not target.exists():
                        os.replace(quarantine, target)
                        _fsync_directory(target.parent)
                    journal["phase"] = "rolled_back"
                    journal["completed_at_ns"] = max(time.time_ns(), started + 1)
                    self._write_release(journal)
                    raise
                journal["phase"] = "state_committed"
                journal["state_revision"] = updated["revision"]
                self._write_release(journal)
                completed = self._finish_release_cleanup(journal)
        return {
            "component_id": component_id,
            "status": "absent",
            "operation_id": operation_id,
            "state_revision": completed["state_revision"],
            "retained_shared_artifact_ids": completed["retained_shared_artifact_ids"],
            "retained_projection_count": completed["retained_projection_count"],
            "shared_blob_removal": True,
        }


__all__ = [
    "COMPONENT_PACK_LOCK_SCHEMA_VERSION",
    "MAX_COMPONENT_PACK_FILE_BYTES",
    "MAX_COMPONENT_PACK_FILES",
    "MAX_COMPONENT_PACK_LOCK_BYTES",
    "MAX_INSTALLED_COMPONENT_PACK_MANIFEST_BYTES",
    "ComponentPackAcquisitionRequestFactory",
    "ComponentPackArtifactProvider",
    "ComponentPackError",
    "MappingPackArtifactProvider",
    "QualifiedComponentPackManager",
    "QualifiedPackCacheProvider",
    "SharedBlobPackInstallDriver",
    "component_pack_lock_sha256",
    "load_component_pack_lock",
    "load_component_pack_locks",
    "validate_component_pack_lock",
]
