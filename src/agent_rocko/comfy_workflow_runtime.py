"""Durable, headless ComfyUI workflows under Agent Rocko authority."""

from __future__ import annotations

from .comfy_placement import normalize_policy, apply_placement_plan

import hashlib
import json
import os
import re
import struct
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .comfy_output_ownership import bind_output_names, owned_output
from .comfy_input_media import (
    COMFY_INPUT_NODES, COMFY_INPUT_MEDIA, MAX_COMFY_INPUT_MEDIA_BYTES,
    MAX_COMFY_STAGED_INPUT_BYTES,
)
from .media_type_compatibility import same_verified_media_type
from .process_identity import observe_process_identity

from .comfy_api import (
    ComfyApiError,
    ComfyApiRequestError,
    ComfyInputArtifactBinding,
    ComfyPrivateApiClient,
    ComfyPrivateInstance,
    ComfyWorkflowAnalysis,
    ComfyWorkflowValidationError,
    MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES,
    MAX_COMFY_WORKFLOW_BYTES,
    MAX_COMFY_WORKFLOW_NODES,
    _project_comfy_model_requirements,
    _verify_media_signature,
    _prompt_ids,
    normalize_comfy_input_artifact_bindings,
    normalize_comfy_model_reference,
    search_comfy_model_catalog,
    search_comfy_node_catalog,
    validate_comfy_api_workflow,
)
from .comfy_symbolic_compiler import compile_comfy_symbolic_plan
from .comfy_bridge import bridge_workflow_nodes
from .creative_resource_leases import (
    CreativeResourceAdmissionRejected,
    CreativeResourceLeaseAuthority,
    CreativeResourceLeaseError,
    creative_activity_id,
    creative_resource_request,
)
from .job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    MAX_JOB_DOCUMENT_HISTORY_PAGE,
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentError,
    JobDocumentSnapshot,
)
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from .product_artifacts import (
    MAX_ARTIFACT_PARENTS,
    ProductArtifactConflict,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    PRODUCT_OPERATION_SCHEMA_VERSION,
    ProductError,
    ProductEvent,
    ProductEventPage,
    ProductJobSnapshot,
    ProductLifecycleStep,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
    normalize_product_idempotency_key,
)
from .product_operation_identity import ProductOperationIdentityConflict
from .resource_contracts import ResourceVector


