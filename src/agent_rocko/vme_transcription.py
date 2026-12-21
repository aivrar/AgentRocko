"""Compose shared TTS transcription into typed VME subtitle clips.

This module is an in-process application-service adapter.  It owns no model,
worker, listener, Python environment, or media process.  The existing
``tts.transcribe`` operation and ``vme.timeline`` command authorities retain
their durable effect and project-mutation identities respectively.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .bounded_json import BoundedJsonError, loads_bounded_json
from .asr_choices import SELECTABLE_ASR_SIZES
from .log_failure_note import note_failure
from .optional_components import (
    optional_component_catalog_fingerprint,
    validate_optional_component_catalog,
)
from .product_artifacts import ProductArtifactError, ProductArtifactStore
from .vme_subtitles import (
    MAX_VME_SUBTITLE_CUES,
    VmeSubtitleError,
    normalize_subtitle_cues,
)


VME_TRANSCRIPTION_SCHEMA_VERSION = 1
MAX_VME_TRANSCRIPT_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_VME_TRANSCRIPT_WORDS = 50_000
MAX_VME_TRANSCRIPT_SEGMENTS = 10_000
VME_SUBTITLE_WORD_GROUP_MAX_CHARS = 84
VME_SUBTITLE_WORD_GROUP_MAX_SECONDS = 6.0
VME_SUBTITLE_WORD_GROUP_PAUSE_SECONDS = 0.75
VME_TRANSCRIPTION_WHISPER_SIZES = frozenset(SELECTABLE_ASR_SIZES)

_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*$")


class OptionalComponentStateObserver(Protocol):
    catalog: Mapping[str, Any]

    def observe(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class VmeTranscriptionReadiness:
    """Bounded optional-component truth used by the adapter status."""

    ready: bool
    lifecycle_state: str
    blockers: tuple[str, ...]
    component_change_token: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.ready, bool):
            raise TypeError("ready must be boolean")
        if self.lifecycle_state not in {
            "not_installed",
            "installed",
            "ready",
            "blocked",
            "deferred",
            "unknown",
        }:
            raise ValueError("lifecycle_state is invalid")
        blockers = tuple(self.blockers)
        if len(blockers) > 32 or len(set(blockers)) != len(blockers):
            raise ValueError("readiness blockers must be unique and bounded")
        if any(
            not isinstance(item, str)
            or not item
            or len(item.encode("utf-8")) > 128
            for item in blockers
        ):
            raise ValueError("readiness blocker is invalid")
        if self.ready != (not blockers and self.lifecycle_state == "ready"):
            raise ValueError("ready state and blockers disagree")
        if self.component_change_token is not None and (
            not isinstance(self.component_change_token, str)
            or not self.component_change_token
            or len(self.component_change_token.encode("utf-8")) > 256
        ):
            raise ValueError("component_change_token is invalid")
        object.__setattr__(self, "blockers", blockers)


def _target_matches(entry: Any, target: Mapping[str, Any]) -> bool:
    return bool(
        isinstance(entry, Mapping)
        and entry.get("status") == "installed"
        and (
            target["version"] is None
            or entry.get("installed_version") == target["version"]
        )
        and (
            target["ref"] is None or entry.get("installed_ref") == target["ref"]
        )
    )


def observe_vme_transcription_readiness(
    state_authority: OptionalComponentStateObserver,
) -> VmeTranscriptionReadiness:
    """Require one exact, qualified shared ``tts.whisper`` installation.

    Dependencies and shared groups are checked recursively against the same
    catalog/state snapshot.  This is observation only and never creates state.
    """

    if not callable(getattr(state_authority, "observe", None)):
        raise TypeError("state_authority must expose observe")
    raw_catalog = getattr(state_authority, "catalog", None)
    catalog = validate_optional_component_catalog(raw_catalog)
    fingerprint = optional_component_catalog_fingerprint(catalog)
    state = state_authority.observe()
    if not isinstance(state, Mapping):
        raise TypeError("optional-component observation must be an object")
    change_token = state.get("change_token")
    if not isinstance(change_token, str) or not change_token:
        change_token = None
    blockers: list[str] = []
    if state.get("catalog_changed") is True or state.get(
        "catalog_fingerprint"
    ) != fingerprint:
        blockers.append("component_catalog_changed")

    components = {item["id"]: item for item in catalog["components"]}
    groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}
    installed_components = state.get("components")
    installed_groups = state.get("shared_dependency_groups")
    if not isinstance(installed_components, Mapping) or not isinstance(
        installed_groups, Mapping
    ):
        raise TypeError("optional-component installed state is invalid")

    visiting: set[str] = set()
    visited: set[str] = set()

    def add(code: str) -> None:
        if code not in blockers and len(blockers) < 32:
            blockers.append(code)

    def require_component(component_id: str) -> None:
        if component_id in visited:
            return
        if component_id in visiting:
            add("component_dependency_cycle")
            return
        component = components.get(component_id)
        if component is None:
            add(f"component_missing:{component_id}")
            return
        visiting.add(component_id)
        target = component["target"]
        if target["qualification_status"] != "qualified":
            add(f"component_not_qualified:{component_id}")
        entry = installed_components.get(component_id)
        if not _target_matches(entry, target):
            add(f"component_not_installed:{component_id}")
        required_groups = tuple(component["shared_dependency_groups"])
        if isinstance(entry, Mapping) and set(
            entry.get("shared_dependency_groups") or ()
        ) != set(required_groups):
            add(f"component_group_drift:{component_id}")
        for group_id in required_groups:
            group = groups.get(group_id)
            if group is None:
                add(f"dependency_group_missing:{group_id}")
                continue
            if group["target"]["qualification_status"] != "qualified":
                add(f"dependency_group_not_qualified:{group_id}")
            if not _target_matches(installed_groups.get(group_id), group["target"]):
                add(f"dependency_group_not_installed:{group_id}")
        for dependency_id in component["depends_on"]:
            require_component(dependency_id)
        visiting.remove(component_id)
        visited.add(component_id)

    require_component("tts.whisper")
    if blockers:
        lifecycle = (
            "deferred"
            if any("not_qualified" in item for item in blockers)
            else "not_installed"
        )
        if "component_catalog_changed" in blockers:
            lifecycle = "blocked"
        return VmeTranscriptionReadiness(
            False, lifecycle, tuple(blockers), change_token
        )
    return VmeTranscriptionReadiness(True, "ready", (), change_token)


def _canonical_bytes(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            _plain_json(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ApplicationServiceError(
            "vme.transcription_invalid_request",
            "VME transcription request must contain finite JSON",
        ) from exc
    if not encoded or len(encoded) > 2 * 1024 * 1024:
        raise ApplicationServiceError(
            "vme.transcription_invalid_request",
            "VME transcription request exceeds its bounded composition limit",
            status=413,
        )
    return encoded


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        return [_plain_json(item) for item in value]
    return value


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _opaque(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or _OPAQUE_ID.fullmatch(value) is None
    ):
        raise ApplicationServiceError(
            "vme.transcription_invalid_request",
            f"{field} must be a bounded opaque identifier",
        )
    return value


def _optional_text(value: Any, field: str, *, maximum: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ApplicationServiceError(
            "vme.transcription_invalid_request",
            f"{field} must be bounded nonempty text or null",
        )
    return value.strip()


def _active(context: ApplicationServiceContext) -> None:
    if context.deadline_expired():
        raise ApplicationServiceError(
            "vme.transcription_deadline_exceeded",
            "VME transcription request deadline expired",
            status=408,
        )
    if context.cancelled():
        raise ApplicationServiceError(
            "vme.transcription_cancelled",
            "VME transcription request was cancelled",
            status=409,
        )


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{field} must be a finite number",
            status=422,
        )
    number = float(value)
    if not math.isfinite(number):
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{field} must be a finite number",
            status=422,
        )
    return number


def _timed_row(raw: Any, index: int, *, collection: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{collection}[{index}] must be an object",
            status=422,
        )
    start = _number(raw.get("start"), f"{collection}[{index}].start")
    end = _number(raw.get("end"), f"{collection}[{index}].end")
    if end - start < 0.001:
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{collection}[{index}] must end at least 1 ms after it starts",
            status=422,
        )
    text = raw.get("text") if collection == "segments" else raw.get("word")
    if text is None and collection == "words":
        text = raw.get("text")
    if not isinstance(text, str):
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{collection}[{index}] must contain text",
            status=422,
        )
    normalized = " ".join(text.split())
    if not normalized:
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            f"{collection}[{index}] contains empty text",
            status=422,
        )
    return {"start": start, "end": end, "text": normalized}


def _validate_monotonic(rows: Sequence[Mapping[str, Any]], collection: str) -> None:
    prior_start = -1.0
    prior_end = -1.0
    for index, row in enumerate(rows):
        if row["start"] < prior_start or row["end"] < prior_end:
            raise ApplicationServiceError(
                "vme.transcription_timing_invalid",
                f"{collection}[{index}] is not in timestamp order",
                status=422,
            )
        prior_start = float(row["start"])
        prior_end = float(row["end"])


def _segment_cues(value: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str] | None:
    raw_segments = value.get("segments")
    if raw_segments is None or raw_segments == []:
        return None
    if (
        isinstance(raw_segments, (str, bytes, bytearray))
        or not isinstance(raw_segments, Sequence)
        or len(raw_segments) > MAX_VME_TRANSCRIPT_SEGMENTS
    ):
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid",
            "transcript segments are not a bounded array",
            status=422,
        )
    rows = [
        _timed_row(raw, index, collection="segments")
        for index, raw in enumerate(raw_segments)
    ]
    _validate_monotonic(rows, "segments")
    try:
        normalize_subtitle_cues(rows)
    except VmeSubtitleError as exc:
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid", str(exc), status=422
        ) from None
    return rows, "segments"


def _word_rows(value: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_words = value.get("words")
    if raw_words is None:
        nested: list[Any] = []
        raw_segments = value.get("segments")
        if isinstance(raw_segments, Sequence) and not isinstance(
            raw_segments, (str, bytes, bytearray)
        ):
            for index, segment in enumerate(raw_segments):
                if not isinstance(segment, Mapping):
                    raise ApplicationServiceError(
                        "vme.transcription_timing_invalid",
                        f"segments[{index}] must be an object",
                        status=422,
                    )
                segment_words = segment.get("words")
                if segment_words is None:
                    continue
                if isinstance(segment_words, (str, bytes, bytearray)) or not isinstance(
                    segment_words, Sequence
                ):
                    raise ApplicationServiceError(
                        "vme.transcription_timing_invalid",
                        f"segments[{index}].words must be an array",
                        status=422,
                    )
                nested.extend(segment_words)
        raw_words = nested
    if (
        isinstance(raw_words, (str, bytes, bytearray))
        or not isinstance(raw_words, Sequence)
        or not raw_words
        or len(raw_words) > MAX_VME_TRANSCRIPT_WORDS
    ):
        raise ApplicationServiceError(
            "vme.transcription_timing_unavailable",
            "transcript contains no bounded word timing array",
            status=422,
        )
    rows = [
        _timed_row(raw, index, collection="words")
        for index, raw in enumerate(raw_words)
    ]
    _validate_monotonic(rows, "words")
    return rows


def _group_word_cues(words: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    group: list[Mapping[str, Any]] = []

    def flush() -> None:
        if not group:
            return
        cues.append(
            {
                "start": group[0]["start"],
                "end": group[-1]["end"],
                "text": " ".join(str(item["text"]) for item in group),
            }
        )
        group.clear()

    for word in words:
        if group and float(word["start"]) - float(group[-1]["end"]) >= (
            VME_SUBTITLE_WORD_GROUP_PAUSE_SECONDS
        ):
            flush()
        proposed = " ".join(
            [*(str(item["text"]) for item in group), str(word["text"])]
        )
        if group and (
            len(proposed) > VME_SUBTITLE_WORD_GROUP_MAX_CHARS
            or float(word["end"]) - float(group[0]["start"])
            > VME_SUBTITLE_WORD_GROUP_MAX_SECONDS
        ):
            flush()
        group.append(word)
        if (
            _SENTENCE_END.search(str(word["text"])) is not None
            or float(group[-1]["end"]) - float(group[0]["start"])
            >= VME_SUBTITLE_WORD_GROUP_MAX_SECONDS
            or len(" ".join(str(item["text"]) for item in group))
            >= VME_SUBTITLE_WORD_GROUP_MAX_CHARS
        ):
            flush()
        if len(cues) > MAX_VME_SUBTITLE_CUES:
            raise ApplicationServiceError(
                "vme.transcription_timing_invalid",
                "word timing expands beyond the VME subtitle cue limit",
                status=422,
            )
    flush()
    try:
        normalize_subtitle_cues(cues)
    except VmeSubtitleError as exc:
        raise ApplicationServiceError(
            "vme.transcription_timing_invalid", str(exc), status=422
        ) from None
    return cues


def _extract_cues(value: Any) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(value, Mapping):
        raise ApplicationServiceError(
            "vme.transcription_artifact_invalid",
            "transcript artifact must contain a JSON object",
            status=422,
        )
    segmented = _segment_cues(value)
    if segmented is not None:
        return segmented
    return _group_word_cues(_word_rows(value)), "grouped_words"


def _binding_status(
    binding: ApplicationServiceBinding,
) -> ApplicationCapabilityStatus:
    status = binding.status_provider()
    if not isinstance(status, ApplicationCapabilityStatus):
        raise TypeError("dependency status provider returned an invalid status")
    if status.capability_id != binding.capability_id:
        raise ValueError("dependency status capability differs from its binding")
    return status


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_TRANSCRIPTION_ACTIONS = frozenset({"transcribe_to_subtitles"})


def build_vme_transcription_application_service_binding(
    artifact_store: ProductArtifactStore,
    tts_binding: ApplicationServiceBinding,
    timeline_binding: ApplicationServiceBinding,
    component_state: OptionalComponentStateObserver,
    *,
    readiness_provider: Callable[[], VmeTranscriptionReadiness] | None = None,
) -> ApplicationServiceBinding:
    """Build the one shared-TTS-to-VME composition boundary."""

    if not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be a ProductArtifactStore")
    if not isinstance(tts_binding, ApplicationServiceBinding) or (
        tts_binding.capability_id != "tts.transcribe"
    ):
        raise TypeError("tts_binding must be the tts.transcribe binding")
    if not isinstance(timeline_binding, ApplicationServiceBinding) or (
        timeline_binding.capability_id != "vme.timeline"
    ):
        raise TypeError("timeline_binding must be the vme.timeline binding")
    if not callable(getattr(component_state, "observe", None)):
        raise TypeError("component_state must expose observe")
    readiness = readiness_provider or (
        lambda: observe_vme_transcription_readiness(component_state)
    )
    if not callable(readiness):
        raise TypeError("readiness_provider must be callable")

    def status() -> ApplicationCapabilityStatus:
        try:
            component = readiness()
            if not isinstance(component, VmeTranscriptionReadiness):
                raise TypeError("readiness provider returned an invalid value")
            tts = _binding_status(tts_binding)
            timeline = _binding_status(timeline_binding)
        except (TypeError, ValueError, RuntimeError, OSError):
            return ApplicationCapabilityStatus(
                "vme.transcription",
                "unavailable",
                "unknown",
                "blocked",
                False,
                reason="VME transcription dependency readiness could not be verified",
            )
        blockers = list(component.blockers)
        if not tts.accepts_requests:
            blockers.append("tts.transcribe_not_ready")
        if not timeline.accepts_requests:
            blockers.append("vme.timeline_not_ready")
        if not blockers:
            return ApplicationCapabilityStatus(
                "vme.transcription",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Shared tts.transcribe timing artifacts can be composed into "
                    "revision-checked VME subtitle clips"
                ),
            )
        lifecycle_state = component.lifecycle_state
        if component.ready and not tts.accepts_requests:
            lifecycle_state = tts.lifecycle_state
        elif component.ready and not timeline.accepts_requests:
            lifecycle_state = timeline.lifecycle_state
        if lifecycle_state == "ready":
            lifecycle_state = "blocked"
        return ApplicationCapabilityStatus(
            "vme.transcription",
            "unavailable",
            lifecycle_state,
            "deferred" if lifecycle_state == "deferred" else "blocked",
            False,
            reason="VME transcription is blocked: " + ", ".join(blockers[:8]),
        )

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        allowed = {
            "action",
            "input_artifact_id",
            "operation_id",
            "idempotency_key",
            "whisper_size",
            "language",
            "task",
            "project",
            "expected_revision",
            "expected_change_token",
            "track",
            "start_offset_seconds",
            "text_style",
            "replace_existing",
        }
        unexpected = sorted(set(payload) - allowed)
        if unexpected:
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "VME transcription request contains unsupported fields: "
                + ", ".join(unexpected),
            )
        if not isinstance(payload.get("action"), str) or payload.get("action") not in VME_TRANSCRIPTION_ACTIONS:
            raise ApplicationServiceError(
                "vme.transcription_action_unsupported",
                "VME transcription action is unsupported",
            )
        if payload.get("action") != "transcribe_to_subtitles":
            raise ApplicationServiceError(
                "vme.transcription_action_unsupported",
                "VME transcription action is unsupported",
            )
        input_artifact_id = payload.get("input_artifact_id")
        if not isinstance(input_artifact_id, str) or _ARTIFACT_ID.fullmatch(
            input_artifact_id
        ) is None:
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "input_artifact_id must be an immutable artifact identity",
            )
        operation_id = _opaque(payload.get("operation_id"), "operation_id", maximum=160)
        idempotency_key = _opaque(
            payload.get("idempotency_key"), "idempotency_key", maximum=256
        )
        whisper_size = _optional_text(
            payload.get("whisper_size", "base"), "whisper_size", maximum=32
        )
        if whisper_size is None:  # Defensive: the default above is non-null.
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "whisper_size is required",
            )
        if whisper_size not in VME_TRANSCRIPTION_WHISPER_SIZES:
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "whisper_size must name a supported speech recognizer",
            )
        language = _optional_text(payload.get("language"), "language", maximum=32)
        task = _optional_text(payload.get("task", "transcribe"), "task", maximum=32)
        if task not in {"transcribe", "translate"}:
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "task must be transcribe or translate",
            )
        from .speech_verification import validate_recognizer_language, RecognizerChoiceError
        try:
            validate_recognizer_language(whisper_size, language, task=task)
        except RecognizerChoiceError as exc:
            raise ApplicationServiceError('vme.transcription_invalid_request', str(exc)) from None
        replace_existing = payload.get("replace_existing", False)
        if not isinstance(replace_existing, bool):
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "replace_existing must be boolean",
            )
        track = payload.get("track", 2)
        if isinstance(track, bool) or not isinstance(track, int) or not 0 <= track <= 200:
            raise ApplicationServiceError(
                "vme.transcription_invalid_request",
                "track must be an integer between 0 and 200",
            )
        normalized = {
            "schema_version": VME_TRANSCRIPTION_SCHEMA_VERSION,
            "action": "transcribe_to_subtitles",
            "input_artifact_id": input_artifact_id,
            "operation_id": operation_id,
            "idempotency_key": idempotency_key,
            "whisper_size": whisper_size,
            "language": language,
            "task": task,
            "project": _plain_json(
                payload.get("project", {"kind": "current"})
            ),
            "expected_revision": payload.get("expected_revision"),
            "expected_change_token": payload.get("expected_change_token"),
            "track": track,
            "start_offset_seconds": payload.get("start_offset_seconds", 0.0),
            "text_style": _plain_json(payload.get("text_style")),
            "replace_existing": replace_existing,
        }
        request_sha256 = _digest(normalized)
        transcription_request_sha256 = _digest(
            {
                "operation_id": operation_id,
                "idempotency_key": idempotency_key,
                "input_artifact_id": input_artifact_id,
                "whisper_size": whisper_size,
                "language": language,
                "task": task,
                "word_timestamps": True,
            }
        )
        operation_digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
        tts_operation_id = "vme-transcription:tts:" + operation_digest
        timeline_command_id = "vme-transcription:timeline:" + operation_digest
        dependency_status = status()
        if not dependency_status.accepts_requests:
            raise ApplicationServiceError(
                "vme.transcription_unavailable",
                dependency_status.reason or "VME transcription is unavailable",
                status=503,
            )
        _active(context)
        tts_payload: dict[str, Any] = {
            "action": "transcribe",
            "input_artifact_id": input_artifact_id,
            "operation_id": tts_operation_id,
            "idempotency_key": (
                "vme-transcription:tts:" + transcription_request_sha256
            ),
            "whisper_size": whisper_size,
            "word_timestamps": True,
            "task": task,
        }
        if language is not None:
            tts_payload["language"] = language
        transcription_result = tts_binding.handler(context, tts_payload)
        if not isinstance(transcription_result, Mapping):
            raise ApplicationServiceError(
                "vme.transcription_artifact_invalid",
                "tts.transcribe returned an invalid application result",
                status=502,
            )
        _active(context)
        transcript_reference = transcription_result.get("transcript_artifact")
        if not isinstance(transcript_reference, Mapping):
            raise ApplicationServiceError(
                "vme.transcription_artifact_invalid",
                "tts.transcribe did not return a transcript artifact identity",
                status=502,
            )
        transcript_artifact_id = transcript_reference.get("artifact_id")
        if not isinstance(transcript_artifact_id, str) or _ARTIFACT_ID.fullmatch(
            transcript_artifact_id
        ) is None:
            raise ApplicationServiceError(
                "vme.transcription_artifact_invalid",
                "tts.transcribe returned an invalid transcript artifact identity",
                status=502,
            )
        def cancel_check() -> bool:
            return context.cancelled() or context.deadline_expired()

        try:
            manifest = artifact_store.verify(
                transcript_artifact_id, cancel_check=cancel_check
            )
            if (
                manifest.media_type != "application/json"
                or manifest.producer != "agent-rocko.tts.transcription"
                or manifest.operation_id != tts_operation_id
                or manifest.parent_artifact_ids != (input_artifact_id,)
                or manifest.metadata.get("word_timestamps") is not True
                or manifest.provenance.get("whisper_size") != whisper_size
                or manifest.provenance.get("task") != task
            ):
                raise ApplicationServiceError(
                    "vme.transcription_artifact_invalid",
                    "transcript artifact lineage differs from the requested operation",
                    status=409,
                )
            if manifest.size_bytes > MAX_VME_TRANSCRIPT_ARTIFACT_BYTES:
                raise ApplicationServiceError(
                    "vme.transcription_artifact_invalid",
                    "transcript artifact exceeds the VME composition limit",
                    status=413,
                )
            raw = b"".join(
                artifact_store.iter_verified_range(
                    manifest, cancel_check=cancel_check
                )
            )
            transcript_document = loads_bounded_json(
                raw, max_bytes=MAX_VME_TRANSCRIPT_ARTIFACT_BYTES
            )
        except ApplicationServiceError:
            raise
        except (
            BoundedJsonError,
            UnicodeError,
            json.JSONDecodeError,
            ProductArtifactError,
            KeyError,
            OSError,
        ) as error:
            _active(context)  # A cancel or a deadline raises here and is not a failure of the transcript.
            note_failure(
                "vme.transcript_unverified",
                "A transcript artifact could not be verified as bounded timing JSON, so the request was refused.",
                component="vme_transcription",
                error=error,
                code="vme.transcription_artifact_invalid",
                correlation={"operation_id": tts_operation_id},
            )
            raise ApplicationServiceError(
                "vme.transcription_artifact_invalid",
                "transcript artifact could not be verified as bounded timing JSON",
                status=409,
            ) from None
        _active(context)
        if isinstance(transcript_document, Mapping) and transcript_document.get(
            "_agent_rocko_operation_id", tts_operation_id
        ) != tts_operation_id:
            raise ApplicationServiceError(
                "vme.transcription_artifact_invalid",
                "transcript artifact operation identity differs from the request",
                status=409,
            )
        cues, timing_source = _extract_cues(transcript_document)
        timeline_payload: dict[str, Any] = {
            "action": "import_subtitles",
            "project": normalized["project"],
            "command_id": timeline_command_id,
            "idempotency_key": "vme-transcription:timeline:" + request_sha256,
            "cues": cues,
            "track": normalized["track"],
            "start_offset_seconds": normalized["start_offset_seconds"],
            "replace_existing": replace_existing,
        }
        if normalized["expected_revision"] is not None:
            timeline_payload["expected_revision"] = normalized["expected_revision"]
        if normalized["expected_change_token"] is not None:
            timeline_payload["expected_change_token"] = normalized[
                "expected_change_token"
            ]
        if normalized["text_style"] is not None:
            timeline_payload["text_style"] = normalized["text_style"]
        timeline_result = timeline_binding.handler(context, timeline_payload)
        if not isinstance(timeline_result, Mapping):
            raise ApplicationServiceError(
                "vme.transcription_timeline_invalid",
                "vme.timeline returned an invalid application result",
                status=502,
            )
        return {
            "schema_version": VME_TRANSCRIPTION_SCHEMA_VERSION,
            "operation_id": operation_id,
            "request_sha256": request_sha256,
            "input_artifact_id": input_artifact_id,
            "transcription": {
                "operation_id": tts_operation_id,
                "artifact_id": manifest.artifact_id,
                "sha256": manifest.sha256,
                "size_bytes": manifest.size_bytes,
                "whisper_size": whisper_size,
                "language": language,
                "task": task,
                "word_timestamps": True,
            },
            "subtitle_timing": {
                "source": timing_source,
                "cue_count": len(cues),
                "word_group_max_chars": VME_SUBTITLE_WORD_GROUP_MAX_CHARS,
                "word_group_max_seconds": VME_SUBTITLE_WORD_GROUP_MAX_SECONDS,
                "word_group_pause_seconds": VME_SUBTITLE_WORD_GROUP_PAUSE_SECONDS,
            },
            "timeline_command_id": timeline_command_id,
            "timeline": dict(timeline_result),
            "composition": {
                "shared_tts_capability": "tts.transcribe",
                "shared_optional_component": "tts.whisper",
                "timeline_capability": "vme.timeline",
                "adds_runtime": False,
                "adds_worker": False,
                "adds_listener": False,
                "adds_python_environment": False,
                "executes_ffmpeg": False,
            },
        }

    return ApplicationServiceBinding("vme.transcription", handle, status, actions=VME_TRANSCRIPTION_ACTIONS)


__all__ = [
    "MAX_VME_TRANSCRIPT_ARTIFACT_BYTES",
    "MAX_VME_TRANSCRIPT_SEGMENTS",
    "MAX_VME_TRANSCRIPT_WORDS",
    "VME_SUBTITLE_WORD_GROUP_MAX_CHARS",
    "VME_SUBTITLE_WORD_GROUP_MAX_SECONDS",
    "VME_SUBTITLE_WORD_GROUP_PAUSE_SECONDS",
    "VME_TRANSCRIPTION_SCHEMA_VERSION",
    "VME_TRANSCRIPTION_WHISPER_SIZES",
    "VmeTranscriptionReadiness",
    "build_vme_transcription_application_service_binding",
    "observe_vme_transcription_readiness",
]
