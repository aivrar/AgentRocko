from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

import pytest

import agent_rocko.tts_static_planning as static_planning
from agent_rocko.tts_engine_registry import SYNTHESIS_ENGINE_IDS, TTS_ENGINES, asr_backend_ids


@pytest.mark.parametrize("model", sorted(TTS_ENGINES))
def test_current_registry_models_have_valid_exact_worker_handles(model):
    handle = model + "-" + "a" * 32
    assert static_planning.validate_tts_worker_id(handle) == handle


@pytest.mark.parametrize("handle", ["_qwen-" + "a" * 32, "x" * 33 + "-" + "a" * 32,
    "qwen3tts-custom-" + "a" * 32, "qwen-" + "A" * 32, "qwen3tts_custom_small-1"])
def test_worker_handles_keep_prefix_and_incarnation_bounds(handle):
    with pytest.raises(static_planning.TtsStaticPlanningError):
        static_planning.validate_tts_worker_id(handle)


def test_customvoice_small_rejects_ignored_style_and_projects_reference_voice_support():
    models = static_planning.tts_synthesis_contract_catalog()["models"]
    assert "voice_description" not in models["qwen3tts_custom_small"]["accepted_fields"]
    assert "voice_description" not in models["qwen3tts_custom_small"]["field_overrides"]
    assert "voice_description" in models["qwen3tts_custom"]["accepted_fields"]
    with pytest.raises(static_planning.TtsStaticPlanningError, match="does not support.*voice_description"):
        static_planning.plan_tts_synthesis("qwen3tts_custom_small", {
            "text": "Hello", "voice": "ryan", "voice_description": "Speak warmly"})
    static_planning.plan_tts_synthesis("qwen3tts_custom", {
        "text": "Hello", "voice": "ryan", "voice_description": "Speak warmly"})
    assert models["qwen3tts_custom_small"]["supports_reference_voice"] is False
    assert models["kokoro"]["supports_reference_voice"] is False
    assert models["breeze"]["supports_reference_voice"] is True
    assert models["qwen3tts_base_small"]["supports_reference_voice"] is True


def test_qwen_style_capability_matches_actual_generation_modes():
    models = static_planning.tts_synthesis_contract_catalog()["models"]
    for model, entry in TTS_ENGINES.items():
        if entry.get("adapter") != "qwen3_tts":
            continue
        supported = entry["qwen3_mode"] == "design" or (
            entry["qwen3_mode"] == "custom" and entry["variant"] != "0.6b")
        assert ("voice_description" in models[model]["accepted_fields"]) == supported


def test_presets_only_voice_validation_refuses_saved_audio_before_effects():
    for model in ("qwen3tts_custom", "qwen3tts_custom_small"):
        with pytest.raises(static_planning.TtsStaticPlanningError, match="built-in voice"):
            static_planning.plan_tts_synthesis(model, {"text": "Hello", "voice": "myvoice.wav"})
        static_planning.plan_tts_synthesis(model, {"text": "Hello", "voice": "Ryan"})
    static_planning.plan_tts_synthesis("xtts", {"text": "Hello", "voice": "myvoice.wav"})

# The synthesis engines transferred from the donor runtime.
DONOR_MODELS = frozenset({
    "bark", "chatterbox", "csm", "dia", "edge", "f5", "fish", "higgs", "kokoro", "orpheus",
    "outetts", "parler", "qwen", "speecht5", "vibevoice", "vits", "voxcpm2", "voxtral", "xtts",
})
from agent_rocko.tts_static_planning import (
    MAX_TTS_REFERENCE_TEXT_CHARS,
    MAX_TTS_REFERENCE_ARTIFACTS,
    MAX_TTS_REFERENCE_ARTIFACT_BYTES,
    MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES,
    MAX_TTS_OUTPUT_STEM_CHARS,
    MAX_TTS_PROJECT_COMPONENT_BYTES,
    MAX_TTS_PROJECT_NAME_CHARS,
    MAX_TTS_STATIC_CHUNKS,
    MAX_TTS_STATIC_TEXT_CHARS,
    TTS_STATIC_MODELS,
    TTS_SYNTHESIS_CATALOG_ID,
    TTS_SYNTHESIS_CATALOG_SCHEMA_VERSION,
    TTS_SYNTHESIS_CATALOG_VERSION,
    TTS_TEXT_LIMITS,
    TtsStaticPlanningError,
    chunk_text_for_model,
    plan_tts_synthesis,
    tts_synthesis_contract_catalog,
    validate_f5_reference_text,
    validate_tts_project_assignment,
    validate_tts_voice_identifier,
)


