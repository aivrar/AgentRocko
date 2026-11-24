"""Preserved nodes must reject unsupported modes before allocating or calling out."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_rocko.omni_generic_generation import generic_omni_public_schema


@pytest.fixture
def bridge():
    root = Path(__file__).resolve().parents[2] / "engines/comfy/preserved/omni_bridge"
    name = "_ar_comfy_bridge_capability_test"
    spec = importlib.util.spec_from_file_location(
        name, root / "__init__.py", submodule_search_locations=[str(root)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        for key in list(sys.modules):
            if key == name or key.startswith(name + "."):
                del sys.modules[key]


@pytest.mark.parametrize("node_id,mode,media_field", [
    ("OmniChat", "chat", None),
    ("OmniDescribe", "chat", "image_artifact_id"),
    ("OmniTranscribe", "chat", "audio_artifact_id"),
    ("OmniTTS", "speech", None),
])
def test_each_advertised_model_accepts_the_nodes_mode_and_media(
    bridge, node_id, mode, media_field,
):
    choices, options = bridge.NODE_CLASS_MAPPINGS[node_id].INPUT_TYPES()["required"]["model"]
    assert choices and options["default"] in choices
    for engine in choices:
        schema = generic_omni_public_schema(engine, mode)
        assert "text" in schema["properties"]
        if media_field:
            assert media_field in schema["properties"]


@pytest.mark.parametrize("node_id,arguments", [
    ("OmniDescribe", (object(), "anygpt", "Describe")),
    ("OmniTranscribe", (object(), "qwen_omni_3b")),
    ("OmniTranscribe", (object(), "qwen_omni_7b")),
    ("OmniTTS", ("qwen_omni_3b", "Hello")),
    ("OmniTTS", ("qwen_omni_7b", "Hello")),
])
def test_stale_workflow_modes_reject_before_media_conversion_or_http(
    bridge, monkeypatch, node_id, arguments,
):
    def unexpected(*args, **kwargs):
        pytest.fail("An unsupported mode converted media or invoked a worker")

    node_type = bridge.NODE_CLASS_MAPPINGS[node_id]
    module = sys.modules[node_type.__module__]
    for name in ("chat_text", "stt_audio", "tts_speak", "comfy_image_to_b64", "comfy_audio_to_b64_wav"):
        if hasattr(module, name):
            monkeypatch.setattr(module, name, unexpected)
    with pytest.raises(ValueError, match="not implemented.*Agent Rocko"):
        node_type().run(*arguments)


@pytest.mark.parametrize("node_id,method,arguments", [
    ("OmniH3StageConditioning", "condition", ("encoder", "prompt", 32, 32, 5)),
    ("OmniH3StageFL2VConditioning", "condition", ("encoder", "projection", "vae", "prompt", 32, 32, 5)),
    ("OmniH3StageSampler", "sample", (object(), object(), "model", "default", 1, "euler", "normal", 1, 1.0)),
    ("OmniH3StageDecode", "decode", (object(), "video_vae", "audio_vae")),
])
def test_missing_h3_core_is_actionable_during_validation_and_before_execution(
    bridge, monkeypatch, node_id, method, arguments,
):
    monkeypatch.setitem(sys.modules, "comfy_extras.nodes_minimax_h3", None)
    # Any attempted weight/latent path after a missed preflight fails this test.
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "folder_paths", None)
    node_type = bridge.NODE_CLASS_MAPPINGS[node_id]
    reason = node_type.VALIDATE_INPUTS()
    assert "AR-qualified Comfy runtime" in reason
    assert "model downloads alone" in reason
    assert "native MiniMax H3" in node_type.DESCRIPTION
    with pytest.raises(RuntimeError, match="MiniMax H3 is unavailable"):
        getattr(node_type(), method)(*arguments)


@pytest.mark.parametrize("projection_installed", [False, True])
def test_h3_catalog_survives_absent_optional_projection_loader(bridge, monkeypatch, projection_installed):
    folders = {"text_encoders": ["encoder.safetensors"], "vae": ["vae.safetensors"]}
    if projection_installed:
        folders["clip_projections"] = ["projection.safetensors"]
    monkeypatch.setitem(sys.modules, "folder_paths", SimpleNamespace(
        folder_names_and_paths=folders, get_filename_list=lambda key: folders[key],
    ))
    node = bridge.NODE_CLASS_MAPPINGS["OmniH3StageFL2VConditioning"]
    inputs = node.INPUT_TYPES()["required"]
    assert inputs["projection"][0] == folders.get("clip_projections", [])
    assert inputs["clip_name"][0] == folders["text_encoders"]
    monkeypatch.setitem(sys.modules, "comfy_extras.nodes_minimax_h3", None)
    assert "MiniMax H3 is unavailable" in node.VALIDATE_INPUTS()


def _h3_runtime(monkeypatch):
    def execute(*args, **kwargs):
        return args, kwargs
    helpers = SimpleNamespace(
        MiniMaxH3ImageToVideo=SimpleNamespace(execute=execute),
        MiniMaxH3SigmaShift=SimpleNamespace(execute=execute),
    )
    sd = ModuleType("comfy.sd")
    sd.CLIPType = SimpleNamespace(MINIMAX="minimax")
    sampling = SimpleNamespace(ModelSamplingAV=object)
    comfy = ModuleType("comfy")
    comfy.__path__ = []
    comfy.sd = sd
    for name, module in (("comfy", comfy), ("comfy.sd", sd),
                         ("comfy.model_sampling", sampling),
                         ("comfy_extras.nodes_minimax_h3", helpers)):
        monkeypatch.setitem(sys.modules, name, module)
    return helpers, sd, sampling


def test_h3_gate_requires_native_encoder_and_sampling_not_just_a_helper_shim(
    bridge, monkeypatch,
):
    _helpers, sd, sampling = _h3_runtime(monkeypatch)
    node = bridge.NODE_CLASS_MAPPINGS["OmniH3StageSampler"]
    assert node.VALIDATE_INPUTS() is True
    del sd.CLIPType.MINIMAX
    del sampling.ModelSamplingAV
    reason = node.VALIDATE_INPUTS()
    assert "CLIPType.MINIMAX" in reason
    assert "ModelSamplingAV" in reason


def test_loaded_h3_model_is_released_when_an_optional_patch_fails(
    bridge, monkeypatch,
):
    _helpers, sd, _sampling = _h3_runtime(monkeypatch)
    model = object()
    released = []
    monkeypatch.setattr(sd, "load_diffusion_model", lambda *a, **k: model, raising=False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "folder_paths", SimpleNamespace(
        get_full_path_or_raise=lambda *args: "model.safetensors",
    ))
    monkeypatch.setitem(sys.modules, "comfy_extras.nodes_custom_sampler", SimpleNamespace(
        **{name: object for name in (
            "BasicGuider", "BasicScheduler", "KSamplerSelect", "RandomNoise",
            "SamplerCustomAdvanced",
        )}
    ))
    node_type = bridge.NODE_CLASS_MAPPINGS["OmniH3StageSampler"]
    module = sys.modules[node_type.__module__]
    monkeypatch.setattr(module, "_model_options_for_device", lambda device: {})
    monkeypatch.setattr(module, "_unload_patcher", released.append)
    monkeypatch.setattr(module, "_release_memory", lambda paths: None)

    def failed_patch(*args, **kwargs):
        raise RuntimeError("optional patch failed")

    monkeypatch.setattr(module, "_apply_h3_lora", failed_patch)
    with pytest.raises(RuntimeError, match="optional patch failed"):
        node_type().sample({}, {}, "model", "default", 1, "euler", "normal", 1, 1.0)
    assert released == [model]
