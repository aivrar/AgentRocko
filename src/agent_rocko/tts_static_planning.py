"""Side-effect-free TTS request planning adapted from the retained donor.

This module is the product authority for model-aware text chunking.  It is
safe to import when the optional TTS gateway, workers, models, and accelerators
are absent.  The transferred private engine imports the same functions through
its compatibility module, so public preflight and real execution cannot drift
into two different chunking implementations.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from .tts_engine_registry import (
    DEFAULT_AUDIO_PROFILE,
    DEFAULT_TEXT_LIMIT,
    engine_table,
    engines_with,
)


from .asr_choices import SELECTABLE_ASR_SIZES

MAX_TTS_STATIC_TEXT_CHARS = 100_000
MAX_TTS_STATIC_CHUNKS = 500
MAX_TTS_REFERENCE_TEXT_CHARS = 4_000
MAX_TTS_REFERENCE_ARTIFACTS = 4
MAX_TTS_REFERENCE_ARTIFACT_BYTES = 50 * 1024 * 1024
MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES = (
    MAX_TTS_REFERENCE_ARTIFACTS * MAX_TTS_REFERENCE_ARTIFACT_BYTES
)
MAX_TTS_PROJECT_NAME_CHARS = 64
MAX_TTS_OUTPUT_STEM_CHARS = 64
MAX_TTS_PROJECT_COMPONENT_BYTES = 192
TTS_SYNTHESIS_CATALOG_SCHEMA_VERSION = 1
TTS_SYNTHESIS_CATALOG_VERSION = "1.9.2"
TTS_SYNTHESIS_CATALOG_ID = "agent-rocko.tts-synthesis-contract-catalog"
TTS_VIBEVOICE_REFERENCE_MEDIA_TYPES = (
    "audio/flac",
    "audio/wav",
    "audio/x-wav",
)

TTS_TEXT_LIMITS: Mapping[str, int] = {
    **engine_table("text_limit", synthesis_only=True),
    "default": DEFAULT_TEXT_LIMIT,
}
TTS_STATIC_MODELS = frozenset(TTS_TEXT_LIMITS) - {"default"}
TTS_NETWORK_BACKED_MODELS = engines_with("network_backed")
_MODEL_DISPLAY_NAMES = {
    name: setup["display"] for name, setup in engine_table("setup", synthesis_only=True).items()
}
_MODEL_SETUP = engine_table("setup", synthesis_only=True)
_MODEL_EXCLUDED_FIELDS = engine_table("catalog_excluded_fields", synthesis_only=True, default=[])
_MODEL_STATIC_VOICES = engine_table("static_voices", synthesis_only=True, default=[])
_MODEL_STATIC_VOICES_ONLY = engines_with("static_voices_only")

_OUTPUT_FORMATS = frozenset({"flac", "m4a", "mp3", "ogg", "wav"})
TTS_WHISPER_SIZES = frozenset(SELECTABLE_ASR_SIZES)
TTS_TRANSCRIPTION_TASKS = frozenset({"transcribe", "translate"})
_WHISPER_SIZES = TTS_WHISPER_SIZES
_BARK_VOICE_ID = re.compile(
    r"v2/(?:de|en|es|fr|hi|it|ja|ko|pl|pt|ru|tr|zh)_speaker_[0-9]"
)
_WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:")
_ENV_EXPANSION = re.compile(r"\$(?:[A-Za-z_]|\{)|%[^%\r\n]+%")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_WINDOWS_RESERVED_COMPONENTS = frozenset(
    {
        "aux",
        "clock$",
        "con",
        "conin$",
        "conout$",
        "nul",
        "prn",
        *(f"com{index}" for index in range(1, 10)),
        *(f"lpt{index}" for index in range(1, 10)),
        "com¹",
        "com²",
        "com³",
        "lpt¹",
        "lpt²",
        "lpt³",
    }
)
_FORBIDDEN_FIELDS = frozenset(
    {"deliver_to", "reference_audio", "reference_audios", "save_path"}
)
_KNOWN_FIELDS = frozenset(
    {
        "auto_retry",
        "cfg_alpha",
        "cfg_scale",
        "cfg_weight",
        "clipping",
        "de_ess",
        "de_reverb",
        "device",
        "end_protect_ms",
        "exaggeration",
        "front_pad_sec",
        "front_protect_ms",
        "generate_srt",
        "inter_pause_sec",
        "crossfade_sec",
        "language",
        "lufs",
        "min_silence_ms",
        "mode",
        "nfe_step",
        "output_format",
        "output_stem",
        "padding_sec",
        "pitch",
        "project_name",
        "reference_audio_name",
        "reference_artifact_ids",
        "reference_text",
        "repetition_penalty",
        "seed",
        "skip_post_process",
        "speaker_idx",
        "speed",
        "srt_size",
        "srt_words_per_line",
        "temperature",
        "t_shift",
        "text",
        "tolerance",
        "top_k",
        "top_p",
        "trim_db",
        "verify_whisper",
        "voice",
        "voice_description",
        "volume",
        "waveform_temperature",
        "whisper_model",
        "worker_id",
    }
)

_PIPELINE_DEFAULTS: Mapping[str, float] = {
    "speed": 1.0,
    "temperature": 0.65,
    "repetition_penalty": 2.0,
    "de_reverb": 0.0,
    "de_ess": 0.0,
    "tolerance": 80.0,
}
_MODEL_DEFAULTS: Mapping[str, Mapping[str, float | int]] = engine_table(
    "defaults", synthesis_only=True
)
_AUDIO_PROFILE_EDITABLE_FIELDS = (
    "crossfade_sec",
    "inter_pause_sec",
    "front_pad_sec",
    "padding_sec",
    "trim_db",
    "min_silence_ms",
    "front_protect_ms",
    "end_protect_ms",
    "clipping",
    "lufs",
)
_AUDIO_PROFILE_PUBLIC_FIELDS = (*_AUDIO_PROFILE_EDITABLE_FIELDS, "sample_rate")
TTS_AUDIO_PROFILES: dict[str, dict[str, float | int]] = {
    **{model: {**DEFAULT_AUDIO_PROFILE, **profile}
       for model, profile in engine_table("audio_profile", synthesis_only=True).items()},
    "default": copy.deepcopy(DEFAULT_AUDIO_PROFILE),
}


def _public_audio_profile_defaults(model: str) -> dict[str, float | int]:
    profile = TTS_AUDIO_PROFILES[model]
    return {name: profile[name] for name in _AUDIO_PROFILE_PUBLIC_FIELDS}


_MODEL_VOICE_EXTRAS: Mapping[str, Mapping[str, str]] = engine_table(
    "voice_extras", synthesis_only=True
)
_MODEL_PARAMS: Mapping[str, tuple[str, ...]] = {
    model: tuple(params)
    for model, params in engine_table("params", synthesis_only=True).items()
}
_INFER_TIMEOUT_SECONDS: Mapping[str, float] = engine_table(
    "infer_timeout_sec", synthesis_only=True
)

_BOOLEAN_FIELDS = frozenset({"generate_srt", "skip_post_process", "verify_whisper"})
_STRING_FIELDS = frozenset(
    {
        "device",
        "language",
        "mode",
        "output_stem",
        "project_name",
        "reference_audio_name",
        "reference_text",
        "voice",
        "voice_description",
        "whisper_model",
        "worker_id",
    }
)
_ARRAY_FIELDS = frozenset({"reference_artifact_ids"})
_INTEGER_RANGES: Mapping[str, tuple[int, int | None]] = {
    "auto_retry": (0, 10),
    "end_protect_ms": (0, 60_000),
    "front_protect_ms": (0, 60_000),
    "min_silence_ms": (0, 60_000),
    "nfe_step": (4, 128),
    "pitch": (-50, 50),
    "seed": (0, 99_999),
    "speaker_idx": (0, None),
    "srt_words_per_line": (1, 20),
    "top_k": (1, 200),
    "volume": (-50, 50),
}
_NUMBER_RANGES: Mapping[str, tuple[float | None, float | None]] = {
    "cfg_alpha": (0.5, 3.0),
    "cfg_scale": (0.0, 10.0),
    "t_shift": (0.0, 1.0),
    "cfg_weight": (0.0, 1.0),
    "clipping": (0.0, 1.0),
    "de_ess": (0.0, 1.0),
    "de_reverb": (0.0, 1.0),
    "exaggeration": (0.0, 2.0),
    "front_pad_sec": (0.0, 60.0),
    "inter_pause_sec": (0.0, 60.0),
    "crossfade_sec": (0.0, .25),
    "lufs": (-70.0, 0.0),
    "padding_sec": (0.0, 60.0),
    "repetition_penalty": (0.0, 20.0),
    "speed": (0.0, 4.0),
    "temperature": (0.0, 5.0),
    "tolerance": (0.0, 100.0),
    "top_p": (0.0, 1.0),
    "trim_db": (-120.0, 0.0),
    "waveform_temperature": (0.0, 3.0),
}
_EXCLUSIVE_MINIMUM_FIELDS = frozenset({"speed", "repetition_penalty", "clipping"})
_MODEL_FIELD_OVERRIDES = engine_table("catalog_field_overrides", synthesis_only=True)
for _model in _MODEL_STATIC_VOICES_ONLY:
    _MODEL_FIELD_OVERRIDES.setdefault(_model, {}).setdefault("voice", {})["values"] = list(_MODEL_STATIC_VOICES[_model])
# Reuse the same registry declarations as the native speech page. Optional
# reference transcripts and style fields must not depend on a stale UI whitelist.
for _model, _setup in engine_table("setup", synthesis_only=True).items():
    if _setup.get("ref_text") is True:
        _MODEL_FIELD_OVERRIDES.setdefault(_model, {}).setdefault(
            "reference_text", {"label": "Reference transcript"})
for _model, _fields in engine_table("ui_fields", synthesis_only=True).items():
    for _name, _field in _fields.items():
        if _name not in _KNOWN_FIELDS:
            continue
        _override = _MODEL_FIELD_OVERRIDES.setdefault(_model, {}).setdefault(_name, {})
        for _key in ("label", "placeholder"):
            if isinstance(_field.get(_key), str):
                _override.setdefault(_key, _field[_key])
        _labels = {pair[0]: pair[1] for pair in _field.get("options", [])
                   if isinstance(pair, (list, tuple)) and len(pair) == 2
                   and all(isinstance(value, str) for value in pair)}
        if _labels and "values" in _override:
            _override.setdefault("value_labels", {
                value: _labels[value] for value in _override["values"] if value in _labels})
# Engines that declare an exact language list accept only those codes.
_MODEL_LANGUAGES: Mapping[str, frozenset[str]] = {
    model: frozenset(overrides["language"]["values"])
    for model, overrides in _MODEL_FIELD_OVERRIDES.items()
    if "values" in overrides.get("language", {})
}
_FIELD_DEFAULTS: Mapping[str, Any] = {
    **{name: None for name in _KNOWN_FIELDS if name != "text"},
    "generate_srt": False,
    "language": "en",
    "mode": "cloned",
    "output_format": "wav",
    "skip_post_process": False,
    "srt_size": "base",
    "srt_words_per_line": 3,
    "verify_whisper": False,
}
_MODEL_REQUIRED_FIELDS: Mapping[str, tuple[str, ...]] = {
    model: tuple(fields)
    for model, fields in engine_table(
        "catalog_required_fields", synthesis_only=True, default=["text"]
    ).items()
}


def _field_contracts() -> dict[str, dict[str, Any]]:
    contracts: dict[str, dict[str, Any]] = {}
    explicitly_typed = {"output_format", "srt_size", "text"}
    typed_fields = (
        _BOOLEAN_FIELDS
        | _STRING_FIELDS
        | _ARRAY_FIELDS
        | frozenset(_INTEGER_RANGES)
        | frozenset(_NUMBER_RANGES)
        | explicitly_typed
    )
    if typed_fields != _KNOWN_FIELDS:
        raise RuntimeError("TTS public field contract does not cover its validator")
    overlapping = (
        (_BOOLEAN_FIELDS & _STRING_FIELDS)
        | (_BOOLEAN_FIELDS & frozenset(_INTEGER_RANGES))
        | (_BOOLEAN_FIELDS & frozenset(_NUMBER_RANGES))
        | (_STRING_FIELDS & frozenset(_INTEGER_RANGES))
        | (_STRING_FIELDS & frozenset(_NUMBER_RANGES))
        | (_ARRAY_FIELDS & _BOOLEAN_FIELDS)
        | (_ARRAY_FIELDS & _STRING_FIELDS)
        | (_ARRAY_FIELDS & frozenset(_INTEGER_RANGES))
        | (_ARRAY_FIELDS & frozenset(_NUMBER_RANGES))
        | (frozenset(_INTEGER_RANGES) & frozenset(_NUMBER_RANGES))
    )
    if overlapping:
        raise RuntimeError("TTS public field contract has conflicting types")

    for name in sorted(_KNOWN_FIELDS):
        if name in _BOOLEAN_FIELDS:
            contract: dict[str, Any] = {"type": "boolean"}
        elif name in _ARRAY_FIELDS:
            contract = {
                "type": "array",
                "item_type": "string",
                "item_format": "product_artifact_id",
                "min_items": 1,
                "max_items": MAX_TTS_REFERENCE_ARTIFACTS,
                "ordered": True,
                "unique_items": False,
            }
        elif name in _INTEGER_RANGES:
            minimum, maximum = _INTEGER_RANGES[name]
            contract = {"type": "integer", "minimum": minimum}
            if maximum is not None:
                contract["maximum"] = maximum
        elif name in _NUMBER_RANGES:
            minimum, maximum = _NUMBER_RANGES[name]
            contract = {"type": "number", "finite": True}
            if minimum is not None:
                contract["exclusive_minimum" if name in _EXCLUSIVE_MINIMUM_FIELDS else "minimum"] = minimum
            if maximum is not None:
                contract["maximum"] = maximum
        else:
            contract = {"type": "string"}

        if name == "text":
            contract.update(
                {
                    "required": True,
                    "non_empty": True,
                    "max_chars": MAX_TTS_STATIC_TEXT_CHARS,
                }
            )
        else:
            contract["default"] = _FIELD_DEFAULTS[name]
        if name == "output_format":
            contract["formats"] = sorted(_OUTPUT_FORMATS)
        elif name in {"srt_size", "whisper_model"}:
            contract["values"] = sorted(_WHISPER_SIZES)
        elif name == "voice":
            contract["identifier_policy"] = "safe_public_voice_identifier"
            contract["dynamic_values_included"] = False
        elif name == "worker_id":
            contract.update({"identifier_policy": "owned_speech_worker_incarnation", "max_chars": 128,
                             "label": "Worker (optional)", "placeholder": "Automatic; choose a worker in Runtime"})
        elif name == "project_name":
            contract.update(
                {
                    "identifier_policy": "safe_portable_project_component",
                    "max_chars": MAX_TTS_PROJECT_NAME_CHARS,
                    "max_utf8_bytes": MAX_TTS_PROJECT_COMPONENT_BYTES,
                }
            )
        elif name == "output_stem":
            contract.update(
                {
                    "identifier_policy": "safe_portable_output_component",
                    "max_chars": MAX_TTS_OUTPUT_STEM_CHARS,
                    "max_utf8_bytes": MAX_TTS_PROJECT_COMPONENT_BYTES,
                    "requires": "project_name",
                }
            )
        contracts[name] = contract
    return contracts


def _required_rules(model: str) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for name in _MODEL_REQUIRED_FIELDS[model]:
        rule: dict[str, Any] = {"field": name, "non_empty": True}
        if name == "text":
            rule["max_chars"] = MAX_TTS_STATIC_TEXT_CHARS
        elif name == "voice":
            rule["identifier_policy"] = "safe_public_voice_identifier"
        elif name == "reference_text":
            rule["max_chars"] = MAX_TTS_REFERENCE_TEXT_CHARS
        rules.append(rule)
    if model == "vibevoice":
        rules.append(
            {
                "exactly_one_of": ["voice", "reference_artifact_ids"],
                "reference_artifact_ids": {
                    "min_items": 1,
                    "max_items": MAX_TTS_REFERENCE_ARTIFACTS,
                    "ordered": True,
                    "unique_items": False,
                    "item_format": "product_artifact_id",
                    "media_types": list(TTS_VIBEVOICE_REFERENCE_MEDIA_TYPES),
                },
            }
        )
    return rules


def tts_synthesis_contract_catalog() -> dict[str, Any]:
    """Return the deterministic, side-effect-free public TTS contract catalog.

    The returned projection deliberately describes request syntax only.  It
    contains no installation, load, readiness, network, dynamic-voice, or
    private-runtime observation and never imports or calls the retained TTS
    gateway.
    """

    models: dict[str, dict[str, Any]] = {}
    for model in sorted(TTS_STATIC_MODELS):
        effective_defaults: dict[str, float | int] = dict(_PIPELINE_DEFAULTS)
        effective_defaults.update(_MODEL_DEFAULTS[model])
        projected_names = (*_MODEL_PARAMS[model], "de_reverb", "de_ess", "tolerance")
        models[model] = {
            "component_id": f"tts.{model}",
            "display_name": _MODEL_DISPLAY_NAMES[model],
            "kind": "synthesis_engine",
            "accepted_fields": sorted(
                (_KNOWN_FIELDS
                if model == "vibevoice"
                else _KNOWN_FIELDS - {"reference_artifact_ids"})
                - set(_MODEL_EXCLUDED_FIELDS[model])
            ),
            "supports_reference_voice": _MODEL_SETUP[model].get("ref_audio") is True,
            "required_fields": list(_MODEL_REQUIRED_FIELDS[model]),
            "required_rules": _required_rules(model),
            "model_parameter_names": list(_MODEL_PARAMS[model]),
            "field_overrides": json.loads(json.dumps(_MODEL_FIELD_OVERRIDES.get(model, {}))),
            "effective_parameter_defaults": {
                name: effective_defaults[name]
                for name in projected_names
                if name in effective_defaults
            },
            "audio_profile_defaults": _public_audio_profile_defaults(model),
            "text_chunk_limit": TTS_TEXT_LIMITS[model],
            "output_formats": sorted(_OUTPUT_FORMATS),
            **dict(_MODEL_VOICE_EXTRAS.get(model, {})),
            **(
                {
                    "reference_artifact_media_types": list(
                        TTS_VIBEVOICE_REFERENCE_MEDIA_TYPES
                    )
                }
                if model == "vibevoice"
                else {}
            ),
        }

    catalog: dict[str, Any] = {
        "catalog_id": TTS_SYNTHESIS_CATALOG_ID,
        "catalog_version": TTS_SYNTHESIS_CATALOG_VERSION,
        "schema_version": TTS_SYNTHESIS_CATALOG_SCHEMA_VERSION,
        "authority": "agent_rocko.tts_static_planning",
        "field_contracts": _field_contracts(),
        "global_limits": {
            "max_f5_reference_text_chars": MAX_TTS_REFERENCE_TEXT_CHARS,
            "max_reference_artifact_bytes": MAX_TTS_REFERENCE_ARTIFACT_BYTES,
            "max_reference_artifact_total_bytes": (
                MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES
            ),
            "max_vibevoice_reference_artifacts": MAX_TTS_REFERENCE_ARTIFACTS,
            "max_project_name_chars": MAX_TTS_PROJECT_NAME_CHARS,
            "max_output_stem_chars": MAX_TTS_OUTPUT_STEM_CHARS,
            "max_project_component_utf8_bytes": MAX_TTS_PROJECT_COMPONENT_BYTES,
            "max_synthesis_chunks": MAX_TTS_STATIC_CHUNKS,
            "max_synthesis_text_chars": MAX_TTS_STATIC_TEXT_CHARS,
        },
        "models": models,
        "auxiliaries": {
            "whisper": {
                "component_id": "tts.whisper",
                "kind": "transcription_auxiliary",
                "accepted_synthesis_fields": [
                    "generate_srt",
                    "srt_size",
                    "srt_words_per_line",
                    "verify_whisper",
                    "whisper_model",
                ],
                "required_fields": [],
                "sizes": sorted(_WHISPER_SIZES),
                "default_size": "base",
            }
        },
        "dynamic_voices_included": False,
        "installation_state_included": False,
        "load_state_included": False,
        "readiness_included": False,
        "network_reachability_included": False,
        "starts_process": False,
        "loads_weights": False,
        "mutates_state": False,
        "requires_private_runtime": False,
    }
    encoded = json.dumps(
        catalog,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return {**catalog, "catalog_sha256": hashlib.sha256(encoded).hexdigest()}


class TtsStaticPlanningError(ValueError):
    """A deterministic TTS request cannot be planned safely."""


def _validate_tts_project_component(
    value: Any,
    field: str,
    *,
    maximum_chars: int,
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TtsStaticPlanningError(f"{field} must be a string")
    if not value or not value.strip():
        raise TtsStaticPlanningError(f"{field} cannot be empty when present")
    if value != value.strip():
        raise TtsStaticPlanningError(
            f"{field} cannot have leading or trailing whitespace"
        )
    if len(value) > maximum_chars:
        raise TtsStaticPlanningError(
            f"{field} exceeds the {maximum_chars}-character limit"
        )
    if len(value.encode("utf-8")) > MAX_TTS_PROJECT_COMPONENT_BYTES:
        raise TtsStaticPlanningError(
            f"{field} exceeds the {MAX_TTS_PROJECT_COMPONENT_BYTES}-byte UTF-8 limit"
        )
    if (
        value in {".", ".."}
        or value.startswith((".", "/", "\\", "~"))
        or _WINDOWS_DRIVE_PATH.match(value)
        or "/" in value
        or "\\" in value
        or ":" in value
        or any(character in '<>"|?*' for character in value)
        or _ENV_EXPANSION.search(value)
        or any(unicodedata.category(character).startswith("C") for character in value)
        or value.endswith((".", " "))
    ):
        raise TtsStaticPlanningError(
            f"{field} must be one safe portable path component"
        )
    windows_basename = value.split(".", 1)[0].rstrip(" ").casefold()
    if windows_basename in _WINDOWS_RESERVED_COMPONENTS:
        raise TtsStaticPlanningError(f"{field} is a reserved Windows name")
    return value


def validate_tts_project_assignment(
    project_name: Any,
    output_stem: Any,
) -> tuple[str | None, str | None]:
    """Validate one path-free private compatibility-project selection."""

    project = _validate_tts_project_component(
        project_name,
        "project_name",
        maximum_chars=MAX_TTS_PROJECT_NAME_CHARS,
    )
    stem = _validate_tts_project_component(
        output_stem,
        "output_stem",
        maximum_chars=MAX_TTS_OUTPUT_STEM_CHARS,
    )
    if stem is not None and project is None:
        raise TtsStaticPlanningError("output_stem requires project_name")
    return project, stem


def validate_tts_voice_identifier(model: str, value: Any) -> str | None:
    """Return one safe public voice identifier, never a private path.

    The retained gateway intentionally understands filesystem paths for its
    private multipart and worker flows.  Agent Rocko's public synthesis seam
    does not: callers select an uploaded voice by its basename, a built-in
    voice identifier, or a model-native description.  Bark's official
    ``v2/<language>_speaker_<n>`` identifiers are the sole slash-bearing
    symbolic form in the donor catalog and are recognized exactly here.
    """

    if value is None:
        return None
    if not isinstance(value, str):
        raise TtsStaticPlanningError("voice must be a string")
    voice = value.strip()
    if not voice:
        return ""
    if "\x00" in voice:
        raise TtsStaticPlanningError("voice cannot contain a NUL byte")
    if model == "bark" and _BARK_VOICE_ID.fullmatch(voice):
        return voice
    if (model in _MODEL_STATIC_VOICES_ONLY
            and voice.casefold() not in {item.casefold() for item in _MODEL_STATIC_VOICES[model]}):
        raise TtsStaticPlanningError(f"{model} requires a supported built-in voice name")
    if (
        voice in {".", ".."}
        or voice.startswith(("/", "\\", "~"))
        or _WINDOWS_DRIVE_PATH.match(voice)
        or "/" in voice
        or "\\" in voice
        or voice.casefold().startswith("file:")
        or voice.startswith(("$", "%"))
        or _ENV_EXPANSION.search(voice)
    ):
        raise TtsStaticPlanningError(
            "voice must be a public identifier or description, not a path-like value"
        )
    return voice


def validate_f5_reference_text(value: Any) -> str:
    """Return the bounded F5 transcript; never permit upstream auto-ASR."""

    if not isinstance(value, str):
        raise TtsStaticPlanningError(
            "f5 requires a non-empty reference_text transcript"
        )
    if len(value) > MAX_TTS_REFERENCE_TEXT_CHARS:
        raise TtsStaticPlanningError(
            f"reference_text exceeds the {MAX_TTS_REFERENCE_TEXT_CHARS}-character limit"
        )
    reference_text = value.strip()
    if not reference_text or reference_text.casefold() in {"none", "null"}:
        raise TtsStaticPlanningError(
            "f5 requires a non-empty reference_text transcript"
        )
    return reference_text


def validate_vibevoice_reference_artifact_ids(
    model: str,
    value: Any,
    *,
    voice: str | None,
    mode: str | None = None,
) -> tuple[str, ...]:
    """Validate path-free ordered audio references (VibeVoice cloning or Chatterbox VC)."""

    if value is None:
        references: tuple[str, ...] = ()
    else:
        # Application-service ingress freezes JSON arrays as tuples before
        # dispatch; direct static callers retain normal lists.
        if not isinstance(value, (list, tuple)):
            raise TtsStaticPlanningError(
                "reference_artifact_ids must be an ordered JSON array"
            )
        if not 1 <= len(value) <= MAX_TTS_REFERENCE_ARTIFACTS:
            raise TtsStaticPlanningError(
                "reference_artifact_ids must contain between one and four artifacts"
            )
        normalized: list[str] = []
        for artifact_id in value:
            if (
                not isinstance(artifact_id, str)
                or _ARTIFACT_ID.fullmatch(artifact_id) is None
            ):
                raise TtsStaticPlanningError(
                    "reference_artifact_ids must contain exact product artifact identities"
                )
            normalized.append(artifact_id)
        references = tuple(normalized)

    chatterbox_vc = model == "chatterbox" and mode == "voice_conversion"
    if references and model != "vibevoice" and not chatterbox_vc:
        raise TtsStaticPlanningError(
            "reference_artifact_ids are supported only by vibevoice or chatterbox voice_conversion"
        )
    if chatterbox_vc:
        if len(references) > 2:
            raise TtsStaticPlanningError(
                "chatterbox voice_conversion accepts 1 artifact ([source_audio]) or 2 artifacts ([source_audio, target_voice])"
            )
        if len(references) == 2 and voice:
            raise TtsStaticPlanningError(
                "chatterbox voice_conversion cannot combine voice with a second target_voice artifact"
            )
        return references
    if references and voice:
        raise TtsStaticPlanningError(
            "voice and reference_artifact_ids are mutually exclusive"
        )
    return references


def validate_vibevoice_speaker_bounds(text: str, reference_count: int) -> None:
    if reference_count < 1:
        return
    source = unicodedata.normalize("NFKC", text)
    for match in re.finditer(r"\bSpeaker\s+(\d+)\s*:", source, re.IGNORECASE):
        speaker = int(match.group(1))
        if not 1 <= speaker <= reference_count:
            raise TtsStaticPlanningError(
                "Speaker N must select one of the ordered reference artifacts"
            )


def normalize_text(text: str) -> str:
    """Normalize text exactly as the retained TTS backend does."""

    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[a-z])\.(?=[A-Z])", ". ", text)
    return re.sub(r"\s+", " ", text).strip()


def chunk_text(text: str, max_chars: int = 250, min_merge: int = 30) -> list[str]:
    """Split text on sentence, clause, and word boundaries without mid-word cuts."""

    if max_chars <= 0:
        raise ValueError(f"max_chars must be positive, got {max_chars}")
    text = normalize_text(text)
    if len(text) <= max_chars:
        return [text] if text else []

    text = re.sub(r"([.!?])\1{3,}", r"\1\1\1", text)
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", text)
        if sentence.strip()
    ]

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > max_chars:
            clauses = [
                clause.strip()
                for clause in re.split(r"(?<=[,;:\u2014])\s+", sentence)
                if clause.strip()
            ]
            for clause in clauses:
                if len(clause) > max_chars:
                    current = _append_long_clause(
                        chunks, current, clause, max_chars=max_chars
                    )
                    continue
                candidate = f"{current} {clause}".strip() if current else clause
                if len(candidate) > max_chars:
                    if current:
                        chunks.append(current)
                    current = clause
                else:
                    current = candidate
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) > max_chars:
            if current:
                chunks.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        chunks.append(current)

    index = 0
    while index < len(chunks) - 1:
        if len(chunks[index + 1]) < min_merge:
            candidate = f"{chunks[index]} {chunks[index + 1]}".strip()
            if len(candidate) <= max_chars:
                chunks[index] = candidate
                del chunks[index + 1]
                continue
        index += 1
    return chunks


def _append_long_clause(
    chunks: list[str], current: str, clause: str, *, max_chars: int
) -> str:
    pending = ""
    for source_word in clause.split():
        word = source_word
        while len(word) > max_chars:
            if pending:
                current = _append_fragment(chunks, current, pending, max_chars)
                pending = ""
            if current:
                chunks.append(current)
                current = ""
            chunks.append(word[:max_chars])
            word = word[max_chars:]
        if not word:
            continue
        candidate = f"{pending} {word}".strip() if pending else word
        if len(candidate) > max_chars:
            if pending:
                current = _append_fragment(chunks, current, pending, max_chars)
            pending = word
        else:
            pending = candidate
    if pending:
        current = _append_fragment(chunks, current, pending, max_chars)
    return current


def _append_fragment(
    chunks: list[str], current: str, fragment: str, max_chars: int
) -> str:
    candidate = f"{current} {fragment}".strip() if current else fragment
    if len(candidate) <= max_chars:
        return candidate
    if current:
        chunks.append(current)
    return fragment


def chunk_text_for_model(text: str, model_id: str) -> list[str]:
    """Apply the donor-proven model-specific chunk boundary policy."""

    max_chars = TTS_TEXT_LIMITS.get(model_id, TTS_TEXT_LIMITS["default"])
    if model_id == "vibevoice":
        return _chunk_vibevoice_script(text, max_chars)
    if model_id == "dia":
        return _chunk_dia_script(text, max_chars)
    if model_id == "drama3":
        return _chunk_drama_script(text, max_chars)
    if model_id == "voxcpm2":
        return _chunk_voxcpm2_design(text, max_chars)
    min_merge = 40 if model_id == "kokoro" else 30
    return chunk_text(text, max_chars=max_chars, min_merge=min_merge)


def _pack_script_turns(turns: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for turn in turns:
        candidate = f"{current}\n{turn}" if current else turn
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = turn
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _prefixed_fragments(prefix: str, content: str, max_chars: int) -> list[str]:
    available = max_chars - len(prefix) - 1
    if available < 1:
        raise ValueError(f"Script prefix is too long for a {max_chars}-character chunk")
    fragments = chunk_text(content, max_chars=available, min_merge=min(30, available))
    return [f"{prefix} {fragment}" for fragment in fragments] or [prefix]


def _chunk_vibevoice_script(text: str, max_chars: int) -> list[str]:
    source = unicodedata.normalize("NFKC", str(text or ""))
    source = re.sub(
        r"[ \t]+(?=Speaker\s+\d+\s*:)",
        "\n",
        source,
        flags=re.IGNORECASE,
    )
    lines = [normalize_text(line) for line in source.splitlines() if line.strip()]
    if not lines:
        return []

    turns: list[str] = []
    current_speaker = 1
    for line in lines:
        match = re.match(r"^Speaker\s+(\d+)\s*:\s*(.*)$", line, re.IGNORECASE)
        if match:
            current_speaker = int(match.group(1))
            content = match.group(2).strip()
        else:
            content = line
        if content:
            turns.extend(
                _prefixed_fragments(f"Speaker {current_speaker}:", content, max_chars)
            )
    return _pack_script_turns(turns, max_chars)


def _chunk_dia_script(text: str, max_chars: int) -> list[str]:
    source = normalize_text(text)
    if not source:
        return []
    turns: list[str] = []
    current_tag = "[S1]"
    for piece in re.split(r"(?=\[S\d+\])", source, flags=re.IGNORECASE):
        piece = piece.strip()
        if not piece:
            continue
        match = re.match(r"^\[S(\d+)\]\s*(.*)$", piece, re.IGNORECASE)
        if match:
            current_tag = f"[S{match.group(1)}]"
            content = match.group(2).strip()
        else:
            content = piece
        if content:
            turns.extend(_prefixed_fragments(current_tag, content, max_chars))
    return _pack_script_turns(turns, max_chars)


def _chunk_drama_script(text: str, max_chars: int) -> list[str]:
    """Carry the active speaker into every independently synthesized chunk."""
    source = normalize_text(text)
    if not source:
        return []
    turns = []
    speaker = '<|speaker:0|>'
    for piece in re.split(r'(?=<\|speaker:\d+\|>)', source):
        match = re.match(r'^(<\|speaker:\d+\|>)\s*(.*)$', piece.strip())
        if match:
            speaker, content = match.groups()
        else:
            content = piece.strip()
        if content:
            turns.extend(_prefixed_fragments(speaker, content, max_chars))
    return _pack_script_turns(turns, max_chars)


def _chunk_voxcpm2_design(text: str, max_chars: int) -> list[str]:
    source = normalize_text(text)
    match = re.match(r"^(\([^)]{1,500}\))\s*(.*)$", source)
    if not match or not match.group(2).strip():
        return chunk_text(source, max_chars=max_chars, min_merge=30)
    return _prefixed_fragments(match.group(1), match.group(2).strip(), max_chars)


def sanitize_for_whisper(text: str) -> str:
    """Normalize expected text for the transferred Whisper comparison."""

    text = text.lower()
    text = re.sub(r"(?<!\w)'|'(?!\w)", " ", text)
    text = re.sub(r"[^\w\s']", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def validate_model_numeric_parameters(model: str, request: Mapping[str, Any]) -> None:
    """Apply the same declared engine bounds in public and private preflight."""
    if request.get("top_k") is not None:
        value = request["top_k"]
        bounds = {"minimum": 1, "maximum": 200,
                  **_MODEL_FIELD_OVERRIDES.get(model, {}).get("top_k", {})}
        if (type(value) is not int or not bounds["minimum"] <= value <= bounds["maximum"]):
            raise TtsStaticPlanningError(f"{model}: top k is outside its supported range")
    for field, contract in _MODEL_FIELD_OVERRIDES.get(model, {}).items():
        if field not in _NUMBER_RANGES and field not in _INTEGER_RANGES:
            continue
        value = request.get(field)
        if value is None:
            continue
        label = {"cfg_scale": "guidance strength"}.get(field, field.replace("_", " "))
        prefix = f"{_MODEL_DISPLAY_NAMES.get(model, model)}: {label}"
        if type(value) not in (int, float) or not math.isfinite(value):
            raise TtsStaticPlanningError(f"{prefix} must be a finite number")
        for bound, rejected, description in (
            ("minimum", lambda n: value < n, "at least"),
            ("maximum", lambda n: value > n, "at most"),
            ("exclusive_minimum", lambda n: value <= n, "greater than"),
        ):
            if bound in contract and rejected(contract[bound]):
                raise TtsStaticPlanningError(f"{prefix} must be {description} {contract[bound]} (allowed range)")


def plan_tts_synthesis(model: str, request: Mapping[str, Any]) -> dict[str, Any]:
    """Return an exact, bounded synthesis plan without runtime effects."""

    if not isinstance(model, str) or model not in TTS_STATIC_MODELS:
        raise TtsStaticPlanningError("model is not a registered TTS engine")
    if not isinstance(request, Mapping):
        raise TtsStaticPlanningError("request must be an object")
    forbidden = sorted(set(request) & _FORBIDDEN_FIELDS)
    if forbidden:
        raise TtsStaticPlanningError(
            "request contains private path or raw audio fields: " + ", ".join(forbidden)
        )
    unknown = sorted(set(request) - _KNOWN_FIELDS)
    if unknown:
        raise TtsStaticPlanningError(
            "request contains unsupported fields: " + ", ".join(unknown)
        )
    excluded = [name for name in _MODEL_EXCLUDED_FIELDS[model]
                if request.get(name) not in (None, "")]
    if excluded:
        raise TtsStaticPlanningError(f"{model} does not support: " + ", ".join(excluded))
    chatterbox_mode = request.get("mode") if model == "chatterbox" else None
    if model == "chatterbox" and chatterbox_mode is not None:
        if chatterbox_mode not in {"tts", "voice_conversion"}:
            raise TtsStaticPlanningError("chatterbox mode must be 'tts' or 'voice_conversion'")
    chatterbox_vc = model == "chatterbox" and chatterbox_mode == "voice_conversion"
    text = request.get("text")
    if chatterbox_vc and (text is None or (isinstance(text, str) and not text.strip())):
        text = "[voice_conversion]"
    if not isinstance(text, str) or not text.strip():
        raise TtsStaticPlanningError("text must be a non-empty string")
    if len(text) > MAX_TTS_STATIC_TEXT_CHARS:
        raise TtsStaticPlanningError(
            f"text exceeds the {MAX_TTS_STATIC_TEXT_CHARS}-character limit"
        )
    _validate_static_fields(request)
    validate_model_numeric_parameters(model, request)
    worker_id = validate_tts_worker_id(request.get("worker_id"))
    if worker_id is not None and not worker_id.startswith(model + "-"):
        raise TtsStaticPlanningError("worker_id belongs to a different Speech model")
    allowed_languages = _MODEL_LANGUAGES.get(model)
    if (allowed_languages is not None and request.get("language") is not None
            and request["language"] not in allowed_languages):
        raise TtsStaticPlanningError(
            "language is unsupported for XTTS" if model == "xtts"
            else f"language is unsupported for {model}")
    project_name, output_stem = validate_tts_project_assignment(
        request.get("project_name"), request.get("output_stem")
    )
    voice = validate_tts_voice_identifier(model, request.get("voice"))
    reference_artifact_ids = validate_vibevoice_reference_artifact_ids(
        model,
        request.get("reference_artifact_ids"),
        voice=voice,
        mode=chatterbox_mode,
    )
    required_fields = _MODEL_REQUIRED_FIELDS[model]
    if "voice" in required_fields and not voice:
        raise TtsStaticPlanningError(f"{model} requires a voice artifact name")
    if "reference_text" in required_fields:
        validate_f5_reference_text(request.get("reference_text"))
    for field in required_fields:
        if field in {"text", "voice", "reference_text"}:
            continue  # These have their own stricter validation above.
        value = request.get(field)
        if not isinstance(value, str) or not value.strip():
            raise TtsStaticPlanningError(f"{model} requires {field}")
    if model == "vibevoice" and not voice and not reference_artifact_ids:
        raise TtsStaticPlanningError(
            "vibevoice requires voice or reference_artifact_ids"
        )
    if chatterbox_vc and not reference_artifact_ids:
        raise TtsStaticPlanningError(
            "chatterbox voice_conversion requires reference_artifact_ids with at least source audio"
        )
    if reference_artifact_ids and project_name is not None:
        raise TtsStaticPlanningError(
            "project assignment is unavailable with ordered VibeVoice references"
        )

    raw_text = text.strip()
    if reference_artifact_ids and model == "vibevoice":
        validate_vibevoice_speaker_bounds(raw_text, len(reference_artifact_ids))
    chunks = chunk_text_for_model(raw_text, model)
    output_format = str(
        request.get("output_format") or _FIELD_DEFAULTS["output_format"]
    ).strip().casefold()
    if output_format not in _OUTPUT_FORMATS:
        raise TtsStaticPlanningError("output_format is unsupported")
    srt_size = str(
        request.get("srt_size") or _FIELD_DEFAULTS["srt_size"]
    ).strip().casefold()
    if srt_size not in _WHISPER_SIZES:
        raise TtsStaticPlanningError("srt_size is unsupported")
    whisper_model = request.get("whisper_model")
    if whisper_model is not None:
        normalized_whisper_model = whisper_model.strip().casefold()
        if normalized_whisper_model not in _WHISPER_SIZES:
            raise TtsStaticPlanningError("whisper_model is unsupported")
    from .speech_verification import asr_language_for_synthesis, validate_recognizer_language
    try:
        asr_language = asr_language_for_synthesis(model, request.get("language"), voice=voice)
        if request.get("verify_whisper", _FIELD_DEFAULTS["verify_whisper"]):
            validate_recognizer_language(whisper_model or "base", asr_language, raw_text)
        if request.get("generate_srt", _FIELD_DEFAULTS["generate_srt"]):
            validate_recognizer_language(srt_size, asr_language, raw_text)
    except ValueError as error:
        raise TtsStaticPlanningError(str(error)) from error

    effective: dict[str, float | int] = dict(_PIPELINE_DEFAULTS)
    effective.update(_MODEL_DEFAULTS[model])
    for name, value in request.items():
        if value is not None and name in {
            *_MODEL_PARAMS[model],
            "de_reverb",
            "de_ess",
            "tolerance",
        }:
            effective[name] = value
    projected_names = (*_MODEL_PARAMS[model], "de_reverb", "de_ess", "tolerance")
    effective_params = {
        name: effective[name] for name in projected_names if name in effective
    }
    effective_audio_profile = _public_audio_profile_defaults(model)
    for name in _AUDIO_PROFILE_EDITABLE_FIELDS:
        value = request.get(name)
        if value is not None:
            effective_audio_profile[name] = value
    per_chunk = _INFER_TIMEOUT_SECONDS.get(model, 300.0) / 10.0
    return {
        "planning_authority": "agent_rocko.tts_static_planning",
        "model": model,
        "text_chars": len(raw_text),
        "model_chunk_limit": TTS_TEXT_LIMITS[model],
        "chunks": [
            {"index": index, "chars": len(chunk), "text": chunk}
            for index, chunk in enumerate(chunks)
        ],
        "chunk_count": len(chunks),
        "too_many_chunks": len(chunks) > MAX_TTS_STATIC_CHUNKS,
        "max_chunks": MAX_TTS_STATIC_CHUNKS,
        "estimated_runtime_sec": int(len(chunks) * per_chunk),
        "output_format": output_format,
        "verify_whisper": bool(
            request.get("verify_whisper", _FIELD_DEFAULTS["verify_whisper"])
        ),
        "effective_params": effective_params,
        "effective_audio_profile": effective_audio_profile,
        "reference_artifact_count": len(reference_artifact_ids),
        **({"worker_id": worker_id} if worker_id is not None else {}),
        "reference_artifact_order_sha256": (
            None
            if not reference_artifact_ids
            else hashlib.sha256(
                json.dumps(
                    list(reference_artifact_ids),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
        ),
        **(
            {}
            if project_name is None
            else {
                "project_assignment": {
                    "project_name": project_name,
                    "output_stem": output_stem or model,
                    "storage_role": "private_compatibility_grouping",
                }
            }
        ),
        "starts_process": False,
        "loads_weights": False,
        "requires_private_runtime": False,
    }


def validate_tts_worker_id(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or re.fullmatch(r"[a-z][a-z0-9_]{0,31}-[0-9a-f]{32}", value) is None:
        raise TtsStaticPlanningError("worker_id must be an exact current Speech worker handle")
    return value


def _validate_static_fields(request: Mapping[str, Any]) -> None:
    for name in _BOOLEAN_FIELDS:
        value = request.get(name)
        if value is not None and not isinstance(value, bool):
            raise TtsStaticPlanningError(f"{name} must be boolean")
    for name in _STRING_FIELDS:
        value = request.get(name)
        if value is not None and not isinstance(value, str):
            raise TtsStaticPlanningError(f"{name} must be a string")
    for name, (minimum, maximum) in _INTEGER_RANGES.items():
        value = request.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise TtsStaticPlanningError(f"{name} must be an integer")
        # Engine-specific top-k bounds are checked by the shared validator.
        if name != "top_k" and (value < minimum or (maximum is not None and value > maximum)):
            raise TtsStaticPlanningError(f"{name} is outside its supported range")
    for name, (minimum, maximum) in _NUMBER_RANGES.items():
        value = request.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TtsStaticPlanningError(f"{name} must be a number")
        numeric = float(value)
        if not math.isfinite(numeric):
            raise TtsStaticPlanningError(f"{name} must be finite")
        if minimum is not None and (numeric < minimum or (
            name in _EXCLUSIVE_MINIMUM_FIELDS and numeric == minimum
        )):
            raise TtsStaticPlanningError(f"{name} is outside its supported range")
        if maximum is not None and numeric > maximum:
            raise TtsStaticPlanningError(f"{name} is outside its supported range")


__all__ = [
    "MAX_TTS_OUTPUT_STEM_CHARS",
    "MAX_TTS_PROJECT_COMPONENT_BYTES",
    "MAX_TTS_PROJECT_NAME_CHARS",
    "MAX_TTS_REFERENCE_TEXT_CHARS",
    "MAX_TTS_REFERENCE_ARTIFACTS",
    "MAX_TTS_REFERENCE_ARTIFACT_BYTES",
    "MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES",
    "MAX_TTS_STATIC_CHUNKS",
    "MAX_TTS_STATIC_TEXT_CHARS",
    "TTS_STATIC_MODELS",
    "TTS_AUDIO_PROFILES",
    "TTS_SYNTHESIS_CATALOG_ID",
    "TTS_SYNTHESIS_CATALOG_SCHEMA_VERSION",
    "TTS_SYNTHESIS_CATALOG_VERSION",
    "TTS_TRANSCRIPTION_TASKS",
    "TTS_VIBEVOICE_REFERENCE_MEDIA_TYPES",
    "TTS_WHISPER_SIZES",
    "TTS_TEXT_LIMITS",
    "TtsStaticPlanningError",
    "chunk_text",
    "chunk_text_for_model",
    "normalize_text",
    "plan_tts_synthesis",
    "sanitize_for_whisper",
    "tts_synthesis_contract_catalog",
    "validate_f5_reference_text",
    "validate_tts_project_assignment",
    "validate_tts_voice_identifier",
    "validate_vibevoice_reference_artifact_ids",
    "validate_vibevoice_speaker_bounds",
]