def test_static_plan_is_deterministic_and_does_not_import_gateway() -> None:
    module_name = "engines.tts_server.server.tts_api_server"
    imported_before = module_name in sys.modules
    request = {
        "text": "First sentence. Second sentence.",
        "output_format": "FLAC",
        "speed": 1.25,
        "verify_whisper": True,
    }

    first = plan_tts_synthesis("speecht5", request)
    second = plan_tts_synthesis("speecht5", request)

    assert first == second
    assert (module_name in sys.modules) is imported_before
    assert first["planning_authority"] == "agent_rocko.tts_static_planning"
    assert first["requires_private_runtime"] is False
    assert first["starts_process"] is False
    assert first["loads_weights"] is False
    assert first["output_format"] == "flac"
    assert first["effective_params"] == {
        "speed": 1.25,
        "de_reverb": 0.0,
        "de_ess": 0.0,
        "tolerance": 80.0,
    }


def test_path_free_named_project_assignment_is_deterministic_and_no_effect(
    tmp_path: Path,
) -> None:
    module_name = "engines.tts_server.server.tts_api_server"
    imported_before = module_name in sys.modules
    request = {
        "text": "Project-bound narration.",
        "project_name": "documentary-01",
        "output_stem": "opening_take",
    }

    first = plan_tts_synthesis("speecht5", request)
    second = plan_tts_synthesis("speecht5", request)

    assert first == second
    assert (module_name in sys.modules) is imported_before
    assert list(tmp_path.iterdir()) == []
    assert first["project_assignment"] == {
        "project_name": "documentary-01",
        "output_stem": "opening_take",
        "storage_role": "private_compatibility_grouping",
    }
    assert "project_assignment" not in plan_tts_synthesis(
        "speecht5", {"text": "ordinary temporary output"}
    )
    assert plan_tts_synthesis(
        "speecht5",
        {"text": "default stem", "project_name": "documentary-01"},
    )["project_assignment"]["output_stem"] == "speecht5"

    contracts = tts_synthesis_contract_catalog()["field_contracts"]
    assert contracts["project_name"] == {
        "type": "string",
        "default": None,
        "identifier_policy": "safe_portable_project_component",
        "max_chars": MAX_TTS_PROJECT_NAME_CHARS,
        "max_utf8_bytes": MAX_TTS_PROJECT_COMPONENT_BYTES,
    }
    assert contracts["output_stem"] == {
        "type": "string",
        "default": None,
        "identifier_policy": "safe_portable_output_component",
        "max_chars": MAX_TTS_OUTPUT_STEM_CHARS,
        "max_utf8_bytes": MAX_TTS_PROJECT_COMPONENT_BYTES,
        "requires": "project_name",
    }


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        ".",
        "..",
        ".hidden",
        "/absolute",
        r"\absolute",
        r"\\server\share",
        r"C:\private",
        "C:relative",
        "nested/project",
        r"nested\project",
        "trailing.",
        "trailing ",
        " leading",
        "CON",
        "con.txt",
        "CON .txt",
        "CONIN$",
        "COM1",
        "COM¹.txt",
        "lpt9.log",
        "bad:name",
        "bad*name",
        "bad\x00name",
        "bad\nname",
        "~expanded",
        "$PROJECT",
        "x" * (MAX_TTS_PROJECT_NAME_CHARS + 1),
        "😀" * (MAX_TTS_PROJECT_COMPONENT_BYTES // 4 + 1),
    ],
)
def test_named_project_components_fail_closed(value: str) -> None:
    with pytest.raises(TtsStaticPlanningError):
        validate_tts_project_assignment(value, None)
    with pytest.raises(TtsStaticPlanningError):
        validate_tts_project_assignment("safe-project", value)


