"""Foundation tests for ACE-Step completeness, Stable Audio Control, and Chatterbox VC."""

from __future__ import annotations

import ast
import base64
import io
import json
import math
import struct
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_rocko.omni_generic_generation import (
    generic_omni_public_schema,
    prepare_generic_omni_invocation,
    validate_generic_omni_schema_coverage,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_static_planning import (
    TtsStaticPlanningError,
    plan_tts_synthesis,
    tts_synthesis_contract_catalog,
    validate_vibevoice_reference_artifact_ids,
)


def _wav_bytes(frames: int = 800, sample_rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(sample_rate)
        stream.writeframes(struct.pack("<" + "h" * frames, *([0] * frames)))
    return buf.getvalue()


def test_ace_step_duration_validation_matches_240s_transport_cap(tmp_path):
    validate_generic_omni_schema_coverage()
    store = ProductArtifactStore(tmp_path / "artifacts")
    gen_schema = generic_omni_public_schema("ace_step", "generate")
    assert gen_schema["properties"]["duration_s"]["maximum"] == 240.0

    # Audio-generating mode rejects > 240s immediately at validation time.
    with pytest.raises(ValueError):
        prepare_generic_omni_invocation(
            engine_id="ace_step",
            mode="generate",
            request={"prompt": "ambient synth", "duration_s": 241.0},
            artifact_store=store,
            materialize_artifacts=False,
        )

    # Metadata-only format_sample still accepts up to 600s.
    fmt_schema = generic_omni_public_schema("ace_step", "format_sample")
    assert fmt_schema["properties"]["duration_s"]["maximum"] == 600.0
    prepared = prepare_generic_omni_invocation(
        engine_id="ace_step",
        mode="format_sample",
        request={"prompt": "ambient synth", "duration_s": 420.0},
        artifact_store=store,
        materialize_artifacts=False,
    )
    assert prepared.worker_payload["duration_s"] == 420.0


def test_ace_step_train_lora_schema_and_artifact_materialization(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    clip = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")

    schema = generic_omni_public_schema("ace_step", "train_lora")
    assert schema["private_base64_accepted"] is False
    assert schema["private_paths_accepted"] is False
    assert set(schema["required"]) == {"adapter_name", "audio_artifact_id", "prompt"}

    prepared = prepare_generic_omni_invocation(
        engine_id="ace_step",
        mode="train_lora",
        request={
            "adapter_name": "my-style-v1",
            "audio_artifact_id": clip.artifact_id,
            "prompt": "warm analog synth pop",
            "rank": 8,
            "alpha": 16,
            "steps": 25,
            "learning_rate": 1e-4,
        },
        artifact_store=store,
        materialize_artifacts=True,
    )
    assert prepared.input_artifact_ids == (clip.artifact_id,)
    assert "audio_artifact_id" not in prepared.worker_payload
    assert base64.b64decode(prepared.worker_payload["audio_base64"]) == _wav_bytes()
    assert prepared.worker_payload["adapter_name"] == "my-style-v1"

    # Reject traversal / invalid adapter names before hitting worker.
    for bad_name in ("../escape", "bad/name", "a"):
        with pytest.raises(ValueError):
            prepare_generic_omni_invocation(
                engine_id="ace_step",
                mode="train_lora",
                request={
                    "adapter_name": bad_name,
                    "audio_artifact_id": clip.artifact_id,
                    "prompt": "test",
                },
                artifact_store=store,
                materialize_artifacts=False,
            )


def test_ace_step_custom_base_config_resolution():
    path = Path("engines/omni/server/ace_step_loaders.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wanted = {"_ace_v15_config_name"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ns: dict[str, Any] = {
        "Path": Path,
        "_ACE_V15_CONFIG_NAMES": {
            "ace-xl-turbo": "acestep-v15-xl-turbo",
            "ace-xl-sft": "acestep-v15-xl-sft",
            "ace-xl-base": "acestep-v15-xl-base",
            "ace-1.5": "acestep-v15-turbo",
            "ace-base": "acestep-v15-base",
            "ace-sft": "acestep-v15-sft",
            "ace-turbo-cont": "acestep-v15-turbo-continuous",
        },
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)
    resolve = ns["_ace_v15_config_name"]
    assert resolve("custom:ace-base", {}, Path("/tmp/custom")) == "acestep-v15-base"
    assert resolve("custom:my-xl-base-v1", {}, Path("/tmp/custom")) == "acestep-v15-xl-base"
    assert resolve("custom:acestep-v15-base", {}, Path("/tmp/custom")) == "acestep-v15-base"


def test_stable_audio_control_input_schema_validation_and_native_conditioning(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    ctrl = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")

    schema = generic_omni_public_schema("audio_lab", "generate")
    for field in ("control_audio_artifact_id", "control_sample_rate", "control_type", "control_strength"):
        assert field in schema["properties"]

    prepared = prepare_generic_omni_invocation(
        engine_id="audio_lab",
        mode="generate",
        request={
            "prompt": "orchestral strings",
            "control_audio_artifact_id": ctrl.artifact_id,
            "control_sample_rate": 16_000,
            "control_type": "melody",
            "control_strength": 1.25,
        },
        artifact_store=store,
        materialize_artifacts=True,
    )
    assert prepared.input_artifact_ids == (ctrl.artifact_id,)
    assert base64.b64decode(prepared.worker_payload["control_audio_base64"]) == _wav_bytes()
    assert prepared.worker_payload["control_type"] == "melody"
    assert prepared.worker_payload["control_strength"] == 1.25

    # Control parameters without control_audio_artifact_id must fail cleanly.
    with pytest.raises(ValueError, match="control_audio_artifact_id"):
        prepare_generic_omni_invocation(
            engine_id="audio_lab",
            mode="generate",
            request={"prompt": "orchestral strings", "control_type": "melody"},
            artifact_store=store,
            materialize_artifacts=False,
        )

    # Verify native control key resolution + diffusers rejection in audio_lab_loaders.py
    path = Path("engines/omni/server/audio_lab_loaders.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wanted = {"_native_conditioning", "_resolve_native_control_key", "_validate_diffusers_controls"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ns: dict[str, Any] = {"Any": Any}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)

    cfg = {
        "model": {
            "conditioning": {
                "configs": [
                    {"id": "prompt"},
                    {"id": "seconds_start"},
                    {"id": "seconds_total"},
                    {"id": "melody_cond"},
                ]
            }
        }
    }
    assert ns["_resolve_native_control_key"](cfg, "melody") == "melody_cond"
    assert ns["_resolve_native_control_key"](cfg, None) == "melody_cond"
    with pytest.raises(ValueError, match="control_type"):
        ns["_resolve_native_control_key"](cfg, "rhythm")

    pos, neg = ns["_native_conditioning"](
        "strings", "noise", 10.0, 1, control_conditioning=("melody_cond", (44100, "TENSOR"), 1.0)
    )
    assert pos[0]["melody_cond"] == (44100, "TENSOR")
    assert "melody_cond" not in neg[0]

    with pytest.raises(ValueError, match="native Stable Audio"):
        ns["_validate_diffusers_controls"](
            SimpleNamespace(sa_format="diffusers"), {"control_audio_base64": "AAAA"}
        )


def test_chatterbox_voice_conversion_planning_and_validation(tmp_path):
    catalog = tts_synthesis_contract_catalog()
    cb = catalog["models"]["chatterbox"]
    assert "mode" in cb["accepted_fields"]
    assert cb["field_overrides"]["mode"]["values"] == ["tts", "voice_conversion"]

    src_id = "sha256:" + ("a" * 64)
    tgt_id = "sha256:" + ("b" * 64)

    # 1 artifact ([source]) + saved voice works without text
    plan1 = plan_tts_synthesis(
        "chatterbox",
        {"mode": "voice_conversion", "reference_artifact_ids": [src_id], "voice": "target_speaker"},
    )
    assert plan1["model"] == "chatterbox"
    assert plan1["reference_artifact_count"] == 1
    assert plan1["chunk_count"] == 1

    # 2 artifacts ([source, target]) works without voice or text
    plan2 = plan_tts_synthesis(
        "chatterbox",
        {"mode": "voice_conversion", "reference_artifact_ids": [src_id, tgt_id]},
    )
    assert plan2["reference_artifact_count"] == 2

    # voice_conversion without reference_artifact_ids fails cleanly
    with pytest.raises(TtsStaticPlanningError, match="voice_conversion requires"):
        plan_tts_synthesis("chatterbox", {"mode": "voice_conversion", "voice": "target_speaker"})

    # 2 artifacts + voice conflicts cleanly
    with pytest.raises(TtsStaticPlanningError, match="cannot combine voice"):
        validate_vibevoice_reference_artifact_ids(
            "chatterbox", [src_id, tgt_id], voice="target_speaker", mode="voice_conversion"
        )

    # 3 artifacts rejected for chatterbox VC
    with pytest.raises(TtsStaticPlanningError, match="accepts 1 artifact"):
        validate_vibevoice_reference_artifact_ids(
            "chatterbox", [src_id, tgt_id, "sha256:" + ("c" * 64)], voice=None, mode="voice_conversion"
        )

    # Regular TTS mode on chatterbox still rejects reference_artifact_ids
    with pytest.raises(TtsStaticPlanningError, match="supported only"):
        validate_vibevoice_reference_artifact_ids(
            "chatterbox", [src_id], voice=None, mode="tts"
        )