COMFY_OPERATION_DOCUMENT_SCHEMA = "creator.comfy.operation"
COMFY_OPERATION_DOCUMENT_VERSION = 1
COMFY_SOURCE_AUTHORITY = "comfy.workflow"
MAX_COMFY_OPERATION_ID_BYTES = 192
MAX_COMFY_DISCOVERY_RESULTS = 20_000
MAX_COMFY_LIVE_PROJECTIONS = 20_000
MAX_COMFY_OUTPUTS_PER_OPERATION = 256
MAX_COMFY_INPUT_PNG_BYTES = MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB`\x82"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_PNG_BIT_DEPTHS = {
    0: frozenset({1, 2, 4, 8, 16}),
    2: frozenset({8, 16}),
    3: frozenset({1, 2, 4, 8}),
    4: frozenset({8, 16}),
    6: frozenset({8, 16}),
}
_PNG_TEXT_CHUNK_TYPES = frozenset({b"tEXt", b"zTXt", b"iTXt"})
_PNG_EMBEDDED_KEYS = {b"prompt": "prompt", b"workflow": "workflow"}
_PNG_EMBEDDED_VALUE_BYTES = MAX_COMFY_WORKFLOW_BYTES
_PNG_EMBEDDED_ENCODED_BYTES = MAX_COMFY_WORKFLOW_BYTES + (64 * 1024)
_PNG_EMBEDDED_SCAN_BYTES = (2 * _PNG_EMBEDDED_ENCODED_BYTES) + (64 * 1024)
_PNG_EMBEDDED_CHUNK_LIMIT = 4_096
_PNG_EMBEDDED_JSON_DEPTH = 64
_PNG_EMBEDDED_JSON_ITEMS = 250_000
_PNG_HASH_READ_BLOCK_BYTES = 64 * 1024
_TERMINAL_STATES = frozenset(
    {"completed", "failed", "cancelled", "indeterminate"}
)


class _OutputShapeCapture:
    """Capture fixed header/tail facts from the exact bytes accepted by a stream."""

    def __init__(self, stream: Any, check_active=lambda: None) -> None:
        self._stream = stream
        self._check_active = check_active
        self._header = bytearray()
        self._trailer = b""
        self.size_bytes = 0

    @property
    def header(self) -> bytes:
        return bytes(self._header)

    @property
    def trailer(self) -> bytes:
        return self._trailer

    def write(self, value: bytes) -> int:
        self._check_active()
        written = self._stream.write(value)
        if not isinstance(written, int) or written <= 0:
            return written
        accepted = value[:written]
        if len(self._header) < 33:
            self._header.extend(accepted[: 33 - len(self._header)])
        if len(accepted) >= len(_PNG_IEND):
            self._trailer = bytes(accepted[-len(_PNG_IEND) :])
        else:
            self._trailer = (self._trailer + accepted)[-len(_PNG_IEND) :]
        self.size_bytes += len(accepted)
        return written


def _png_shape_metadata(
    *, header: bytes, trailer: bytes, size_bytes: int
) -> dict[str, Any]:
    """Validate fixed PNG facts captured from the authoritative byte stream."""

    if (
        len(header) != 33
        or header[:8] != _PNG_SIGNATURE
        or struct.unpack(">I", header[8:12])[0] != 13
        or header[12:16] != b"IHDR"
    ):
        raise ComfyApiRequestError("Comfy PNG output has an invalid IHDR chunk")
    if size_bytes < 45 or trailer != _PNG_IEND:
        raise ComfyApiRequestError(
            "Comfy PNG output is missing its exact terminal IEND chunk"
        )

    width, height, bit_depth, color_type, compression, filtering, interlace = (
        struct.unpack(">IIBBBBB", header[16:29])
    )
    expected_crc = struct.unpack(">I", header[29:33])[0]
    actual_crc = zlib.crc32(header[12:29]) & 0xFFFFFFFF
    valid_bit_depths = _PNG_BIT_DEPTHS.get(color_type)
    if (
        not 0 < width <= 0x7FFFFFFF
        or not 0 < height <= 0x7FFFFFFF
        or valid_bit_depths is None
        or bit_depth not in valid_bit_depths
        or compression != 0
        or filtering != 0
        or interlace not in {0, 1}
        or expected_crc != actual_crc
    ):
        raise ComfyApiRequestError("Comfy PNG output has invalid IHDR fields")

    return {
        "dimensions": {"width": width, "height": height},
        "channels": _PNG_CHANNELS[color_type],
        "has_alpha_channel": color_type in {4, 6},
        "png_color_type": color_type,
    }


def _png_metadata_error(detail: str) -> ComfyApiRequestError:
    return ComfyApiRequestError(f"Comfy PNG embedded metadata {detail}")


def _bounded_zlib_decompress(payload: bytes) -> bytes:
    decompressor = zlib.decompressobj()
    try:
        value = decompressor.decompress(payload, _PNG_EMBEDDED_VALUE_BYTES + 1)
    except zlib.error as exc:
        raise _png_metadata_error("has invalid compressed content") from exc
    if len(value) > _PNG_EMBEDDED_VALUE_BYTES or decompressor.unconsumed_tail:
        raise _png_metadata_error("exceeds its decompressed byte limit")
    if (
        not decompressor.eof or decompressor.unused_data
    ):
        raise _png_metadata_error("has invalid or oversized compressed content")
    return value


def _recognized_png_text_key(data: bytes) -> str | None:
    separator = data.find(b"\x00")
    if separator < 0:
        if data in _PNG_EMBEDDED_KEYS:
            raise _png_metadata_error("has a malformed recognized text chunk")
        return None
    return _PNG_EMBEDDED_KEYS.get(data[:separator])


def _png_text_payload(chunk_type: bytes, data: bytes) -> bytes:
    separator = data.find(b"\x00")
    remainder = data[separator + 1 :]
    if chunk_type == b"tEXt":
        return remainder
    if chunk_type == b"zTXt":
        if not remainder or remainder[0] != 0:
            raise _png_metadata_error("uses unsupported zTXt compression")
        return _bounded_zlib_decompress(remainder[1:])
    if len(remainder) < 2:
        raise _png_metadata_error("has a malformed recognized iTXt chunk")
    compression_flag, compression_method = remainder[:2]
    if compression_flag not in {0, 1} or compression_method != 0:
        raise _png_metadata_error("uses unsupported iTXt compression")
    language_end = remainder.find(b"\x00", 2)
    if language_end < 0:
        raise _png_metadata_error("has a malformed recognized iTXt language tag")
    translated_end = remainder.find(b"\x00", language_end + 1)
    if translated_end < 0:
        raise _png_metadata_error("has a malformed recognized iTXt keyword")
    try:
        remainder[2:language_end].decode("ascii")
        remainder[language_end + 1 : translated_end].decode("utf-8")
    except UnicodeDecodeError:
        raise _png_metadata_error("uses an unsupported iTXt encoding") from None
    value = remainder[translated_end + 1 :]
    if compression_flag == 1:
        value = _bounded_zlib_decompress(value)
    return value


def _preflight_embedded_json_shape(text: str) -> tuple[int, int]:
    """Count valid-JSON values and depth without retaining lexical tokens."""

    containers: list[str] = []
    item_count = 0
    maximum_depth = 0
    index = 0
    length = len(text)

    def count_value() -> None:
        nonlocal item_count, maximum_depth
        depth = len(containers)
        if depth > _PNG_EMBEDDED_JSON_DEPTH:
            raise _png_metadata_error("exceeds its JSON depth limit")
        item_count += 1
        if item_count > _PNG_EMBEDDED_JSON_ITEMS:
            raise _png_metadata_error("exceeds its JSON item limit")
        maximum_depth = max(maximum_depth, depth)

    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in {"{", "["}:
            count_value()
            containers.append(char)
            index += 1
            continue
        if char in {"}", "]"}:
            if containers:
                containers.pop()
            index += 1
            continue
        if char == '"':
            index += 1
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == '"':
                    index += 1
                    break
                index += 1
            lookahead = index
            while lookahead < length and text[lookahead].isspace():
                lookahead += 1
            is_object_key = (
                bool(containers)
                and containers[-1] == "{"
                and lookahead < length
                and text[lookahead] == ":"
            )
            if not is_object_key:
                count_value()
            continue
        if char == "-" or char.isdigit():
            count_value()
            index += 1
            while index < length and not (
                text[index].isspace() or text[index] in {",", "]", "}"}
            ):
                index += 1
            continue
        matched_literal = False
        for literal in ("true", "false", "null"):
            if text.startswith(literal, index):
                count_value()
                index += len(literal)
                matched_literal = True
                break
        if not matched_literal:
            index += 1

    return item_count, maximum_depth


def _embedded_json_facts(payload: bytes) -> dict[str, Any]:
    if len(payload) > _PNG_EMBEDDED_VALUE_BYTES:
        raise _png_metadata_error("exceeds its JSON byte limit")

    def reject_constant(_value: str) -> None:
        raise ValueError("non-finite JSON constant")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON object key")
            result[key] = value
        return result

    try:
        text = payload.decode("utf-8")
        _preflight_embedded_json_shape(text)
        value = json.loads(
            text,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (RecursionError, UnicodeDecodeError, ValueError):
        raise _png_metadata_error("is not finite UTF-8 JSON") from None

    pending: list[tuple[Any, int]] = [(value, 0)]
    item_count = 0
    maximum_depth = 0
    while pending:
        current, depth = pending.pop()
        if depth > _PNG_EMBEDDED_JSON_DEPTH:
            raise _png_metadata_error("exceeds its JSON depth limit")
        item_count += 1
        if item_count > _PNG_EMBEDDED_JSON_ITEMS:
            raise _png_metadata_error("exceeds its JSON item limit")
        maximum_depth = max(maximum_depth, depth)
        if isinstance(current, dict):
            if len(current) > _PNG_EMBEDDED_JSON_ITEMS - item_count - len(pending):
                raise _png_metadata_error("exceeds its JSON item limit")
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            if len(current) > _PNG_EMBEDDED_JSON_ITEMS - item_count - len(pending):
                raise _png_metadata_error("exceeds its JSON item limit")
            pending.extend((item, depth + 1) for item in current)

    try:
        canonical = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError):
        raise _png_metadata_error("is not finite canonical JSON") from None
    if len(canonical) > _PNG_EMBEDDED_VALUE_BYTES:
        raise _png_metadata_error("exceeds its canonical JSON byte limit")
    return {
        "present": True,
        "json_valid": True,
        "canonical_sha256": hashlib.sha256(canonical).hexdigest(),
        "canonical_size_bytes": len(canonical),
        "json_item_count": item_count,
        "json_max_depth": maximum_depth,
    }


def _png_embedded_identity_metadata(
    path: Path,
    *,
    expected_size_bytes: int,
    expected_sha256: str,
) -> dict[str, Any]:
    """Read bounded identity facts without extracting raw JSON into results."""

    facts: dict[str, dict[str, Any]] = {}
    digest = hashlib.sha256()
    observed_size_bytes = 0
    try:
        with path.open("rb") as stream:
            def read_exact(count: int, *, detail: str, capture: bool) -> bytes:
                nonlocal observed_size_bytes
                remaining = count
                captured: list[bytes] | None = [] if capture else None
                while remaining:
                    block = stream.read(min(remaining, _PNG_HASH_READ_BLOCK_BYTES))
                    if not block:
                        raise _png_metadata_error(detail)
                    digest.update(block)
                    observed_size_bytes += len(block)
                    remaining -= len(block)
                    if captured is not None:
                        captured.append(block)
                return b"" if captured is None else b"".join(captured)

            signature = read_exact(
                len(_PNG_SIGNATURE),
                detail="has a truncated PNG signature",
                capture=True,
            )
            if signature != _PNG_SIGNATURE:
                raise _png_metadata_error("has an invalid PNG signature")
            chunk_count = 0
            parsed_iend = False
            while observed_size_bytes < expected_size_bytes:
                chunk_start = observed_size_bytes
                if chunk_start + 8 > expected_size_bytes:
                    raise _png_metadata_error("has a truncated chunk header")
                chunk_count += 1
                if chunk_count > _PNG_EMBEDDED_CHUNK_LIMIT:
                    raise _png_metadata_error("exceeds its chunk count limit")
                header = read_exact(
                    8,
                    detail="has a truncated chunk header",
                    capture=True,
                )
                length = struct.unpack(">I", header[:4])[0]
                chunk_type = header[4:]
                chunk_size = length + 12
                if chunk_size > expected_size_bytes - chunk_start:
                    raise _png_metadata_error("has a truncated chunk")

                if chunk_type == b"IEND":
                    if length != 0:
                        raise _png_metadata_error("has an invalid terminal IEND")
                    stored_crc_bytes = read_exact(
                        4,
                        detail="has a truncated chunk checksum",
                        capture=True,
                    )
                    if header + stored_crc_bytes != _PNG_IEND:
                        raise _png_metadata_error("has an invalid terminal IEND")
                    if observed_size_bytes != expected_size_bytes or stream.read(1):
                        raise _png_metadata_error("has a nonterminal IEND chunk")
                    parsed_iend = True
                    break

                if chunk_type not in _PNG_TEXT_CHUNK_TYPES:
                    read_exact(
                        length,
                        detail="has a truncated chunk",
                        capture=False,
                    )
                    read_exact(
                        4,
                        detail="has a truncated chunk checksum",
                        capture=False,
                    )
                    continue

                chunk_within_scan = (
                    chunk_start + chunk_size <= _PNG_EMBEDDED_SCAN_BYTES
                )
                available_prefix = 0
                if chunk_start < _PNG_EMBEDDED_SCAN_BYTES:
                    available_prefix = min(
                        length,
                        80,
                        max(0, _PNG_EMBEDDED_SCAN_BYTES - chunk_start - 8),
                    )
                prefix = read_exact(
                    available_prefix,
                    detail="has a truncated text chunk",
                    capture=True,
                )
                separator = prefix.find(b"\x00")
                key = (
                    _PNG_EMBEDDED_KEYS.get(prefix[:separator])
                    if separator >= 0
                    else None
                )
                prefix_is_complete = available_prefix == length
                if key is None and prefix_is_complete:
                    key = _recognized_png_text_key(prefix)

                capture_remainder = (
                    key is not None
                    and chunk_within_scan
                    and length <= _PNG_EMBEDDED_ENCODED_BYTES
                )
                remainder = read_exact(
                    length - available_prefix,
                    detail="has a truncated text chunk",
                    capture=capture_remainder,
                )
                stored_crc_bytes = read_exact(
                    4,
                    detail="has a truncated chunk checksum",
                    capture=key is not None,
                )
                if key is None:
                    continue
                if not chunk_within_scan:
                    raise _png_metadata_error("exceeds its encoded scan limit")
                if length > _PNG_EMBEDDED_ENCODED_BYTES:
                    raise _png_metadata_error("exceeds its encoded byte limit")
                data = prefix + remainder
                stored_crc = struct.unpack(">I", stored_crc_bytes)[0]
                actual_crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
                if stored_crc != actual_crc:
                    raise _png_metadata_error("has an invalid recognized chunk CRC")
                if key in facts:
                    raise _png_metadata_error("contains a duplicate recognized key")
                payload = _png_text_payload(chunk_type, data)
                facts[key] = _embedded_json_facts(payload)
            if not parsed_iend:
                raise _png_metadata_error("is missing an actual terminal IEND chunk")
    except OSError as exc:
        raise _png_metadata_error("could not be read from staged output") from exc
    if (
        observed_size_bytes != expected_size_bytes
        or digest.hexdigest() != expected_sha256
    ):
        raise _png_metadata_error("does not match its exact stream receipt")
    if not facts:
        return {}
    return {"embedded_comfy_png": facts}


def _rollback_comfy_output_publication(
    artifact_store: ProductArtifactStore,
    created_references: Sequence[tuple[str, str]],
    created_artifact_ids: Sequence[str],
) -> None:
    """Remove only output state created by one incomplete Comfy completion."""

    for reference_id, artifact_id in reversed(created_references):
        artifact_store.remove_reference(
            reference_id,
            expected_artifact_id=artifact_id,
        )
    for artifact_id in reversed(created_artifact_ids):
        artifact_store.delete(
            artifact_id,
            confirmation=f"delete:{artifact_id}",
        )


_COMFY_DOCUMENT_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "job_id",
        "owner_id",
        "idempotency_key",
        "instance_id",
        "worker_id",
        "worker_generation",
        "workflow_sha256",
        "state",
        "phase",
        "attempt",
        "prompt_id",
        "client_id",
        "progress_truth",
        "progress_fraction",
        "cancellation_truth",
        "cleanup_truth",
        "resource_request",
        "artifact_ids",
        "donor_provenance",
        "failure",
        "final_receipt",
        "lifecycle",
    }
)
_COMFY_STATES = frozenset(
    {
        "pending",
        "admitted",
        "running",
        "verifying",
        "reviewing",
        "cancel_requested",
        "completed",
        "failed",
        "cancelled",
        "indeterminate",
    }
)
_TRUTH_STATES = frozenset({"known", "unknown", "indeterminate", "not_applicable"})
_STEP_STATES = frozenset(
    {"pending", "in_progress", "completed", "failed", "not_applicable", "unknown"}
)
_HEX = frozenset("0123456789abcdef")


class _OperationFencePool:
    """Exact per-operation locks retained only while callers use or await them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[threading.Lock, int]] = {}

    @contextmanager
    def hold(self, operation_id: str, *, blocking: bool = True) -> Iterator[None]:
        with self._lock:
            entry = self._entries.get(operation_id)
            if entry is None:
                operation_lock = threading.Lock()
                references = 1
            else:
                operation_lock, references = entry
                references += 1
            self._entries[operation_id] = (operation_lock, references)
        acquired = False
        try:
            acquired = operation_lock.acquire(blocking=blocking)
            if not acquired:
                raise BlockingIOError("Comfy operation is already being observed")
            yield
        finally:
            if acquired:
                operation_lock.release()
            with self._lock:
                current_lock, current_references = self._entries[operation_id]
                if current_lock is not operation_lock:
                    raise RuntimeError("Comfy operation fence identity changed")
                if current_references == 1:
                    del self._entries[operation_id]
                else:
                    self._entries[operation_id] = (
                        operation_lock,
                        current_references - 1,
                    )


_SUBMISSION_FENCES = _OperationFencePool()


class ComfyWorkflowRuntimeError(RuntimeError):
    """Base error for the durable Comfy workflow authority."""


class ComfyWorkflowConflict(ComfyWorkflowRuntimeError):
    """A command conflicts with durable workflow state."""


class _ComfyDocumentOutcomeUnknown(ComfyWorkflowRuntimeError):
    """An exact durable write could not be confirmed or disproved."""


def _save_exact_comfy_document(
    store: DurableJobDocumentStore,
    document_id: str,
    document: Mapping[str, Any],
    *,
    expected_revision: int,
    command_id: str,
    changed_at_ns: int,
) -> JobDocumentSnapshot:
    """Resolve one lost save response with one idempotent replay and exact read."""

    def save() -> JobDocumentSnapshot:
        return store.save(
            document_id,
            document,
            expected_revision=expected_revision,
            command_id=command_id,
            changed_at_ns=changed_at_ns,
        )

    try:
        return save()
    except BaseException as first_error:
        try:
            return save()
        except BaseException:
            try:
                observed = store.load(document_id)
            except BaseException as inspection_error:
                unknown = _ComfyDocumentOutcomeUnknown(
                    "Comfy durable write outcome is unknown; retained output state"
                )
                unknown.add_note(
                    f"durable inspection also failed: {type(inspection_error).__name__}"
                )
                raise unknown from first_error
            if (
                observed.revision == expected_revision + 1
                and observed.document == document
            ):
                return observed
            if observed.revision == expected_revision:
                raise first_error
            raise _ComfyDocumentOutcomeUnknown(
                "Comfy durable write outcome conflicts with later state; "
                "retained output state"
            ) from first_error


class ComfyInstanceProvider(Protocol):
    """Projects ready private instances without owning their lifecycle."""

    def instances(self) -> tuple[ComfyPrivateInstance, ...]: ...

    def resolve(self, instance_id: str | None = None) -> ComfyPrivateInstance: ...


class ComfyInputStagingAuthority(Protocol):
    """Narrow filesystem authority owned by the existing Comfy supervisor."""

    def relative_input_name(self, operation_id: str, sha256: str, *, suffix: str = ".png") -> str: ...

    def stage_input(
        self,
        *,
        instance_id: str,
        generation: int,
        operation_id: str,
        sha256: str,
        size_bytes: int,
        chunks: Iterator[bytes],
        suffix: str = ".png",
    ) -> tuple[str, bool]: ...

    def cleanup_inputs(
        self,
        *,
        instance_id: str,
        generation: int,
        operation_id: str,
        sha256_values: Sequence[str],
    ) -> None: ...


@dataclass(frozen=True)
class _RecordedComfyPrivateInstance(ComfyPrivateInstance):
    # Internal collection fence; public endpoint serialization stays unchanged.
    process_pid: int = 0
    process_start_token: str = ""


class PrivateWorkerComfyInstanceProvider:
    """Comfy endpoints and operation-held recovery proof over H1 truth."""

    def __init__(self, lifecycle: PrivateWorkerLifecycleAuthority) -> None:
        if not isinstance(lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("lifecycle must be PrivateWorkerLifecycleAuthority")
        self.lifecycle = lifecycle

    def retain_operation_generation(self, operation_id, instance):
        from .private_worker_lifecycle import PrivateWorkerConflict
        try:
            self.lifecycle.retain_generation(self._generation_reference(operation_id), instance.worker_id,
                                             expected_generation=instance.generation)
        except PrivateWorkerConflict as exc:
            message = str(exc)
            if message == "unresolved worker-generation reference limit reached":
                message += (". Collect completed Comfy outputs or recover stopped operations in Operations "
                            "before submitting another job. Uncollected output keeps its recovery proof; "
                            "stopping a worker alone does not collect it.")
            raise ComfyWorkflowConflict(message) from exc

    def release_operation_generation(self, operation_id):
        self.lifecycle.release_generation(self._generation_reference(operation_id))

    @staticmethod
    def _generation_reference(operation_id):
        return "comfy:" + hashlib.sha256(operation_id.encode("utf-8")).hexdigest()

    def instances(self) -> tuple[ComfyPrivateInstance, ...]:
        projected = []
        for worker in self.lifecycle.list(include_terminal=False):
            if (
                worker.definition.capability_id != "comfy.workflows"
                or worker.state not in {"ready", "loaded", "busy"}
                or worker.process is None
            ):
                continue
            projected.append(
                ComfyPrivateInstance(
                    instance_id=worker.worker_id,
                    worker_id=worker.worker_id,
                    host=worker.definition.host,
                    port=worker.definition.port,
                    generation=worker.generation,
                    dedicated=True,
                )
            )
        return tuple(sorted(projected, key=lambda item: item.instance_id))

    def resolve(self, instance_id: str | None = None) -> ComfyPrivateInstance:
        ready = self.instances()
        if instance_id is None:
            if len(ready) != 1:
                raise ComfyWorkflowConflict(
                    "instance_id is required unless exactly one ComfyUI instance is ready"
                )
            return ready[0]
        matches = [item for item in ready if item.instance_id == instance_id]
        if not matches:
            raise ComfyWorkflowConflict("ComfyUI instance is not ready")
        return matches[0]

    def resolve_recorded(self, instance_id: str, *, expected_generation: int) -> ComfyPrivateInstance:
        """Observe/collect an accepted prompt from its exact registered process."""
        worker = self.lifecycle.get(instance_id)
        if (worker is None or worker.definition.capability_id != "comfy.workflows"
                or worker.generation != expected_generation or worker.process is None
                or not (worker.state in {"ready", "loaded", "busy"}
                    or (worker.state == "degraded" and worker.failure_code in
                        {"worker.readiness_lost", "worker.listener_lease_lost"}))):
            raise ComfyWorkflowConflict("The recorded ComfyUI process is not available for collection")
        active = self.lifecycle.containment.active(component_id=worker.definition.component_id)
        process = worker.process
        if (len(active) != 1 or active[0].pid != process.pid
                or active[0].process_start_token != process.process_start_token):
            raise ComfyWorkflowConflict("The recorded ComfyUI process identity changed")
        observed = observe_process_identity(process.pid, observed_at_ns=max(time.time_ns(), 1), require_live=True)
        if observed.state != "running" or observed.process_start_token != process.process_start_token:
            raise ComfyWorkflowConflict("The recorded ComfyUI process is no longer live")
        return _RecordedComfyPrivateInstance(worker.worker_id, worker.worker_id,
            worker.definition.host, worker.definition.port, worker.generation,
            process_pid=process.pid, process_start_token=process.process_start_token)


    def confirmed_recorded_stop(self, instance_id: str, *, expected_generation: int) -> ComfyPrivateInstance | None:
        """Use exact stopped-incarnation proof; arbitrary replacement is uncertain."""
        current = self.lifecycle.get(instance_id)
        if current is None or current.definition.capability_id != "comfy.workflows":
            return None

        def facts(value):
            process = value.process
            return (value.worker_id, value.generation, value.state, getattr(value, "cleanup_verified", None),
                    value.definition.capability_id, value.definition.component_id,
                    value.definition.host, value.definition.port,
                    None if process is None else (process.pid, process.process_start_token),
                    getattr(value, "updated_at_ns", None))

        before = facts(current)
        successor = current.generation > expected_generation
        worker = (self.lifecycle.confirmed_retired_generation(instance_id, expected_generation=expected_generation)
                  if successor else current)
        if (worker is None or worker.worker_id != instance_id or worker.generation != expected_generation
                or worker.definition.capability_id != "comfy.workflows" or worker.state != "stopped"
                or worker.cleanup_verified is not True):
            return None

        def old_survives():
            active = self.lifecycle.containment.active(component_id=worker.definition.component_id)
            if not successor:
                return bool(active)
            # A successor can legitimately own live records; never stop or release them.
            return worker.process is not None and any(
                item.pid == worker.process.pid and item.process_start_token == worker.process.process_start_token
                for item in active)

        if old_survives():
            return None
        if worker.process is not None:
            observed = observe_process_identity(worker.process.pid, observed_at_ns=max(time.time_ns(), 1), require_live=True)
            token = getattr(observed, "process_start_token", None)
            reused = (observed.state == "running" and type(token) is str and bool(token)
                      and token != worker.process.process_start_token)
            if observed.state != "absent" and not reused:
                return None
        after = self.lifecycle.get(instance_id)
        if after is None or facts(after) != before or old_survives():
            return None
        return ComfyPrivateInstance(worker.worker_id, worker.worker_id,
                                    worker.definition.host, worker.definition.port, expected_generation)

def _identifier(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _strict_positive_integer(value: Any, field: str, *, allow_zero: bool = False) -> int:
    minimum = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        qualifier = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{field} must be a {qualifier} integer")
    return value


def _strict_sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(
        character not in _HEX for character in value
    ):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _input_reference_id(
    operation_id: str, binding: ComfyInputArtifactBinding
) -> str:
    value = (
        f"{operation_id}\0{binding.node_id}\0{binding.input_name}\0"
        f"{binding.artifact_id}"
    )
    return "comfy-input-ref-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _input_request_sha256(
    workflow_sha256: str, bindings: Sequence[ComfyInputArtifactBinding], placement_policy=None
) -> str:
    if not bindings and placement_policy is None:
        return workflow_sha256
    payload = json.dumps(
        {
            "workflow_sha256": workflow_sha256,
            "input_artifacts": [binding.as_dict() for binding in bindings],
            **({"placement_policy": placement_policy} if placement_policy is not None else {}),
        },
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _document_input_artifacts(document: Mapping[str, Any]) -> tuple[dict[str, str], ...]:
    provenance = document.get("donor_provenance")
    if not isinstance(provenance, Mapping):
        raise ValueError("donor_provenance must be an object")
    raw_bindings = provenance.get("input_artifacts", ())
    if (
        not isinstance(raw_bindings, Sequence)
        or isinstance(raw_bindings, (str, bytes, bytearray))
        or len(raw_bindings) > MAX_COMFY_WORKFLOW_NODES
    ):
        raise ValueError("stored Comfy input artifacts are invalid")
    result: list[dict[str, str]] = []
    selectors: set[tuple[str, str]] = set()
    for raw in raw_bindings:
        if not isinstance(raw, Mapping) or set(raw) != {
            "artifact_id",
            "node_id",
            "input_name",
            "reference_id",
        }:
            raise ValueError("stored Comfy input artifact fields are invalid")
        binding = ComfyInputArtifactBinding(
            artifact_id=raw["artifact_id"],
            node_id=raw["node_id"],
            input_name=raw["input_name"],
        )
        selector = (binding.node_id, binding.input_name)
        if selector in selectors:
            raise ValueError("stored Comfy input selectors are duplicated")
        selectors.add(selector)
        reference_id = _identifier(raw["reference_id"], "reference_id")
        if reference_id != _input_reference_id(document["operation_id"], binding):
            raise ValueError("stored Comfy input reference identity is invalid")
        result.append({**binding.as_dict(), "reference_id": reference_id})
    if result != sorted(
        result,
        key=lambda item: (item["node_id"], item["input_name"], item["artifact_id"]),
    ):
        raise ValueError("stored Comfy input artifacts are not canonically ordered")
    return tuple(result)


def _stored_request_sha256(document: Mapping[str, Any]) -> str:
    provenance = document["donor_provenance"]
    value = provenance.get("request_sha256", document["workflow_sha256"])
    return _strict_sha256(value, "request_sha256")


def _validate_failure(value: Any, operation_id: str) -> ProductError | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {
        "code",
        "message",
        "retryable",
        "truth_state",
    }:
        raise ValueError("failure must be null or the exact failure object")
    if not isinstance(value["code"], str):
        raise TypeError("failure code must be text")
    if not isinstance(value["message"], str):
        raise TypeError("failure message must be text")
    if not isinstance(value["retryable"], bool):
        raise TypeError("failure retryable must be boolean")
    if not isinstance(value["truth_state"], str):
        raise TypeError("failure truth_state must be text")
    return ProductError(
        code=value["code"],
        message=value["message"],
        retryable=value["retryable"],
        truth_state=value["truth_state"],
        context_id=operation_id,
    )


def _validate_lifecycle(value: Any) -> tuple[ProductLifecycleStep, ...]:
    if not isinstance(value, Mapping) or set(value) != set(PRODUCT_LIFECYCLE_PHASES):
        raise ValueError("lifecycle must contain exactly the canonical phases")
    steps = []
    for phase in PRODUCT_LIFECYCLE_PHASES:
        raw = value[phase]
        if not isinstance(raw, Mapping) or set(raw) != {
            "state",
            "observed_at_ns",
            "reason_code",
        }:
            raise ValueError("lifecycle step has an invalid shape")
        state = raw["state"]
        observed_at_ns = raw["observed_at_ns"]
        reason_code = raw["reason_code"]
        if not isinstance(state, str) or state not in _STEP_STATES:
            raise ValueError("lifecycle step state is invalid")
        if observed_at_ns is not None:
            _strict_positive_integer(observed_at_ns, "lifecycle observed_at_ns")
        if reason_code is not None and not isinstance(reason_code, str):
            raise TypeError("lifecycle reason_code must be text or null")
        steps.append(ProductLifecycleStep(phase, state, observed_at_ns, reason_code))
    return tuple(steps)


def _validate_comfy_document(
    snapshot: JobDocumentSnapshot,
) -> tuple[
    Mapping[str, Any],
    ProductError | None,
    tuple[ProductLifecycleStep, ...],
]:
    """Validate version-one durable truth without permissive scalar coercion."""

    try:
        operation_id = _stored_comfy_operation_id(snapshot)
        document = snapshot.document
        if set(document) != _COMFY_DOCUMENT_FIELDS:
            raise ValueError("document fields do not match schema version one")
        schema_version = document["schema_version"]
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version != COMFY_OPERATION_DOCUMENT_VERSION
        ):
            raise ValueError("schema_version is unsupported")
        _identifier(document["operation_id"], "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES)
        job_id = _identifier(document["job_id"], "job_id")
        if job_id != f"comfy:{operation_id}":
            raise ValueError("job_id does not match operation_id")
        _identifier(document["owner_id"], "owner_id")
        normalize_product_idempotency_key(document["idempotency_key"])
        _identifier(document["instance_id"], "instance_id")
        _identifier(document["worker_id"], "worker_id")
        _strict_positive_integer(document["worker_generation"], "worker_generation")
        _strict_sha256(document["workflow_sha256"], "workflow_sha256")
        state = document["state"]
        if not isinstance(state, str) or state not in _COMFY_STATES:
            raise ValueError("state is unsupported")
        phase = document["phase"]
        if not isinstance(phase, str) or phase not in PRODUCT_LIFECYCLE_PHASES:
            raise ValueError("phase is unsupported")
        _strict_positive_integer(document["attempt"], "attempt", allow_zero=True)
        prompt_id = document["prompt_id"]
        if prompt_id is not None:
            _identifier(prompt_id, "prompt_id")
        _identifier(document["client_id"], "client_id")
        for field in ("progress_truth", "cancellation_truth", "cleanup_truth"):
            field_value = document[field]
            if not isinstance(field_value, str) or field_value not in _TRUTH_STATES:
                raise ValueError(f"{field} is unsupported")
        progress = document["progress_fraction"]
        if progress is not None and (
            isinstance(progress, bool)
            or not isinstance(progress, (int, float))
            or not 0.0 <= progress <= 1.0
        ):
            raise ValueError("progress_fraction must be a finite unit fraction or null")
        if (progress is None) == (document["progress_truth"] == "known"):
            raise ValueError("progress value and truth state are inconsistent")
        for field in ("resource_request", "donor_provenance"):
            if not isinstance(document[field], Mapping):
                raise TypeError(f"{field} must be an object")
        _document_input_artifacts(document)
        _stored_request_sha256(document)
        for field in ("source_workflow_sha256", "submitted_workflow_sha256", "symbolic_request_sha256"):
            value = document["donor_provenance"].get(field)
            if value is not None:
                _strict_sha256(value, field)
        artifact_ids = document["artifact_ids"]
        if not isinstance(artifact_ids, list) or len(artifact_ids) != len(
            set(artifact_ids)
        ):
            raise ValueError("artifact_ids must be a unique array")
        for artifact_id in artifact_ids:
            if not isinstance(artifact_id, str) or not artifact_id.startswith("sha256:"):
                raise ValueError("artifact_id is invalid")
            _strict_sha256(artifact_id[7:], "artifact_id digest")
        final_receipt = document["final_receipt"]
        if final_receipt is not None and not isinstance(final_receipt, Mapping):
            raise TypeError("final_receipt must be an object or null")
        failure = _validate_failure(document["failure"], operation_id)
        lifecycle = _validate_lifecycle(document["lifecycle"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ComfyWorkflowRuntimeError(
            "stored Comfy operation document is malformed"
        ) from exc
    return document, failure, lifecycle


def _stored_comfy_operation_id(snapshot: JobDocumentSnapshot) -> str:
    if (
        snapshot.document_schema != COMFY_OPERATION_DOCUMENT_SCHEMA
        or snapshot.document_schema_version != COMFY_OPERATION_DOCUMENT_VERSION
    ):
        raise ComfyWorkflowRuntimeError(
            "stored Comfy operation has an unsupported document schema"
        )
    try:
        operation_id = _identifier(
            snapshot.document.get("operation_id"),
            "operation_id",
            maximum=MAX_COMFY_OPERATION_ID_BYTES,
        )
    except ValueError as exc:
        raise ComfyWorkflowRuntimeError(
            "stored Comfy operation has an invalid operation_id"
        ) from exc
    if snapshot.document_id != operation_id:
        raise ComfyWorkflowRuntimeError(
            "stored Comfy document_id and operation_id do not match"
        )
    return operation_id


def _now_after(prior: int = 0) -> int:
    return max(time.time_ns(), prior + 1, 1)


def _phase_document() -> dict[str, dict[str, Any]]:
    return {
        phase: {"state": "pending", "observed_at_ns": None, "reason_code": None}
        for phase in PRODUCT_LIFECYCLE_PHASES
    }


def _set_phase(
    document: dict[str, Any],
    phase: str,
    state: str,
    observed_at_ns: int,
    reason_code: str | None = None,
) -> None:
    document["lifecycle"][phase] = {
        "state": state,
        "observed_at_ns": observed_at_ns,
        "reason_code": reason_code,
    }


def _clone(value: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(item, Mapping):
            result[key] = _clone(item)
        elif isinstance(item, list):
            result[key] = [
                _clone(child) if isinstance(child, Mapping) else child for child in item
            ]
        else:
            result[key] = item
    return result


def _qualify_input_png(
    artifact_store: ProductArtifactStore, artifact_id: str, *, verified=None
) -> Any:
    manifest, path = verified if verified is not None else artifact_store.resolve_verified_path(artifact_id)
    if manifest.media_type != "image/png":
        raise ComfyWorkflowConflict("Comfy input artifact must be image/png")
    if manifest.size_bytes > MAX_COMFY_INPUT_PNG_BYTES:
        raise ComfyWorkflowConflict("Comfy input PNG exceeds its byte limit")
    try:
        with path.open("rb") as stream:
            header = stream.read(33)
            stream.seek(-len(_PNG_IEND), os.SEEK_END)
            trailer = stream.read(len(_PNG_IEND))
    except OSError as exc:
        raise ComfyWorkflowConflict("Comfy input PNG could not be read") from exc
    _png_shape_metadata(
        header=header,
        trailer=trailer,
        size_bytes=manifest.size_bytes,
    )
    _png_embedded_identity_metadata(
        path,
        expected_size_bytes=manifest.size_bytes,
        expected_sha256=manifest.sha256,
    )
    return manifest


def _qualify_input_media(artifact_store: ProductArtifactStore, artifact_id: str) -> Any:
    manifest, path = artifact_store.resolve_verified_path(artifact_id)
    if manifest.media_type == "image/png":
        return _qualify_input_png(artifact_store, artifact_id, verified=(manifest, path))
    if manifest.media_type not in COMFY_INPUT_MEDIA:
        raise ComfyWorkflowConflict("Comfy input media type is unsupported")
    if manifest.size_bytes > MAX_COMFY_INPUT_MEDIA_BYTES:
        raise ComfyWorkflowConflict("Comfy input media exceeds its byte limit")
    try:
        with path.open("rb") as stream:
            _verify_media_signature(stream.read(16), manifest.media_type)
    except (OSError, ValueError) as exc:
        raise ComfyWorkflowConflict("Comfy input signature does not match its media type") from exc
    # The loader performs decoding. This verifies bytes/type, not codec validity.
    return manifest


def _input_suffix_options(manifest):
    suffix = COMFY_INPUT_MEDIA[manifest.media_type][0]
    return {} if suffix == ".png" else {"suffix": suffix}


def _bind_input_workflow(
    workflow: Mapping[str, Any],
    bindings: Sequence[ComfyInputArtifactBinding],
    relative_names: Mapping[str, str],
) -> dict[str, Any]:
    result = _clone(workflow)
    for binding in bindings:
        node = result.get(binding.node_id)
        if (not isinstance(node, dict) or node.get("class_type") not in COMFY_INPUT_NODES
                or binding.input_name != COMFY_INPUT_NODES[node["class_type"]][0]):
            raise ComfyWorkflowValidationError(
                "Comfy input artifact graph target changed during binding"
            )
        inputs = node.get("inputs")
        if not isinstance(inputs, dict) or binding.input_name not in inputs:
            raise ComfyWorkflowValidationError(
                "Comfy input artifact graph target changed during binding"
            )
        relative_name = relative_names.get(binding.artifact_id)
        if not isinstance(relative_name, str):
            raise ComfyWorkflowRuntimeError("Comfy input stage name is missing")
        inputs[binding.input_name] = relative_name
    return result


def _progress_fraction(value: Any) -> float | None:
    pending = [value]
    visited = 0
    while pending:
        current = pending.pop()
        visited += 1
        if visited > 250_000:
            return None
        if isinstance(current, Mapping):
            fraction = current.get("progress_fraction")
            if isinstance(fraction, (int, float)) and not isinstance(fraction, bool):
                if 0 <= float(fraction) <= 1:
                    return float(fraction)
            progress = current.get("progress")
            maximum = current.get("max")
            if (
                isinstance(progress, (int, float))
                and not isinstance(progress, bool)
                and isinstance(maximum, (int, float))
                and not isinstance(maximum, bool)
                and maximum > 0
                and 0 <= progress <= maximum
            ):
                return float(progress) / float(maximum)
            pending.extend(current.values())
        elif isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            pending.extend(current)
    return None


def _history_failure_message(record: Mapping[str, Any]) -> str:
    """Expose the failing graph node/type without private tracebacks or inputs."""
    status = record.get("status")
    messages = status.get("messages") if isinstance(status, Mapping) else None
    if isinstance(messages, list):
        for entry in reversed(messages[-128:]):
            if (not isinstance(entry, (list, tuple)) or len(entry) != 2
                    or entry[0] not in ("execution_error", "execution_interrupted")
                    or not isinstance(entry[1], Mapping)):
                continue
            node_id = entry[1].get("node_id")
            node_type = entry[1].get("node_type")
            error_type = entry[1].get("exception_type")
            if not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value)
                       for value in (node_id, node_type, error_type)):
                continue
            # These exact messages are owned by Omni's route wrappers. Give
            # useful recovery guidance without exposing arbitrary extension
            # exception text, model paths, inputs or private tracebacks.
            route_nodes = {"OmniRouteModel", "OmniRouteCLIP", "OmniRouteVAE", "OmniRouteAudioEncoder"}
            safe_reload_errors = {
                "This model cannot be safely reloaded on the requested GPU",
                "This Comfy loader does not expose safe multi-GPU reload support",
                "Stock Comfy routing requires a fresh, unpatched CPU-offloaded CLIP or VAE",
                "This loader cannot create a safe CPU-routed clone",
                "This audio encoder cannot be safely routed to another GPU",
                "Stock Comfy routing could not create independent component weights",
                "Stock Comfy loader ignored independent component weights",
            }
            message = entry[1].get("exception_message")
            if (node_type in route_nodes and error_type == "RuntimeError"
                    and isinstance(message, str) and len(message) <= 256
                    and message.strip() in safe_reload_errors):
                return (f"ComfyUI failed at node {node_id} ({node_type}): {error_type}. "
                        "The component could not be safely reloaded onto the selected device. "
                        "Choose a supported component placement or compatible loader; "
                        "do not repeat the unchanged graph. See the instance log for details.")
            return f"ComfyUI failed at node {node_id} ({node_type}): {error_type}. See the instance log for details."
    return "ComfyUI reported execution failure"


def _history_terminal(record: Mapping[str, Any]) -> tuple[bool, str | None]:
    status = record.get("status")
    if isinstance(status, Mapping):
        status_text = str(status.get("status_str") or "").casefold()
        if status_text in {"error", "failed"}:
            return True, "comfy.execution_failed"
        messages = status.get("messages")
        if isinstance(messages, Sequence) and any(
            isinstance(item, Sequence)
            and item
            and str(item[0]).casefold() in {"execution_error", "execution_interrupted"}
            for item in messages
        ):
            return True, "comfy.execution_failed"
        if status.get("completed") is True:
            return True, None
    if isinstance(record.get("outputs"), Mapping):
        return True, None
    return False, None


def _history_interrupted(record: Mapping[str, Any]) -> bool:
    status = record.get("status")
    messages = status.get("messages") if isinstance(status, Mapping) else None
    if not isinstance(messages, Sequence):
        return False
    kinds = {str(item[0]).casefold() for item in messages
             if isinstance(item, Sequence) and item}
    return "execution_interrupted" in kinds and "execution_error" not in kinds


class ComfyWorkflowOperationSource:
    """Normalized H3 projection over one durable Comfy operation document."""

    def __init__(
        self,
        store: DurableJobDocumentStore,
        operation_id: str,
        *,
        is_live: Callable[[JobDocumentSnapshot], bool] | None = None,
    ) -> None:
        if not isinstance(store, DurableJobDocumentStore):
            raise TypeError("store must be DurableJobDocumentStore")
        if is_live is not None and not callable(is_live):
            raise TypeError("is_live must be callable or null")
        self.store = store
        self.operation_id = _identifier(
            operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES
        )
        self._is_live = is_live
        self.source_authority = COMFY_SOURCE_AUTHORITY
        self.source_locator = self.operation_id

    def snapshot(self) -> ProductOperationSnapshot | None:
        try:
            snapshot = self.store.load(self.operation_id)
        except KeyError:
            return None
        if _stored_comfy_operation_id(snapshot) != self.operation_id:
            raise ComfyWorkflowRuntimeError(
                "stored Comfy operation does not match the requested source"
            )
        return self._project(
            snapshot,
            live=self._is_live(snapshot) if self._is_live is not None else False,
        )

    @staticmethod
    def _project(
        snapshot: JobDocumentSnapshot, *, live: bool = False
    ) -> ProductOperationSnapshot:
        document, failure, lifecycle = _validate_comfy_document(snapshot)
        durable_state = document["state"]
        liveness_unconfirmed = durable_state not in _TERMINAL_STATES and not live
        if liveness_unconfirmed:
            failure = ProductError(
                code="comfy.process_liveness_unconfirmed",
                message=(
                    "The durable Comfy operation has not been reconciled by this "
                    "runtime process"
                ),
                retryable=False,
                truth_state="indeterminate",
                context_id=document["operation_id"],
            )
        progress_fraction = (
            None if liveness_unconfirmed else document["progress_fraction"]
        )
        progress_truth = (
            "indeterminate" if liveness_unconfirmed else document["progress_truth"]
        )
        job_state = "indeterminate" if liveness_unconfirmed else durable_state
        operation_state = {
            "pending": "queued",
            "admitted": "active",
            "running": "active",
            "verifying": "active",
            "reviewing": "active",
            "cancel_requested": "cancel_requested",
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
            "indeterminate": "indeterminate",
        }[job_state]
        job = ProductJobSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            job_id=document["job_id"],
            operation_id=document["operation_id"],
            owner_id=document["owner_id"],
            source_authority=COMFY_SOURCE_AUTHORITY,
            source_revision=snapshot.revision,
            state=job_state,
            phase=document["phase"],
            attempt=document["attempt"],
            progress_truth=progress_truth,
            progress_fraction=progress_fraction,
            timeout_truth="unknown",
            cancellation_truth=document["cancellation_truth"],
            cleanup_truth=document["cleanup_truth"],
            resource_request=document["resource_request"],
            output_artifact_ids=tuple(document["artifact_ids"]),
            donor_provenance=document["donor_provenance"],
            failure=failure,
            updated_at_ns=snapshot.updated_at_ns,
        )
        return ProductOperationSnapshot(
            schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
            generation=snapshot.generation,
            operation_id=document["operation_id"],
            owner_id=document["owner_id"],
            source_authority=COMFY_SOURCE_AUTHORITY,
            source_revision=snapshot.revision,
            mode="job",
            state=operation_state,
            phase=document["phase"],
            lifecycle=lifecycle,
            jobs=(job,),
            idempotency_key=document["idempotency_key"],
            donor_provenance=document["donor_provenance"],
            final_receipt=document["final_receipt"],
            failure=failure,
            created_at_ns=snapshot.created_at_ns,
            updated_at_ns=snapshot.updated_at_ns,
            event_cursor=snapshot.revision,
        )

    def events(
        self,
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> ProductEventPage:
        snapshot = self.snapshot()
        if snapshot is None:
            raise KeyError("Comfy operation is missing")
        if generation is not None and generation != snapshot.generation:
            return ProductEventPage(
                generation=snapshot.generation,
                operation_id=self.operation_id,
                after_cursor=after_cursor,
                next_cursor=after_cursor,
                has_more=False,
                events=(),
                replacement_snapshot=snapshot,
            )
        changes = self.store.history(
            self.operation_id,
            after_revision=after_cursor,
            limit=min(limit, MAX_JOB_DOCUMENT_HISTORY_PAGE),
        )
        events = tuple(
            ProductEvent(
                schema_version=PRODUCT_OPERATION_SCHEMA_VERSION,
                generation=snapshot.generation,
                event_id=f"comfy-{self.operation_id}-{change.revision}",
                operation_id=self.operation_id,
                job_id=snapshot.jobs[0].job_id,
                cursor=change.revision,
                event_type=f"comfy.workflow.{change.action}",
                phase=(
                    snapshot.phase
                    if change.revision == snapshot.source_revision
                    else "progress"
                ),
                occurred_at_ns=change.changed_at_ns,
                causation_id=change.command_id,
                correlation_id=self.operation_id,
                payload={
                    "revision": change.revision,
                    "action": change.action,
                    "change_token": change.change_token,
                },
                source_authority=COMFY_SOURCE_AUTHORITY,
                source_event_hash=change.change_token,
            )
            for change in changes
        )
        next_cursor = events[-1].cursor if events else after_cursor
        return ProductEventPage(
            generation=snapshot.generation,
            operation_id=self.operation_id,
            after_cursor=after_cursor,
            next_cursor=next_cursor,
            has_more=next_cursor < snapshot.event_cursor,
            events=events,
        )


ClientFactory = Callable[[ComfyPrivateInstance], ComfyPrivateApiClient]


class ComfyWorkflowRuntime:
    """Analyze, submit, observe, persist, and exactly cancel Comfy jobs."""

    def __init__(
        self,
        operation_store: DurableJobDocumentStore,
        artifact_store: ProductArtifactStore,
        instances: ComfyInstanceProvider,
        *,
        operation_directory: ProductOperationProjectionDirectory | None = None,
        operation_log: OperationDebugLog | None = None,
        client_factory: ClientFactory = ComfyPrivateApiClient,
        resource_client_factory: ClientFactory | None = None,
        resource_authority: CreativeResourceLeaseAuthority | None = None,
        resource_vector: ResourceVector | None = None,
        input_staging: ComfyInputStagingAuthority | None = None,
    ) -> None:
        if not isinstance(operation_store, DurableJobDocumentStore):
            raise TypeError("operation_store must be DurableJobDocumentStore")
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore")
        if not callable(getattr(instances, "instances", None)) or not callable(
            getattr(instances, "resolve", None)
        ):
            raise TypeError("instances provider is incomplete")
        if operation_directory is not None and not isinstance(
            operation_directory, ProductOperationProjectionDirectory
        ):
            raise TypeError("operation_directory has the wrong type")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not callable(client_factory):
            raise TypeError("client_factory must be callable")
        if resource_client_factory is not None and not callable(
            resource_client_factory
        ):
            raise TypeError("resource_client_factory must be callable or null")
        if (resource_authority is None) != (resource_vector is None):
            raise ValueError(
                "resource_authority and resource_vector must be configured together"
            )
        if resource_authority is not None and not isinstance(
            resource_authority, CreativeResourceLeaseAuthority
        ):
            raise TypeError("resource_authority has the wrong type")
        if resource_vector is not None and not isinstance(
            resource_vector, ResourceVector
        ):
            raise TypeError("resource_vector must be a ResourceVector or null")
        if input_staging is not None and any(
            not callable(getattr(input_staging, method, None))
            for method in ("relative_input_name", "stage_input", "cleanup_inputs")
        ):
            raise TypeError("input_staging authority is incomplete")
        self.operation_store = operation_store
        self.artifact_store = artifact_store
        self.instances = instances
        self.operation_directory = operation_directory
        self.operation_log = operation_log
        self.client_factory = client_factory
        self.resource_client_factory = resource_client_factory
        self.resource_authority = resource_authority
        self.resource_vector = resource_vector
        self.input_staging = input_staging
        self._registered_sources: set[str] = set()
        self._source_lock = threading.Lock()
        self._live_lock = threading.Lock()
        self._live_revisions: OrderedDict[str, tuple[str, int]] = OrderedDict()
        self._restore_registered_sources()
        self.reconcile_resource_leases()
        self.reconcile_input_cleanup()

    def _admit_resource_lease(
        self, operation_id: str, *, observed_at_ns: int
    ) -> Mapping[str, Any]:
        if self.resource_authority is None or self.resource_vector is None:
            return {
                "authority": "private_worker_process_lease_only",
                "workflow_activity_lease": "disabled",
            }
        existing = self.resource_authority.get(operation_id)
        request = (
            existing.request
            if existing is not None
            else creative_resource_request(
                capability_id="comfy.workflows",
                operation_id=operation_id,
                workload_kind="omni",
                owner_instance_id=self.resource_authority.owner_instance_id,
                requested=self.resource_vector,
                submitted_at_ns=observed_at_ns,
            )
        )
        try:
            record = self.resource_authority.admit(
                request,
                capability_id="comfy.workflows",
                activity_kind="comfy_workflow",
                activity_id=creative_activity_id("comfy.workflows", operation_id),
                now_ns=observed_at_ns,
            )
        except (CreativeResourceAdmissionRejected, CreativeResourceLeaseError) as exc:
            raise ComfyWorkflowConflict(
                f"Comfy workflow resource admission failed: {exc}"
            ) from exc
        if record.status != "active":
            raise ComfyWorkflowConflict(
                "Comfy workflow resource activity is already terminal"
            )
        return self.resource_authority.public_summary(record.operation_id)

    def _attach_resource_job(self, operation_id: str, prompt_id: str) -> None:
        if self.resource_authority is None:
            return
        self.resource_authority.attach_external_job(
            operation_id, prompt_id, now_ns=max(time.time_ns(), 1)
        )

    def _renew_resource_lease(self, operation_id: str) -> None:
        if self.resource_authority is None:
            return
        self.resource_authority.renew_if_due(
            operation_id, now_ns=max(time.time_ns(), 1)
        )

    def _claim_workflow_load(self, operation_id: str) -> None:
        if self.resource_authority is None:
            return
        record = self.resource_authority.get(operation_id)
        if record is None or record.status != "active" or record.receipt is None:
            raise ComfyWorkflowConflict("Comfy workflow has no active resource reservation")
        # Comfy may load/evict models anywhere in a graph. Server readiness and
        # previously seen model names cannot prove a graph is allocation-free.
        from .global_resource_broker import GlobalResourceLeaseRejected
        try:
            self.resource_authority.broker.acquire_model_load(
                record.receipt, now_ns=max(time.time_ns(), 1),
            )
        except GlobalResourceLeaseRejected as exc:
            raise ComfyWorkflowConflict(f"Comfy is waiting for system resources: {exc}") from exc

    def _settle_workflow_load(self, operation_id: str) -> None:
        # Called only with known no-submission, terminal prompt, or recorded
        # owning-generation cleanup. Unknown submission retains this phase.
        if self.resource_authority is None:
            return
        record = self.resource_authority.get(operation_id)
        if record is None or record.receipt is None:
            return
        broker = self.resource_authority.broker
        token = broker.model_load_phase(record.receipt)
        if token is not None:
            snapshot = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(snapshot)
            prompt_id = document["prompt_id"]
            if isinstance(prompt_id, str):
                confirm = getattr(self.instances, "confirmed_recorded_stop", None)
                stopped = (confirm(document["instance_id"], expected_generation=document["worker_generation"])
                           if callable(confirm) else None)
                if stopped is not None:
                    if (not isinstance(stopped, ComfyPrivateInstance)
                            or stopped.instance_id != document["instance_id"]
                            or stopped.generation != document["worker_generation"]):
                        raise ComfyWorkflowConflict("Recorded stop differs from the loading phase")
                else:
                    instance = self._recorded_instance(document)
                    if instance.generation == document["worker_generation"]:
                        queue = self._resource_client(instance).queue()
                        self._recorded_instance(document, expected=instance)
                        if (prompt_id in _prompt_ids(queue.get("queue_running", ()))
                                or prompt_id in _prompt_ids(queue.get("queue_pending", ()))):
                            raise ComfyWorkflowConflict("Comfy prompt has not left its execution queue")
            broker.release_model_load(record.receipt, token)

    def _release_resource_lease(self, operation_id: str, reason: str) -> None:
        # Callers have durable terminal truth (or have not submitted anything).
        # Release proof first so a crash leaves an active H2 record to reconcile.
        self._settle_workflow_load(operation_id)
        if isinstance(self.instances, PrivateWorkerComfyInstanceProvider):
            self.instances.release_operation_generation(operation_id)
        if self.resource_authority is not None:
            record = self.resource_authority.get(operation_id)
            if record is not None and record.status == "released":
                return
            self.resource_authority.release(
                operation_id, now_ns=max(time.time_ns(), 1), reason=reason,
            )

    def _cleanup_input_ownership(self, document: Mapping[str, Any]) -> None:
        facts = _document_input_artifacts(document)
        if not facts:
            return
        if self.input_staging is None:
            raise ComfyWorkflowRuntimeError(
                "Comfy operation-owned input staging authority is unavailable"
            )
        self.input_staging.cleanup_inputs(
            instance_id=document["instance_id"],
            generation=document["worker_generation"],
            operation_id=document["operation_id"],
            sha256_values=tuple(fact["artifact_id"][7:] for fact in facts),
        )
        for fact in facts:
            self.artifact_store.remove_reference(
                fact["reference_id"],
                expected_artifact_id=fact["artifact_id"],
            )

    def _owned_output_receipts(self, document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        nodes = document["donor_provenance"].get("owned_output_nodes", [])
        receipt = document.get("final_receipt") or {}
        return [output for output in receipt.get("outputs", [])
                if owned_output(document["operation_id"], nodes, output["descriptor"])]

    def _cleanup_output_ownership(self, document: Mapping[str, Any]) -> None:
        outputs = self._owned_output_receipts(document)
        if not outputs:
            return
        cleanup = getattr(self.input_staging, "cleanup_outputs", None)
        if not callable(cleanup):
            raise ComfyWorkflowRuntimeError("Comfy output cleanup authority is unavailable")
        # Durable completion alone is insufficient if an artifact was lost later.
        for output in outputs:
            manifest, _path = self.artifact_store.resolve_verified_path(output["artifact_id"])
            if manifest.sha256 != output["sha256"] or manifest.size_bytes != output["size_bytes"]:
                raise ComfyWorkflowRuntimeError("Comfy retained output identity changed")
        cleanup(instance_id=document["instance_id"], generation=document["worker_generation"],
                operation_id=document["operation_id"],
                owned_nodes=document["donor_provenance"]["owned_output_nodes"], outputs=outputs)

    def _persist_terminal_cleanup(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        release_reason: str,
    ) -> JobDocumentSnapshot:
        """Release operation-owned inputs/H2 after durable terminal truth."""

        document, _failure, _lifecycle = _validate_comfy_document(snapshot)
        if document["state"] not in {"completed", "failed", "cancelled"}:
            raise ComfyWorkflowRuntimeError(
                "cleanup persistence requires confirmed terminal Comfy truth"
            )
        if document["cleanup_truth"] == "known":
            # Earlier no-H2 terminal records may still own a generation hold.
            self._release_resource_lease(snapshot.document_id, release_reason)
            return snapshot
        cleanup_error: BaseException | None = None
        try:
            self._cleanup_input_ownership(document)
            self._cleanup_output_ownership(document)
        except BaseException as exc:
            cleanup_error = exc
        self._release_resource_lease(snapshot.document_id, release_reason)
        if cleanup_error is not None:
            raise cleanup_error
        released = _clone(document)
        # The command ID is revision-derived, so its document timestamp must be
        # revision-derived as well for concurrent refresh/reconciliation replay.
        released_at = snapshot.updated_at_ns + 1
        released["cleanup_truth"] = "known"
        final_receipt = released.get("final_receipt")
        if isinstance(final_receipt, dict):
            final_receipt["workflow_resource_lease"] = (
                "released"
                if self.resource_authority is not None
                else "not_applicable"
            )
            if _document_input_artifacts(document):
                final_receipt["input_staging"] = "released"
                final_receipt["input_artifact_pins"] = "released"
            if self._owned_output_receipts(document):
                final_receipt["private_output_copies"] = "released"
        _set_phase(
            released,
            "cleanup",
            "completed",
            released_at,
            "comfy.operation_owned_resources_released",
        )
        accepted = _save_exact_comfy_document(
            self.operation_store,
            snapshot.document_id,
            released,
            expected_revision=snapshot.revision,
            command_id=f"comfy-cleanup-{snapshot.document_id}-{snapshot.revision}",
            changed_at_ns=released_at,
        )
        self._mark_reconciled(accepted)
        return accepted

    def _persist_completed_resource_cleanup(
        self,
        snapshot: JobDocumentSnapshot,
        *,
        release_reason: str,
    ) -> JobDocumentSnapshot:
        """Compatibility name for the singular terminal cleanup helper."""

        return self._persist_terminal_cleanup(
            snapshot,
            release_reason=release_reason,
        )

    def reconcile_input_cleanup(self) -> Mapping[str, Any]:
        """Retry bounded operation-owned input cleanup after a gateway restart."""

        if self.input_staging is None:
            return {"enabled": False, "cleaned": 0}
        cleaned = 0
        after_document_id: str | None = None
        while True:
            page = self.operation_store.enumerate_current_checked(
                after_document_id=after_document_id,
                document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
                include_deleted=False,
                limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
            )
            if not page:
                break
            for row in page:
                snapshot = self._checked_startup_snapshot(row)
                if snapshot is None:
                    continue
                document = self._validated_startup_document(snapshot)
                if document is None:
                    continue
                if (
                    document["state"] in {"completed", "failed", "cancelled"}
                    and document["cleanup_truth"] != "known"
                    and (_document_input_artifacts(document) or self._owned_output_receipts(document))
                ):
                    self._persist_terminal_cleanup(
                        snapshot,
                        release_reason=f"durable_comfy_{document['state']}_input_cleanup",
                    )
                    cleaned += 1
            next_cursor = getattr(page[-1], "cursor", None) or page[-1].document_id
            if (
                len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE
                or next_cursor == after_document_id
            ):
                break
            after_document_id = next_cursor
        return {"enabled": True, "cleaned": cleaned}

    def reconcile_resource_leases(self) -> Mapping[str, Any]:
        """Repair exact activity linkage from durable Comfy operation truth."""

        if self.resource_authority is None and not isinstance(self.instances, PrivateWorkerComfyInstanceProvider):
            return {"enabled": False, "attached": 0, "released": 0}
        attached = 0
        released = 0
        after_document_id: str | None = None
        while True:
            page = self.operation_store.enumerate_current_checked(
                after_document_id=after_document_id,
                document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
                include_deleted=False,
                limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
            )
            if not page:
                break
            for row in page:
                snapshot = self._checked_startup_snapshot(row)
                if snapshot is None:
                    continue
                document = self._validated_startup_document(snapshot)
                if document is None:
                    continue
                if self.resource_authority is None:
                    if document["state"] in {"completed", "failed", "cancelled"}:
                        self._persist_terminal_cleanup(snapshot,
                            release_reason=f"durable_comfy_{document['state']}_proof_reconciled")
                        released += 1
                    continue
                record = self.resource_authority.get(document["operation_id"])
                if record is None or record.capability_id != "comfy.workflows":
                    continue
                prompt_id = document["prompt_id"]
                if isinstance(prompt_id, str):
                    if record.external_job_id != prompt_id:
                        self._attach_resource_job(document["operation_id"], prompt_id)
                    attached += 1
                if (document["state"] in {"completed", "failed", "cancelled"}
                        and document["cleanup_truth"] == "known" and record.status == "released"):
                    # The durable document already proves input/output cleanup;
                    # released H2 records cannot be reactivated. Private generation
                    # holds remain a separate authority and still need release.
                    if isinstance(self.instances, PrivateWorkerComfyInstanceProvider):
                        self.instances.release_operation_generation(document["operation_id"])
                    released += 1
                    continue
                if document["state"] == "completed":
                    self._persist_completed_resource_cleanup(
                        snapshot,
                        release_reason="durable_comfy_completed_reconciled",
                    )
                    released += 1
                elif document["state"] in {"failed", "cancelled"}:
                    self._release_resource_lease(
                        document["operation_id"],
                        f"durable_comfy_{document['state']}_reconciled",
                    )
                    released += 1
            next_cursor = getattr(page[-1], "cursor", None) or page[-1].document_id
            if (
                len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE
                or next_cursor == after_document_id
            ):
                break
            after_document_id = next_cursor
        return {"enabled": True, "attached": attached, "released": released}

    def _checked_startup_snapshot(self, row: Any) -> JobDocumentSnapshot | None:
        """Return a checked row's snapshot, or note an integrity-damaged row and skip it.

        The damaged row is left exactly as saved; startup carries on with the others.
        """

        snapshot = row.snapshot
        if snapshot is None:
            note_failure(
                "job_document.saved_record_damaged",
                "A saved record failed its integrity check at start; it was left as saved and not used.",
                component="comfy_workflow_runtime",
                error=row.error,
                code="job_document.saved_record_damaged",
                correlation={"document_id": row.document_id},
                log=self.operation_log,
                collection=COMFY_OPERATION_DOCUMENT_SCHEMA,
            )
            return None
        return snapshot

    def _validated_startup_document(
        self, snapshot: JobDocumentSnapshot
    ) -> Mapping[str, Any] | None:
        """Validate one saved Comfy record at start, or note it as malformed and skip it.

        The malformed record is left exactly as saved; startup carries on with the others.
        """

        try:
            document, _failure, _lifecycle = _validate_comfy_document(snapshot)
        except (
            ComfyWorkflowRuntimeError,
            ComfyWorkflowValidationError,
            JobDocumentError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            note_failure(
                "comfy.startup_record_skipped",
                "A saved Comfy operation record is malformed at start; it was left as saved and skipped.",
                component="comfy_workflow_runtime",
                error=exc,
                code="comfy.saved_record_malformed",
                correlation={"document_id": snapshot.document_id},
                log=self.operation_log,
                collection=COMFY_OPERATION_DOCUMENT_SCHEMA,
            )
            return None
        return document

    def _client(self, instance: ComfyPrivateInstance) -> ComfyPrivateApiClient:
        client = self.client_factory(instance)
        if not isinstance(client, ComfyPrivateApiClient):
            raise TypeError("client_factory must return ComfyPrivateApiClient")
        return client

    def _recorded_instance(self, document: Mapping[str, Any], *, expected=None) -> ComfyPrivateInstance:
        resolver = getattr(self.instances, "resolve_recorded", None)
        instance = (resolver(document["instance_id"], expected_generation=document["worker_generation"])
                    if callable(resolver) else self.instances.resolve(document["instance_id"]))
        if expected is not None and instance.generation != expected.generation:
            raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
        if expected is not None and instance != expected:
            raise ComfyWorkflowConflict("The owning ComfyUI process identity changed")
        return instance

    def _recover_confirmed_worker_stop(self, current: JobDocumentSnapshot) -> ProductOperationSnapshot | None:
        """Persist terminal truth only after the strict provider proves recorded cleanup."""
        document, _failure, _lifecycle = _validate_comfy_document(current)
        confirm = getattr(self.instances, "confirmed_recorded_stop", None)
        if not callable(confirm):
            return None
        instance = confirm(document["instance_id"], expected_generation=document["worker_generation"])
        if instance is None:
            return None
        if (not isinstance(instance, ComfyPrivateInstance) or instance.instance_id != document["instance_id"]
                or instance.generation != document["worker_generation"]):
            raise ComfyWorkflowConflict("Recorded stop proof differs from the owning Comfy generation")
        if document["state"] == "cancel_requested" and isinstance(document["prompt_id"], str):
            return self._finish_cancelled(current, instance, document["prompt_id"], {
                "cancelled": True, "strategy": "recorded_worker_stop_confirmed",
                "confirmation": "recorded_generation_cleanup_verified",
                "worker_id": instance.worker_id, "worker_generation": instance.generation,
            })
        return self._project_snapshot(self._fail(current, "comfy.recorded_worker_stopped",
            "The recorded ComfyUI generation stopped with verified cleanup before its result was collected"))

    def _resource_client(
        self, instance: ComfyPrivateInstance
    ) -> ComfyPrivateApiClient:
        if self.resource_client_factory is None:
            client = ComfyPrivateApiClient(
                instance,
                timeout_seconds=5.0,
                operation_log=self.operation_log,
            )
        else:
            client = self.resource_client_factory(instance)
        if not isinstance(client, ComfyPrivateApiClient):
            raise TypeError(
                "resource_client_factory must return ComfyPrivateApiClient"
            )
        return client

    def _register_source(self, operation_id: str) -> ComfyWorkflowOperationSource:
        source = ComfyWorkflowOperationSource(
            self.operation_store,
            operation_id,
            is_live=self._is_live_snapshot,
        )
        if self.operation_directory is not None:
            with self._source_lock:
                if operation_id in self._registered_sources:
                    return source
                self.operation_directory.register(source)
                self._registered_sources.add(operation_id)
        return source

    def _is_live_snapshot(self, snapshot: JobDocumentSnapshot) -> bool:
        with self._live_lock:
            return self._live_revisions.get(snapshot.document_id) == (
                snapshot.generation,
                snapshot.revision,
            )

    def _mark_reconciled(self, snapshot: JobDocumentSnapshot) -> None:
        document, _failure, _lifecycle = _validate_comfy_document(snapshot)
        with self._live_lock:
            if document["state"] in _TERMINAL_STATES:
                self._live_revisions.pop(snapshot.document_id, None)
                return
            self._live_revisions[snapshot.document_id] = (
                snapshot.generation,
                snapshot.revision,
            )
            self._live_revisions.move_to_end(snapshot.document_id)
            while len(self._live_revisions) > MAX_COMFY_LIVE_PROJECTIONS:
                self._live_revisions.popitem(last=False)

    def _project_snapshot(self, snapshot: JobDocumentSnapshot) -> ProductOperationSnapshot:
        return ComfyWorkflowOperationSource._project(
            snapshot, live=self._is_live_snapshot(snapshot)
        )

    def _restore_registered_sources(self) -> None:
        if self.operation_directory is None:
            return
        after_document_id: str | None = None
        while True:
            page = self.operation_store.enumerate_current_checked(
                after_document_id=after_document_id,
                document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
                include_deleted=False,
                limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
            )
            if not page:
                return
            for row in page:
                snapshot = self._checked_startup_snapshot(row)
                if snapshot is None:
                    continue
                document = self._validated_startup_document(snapshot)
                if document is None:
                    continue
                self._register_source(document["operation_id"])
            next_cursor = getattr(page[-1], "cursor", None) or page[-1].document_id
            if (
                len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE
                or next_cursor == after_document_id
            ):
                return
            after_document_id = next_cursor

    def operation_owner(self, operation_id: str) -> str:
        """Read the validated durable actor identity; no upstream observation."""
        operation_id = _identifier(operation_id, 'operation_id', maximum=MAX_COMFY_OPERATION_ID_BYTES)
        document, _failure, _lifecycle = _validate_comfy_document(self.operation_store.load(operation_id))
        return document['owner_id']

    def operation(self, operation_id: str) -> ProductOperationSnapshot:
        source = self._register_source(operation_id)
        snapshot = source.snapshot()
        if snapshot is None:
            raise KeyError("Comfy operation is missing")
        return snapshot

    def events(
        self,
        operation_id: str,
        *,
        after_cursor: int = 0,
        limit: int = 1000,
        generation: str | None = None,
    ) -> ProductEventPage:
        return self._register_source(operation_id).events(
            after_cursor=after_cursor, limit=limit, generation=generation
        )

    def list_instances(self) -> tuple[ComfyPrivateInstance, ...]:
        return self.instances.instances()

    def history(self, *, after_document_id: str | None = None, limit: int = 10,
                compact: bool = False, newest_first: bool = False,
                operation_id: str | None = None) -> Mapping[str, Any]:
        """Read one bounded page of AR-managed runs without polling Comfy."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
            raise ValueError("Comfy history limit must be between 1 and 25")
        if type(compact) is not bool or type(newest_first) is not bool:
            raise ValueError("Comfy history compact and newest_first must be boolean")
        if operation_id is not None:
            if after_document_id is not None or newest_first:
                raise ValueError("Exact Comfy history cannot combine operation_id with paging or newest_first")
            snapshot = self.operation_store.load(operation_id)
            return {
                "operations": [
                    self._compact_history(snapshot) if compact else self._project_snapshot(snapshot).as_dict()
                ],
                "next_cursor": None,
                "refreshes_runtime": False,
            }
        page = self.operation_store.enumerate_current_checked(
            after_document_id=after_document_id,
            document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
            limit=limit,
            newest_first=newest_first,
        )
        operations = []
        for row in page:
            snapshot = row.snapshot
            if snapshot is None:
                note_failure(
                    "job_document.saved_record_damaged",
                    "A saved record failed its integrity check in history; it was left as saved and not used.",
                    component="comfy_workflow_runtime",
                    error=row.error,
                    code="job_document.saved_record_damaged",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_OPERATION_DOCUMENT_SCHEMA,
                )
                continue
            try:
                operations.append(
                    self._compact_history(snapshot) if compact else self._project_snapshot(snapshot).as_dict()
                )
            except (
                ComfyWorkflowRuntimeError,
                ComfyWorkflowValidationError,
                JobDocumentError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                note_failure(
                    "comfy.history_record_skipped",
                    "A saved Comfy operation record is malformed in history; it was left as saved and skipped.",
                    component="comfy_workflow_runtime",
                    error=exc,
                    code="comfy.saved_record_malformed",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_OPERATION_DOCUMENT_SCHEMA,
                )
        return {
            "operations": operations,
            "next_cursor": page[-1].document_id if len(page) == limit else None,
            "refreshes_runtime": False,
        }

    def _compact_history(self, snapshot: JobDocumentSnapshot) -> Mapping[str, Any]:
        # Keep the normal projection's validation and unreconciled-state semantics.
        operation = self._project_snapshot(snapshot)
        document = snapshot.document
        receipt = operation.final_receipt or {}
        outputs = receipt.get("outputs", ())
        if not isinstance(outputs, (list, tuple)):
            outputs = ()
        summaries = []
        for output in outputs[:8]:
            if not isinstance(output, Mapping):
                continue
            summary = {key: output[key][:256] for key in ("artifact_id", "media_type", "sha256")
                       if isinstance(output.get(key), str)}
            if type(output.get("size_bytes")) is int:
                summary["size_bytes"] = output["size_bytes"]
            dimensions = output.get("dimensions")
            if isinstance(dimensions, Mapping):
                summary["dimensions"] = {key: dimensions[key] for key in ("width", "height")
                                         if type(dimensions.get(key)) is int}
            summaries.append(summary)
        failure = operation.failure
        return {"operation_id": operation.operation_id, "owner_id": operation.owner_id,
                "instance_id": document["instance_id"], "worker_generation": document["worker_generation"],
                "state": operation.state, "phase": operation.phase,
                "cleanup_truth": operation.jobs[0].cleanup_truth,
                "created_at_ns": operation.created_at_ns, "updated_at_ns": operation.updated_at_ns,
                "workflow_sha256": document["workflow_sha256"],
                "artifact_ids": list(document["artifact_ids"][:8]),
                "artifact_count": len(document["artifact_ids"]),
                "artifacts_truncated": len(document["artifact_ids"]) > 8,
                "outputs": summaries, "output_count": len(outputs),
                "outputs_truncated": len(outputs) > len(summaries),
                "failure": None if failure is None else {
                    "code": failure.code, "message": failure.message[:256],
                    "message_truncated": len(failure.message) > 256,
                    "retryable": failure.retryable, "truth_state": failure.truth_state}}

    def analyze(
        self,
        workflow: Mapping[str, Any],
        *,
        instance_id: str | None = None,
        require_live: bool = False,
    ) -> Mapping[str, Any]:
        local = validate_comfy_api_workflow(workflow)
        local_requirements = _project_comfy_model_requirements(workflow)
        instance = None
        live: ComfyWorkflowAnalysis | None = None
        live_requirements: Mapping[str, Any] | None = None
        live_error = None
        try:
            instance = self.instances.resolve(instance_id)
            client = self._client(instance)
            object_info = client.object_info()
            categories = {
                str(item["category"])
                for item in local_requirements["model_requirements"]
            }
            live_catalogs: dict[str, Any] = {}
            for category in sorted(categories):
                try:
                    live_catalogs[category] = client.models(category)
                except ComfyApiError as exc:
                    raise ComfyWorkflowConflict(
                        "Comfy live model catalog is unavailable"
                    ) from exc
            live = validate_comfy_api_workflow(
                workflow, live_object_info=object_info
            )
            live_requirements = _project_comfy_model_requirements(
                workflow, live_model_catalogs=live_catalogs
            )
        except (ComfyApiError, ComfyWorkflowConflict) as exc:
            live_error = str(exc)
            if require_live:
                raise ComfyWorkflowConflict(
                    "live ComfyUI validation is required before submission"
                ) from exc
        analysis = live or local
        requirements = live_requirements or local_requirements
        projected_analysis = analysis.as_dict()
        requirement_blockers = tuple(requirements["model_requirement_blockers"])
        blockers = tuple(dict.fromkeys((*analysis.blockers, *requirement_blockers)))
        projected_analysis.update(
            {
                "blockers": list(blockers),
                "valid": not blockers,
                "model_requirements": requirements["model_requirements"],
                "unclassified_weight_inputs": requirements[
                    "unclassified_weight_inputs"
                ],
                "model_categories_checked": requirements[
                    "model_categories_checked"
                ],
                "model_catalogs_live": requirements["model_catalogs_live"],
            }
        )
        return {
            "analysis": projected_analysis,
            "instance": None if instance is None else instance.as_dict(),
            "execution_ready": live is not None and not blockers,
            "live_error": live_error,
            "loads_weights": False,
        }

    def placement(self, workflow, policy, *, instance_id=None):
        local = validate_comfy_api_workflow(workflow)
        if not local.valid:
            raise ComfyWorkflowConflict("Fix workflow validation before planning placement")
        policy = normalize_policy(policy)
        instance = self.instances.resolve(instance_id)
        client = self._client(instance)
        plan = self._placement(workflow, policy, instance, client.object_info(), client.system_stats())
        return {**plan, "workflow_sha256": local.workflow_sha256}

    def _placement(self, workflow, policy, instance, object_info, stats):
        planner = getattr(self.input_staging, "plan_placement", None)
        if not callable(planner):
            raise ComfyWorkflowConflict("Comfy placement authority is unavailable")
        plan = planner(instance, workflow, policy, object_info, stats)
        if plan["valid"]:
            patched, _changes = apply_placement_plan(workflow, plan)
            validation = validate_comfy_api_workflow(patched, live_object_info=object_info)
            if not validation.valid:
                plan["blockers"] = [*plan["blockers"], *validation.blockers]
                plan["valid"], plan["status"] = False, "blocked"
        return plan

    def discover(self, instance_id: str | None = None) -> Mapping[str, Any]:
        instance = self.instances.resolve(instance_id)
        client = self._client(instance)
        stats = client.system_stats()
        nodes = client.object_info()
        if len(nodes) > MAX_COMFY_DISCOVERY_RESULTS:
            raise ComfyWorkflowRuntimeError("Comfy node catalog exceeds its bound")
        models = client.models()
        return {
            "instance": instance.as_dict(),
            "node_types": sorted(str(value) for value in nodes),
            "node_type_count": len(nodes),
            "models": models,
            "system_stats": stats,
            "loads_weights": False,
        }

    def search_nodes(
        self,
        *,
        instance_id: str,
        query: str,
        exact: bool = False,
        include_schema: bool = False,
        limit: int = 50,
    ) -> Mapping[str, Any]:
        """Search the live schema of one exact, already-ready instance."""

        instance_id = _identifier(instance_id, "instance_id", maximum=128)
        instance = self.instances.resolve(instance_id)
        inventory = self._client(instance).object_info()
        if len(inventory) > MAX_COMFY_DISCOVERY_RESULTS:
            raise ComfyApiRequestError("Comfy node catalog exceeds its runtime bound")
        result = search_comfy_node_catalog(
            inventory,
            query=query,
            exact=exact,
            include_schema=include_schema,
            limit=limit,
        )
        return {
            **result,
            "instance_id": instance.instance_id,
            "instance_generation": instance.generation,
            "loads_weights": False,
            "mutates_state": False,
        }

    def search_models(
        self,
        *,
        instance_id: str,
        folder: str,
        query: str = "",
        limit: int = 100,
    ) -> Mapping[str, Any]:
        """Search names in one exact live model folder without loading weights."""

        instance_id = _identifier(instance_id, "instance_id", maximum=128)
        if not isinstance(folder, str) or folder != folder.strip():
            raise ValueError("folder must be an exact relative model reference")
        try:
            folder = normalize_comfy_model_reference(folder)
        except (TypeError, ValueError) as exc:
            raise ValueError("folder must be a safe relative model reference") from exc
        instance = self.instances.resolve(instance_id)
        inventory = self._client(instance).models(folder)
        result = search_comfy_model_catalog(
            inventory,
            folder=folder,
            query=query,
            limit=limit,
        )
        return {
            **result,
            "instance_id": instance.instance_id,
            "instance_generation": instance.generation,
            "loads_weights": False,
            "mutates_state": False,
        }

    def compile(
        self,
        plan: Mapping[str, Any],
        *,
        instance_id: str | None = None,
    ) -> Mapping[str, Any]:
        """Compile a readable plan against one exact live ComfyUI schema."""

        instance = self.instances.resolve(instance_id)
        result = compile_comfy_symbolic_plan(
            plan,
            self._client(instance).object_info(),
        )
        return {
            **result,
            "instance": instance.as_dict(),
            "loads_weights": False,
            "submits_workflow": False,
        }

    def symbolic_request_sha256(self, plan, *, instance_id=None, input_artifacts=None, placement_policy=None):
        """Fingerprint the exact bounded symbolic request before live compilation."""
        from .contract_spine.json_value import thaw_json_value

        payload = json.dumps({'plan': thaw_json_value(plan), 'instance_id': instance_id,
            'input_artifacts': thaw_json_value(input_artifacts), 'placement_policy': thaw_json_value(placement_policy)},
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        if len(payload) > MAX_COMFY_WORKFLOW_BYTES:
            raise ValueError('Symbolic Comfy request exceeds its byte limit')
        return hashlib.sha256(payload).hexdigest()

    def symbolic_replay(self, operation_id, *, owner_id, idempotency_key, request_sha256, bridge_authorized=False):
        """Replay only a proven exact request; legacy jobs still compile normally."""
        operation_id = _identifier(operation_id, 'operation_id', maximum=MAX_COMFY_OPERATION_ID_BYTES)
        owner_id = _identifier(owner_id, 'owner_id')
        idempotency_key = normalize_product_idempotency_key(idempotency_key)
        request_sha256 = _strict_sha256(request_sha256, 'symbolic_request_sha256')
        try:
            saved = self.operation_store.load(operation_id)
        except KeyError:
            return None
        document, _failure, _lifecycle = _validate_comfy_document(saved)
        if document['owner_id'] != owner_id or document['idempotency_key'] != idempotency_key:
            raise ComfyWorkflowConflict('operation_id was already used with different immutable input')
        recorded = document['donor_provenance'].get('symbolic_request_sha256')
        if recorded is None:
            return None
        if recorded != request_sha256:
            raise ComfyWorkflowConflict('operation_id was already used with different immutable input')
        if document['donor_provenance'].get('bridge_nodes') and not bridge_authorized:
            raise ComfyWorkflowConflict('Omni bridge workflows require an explicit omni:invoke grant')
        return self._project_snapshot(saved)

    def submit(
        self,
        workflow: Mapping[str, Any],
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        instance_id: str | None = None,
        input_artifacts: Any = None,
        bridge_authorized: bool = False,
        placement_policy=None,
        check_active=lambda: None,
        symbolic_request_sha256=None,
        chat_delivery_origin=None,
    ) -> ProductOperationSnapshot:
        check_active()
        if chat_delivery_origin is not None:
            from .render_completion_delivery import validate_render_origin
            chat_delivery_origin = validate_render_origin(chat_delivery_origin, owner_id)
        if symbolic_request_sha256 is not None:
            _strict_sha256(symbolic_request_sha256, 'symbolic_request_sha256')
        operation_id = _identifier(
            operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES
        )
        owner_id = _identifier(owner_id, "owner_id")
        idempotency_key = normalize_product_idempotency_key(idempotency_key)
        local = validate_comfy_api_workflow(workflow)
        bridge_nodes = bridge_workflow_nodes(workflow)
        if bridge_nodes and not bridge_authorized:
            raise ComfyWorkflowConflict("Omni bridge workflows require an explicit omni:invoke grant")
        bindings = normalize_comfy_input_artifact_bindings(workflow, input_artifacts)
        placement_policy = normalize_policy(placement_policy) if placement_policy is not None else None
        with _SUBMISSION_FENCES.hold(operation_id):
            return self._submit_fenced(
                workflow,
                operation_id=operation_id,
                owner_id=owner_id,
                idempotency_key=idempotency_key,
                instance_id=instance_id,
                local=local,
                bindings=bindings,
                placement_policy=placement_policy,
                check_active=check_active,
                symbolic_request_sha256=symbolic_request_sha256,
                chat_delivery_origin=chat_delivery_origin,
            )

    def _submit_fenced(
        self,
        workflow: Mapping[str, Any],
        *,
        operation_id: str,
        owner_id: str,
        idempotency_key: str,
        instance_id: str | None,
        local: ComfyWorkflowAnalysis,
        bindings: Sequence[ComfyInputArtifactBinding],
        placement_policy=None,
        check_active=lambda: None,
        symbolic_request_sha256=None,
        chat_delivery_origin=None,
    ) -> ProductOperationSnapshot:
        request_sha256 = _input_request_sha256(local.workflow_sha256, bindings, placement_policy)
        try:
            existing = self.operation_store.load(operation_id)
        except KeyError:
            existing = None
        if existing is not None:
            document, _failure, _lifecycle = _validate_comfy_document(existing)
            if (
                document["idempotency_key"] != idempotency_key
                or _stored_request_sha256(document) != request_sha256
                or document["owner_id"] != owner_id
                or (symbolic_request_sha256 is not None
                    and document['donor_provenance'].get('symbolic_request_sha256') not in (None, symbolic_request_sha256))
            ):
                raise ComfyWorkflowConflict(
                    "operation_id was already used with different immutable input"
                )
            if document["prompt_id"] is None and self._is_live_snapshot(existing):
                return self._refresh_fenced(operation_id)
            return self._project_snapshot(existing)

        if bindings and self.input_staging is None:
            raise ComfyWorkflowConflict(
                "Comfy input artifact staging is not composed"
            )
        input_ids = tuple(dict.fromkeys(binding.artifact_id for binding in bindings))
        if len(input_ids) > MAX_ARTIFACT_PARENTS:
            raise ComfyWorkflowConflict("Comfy input count exceeds the artifact lineage limit")
        manifests = {}
        staged_bytes = 0
        for artifact_id in input_ids:
            check_active()
            manifest = _qualify_input_media(self.artifact_store, artifact_id)
            staged_bytes += manifest.size_bytes
            if staged_bytes > MAX_COMFY_STAGED_INPUT_BYTES:
                raise ComfyWorkflowConflict(
                    "Comfy inputs exceed the 2 GiB per-operation staging budget; "
                    "use fewer or smaller media inputs"
                )
            manifests[artifact_id] = manifest
        for binding in bindings:
            family = COMFY_INPUT_MEDIA[manifests[binding.artifact_id].media_type][1]
            if family not in COMFY_INPUT_NODES[workflow[binding.node_id]["class_type"]][1]:
                raise ComfyWorkflowConflict("Comfy input media type does not match its loader")
        instance = self.instances.resolve(instance_id)
        client = self._client(instance)
        relative_names = (
            {}
            if self.input_staging is None
            else {
                artifact_id: self.input_staging.relative_input_name(
                    operation_id, manifest.sha256, **_input_suffix_options(manifest)
                )
                for artifact_id, manifest in manifests.items()
            }
        )
        submitted_workflow = _bind_input_workflow(
            workflow,
            bindings,
            relative_names,
        )
        owned_output_nodes = (
            bind_output_names(submitted_workflow, operation_id)
            if callable(getattr(self.input_staging, "cleanup_outputs", None)) else []
        )
        check_active()
        object_info = client.object_info()
        check_active()
        stats = client.system_stats()
        check_active()
        placement = None
        if placement_policy is not None:
            plan = self._placement(submitted_workflow, placement_policy, instance, object_info, stats)
            if not plan["valid"]:
                raise ComfyWorkflowConflict("Placement blocked: " + "; ".join(plan["blockers"][:16]))
            submitted_workflow, changes = apply_placement_plan(submitted_workflow, plan)
            placement = {"policy": placement_policy, "plan": plan, "changes": changes}
        live = validate_comfy_api_workflow(submitted_workflow, live_object_info=object_info)
        if not live.valid:
            raise ComfyWorkflowConflict("Comfy workflow has live capability blockers")
        check_active()
        observed = _now_after()
        resource_request = self._admit_resource_lease(
            operation_id, observed_at_ns=observed
        )
        try:
            check_active()
        except BaseException:
            self._release_resource_lease(operation_id, 'comfy_preflight_stopped_before_reservation')
            raise
        lifecycle = _phase_document()
        document: dict[str, Any] = {
            "schema_version": COMFY_OPERATION_DOCUMENT_VERSION,
            "operation_id": operation_id,
            "job_id": f"comfy:{operation_id}",
            "owner_id": owner_id,
            "idempotency_key": idempotency_key,
            "instance_id": instance.instance_id,
            "worker_id": instance.worker_id,
            "worker_generation": instance.generation,
            "workflow_sha256": live.workflow_sha256,
            "state": "pending",
            "phase": "submit",
            "attempt": 1,
            "prompt_id": None,
            "client_id": "ar-" + hashlib.sha256(
                f"{operation_id}\0{idempotency_key}".encode("utf-8")
            ).hexdigest()[:32],
            "progress_truth": "unknown",
            "progress_fraction": None,
            "cancellation_truth": "known",
            "cleanup_truth": "unknown",
            "resource_request": {
                "authority": "private_worker_and_h2",
                "worker_id": instance.worker_id,
                "worker_generation": instance.generation,
                "pressure_rechecked_at_ns": observed,
                "device_count": len(stats.get("devices") or ()),
                "workflow_activity": dict(resource_request),
            },
            "artifact_ids": [],
            "donor_provenance": {
                "engine": "ComfyUI",
                "bridge_nodes": bridge_workflow_nodes(workflow),
                "private_endpoint": True,
                "workflow_sha256": live.workflow_sha256,
                "source_workflow_sha256": local.workflow_sha256,
                "owned_output_nodes": owned_output_nodes,
                **({"placement": placement} if placement is not None else {}),
                "submitted_workflow_sha256": live.workflow_sha256,
                "request_sha256": request_sha256,
                **({'symbolic_request_sha256': symbolic_request_sha256} if symbolic_request_sha256 is not None else {}),
                **({'chat_delivery_origin': chat_delivery_origin} if chat_delivery_origin is not None else {}),
                "input_artifacts": [
                    {
                        **binding.as_dict(),
                        "reference_id": _input_reference_id(operation_id, binding),
                    }
                    for binding in bindings
                ],
                "instance_id": instance.instance_id,
            },
            "failure": None,
            "final_receipt": None,
            "lifecycle": lifecycle,
        }
        _set_phase(document, "validate", "completed", observed)
        _set_phase(document, "dry_run", "completed", observed)
        _set_phase(document, "admit", "completed", observed)
        _set_phase(document, "submit", "in_progress", observed)
        try:
            reserved = self.operation_store.create(
                operation_id,
                document,
                document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
                document_schema_version=COMFY_OPERATION_DOCUMENT_VERSION,
                command_id=f"comfy-reserve-{operation_id}",
                created_at_ns=observed,
            )
        except JobDocumentConflict as exc:
            try:
                concurrent = self.operation_store.load(operation_id)
                concurrent_document, _failure, _lifecycle = (
                    _validate_comfy_document(concurrent)
                )
            except (KeyError, ComfyWorkflowRuntimeError) as load_exc:
                raise ComfyWorkflowConflict(str(exc)) from load_exc
            if (
                concurrent_document["idempotency_key"] != idempotency_key
                or _stored_request_sha256(concurrent_document) != request_sha256
                or concurrent_document["owner_id"] != owner_id
                or (symbolic_request_sha256 is not None
                    and concurrent_document['donor_provenance'].get('symbolic_request_sha256') not in (None, symbolic_request_sha256))
            ):
                raise ComfyWorkflowConflict(
                    "operation_id was concurrently used with different immutable input"
                ) from exc
            return self._project_snapshot(concurrent)
        try:
            self._register_source(operation_id)
        except ProductOperationIdentityConflict as exc:
            self.operation_store.delete(
                reserved.document_id,
                expected_revision=reserved.revision,
                command_id=f"comfy-identity-conflict-{operation_id}",
                confirmation=f"delete:{reserved.document_id}:{reserved.revision}",
            )
            self._release_resource_lease(
                operation_id, "comfy_operation_identity_conflict"
            )
            raise ComfyWorkflowConflict(
                "operation_id is already owned by another product authority"
            ) from exc
        self._mark_reconciled(reserved)
        self._log(
            "comfy.workflow.submission_reserved",
            operation_id,
            instance,
            "reserved",
            {"workflow_sha256": live.workflow_sha256},
        )
        try:
            if isinstance(self.instances, PrivateWorkerComfyInstanceProvider):
                self.instances.retain_operation_generation(operation_id, instance)
        except BaseException:
            self._fail(reserved, "comfy.generation_retention_failed",
                       "Worker recovery proof could not be reserved before submission")
            raise
        try:
            for binding in bindings:
                check_active()
                self.artifact_store.ensure_reference(
                    ProductArtifactReference(
                        reference_id=_input_reference_id(operation_id, binding),
                        artifact_id=binding.artifact_id,
                        owner_kind="operation",
                        owner_id=operation_id,
                        purpose="comfy.input",
                        created_at_ns=reserved.created_at_ns,
                        retain_until_ns=None,
                    )
                )
            if self.input_staging is not None:
                for artifact_id, manifest in manifests.items():
                    check_active()
                    relative_name, _created = self.input_staging.stage_input(
                        instance_id=instance.instance_id,
                        generation=instance.generation,
                        operation_id=operation_id,
                        sha256=manifest.sha256,
                        size_bytes=manifest.size_bytes,
                        chunks=self.artifact_store.iter_verified_range(manifest),
                        **_input_suffix_options(manifest),
                    )
                    if relative_name != relative_names[artifact_id]:
                        raise ComfyWorkflowRuntimeError(
                            "Comfy input staging returned an unexpected relative name"
                        )
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:
            self._fail(
                reserved,
                "comfy.input_staging_failed",
                "Comfy input artifacts could not be staged safely",
            )
            raise exc
        try:
            check_active()
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception:
            self._fail(reserved, 'comfy.preflight_stopped', 'Stopped before upstream submission')
            raise
        try:
            self._claim_workflow_load(operation_id)
            check_active()
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception:
            # No private submit has occurred. This exact failed operation may
            # be inspected; a later request needs a fresh operation identity.
            self._fail(reserved, "comfy.resource_load_deferred",
                       "System resources are busy; no workflow was submitted. Retry when capacity is available.")
            raise
        try:
            prompt_id = _identifier(
                client.submit(
                    submitted_workflow, client_id=document["client_id"],
                    **({"extra_data": {"extra_pnginfo": {"agent_rocko": {
                        "operation_id": operation_id,
                    }}}} if document["donor_provenance"]["bridge_nodes"] else {}),
                ),
                "prompt_id",
            )
        except Exception as exc:
            known_rejection = (
                isinstance(exc, ComfyApiRequestError)
                and exc.status is not None
                and 400 <= exc.status < 500
            )
            if known_rejection:
                self._fail(reserved, "comfy.submission_rejected", str(exc))
            else:
                self._indeterminate(
                    reserved,
                    "comfy.submission_response_unknown",
                    "Comfy submission may have been accepted, but its prompt ID "
                    "was not durably confirmed",
                )
            raise
        accepted = _clone(reserved.document)
        changed_at = _now_after(reserved.updated_at_ns)
        accepted["prompt_id"] = prompt_id
        accepted["state"] = "running"
        accepted["phase"] = "progress"
        accepted["progress_truth"] = "unknown"
        _set_phase(accepted, "submit", "completed", changed_at)
        _set_phase(accepted, "start", "completed", changed_at)
        _set_phase(accepted, "progress", "in_progress", changed_at)
        saved = self.operation_store.save(
            operation_id,
            accepted,
            expected_revision=reserved.revision,
            command_id=f"comfy-submitted-{operation_id}-{reserved.revision}",
            changed_at_ns=changed_at,
        )
        self._attach_resource_job(operation_id, prompt_id)
        self._mark_reconciled(saved)
        self._log(
            "comfy.workflow.submitted",
            operation_id,
            instance,
            "running",
            {"prompt_id": prompt_id, "workflow_sha256": live.workflow_sha256},
        )
        return self._project_snapshot(saved)

    def wait(self, operation_id: str, *, timeout_seconds: int = 20,
             poll_interval_seconds: float = 2, cancellation=None,
             owner_id: str | None = None) -> Mapping[str, Any]:
        """Observe one owned prompt without resubmission, output import or durable writes."""
        from .model_http_control import HTTPExecutionStopped

        operation_id = _identifier(operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES)
        for value, minimum, maximum in ((timeout_seconds, 1, 600), (poll_interval_seconds, 0.5, 10)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
                raise ValueError("Comfy wait duration must be 1-600s and poll interval 0.5-10s")
        started = time.monotonic()
        deadline = started + timeout_seconds
        next_poll = started
        polls = 0
        observation = {"state": "indeterminate", "progress_fraction": None}

        def check():
            if cancellation is not None and cancellation.is_set():
                raise HTTPExecutionStopped("cancelled")

        def finish(reason, *, refresh_required=False):
            check()
            return {"operation": self.operation(operation_id).as_dict(), "observation": observation,
                    "reason": reason, "refresh_required": refresh_required, "polls": polls,
                    "elapsed_seconds": round(time.monotonic() - started, 3)}

        while True:
            check()
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(current)
            if owner_id is not None and document["owner_id"] != owner_id:
                raise KeyError("Comfy wait operation is not owned by this principal")
            if document["state"] in _TERMINAL_STATES and not (
                    document['state'] == 'indeterminate' and isinstance(document['prompt_id'], str)):
                observation = {"state": document["state"], "progress_fraction": document["progress_fraction"]}
                return finish("indeterminate" if document["state"] == "indeterminate" else "terminal")
            while time.monotonic() < next_poll:
                check()
                time.sleep(min(0.1, max(0, next_poll - time.monotonic())))
            if polls and time.monotonic() >= deadline:
                return finish("timeout")
            prompt_id = document["prompt_id"]
            if not isinstance(prompt_id, str):
                return finish("indeterminate")
            instance = self._recorded_instance(document)
            if instance.generation != document["worker_generation"]:
                raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return finish("timeout")
            polls += 1
            next_poll = min(deadline, time.monotonic() + poll_interval_seconds)
            try:
                observed = self._client(instance).observe_execution(prompt_id,
                    timeout_seconds=remaining, cancellation=cancellation)
            except HTTPExecutionStopped as exc:
                check()
                if exc.reason == "timeout":
                    return finish("timeout")
                raise
            except ComfyApiRequestError as exc:
                check()
                # ComfyUI can stall HTTP while loading large checkpoints; retry transient disconnects until deadline.
                if exc.status is not None:
                    raise
                if self._recorded_instance(document, expected=instance).generation != instance.generation:
                    raise ComfyWorkflowConflict("The owning ComfyUI process generation changed") from exc
                if time.monotonic() >= deadline:
                    return finish("timeout")
                continue
            check()
            # A stop/restart during HTTP must not attribute the replacement's
            # observations to the old process or claim its outputs are saved.
            if self._recorded_instance(document, expected=instance).generation != instance.generation:
                raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
            latest = self.operation_store.load(operation_id)
            if latest.generation != current.generation:
                raise ComfyWorkflowConflict("The owning Comfy operation generation changed")
            if latest.revision != current.revision:
                # Cancellation/refresh may have committed during the read.
                # Re-read its authoritative outcome before considering this observation.
                continue
            job = observed["job"]
            status = job.get("status") if isinstance(job, Mapping) else None
            states = {"pending": "queued", "queued": "queued", "running": "active",
                      "in_progress": "active", "active": "active", "completed": "completed",
                      "failed": "failed", "error": "failed", "cancelled": "cancelled", "canceled": "cancelled"}
            state = states.get(status) if isinstance(status, str) else None
            if state is None:
                record = observed["history_record"]
                terminal, failure = _history_terminal(record) if isinstance(record, Mapping) else (False, None)
                queue = observed["queue"] or {}
                state = ("failed" if failure else "completed") if terminal else (
                    "active" if prompt_id in _prompt_ids(queue.get("queue_running", ())) else
                    "queued" if prompt_id in _prompt_ids(queue.get("queue_pending", ())) else "indeterminate")
            observation = {"state": state, "progress_fraction": _progress_fraction(job)}
            if state in {"completed", "failed", "cancelled"}:
                return finish("terminal", refresh_required=True)
            if state == "indeterminate":
                return finish("indeterminate")

    def preview(self, operation_id: str, *, owner_id: str, generation: str | None = None,
                check_active=lambda: None) -> dict[str, Any]:
        from .comfy_preview import observe_preview

        operation_id = _identifier(operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES)
        check_active()
        current = self.operation_store.load(operation_id)
        document, _failure, _lifecycle = _validate_comfy_document(current)
        if document["owner_id"] != owner_id:
            raise KeyError("Comfy preview operation is not owned by this principal")
        if generation is not None and generation != current.generation:
            raise ComfyWorkflowConflict("The owning Comfy operation generation changed")
        empty = {"operation_id": operation_id, "generation": current.generation,
                 "state": document["state"], "reason": "finished", "node_id": None,
                 "progress_fraction": None, "image": None}
        if document["state"] in _TERMINAL_STATES:
            return empty
        if not document["prompt_id"]:
            return {**empty, "reason": "no_frame"}
        instance = self._recorded_instance(document)
        if instance.generation != document["worker_generation"]:
            raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
        observed = observe_preview(instance, prompt_id=document["prompt_id"],
            client_id=document["client_id"], check_active=check_active)
        check_active()
        if self._recorded_instance(document, expected=instance).generation != instance.generation:
            raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
        latest = self.operation_store.load(operation_id)
        final, _failure, _lifecycle = _validate_comfy_document(latest)
        if latest.generation != current.generation or final["prompt_id"] != document["prompt_id"]:
            raise ComfyWorkflowConflict("The owning Comfy operation identity changed")
        if final["state"] in _TERMINAL_STATES:
            return {**empty, "state": final["state"]}
        return {**empty, **observed, "state": final["state"]}

    def refresh(self, operation_id: str, *, check_active=lambda: None, client_factory=None,
                nonblocking: bool = False) -> ProductOperationSnapshot:
        operation_id = _identifier(
            operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES
        )
        if not callable(check_active) or (client_factory is not None and not callable(client_factory)):
            raise TypeError("Comfy observation hooks must be callable")
        if type(nonblocking) is not bool:
            raise TypeError("Comfy fence deferral must be boolean")
        check_active()
        with _SUBMISSION_FENCES.hold(operation_id, blocking=not nonblocking):
            return self._refresh_fenced(operation_id, check_active=check_active, client_factory=client_factory)

    def _refresh_fenced(self, operation_id: str, *, check_active=lambda: None, client_factory=None,
                        cancellation_outcome=None) -> ProductOperationSnapshot:
        check_active()
        current = self.operation_store.load(operation_id)
        document, _failure, _lifecycle = _validate_comfy_document(current)
        if document["state"] in _TERMINAL_STATES and not (
                document['state'] == 'indeterminate' and isinstance(document['prompt_id'], str)):
            if (
                document["state"] != "indeterminate"
                and document["cleanup_truth"] != "known"
            ):
                current = self._persist_terminal_cleanup(
                    current,
                    release_reason=f"comfy_{document['state']}_observed",
                )
            elif document["state"] != "indeterminate":
                self._release_resource_lease(
                    operation_id, f"comfy_{document['state']}_observed"
                )
            return self._project_snapshot(current)
        self._renew_resource_lease(operation_id)
        prompt_id = document["prompt_id"]
        if not isinstance(prompt_id, str):
            recovered = self._recover_confirmed_worker_stop(current)
            if recovered is not None:
                return recovered
            return self._project_snapshot(
                self._indeterminate(
                    current,
                    "comfy.submission_indeterminate",
                    "A durable reservation exists without a confirmed prompt ID",
                )
            )
        try:
            instance = self._recorded_instance(document)
        except ComfyWorkflowConflict:
            recovered = self._recover_confirmed_worker_stop(current)
            if recovered is None:
                raise
            return recovered
        if instance.generation != document["worker_generation"]:
            if document["state"] == "cancel_requested":
                raise ComfyWorkflowConflict("The owning ComfyUI process generation changed")
            return self._project_snapshot(
                self._fail(
                    current,
                    "comfy.worker_generation_changed",
                    "The owning ComfyUI process generation changed",
                )
            )
        client = self._client(instance) if client_factory is None else client_factory(instance)
        if not isinstance(client, ComfyPrivateApiClient) or client.instance != instance:
            raise ComfyWorkflowConflict("Comfy collection client differs from its exact instance")
        check_active()
        history = client.history(prompt_id)
        check_active()
        self._recorded_instance(document, expected=instance)
        record = history.get(prompt_id)
        if isinstance(record, Mapping):
            terminal, failure_code = _history_terminal(record)
            interrupted = document["state"] == "cancel_requested" and _history_interrupted(record)
            if terminal and failure_code is not None and not interrupted:
                return self._project_snapshot(
                    self._fail(current, failure_code, _history_failure_message(record))
                )
            if terminal and failure_code is None:
                return self._complete(current, client, prompt_id, history, check_active=check_active)
        job = client.job(prompt_id)
        check_active()
        fraction = _progress_fraction(job)
        queue = client.queue()
        check_active()
        running = prompt_id in _prompt_ids(queue.get("queue_running", ()))
        pending = prompt_id in _prompt_ids(queue.get("queue_pending", ()))
        if document["state"] == "cancel_requested":
            # An interrupt is merely acknowledged until this exact prompt
            # leaves the owning generation's running and pending queues.
            self._recorded_instance(document, expected=instance)
            if running or pending:
                self._mark_reconciled(current)
                return self._project_snapshot(current)
            # Native queue removal and history publication share one mutex.
            # The earlier history can be stale if completion raced this queue read.
            history = client.history(prompt_id)
            check_active()
            self._recorded_instance(document, expected=instance)
            final_record = history.get(prompt_id)
            if isinstance(final_record, Mapping):
                terminal, failure_code = _history_terminal(final_record)
                if terminal and failure_code is None:
                    return self._complete(current, client, prompt_id, history, check_active=check_active)
                if terminal and not _history_interrupted(final_record):
                    return self._project_snapshot(
                        self._fail(current, failure_code, _history_failure_message(final_record))
                    )
            outcome = dict(cancellation_outcome or {
                "cancelled": True, "strategy": "exact_prompt_exit_confirmed",
            })
            outcome["confirmation"] = "exact_prompt_not_running_or_queued"
            return self._finish_cancelled(current, instance, prompt_id, outcome)
        updated = _clone(document)
        changed_at = _now_after(current.updated_at_ns)
        updated["state"] = "running" if running else "pending" if pending else "indeterminate"
        updated["phase"] = "progress"
        updated["progress_truth"] = "known" if fraction is not None else "unknown"
        updated["progress_fraction"] = fraction
        _set_phase(updated, "progress", "in_progress", changed_at)
        saved = self.operation_store.save(
            operation_id,
            updated,
            expected_revision=current.revision,
            command_id=f"comfy-refresh-{operation_id}-{current.revision}",
            changed_at_ns=changed_at,
        )
        self._mark_reconciled(saved)
        return self._project_snapshot(saved)

    def _complete(
        self,
        current: JobDocumentSnapshot,
        client: ComfyPrivateApiClient,
        prompt_id: str,
        history: Mapping[str, Any],
        *, check_active=lambda: None,
    ) -> ProductOperationSnapshot:
        check_active()
        operation_id = current.document_id
        document, _failure, _lifecycle = _validate_comfy_document(current)
        descriptors = client.output_descriptors(prompt_id, history)
        if len(descriptors) > MAX_COMFY_OUTPUTS_PER_OPERATION:
            raise ComfyApiRequestError(
                "Comfy output count exceeds the per-operation limit"
            )
        temporary_paths = []
        staged_outputs = []
        artifact_ids = []
        output_receipts = []
        input_lineage_references = {}
        created_references = []
        created_artifact_ids = []
        staged_size_bytes = 0
        try:
            # Validate the complete bounded batch before publishing any artifact.
            for index, descriptor in enumerate(descriptors):
                remaining_bytes = (
                    self.artifact_store.max_artifact_bytes - staged_size_bytes
                )
                if remaining_bytes < 1:
                    raise ComfyApiRequestError(
                        "Comfy output batch exceeds the aggregate byte limit"
                    )
                file_descriptor, temporary_name = tempfile.mkstemp(
                    prefix=".comfy-output-",
                    suffix=".part",
                    dir=self.artifact_store.temporary_root,
                )
                temporary = self.artifact_store.temporary_root / os.path.basename(
                    temporary_name
                )
                temporary_paths.append(temporary)
                with os.fdopen(file_descriptor, "wb") as stream:
                    shape_capture = _OutputShapeCapture(stream, check_active)
                    receipt = client.stream_output(
                        descriptor,
                        shape_capture,
                        maximum=remaining_bytes,
                    )
                    stream.flush()
                    os.fsync(stream.fileno())
                if shape_capture.size_bytes != receipt.size_bytes:
                    raise ComfyApiRequestError(
                        "Comfy output receipt size differs from the accepted stream"
                    )
                staged_size_bytes += receipt.size_bytes
                metadata: dict[str, Any] = {
                    "technical_validation": "media_signature_verified"
                }
                if receipt.media_type == "image/png":
                    metadata.update(
                        _png_shape_metadata(
                            header=shape_capture.header,
                            trailer=shape_capture.trailer,
                            size_bytes=shape_capture.size_bytes,
                        )
                    )
                    metadata.update(
                        _png_embedded_identity_metadata(
                            temporary,
                            expected_size_bytes=receipt.size_bytes,
                            expected_sha256=receipt.sha256,
                        )
                    )
                    metadata["technical_validation"] = "png_ihdr_iend_verified"
                staged_outputs.append(
                    (index, descriptor, temporary, receipt, metadata)
                )

            self._recorded_instance(document, expected=client.instance)

            for index, descriptor, temporary, receipt, metadata in staged_outputs:
                check_active()
                expected_artifact_id = "sha256:" + receipt.sha256
                manifest = self.artifact_store.get(expected_artifact_id)
                if manifest is None:
                    try:
                        manifest, artifact_created = self.artifact_store.ensure_file(
                            temporary,
                            media_type=receipt.media_type,
                            producer="comfyui",
                            parent_artifact_ids=tuple(dict.fromkeys(
                                fact["artifact_id"] for fact in _document_input_artifacts(document)
                                if fact["artifact_id"] != expected_artifact_id)),
                            operation_id=operation_id,
                            job_id=document["job_id"],
                            provenance={
                                "engine": "ComfyUI",
                                "prompt_id": prompt_id,
                                "instance_id": document["instance_id"],
                                "worker_generation": document["worker_generation"],
                                "descriptor": descriptor.as_dict(),
                                "workflow_sha256": document["workflow_sha256"],
                                "source_sha256": receipt.sha256,
                            },
                            metadata=metadata,
                            created_at_ns=current.created_at_ns,
                            expected_sha256=receipt.sha256,
                            expected_size_bytes=receipt.size_bytes,
                        )
                    except ProductArtifactConflict:
                        # A concurrent or cross-domain writer may already own
                        # immutable metadata for these exact content bytes.
                        manifest = self.artifact_store.verify(expected_artifact_id)
                    else:
                        if artifact_created:
                            created_artifact_ids.append(manifest.artifact_id)
                else:
                    manifest = self.artifact_store.verify(expected_artifact_id)
                if (
                    manifest.size_bytes != receipt.size_bytes
                    or not same_verified_media_type(manifest.media_type, receipt.media_type)
                ):
                    raise ProductArtifactConflict(
                        "existing Comfy output has incompatible artifact metadata"
                    )
                reference_id = "comfy-ref-" + hashlib.sha256(
                    f"{operation_id}\0{manifest.artifact_id}\0{index}".encode("utf-8")
                ).hexdigest()[:32]
                _reference, reference_created = self.artifact_store.ensure_reference(
                    ProductArtifactReference(
                        reference_id=reference_id,
                        artifact_id=manifest.artifact_id,
                        owner_kind="operation",
                        owner_id=operation_id,
                        purpose="comfy.output",
                        created_at_ns=current.created_at_ns,
                        retain_until_ns=None,
                    )
                )
                if reference_created:
                    created_references.append((reference_id, manifest.artifact_id))
                # Reused CAS bytes keep their original immutable provenance.
                # Retain this operation's additional inputs just like its output
                # references, without fabricating parent edges or content cycles.
                for fact in _document_input_artifacts(document):
                    input_id = fact["artifact_id"]
                    if (input_id == manifest.artifact_id or input_id in manifest.parent_artifact_ids
                            or input_id in input_lineage_references):
                        continue
                    lineage_reference_id = "comfy-input-lineage-" + hashlib.sha256(
                        f"{operation_id}\0{input_id}".encode("utf-8")
                    ).hexdigest()[:32]
                    _reference, created = self.artifact_store.ensure_reference(
                        ProductArtifactReference(
                            reference_id=lineage_reference_id, artifact_id=input_id,
                            owner_kind="operation", owner_id=operation_id,
                            purpose="comfy.input_lineage", created_at_ns=current.created_at_ns,
                            retain_until_ns=None,
                        )
                    )
                    if created:
                        created_references.append((lineage_reference_id, input_id))
                    input_lineage_references[input_id] = lineage_reference_id
                if manifest.artifact_id not in artifact_ids:
                    artifact_ids.append(manifest.artifact_id)
                receipt_metadata = dict(metadata)
                embedded_comfy_png = metadata.get("embedded_comfy_png")
                if isinstance(embedded_comfy_png, Mapping):
                    prompt_facts = embedded_comfy_png.get("prompt")
                    if isinstance(prompt_facts, Mapping):
                        receipt_metadata["embedded_prompt_matches_submission"] = (
                            prompt_facts.get("canonical_sha256")
                            == document["workflow_sha256"]
                        )
                output_receipts.append(
                    {
                        "index": index,
                        "artifact_id": manifest.artifact_id,
                        "reference_id": reference_id,
                        "descriptor": descriptor.as_dict(),
                        "media_type": receipt.media_type,
                        "size_bytes": receipt.size_bytes,
                        "sha256": receipt.sha256,
                        **receipt_metadata,
                    }
                )
        except BaseException as publication_error:
            try:
                _rollback_comfy_output_publication(
                    self.artifact_store,
                    created_references,
                    created_artifact_ids,
                )
            except BaseException as cleanup_error:
                cleanup_error.add_note(
                    "Comfy output publication also failed before rollback completed"
                )
                raise cleanup_error from publication_error
            raise
        finally:
            for temporary in temporary_paths:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        updated = _clone(document)
        changed_at = _now_after(current.updated_at_ns)
        updated["state"] = "completed"
        updated["phase"] = "complete"
        updated["progress_truth"] = "known"
        updated["progress_fraction"] = 1.0
        updated["artifact_ids"] = artifact_ids
        updated["cleanup_truth"] = "unknown"
        input_lineage = [
            {
                "artifact_id": fact["artifact_id"],
                "node_id": fact["node_id"],
                "input_name": fact["input_name"],
            }
            for fact in _document_input_artifacts(document)
        ]
        updated["final_receipt"] = {
            "prompt_id": prompt_id,
            "artifact_ids": artifact_ids,
            "outputs": output_receipts,
            "input_lineage_references": [
                {"artifact_id": identity, "reference_id": reference}
                for identity, reference in sorted(input_lineage_references.items())
            ],
            "technical_validation": "media_signature_verified",
            "perceptual_review": "not_run",
            "private_worker_cleanup": "not_applicable_until_instance_stop",
            "input_artifacts": input_lineage,
            "input_staging": "release_pending" if input_lineage else "not_applicable",
            "input_artifact_pins": (
                "release_pending" if input_lineage else "not_applicable"
            ),
        }
        _set_phase(updated, "progress", "completed", changed_at)
        _set_phase(updated, "persist", "completed", changed_at)
        _set_phase(updated, "verify", "completed", changed_at)
        _set_phase(
            updated,
            "review",
            "not_applicable",
            changed_at,
            "comfy.perceptual_review_not_run",
        )
        _set_phase(updated, "complete", "completed", changed_at)
        owned_outputs = self._owned_output_receipts(updated)
        updated["final_receipt"]["private_output_copies"] = (
            "release_pending" if owned_outputs else "retained_unowned"
        )
        needs_cleanup = (self.resource_authority is not None
                         or isinstance(self.instances, PrivateWorkerComfyInstanceProvider)
                         or bool(input_lineage) or bool(owned_outputs))
        if not needs_cleanup:
            updated["cleanup_truth"] = "known"
            updated["final_receipt"]["workflow_resource_lease"] = "not_applicable"
            _set_phase(
                updated,
                "cleanup",
                "not_applicable",
                changed_at,
                "comfy.instance_lifecycle_owned_separately",
            )
        else:
            updated["final_receipt"]["workflow_resource_lease"] = "release_pending"
            _set_phase(
                updated,
                "cleanup",
                "in_progress",
                changed_at,
                "comfy.workflow_resource_lease_release_pending",
            )
        try:
            check_active()
            self._recorded_instance(document, expected=client.instance)
            saved = _save_exact_comfy_document(
                self.operation_store,
                operation_id,
                updated,
                expected_revision=current.revision,
                command_id=f"comfy-complete-{operation_id}-{current.revision}",
                changed_at_ns=changed_at,
            )
        except _ComfyDocumentOutcomeUnknown:
            raise
        except BaseException as completion_error:
            try:
                _rollback_comfy_output_publication(
                    self.artifact_store,
                    created_references,
                    created_artifact_ids,
                )
            except BaseException as cleanup_error:
                cleanup_error.add_note(
                    "Comfy durable completion also failed before output rollback completed"
                )
                raise cleanup_error from completion_error
            raise
        if needs_cleanup:
            saved = self._persist_terminal_cleanup(
                saved,
                release_reason="comfy_completed_confirmed",
            )
        self._mark_reconciled(saved)
        self._log(
            "comfy.workflow.completed",
            operation_id,
            client.instance,
            "completed",
            {"prompt_id": prompt_id, "artifact_count": len(artifact_ids)},
        )
        return self._project_snapshot(saved)

    def queue_observations(self, operation_ids: Sequence[str], *, check_active=None) -> Mapping[str, Any]:
        """One queue snapshot per instance for an explicit bounded list of owned runs."""
        if not 1 <= len(operation_ids) <= 25 or len(set(operation_ids)) != len(operation_ids):
            raise ValueError("Choose 1 to 25 distinct Comfy operations")
        entries = []
        queues = {}
        # Validate every document before contacting any runtime. Retain only
        # small identity facts, not 25 workflow graph payloads in memory.
        for operation_id in operation_ids:
            if check_active is not None:
                check_active()
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(current)
            entries.append({"operation_id": operation_id, "instance_id": document["instance_id"],
                "worker_generation": document["worker_generation"], "source_revision": current.revision,
                "queue_state": "terminal" if document["state"] in _TERMINAL_STATES - {"indeterminate"} else "unconfirmed",
                "prompt_id": document["prompt_id"]})
        for entry in entries:
            if check_active is not None:
                check_active()
            if entry["queue_state"] == "terminal" or not isinstance(entry["prompt_id"], str):
                continue
            try:
                instance = self.instances.resolve(entry["instance_id"])
            except ComfyWorkflowConflict:
                continue  # Instance not ready: this run stays unconfirmed; others still resolve.
            if instance.generation != entry["worker_generation"]:
                continue
            key = (instance.instance_id, instance.generation)
            if key not in queues:
                queue = self._client(instance).queue()
                queues[key] = (_prompt_ids(queue["queue_running"]), _prompt_ids(queue["queue_pending"]))
            running, pending = queues[key]
            entry["queue_state"] = ("running" if entry["prompt_id"] in running else
                                    "pending" if entry["prompt_id"] in pending else "not_queued")
        # Invalidate facts changed while the snapshot was read. No stale entry
        # should appear eligible for removal in the UI.
        for entry in entries:
            if check_active is not None:
                check_active()
            current = self.operation_store.load(entry["operation_id"])
            if current.revision != entry["source_revision"]:
                entry["queue_state"] = "unconfirmed"
            elif entry["queue_state"] in {"pending", "running", "not_queued"}:
                try:
                    generation = self.instances.resolve(entry["instance_id"]).generation
                except ComfyWorkflowConflict:
                    generation = None
                if generation != entry["worker_generation"]:
                    entry["queue_state"] = "unconfirmed"
            del entry["prompt_id"]
        return {"entries": entries, "snapshot_count": len(queues), "mutates_runtime": False}

    def clear_pending(self, operation_id: str, *, check_active=None) -> Mapping[str, Any]:
        operation_id = _identifier(operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES)
        with _SUBMISSION_FENCES.hold(operation_id):
            if check_active is not None:
                check_active()
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(current)

            def skipped(reason, snapshot=current):
                return {"operation": self._project_snapshot(snapshot).as_dict(), "cleared": False, "reason": reason}

            if document["state"] in _TERMINAL_STATES:
                return skipped("already_terminal" if document["state"] != "indeterminate" else "not_pending")
            instance = self.instances.resolve(document["instance_id"])
            if instance.generation != document["worker_generation"]:
                raise ComfyWorkflowConflict("Pending deletion cannot cross a Comfy process generation")
            prompt_id = document["prompt_id"]
            client = self._client(instance)
            if prompt_id not in _prompt_ids(client.queue()["queue_pending"]):
                return skipped("not_pending")
            if check_active is not None:
                check_active()
            if self.instances.resolve(instance.instance_id).generation != instance.generation:
                raise ComfyWorkflowConflict("Pending deletion cannot cross a Comfy process generation")
            requested = self._request_cancel(current)
            outcome = client.clear_pending(prompt_id)
            if self.instances.resolve(instance.instance_id).generation != instance.generation:
                raise ComfyWorkflowConflict("Comfy process changed during pending deletion; refresh status")
            if not outcome["cancelled"]:
                # A queued job may start/finish before the exact delete. Restore
                # its prior state under the same operation fence; never claim
                # cancellation or release its inputs/resources in this case.
                restored = self.operation_store.save(operation_id, current.document,
                    expected_revision=requested.revision, command_id=f"comfy-pending-skip-{operation_id}-{requested.revision}",
                    changed_at_ns=_now_after(requested.updated_at_ns))
                self._mark_reconciled(restored)
                return skipped(outcome["strategy"], restored)
            saved = self._finish_cancelled(requested, instance, prompt_id, outcome)
            return {"operation": saved.as_dict(), "cleared": True, "reason": "cleared"}

    def forget_history(self, operation_id: str, *, check_active=None) -> Mapping[str, Any]:
        """Delete the upstream history record of one finished, cleaned-up owned run.

        AR's durable operation document stays the archive; only ComfyUI's
        disposable in-process history entry for the exact prompt is removed.
        """
        operation_id = _identifier(operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES)
        with _SUBMISSION_FENCES.hold(operation_id):
            if check_active is not None:
                check_active()
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(current)

            def result(reason, forgotten=False):
                return {"operation": self._project_snapshot(current).as_dict(), "forgotten": forgotten, "reason": reason}

            if document["state"] not in _TERMINAL_STATES - {"indeterminate"}:
                return result("not_finished")
            if document["cleanup_truth"] != "known":
                return result("cleanup_pending")
            prompt_id = document["prompt_id"]
            if not isinstance(prompt_id, str):
                return result("no_prompt")
            try:
                instance = self.instances.resolve(document["instance_id"])
            except ComfyWorkflowConflict:
                return result("instance_unavailable")
            if instance.generation != document["worker_generation"]:
                # The record lived in the replaced process and is already gone.
                return result("process_replaced")
            client = self._client(instance)
            if prompt_id not in client.history(prompt_id):
                return result("not_present")
            if check_active is not None:
                check_active()
            if self.instances.resolve(instance.instance_id).generation != instance.generation:
                raise ComfyWorkflowConflict("Comfy process changed before history cleanup; check the run again")
            client.forget_history(prompt_id)
            if self.instances.resolve(instance.instance_id).generation != instance.generation:
                raise ComfyWorkflowConflict("Comfy process changed during history cleanup; check the run again")
            self._log("comfy.workflow.upstream_history_forgotten", operation_id, instance, "completed",
                      {"prompt_id": prompt_id})
            return result("forgotten", True)

    def free_memory(self, instance_id: str | None = None, *, unload_models: bool = True,
                    free_memory: bool = True, check_active=None) -> Mapping[str, Any]:
        """Unload models / free cached memory on an idle AR-dedicated instance."""
        instance = self.instances.resolve(instance_id)
        if not instance.dedicated:
            raise ComfyWorkflowConflict("Model unloading is limited to an AR-dedicated Comfy instance")
        client = self._client(instance)
        queue = client.queue()
        if _prompt_ids(queue["queue_running"]) or _prompt_ids(queue["queue_pending"]):
            raise ComfyWorkflowConflict("Comfy still has running or queued work; unload models when it is idle")
        if check_active is not None:
            check_active()
        if self.instances.resolve(instance.instance_id).generation != instance.generation:
            raise ComfyWorkflowConflict("Comfy process changed; check the instance again")
        outcome = client.free_memory(unload_models=unload_models, free_memory=free_memory)
        if self.instances.resolve(instance.instance_id).generation != instance.generation:
            raise ComfyWorkflowConflict("Comfy process changed during model unloading; check the instance again")
        self._log("comfy.instance.memory_release_requested", f"instance-{instance.instance_id}", instance, "completed",
                  {"unload_models": unload_models, "free_memory": free_memory})
        return {"instance_id": instance.instance_id, "worker_generation": instance.generation,
                "requested": {"unload_models": unload_models, "free_memory": free_memory},
                "acknowledged": outcome["acknowledged"], "applied_by": "comfy_prompt_worker",
                "mutates_runtime": True}

    def cancel(self, operation_id: str) -> ProductOperationSnapshot:
        operation_id = _identifier(
            operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES
        )
        with _SUBMISSION_FENCES.hold(operation_id):
            return self._cancel_fenced(operation_id)

    def _cancel_fenced(self, operation_id: str) -> ProductOperationSnapshot:
        current = self.operation_store.load(operation_id)
        document, _failure, _lifecycle = _validate_comfy_document(current)
        if document["state"] in _TERMINAL_STATES:
            if (
                document["state"] != "indeterminate"
                and document["cleanup_truth"] != "known"
            ):
                current = self._persist_terminal_cleanup(
                    current,
                    release_reason=f"comfy_{document['state']}_cancel_observed",
                )
            return self._project_snapshot(current)
        prompt_id = document["prompt_id"]
        if not isinstance(prompt_id, str):
            raise ComfyWorkflowConflict("Comfy submission has no confirmed prompt ID")
        requested_snapshot = self._request_cancel(current)
        requested = requested_snapshot.document
        instance = self._recorded_instance(requested)
        if instance.generation != requested["worker_generation"]:
            raise ComfyWorkflowConflict("Exact cancellation cannot cross a ComfyUI process generation")
        outcome = self._client(instance).cancel(prompt_id)
        self._recorded_instance(requested, expected=instance)
        if not outcome.get("cancelled") and outcome.get("strategy") == "already_terminal":
            return self._refresh_fenced(operation_id)
        return self._refresh_fenced(operation_id, cancellation_outcome=outcome)

    def _request_cancel(self, current: JobDocumentSnapshot) -> JobDocumentSnapshot:
        operation_id = current.document_id
        requested = _clone(current.document)
        changed_at = _now_after(current.updated_at_ns)
        requested["state"] = "cancel_requested"
        requested["phase"] = "cancel"
        requested["cancellation_truth"] = "unknown"
        _set_phase(requested, "cancel", "in_progress", changed_at)
        requested_snapshot = self.operation_store.save(
            operation_id,
            requested,
            expected_revision=current.revision,
            command_id=f"comfy-cancel-request-{operation_id}-{current.revision}",
            changed_at_ns=changed_at,
        )
        self._mark_reconciled(requested_snapshot)
        return requested_snapshot

    def _finish_cancelled(self, requested_snapshot: JobDocumentSnapshot, instance: ComfyPrivateInstance,
                          prompt_id: str, outcome: Mapping[str, Any]) -> ProductOperationSnapshot:
        operation_id = requested_snapshot.document_id
        cancelled = _clone(requested_snapshot.document)
        completed_at = _now_after(requested_snapshot.updated_at_ns)
        cancelled["state"] = "cancelled"
        cancelled["phase"] = "cancel"
        cancelled["cancellation_truth"] = "known"
        input_lineage = [
            {
                "artifact_id": fact["artifact_id"],
                "node_id": fact["node_id"],
                "input_name": fact["input_name"],
            }
            for fact in _document_input_artifacts(cancelled)
        ]
        needs_cleanup = (self.resource_authority is not None
                         or isinstance(self.instances, PrivateWorkerComfyInstanceProvider)
                         or bool(input_lineage))
        cancelled["cleanup_truth"] = "unknown" if needs_cleanup else "known"
        cancelled["final_receipt"] = {
            "prompt_id": prompt_id,
            "cancellation": outcome,
            "artifact_ids": [],
            "input_artifacts": input_lineage,
            "input_staging": "release_pending" if input_lineage else "not_applicable",
            "input_artifact_pins": (
                "release_pending" if input_lineage else "not_applicable"
            ),
            "workflow_resource_lease": (
                "release_pending"
                if self.resource_authority is not None
                else "not_applicable"
            ),
        }
        _set_phase(cancelled, "cancel", "completed", completed_at)
        _set_phase(
            cancelled,
            "cleanup",
            "in_progress" if needs_cleanup else "not_applicable",
            completed_at,
            (
                "comfy.operation_owned_cleanup_pending"
                if needs_cleanup
                else "comfy.no_operation_owned_cleanup"
            ),
        )
        saved = self.operation_store.save(
            operation_id,
            cancelled,
            expected_revision=requested_snapshot.revision,
            command_id=f"comfy-cancelled-{operation_id}-{requested_snapshot.revision}",
            changed_at_ns=completed_at,
        )
        if needs_cleanup:
            saved = self._persist_terminal_cleanup(
                saved,
                release_reason="comfy_cancelled_confirmed",
            )
        self._mark_reconciled(saved)
        self._log(
            "comfy.workflow.cancelled",
            operation_id,
            instance,
            "cancelled",
            {"prompt_id": prompt_id, "strategy": outcome.get("strategy")},
        )
        return self._project_snapshot(saved)

    def reconcile_active_resource_operations(
        self,
        *,
        after_document_id: str | None = None,
        limit: int = 16,
        should_stop: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        """Observe one bounded page without importing workflow outputs.

        This is the lifecycle-monitor seam, not a second product-operation
        authority. It renews/releases exact activity ownership and may persist
        confirmed retired-worker failure/cancellation with owned cleanup.
        User/API refresh remains responsible for importing successful outputs.
        """

        if self.resource_authority is None:
            return {
                "enabled": False,
                "scanned": 0,
                "reconciled": 0,
                "retained_on_error": 0,
                "next_after_document_id": None,
                "cycle_complete": True,
                "stop_requested": False,
            }
        if should_stop is not None and not callable(should_stop):
            raise TypeError("should_stop must be callable or null")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_JOB_DOCUMENT_ENUMERATION_PAGE
        ):
            raise ValueError("reconciliation limit is invalid")
        page = self.operation_store.enumerate_current_checked(
            after_document_id=after_document_id,
            document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
            include_deleted=False,
            limit=limit,
        )
        reconciled = 0
        retained_on_error = 0
        skipped = 0
        scanned = 0
        last_document_id: str | None = None
        stop_requested = False
        for row in page:
            if should_stop is not None and should_stop():
                stop_requested = True
                break
            scanned += 1
            # Monitor and JSON callers need a document-id string, not JobDocumentPageCursor.
            last_document_id = row.document_id
            if row.snapshot is None:
                retained_on_error += 1
                note_failure(
                    "job_document.saved_record_damaged",
                    "A saved record failed its integrity check during reconcile; it was left as saved and not used.",
                    component="comfy_workflow_runtime",
                    error=row.error,
                    code="job_document.saved_record_damaged",
                    correlation={"document_id": row.document_id},
                    log=self.operation_log,
                    collection=COMFY_OPERATION_DOCUMENT_SCHEMA,
                )
                self._log(
                    "comfy.workflow.reconcile_retained",
                    row.document_id,
                    None,
                    "failed",
                    {
                        "error_type": type(row.error).__name__
                        if row.error is not None
                        else "JobDocumentIntegrityError"
                    },
                )
                continue
            snapshot = row.snapshot
            try:
                document, _failure, _lifecycle = _validate_comfy_document(snapshot)
                operation_id = document["operation_id"]
                record = self.resource_authority.get(operation_id)
                if (
                    record is None
                    or record.capability_id != "comfy.workflows"
                    or (
                        record.status == "released"
                        and (
                            document["state"] not in {"completed", "failed", "cancelled"}
                            or document["cleanup_truth"] == "known"
                        )
                    )
                ):
                    skipped += 1
                    continue
                self.reconcile_resource_operation(operation_id)
                reconciled += 1
            except (
                ComfyApiError,
                ComfyWorkflowRuntimeError,
                CreativeResourceLeaseError,
                JobDocumentError,
                KeyError,
                OSError,
                TypeError,
                ValueError,
            ) as exc:
                retained_on_error += 1
                self._log(
                    "comfy.workflow.reconcile_retained",
                    snapshot.document_id,
                    None,
                    "failed",
                    {"error_type": type(exc).__name__},
                )
        cycle_complete = not stop_requested and len(page) < limit
        return {
            "enabled": True,
            "scanned": scanned,
            "reconciled": reconciled,
            "skipped": skipped,
            "retained_on_error": retained_on_error,
            "next_after_document_id": (
                None if cycle_complete else last_document_id or after_document_id
            ),
            "cycle_complete": cycle_complete,
            "stop_requested": stop_requested,
        }

    def reconcile_resource_operation(self, operation_id: str) -> Mapping[str, Any]:
        """Observe exact activity; confirmed retired-worker recovery persists terminal truth."""

        operation_id = _identifier(
            operation_id, "operation_id", maximum=MAX_COMFY_OPERATION_ID_BYTES
        )
        if self.resource_authority is None:
            return {
                "operation_id": operation_id,
                "outcome": "disabled",
                "resource_status": "unmanaged",
            }
        with _SUBMISSION_FENCES.hold(operation_id):
            resource_record = self.resource_authority.get(operation_id)
            if resource_record is None:
                return {
                    "operation_id": operation_id,
                    "outcome": "skipped",
                    "resource_status": "absent",
                }
            if resource_record.capability_id != "comfy.workflows":
                raise ComfyWorkflowRuntimeError(
                    "operation is owned by a different creative capability"
                )
            current = self.operation_store.load(operation_id)
            document, _failure, _lifecycle = _validate_comfy_document(current)
            durable_state = document["state"]
            durable_terminal = durable_state in {"completed", "failed", "cancelled"}
            if resource_record.status == "released" and (
                not durable_terminal or document["cleanup_truth"] == "known"
            ):
                return {
                    "operation_id": operation_id,
                    "outcome": "skipped",
                    "resource_status": "released",
                }

            if durable_terminal:
                release_reason = f"durable_comfy_{durable_state}_observed"
                if document["cleanup_truth"] != "known":
                    self._persist_terminal_cleanup(current, release_reason=release_reason)
                else:
                    self._release_resource_lease(operation_id, release_reason)
                released = self.resource_authority.get(operation_id)
                return {
                    "operation_id": operation_id,
                    "outcome": "released",
                    "resource_status": released.status,
                    "terminal_truth": f"durable_{durable_state}",
                }

            prompt_id = document["prompt_id"]
            if not isinstance(prompt_id, str):
                recovered = self._recover_confirmed_worker_stop(current)
                if recovered is not None:
                    return {"operation_id": operation_id, "outcome": "released",
                            "resource_status": self.resource_authority.get(operation_id).status,
                            "terminal_truth": "recorded_worker_stop_" + recovered.state}
                renewed = self.resource_authority.renew_if_due(
                    operation_id, now_ns=max(time.time_ns(), 1)
                )
                return {
                    "operation_id": operation_id,
                    "outcome": "retained",
                    "resource_status": renewed.status,
                    "terminal_truth": "unconfirmed_without_prompt_id",
                }

            try:
                instance = self._recorded_instance(document)
            except ComfyWorkflowConflict:
                recovered = self._recover_confirmed_worker_stop(current)
                if recovered is None:
                    raise
                return {"operation_id": operation_id, "outcome": "released",
                        "resource_status": self.resource_authority.get(operation_id).status,
                        "terminal_truth": "recorded_worker_stop_" + recovered.state}
            if instance.generation != document["worker_generation"]:
                if durable_state == "cancel_requested":
                    renewed = self.resource_authority.renew_if_due(
                        operation_id, now_ns=max(time.time_ns(), 1)
                    )
                    return {"operation_id": operation_id, "outcome": "retained",
                            "resource_status": renewed.status,
                            "terminal_truth": "cancellation_exit_unconfirmed"}
                self._settle_workflow_load(operation_id)
                released = self.resource_authority.release(
                    operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason="comfy_worker_generation_changed_observed",
                )
                return {
                    "operation_id": operation_id,
                    "outcome": "released",
                    "resource_status": released.status,
                    "terminal_truth": "owning_process_generation_stopped",
                }

            renewed = self.resource_authority.renew_if_due(
                operation_id, now_ns=max(time.time_ns(), 1)
            )
            history = self._resource_client(instance).history(prompt_id)
            self._recorded_instance(document, expected=instance)
            private_record = history.get(prompt_id)
            if isinstance(private_record, Mapping):
                terminal, failure_code = _history_terminal(private_record)
                if terminal:
                    if durable_state == "cancel_requested":
                        queue = self._resource_client(instance).queue()
                        self._recorded_instance(document, expected=instance)
                        if (prompt_id in _prompt_ids(queue.get("queue_running", ()))
                                or prompt_id in _prompt_ids(queue.get("queue_pending", ()))):
                            return {"operation_id": operation_id, "outcome": "retained",
                                    "resource_status": renewed.status,
                                    "terminal_truth": "cancellation_exit_unconfirmed"}
                    interrupted = durable_state == "cancel_requested" and _history_interrupted(private_record)
                    reason = ("comfy_cancelled_observed" if interrupted else
                              "comfy_execution_failed_observed" if failure_code is not None else
                              "comfy_workflow_terminal_observed")
                    if interrupted:
                        self._finish_cancelled(current, instance, prompt_id, {
                            "cancelled": True, "strategy": "native_history_and_queue_confirmed",
                            "confirmation": "exact_prompt_not_running_or_queued",
                        })
                        released = self.resource_authority.get(operation_id)
                    elif failure_code is not None:
                        self._fail(current, failure_code, _history_failure_message(private_record))
                        released = self.resource_authority.get(operation_id)
                    else:
                        # Success still needs authorized output import. Retain
                        # its generation proof until collection is durable.
                        self._settle_workflow_load(operation_id)
                        released = self.resource_authority.release(
                            operation_id, now_ns=max(time.time_ns(), 1), reason=reason,
                        )
                    return {
                        "operation_id": operation_id,
                        "outcome": "released",
                        "resource_status": released.status,
                        "terminal_truth": (
                            "comfy_workflow_cancelled" if interrupted else
                            failure_code or "comfy_workflow_completed"
                        ),
                    }
            return {
                "operation_id": operation_id,
                "outcome": "retained",
                "resource_status": renewed.status,
                "terminal_truth": "not_observed",
            }

    def _fail(
        self, current: JobDocumentSnapshot, code: str, message: str
    ) -> JobDocumentSnapshot:
        document, _failure, _lifecycle = _validate_comfy_document(current)
        updated = _clone(document)
        changed_at = _now_after(current.updated_at_ns)
        updated["state"] = "failed"
        updated["phase"] = "fail"
        updated["failure"] = {
            "code": code,
            "message": message[:2048] or "Comfy workflow failed",
            "retryable": False,
            "truth_state": "known",
        }
        needs_cleanup = (self.resource_authority is not None
                         or isinstance(self.instances, PrivateWorkerComfyInstanceProvider)
                         or bool(_document_input_artifacts(updated)))
        updated["cleanup_truth"] = "unknown" if needs_cleanup else "known"
        _set_phase(updated, "fail", "failed", changed_at, code)
        _set_phase(
            updated,
            "cleanup",
            "in_progress" if needs_cleanup else "not_applicable",
            changed_at,
            (
                "comfy.operation_owned_cleanup_pending"
                if needs_cleanup
                else "comfy.no_operation_owned_cleanup"
            ),
        )
        saved = self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"comfy-failed-{current.document_id}-{current.revision}",
            changed_at_ns=changed_at,
        )
        if needs_cleanup:
            saved = self._persist_terminal_cleanup(
                saved,
                release_reason=f"{code}_confirmed",
            )
        self._mark_reconciled(saved)
        self._log(
            "comfy.workflow.failed",
            current.document_id,
            None,
            "failed",
            {"error_code": code, "message": message},
        )
        return saved

    def _indeterminate(
        self, current: JobDocumentSnapshot, code: str, message: str
    ) -> JobDocumentSnapshot:
        document, _failure, _lifecycle = _validate_comfy_document(current)
        updated = _clone(document)
        changed_at = _now_after(current.updated_at_ns)
        updated["state"] = "indeterminate"
        updated["phase"] = "fail"
        updated["failure"] = {
            "code": code,
            "message": message[:2048] or "Comfy workflow state is indeterminate",
            "retryable": False,
            "truth_state": "indeterminate",
        }
        _set_phase(updated, "fail", "failed", changed_at, code)
        saved = self.operation_store.save(
            current.document_id,
            updated,
            expected_revision=current.revision,
            command_id=f"comfy-indeterminate-{current.document_id}-{current.revision}",
            changed_at_ns=changed_at,
        )
        self._mark_reconciled(saved)
        self._log(
            "comfy.workflow.indeterminate",
            current.document_id,
            None,
            "failed",
            {"error_code": code, "message": message},
        )
        return saved

    def _log(
        self,
        event_type: str,
        operation_id: str,
        instance: ComfyPrivateInstance | None,
        outcome: str,
        details: Mapping[str, Any],
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="WARNING" if outcome == "failed" else "INFO",
            event_type=event_type,
            component="creator.comfy",
            message="Advanced one durable headless ComfyUI workflow boundary.",
            correlation={
                "operation_id": operation_id,
                "instance_id": None if instance is None else instance.instance_id,
                "worker_id": None if instance is None else instance.worker_id,
            },
            details=details,
            outcome=outcome,
            durable=True,
        )


__all__ = [
    "COMFY_OPERATION_DOCUMENT_SCHEMA",
    "COMFY_OPERATION_DOCUMENT_VERSION",
    "COMFY_SOURCE_AUTHORITY",
    "ComfyInstanceProvider",
    "ComfyWorkflowConflict",
    "ComfyWorkflowOperationSource",
    "ComfyWorkflowRuntime",
    "ComfyWorkflowRuntimeError",
    "PrivateWorkerComfyInstanceProvider",
]