def test_named_project_assignment_rejects_unowned_combinations() -> None:
    with pytest.raises(TtsStaticPlanningError, match="requires project_name"):
        validate_tts_project_assignment(None, "orphan-stem")
    with pytest.raises(TtsStaticPlanningError, match="ordered VibeVoice"):
        plan_tts_synthesis(
            "vibevoice",
            {
                "text": "Speaker 1: hello",
                "project_name": "project",
                "reference_artifact_ids": [f"sha256:{'1' * 64}"],
            },
        )


def test_synthesis_contract_catalog_is_exact_versioned_and_path_free() -> None:
    module_name = "engines.tts_server.server.tts_api_server"
    imported_before = module_name in sys.modules
    first = tts_synthesis_contract_catalog()
    second = tts_synthesis_contract_catalog()

    assert first == second
    assert (module_name in sys.modules) is imported_before
    assert first["catalog_id"] == TTS_SYNTHESIS_CATALOG_ID
    assert first["catalog_version"] == TTS_SYNTHESIS_CATALOG_VERSION
    assert first["catalog_version"] == "1.9.2"
    assert first["models"]["qwen3tts_base_small"]["display_name"] == "Qwen3-TTS 0.6B Base"
    assert first["models"]["qwen3tts_base"]["display_name"] == "Qwen3-TTS 1.7B Base"
    assert first["schema_version"] == TTS_SYNTHESIS_CATALOG_SCHEMA_VERSION
    assert set(first["models"]) == set(TTS_STATIC_MODELS)
    assert len(first["models"]) == len(SYNTHESIS_ENGINE_IDS)
    assert set(first["auxiliaries"]) == {"whisper"}
    assert first["auxiliaries"]["whisper"]["sizes"] == sorted([
        "base",
        "large",
        "medium",
        "small",
        "tiny",
        "turbo",
        *asr_backend_ids(),
    ])
    assert first["global_limits"] == {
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
    }
    assert first["dynamic_voices_included"] is False
    assert first["installation_state_included"] is False
    assert first["load_state_included"] is False
    assert first["readiness_included"] is False
    assert first["network_reachability_included"] is False
    assert first["requires_private_runtime"] is False
    assert first["starts_process"] is False
    assert first["loads_weights"] is False
    assert first["mutates_state"] is False

    digest_payload = dict(first)
    digest = digest_payload.pop("catalog_sha256")
    encoded = json.dumps(
        digest_payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert digest == hashlib.sha256(encoded).hexdigest()

    serialized = json.dumps(first, sort_keys=True)
    for forbidden in (
        '"deliver_to"',
        '"reference_audio"',
        '"reference_audios"',
        '"save_path"',
        '"endpoint"',
        '"port"',
        '"token"',
        '"command"',
        '"repository"',
    ):
        assert forbidden not in serialized


def test_catalog_preserves_exact_safe_donor_voice_extras() -> None:
    expected = {
        "bark": {
            "default_voice": "v2/en_speaker_6",
            "example": "[laughs] That was fun!",
        },
        "dia": {
            "example": "[S1] Hello there! (laughs) [S2] Hey, how are you?"
        },
        "fish": {"example": "The silver river flows quietly."},
        "higgs": {"example": "The lantern glows beside us."},
        "qwen": {
            "default_voice": "Chelsie",
            "example": "The lantern glows beside us.",
        },
        "vibevoice": {
            "example": "Speaker 1: Welcome.\nSpeaker 2: Glad to be here."
        },
        "voxtral": {
            "default_voice": "casual_male",
            "example": "The lantern glows beside us.",
        },
        "voxcpm2": {
            "example": "(A warm, calm adult voice)The lantern glows beside us."
        },
        "csm": {
            "default_voice": "speaker_0",
            "example": "The lantern glows beside us.",
        },
        "orpheus": {
            "default_voice": "tara",
            "example": "The lantern glows beside us. <chuckle>",
        },
    }
    models = tts_synthesis_contract_catalog()["models"]
    observed = {
        model: {
            key: row[key]
            for key in ("default_voice", "example")
            if key in row
        }
        for model, row in models.items()
        if ("default_voice" in row or "example" in row) and model in DONOR_MODELS
    }

    assert observed == expected
    donor_rows = [row for model, row in models.items() if model in DONOR_MODELS]
    assert sum("example" in row for row in donor_rows) == 10
    assert sum("default_voice" in row for row in donor_rows) == 5
    for model, row in expected.items():
        if "default_voice" in row:
            assert (
                validate_tts_voice_identifier(model, row["default_voice"])
                == row["default_voice"]
            )
    assert all("note" not in row for row in models.values())


def test_catalog_and_dry_run_project_exact_effective_audio_profiles() -> None:
    catalog = tts_synthesis_contract_catalog()
    profiles = static_planning.TTS_AUDIO_PROFILES
    editable = static_planning._AUDIO_PROFILE_EDITABLE_FIELDS

    assert set(profiles) == {*TTS_STATIC_MODELS, "default"}
    assert profiles["bark"]["history_reset_every"] == 5
    for model, row in catalog["models"].items():
        assert row["audio_profile_defaults"] == {
            name: profiles[model][name] for name in (*editable, "sample_rate")
        }
        assert set(row["audio_profile_defaults"]) == {*editable, "sample_rate"}
        assert "history_reset_every" not in row["audio_profile_defaults"]

    overrides = {
        "inter_pause_sec": 0.5,
        "front_pad_sec": 0.2,
        "padding_sec": 0.75,
        "trim_db": -30.0,
        "min_silence_ms": 350,
        "front_protect_ms": 120,
        "end_protect_ms": 900,
        "clipping": 0.9,
        "lufs": -20.0,
    }
    default_profile = {
        name: profiles["speecht5"][name]
        for name in (*editable, "sample_rate")
    }
    expected = {**default_profile, **overrides}
    plan = plan_tts_synthesis("speecht5", {"text": "hello", **overrides})

    assert plan["effective_audio_profile"] == expected
    assert plan["effective_audio_profile"]["sample_rate"] == 16_000
    assert plan_tts_synthesis("speecht5", {"text": "hello"})[
        "effective_audio_profile"
    ] == default_profile
    with pytest.raises(TtsStaticPlanningError, match="unsupported"):
        plan_tts_synthesis(
            "speecht5", {"text": "hello", "sample_rate": 48_000}
        )


def test_catalog_and_static_validator_cover_the_same_request_contract() -> None:
    catalog = tts_synthesis_contract_catalog()
    fields = catalog["field_contracts"]
    assert len(fields) == 49
    assert fields['crossfade_sec']['minimum'] == 0
    assert fields['crossfade_sec']['maximum'] == .25

    for model, contract in catalog["models"].items():
        expected_fields = set(fields)
        if model != "vibevoice":
            expected_fields.remove("reference_artifact_ids")
        if model in {"qwen3tts_custom_small", "qwen3tts_base", "qwen3tts_base_small"}:
            expected_fields.remove("voice_description")
        assert set(contract["accepted_fields"]) == expected_fields
        request: dict[str, object] = {"text": "hello"}
        if model == "vibevoice":
            request["reference_artifact_ids"] = [f"sha256:{'1' * 64}"]
        if "voice" in contract["required_fields"]:
            request["voice"] = "voice.wav"
        if "reference_text" in contract["required_fields"]:
            request["reference_text"] = "Exact spoken transcript."
        if "voice_description" in contract["required_fields"]:
            request["voice_description"] = "A calm, clear voice."
        plan = plan_tts_synthesis(model, request)
        assert plan["model_chunk_limit"] == contract["text_chunk_limit"]
        assert plan["effective_params"] == contract["effective_parameter_defaults"]
        assert plan["effective_audio_profile"] == contract["audio_profile_defaults"]
        for output_format in contract["output_formats"]:
            plan_tts_synthesis(model, {**request, "output_format": output_format})

    representative: dict[str, object] = {
        "boolean": True,
        "integer": 0,
        "number": 1.0,
        "string": "value",
    }
    for name, contract in fields.items():
        if name == "text":
            continue
        if "formats" in contract:
            value: object = contract["formats"][0]
        elif "values" in contract:
            value = contract["values"][0]
        elif name == "voice":
            value = "voice.wav"
        elif name == "worker_id":
            value = "speecht5-" + "a" * 32
        elif name == "reference_artifact_ids":
            value = [f"sha256:{'1' * 64}"]
        elif "minimum" in contract:
            value = contract["minimum"]
        elif "maximum" in contract:
            value = contract["maximum"]
        else:
            value = representative[contract["type"]]
        validation_model = "vibevoice" if name == "reference_artifact_ids" else "speecht5"
        validation_request = {"text": "Speaker 1: hello", name: value}
        if name == "output_stem":
            validation_request["project_name"] = "project"
        plan_tts_synthesis(validation_model, validation_request)

        wrong_type: object = {
            "boolean": 1,
            "integer": True,
            "number": "1",
            "string": 1,
            "array": "not-an-array",
        }[contract["type"]]
        with pytest.raises(TtsStaticPlanningError):
            wrong_request = {"text": "Speaker 1: hello", name: wrong_type}
            if name == "output_stem":
                wrong_request["project_name"] = "project"
            plan_tts_synthesis(validation_model, wrong_request)
        if "minimum" in contract:
            below = contract["minimum"] - 1
            with pytest.raises(TtsStaticPlanningError, match="range"):
                plan_tts_synthesis("speecht5", {"text": "hello", name: below})
        if "maximum" in contract:
            above = contract["maximum"] + 1
            with pytest.raises(TtsStaticPlanningError, match="range"):
                plan_tts_synthesis("speecht5", {"text": "hello", name: above})

    with pytest.raises(TtsStaticPlanningError, match="unsupported"):
        plan_tts_synthesis("speecht5", {"text": "hello", "unlisted": True})
    with pytest.raises(TtsStaticPlanningError, match="whisper_model"):
        plan_tts_synthesis(
            "speecht5", {"text": "hello", "whisper_model": "unknown"}
        )
    for size in catalog["auxiliaries"]["whisper"]["sizes"]:
        plan_tts_synthesis(
            "speecht5",
            {"text": "hello", "srt_size": size, "whisper_model": size},
        )


def test_catalog_required_rules_are_enforced_by_static_planning() -> None:
    catalog = tts_synthesis_contract_catalog()
    assert catalog["models"]["f5"]["required_fields"] == [
        "text",
        "voice",
        "reference_text",
    ]
    assert catalog["models"]["vibevoice"]["required_fields"] == [
        "text",
    ]
    assert catalog["models"]["vibevoice"]["required_rules"][-1] == {
        "exactly_one_of": ["voice", "reference_artifact_ids"],
        "reference_artifact_ids": {
            "min_items": 1,
            "max_items": 4,
            "ordered": True,
            "unique_items": False,
            "item_format": "product_artifact_id",
            "media_types": ["audio/flac", "audio/wav", "audio/x-wav"],
        },
    }
    assert catalog["models"]["vibevoice"]["reference_artifact_media_types"] == [
        "audio/flac",
        "audio/wav",
        "audio/x-wav",
    ]
    assert all(
        model in {"f5", "vibevoice"}
        or row["required_fields"] == TTS_ENGINES[model].get("catalog_required_fields", ["text"])
        for model, row in catalog["models"].items()
    )
    with pytest.raises(TtsStaticPlanningError, match="voice_description"):
        plan_tts_synthesis("qwen3tts_design", {"text": "hello"})

    with pytest.raises(TtsStaticPlanningError, match="requires a voice"):
        plan_tts_synthesis("f5", {"text": "hello", "reference_text": "hello"})
    with pytest.raises(TtsStaticPlanningError, match="reference_text"):
        plan_tts_synthesis("f5", {"text": "hello", "voice": "voice.wav"})
    with pytest.raises(TtsStaticPlanningError, match="voice or reference"):
        plan_tts_synthesis("vibevoice", {"text": "hello"})


def test_vibevoice_ordered_artifact_references_are_exact_and_speaker_bounded() -> None:
    first = f"sha256:{'1' * 64}"
    second = f"sha256:{'2' * 64}"
    plan = plan_tts_synthesis(
        "vibevoice",
        {
            "text": "Speaker 2: second. Speaker 1: first.",
            "reference_artifact_ids": [second, first, second],
        },
    )
    assert plan["reference_artifact_count"] == 3
    assert len(plan["reference_artifact_order_sha256"]) == 64

    with pytest.raises(TtsStaticPlanningError, match="mutually exclusive"):
        plan_tts_synthesis(
            "vibevoice",
            {
                "text": "hello",
                "voice": "voice.wav",
                "reference_artifact_ids": [first],
            },
        )
    with pytest.raises(TtsStaticPlanningError, match="Speaker N"):
        plan_tts_synthesis(
            "vibevoice",
            {
                "text": "Speaker 3: missing slot",
                "reference_artifact_ids": [first, second],
            },
        )
    for invalid in (
        [],
        [first] * 5,
        ["sha256:" + "A" * 64],
        ["not-an-artifact"],
    ):
        with pytest.raises(TtsStaticPlanningError):
            plan_tts_synthesis(
                "vibevoice",
                {"text": "Speaker 1: hello", "reference_artifact_ids": invalid},
            )
    with pytest.raises(TtsStaticPlanningError, match="only by vibevoice"):
        plan_tts_synthesis(
            "speecht5", {"text": "hello", "reference_artifact_ids": [first]}
        )


def test_specialized_speaker_and_voice_design_prefixes_survive_every_chunk() -> None:
    vibe = plan_tts_synthesis(
        "vibevoice",
        {
            "text": "Speaker 2: " + "voice turn " * 300,
            "voice": "sha256-voice.wav",
        },
    )
    dia = plan_tts_synthesis("dia", {"text": "[S2] " + "dialogue " * 300})
    vox = plan_tts_synthesis(
        "voxcpm2",
        {"text": "(warm calm voice) " + "narration " * 300},
    )

    assert vibe["chunk_count"] > 1
    assert dia["chunk_count"] > 1
    assert vox["chunk_count"] > 1
    assert all(item["text"].startswith("Speaker 2:") for item in vibe["chunks"])
    assert all(item["text"].startswith("[S2]") for item in dia["chunks"])
    assert all(item["text"].startswith("(warm calm voice)") for item in vox["chunks"])
    for plan in (vibe, dia, vox):
        assert all(
            item["chars"] <= plan["model_chunk_limit"] for item in plan["chunks"]
        )


def test_live_private_engine_exports_the_product_text_authority() -> None:
    gateway_module = "engines.tts_server.server.tts_api_server"
    imported_before = gateway_module in sys.modules
    from engines.tts_server.server import audio_profiles, config
    from engines.tts_server.server import text_utils as engine_text

    assert (gateway_module in sys.modules) is imported_before
    assert engine_text.chunk_text_for_model is chunk_text_for_model
    assert engine_text.validate_f5_reference_text is validate_f5_reference_text
    assert (
        engine_text.validate_tts_project_assignment
        is validate_tts_project_assignment
    )
    assert (
        engine_text.MAX_TTS_REFERENCE_TEXT_CHARS
        == MAX_TTS_REFERENCE_TEXT_CHARS
    )
    assert engine_text.MAX_TTS_STATIC_TEXT_CHARS == MAX_TTS_STATIC_TEXT_CHARS
    assert engine_text.MAX_TTS_STATIC_CHUNKS == MAX_TTS_STATIC_CHUNKS
    # Donor engines are all present; engines added later must ship adapters.
    assert set(TTS_STATIC_MODELS) >= DONOR_MODELS
    assert all(TTS_ENGINES[model].get("adapter") for model in set(TTS_STATIC_MODELS) - DONOR_MODELS)
    assert set(config.MODEL_SETUP) - {"whisper", *asr_backend_ids()} == set(TTS_STATIC_MODELS)
    assert dict(audio_profiles.TEXT_LIMITS) == dict(TTS_TEXT_LIMITS)
    assert audio_profiles.TEXT_LIMITS is TTS_TEXT_LIMITS
    assert audio_profiles.PROFILES is static_planning.TTS_AUDIO_PROFILES
    copied_profile = dict(audio_profiles.PROFILES["bark"])
    copied_profile["clipping"] = 0.5
    assert audio_profiles.PROFILES["bark"]["clipping"] == 0.95

    donor_profile_path = (
        Path(__file__).resolve().parents[2]
        / "config"
        / "product"
        / "donor-source"
        / "tts-backend"
        / "audio_profiles.py"
    )
    donor_profile_tree = ast.parse(donor_profile_path.read_text(encoding="utf-8"))
    donor_profiles = next(
        ast.literal_eval(node.value)
        for node in donor_profile_tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "PROFILES"
            for target in node.targets
        )
    )
    assert {model: {key: static_planning.TTS_AUDIO_PROFILES[model][key] for key in profile}
            for model, profile in donor_profiles.items()} == donor_profiles
    assert all(profile['crossfade_sec'] == 0 for profile in static_planning.TTS_AUDIO_PROFILES.values())
    assert dict(config.MODEL_INFER_TIMEOUT) == dict(
        static_planning._INFER_TIMEOUT_SECONDS
    )
    assert {
        model: dict(config.MODEL_DEFAULTS[model]) for model in TTS_STATIC_MODELS
    } == {
        model: dict(static_planning._MODEL_DEFAULTS[model])
        for model in TTS_STATIC_MODELS
    }
    assert TTS_TEXT_LIMITS["vibevoice"] == 800
    assert TTS_TEXT_LIMITS["edge"] == 3_000

    gateway_path = (
        Path(__file__).resolve().parents[2]
        / "engines"
        / "tts_server"
        / "server"
        / "tts_api_server.py"
    )
    gateway_tree = ast.parse(gateway_path.read_text(encoding="utf-8"))
    assignments = {
        target.id: ast.unparse(node.value)
        for node in gateway_tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    assert assignments["_MAX_PIPELINE_TEXT_CHARS"] == "MAX_TTS_STATIC_TEXT_CHARS"
    assert assignments["_MAX_PIPELINE_CHUNKS"] == "MAX_TTS_STATIC_CHUNKS"


def test_private_gateway_resolves_named_projects_only_under_its_project_root() -> None:
    gateway_path = (
        Path(__file__).resolve().parents[2]
        / "engines"
        / "tts_server"
        / "server"
        / "tts_api_server.py"
    )
    source = gateway_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
    }
    resolver = ast.get_source_segment(
        source, functions["_resolve_named_project_output_paths"]
    ) or ""
    handler = ast.get_source_segment(source, functions["_handle_pipeline_request"]) or ""
    # Generation and dry run share one side-effect-free preparation (donor F110).
    prepare = ast.get_source_segment(source, functions["_prepare_pipeline_request"]) or ""
    dry_run = ast.get_source_segment(source, functions["tts_dryrun"]) or ""

    assert "validate_tts_project_assignment" in resolver
    assert "root = PROJECTS_OUTPUT.resolve()" in resolver
    assert "project_dir.parent != root" in resolver
    assert "job_dir.parent != project_dir" in resolver
    assert resolver.count("_path_is_relative_to") == 2
    assert "validate_tts_project_assignment" in prepare
    assert "_resolve_named_project_output_paths" in prepare
    assert handler.index("_prepare_pipeline_request(") < handler.index(
        "_require_runtime_content_http(model)"
    )
    assert "_prepare_pipeline_request(" in dry_run
    assert "bool(save_path_input or project_name)" in handler
    assert "stage_ordered_reference_artifacts" in handler
    assert "project_name is not None" in handler
    assert "project_assignment" in dry_run
    assert "_resolve_named_project_output_paths" not in dry_run


