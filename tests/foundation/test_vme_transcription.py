"""Focused shared-TTS-to-VME transcription composition tests."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationPrincipal,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.vme_transcription import (
    VmeTranscriptionReadiness,
    build_vme_transcription_application_service_binding,
    observe_vme_transcription_readiness,
)


def _ready_status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id,
        "available",
        "ready",
        "qualified_with_limits",
        True,
        reason="focused deterministic fixture is ready",
    )


class _UnusedComponentState:
    def observe(self) -> dict[str, Any]:
        raise AssertionError("injected readiness must be used")


class _FakeDurableTranscriber:
    def __init__(
        self,
        artifacts: ProductArtifactStore,
        document: dict[str, Any],
        *,
        cancel_after_effect: threading.Event | None = None,
        producer: str = "agent-rocko.tts.transcription",
    ) -> None:
        self.artifacts = artifacts
        self.document = document
        self.cancel_after_effect = cancel_after_effect
        self.producer = producer
        self.effect_count = 0
        self.calls = 0
        self.results: dict[str, dict[str, Any]] = {}

    def __call__(
        self, _context: ApplicationServiceContext, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls += 1
        operation_id = payload["operation_id"]
        result = self.results.get(operation_id)
        if result is None:
            self.effect_count += 1
            manifest = self.artifacts.put_bytes(
                json.dumps(
                    self.document,
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8"),
                media_type="application/json",
                producer=self.producer,
                operation_id=operation_id,
                job_id="tts:" + operation_id,
                parent_artifact_ids=(payload["input_artifact_id"],),
                provenance={
                    "whisper_size": payload["whisper_size"],
                    "task": payload["task"],
                },
                metadata={"word_timestamps": payload["word_timestamps"]},
            )
            public_manifest = manifest.as_dict()
            public_manifest.pop("relative_path")
            result = {
                "transcript_artifact": public_manifest,
                "transcription": {"text": self.document.get("text", "")},
            }
            self.results[operation_id] = result
            if self.cancel_after_effect is not None:
                self.cancel_after_effect.set()
        return result


def _runtime(
    tmp_path: Path,
    document: dict[str, Any],
    *,
    cancel_after_effect: threading.Event | None = None,
    producer: str = "agent-rocko.tts.transcription",
):
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "state" / "jobs" / "vme-application.sqlite3",
    )
    timeline = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }["vme.timeline"]
    transcriber = _FakeDurableTranscriber(
        artifacts,
        document,
        cancel_after_effect=cancel_after_effect,
        producer=producer,
    )
    tts = ApplicationServiceBinding(
        "tts.transcribe",
        transcriber,
        lambda: _ready_status("tts.transcribe"),
    )
    adapter = build_vme_transcription_application_service_binding(
        artifacts,
        tts,
        timeline,
        _UnusedComponentState(),
        readiness_provider=lambda: VmeTranscriptionReadiness(
            True, "ready", (), "components:test"
        ),
    )
    source = artifacts.put_bytes(
        b"RIFF\x04\x00\x00\x00WAVE",
        media_type="audio/wav",
        producer="vme-transcription-test-input",
    )
    context = ApplicationServiceContext(
        "vme-transcription-test",
        ApplicationPrincipal.internal(
            "vme-owner", ("tts:invoke", "vme:timeline")
        ),
        cancel_event=cancel_after_effect,
    )
    return projects, artifacts, authority, transcriber, adapter, source, context


def _payload(
    projects: AgentRockoVmeProjectStore, artifact_id: str
) -> dict[str, Any]:
    current = projects.load_current()
    return {
        "action": "transcribe_to_subtitles",
        "input_artifact_id": artifact_id,
        "operation_id": "vme-transcription-test-1",
        "idempotency_key": "vme-transcription-test-once",
        "whisper_size": "base",
        "language": "en",
        "task": "transcribe",
        "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "track": 3,
        "replace_existing": True,
    }


def test_current_whisper_catalog_is_honestly_not_ready_without_install_state(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "state")

    readiness = observe_vme_transcription_readiness(authority)

    # tts.whisper now has a qualified managed pack; without install state it is
    # honestly not installed (not merely deferred) and still never ready.
    assert readiness.ready is False
    assert readiness.lifecycle_state == "not_installed"
    assert "component_not_qualified:tts.whisper" not in readiness.blockers
    assert "component_not_installed:tts.whisper" in readiness.blockers
    assert "dependency_group_not_installed:python.speech-transcription" in readiness.blockers
    assert not authority.path.exists()


def test_segment_transcription_is_path_free_durable_and_idempotent(tmp_path: Path):
    projects, _artifacts, authority, transcriber, adapter, source, context = _runtime(
        tmp_path,
        {
            "text": "Agent Rocko. One Linux product.",
            "path": "/private/transcription-input.wav",
            "segments": [
                {"start": 0.0, "end": 1.25, "text": "Agent Rocko."},
                {"start": 1.5, "end": 3.0, "text": "One Linux product."},
            ],
        },
    )
    payload = _payload(projects, source.artifact_id)

    first = adapter.handler(context, payload)
    replay = adapter.handler(context, payload)

    assert replay == first
    assert transcriber.effect_count == 1
    assert transcriber.calls == 2
    assert first["subtitle_timing"]["source"] == "segments"
    assert first["subtitle_timing"]["cue_count"] == 2
    assert first["transcription"]["artifact_id"].startswith("sha256:")
    assert first["composition"] == {
        "shared_tts_capability": "tts.transcribe",
        "shared_optional_component": "tts.whisper",
        "timeline_capability": "vme.timeline",
        "adds_runtime": False,
        "adds_worker": False,
        "adds_listener": False,
        "adds_python_environment": False,
        "executes_ffmpeg": False,
    }
    encoded = json.dumps(first)
    assert "/private" not in encoded
    assert "relative_path" not in encoded
    clips = authority.load({"kind": "current"})["project"]["timeline"]["clips"]
    assert [clip["text"] for clip in clips] == [
        "Agent Rocko.",
        "One Linux product.",
    ]
    assert all(clip["track"] == 3 and clip["source"] == "subtitle" for clip in clips)
    events = authority.events(
        {"kind": "current"}, after_cursor=0, limit=10, generation=None
    )["events"]
    assert [event["event_type"] for event in events] == ["vme.subtitles.imported"]


def test_cancel_after_transcription_reuses_artifact_before_timeline_mutation(
    tmp_path: Path,
):
    cancel = threading.Event()
    projects, _artifacts, authority, transcriber, adapter, source, context = _runtime(
        tmp_path,
        {
            "text": "Hello world. Next phrase",
            "words": [
                {"word": "Hello", "start": 0.0, "end": 0.2},
                {"word": "world.", "start": 0.25, "end": 0.5},
                {"word": "Next", "start": 1.4, "end": 1.6},
                {"word": "phrase", "start": 1.65, "end": 2.0},
            ],
        },
        cancel_after_effect=cancel,
    )
    payload = _payload(projects, source.artifact_id)

    with pytest.raises(ApplicationServiceError) as stopped:
        adapter.handler(context, payload)
    assert stopped.value.code == "vme.transcription_cancelled"
    assert authority.load({"kind": "current"})["project"]["timeline"]["clips"] == []

    cancel.clear()
    completed = adapter.handler(context, payload)

    assert transcriber.effect_count == 1
    assert completed["subtitle_timing"]["source"] == "grouped_words"
    assert completed["subtitle_timing"]["cue_count"] == 2
    assert [
        clip["text"]
        for clip in authority.load({"kind": "current"})["project"]["timeline"][
            "clips"
        ]
    ] == ["Hello world.", "Next phrase"]


def test_invalid_transcript_lineage_or_missing_timing_fails_before_timeline(
    tmp_path: Path,
):
    projects, _artifacts, authority, transcriber, adapter, source, context = _runtime(
        tmp_path,
        {"text": "No timing was returned"},
    )
    payload = _payload(projects, source.artifact_id)

    with pytest.raises(ApplicationServiceError) as missing:
        adapter.handler(context, payload)
    assert missing.value.code == "vme.transcription_timing_unavailable"
    assert transcriber.effect_count == 1
    assert authority.load({"kind": "current"})["project"]["timeline"]["clips"] == []

    other = tmp_path / "bad-lineage"
    (
        bad_projects,
        _bad_artifacts,
        bad_authority,
        _bad_transcriber,
        bad_adapter,
        bad_source,
        bad_context,
    ) = _runtime(
        other,
        {"segments": [{"start": 0.0, "end": 1.0, "text": "caption"}]},
        producer="not-the-tts-authority",
    )
    with pytest.raises(ApplicationServiceError) as lineage:
        bad_adapter.handler(bad_context, _payload(bad_projects, bad_source.artifact_id))
    assert lineage.value.code == "vme.transcription_artifact_invalid"
    assert bad_authority.load({"kind": "current"})["project"]["timeline"][
        "clips"
    ] == []


def test_unknown_whisper_size_fails_before_any_transcription_effect(tmp_path: Path):
    projects, _artifacts, authority, transcriber, adapter, source, context = _runtime(
        tmp_path,
        {"segments": [{"start": 0.0, "end": 1.0, "text": "caption"}]},
    )
    payload = _payload(projects, source.artifact_id)
    payload["whisper_size"] = "large-v3"

    with pytest.raises(ApplicationServiceError) as rejected:
        adapter.handler(context, payload)

    assert rejected.value.code == "vme.transcription_invalid_request"
    assert transcriber.effect_count == 0
    assert authority.load({"kind": "current"})["project"]["timeline"][
        "clips"
    ] == []


def test_registry_requires_both_scopes_for_vme_transcription(tmp_path: Path):
    projects, _artifacts, _authority, transcriber, adapter, source, _context = _runtime(
        tmp_path,
        {"segments": [{"start": 0.0, "end": 1.0, "text": "caption"}]},
    )
    registry = build_application_service_registry((adapter,))
    payload = _payload(projects, source.artifact_id)
    timeline_only = ApplicationServiceContext(
        "timeline-only",
        ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
    )

    denied = registry.invoke("vme.transcription", timeline_only, payload)
    accepted = registry.invoke(
        "vme.transcription",
        ApplicationServiceContext(
            "both-scopes",
            ApplicationPrincipal.internal(
                "vme-owner", ("tts:invoke", "vme:timeline")
            ),
        ),
        payload,
    )

    assert denied.status == 403
    assert denied.error_code == "capability.forbidden"
    assert accepted.ok is True, accepted.as_dict()
    assert transcriber.effect_count == 1
