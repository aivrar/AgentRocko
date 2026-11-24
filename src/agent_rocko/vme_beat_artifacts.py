"""Strict CAS qualification for analyzed VME beat-source attachments.

This module is deliberately a consumer, not another authority.  Project-shape
and beat-event semantics live in :mod:`vme_core.audio_beat_attachments`; the
product layer contributes only immutable CAS integrity and producer-lineage
checks before handing documents to that pure qualifier.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from vme_core.audio_beat_analysis import (
    BEAT_ANALYSIS_BACKEND,
    BEAT_ANALYSIS_ENGINE_VERSION,
)
from vme_core.audio_beat_attachments import (
    AUDIO_BEAT_ARTIFACT_PRODUCER,
    AUDIO_BEAT_MAP_MEDIA_TYPE,
    AUDIO_BEAT_RECEIPT_MEDIA_TYPE,
    AudioBeatArtifactFacts,
    AudioBeatArtifactPairFacts,
    AudioBeatAttachmentRequest,
    QualifiedAudioBeatAttachment,
    collect_audio_beat_attachment_requests,
    qualify_audio_beat_attachment,
)

from .bounded_json import BoundedJsonError, loads_bounded_json
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactError,
    ProductArtifactManifest,
    ProductArtifactStore,
)


VME_BEAT_MAP_MEDIA_TYPE = AUDIO_BEAT_MAP_MEDIA_TYPE
VME_BEAT_RECEIPT_MEDIA_TYPE = AUDIO_BEAT_RECEIPT_MEDIA_TYPE
VME_BEAT_ARTIFACT_PRODUCER = AUDIO_BEAT_ARTIFACT_PRODUCER
VME_BEAT_MAP_MAX_BYTES = 6 * 1024 * 1024
VME_BEAT_RECEIPT_MAX_BYTES = 256 * 1024
VME_BEAT_SOURCE_MAX_BYTES = 8 * 1024 * 1024 * 1024

_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_VERIFIED_SOURCE_MANIFESTS = 10_000
_FORBIDDEN_DOCUMENT_KEYS = frozenset(
    {
        "cwd",
        "fencing_token",
        "file_path",
        "input_path",
        "output_path",
        "path",
        "paths",
        "relative_path",
        "source_file",
        "source_path",
        "temp_path",
        "temporary_path",
    }
)


class VmeBeatArtifactError(ValueError):
    """A requested beat attachment is not an exact qualified CAS product."""


@dataclass(frozen=True, slots=True)
class VmeBeatArtifactSummary:
    """Content-free public description of one qualified attachment."""

    source_id: str
    source_mode: str
    source_artifact_id: str
    beat_map_artifact_id: str
    processing_receipt_artifact_id: str
    operation_id: str
    request_sha256: str
    beat_count: int
    duration_seconds: float
    estimated_bpm: float | None
    frequency_focus: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_mode": self.source_mode,
            "source_artifact_id": self.source_artifact_id,
            "beat_map_artifact_id": self.beat_map_artifact_id,
            "processing_receipt_artifact_id": (
                self.processing_receipt_artifact_id
            ),
            "operation_id": self.operation_id,
            "request_sha256": self.request_sha256,
            "beat_count": self.beat_count,
            "duration_seconds": self.duration_seconds,
            "estimated_bpm": self.estimated_bpm,
            "frequency_focus": self.frequency_focus,
        }


@dataclass(frozen=True, slots=True)
class LoadedVmeBeatAttachments:
    """Immutable core attachments and their non-content render dependencies."""

    attachments: tuple[QualifiedAudioBeatAttachment, ...]
    summaries: tuple[VmeBeatArtifactSummary, ...]
    dependency_artifact_ids: tuple[str, ...]

    def public_summary(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "attachment_count": len(self.attachments),
            "attachments": [item.as_dict() for item in self.summaries],
            "dependency_artifact_ids": list(self.dependency_artifact_ids),
            "beat_content_inlined": False,
            "paths_exposed": False,
        }


@dataclass(frozen=True, slots=True)
class _VerifiedDocument:
    manifest: ProductArtifactManifest
    document: Mapping[str, Any]

    def core_facts(self) -> AudioBeatArtifactFacts:
        return AudioBeatArtifactFacts(
            artifact_id=self.manifest.artifact_id,
            media_type=self.manifest.media_type,
            size_bytes=self.manifest.size_bytes,
            producer=self.manifest.producer,
            operation_id=self.manifest.operation_id,
            parent_artifact_ids=self.manifest.parent_artifact_ids,
            document=self.document,
        )


def _cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise ProductArtifactCancellationError(
            "VME beat attachment qualification was cancelled"
        )


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise VmeBeatArtifactError(f"{field} must be an object")
    return value


def _reject_private_keys(value: Any, field: str) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise VmeBeatArtifactError(f"{field} contains a non-string key")
            normalized_key = key.casefold()
            if (
                normalized_key in _FORBIDDEN_DOCUMENT_KEYS
                or normalized_key.endswith("_path")
                or normalized_key.endswith("_paths")
                or normalized_key.endswith("_fencing_token")
            ):
                raise VmeBeatArtifactError(
                    f"{field} contains forbidden private key: {key}"
                )
            _reject_private_keys(item, f"{field}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_private_keys(item, f"{field}[{index}]")


def _require_artifact(
    artifacts: ProductArtifactStore,
    artifact_id: str,
    *,
    cancel_check: Callable[[], bool] | None,
) -> ProductArtifactManifest:
    _cancel(cancel_check)
    try:
        return artifacts.require(artifact_id)
    except KeyError:
        raise VmeBeatArtifactError(
            f"required VME beat artifact is absent: {artifact_id}"
        ) from None


def _source_manifest(
    manifest: ProductArtifactManifest,
    artifact_id: str,
    expected_size_bytes: int,
) -> ProductArtifactManifest:
    if (
        manifest.artifact_id != artifact_id
        or not manifest.media_type.startswith("audio/")
        or not 1 <= manifest.size_bytes <= VME_BEAT_SOURCE_MAX_BYTES
        or manifest.size_bytes != expected_size_bytes
    ):
        raise VmeBeatArtifactError(
            "VME beat source manifest does not match the project media identity"
        )
    return manifest


def _verified_source_mapping(
    value: Mapping[str, ProductArtifactManifest] | None,
) -> dict[str, ProductArtifactManifest]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("verified_source_manifests must be an object or null")
    if len(value) > _MAX_VERIFIED_SOURCE_MANIFESTS:
        raise VmeBeatArtifactError(
            "verified_source_manifests exceeds its entry bound"
        )
    result: dict[str, ProductArtifactManifest] = {}
    for key, manifest in value.items():
        if not isinstance(key, str) or _ARTIFACT_ID.fullmatch(key) is None:
            raise VmeBeatArtifactError(
                "verified_source_manifests contains an invalid artifact key"
            )
        if not isinstance(manifest, ProductArtifactManifest):
            raise VmeBeatArtifactError(
                "verified_source_manifests values must be artifact manifests"
            )
        if manifest.artifact_id != key:
            raise VmeBeatArtifactError(
                "verified source manifest key and identity differ"
            )
        result[key] = manifest
    return result


def _verify_source(
    artifacts: ProductArtifactStore,
    artifact_id: str,
    expected_size_bytes: int,
    *,
    cancel_check: Callable[[], bool] | None,
) -> ProductArtifactManifest:
    manifest = _require_artifact(
        artifacts,
        artifact_id,
        cancel_check=cancel_check,
    )
    _source_manifest(manifest, artifact_id, expected_size_bytes)
    try:
        verified = artifacts.verify(artifact_id, cancel_check=cancel_check)
    except ProductArtifactCancellationError:
        raise
    except ProductArtifactError as exc:
        raise VmeBeatArtifactError("VME beat source failed CAS verification") from exc
    if verified != manifest:
        raise VmeBeatArtifactError("VME beat source manifest changed during verification")
    return verified


def _read_document(
    artifacts: ProductArtifactStore,
    artifact_id: str,
    *,
    maximum_bytes: int,
    cancel_check: Callable[[], bool] | None,
) -> _VerifiedDocument:
    manifest = _require_artifact(
        artifacts,
        artifact_id,
        cancel_check=cancel_check,
    )
    if manifest.size_bytes > maximum_bytes:
        raise VmeBeatArtifactError("VME beat JSON artifact exceeds its byte limit")
    try:
        verified = artifacts.verify(artifact_id, cancel_check=cancel_check)
        content = b"".join(
            artifacts.iter_verified_range(
                verified,
                end_exclusive=verified.size_bytes,
                cancel_check=cancel_check,
            )
        )
    except ProductArtifactCancellationError:
        raise
    except ProductArtifactError as exc:
        raise VmeBeatArtifactError("VME beat JSON artifact failed CAS verification") from exc
    if verified != manifest or len(content) != verified.size_bytes:
        raise VmeBeatArtifactError("VME beat JSON artifact changed during delivery")
    try:
        parsed = loads_bounded_json(content, max_bytes=maximum_bytes)
    except (BoundedJsonError, RecursionError, UnicodeError, ValueError) as exc:
        raise VmeBeatArtifactError("VME beat artifact is not strict bounded JSON") from exc
    document = _mapping(parsed, "VME beat artifact")
    _reject_private_keys(document, "VME beat artifact")
    return _VerifiedDocument(verified, document)


def _strict_mapping(
    actual: Mapping[str, Any],
    expected: Mapping[str, Any],
    field: str,
) -> None:
    if dict(actual) != dict(expected):
        raise VmeBeatArtifactError(f"{field} does not match the qualified producer")


def _request_hash(value: Any) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise VmeBeatArtifactError("VME beat request_sha256 is invalid")
    return value


def _validate_pair_lineage(
    request: AudioBeatAttachmentRequest,
    source: ProductArtifactManifest,
    beat_map: _VerifiedDocument,
    receipt: _VerifiedDocument,
) -> tuple[str, str]:
    map_manifest = beat_map.manifest
    receipt_manifest = receipt.manifest
    map_document = beat_map.document
    receipt_document = receipt.document

    if (
        map_manifest.media_type != VME_BEAT_MAP_MEDIA_TYPE
        or receipt_manifest.media_type != VME_BEAT_RECEIPT_MEDIA_TYPE
        or map_manifest.producer != VME_BEAT_ARTIFACT_PRODUCER
        or receipt_manifest.producer != VME_BEAT_ARTIFACT_PRODUCER
    ):
        raise VmeBeatArtifactError("VME beat producer or media type is not qualified")
    operation_id = receipt_manifest.operation_id
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or receipt_manifest.job_id != "vme-beats:" + operation_id
        or receipt_document.get("operation_id") != operation_id
    ):
        raise VmeBeatArtifactError("VME beat operation/job lineage is inconsistent")
    if (
        not isinstance(map_manifest.operation_id, str)
        or not map_manifest.operation_id
        or map_manifest.job_id != "vme-beats:" + map_manifest.operation_id
    ):
        raise VmeBeatArtifactError("VME beat operation/job lineage is inconsistent")
    if map_manifest.parent_artifact_ids != (source.artifact_id,):
        raise VmeBeatArtifactError("VME beat map has incorrect source lineage")
    if receipt_manifest.parent_artifact_ids != (map_manifest.artifact_id,):
        raise VmeBeatArtifactError("VME beat receipt has incorrect map lineage")

    source_document = _mapping(map_document.get("source"), "beat map source")
    settings = _mapping(source_document.get("analysis"), "beat map source.analysis")
    receipt_settings = _mapping(receipt_document.get("settings"), "receipt settings")
    if (
        source_document.get("mode") != "audio_clip"
        or source_document.get("artifact_id") != source.artifact_id
        or source_document.get("input_bytes") != source.size_bytes
        or request.source_artifact_id != source.artifact_id
        or request.source_size_bytes != source.size_bytes
        or receipt_document.get("source_artifact_id") != source.artifact_id
        or receipt_document.get("beat_map_artifact_id") != map_manifest.artifact_id
        or dict(receipt_settings) != dict(settings)
    ):
        raise VmeBeatArtifactError("VME beat source/settings lineage is inconsistent")

    analysis = _mapping(receipt_document.get("analysis"), "receipt analysis")
    if (
        map_document.get("schema") != "vme.beat-map/2"
        or map_document.get("engine_version") != BEAT_ANALYSIS_ENGINE_VERSION
        or map_document.get("analysis_backend") != BEAT_ANALYSIS_BACKEND
        or analysis.get("engine_version") != BEAT_ANALYSIS_ENGINE_VERSION
        or analysis.get("analysis_backend") != BEAT_ANALYSIS_BACKEND
        or analysis.get("frequency_focus") != settings.get("frequency_focus")
        or receipt_document.get("service") != "vme.beats"
        or receipt_document.get("schema_version") != 1
    ):
        raise VmeBeatArtifactError("VME beat engine/settings identity is inconsistent")

    request_sha256 = _request_hash(receipt_document.get("request_sha256"))
    _strict_mapping(
        map_manifest.provenance,
        {
            "service": "vme.beats",
            "request_sha256": request_sha256,
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
        },
        "beat map provenance",
    )
    _strict_mapping(
        receipt_manifest.provenance,
        {"service": "vme.beats", "request_sha256": request_sha256},
        "beat receipt provenance",
    )
    _strict_mapping(
        map_manifest.metadata,
        {
            "artifact_kind": "vme_beat_map",
            "beat_count": map_document.get("beat_count"),
            "duration_seconds": map_document.get("duration"),
            "source_mode": "audio_clip",
        },
        "beat map metadata",
    )
    _strict_mapping(
        receipt_manifest.metadata,
        {"document_kind": "processing_receipt"},
        "beat receipt metadata",
    )
    if (
        analysis.get("duration") != map_document.get("duration")
        or analysis.get("beat_count") != map_document.get("beat_count")
        or analysis.get("estimated_bpm") != map_document.get("estimated_bpm")
        or analysis.get("truncated") != map_document.get("truncated")
        or receipt_document.get("h2_governed") is not True
        or receipt_document.get("cas_persisted") is not True
        or receipt_document.get("gpu_used") is not False
        or receipt_document.get("paths_exposed") is not False
    ):
        raise VmeBeatArtifactError("VME beat receipt does not describe the map exactly")
    return operation_id, request_sha256


def _append_dependency(
    values: list[str],
    seen: set[str],
    artifact_id: str,
) -> None:
    if artifact_id not in seen:
        seen.add(artifact_id)
        values.append(artifact_id)


def load_vme_beat_attachments(
    project: Mapping[str, Any],
    artifacts: ProductArtifactStore,
    *,
    cancel_check: Callable[[], bool] | None = None,
    verified_source_manifests: Mapping[str, ProductArtifactManifest] | None = None,
) -> LoadedVmeBeatAttachments:
    """Verify and qualify every strict analyzed beat source in ``project``.

    The per-call dictionaries are read-through deduplication only.  Map and
    receipt artifacts always reverify.  A caller that already verified source
    media in the same operation may pass its exact manifests to avoid hashing
    those source bytes twice.  No state or artifact content survives the call.
    """

    if not isinstance(project, Mapping):
        raise TypeError("project must be an object")
    if not isinstance(artifacts, ProductArtifactStore):
        raise TypeError("artifacts must be a ProductArtifactStore")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or null")
    _cancel(cancel_check)
    supplied_sources = _verified_source_mapping(verified_source_manifests)
    requests = collect_audio_beat_attachment_requests(project)
    source_cache: dict[str, ProductArtifactManifest] = {}
    document_cache: dict[str, _VerifiedDocument] = {}
    qualified: list[QualifiedAudioBeatAttachment] = []
    summaries: list[VmeBeatArtifactSummary] = []
    dependency_ids: list[str] = []
    dependency_seen: set[str] = set()

    for request in requests:
        _cancel(cancel_check)
        source = source_cache.get(request.source_artifact_id)
        if source is None:
            source = supplied_sources.get(request.source_artifact_id)
            if source is None:
                source = _verify_source(
                    artifacts,
                    request.source_artifact_id,
                    request.source_size_bytes,
                    cancel_check=cancel_check,
                )
            else:
                source = _source_manifest(
                    source,
                    request.source_artifact_id,
                    request.source_size_bytes,
                )
            source_cache[source.artifact_id] = source
        elif source.size_bytes != request.source_size_bytes:
            raise VmeBeatArtifactError(
                "one source artifact has conflicting project size identities"
            )

        map_artifact = document_cache.get(request.beat_map_artifact_id)
        if map_artifact is None:
            map_artifact = _read_document(
                artifacts,
                request.beat_map_artifact_id,
                maximum_bytes=VME_BEAT_MAP_MAX_BYTES,
                cancel_check=cancel_check,
            )
            document_cache[map_artifact.manifest.artifact_id] = map_artifact
        receipt_artifact = document_cache.get(
            request.processing_receipt_artifact_id
        )
        if receipt_artifact is None:
            receipt_artifact = _read_document(
                artifacts,
                request.processing_receipt_artifact_id,
                maximum_bytes=VME_BEAT_RECEIPT_MAX_BYTES,
                cancel_check=cancel_check,
            )
            document_cache[receipt_artifact.manifest.artifact_id] = receipt_artifact

        operation_id, request_sha256 = _validate_pair_lineage(
            request,
            source,
            map_artifact,
            receipt_artifact,
        )
        attachment = qualify_audio_beat_attachment(
            request,
            AudioBeatArtifactPairFacts(
                beat_map=map_artifact.core_facts(),
                processing_receipt=receipt_artifact.core_facts(),
            ),
        )
        qualified.append(attachment)
        map_document = map_artifact.document
        settings = _mapping(
            _mapping(map_document["source"], "beat map source")["analysis"],
            "beat map source.analysis",
        )
        bpm = map_document.get("estimated_bpm")
        summaries.append(
            VmeBeatArtifactSummary(
                source_id=request.source_id,
                source_mode=request.mode,
                source_artifact_id=source.artifact_id,
                beat_map_artifact_id=map_artifact.manifest.artifact_id,
                processing_receipt_artifact_id=receipt_artifact.manifest.artifact_id,
                operation_id=operation_id,
                request_sha256=request_sha256,
                beat_count=int(map_document["beat_count"]),
                duration_seconds=float(map_document["duration"]),
                estimated_bpm=None if bpm is None else float(bpm),
                frequency_focus=str(settings["frequency_focus"]),
            )
        )
        for artifact_id in (
            source.artifact_id,
            map_artifact.manifest.artifact_id,
            receipt_artifact.manifest.artifact_id,
        ):
            _append_dependency(dependency_ids, dependency_seen, artifact_id)

    _cancel(cancel_check)
    return LoadedVmeBeatAttachments(
        attachments=tuple(qualified),
        summaries=tuple(summaries),
        dependency_artifact_ids=tuple(dependency_ids),
    )


__all__ = [
    "LoadedVmeBeatAttachments",
    "VME_BEAT_ARTIFACT_PRODUCER",
    "VME_BEAT_MAP_MAX_BYTES",
    "VME_BEAT_MAP_MEDIA_TYPE",
    "VME_BEAT_RECEIPT_MAX_BYTES",
    "VME_BEAT_RECEIPT_MEDIA_TYPE",
    "VME_BEAT_SOURCE_MAX_BYTES",
    "VmeBeatArtifactError",
    "VmeBeatArtifactSummary",
    "load_vme_beat_attachments",
]
