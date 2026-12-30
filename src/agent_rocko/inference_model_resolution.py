"""Fail-closed resolution of qualified inference runtimes and local models."""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import platform
import re
import stat
import struct
import sys
import sysconfig
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import replace
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .inference_model_contracts import (
    HuggingFaceFileBinding,
    HuggingFaceSnapshotBinding,
    InferenceModelLaunchConfiguration,
    InferenceResolvedModel,
    InferenceResolvedRuntime,
    LlamaCppEngineOptions,
    ProductArtifactBinding,
    VllmEngineOptions,
    VLLM_TURBOQUANT_KV_DTYPES,
    validate_inference_memory_request,
)
from .optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    optional_component_catalog_fingerprint,
    validate_optional_component_catalog,
)
from .product_artifacts import ProductArtifactStore
from .qualified_native_component import (
    resolve_qualified_native_component_lock,
    validate_qualified_native_component_lock,
    verify_qualified_native_component_tree,
)
from .shared_dependency_graph import SharedPythonGraph


INFERENCE_TRUST_REVIEW_SCHEMA_VERSION = 1
MAX_HUGGINGFACE_SNAPSHOT_FILES = 250_000
MAX_HUGGINGFACE_SNAPSHOT_BYTES = 16 * 1024**4
MAX_HUGGINGFACE_FILE_RECEIPT_BYTES = 64 * 1024
MAX_RUNTIME_EXECUTABLE_BYTES = 512 * 1024 * 1024
HUGGINGFACE_FILE_PROOF_TTL_SECONDS = 300
HUGGINGFACE_FILE_METADATA_MARGIN_NS = 2_000_000_000
_HASH_CHUNK_BYTES = 1024 * 1024
_IN_PROCESS_RUNTIME_CACHE_LIMIT = 8
_IN_PROCESS_SNAPSHOT_CACHE_LIMIT = 8
_VERIFICATION_CONCURRENCY = threading.BoundedSemaphore(2)
_GGUF_COMPAT_MAX_HEADER = 128 * 1024 * 1024
_GGUF_COMPAT_MAX_STRING = 1024 * 1024
_GGUF_COMPAT_MAX_KV = 8192
_GGUF_COMPAT_MAX_ARRAY_ITEMS = 2_000_000
_GGUF_COMPAT_MAX_ARRAY_DEPTH = 8
_GGUF_SCALAR_BYTES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_GGUF_INT_FORMATS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 10: "Q", 11: "q"}
_TQLLM_ARCHITECTURES = frozenset({"qwen35", "qwen35moe"})

# Full immutable lock, including payloads and build identity. A newer offer or
# merely matching version does not qualify a retained/older installed runtime.
# Evidence: local-runtime-options-20261010 fixed-turbo4-layer-4x32k-deep-trace.
BUUN_TWO_GPU_TURBO4_LOCKS = frozenset({
    "493b692da6c8043cfbcd1a3b451bd6a382146bf05866437f80ce90b09aa44c1d",
})

_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_SHA1 = re.compile(r"\A[0-9a-f]{40}\Z")
_TRUST_REVIEW_FIELDS = frozenset(
    {
        "schema_version",
        "review_scope",
        "decision",
        "repository_id",
        "revision",
        "model_content_identity_sha256",
        "reviewer_id",
        "approved_at_ns",
    }
)
_MODEL_HUB_FILE_RECEIPT_FIELDS = frozenset(
    {
        "schema_version",
        "repository_id",
        "revision",
        "filename",
        "size_bytes",
        "sha256",
        "binding",
        "completed_at_ns",
        "single_copy_shared_cache",
    }
)


class InferenceModelResolutionError(RuntimeError):
    """A requested runtime or model lacks exact qualified evidence."""


class InferenceRuntimeUnavailable(InferenceModelResolutionError):
    """The selected engine runtime is not exactly qualified and installed."""


class InferenceModelUnavailable(InferenceModelResolutionError):
    """The selected model binding is not present with required integrity."""


class _VerificationCancelled(InferenceModelResolutionError):
    """Cooperative cancellation stopped an in-flight integrity check."""


class _InFlight:
    __slots__ = ("event", "result", "error", "cancelled")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None
        self.cancelled: bool = False


def _check_cancel(
    cancel_check: Callable[[], bool] | None,
    message: str = "model verification was cancelled",
) -> None:
    if cancel_check is not None and cancel_check():
        raise _VerificationCancelled(message)


@contextmanager
def _acquire_verification_slot(
    cancel_check: Callable[[], bool] | None = None,
    *,
    message: str = "model verification was cancelled",
):
    while True:
        _check_cancel(cancel_check, message)
        if _VERIFICATION_CONCURRENCY.acquire(timeout=0.05):
            break
    try:
        yield
    finally:
        _VERIFICATION_CONCURRENCY.release()


def _flight_table(owner: Any, attr: str) -> dict[Any, _InFlight]:
    table = getattr(owner, attr, None)
    if table is None:
        table = {}
        setattr(owner, attr, table)
    return table


def _single_flight_run(
    lock: threading.Lock,
    in_flight: dict[Any, _InFlight],
    key: Any,
    work: Callable[[], Any],
    *,
    cancel_check: Callable[[], bool] | None = None,
    cancel_message: str = "model verification was cancelled",
    check_cache: Callable[[], tuple[bool, Any]] | None = None,
) -> Any:
    while True:
        _check_cancel(cancel_check, cancel_message)
        with lock:
            if check_cache is not None:
                hit, value = check_cache()
                if hit:
                    return value
            existing = in_flight.get(key)
            if existing is None:
                flight = _InFlight()
                in_flight[key] = flight
                leader = True
            else:
                flight = existing
                leader = False
        if not leader:
            while not flight.event.wait(timeout=0.05):
                _check_cancel(cancel_check, cancel_message)
            if flight.cancelled:
                continue
            if flight.error is not None:
                raise flight.error
            return flight.result
        try:
            with _acquire_verification_slot(cancel_check, message=cancel_message):
                result = work()
            flight.result = result
            return result
        except _VerificationCancelled:
            flight.cancelled = True
            raise
        except BaseException as error:
            if cancel_check is not None and cancel_check():
                flight.cancelled = True
            else:
                flight.error = error
            raise
        finally:
            with lock:
                if in_flight.get(key) is flight:
                    del in_flight[key]
            flight.event.set()


class SharedPythonObserver(Protocol):
    def observe(self, group_ids: tuple[str, ...]) -> Mapping[str, Any]: ...


class ComponentStateObserver(Protocol):
    catalog: Mapping[str, Any]

    def observe(self) -> Mapping[str, Any]: ...


PythonDistributionProvider = Callable[[str, str], tuple[str, Path]]
TrustReviewProvider = Callable[[str], Mapping[str, Any] | None]


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
    # Windows path stat and fstat disagree on deprecated ctime in Python
    # 3.13. Use explicit birth time when available, legacy creation ctime
    # on Python 3.11. Windows always hashes and never caches a proof.
    stamp = (
        getattr(info, "st_birthtime_ns", info.st_ctime_ns)
        if os.name == "nt"
        else info.st_ctime_ns
    )
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        stamp,
    )