def test_static_plan_preserves_safe_donor_voice_identifiers_and_descriptions() -> None:
    plan_tts_synthesis("bark", {"text": "hello", "voice": "v2/en_speaker_6"})
    plan_tts_synthesis(
        "parler",
        {"text": "hello", "voice": "A warm, calm adult voice: close recording"},
    )
    plan_tts_synthesis(
        "f5",
        {
            "text": "hello",
            "voice": "sha256-voice.wav",
            "reference_text": "Exact spoken transcript.",
        },
    )


def test_f5_reference_text_is_required_bounded_and_shared() -> None:
    assert validate_f5_reference_text("  Exact spoken transcript.  ") == (
        "Exact spoken transcript."
    )
    for value in (None, "", "   ", "null", "NONE"):
        with pytest.raises(TtsStaticPlanningError, match="non-empty reference_text"):
            validate_f5_reference_text(value)
    with pytest.raises(TtsStaticPlanningError, match="character limit"):
        validate_f5_reference_text("x" * (MAX_TTS_REFERENCE_TEXT_CHARS + 1))

    with pytest.raises(TtsStaticPlanningError, match="reference_text"):
        plan_tts_synthesis(
            "f5", {"text": "hello", "voice": "sha256-voice.wav"}
        )


@pytest.mark.parametrize(
    "voice",
    [
        ".",
        "..",
        "../voice.wav",
        "/private/voices/voice.wav",
        r"C:\private\voices\voice.wav",
        r"C:voice.wav",
        r"\\server\voices\voice.wav",
        "~/voices/voice.wav",
        "$VOICE_FILE",
        "${VOICE_DIR}",
        "%VOICE_FILE%",
        "file:voice.wav",
        "voice\x00.wav",
    ],
)
def test_static_plan_rejects_path_like_voice_values(voice: str) -> None:
    with pytest.raises(TtsStaticPlanningError, match="voice"):
        plan_tts_synthesis("speecht5", {"text": "hello", "voice": voice})


@pytest.mark.parametrize(
    ("model", "payload", "message"),
    [
        ("unknown", {"text": "hello"}, "registered"),
        ("speecht5", {"text": "hello", "save_path": "/tmp/a"}, "private"),
        ("speecht5", {"text": "hello", "mystery": 1}, "unsupported"),
        ("speecht5", {"text": "hello", "top_p": 2.0}, "range"),
        ("speecht5", {"text": "hello", "verify_whisper": 1}, "boolean"),
        ("f5", {"text": "hello"}, "requires a voice"),
        ("speecht5", {"text": "hello", "output_format": "raw"}, "format"),
        (
            "speecht5",
            {"text": "x" * (MAX_TTS_STATIC_TEXT_CHARS + 1)},
            "character limit",
        ),
    ],
)
def test_static_plan_fails_closed_on_invalid_requests(
    model: str, payload: dict[str, object], message: str
) -> None:
    with pytest.raises(TtsStaticPlanningError, match=message):
        plan_tts_synthesis(model, payload)
