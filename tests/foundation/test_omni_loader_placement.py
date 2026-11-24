"""Actual loader calls must retain the analyzed physical/logical device plan."""
import ast
from contextlib import nullcontext
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_placement import analyze_omni_placement

WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


def _loader(monkeypatch, tmp_path, plan):
    # Execute the real pure helpers/loaders without importing the server bootstrap,
    # which changes process limits and initializes service state.
    tree = ast.parse(WORKER.read_text(encoding="utf-8-sig"))
    names = {"_hf_load_kwargs", "_load_minicpm", "_load_qwen_omni", "_load_qwen3_omni"}
    module = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                             and n.name in names], type_ignores=[])
    calls = []
    model = SimpleNamespace(eval=lambda: None)
    def load(path, **kwargs):
        calls.append((path, kwargs))
        return model
    transformer = SimpleNamespace(
        __version__="4.57.0",
        AutoModel=SimpleNamespace(from_pretrained=load),
        AutoModelForCausalLM=SimpleNamespace(from_pretrained=load),
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *a, **k: object()),
        AutoProcessor=SimpleNamespace(from_pretrained=lambda *a, **k: object()),
        AutoConfig=SimpleNamespace(from_pretrained=lambda *a, **k: SimpleNamespace(enable_audio_output=True)),
        Qwen3OmniMoeForConditionalGeneration=SimpleNamespace(from_pretrained=load),
        Qwen3OmniMoeProcessor=SimpleNamespace(from_pretrained=lambda *a, **k: object()),
        Qwen2_5OmniForConditionalGeneration=SimpleNamespace(from_pretrained=load),
        Qwen2_5OmniProcessor=SimpleNamespace(from_pretrained=lambda *a, **k: object()),
        BitsAndBytesConfig=lambda **kwargs: kwargs,
    )
    monkeypatch.setitem(sys.modules, "transformers", transformer)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(__version__="2.6.0"))
    (tmp_path / "model.safetensors").write_bytes(b"isolated loader fixture")
    namespace = dict(
        _placement_config=plan, _variant_weights_dir=None, _precision="bf16",
        _lora_path=None, _TRUST_REMOTE_CODE=False, logger=logging.getLogger(__name__),
        omni_weights_path=lambda *args: tmp_path,
        _resolve_precision=lambda *args: "bf16",
        _require_min_version=lambda *args: None,
        _require_model_vram=lambda *args: 70000,
        _get_vram_free_mb=lambda *args: 24000,
        _qwen_gptq_options=lambda *args: {},
        _ensure_minicpm_whisper_attention_registry=lambda: None,
        _ensure_minicpm_dynamic_cache_compat=lambda: None,
        _minicpm_quantizer_cpu_init=nullcontext,
        _minicpm_post_init_compat=lambda *args: nullcontext(),
        _ensure_minicpm_generation_inputs_compat=lambda *args: False,
        _stage_local_transformers_code=lambda *args: None,
        _worker_offload_dir=lambda: tmp_path / "offload",
    )
    exec(compile(module, str(WORKER), "exec"), namespace)
    return namespace, calls


def _plan(mode, *, cpu=False):
    return analyze_omni_placement(
        model="fixture", variant=None, placement_family="standalone_sharding",
        estimated_vram_mb=18000, legacy_device="cuda:1",
        placement={"mode": mode, "primary_device": "GPU-fast",
                   "eligible_devices": ["GPU-fast", "GPU-small"],
                   "reserve_mb": 1000, "require_all": mode != "single",
                   "allow_cpu": cpu, "cpu_memory_mb": 4000 if cpu else 0,
                   "device_map": {"language_model": "GPU-fast", "vision": "GPU-small"}},
        devices=[{"id": "cuda:0", "uuid": "GPU-small", "vram_free_mb": 9000},
                 {"id": "cuda:1", "uuid": "GPU-fast", "vram_free_mb": 20000}],
        available_worker_memory_mb=8000,
    )