def _hash_file(
    path: Path,
    *,
    maximum: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[int, str]:
    from .verification_read_cache import READ_CACHE_CHUNK_BYTES, release_consumed_read_cache, retire_verified_file_cache, expire_retained_file_cache

    _check_cancel(cancel_check, "qualified file verification was cancelled")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise InferenceModelResolutionError("qualified file must be regular")
    size = before.st_size
    if size < 1 or (maximum is not None and size > maximum):
        raise InferenceModelResolutionError("qualified file size is invalid")
    retire_cache = retire_verified_file_cache(size)
    digest = hashlib.sha256()
    read_size = 0
    retired = 0
    with path.open("rb") as stream:
        if _file_identity(os.fstat(stream.fileno())) != _file_identity(before):
            raise InferenceModelResolutionError("qualified file changed before verification")
        while True:
            _check_cancel(cancel_check, "qualified file verification was cancelled")
            chunk = stream.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            read_size += len(chunk)
            if not retire_cache:
                retire_cache = expire_retained_file_cache(size)
            if retire_cache and read_size - retired >= READ_CACHE_CHUNK_BYTES:
                release_consumed_read_cache(stream.fileno(), retired, read_size - retired)
                retired = read_size
        if retire_cache and read_size > retired:
            release_consumed_read_cache(stream.fileno(), retired, read_size - retired)
        if (read_size != size or _file_identity(os.fstat(stream.fileno())) != _file_identity(before)
                or _file_identity(path.lstat()) != _file_identity(before)):
            raise InferenceModelResolutionError("qualified file changed during verification")
    return size, digest.hexdigest()


def _call_hash_file(
    path: Path,
    *,
    maximum: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[int, str]:
    kwargs: dict[str, Any] = {}
    if maximum is not None:
        kwargs["maximum"] = maximum
    if cancel_check is not None:
        kwargs["cancel_check"] = cancel_check
    return _hash_file(path, **kwargs)


def _hash_git_sha1_file(
    path: Path,
    *,
    with_sha256: bool = False,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[int, str, str | None]:
    from .verification_read_cache import (
        READ_CACHE_CHUNK_BYTES,
        expire_retained_file_cache,
        release_consumed_read_cache,
        retire_verified_file_cache,
    )

    _check_cancel(cancel_check, "qualified file verification was cancelled")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise InferenceModelResolutionError("qualified file must be regular")
    size = before.st_size
    if size < 1:
        raise InferenceModelResolutionError("qualified file size is invalid")
    retire_cache = retire_verified_file_cache(size)
    sha1_digest = hashlib.sha1(usedforsecurity=False)
    sha1_digest.update(f"blob {size}\0".encode("ascii"))
    sha256_digest = hashlib.sha256() if with_sha256 else None
    read_size = 0
    retired = 0
    with path.open("rb") as stream:
        if _file_identity(os.fstat(stream.fileno())) != _file_identity(before):
            raise InferenceModelResolutionError("qualified file changed before verification")
        while True:
            _check_cancel(cancel_check, "qualified file verification was cancelled")
            chunk = stream.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            sha1_digest.update(chunk)
            if sha256_digest is not None:
                sha256_digest.update(chunk)
            read_size += len(chunk)
            if not retire_cache:
                retire_cache = expire_retained_file_cache(size)
            if retire_cache and read_size - retired >= READ_CACHE_CHUNK_BYTES:
                release_consumed_read_cache(stream.fileno(), retired, read_size - retired)
                retired = read_size
        if retire_cache and read_size > retired:
            release_consumed_read_cache(stream.fileno(), retired, read_size - retired)
        if (
            read_size != size
            or _file_identity(os.fstat(stream.fileno())) != _file_identity(before)
            or _file_identity(path.lstat()) != _file_identity(before)
        ):
            raise InferenceModelResolutionError("qualified file changed during verification")
    return (
        size,
        sha1_digest.hexdigest(),
        sha256_digest.hexdigest() if sha256_digest is not None else None,
    )


def _read_gguf_compatibility_metadata(path: Path) -> dict[str, Any]:
    """Read bounded GGUF architecture and attention head dimensions via fast seeking."""
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        header_limit = min(size, _GGUF_COMPAT_MAX_HEADER)
        offset = 0
        endian = "<"

        def read_exact(count: int) -> bytes:
            nonlocal offset
            end = offset + count
            if count < 0 or end > header_limit:
                raise ValueError("GGUF header exceeds its bound or is truncated")
            data = stream.read(count)
            if len(data) != count:
                raise ValueError("GGUF header is truncated")
            offset = end
            return data

        def skip_exact(count: int) -> None:
            nonlocal offset
            end = offset + count
            if count < 0 or end > header_limit:
                raise ValueError("GGUF header exceeds its bound or is truncated")
            if count <= 4096:
                data = stream.read(count)
                if len(data) != count:
                    raise ValueError("GGUF header is truncated")
            else:
                stream.seek(end)
            offset = end

        def read_number(fmt: str) -> int:
            return struct.unpack(endian + fmt, read_exact(struct.calcsize(fmt)))[0]

        def read_string(maximum: int = _GGUF_COMPAT_MAX_STRING) -> str:
            length = read_number("Q")
            if length > maximum:
                raise ValueError("GGUF string exceeds its bound")
            return read_exact(length).decode("utf-8")

        def skip_string(maximum: int = _GGUF_COMPAT_MAX_STRING) -> None:
            length = read_number("Q")
            if length > maximum:
                raise ValueError("GGUF string exceeds its bound")
            skip_exact(length)

        def skip_value(kind: int, depth: int = 0) -> None:
            width = _GGUF_SCALAR_BYTES.get(kind)
            if width is not None:
                skip_exact(width)
                return
            if kind == 8:
                skip_string()
                return
            if kind == 9:
                if depth + 1 > _GGUF_COMPAT_MAX_ARRAY_DEPTH:
                    raise ValueError("GGUF array depth exceeds its bound")
                elem_kind = read_number("I")
                count = read_number("Q")
                if count > _GGUF_COMPAT_MAX_ARRAY_ITEMS:
                    raise ValueError("GGUF array length exceeds its bound")
                elem_width = _GGUF_SCALAR_BYTES.get(elem_kind)
                if elem_width is not None:
                    skip_exact(count * elem_width)
                    return
                if elem_kind == 8:
                    for _ in range(count):
                        skip_string()
                    return
                if elem_kind == 9:
                    for _ in range(count):
                        skip_value(9, depth + 1)
                    return
                raise ValueError("GGUF array element type is unsupported")
            raise ValueError("GGUF metadata value type is unsupported")

        if read_exact(4) != b"GGUF":
            raise ValueError("file does not have GGUF magic")
        version_raw = read_exact(4)
        if version_raw == b"\x00\x00\x00\x03":
            endian, version = ">", 3
        else:
            version = int.from_bytes(version_raw, "little")
        if version not in {2, 3}:
            raise ValueError("unsupported GGUF version")
        _tensor_count = read_number("Q")
        kv_count = read_number("Q")
        if kv_count > _GGUF_COMPAT_MAX_KV:
            raise ValueError("GGUF metadata key count exceeds its bound")

        values: dict[str, Any] = {}
        for _ in range(kv_count):
            key = read_string(65535)
            kind = read_number("I")
            if key == "general.architecture" and kind == 8:
                values[key] = read_string()
            elif key.endswith((".attention.key_length", ".attention.value_length")):
                if kind in _GGUF_INT_FORMATS:
                    values[key] = read_number(_GGUF_INT_FORMATS[kind])
                elif kind == 9:
                    elem_kind = read_number("I")
                    count = read_number("Q")
                    if count > _GGUF_COMPAT_MAX_ARRAY_ITEMS:
                        raise ValueError("GGUF array length exceeds its bound")
                    if elem_kind in _GGUF_INT_FORMATS and count <= 4096:
                        fmt = _GGUF_INT_FORMATS[elem_kind]
                        raw = read_exact(count * _GGUF_SCALAR_BYTES[elem_kind])
                        values[key] = list(struct.unpack(f"{endian}{count}{fmt}", raw))
                    else:
                        elem_width = _GGUF_SCALAR_BYTES.get(elem_kind)
                        if elem_width is not None:
                            skip_exact(count * elem_width)
                        elif elem_kind == 8:
                            for _ in range(count):
                                skip_string()
                        elif elem_kind == 9:
                            for _ in range(count):
                                skip_value(9, 1)
                        else:
                            raise ValueError("GGUF array element type is unsupported")
                else:
                    skip_value(kind)
            elif key.endswith((".embedding_length", ".attention.head_count")) and kind in _GGUF_INT_FORMATS:
                values[key] = read_number(_GGUF_INT_FORMATS[kind])
            else:
                skip_value(kind)
            arch_now = values.get("general.architecture")
            if (
                isinstance(arch_now, str)
                and arch_now
                and f"{arch_now}.attention.key_length" in values
                and f"{arch_now}.attention.value_length" in values
            ):
                break

    arch = values.get("general.architecture")
    if not isinstance(arch, str) or not arch:
        return {"architecture": None, "key_length": None, "value_length": None}
    key_length = values.get(f"{arch}.attention.key_length")
    value_length = values.get(f"{arch}.attention.value_length")
    embedding_length = values.get(f"{arch}.embedding_length")
    head_count = values.get(f"{arch}.attention.head_count")
    if (
        (key_length is None or value_length is None)
        and type(embedding_length) is int
        and type(head_count) is int
        and embedding_length > 0
        and head_count > 0
    ):
        fallback = embedding_length // head_count
        if key_length is None:
            key_length = fallback
        if value_length is None:
            value_length = fallback
    return {
        "architecture": arch,
        "key_length": key_length,
        "value_length": value_length,
    }


def _is_head_dim_256(value: Any) -> bool:
    if type(value) is int:
        return value == 256
    if isinstance(value, (list, tuple)):
        if not value or any(type(item) is not int or item < 0 for item in value):
            return False
        non_zero = [item for item in value if item != 0]
        return bool(non_zero) and all(item == 256 for item in non_zero)
    return False


def _validate_gguf_engine_compatibility(
    configuration: InferenceModelLaunchConfiguration,
    source: Path,
) -> None:
    options = configuration.engine_options
    check_tqllm = configuration.engine == "tqllm"
    check_llamampere_sjkvarn4 = (
        configuration.runtime_build == "llamampere"
        and isinstance(options, LlamaCppEngineOptions)
        and "sjkvarn4" in {options.kv_cache_dtype, options.kv_cache_dtype_v}
    )
    if not check_tqllm and not check_llamampere_sjkvarn4:
        return
    try:
        meta = _read_gguf_compatibility_metadata(source)
    except (OSError, ValueError, UnicodeError, struct.error) as error:
        raise InferenceModelUnavailable(
            "GGUF metadata could not be verified for engine compatibility"
        ) from error
    if check_tqllm:
        arch = meta.get("architecture")
        if arch not in _TQLLM_ARCHITECTURES:
            raise InferenceModelUnavailable(
                f"tqLLM requires GGUF architecture qwen35 or qwen35moe (observed {arch!r})"
            )
    if check_llamampere_sjkvarn4:
        key_length = meta.get("key_length")
        value_length = meta.get("value_length")
        if not (_is_head_dim_256(key_length) and _is_head_dim_256(value_length)):
            raise InferenceModelUnavailable(
                "llamampere sjkvarn4 KV quantization requires attention key_length=256 and value_length=256 "
                f"(observed key_length={key_length!r}, value_length={value_length!r})"
            )


def _default_distribution_provider(
    distribution_name: str, script_name: str
) -> tuple[str, Path]:
    try:
        version = metadata.version(distribution_name)
    except metadata.PackageNotFoundError as error:
        raise InferenceRuntimeUnavailable(
            f"Python distribution {distribution_name!r} is not installed"
        ) from error
    scripts = Path(sysconfig.get_path("scripts")).resolve(strict=True)
    names = (script_name, f"{script_name}.exe") if os.name == "nt" else (script_name,)
    matches = [scripts / name for name in names if (scripts / name).is_file()]
    if len(matches) != 1 or matches[0].is_symlink():
        raise InferenceRuntimeUnavailable(
            f"Python distribution {distribution_name!r} has no exact console entrypoint"
        )
    return version, matches[0].resolve(strict=True)


class InferenceRuntimeResolver:
    """Resolve only exact optional-component and dependency-graph runtimes."""

    def __init__(
        self,
        state_authority: OptionalComponentStateAuthority | ComponentStateObserver,
        *,
        shared_python_graph: SharedPythonGraph | SharedPythonObserver,
        component_root: str | Path,
        catalog: Mapping[str, Any] | None = None,
        distribution_provider: PythonDistributionProvider | None = None,
        python_pack_manager=None,
        optional_releases=None,
        native_lock_resolver=None,
    ) -> None:
        if not callable(getattr(state_authority, "observe", None)):
            raise TypeError("state_authority must expose observe")
        if not callable(getattr(shared_python_graph, "observe", None)):
            raise TypeError("shared_python_graph must expose observe")
        self.state_authority = state_authority
        self.shared_python_graph = shared_python_graph
        self.component_root = Path(component_root).resolve(strict=False)
        self.python_pack_manager = python_pack_manager
        self.optional_releases = optional_releases
        self.native_lock_resolver = native_lock_resolver or resolve_qualified_native_component_lock
        self._python_runtime_cache = {}
        self._python_runtime_lock = threading.Lock()
        self._python_runtime_in_flight: dict[Any, _InFlight] = {}
        source_catalog = (
            catalog
            if catalog is not None
            else getattr(state_authority, "catalog", None)
            or load_optional_component_catalog()
        )
        self.catalog = validate_optional_component_catalog(source_catalog)
        self.catalog_fingerprint = optional_component_catalog_fingerprint(self.catalog)
        self.components = {item["id"]: item for item in self.catalog["components"]}
        self.groups = {
            item["id"]: item for item in self.catalog["shared_dependency_groups"]
        }
        self.distribution_provider = (
            distribution_provider or _default_distribution_provider
        )

    def _installed_context(
        self, component_id: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        component = self.components.get(component_id)
        if component is None:
            raise InferenceRuntimeUnavailable("engine component is absent from catalog")
        state = self.state_authority.observe()
        if not isinstance(state, Mapping):
            raise InferenceRuntimeUnavailable("component state observation is invalid")
        # The global catalog includes unrelated creative libraries and CLIs.
        # Admission follows this component's exact target/dependency closure;
        # resolve() additionally verifies the current native lock/tree or Python
        # graph. A catalog-wide change alone does not invalidate those proofs.
        entry = (state.get("components") or {}).get(component_id)
        if not isinstance(entry, Mapping) or entry.get("status") != "installed":
            raise InferenceRuntimeUnavailable("engine component is not installed")
        if "installed_native_authority_sha256" in entry:
            try:
                from .native_installed_authority import NativeInstalledAuthorityStore
                _authority, component, _lock = NativeInstalledAuthorityStore(self.component_root).selected(component_id, entry)
            except Exception as error:
                raise InferenceRuntimeUnavailable("installed native authority requires verification or recovery") from error
        target = component["target"]
        if target["qualification_status"] != "qualified":
            raise InferenceRuntimeUnavailable(f"engine component is {target['qualification_status']}")
        if (
            target["version"] is not None
            and entry.get("installed_version") != target["version"]
        ) or (
            target["ref"] is not None and entry.get("installed_ref") != target["ref"]
        ):
            raise InferenceRuntimeUnavailable(
                "installed engine target differs from the catalog"
            )
        required_groups = tuple(component["shared_dependency_groups"])
        if set(entry.get("shared_dependency_groups") or ()) != set(required_groups):
            raise InferenceRuntimeUnavailable(
                "installed engine dependency groups differ from the catalog"
            )
        state_groups = state.get("shared_dependency_groups") or {}
        for group_id in required_groups:
            group = self.groups[group_id]
            group_target = group["target"]
            if group_target["qualification_status"] != "qualified":
                raise InferenceRuntimeUnavailable(
                    f"dependency group {group_id!r} is not qualified"
                )
            group_entry = state_groups.get(group_id)
            if (
                not isinstance(group_entry, Mapping)
                or group_entry.get("status") != "installed"
            ):
                raise InferenceRuntimeUnavailable(
                    f"dependency group {group_id!r} is not installed"
                )
            if (
                group_target["version"] is not None
                and group_entry.get("installed_version") != group_target["version"]
            ) or (
                group_target["ref"] is not None
                and group_entry.get("installed_ref") != group_target["ref"]
            ):
                raise InferenceRuntimeUnavailable(
                    f"dependency group {group_id!r} differs from its target"
                )
        return component, state

    def resolve(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedRuntime:
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise TypeError("configuration must be InferenceModelLaunchConfiguration")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        try:
            _check_cancel(cancel_check, "runtime verification was cancelled")
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        if self.optional_releases is not None:
            selected = self.optional_releases.selected(configuration.required_component_id)
            if selected is not None:
                body, directory = self.optional_releases.read(selected["scope_id"])
                component = body["catalog"]["components"][0]
                if (component["install_method"] == "isolated_python"
                        or (component["install_method"] == "managed_content"
                            and configuration.engine in {"tqllm", "magnitude"})):
                    resolver = InferenceRuntimeResolver(self.optional_releases.authority(selected["scope_id"]),
                        shared_python_graph=self.shared_python_graph, component_root=directory / "runtime",
                        catalog=body["catalog"], distribution_provider=self.distribution_provider,
                        python_pack_manager=self.optional_releases.pack_manager(selected["scope_id"]))
                    resolver._python_runtime_cache = self._python_runtime_cache
                    resolver._python_runtime_lock = self._python_runtime_lock
                    resolver._python_runtime_in_flight = _flight_table(self, "_python_runtime_in_flight")
                    if cancel_check is None:
                        return resolver.resolve(configuration)
                    return resolver.resolve(configuration, cancel_check=cancel_check)
                if component["install_method"] != "native_archive":
                    raise InferenceRuntimeUnavailable("Selected optional runtime has no supported resolver")
                source = component["target"]["source"]
                def selected_lock(requested_source):
                    if requested_source != source:
                        raise InferenceRuntimeUnavailable("Selected optional runtime lock source differs")
                    current, _ = self.optional_releases.read(selected["scope_id"])
                    return directory / "prepared.json", validate_qualified_native_component_lock(current["lock"])
                resolver = InferenceRuntimeResolver(self.optional_releases.authority(selected["scope_id"]),
                    shared_python_graph=self.shared_python_graph, component_root=directory / "runtime",
                    catalog=body["catalog"], distribution_provider=self.distribution_provider,
                    native_lock_resolver=selected_lock)
                if cancel_check is None:
                    return resolver.resolve(configuration)
                return resolver.resolve(configuration, cancel_check=cancel_check)
        component, state = self._installed_context(configuration.required_component_id)
        if component["install_method"] == "managed_content" and configuration.engine in {"tqllm", "magnitude"}:
            if cancel_check is None:
                return self._resolve_native_pack(configuration, component)
            return self._resolve_native_pack(configuration, component, cancel_check=cancel_check)
        if component["install_method"] == "isolated_python":
            if cancel_check is None:
                return self._resolve_isolated_python(configuration, component)
            return self._resolve_isolated_python(configuration, component, cancel_check=cancel_check)
        if configuration.engine == "vllm":
            if cancel_check is None:
                return self._resolve_vllm(configuration, component, state)
            return self._resolve_vllm(configuration, component, state, cancel_check=cancel_check)
        if configuration.engine == "sglang":
            raise InferenceRuntimeUnavailable("SGLang requires its managed isolated runtime installation")
        if cancel_check is None:
            return self._resolve_llama(configuration, component, state)
        return self._resolve_llama(configuration, component, state, cancel_check=cancel_check)

    def _resolve_native_pack(
        self,
        configuration,
        component,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ):
        from .native_inference_runtime import read_assembly_proof, verify_runtime
        from .native_component_usage import assert_no_pending_native_maintenance
        manager = self.python_pack_manager
        if manager is None:
            raise InferenceRuntimeUnavailable("native inference pack service is unavailable")
        try:
            _check_cancel(cancel_check, "runtime verification was cancelled")
            lock = manager.locks[component["id"]]
            if (lock["activation"] != "native_inference_runtime"
                    or lock["version"] != component["target"]["version"]
                    or lock["ref"] != component["target"]["ref"]
                    or lock["isolated_runtime"]["engine"] != configuration.engine):
                raise ValueError("native inference pack identity differs")
            root = manager.install_root
            assert_no_pending_native_maintenance(root, component["id"])
            target = root / "components" / component["id"]
            proof = read_assembly_proof(root, lock)
            key = (str(target), proof["lock_sha256"], proof["manifest_sha256"])

            def _verify_pack():
                with self._python_runtime_lock:
                    cached_identities = self._python_runtime_cache.get(key)
                    if cached_identities is not None:
                        cached_identities = dict(cached_identities)
                verify_kwargs: dict[str, Any] = {
                    "cached": cached_identities,
                    "expected_manifest_sha256": proof["manifest_sha256"],
                }
                if cancel_check is not None:
                    verify_kwargs["cancellation_requested"] = cancel_check
                verified, identities = verify_runtime(target, lock, **verify_kwargs)
                with self._python_runtime_lock:
                    if key not in self._python_runtime_cache and len(self._python_runtime_cache) >= _IN_PROCESS_RUNTIME_CACHE_LIMIT:
                        self._python_runtime_cache.pop(next(iter(self._python_runtime_cache)))
                    self._python_runtime_cache[key] = identities
                return verified, identities

            _verified, _identities = _single_flight_run(
                self._python_runtime_lock,
                _flight_table(self, "_python_runtime_in_flight"),
                key,
                _verify_pack,
                cancel_check=cancel_check,
                cancel_message="runtime verification was cancelled",
            )
            relative = "bin/" + configuration.engine
            entry = next(row for row in lock["files"] if row["relative_path"] == relative and row["executable"])
            executable = target / relative
            size, digest = _call_hash_file(executable, maximum=MAX_RUNTIME_EXECUTABLE_BYTES, cancel_check=cancel_check)
            if size != entry["size_bytes"] or digest != entry["sha256"]:
                raise ValueError("native inference launcher differs from its lock")
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        except Exception as error:
            if cancel_check is not None and cancel_check():
                raise InferenceRuntimeUnavailable("runtime verification was cancelled") from error
            raise InferenceRuntimeUnavailable("native inference installation needs verification or recovery") from error
        return InferenceResolvedRuntime(component_id=component["id"], engine=configuration.engine,
            runtime_build=configuration.runtime_build, executable=executable,
            version_ref=component["target"]["version"],
            runtime_identity_sha256=_digest({"assembly": proof, "launcher_sha256": digest}),
            working_directory=target, native_component_root=root)

    def _resolve_isolated_python(
        self,
        configuration,
        component,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ):
        from .isolated_python_runtime import read_assembly_proof, verify_runtime
        from .native_component_usage import assert_no_pending_native_maintenance
        manager = self.python_pack_manager
        if manager is None or configuration.engine not in {"vllm", "sglang", "exllamav3", "strata"}:
            raise InferenceRuntimeUnavailable("managed isolated Python runtime service is unavailable")
        try:
            _check_cancel(cancel_check, "runtime verification was cancelled")
            lock = manager.locks[component["id"]]
            if (lock["activation"] != "isolated_python_runtime"
                    or lock["version"] != component["target"]["version"]
                    or lock["ref"] != component["target"]["ref"]
                    or lock["isolated_runtime"]["engine"] != configuration.engine
                    or lock["python"]["version"] != component["compatibility"]["python"]):
                raise ValueError("isolated runtime catalog and pack identity differ")
            root = manager.install_root
            assert_no_pending_native_maintenance(root, component["id"])
            target = root / "components" / component["id"]
            proof = read_assembly_proof(root, lock)
            cache_key = (str(target), proof["lock_sha256"], proof["manifest_sha256"])

            def _verify_isolated():
                with self._python_runtime_lock:
                    cached_identities = self._python_runtime_cache.get(cache_key)
                    if cached_identities is not None:
                        cached_identities = dict(cached_identities)
                verify_kwargs: dict[str, Any] = {
                    "cached": cached_identities,
                    "expected_manifest_sha256": proof["manifest_sha256"],
                }
                if cancel_check is not None:
                    verify_kwargs["cancellation_requested"] = cancel_check
                try:
                    verified, identities = verify_runtime(target, lock, **verify_kwargs)
                except BaseException:
                    if cancel_check is None or not cancel_check():
                        with self._python_runtime_lock:
                            self._python_runtime_cache.pop(cache_key, None)
                    raise
                with self._python_runtime_lock:
                    if cache_key not in self._python_runtime_cache and len(self._python_runtime_cache) >= _IN_PROCESS_RUNTIME_CACHE_LIMIT:
                        self._python_runtime_cache.pop(next(iter(self._python_runtime_cache)))
                    self._python_runtime_cache[cache_key] = identities
                return verified, identities

            _verified, identity_cache = _single_flight_run(
                self._python_runtime_lock,
                _flight_table(self, "_python_runtime_in_flight"),
                cache_key,
                _verify_isolated,
                cancel_check=cancel_check,
                cancel_message="runtime verification was cancelled",
            )
            relative = "bin/" + configuration.engine
            entry = next(row for row in lock["files"] if row["relative_path"] == relative and row["executable"])
            executable = target / relative
            size, digest = _call_hash_file(executable, maximum=MAX_RUNTIME_EXECUTABLE_BYTES, cancel_check=cancel_check)
            if size != entry["size_bytes"] or digest != entry["sha256"]:
                raise ValueError("isolated runtime launcher differs from qualified inputs")
            qwen36_support = None
            identity = _digest({"assembly": proof, "launcher_sha256": digest})
            if configuration.preset_ref == "local.strata-qwen36":
                from .strata_qwen36_runtime_support import support_snapshot
                # verify_runtime has checked every regular file against the
                # durable assembly manifest. Its identity cache includes the
                # exact interpreter/native/tokenizer/server bytes we reuse.
                required = ("python/bin/python3.12", "strata/native/strata",
                            "strata/source/tools/strata_tokenizer.py", "strata/source/serve/server.py")
                if any(name not in identity_cache for name in required):
                    raise ValueError("installed Strata lacks verified Qwen3.6 family support")
                executable = target / "runtime" / required[0]
                if executable.is_symlink() or not executable.is_file():
                    raise ValueError("Qwen3.6 interpreter must be a verified regular executable")
                qwen36_support, support_sha256 = support_snapshot()
                identity = _digest({"installed_runtime_identity_sha256": identity,
                                    "component_root": str(root),
                                    "qwen36_support_sha256": support_sha256,
                                    "interpreter_sha256": identity_cache[required[0]][1],
                                    "engine_sha256": identity_cache[required[1]][1]})
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        except Exception as error:
            if cancel_check is not None and cancel_check():
                raise InferenceRuntimeUnavailable("runtime verification was cancelled") from error
            raise InferenceRuntimeUnavailable("isolated runtime installation requires verification or recovery") from error
        return InferenceResolvedRuntime(component_id=component["id"], engine=configuration.engine,
            runtime_build=configuration.runtime_build, executable=executable,
            version_ref=component["target"]["version"],
            runtime_identity_sha256=identity,
            working_directory=target, native_component_root=root,
            strata_qwen36_support=qwen36_support)

    def _resolve_vllm(
        self,
        configuration: InferenceModelLaunchConfiguration,
        component: Mapping[str, Any],
        state: Mapping[str, Any],
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedRuntime:
        if component["install_method"] != "python_package" or tuple(
            component["shared_dependency_groups"]
        ) != (
            "python.accelerated-inference",
            "python.vllm-runtime",
        ):
            raise InferenceRuntimeUnavailable(
                "vLLM catalog ownership differs from the shared Python graph"
            )
        observation = self.shared_python_graph.observe(
            (
                "python.accelerated-inference",
                "python.vllm-runtime",
            )
        )
        if not isinstance(observation, Mapping) or not (
            observation.get("environment_ready") is True
            and observation.get("direct_python") is True
            and observation.get("virtual_environment_active") is False
            and observation.get("target_python") == "3.14.7"
            and observation.get("observed_python") == "3.14.7"
        ):
            raise InferenceRuntimeUnavailable(
                "vLLM shared direct-CPython graph is not ready"
            )
        plan_digest = observation.get("plan_digest")
        if (
            not isinstance(plan_digest, str)
            or not plan_digest.startswith("sha256:")
            or _SHA256.fullmatch(plan_digest.removeprefix("sha256:")) is None
        ):
            raise InferenceRuntimeUnavailable(
                "shared Python graph has no exact plan digest"
            )
        version, executable = self.distribution_provider("vllm", "vllm")
        target_version = component["target"]["version"]
        if version != target_version:
            raise InferenceRuntimeUnavailable(
                "installed vLLM distribution differs from the qualified target"
            )
        executable = Path(executable)
        try:
            executable_bytes, executable_sha256 = _call_hash_file(
                executable,
                maximum=MAX_RUNTIME_EXECUTABLE_BYTES,
                cancel_check=cancel_check,
            )
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        identity = _digest(
            {
                "component_id": component["id"],
                "version": version,
                "catalog_fingerprint": self.catalog_fingerprint,
                "component_state_token": state.get("change_token"),
                "python_plan_digest": plan_digest,
                "executable_bytes": executable_bytes,
                "executable_sha256": executable_sha256,
            }
        )
        return InferenceResolvedRuntime(
            component_id=component["id"],
            engine="vllm",
            runtime_build="vllm",
            executable=executable,
            version_ref=version,
            runtime_identity_sha256=identity,
            working_directory=Path(sys.prefix),
        )

    def _resolve_llama(
        self,
        configuration: InferenceModelLaunchConfiguration,
        component: Mapping[str, Any],
        state: Mapping[str, Any],
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedRuntime:
        try:
            _check_cancel(cancel_check, "runtime verification was cancelled")
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        if component["install_method"] != "native_archive":
            raise InferenceRuntimeUnavailable(
                "llama.cpp has no qualified native-archive runtime lock"
            )
        source = component["target"]["source"]
        installed = None
        try:
            from .native_installed_authority import NativeInstalledAuthorityStore
            entry = state["components"][component["id"]]
            installed = NativeInstalledAuthorityStore(self.component_root).selected(component["id"], entry)
            if installed is None:
                _lock_path, lock = self.native_lock_resolver(source)
            else:
                _authority, _definition, lock = installed
        except Exception as error:
            raise InferenceRuntimeUnavailable(
                "llama.cpp qualified native runtime lock is unavailable"
            ) from error
        target = component["target"]
        if (
            lock.component_id != component["id"]
            or lock.target_version != target["version"]
            or lock.target_ref != target["ref"]
            or lock.platform != "linux"
            or lock.architecture
            != {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64"}.get(
                platform.machine().lower()
            )
        ):
            raise InferenceRuntimeUnavailable(
                "llama.cpp native runtime lock differs from this product target"
            )
        if (configuration.runtime_build == "buun" and len(configuration.gpu_uuids) > 1
                and configuration.engine_options.kv_cache_dtype == "turbo4"
                and lock.lock_sha256 not in BUUN_TWO_GPU_TURBO4_LOCKS):
            raise InferenceRuntimeUnavailable(
                "Installed Buun has no two-GPU TurboQuant 4 qualification; "
                "update to a qualified runtime or use standard cache on multiple GPUs"
            )
        root = self.component_root / "components" / component["id"]
        try:
            _check_cancel(cancel_check, "runtime verification was cancelled")
            manifest, total_bytes = verify_qualified_native_component_tree(lock, root)
            _check_cancel(cancel_check, "runtime verification was cancelled")
        except _VerificationCancelled as error:
            raise InferenceRuntimeUnavailable(str(error)) from None
        except Exception as error:
            raise InferenceRuntimeUnavailable(
                "installed llama.cpp tree differs from its qualified lock"
            ) from error
        # Newly exposed fork controls must exist in the exact installed binary,
        # not merely in a newer offered version. The help capture is itself a
        # locked archive payload, checked with the rest of the tree above.
        vbr = getattr(configuration.engine_options, "buun_vbr", None)
        required_options = set()
        options = configuration.engine_options
        if configuration.runtime_build in {"llamampere", "beellama", "ik", "expert-cache"} or configuration.preset_ref == "local.llama-cpp-stock-next":
            required_options.update({"--cache-type-k", "--cache-type-v", "--parallel", "--ctx-size"})
        if getattr(options, "kv_tail_tokens", None) is not None:
            required_options.update({"--sjkvarn-tail", "--sjkvarn-tail-max"} if configuration.runtime_build == "llamampere" else {"--kv-tail-tokens"})
        if getattr(options, "speculation", None) is not None:
            required_options.add("--spec-type")
            if options.speculation == "mtp":
                required_options.add("--spec-draft-n-max")
            elif options.speculation == "prompt_lookup":
                required_options.update({"--spec-ngram-simple-size-n", "--spec-ngram-simple-size-m", "--spec-ngram-simple-min-hits"})
        if getattr(options, "cpu_expert_cache", None) is not None:
            required_options.update({"--cpu-moe", "--moe-expert-cache", "--moe-expert-cache-inserts"})
        if vbr is not None:
            if vbr.codec is not None:
                required_options.add("--vbr-codec")
            if vbr.entry is not None:
                required_options.add("--vbr-entry")
        memory_requested = isinstance(options, LlamaCppEngineOptions) and (not options.mmap or options.mlock)
        load_mode = False
        if required_options or memory_requested:
            help_path = "share/agent-rocko/llama-server-help.txt"
            payload = next((item for item in lock.payloads if item.install_path == help_path), None)
            if payload is None or payload.bytes > 256 * 1024:
                raise InferenceRuntimeUnavailable(
                    ("Installed Buun does not qualify the selected VBR codec/entry controls; "
                     "update the engine or leave those optional controls unset") if vbr is not None else
                    ("Installed runtime does not qualify the selected optional controls; "
                     "update the engine or leave those optional controls unset")
                )
            help_text = read_bounded_bytes(root / help_path, max_bytes=256 * 1024).decode("utf-8")
            available = set(re.findall(r"(?m)^[ \t]*(?:-[a-zA-Z0-9-]+,[ \t]*)?(--[a-z0-9-]+)(?=[\s=]|$)", help_text))
            if memory_requested:
                load_mode = "--load-mode" in available
                if load_mode:
                    required_options.add("--load-mode")
                else:
                    if not options.mmap:
                        required_options.add("--no-mmap")
                    if options.mlock:
                        required_options.add("--mlock")
            if not required_options.issubset(available):
                raise InferenceRuntimeUnavailable("Selected VBR controls are absent from the installed engine" if vbr is not None else "Selected controls are absent from the installed engine")
        executable = root.joinpath(*lock.probe_executable.split("/"))
        identity = _digest(
            {
                "component_id": component["id"],
                "target": target,
                "catalog_fingerprint": self.catalog_fingerprint,
                "component_state_token": state.get("change_token"),
                "lock_sha256": lock.lock_sha256,
                "tree_manifest": manifest,
                "tree_bytes": total_bytes,
            }
        )
        if installed is not None:
            identity = installed[0]["legacy_runtime_identity_sha256"] or _digest({
                "component_id": component["id"],
                "installed_native_authority_sha256": entry["installed_native_authority_sha256"],
                "lock_sha256": lock.lock_sha256, "tree_manifest": manifest, "tree_bytes": total_bytes,
            })
        return InferenceResolvedRuntime(
            component_id=component["id"],
            engine=configuration.engine,
            runtime_build=configuration.runtime_build,
            executable=executable,
            version_ref=target["version"] or target["ref"],
            runtime_identity_sha256=identity,
            working_directory=executable.parent,
            native_component_root=self.component_root,
            llama_load_mode=load_mode,
        )


def validate_inference_load_memory(configuration, model):
    """Check opt-in locked memory against existing RAM admission and OS limits.

    Children inherit this allowance. Never raise a limit or add privileges to
    make a requested model load work.
    """
    validate_inference_memory_request(configuration, model)
    options = configuration.engine_options
    if not isinstance(options, LlamaCppEngineOptions) or not options.mlock:
        return
    try:
        import resource
        allowance, _hard = resource.getrlimit(resource.RLIMIT_MEMLOCK)
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (ImportError, AttributeError, OSError, ValueError) as error:
        raise InferenceModelUnavailable("Locking model pages requires a readable inherited OS memlock allowance") from error
    required = ((model.total_size_bytes + page_size - 1) // page_size) * page_size
    if allowance != resource.RLIM_INFINITY and allowance < required:
        raise InferenceModelUnavailable(
            f"Locking this model requires an inherited OS memlock allowance of at least {required} bytes; "
            f"current allowance is {allowance} bytes. Turn off Lock model pages or configure the host allowance."
        )


class InferenceModelResolver:
    """Resolve exact local-only model bindings without downloading content."""

    def __init__(
        self,
        *,
        artifact_store: ProductArtifactStore,
        huggingface_hub_root: str | Path,
        trust_review_provider: TrustReviewProvider | None = None,
    ) -> None:
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if trust_review_provider is not None and not callable(trust_review_provider):
            raise TypeError("trust_review_provider must be callable or null")
        self.artifact_store = artifact_store
        self.huggingface_hub_root = Path(huggingface_hub_root).resolve(strict=False)
        self.trust_review_provider = trust_review_provider
        # At most eight snapshots in process, for five minutes. Never persist or trust
        # a cache across process restarts. Runtime and remote-code reviews stay live.
        self._snapshot_lock = threading.Lock()
        self._snapshot_in_flight: dict[Any, _InFlight] = {}
        self._verified_snapshots = {}
        # Keep plan/load and projector checks cheap only after this process has
        # proved the bytes. A download receipt alone cannot prove unchanged data.
        self._file_lock = threading.Lock()
        self._file_in_flight: dict[Any, _InFlight] = {}
        self._verified_hub_files = {}

    def resolve(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        started = time.monotonic()
        try:
            resolved = self._resolve_configuration(configuration, cancel_check=cancel_check)
        except _VerificationCancelled as error:
            raise InferenceModelUnavailable(str(error)) from None
        self._finish_linked_file_verification(resolved, started)
        return resolved

    def _resolve_configuration(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise TypeError("configuration must be InferenceModelLaunchConfiguration")
        _check_cancel(cancel_check, "model verification was cancelled")
        self._preflight_file_bindings(configuration, cancel_check=cancel_check)
        binding = configuration.model_binding
        if isinstance(binding, ProductArtifactBinding):
            resolved = self._resolve_artifact(
                binding,
                configuration=configuration,
                cancel_check=cancel_check,
            )
        elif isinstance(binding, HuggingFaceFileBinding):
            resolved = self._resolve_huggingface_file(
                binding,
                file_format="ninfer" if configuration.engine == "ninfer" else "gguf",
                cancel_check=cancel_check,
            )
        else:
            resolved = self._resolve_huggingface(binding, cancel_check=cancel_check)
            self._validate_turboquant_model(configuration, resolved)
            self._validate_trust_review(configuration, resolved)
        if configuration.engine == "tqllm":
            if configuration.draft_model_binding is not None:
                draft = self._resolve_huggingface_file(
                    configuration.draft_model_binding,
                    cancel_check=cancel_check,
                )
                vocabulary = self._resolve_huggingface_file(
                    configuration.companion_model_binding,
                    file_format="vocabulary",
                    cancel_check=cancel_check,
                )
                resolved = replace(resolved, companion=vocabulary, draft=draft, companion_role="vocabulary")
            return resolved
        if configuration.engine == "strata" and configuration.preset_ref != "local.strata-qwen36":
            companion = self._resolve_huggingface_file(
                configuration.companion_model_binding,
                cancel_check=cancel_check,
            )
            draft = (
                self._resolve_huggingface_file(
                    configuration.draft_model_binding,
                    cancel_check=cancel_check,
                )
                if configuration.draft_model_binding is not None
                else None
            )
            # The target identity covers both shards; changing a speculative
            # draft does not make the target independent of its own output.
            resolved = replace(resolved, companion=companion, draft=draft,
                content_identity_sha256=_digest({"shards": [resolved.content_identity_sha256,
                                                           companion.content_identity_sha256]}))
            return resolved
        if configuration.engine == "exllamav3" or configuration.runtime_build == "hyperqwen":
            try:
                metadata = loads_bounded_json(read_bounded_bytes(resolved.private_path / "config.json", max_bytes=1024*1024), max_bytes=1024*1024)
                quant = metadata.get("quantization_config", {})
                if configuration.engine == "exllamav3":
                    if not isinstance(quant, dict) or quant.get("quant_method") != "exl3":
                        raise ValueError("not an ExLlamaV3 model")
                else:
                    if (not isinstance(quant, dict) or quant.get("quant_method") != "compressed-tensors"
                            or metadata.get("model_type") not in {"qwen3_5", "qwen3_5_text"}):
                        raise ValueError("not a supported dense Qwen W4A16 model")
                    groups = quant.get("config_groups")
                    if not isinstance(groups, dict) or not groups or len(groups) > 32:
                        raise ValueError("missing W4A16 quantization groups")
                    for group in groups.values():
                        weights = group.get("weights") if isinstance(group, dict) else None
                        if (not isinstance(weights, dict) or weights.get("num_bits") != 4
                                or weights.get("type") != "int" or weights.get("group_size") != 128
                                or weights.get("symmetric") is not True or group.get("input_activations") is not None):
                            raise ValueError("requires symmetric group-128 W4A16 weights")
            except (OSError, ValueError, TypeError, AttributeError) as error:
                raise InferenceModelUnavailable("Selected model format is incompatible with this specialized runtime") from error
        projector = configuration.projector_binding
        if projector is not None:
            selected = (
                self._resolve_artifact(projector, cancel_check=cancel_check)
                if isinstance(projector, ProductArtifactBinding)
                else self._resolve_huggingface_file(projector, cancel_check=cancel_check)
            )
            resolved = replace(resolved, projector=selected)
        if configuration.draft_model_binding is not None:
            draft = self._resolve_huggingface(
                configuration.draft_model_binding,
                cancel_check=cancel_check,
            )
            try:
                metadata = loads_bounded_json(read_bounded_bytes(
                    draft.private_path / "config.json", max_bytes=1024 * 1024), max_bytes=1024 * 1024)
                if not isinstance(metadata, dict) or metadata.get("architectures") != ["DFlashDraftModel"]:
                    raise ValueError("not a native DFlash draft")
                dflash = metadata.get("dflash_config")
                block_size = dflash.get("block_size") if isinstance(dflash, dict) else None
                if type(block_size) is not int or block_size < configuration.engine_options.dflash_tokens:
                    raise ValueError("draft block is smaller than requested speculation")
            except (OSError, ValueError, TypeError) as error:
                raise InferenceModelUnavailable(
                    "Draft config must describe a native DFlashDraftModel with enough block_size") from error
            resolved = replace(resolved, draft=draft)
        return resolved

    def _resolve_artifact(
        self,
        binding: ProductArtifactBinding,
        *,
        configuration: InferenceModelLaunchConfiguration | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        _check_cancel(cancel_check, "model verification was cancelled")
        try:
            manifest, path = self.artifact_store.resolve_verified_path(
                binding.artifact_id
            )
        except Exception as error:
            raise InferenceModelUnavailable(
                "GGUF product artifact is missing or failed verification"
            ) from error
        with path.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise InferenceModelUnavailable(
                    "product artifact does not have GGUF file identity"
                )
        if configuration is not None:
            _validate_gguf_engine_compatibility(configuration, path)
        return InferenceResolvedModel(
            binding=binding,
            private_path=path,
            size_bytes=manifest.size_bytes,
            content_identity_sha256=manifest.sha256,
        )

    def _resolve_huggingface_file(
        self,
        binding: HuggingFaceFileBinding,
        *,
        file_format: str = "gguf",
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        _check_cancel(cancel_check, "model verification was cancelled")
        source = self._huggingface_file_source(binding, file_format=file_format)
        size, observed = self._verify_huggingface_file(
            source,
            binding.sha256,
            cancel_check=cancel_check,
        )
        return InferenceResolvedModel(
            binding=binding,
            private_path=source,
            size_bytes=size,
            content_identity_sha256=observed,
        )

    def _preflight_file_bindings(
        self,
        configuration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ):
        # Check every explicit file before reading any model in full. A missing
        # small draft must not be discovered after hashing two huge shards.
        for label, binding, file_format in (
            ("Model", configuration.model_binding, "ninfer" if configuration.engine == "ninfer" else "gguf"),
            ("Companion model", configuration.companion_model_binding, "vocabulary" if configuration.engine == "tqllm" else "gguf"),
            ("Draft model", configuration.draft_model_binding, "gguf"),
            ("Vision projector", configuration.projector_binding, "gguf"),
        ):
            _check_cancel(cancel_check, "model verification was cancelled")
            if isinstance(binding, HuggingFaceFileBinding):
                try:
                    source = self._huggingface_file_source(binding, file_format=file_format)
                    if label == "Model":
                        _validate_gguf_engine_compatibility(configuration, source)
                except InferenceModelUnavailable as error:
                    raise InferenceModelUnavailable(f"{label} ({binding.filename}): {error}") from error

    def _huggingface_file_source(
        self, binding: HuggingFaceFileBinding, *, file_format: str = "gguf"
    ) -> Path:
        root = self.huggingface_hub_root
        if root.is_symlink() or not root.is_dir():
            raise InferenceModelUnavailable(
                "AR Hugging Face hub root is unavailable or not a real directory"
            )
        owner, name = binding.repository_id.split("/", 1)
        source = (
            root
            / f"models--{owner}--{name}"
            / "snapshots"
            / binding.revision
            / Path(*binding.filename.split("/"))
        )
        try:
            resolved_root = root.resolve(strict=True)
            source = source.resolve(strict=True)
            mode = source.lstat().st_mode
        except OSError as error:
            raise InferenceModelUnavailable(
                "exact Hugging Face model file is not present locally"
            ) from error
        if not source.is_relative_to(resolved_root) or not stat.S_ISREG(mode):
            raise InferenceModelUnavailable(
                "Hugging Face model file escaped its shared cache root"
            )
        with source.open("rb") as stream:
            magic = b"NINFER\x00\x03" if file_format == "ninfer" else b"GGUF"
            if file_format == "vocabulary":
                data = stream.read(1024 * 1024 + 1)
                try:
                    parts = data.decode("ascii").split()
                    if (len(data) > 1024 * 1024 or len(parts) < 4 or parts[0] != "llama-mtp-vocab-v1"
                            or any(not token.isdecimal() or len(token) > 8 for token in parts[1:])):
                        raise ValueError("invalid vocabulary")
                    full, count = int(parts[1]), int(parts[2])
                    tokens = [int(token) for token in parts[3:]]
                    if (not 1 <= count <= 65536 or not count <= full <= 16777216
                            or len(tokens) != count or len(set(tokens)) != count
                            or any(token >= full for token in tokens)):
                        raise ValueError("invalid vocabulary")
                except (UnicodeError, ValueError) as error:
                    raise InferenceModelUnavailable("tqLLM vocabulary must be a bounded unique ASCII token list") from error
            elif stream.read(len(magic)) != magic:
                raise InferenceModelUnavailable(
                    f"Hugging Face model file does not have {file_format} identity"
                )
        return source

    @staticmethod
    def _hub_file_metadata(source: Path):
        info = source.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise InferenceModelUnavailable("Hugging Face model file is not regular")
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns)

    def _finish_linked_file_verification(self, resolved, started):
        # A first shard can age out while its companion is being hashed. Start
        # their short plan/load window when this complete binding is verified.
        # Cache-only reads never renew it; periodic full hashing stays bounded.
        if os.name != "posix":
            return
        models = [model for model in (resolved, resolved.companion, resolved.draft, resolved.projector)
                  if model is not None and isinstance(model.binding, HuggingFaceFileBinding)]
        if len(models) < 2:
            return
        with self._file_lock:
            entries = []
            for model in models:
                key = (str(model.private_path), model.binding.sha256)
                cached = self._verified_hub_files.get(key)
                if cached is None:
                    return
                try:
                    unchanged = (self._hub_file_metadata(model.private_path) == cached[0]
                                 and max(cached[0][4:]) < time.time_ns() - HUGGINGFACE_FILE_METADATA_MARGIN_NS)
                except (OSError, InferenceModelUnavailable):
                    unchanged = False
                if not unchanged:
                    self._verified_hub_files.pop(key, None)
                    return
                entries.append((key, cached))
            # expiry - TTL is the time this process completed the full hash.
            if not any(cached[1] >= started + HUGGINGFACE_FILE_PROOF_TTL_SECONDS for _, cached in entries):
                return
            expires = time.monotonic() + HUGGINGFACE_FILE_PROOF_TTL_SECONDS
            for key, cached in entries:
                self._verified_hub_files[key] = (cached[0], expires, cached[2])

    def _verify_huggingface_file(
        self,
        source: Path,
        expected_sha256: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[int, str]:
        _check_cancel(cancel_check, "model verification was cancelled")
        before = self._hub_file_metadata(source)
        cache_key = (str(source), expected_sha256)
        flight_key = (str(source), expected_sha256, before)

        def check_cache() -> tuple[bool, Any]:
            cached = self._verified_hub_files.get(cache_key)
            if (
                os.name == "posix"
                and cached is not None
                and cached[0] == before
                and time.monotonic() < cached[1]
            ):
                return True, (cached[2], expected_sha256)
            if cached is not None and (cached[0] != before or time.monotonic() >= cached[1]):
                self._verified_hub_files.pop(cache_key, None)
            return False, None

        def work() -> tuple[int, str]:
            hash_started_ns = time.time_ns()
            size, observed = _call_hash_file(source, cancel_check=cancel_check)
            if self._hub_file_metadata(source) != before:
                raise InferenceModelUnavailable("Hugging Face model file changed during verification")
            if observed != expected_sha256:
                raise InferenceModelUnavailable("Hugging Face model file failed exact SHA-256 verification")
            if os.name == "posix" and max(before[4:]) >= hash_started_ns - HUGGINGFACE_FILE_METADATA_MARGIN_NS:
                # A same-tick rewrite can preserve both file timestamps. Recheck
                # this call, and never cache a still-racy metadata signature.
                hash_started_ns = time.time_ns()
                repeated = _call_hash_file(source, cancel_check=cancel_check)
                if self._hub_file_metadata(source) != before or repeated != (size, observed):
                    raise InferenceModelUnavailable("Hugging Face model file changed during verification")
            # Windows ctime is creation time, not change time. As with snapshot
            # verification, hash there on every call. Never persist this cache.
            if os.name == "posix" and max(before[4:]) < hash_started_ns - HUGGINGFACE_FILE_METADATA_MARGIN_NS:
                with self._file_lock:
                    if cache_key not in self._verified_hub_files and len(self._verified_hub_files) >= 16:
                        self._verified_hub_files.pop(next(iter(self._verified_hub_files)))
                    self._verified_hub_files[cache_key] = (
                        before,
                        time.monotonic() + HUGGINGFACE_FILE_PROOF_TTL_SECONDS,
                        size,
                    )
            return size, observed

        return _single_flight_run(
            self._file_lock,
            _flight_table(self, "_file_in_flight"),
            flight_key,
            work,
            cancel_check=cancel_check,
            cancel_message="model verification was cancelled",
            check_cache=check_cache,
        )

    def _snapshot_metadata_digest(
        self,
        binding: HuggingFaceSnapshotBinding,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> str:
        _check_cancel(cancel_check, "model verification was cancelled")
        root = self.huggingface_hub_root
        owner, name = binding.repository_id.split("/", 1)
        snapshot = root / f"models--{owner}--{name}" / "snapshots" / binding.revision
        if root.is_symlink() or snapshot.is_symlink() or not snapshot.is_dir():
            raise InferenceModelUnavailable("exact Hugging Face snapshot is not present locally")
        resolved_root = root.resolve(strict=True)
        resolved_snapshot = snapshot.resolve(strict=True)
        if not resolved_snapshot.is_relative_to(resolved_root):
            raise InferenceModelUnavailable("Hugging Face snapshot escaped its hub root")
        digest = hashlib.sha256(_canonical_bytes(binding.as_dict()))
        count = 0
        for directory, dirs, files in os.walk(snapshot, followlinks=False):
            _check_cancel(cancel_check, "model verification was cancelled")
            dirs.sort()
            files.sort()
            for name in (".", *dirs, *files):
                count += 1
                if count > MAX_HUGGINGFACE_SNAPSHOT_FILES * 2:
                    raise InferenceModelUnavailable("Hugging Face snapshot exceeds its metadata bound")
                source = Path(directory) / name
                target = source.resolve(strict=True)
                info = target.stat()
                link = source.lstat()
                if (not target.is_relative_to(resolved_root)
                        or (stat.S_ISDIR(info.st_mode) and source.is_symlink())
                        or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                    raise InferenceModelUnavailable("Hugging Face snapshot contains an unsafe path")
                digest.update(_canonical_bytes((str(source), str(target),
                    info.st_dev, info.st_ino, info.st_mode, info.st_size,
                    info.st_mtime_ns, info.st_ctime_ns, link.st_mtime_ns, link.st_ctime_ns)))
        return digest.hexdigest()

    def _resolve_huggingface(
        self,
        binding: HuggingFaceSnapshotBinding,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        _check_cancel(cancel_check, "model verification was cancelled")
        before = self._snapshot_metadata_digest(binding, cancel_check=cancel_check)
        cache_key = (binding.repository_id, binding.revision)
        flight_key = (binding.repository_id, binding.revision, before)

        def check_cache() -> tuple[bool, Any]:
            cached = self._verified_snapshots.get(cache_key)
            if (
                os.name == "posix"
                and cached is not None
                and cached[0] == before
                and time.monotonic() < cached[1]
            ):
                return True, cached[2]
            if cached is not None and (cached[0] != before or time.monotonic() >= cached[1]):
                self._verified_snapshots.pop(cache_key, None)
            return False, None

        def work() -> InferenceResolvedModel:
            if cancel_check is None:
                result = self._verify_huggingface_snapshot(binding)
            else:
                result = self._verify_huggingface_snapshot(binding, cancel_check=cancel_check)
            if self._snapshot_metadata_digest(binding, cancel_check=cancel_check) != before:
                raise InferenceModelUnavailable("Hugging Face snapshot changed during verification")
            # Windows ctime is creation time: a same-size rewrite with restored
            # mtime cannot be proved unchanged. Keep full verification there.
            if os.name == "posix":
                with self._snapshot_lock:
                    if (
                        cache_key not in self._verified_snapshots
                        and len(self._verified_snapshots) >= _IN_PROCESS_SNAPSHOT_CACHE_LIMIT
                    ):
                        self._verified_snapshots.pop(next(iter(self._verified_snapshots)))
                    self._verified_snapshots[cache_key] = (before, time.monotonic() + 300, result)
            return result

        return _single_flight_run(
            self._snapshot_lock,
            _flight_table(self, "_snapshot_in_flight"),
            flight_key,
            work,
            cancel_check=cancel_check,
            cancel_message="model verification was cancelled",
            check_cache=check_cache,
        )

    def _verify_huggingface_snapshot(
        self,
        binding: HuggingFaceSnapshotBinding,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> InferenceResolvedModel:
        _check_cancel(cancel_check, "model verification was cancelled")
        root = self.huggingface_hub_root
        if root.is_symlink() or not root.is_dir():
            raise InferenceModelUnavailable(
                "AR Hugging Face hub root is unavailable or not a real directory"
            )
        owner, name = binding.repository_id.split("/", 1)
        repository_root = root / f"models--{owner}--{name}"
        snapshot = repository_root / "snapshots" / binding.revision
        if snapshot.is_symlink() or not snapshot.is_dir():
            raise InferenceModelUnavailable(
                "exact Hugging Face snapshot is not present locally"
            )
        resolved_root = root.resolve(strict=True)
        snapshot = snapshot.resolve(strict=True)
        if not snapshot.is_relative_to(resolved_root):
            raise InferenceModelUnavailable(
                "Hugging Face snapshot escaped its hub root"
            )

        entries: list[tuple[Path, Path, str, int]] = []
        unique_targets: dict[Path, int] = {}
        saw_config = False
        for directory, directory_names, file_names in os.walk(
            snapshot, followlinks=False
        ):
            _check_cancel(cancel_check, "model verification was cancelled")
            directory_path = Path(directory)
            for directory_name in directory_names:
                child = directory_path / directory_name
                if child.is_symlink():
                    raise InferenceModelUnavailable(
                        "Hugging Face snapshot contains a directory symlink"
                    )
            for file_name in file_names:
                if file_name.endswith((".agent-rocko-model.json", ".agent-rocko-model.json.tmp", ".part")):
                    continue  # Transfer receipts and unfinished files are not model payload.
                if len(entries) >= MAX_HUGGINGFACE_SNAPSHOT_FILES:
                    raise InferenceModelUnavailable(
                        "Hugging Face snapshot exceeds its file-count bound"
                    )
                source = directory_path / file_name
                try:
                    target = source.resolve(strict=True)
                    mode = target.lstat().st_mode
                except OSError as error:
                    raise InferenceModelUnavailable(
                        "Hugging Face snapshot contains an unresolved file"
                    ) from error
                if not target.is_relative_to(resolved_root) or not stat.S_ISREG(mode):
                    raise InferenceModelUnavailable(
                        "Hugging Face snapshot file escaped its hub root"
                    )
                relative = source.relative_to(snapshot).as_posix()
                saw_config |= relative == "config.json"
                size = target.stat().st_size
                if size < 1:
                    raise InferenceModelUnavailable(
                        "Hugging Face snapshot contains an empty file"
                    )
                unique_targets.setdefault(target, size)
                entries.append((source, target, relative, size))

        abort = threading.Event()
        parallel = len(entries) > 1

        def effective_cancel() -> bool:
            return abort.is_set() or (cancel_check is not None and cancel_check())

        worker_cancel = effective_cancel if (cancel_check is not None or parallel) else None

        def verify_entry(entry: tuple[Path, Path, str, int]) -> dict[str, Any]:
            source, target, relative, size = entry
            _check_cancel(worker_cancel, "model verification was cancelled")
            blob_name = target.name
            receipt = source.with_name(source.name + ".agent-rocko-model.json")
            has_receipt = receipt.exists() or receipt.is_symlink()
            if _SHA256.fullmatch(blob_name):
                _size, observed = _call_hash_file(target, cancel_check=worker_cancel)
                if observed != blob_name:
                    raise InferenceModelUnavailable(
                        "Hugging Face SHA-256 blob failed integrity verification"
                    )
                content_token = f"sha256:{observed}"
                actual_sha: str | None = observed
            elif _SHA1.fullmatch(blob_name):
                _size, observed_sha1, actual_sha = _hash_git_sha1_file(
                    target,
                    with_sha256=has_receipt,
                    cancel_check=worker_cancel,
                )
                if observed_sha1 != blob_name:
                    raise InferenceModelUnavailable(
                        "Hugging Face git blob failed integrity verification"
                    )
                content_token = f"git-sha1:{blob_name}"
            else:
                _size, observed = _call_hash_file(target, cancel_check=worker_cancel)
                content_token = f"sha256:{observed}"
                actual_sha = observed
            if has_receipt:
                try:
                    if receipt.is_symlink() or not receipt.is_file():
                        raise ValueError("receipt must be regular")
                    body = loads_bounded_json(
                        read_bounded_bytes(
                            receipt,
                            max_bytes=MAX_HUGGINGFACE_FILE_RECEIPT_BYTES,
                        ),
                        max_bytes=MAX_HUGGINGFACE_FILE_RECEIPT_BYTES,
                    )
                    if actual_sha is None:
                        actual_sha = _call_hash_file(target, cancel_check=worker_cancel)[1]
                    file_binding = HuggingFaceFileBinding(
                        repository_id=binding.repository_id,
                        revision=binding.revision,
                        filename=relative,
                        sha256=actual_sha,
                    )
                    if (
                        not isinstance(body, dict)
                        or set(body) != _MODEL_HUB_FILE_RECEIPT_FIELDS
                        or body["schema_version"] != 1
                        or body["size_bytes"] != size
                        or body["sha256"] != actual_sha
                        or body["binding"] != file_binding.as_dict()
                        or body["repository_id"] != binding.repository_id
                        or body["revision"] != binding.revision
                        or body["filename"] != relative
                        or body["single_copy_shared_cache"] is not True
                    ):
                        raise ValueError("receipt does not match model payload")
                except (OSError, ValueError, TypeError) as error:
                    raise InferenceModelUnavailable(
                        "Hugging Face download receipt failed integrity verification"
                    ) from error
            return {
                "path": relative,
                "size": size,
                "content": content_token,
            }

        records: list[dict[str, Any]] = []
        if not parallel:
            for entry in entries:
                records.append(verify_entry(entry))
        else:
            max_workers = min(8, max(2, (os.cpu_count() or 4) // 2), len(entries))
            first_error: BaseException | None = None
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [
                    pool.submit(contextvars.copy_context().run, verify_entry, entry)
                    for entry in entries
                ]
                for future in as_completed(futures):
                    try:
                        records.append(future.result())
                    except BaseException as error:
                        abort.set()
                        for pending in futures:
                            pending.cancel()
                        if first_error is None or (
                            isinstance(first_error, _VerificationCancelled)
                            and not isinstance(error, _VerificationCancelled)
                        ):
                            first_error = error
            if first_error is not None:
                raise first_error
        if not records or not saw_config:
            raise InferenceModelUnavailable(
                "Hugging Face snapshot has no usable model config"
            )
        paths = {record["path"] for record in records}
        safetensors = {path for path in paths if path.endswith(".safetensors")}
        weight_paths = safetensors or {path for path in paths
            if Path(path).name.startswith("pytorch_model") and path.endswith(".bin")}
        shard_groups = {}
        for path in weight_paths:
            match = re.fullmatch(r"(.+)-(\d+)-of-(\d+)\.(safetensors|bin)", path)
            if match is None:
                continue
            family, ordinal, count, extension = match.groups()
            ordinal, count = int(ordinal), int(count)
            key = (family, extension)
            expected, present = shard_groups.setdefault(key, (count, set()))
            if count != expected or not 1 <= ordinal <= count <= MAX_HUGGINGFACE_SNAPSHOT_FILES:
                raise InferenceModelUnavailable("Hugging Face snapshot has inconsistent model shards")
            present.add(ordinal)
        if any(len(present) != expected for expected, present in shard_groups.values()):
            raise InferenceModelUnavailable("Hugging Face snapshot has incomplete model shards; finish the download")
        if not weight_paths:
            raise InferenceModelUnavailable("Hugging Face snapshot has no model weights; finish the model download before loading")
        for index_name in (("model.safetensors.index.json",) if safetensors
                           else ("pytorch_model.bin.index.json",)):
            if index_name not in paths:
                continue
            try:
                index = loads_bounded_json(read_bounded_bytes(snapshot / index_name,
                    max_bytes=16 * 1024 * 1024), max_bytes=16 * 1024 * 1024)
                weight_map = index.get("weight_map") if isinstance(index, Mapping) else None
                if not isinstance(weight_map, Mapping) or not weight_map:
                    raise ValueError("missing weight map")
                if any(not isinstance(shard, str) or shard not in weight_paths
                       for shard in weight_map.values()):
                    raise ValueError("missing shard")
            except (OSError, ValueError) as error:
                raise InferenceModelUnavailable("Hugging Face snapshot has an invalid or incomplete weight index; finish all model shards before loading") from error
        total_bytes = sum(unique_targets.values())
        if not 1 <= total_bytes <= MAX_HUGGINGFACE_SNAPSHOT_BYTES:
            raise InferenceModelUnavailable(
                "Hugging Face snapshot size is outside its bound"
            )
        content_identity = _digest(
            {
                "binding": binding.as_dict(),
                "files": sorted(records, key=lambda item: item["path"]),
            }
        )
        return InferenceResolvedModel(
            binding=binding,
            private_path=snapshot,
            size_bytes=total_bytes,
            content_identity_sha256=content_identity,
        )

    @staticmethod
    def _validate_turboquant_model(configuration, model) -> None:
        """Restrict experimental TurboQuant to decoder attention candidates.

        Adapt TQ's pre-start hybrid check using local bounded config reads;
        no model import, remote code or metadata generation is required.
        """
        options = configuration.engine_options
        if not isinstance(options, VllmEngineOptions) or options.kv_cache_dtype not in VLLM_TURBOQUANT_KV_DTYPES:
            return
        try:
            config = loads_bounded_json(read_bounded_bytes(
                model.private_path / "config.json", max_bytes=1024 * 1024),
                max_bytes=1024 * 1024)
        except (OSError, ValueError) as error:
            raise InferenceModelUnavailable("TurboQuant requires a readable bounded model config") from error
        if not isinstance(config, Mapping):
            raise InferenceModelUnavailable("TurboQuant model config must be an object")
        for doc in (config, config.get("text_config")):
            if not isinstance(doc, Mapping):
                continue
            layer_lists = [doc.get(key, ()) for key in
                           ("layer_types", "layers_block_type", "block_types", "attn_type_list")]
            recurrent = (
                doc.get("model_type") in {"jamba", "zamba", "zamba2", "bamba", "falcon_h1",
                    "minimax", "minimax_text_01", "lfm2", "recurrent_gemma"}
                or any(str(key).startswith("ssm_") for key in doc)
                or any(str(key).startswith("mamba_") and value not in (None, "", "none", "None")
                       for key, value in doc.items())
                or "attn_layer_period" in doc or "attn_type_list" in doc
                or any(isinstance(layers, list) and any(
                    any(kind in str(layer).lower() for kind in
                        ("mamba", "ssm", "linear_attention", "conv", "recurrent"))
                    for layer in layers) for layers in layer_lists)
            )
            if recurrent:
                raise InferenceModelUnavailable(
                    "vLLM TurboQuant is not AR-qualified for hybrid/recurrent models; "
                    "choose auto/float16 KV or a qualified llama.cpp load")

    def _validate_trust_review(
        self,
        configuration: InferenceModelLaunchConfiguration,
        model: InferenceResolvedModel,
    ) -> None:
        options = configuration.engine_options
        if not isinstance(options, VllmEngineOptions) or not options.trust_remote_code:
            return
        review_sha = options.trust_remote_code_review_sha256
        if review_sha is None or self.trust_review_provider is None:
            raise InferenceModelUnavailable(
                "remote model code has no configured review authority"
            )
        review = self.trust_review_provider(review_sha)
        if not isinstance(review, Mapping) or set(review) != _TRUST_REVIEW_FIELDS:
            raise InferenceModelUnavailable("remote model code review is unavailable")
        binding = configuration.model_binding
        if not isinstance(binding, HuggingFaceSnapshotBinding):
            raise InferenceModelUnavailable(
                "remote-code review has no repository binding"
            )
        if (
            review.get("schema_version") != INFERENCE_TRUST_REVIEW_SCHEMA_VERSION
            or review.get("review_scope") != "huggingface_remote_model_code"
            or review.get("decision") != "approved"
            or review.get("repository_id") != binding.repository_id
            or review.get("revision") != binding.revision
            or review.get("model_content_identity_sha256")
            != model.content_identity_sha256
            or isinstance(review.get("approved_at_ns"), bool)
            or not isinstance(review.get("approved_at_ns"), int)
            or review["approved_at_ns"] < 1
            or not isinstance(review.get("reviewer_id"), str)
            or not review["reviewer_id"]
            or _digest(dict(review)) != review_sha
        ):
            raise InferenceModelUnavailable(
                "remote model code review differs from the exact local snapshot"
            )


__all__ = [
    "INFERENCE_TRUST_REVIEW_SCHEMA_VERSION",
    "InferenceModelResolutionError",
    "InferenceModelResolver",
    "InferenceModelUnavailable",
    "InferenceRuntimeResolver",
    "InferenceRuntimeUnavailable",
]
