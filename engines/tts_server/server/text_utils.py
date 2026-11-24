"""Compatibility exports for Agent Rocko's singular TTS text authority.

The exact retained donor remains inert under ``config/product/donor-source``.
The live private engine and the public static preflight both use the reviewed
AR-owned implementation below, preventing synthesis from applying a different
chunk plan than the one shown to a caller.
"""

from agent_rocko.tts_static_planning import (
    MAX_TTS_REFERENCE_ARTIFACTS,
    MAX_TTS_REFERENCE_ARTIFACT_BYTES,
    MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES,
    MAX_TTS_REFERENCE_TEXT_CHARS,
    MAX_TTS_OUTPUT_STEM_CHARS,
    MAX_TTS_PROJECT_COMPONENT_BYTES,
    MAX_TTS_PROJECT_NAME_CHARS,
    MAX_TTS_STATIC_CHUNKS,
    MAX_TTS_STATIC_TEXT_CHARS,
    chunk_text,
    chunk_text_for_model,
    normalize_text,
    sanitize_for_whisper,
    validate_f5_reference_text,
    validate_tts_project_assignment,
    validate_vibevoice_reference_artifact_ids,
    validate_vibevoice_speaker_bounds,
)


__all__ = [
    "MAX_TTS_REFERENCE_ARTIFACTS",
    "MAX_TTS_REFERENCE_ARTIFACT_BYTES",
    "MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES",
    "MAX_TTS_REFERENCE_TEXT_CHARS",
    "MAX_TTS_OUTPUT_STEM_CHARS",
    "MAX_TTS_PROJECT_COMPONENT_BYTES",
    "MAX_TTS_PROJECT_NAME_CHARS",
    "MAX_TTS_STATIC_CHUNKS",
    "MAX_TTS_STATIC_TEXT_CHARS",
    "chunk_text",
    "chunk_text_for_model",
    "normalize_text",
    "sanitize_for_whisper",
    "validate_f5_reference_text",
    "validate_tts_project_assignment",
    "validate_vibevoice_reference_artifact_ids",
    "validate_vibevoice_speaker_bounds",
]