@pytest.mark.parametrize("mode,cpu", [("single", False), ("auto", True), ("manual", False)])
def test_minicpm_loader_obeys_remapped_devices_and_memory(monkeypatch, tmp_path, mode, cpu):
    plan = _plan(mode, cpu=cpu)
    assert plan["valid"]
    worker, calls = _loader(monkeypatch, tmp_path, plan)
    worker["_load_minicpm"]("cuda:0")
    kwargs = calls[0][1]
    assert kwargs["device_map"] == plan["hf_device_map"]
    assert kwargs["max_memory"][0] == "19000MiB"
    if mode != "single":
        assert kwargs["max_memory"][1] == "8000MiB"
    if cpu:
        assert kwargs["max_memory"]["cpu"] == "4000MiB"
        assert kwargs["offload_state_dict"] is True
    else:
        assert "offload_folder" not in kwargs
    assert kwargs["trust_remote_code"] is False


@pytest.mark.parametrize("mode", ["single", "manual"])
def test_qwen_quantization_preserves_explicit_placement(monkeypatch, tmp_path, mode):
    plan = _plan(mode)
    assert plan["valid"]
    worker, calls = _loader(monkeypatch, tmp_path, plan)
    worker["_load_qwen_omni"]("cuda:0", "7b")
    kwargs = calls[0][1]
    assert kwargs["quantization_config"]["load_in_4bit"] is True
    assert kwargs["device_map"] == plan["hf_device_map"]


@pytest.mark.parametrize("device_map", [{"model": "cuda:0", "head": "cpu"}, {"model": "cuda:0", "head": "disk"}, "auto"])
def test_qwen_nf4_rejects_unqualified_cpu_offload_before_model_constructor(monkeypatch, tmp_path, device_map):
    plan = _plan("auto", cpu=True)
    plan["logical_max_memory_mb"] = {"cuda:0": 19000, "cpu": 4000}
    plan["hf_device_map"] = device_map
    worker, calls = _loader(monkeypatch, tmp_path, plan)
    with pytest.raises(RuntimeError, match="NF4 cannot use CPU/disk offload"):
        worker["_load_qwen_omni"]("cuda:0", "7b")
    assert calls == []


def test_qwen_legacy_quantization_keeps_legacy_auto(monkeypatch, tmp_path):
    worker, calls = _loader(monkeypatch, tmp_path, {})
    worker["_load_qwen_omni"]("cuda:0", "7b")
    assert calls[0][1]["device_map"] == "auto"


@pytest.mark.parametrize("size", ["3b", "7b", "qwen3"])
def test_text_adapter_excludes_speech_components_before_construction(monkeypatch, tmp_path, size):
    worker, calls = _loader(monkeypatch, tmp_path, _plan("single"))
    if size == "qwen3":
        worker["_load_qwen3_omni"]("cuda:0")
    else:
        worker["_load_qwen_omni"]("cuda:0", size)
    assert calls[0][1]["config"].enable_audio_output is False
    assert calls[0][1]["device_map"] == "cuda:0"


def test_audio_component_selection_preserves_explicit_gptq_config(monkeypatch, tmp_path):
    worker, calls = _loader(monkeypatch, tmp_path, _plan("single"))
    worker["_variant_weights_dir"] = "qwen-omni-7b-gptq"
    worker["_qwen_gptq_options"] = lambda *args: {"quant_method": "gptq", "bits": 4}
    worker["_load_qwen_omni"]("cuda:0", "7b")
    config = calls[0][1]["config"]
    assert config.enable_audio_output is False
    assert config.quantization_config == {"quant_method": "gptq", "bits": 4}


@pytest.mark.parametrize("family", ["qwen2", "qwen3"])
def test_fallback_constructor_keeps_text_only_config(monkeypatch, tmp_path, family):
    worker, calls = _loader(monkeypatch, tmp_path, _plan("single"))
    transformers = sys.modules["transformers"]
    if family == "qwen3":
        del transformers.Qwen3OmniMoeForConditionalGeneration
        worker["_load_qwen3_omni"]("cuda:0")
    else:
        def unavailable(*args, **kwargs):
            raise ValueError("Generic causal-LM factory does not know the Omni architecture")
        transformers.AutoModelForCausalLM.from_pretrained = unavailable
        worker["_load_qwen_omni"]("cuda:0", "3b")
    assert len(calls) == 1
    assert calls[0][1]["config"].enable_audio_output is False
