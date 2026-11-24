"""Typed, path-free Speech sidecars associated with VME audio clips."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .product_artifacts import ProductArtifactManifest


_ARTIFACT_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
_ROLES = {"srt": ("application/x-subrip", "captions"),
          "timing": ("application/json", "timing")}


@dataclass(frozen=True)
class VmeTtsSidecar:
    clip_id: str
    role: str
    artifact_id: str
    audio_artifact_id: str


def collect_vme_tts_sidecars(project: Mapping[str, Any]) -> tuple[VmeTtsSidecar, ...]:
    """Read only exact CAS associations; never accept donor filesystem paths."""
    media = {
        item.get("media_id"): item.get("artifact_id")
        for item in project.get("media_bin", ())
        if isinstance(item, Mapping)
    }
    timeline = project.get("timeline", {})
    clips = timeline.get("clips", ()) if isinstance(timeline, Mapping) else ()
    found: list[VmeTtsSidecar] = []
    for clip in clips:
        if not isinstance(clip, Mapping) or "sidecars" not in clip:
            continue
        sidecars = clip["sidecars"]
        if not isinstance(sidecars, Mapping) or not sidecars or set(sidecars) - set(_ROLES):
            raise ValueError("audio clip sidecars must contain only SRT and timing CAS identities")
        audio_id = media.get(clip.get("media_id"))
        if (clip.get("type") != "audio" or not isinstance(clip.get("id"), str)
                or not isinstance(audio_id, str) or _ARTIFACT_ID.fullmatch(audio_id) is None):
            raise ValueError("Speech sidecars require a registered audio clip")
        for role in ("srt", "timing"):
            if role not in sidecars:
                continue
            artifact_id = sidecars[role]
            if not isinstance(artifact_id, str) or _ARTIFACT_ID.fullmatch(artifact_id) is None:
                raise ValueError("Speech sidecar must be a CAS artifact identity")
            found.append(VmeTtsSidecar(clip["id"], role, artifact_id, audio_id))
    return tuple(found)


def validate_vme_tts_sidecar_manifest(
    sidecar: VmeTtsSidecar, manifest: ProductArtifactManifest
) -> None:
    media_type, artifact_kind = _ROLES[sidecar.role]
    if (manifest.artifact_id != sidecar.artifact_id
            or manifest.media_type != media_type
            or manifest.producer != "agent-rocko.tts"
            or manifest.metadata.get("artifact_kind") != artifact_kind
            or sidecar.audio_artifact_id not in manifest.parent_artifact_ids):
        raise ValueError("Speech sidecar provenance does not match its audio clip")
