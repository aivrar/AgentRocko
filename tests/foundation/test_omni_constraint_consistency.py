"""Public requests reject known worker failures and describe loaded capabilities."""
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from agent_rocko.omni_generic_generation import generic_omni_public_schema, prepare_generic_omni_invocation
from agent_rocko.product_artifacts import ProductArtifactStore


def prepare(store, engine, mode, request):
    return prepare_generic_omni_invocation(engine_id=engine, mode=mode, request=request,
                                         artifact_store=store, materialize_artifacts=False)


def test_vae_shape_rejects_wrong_rank_batch_and_unbounded_tensor(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(b"tensor-fixture", media_type="application/x-pytorch-tensor", producer="test")
    schema = generic_omni_public_schema("audio_lab", "vae_decode")
    for shape in ([1], [1, 2, 3, 4], [2, 16, 100], [1, 0, 10], [1, 8001, 1000], [1, True, 10]):
        with pytest.raises((ValueError, TypeError)):
            prepare(store, "audio_lab", "vae_decode", {"latent_artifact_id": artifact.artifact_id, "shape": shape})
    for shape in (None, [1, 16, 100]):
        request = {"latent_artifact_id": artifact.artifact_id, **({"shape": shape} if shape else {})}
        Draft202012Validator(schema).validate(request)
        prepare(store, "audio_lab", "vae_decode", request)


def test_ace_text_and_track_bounds_match_worker_requests(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(b"audio-fixture", media_type="audio/wav", producer="test")
    for mode, request in (
        ("create_sample", {"query": "song", "vocal_language": "x" * 17}),
        ("format_sample", {"prompt": "song", "vocal_language": "x" * 17}),
        ("understand", {"audio_codes": "x" * 262145}),
        ("complete", {"init_audio_artifact_id": artifact.artifact_id, "track_names": ["drums"] * 13}),
        ("extract", {"init_audio_artifact_id": artifact.artifact_id, "track_name": "x"}),
        ("lego", {"init_audio_artifact_id": artifact.artifact_id, "track_name": "x" * 33}),
    ):
        with pytest.raises((ValueError, TypeError)):
            prepare(store, "ace_step", mode, request)
    for mode in ("extract", "lego"):
        request = {"init_audio_artifact_id": artifact.artifact_id, "track_name": "drums"}
        Draft202012Validator(generic_omni_public_schema("ace_step", mode)).validate(request)
        assert prepare(store, "ace_step", mode, request).worker_payload["track_name"] == "drums"


def test_worker_specific_schema_is_read_only_and_respects_backend_and_identity():
    calls = []
    state = {"worker_id": "omni.audio_lab.test", "engine_id": "audio_lab",
             "sa": {"format": "native", "valid_samplers": ["euler", "rk4"], "max_duration_s": 47}}
    def read(worker_id, *, timeout_seconds):
        calls.append((worker_id, timeout_seconds))
        return state
    def unexpected(*args, **kwargs):
        raise AssertionError("schema reads must not invoke a lifecycle effect")
    manager = SimpleNamespace(audio_lab_state=read, **dict.fromkeys(
        ("start", "list", "status", "load", "unload", "ace_step_loras", "ace_step_lora_attach",
         "ace_step_lora_detach", "abort", "stop"), unexpected))
    binding = build_omni_management_application_service_binding(generic_manager=manager)
    payload = {"action": "schema", "engine_id": "audio_lab", "mode": "audio_to_audio"}
    assert "k-heun" in binding.handler(None, payload)["properties"]["sampler"]["enum"]
    assert not calls
    payload["worker_id"] = state["worker_id"]
    schema = binding.handler(None, payload)
    assert schema["properties"]["sampler"]["enum"] == ["euler", "rk4"]
    assert schema["properties"]["duration_s"]["maximum"] == 47
    assert calls == [(state["worker_id"], 5.0)]
    state["sa"]["format"] = "diffusers"
    schema = binding.handler(None, payload)
    assert not {"sampler", "sigma_min", "sigma_max", "init_noise_level"} & schema["properties"].keys()
    state["worker_id"] = "omni.audio_lab.other"
    with pytest.raises(ApplicationServiceError, match="identity"):
        binding.handler(None, payload)


def test_management_schema_exposes_composed_ranked_without_loading_workers():
    binding = build_omni_management_application_service_binding()
    for engine in ("audio_lab", "ace_step"):
        schema = binding.handler(None, {"action": "schema", "engine_id": engine, "mode": "generate_ranked"})
        assert schema["application_composed"] is True
        assert schema["properties"]["n"]["maximum"] == 16
