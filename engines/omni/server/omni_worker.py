"""
Agent Rocko Omni Worker - a single-model private inference subprocess.

Usage: python omni_worker.py --model qwen_omni_3b --port 8202 --device cuda:0

Each worker loads ONE omni model and exposes:
  GET  /health  - Status, device, VRAM info
  POST /infer   - Multi-modal inference
  POST /load    - (Re)load the model
  POST /unload  - Unload model from GPU
"""

import argparse
import asyncio
import base64
import collections
import gc
import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from collections.abc import Mapping
from contextlib import contextmanager

BASE_DIR = Path(__file__).parent.resolve()
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import (  # noqa: E402 - reviewed bootstrap precedes sibling import
    OVERRIDES_DIR, CACHE_DIR, omni_weights_path,
    MODEL_OVERRIDE_MAP, setup_environment,
    INFER_MAX_TEXT_CHARS, INFER_MAX_IMAGE_BASE64_CHARS,
    INFER_MAX_IMAGE_BYTES, INFER_MAX_IMAGE_PIXELS,
    INFER_MAX_NEW_TOKENS, INFER_MAX_TEMPERATURE, INFER_MAX_TOP_P,
    AUDIO_LAB_MAX_BASE64_CHARS,
    ACE_STEP_MAX_BASE64_CHARS,
    MINIMAX_MUSIC3_MAX_DURATION_S,
    MINIMAX_MUSIC3_MAX_TEXT_CHARS,
)

setup_environment()

try:
    from resource_limits import raise_nofile_limit
    _nofile = raise_nofile_limit()
except Exception as _nofile_exc:  # pragma: no cover - worker still starts
    _nofile = {"applied": False, "reason": str(_nofile_exc)}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [worker] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)
if _nofile.get("applied"):
    logger.info("Raised RLIMIT_NOFILE to soft=%s hard=%s", _nofile.get("soft"), _nofile.get("hard"))
elif _nofile.get("reason") not in {None, "already-at-or-above-target"}:
    logger.warning("Could not raise RLIMIT_NOFILE: %s", _nofile.get("reason"))


def _parse_major_minor(version: str) -> tuple[int, int]:
    match = re.match(r"(\d+)\.(\d+)", version)
    if not match:
        return (0, 0)
    return int(match.group(1)), int(match.group(2))


def _require_min_version(package: str, version: str, minimum: tuple[int, int]) -> None:
    current = _parse_major_minor(version)
    if current < minimum:
        min_text = ".".join(map(str, minimum))
        raise RuntimeError(
            f"{package}>={min_text} is required (found {version}). "
            "Install the qualified shared Agent Rocko dependency group."
        )


def _inject_venv(model: str) -> None:
    """Enforce the one direct AR Python and reject donor override trees."""
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("Agent Rocko Omni workers refuse venv execution")
    override_name = MODEL_OVERRIDE_MAP.get(model)
    if override_name:
        override_dir = OVERRIDES_DIR / override_name
        if override_dir.exists():
            raise RuntimeError(
                "Donor package overrides are not supported; install the qualified "
                "shared AR dependency group"
            )
    logger.info("Using direct Agent Rocko Python: %s", sys.executable)


# ---------------------------------------------------------------------------
# Worker state
# ---------------------------------------------------------------------------
_model_name: str = ""
_device: str = "cuda:0"
_precision: str | None = None
_variant_id: str | None = None          # variant selected from OMNI_MODEL_VARIANTS
_variant_weights_dir: str | None = None  # resolved weights_dir from variant registry
_lora_path: str | None = None            # absolute path to LoRA adapter dir
_placement_config: dict = {}
_model_obj = None
_loaded: bool = False
_loaded_placement: dict | None = None
_load_lock = threading.Lock()

# Some Omni architectures ship custom model code and require
# trust_remote_code=_TRUST_REMOTE_CODE. Agent Rocko keeps that execution OFF by
# default. An operator must explicitly set OMNI_TRUST_REMOTE_CODE=1 for a
# reviewed model pack whose qualification proves that the custom code is
# required. Models that need it fail closed while the setting remains off.
_TRUST_REMOTE_CODE = os.environ.get("OMNI_TRUST_REMOTE_CODE", "0").strip().lower() in (
    "1", "true", "yes", "on")


def _apply_lora(model, lora_path: str):
    """Load a PEFT LoRA adapter on top of the base model and merge it in.

    merge_and_unload() fuses the LoRA weights into the base model so there
    is zero inference overhead. The tradeoff is that the worker cannot
    switch LoRAs without reloading the base model -- which matches our
    single-purpose worker lifecycle.
    """
    from peft import PeftModel
    logger.info("Loading LoRA adapter from %s", lora_path)
    model = PeftModel.from_pretrained(model, lora_path)
    model = model.merge_and_unload()
    logger.info("LoRA adapter merged into base model")
    return model


def _resolve_precision(precision: str | None, device: str):
    import torch
    if precision == "fp32":
        return torch.float32
    elif precision == "fp16":
        return torch.float16
    elif precision == "bf16":
        return torch.bfloat16
    return torch.bfloat16 if device.startswith("cuda") else torch.float32


def _get_vram_free_mb(device: str) -> int:
    try:
        import torch
        if device.startswith("cuda") and torch.cuda.is_available():
            idx = int(device.split(":")[1]) if ":" in device else 0
            free, _ = torch.cuda.mem_get_info(idx)
            return int(free / 1024 / 1024)
    except Exception:
        pass
    return 0


def _worker_placement_from_env() -> dict:
    raw = os.environ.get("OMNI_WORKER_PLACEMENT", "").strip()
    if not raw:
        return {}
    if len(raw) > 131072:
        raise RuntimeError("OMNI_WORKER_PLACEMENT is unexpectedly large")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or not parsed.get("valid"):
        raise RuntimeError("Worker received an invalid placement plan")
    return parsed


def _worker_offload_dir() -> Path:
    owned = os.environ.get("AR_OMNI_OFFLOAD_DIR")
    if owned:
        return Path(owned)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]+", "_", _model_name or "model")
    return CACHE_DIR / "offload" / f"{safe_model}-{os.getpid()}"


def _hf_load_kwargs(dtype, device: str) -> dict:
    """Build bounded Hugging Face load arguments from the analyzed plan."""
    kwargs = {"torch_dtype": dtype}
    if not _placement_config:
        kwargs["device_map"] = device
        return kwargs

    mode = str(_placement_config.get("mode") or "single")
    hf_device_map = _placement_config.get("hf_device_map")
    kwargs["device_map"] = hf_device_map or (device if mode == "single" else "auto")
    logical_limits = dict(_placement_config.get("logical_max_memory_mb") or {})
    if logical_limits:
        max_memory = {}
        for logical, value in logical_limits.items():
            key = logical
            if str(logical).startswith("cuda:"):
                key = int(str(logical).split(":", 1)[1])
            max_memory[key] = f"{max(0, int(value))}MiB"
        kwargs["max_memory"] = max_memory
    if mode in ("auto", "manual"):
        kwargs["low_cpu_mem_usage"] = True
    if _placement_config.get("allow_cpu"):
        offload_dir = _worker_offload_dir()
        offload_dir.mkdir(parents=True, exist_ok=True)
        kwargs["offload_folder"] = str(offload_dir)
        kwargs["offload_state_dict"] = True
    return kwargs


def _require_model_vram(required_mb: int, label: str, device: str) -> int:
    if _placement_config:
        limits = dict(_placement_config.get("logical_max_memory_mb") or {})
        total_mb = sum(max(0, int(value)) for value in limits.values())
        if total_mb < required_mb:
            raise RuntimeError(
                f"{label} requires about {required_mb} MB memory, but the analyzed "
                f"placement budget is {total_mb} MB"
            )
        return total_mb
    return _require_cuda_vram(device, required_mb, label)


def _model_input_device(model, fallback: str):
    device_map = getattr(model, "hf_device_map", None)
    if isinstance(device_map, dict):
        preferred = sorted(
            device_map.items(),
            key=lambda item: (
                0 if any(token in str(item[0]).lower() for token in (
                    "embed_tokens", "word_embeddings", "wte", "embedding"
                )) else 1,
                str(item[0]),
            ),
        )
        for _, target in preferred:
            if target in ("cpu", "disk", None):
                continue
            if isinstance(target, int):
                return f"cuda:{target}"
            return str(target)
    return getattr(model, "device", fallback)


def _require_cuda_vram(device: str, required_mb: int, label: str) -> int:
    """Fail before checkpoint deserialization when a CUDA variant cannot fit."""
    if not device.startswith("cuda"):
        return 0
    free_mb = _get_vram_free_mb(device)
    if free_mb < required_mb:
        raise RuntimeError(
            f"{label} requires about {required_mb} MB VRAM, but {device} has "
            f"only {free_mb} MB free; select a fitting quantized variant or CPU"
        )
    return free_mb


def _get_vram_info(device: str) -> tuple[int, int]:
    try:
        import torch
        if device.startswith("cuda") and torch.cuda.is_available():
            idx = int(device.split(":")[1]) if ":" in device else 0
            free, total = torch.cuda.mem_get_info(idx)
            used = total - free
            return int(used / 1024 / 1024), int(total / 1024 / 1024)
    except Exception:
        pass
    return 0, 0


def _gpu_memory_snapshot() -> list[dict]:
    physical_to_logical = dict(_placement_config.get("gpu_device_map") or {})
    if not physical_to_logical and _device.startswith("cuda:"):
        physical_to_logical = {_device: _device}
    uuids = list(_placement_config.get("gpu_uuids") or [])
    snapshot = []
    uuid_by_logical = {f"cuda:{index}": uuid for index, uuid in enumerate(uuids)}
    for physical, logical in physical_to_logical.items():
        used_mb, total_mb = _get_vram_info(str(logical))
        snapshot.append({
            "physical_device": physical,
            "uuid": uuid_by_logical.get(str(logical)),
            "logical_device": logical,
            "vram_used_mb": used_mb,
            "vram_total_mb": total_mb,
        })
    return snapshot


# ============================================================
# Model loaders
# ============================================================
def _qwen_gptq_options(model_dir: Path, weights_dirname: str) -> dict | None:
    """Return the model-specific GPTQ load config for Qwen2.5-Omni.

    Optimum's generic block-pattern detector does not recognize the nested
    Qwen2.5-Omni Thinker path. GPTQModel's upstream definition identifies the
    quantized decoder stack as ``thinker.model.layers``.
    """
    if "gptq" not in weights_dirname.lower():
        return None
    config_path = model_dir / "config.json"
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read GPTQ model config: {config_path}") from exc
    options = raw.get("quantization_config")
    if not isinstance(options, dict) or options.get("quant_method") != "gptq":
        raise RuntimeError(f"Invalid GPTQ quantization config: {config_path}")
    options = dict(options)
    options.setdefault("block_name_to_quantize", "thinker.model.layers")
    # C886 qualified the eager Torch path; AUTO may select absent native kernels.
    options["backend"] = "torch"
    return options


def _stage_local_transformers_code(
    model_dir: Path,
    module_name: str,
    *,
    modules_cache: Path | None = None,
) -> Path:
    """Stage all trusted local Python files for a dynamic Transformers model.

    Transformers' relative-import scanner misses some MiniCPM-o modules. The
    checkpoint is already loaded with ``trust_remote_code``; copying its local
    Python files into the normal dynamic-module cache makes that trust path
    complete without fetching or modifying model files.
    """
    if modules_cache is None:
        from transformers.dynamic_module_utils import HF_MODULES_CACHE
        modules_cache = Path(HF_MODULES_CACHE)
    package_dir = Path(modules_cache) / "transformers_modules"
    target = package_dir / module_name
    target.mkdir(parents=True, exist_ok=True)
    for init_dir in (package_dir, target):
        (init_dir / "__init__.py").touch(exist_ok=True)
    sources = list(model_dir.glob("*.py"))
    if not sources:
        raise RuntimeError(f"No local model code found in {model_dir}")
    for source in sources:
        shutil.copy2(source, target / source.name)
    return target


def _ensure_minicpm_whisper_attention_registry(module=None) -> bool:
    """Restore the Whisper attention registry removed in Transformers 4.57."""
    if module is None:
        from transformers.models.whisper import modeling_whisper as module
    if hasattr(module, "WHISPER_ATTENTION_CLASSES"):
        return False
    attention = module.WhisperAttention

    class MiniCPMWhisperAttentionCompat(attention):
        """Adapt MiniCPM-o's 4.44-era call contract to the unified attention.

        The repository passes ``past_key_value`` (singular), which current
        Transformers would silently drop into ``**kwargs``; streaming audio
        would then never append encoder keys/values.  Head masking no longer
        exists upstream, so a real mask fails closed instead of being ignored.
        """

        def forward(self, *args, **kwargs):
            if "past_key_value" in kwargs:
                if kwargs.get("past_key_values") is not None:
                    raise TypeError("pass past_key_value or past_key_values, not both")
                kwargs["past_key_values"] = kwargs.pop("past_key_value")
            if kwargs.pop("layer_head_mask", None) is not None:
                raise NotImplementedError("attention head masking is not supported by this Transformers")
            cache = kwargs.get("past_key_values")
            result = super().forward(*args, **kwargs)
            if isinstance(result, tuple) and len(result) == 2:
                return result[0], result[1], cache
            return result

    module.WHISPER_ATTENTION_CLASSES = {
        name: MiniCPMWhisperAttentionCompat
        for name in (
            "eager",
            "sdpa",
            "flash_attention_2",
            "flash_attention_3",
            "flex_attention",
        )
    }
    return True


def _ensure_minicpm_dynamic_cache_compat(module=None) -> bool:
    """Restore DynamicCache.seen_tokens removed in Transformers 4.57."""
    if module is None:
        from transformers import cache_utils as module
    cache_class = module.DynamicCache
    if hasattr(cache_class, "seen_tokens"):
        return False
    cache_class.seen_tokens = property(lambda self: self.get_seq_length())
    return True


def _load_qwen_omni(device: str, size: str = "3b"):
    import torch
    import transformers
    from transformers import AutoConfig, AutoModelForCausalLM, AutoProcessor

    _require_min_version("torch", torch.__version__, (2, 6))
    _require_min_version("transformers", transformers.__version__, (4, 45))

    # Variant resolution: if a variant weights_dir was set at startup, use it;
    # otherwise fall back to the default qwen-omni-{size} path.
    weights_dirname = _variant_weights_dir or f"qwen-omni-{size}"
    model_dir = omni_weights_path(f"qwen_omni_{size}", weights_dirname)
    if not model_dir.exists() or not any(
        f.suffix in (".safetensors", ".bin", ".pt", ".pth")
        for f in model_dir.rglob("*") if f.is_file()
    ):
        raise FileNotFoundError(f"Qwen weights not found or incomplete: {model_dir}")

    dtype = _resolve_precision(_precision, device)
    free_mb = sum(
        int(value) for key, value in
        dict(_placement_config.get("logical_max_memory_mb") or {}).items()
        if str(key).startswith("cuda:")
    ) or _get_vram_free_mb(device)
    logger.info("Loading Qwen2.5-Omni-%s from %s (VRAM free: %dMB, dtype: %s)",
                size, weights_dirname, free_mb, dtype)

    # Check if this is a pre-quantized variant (AWQ, GPTQ) -- those bring
    # their own quantization config from config.json, so we skip the
    # dynamic BitsAndBytesConfig path.
    is_prequant = any(
        tok in weights_dirname.lower() for tok in ("awq", "gptq", "int4", "int8")
    )

    load_kwargs = _hf_load_kwargs(dtype, device)
    # This adapter returns text, never synthesized speech. Exclude the talker
    # before construction, rather than allocating it and deleting it afterward.
    model_config = AutoConfig.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE,
    )
    model_config.enable_audio_output = False
    load_kwargs["config"] = model_config
    gptq_options = _qwen_gptq_options(model_dir, weights_dirname)
    if gptq_options:
        # A caller-supplied GPTQConfig cannot override structural fields when
        # the checkpoint already embeds quantization_config. Put the hint on
        # the in-memory model config so Transformers passes it to Optimum.
        model_config.quantization_config = gptq_options
        load_kwargs["attn_implementation"] = "sdpa"
    if not is_prequant and free_mb > 0 and free_mb < 28000 and size == "7b":
        device_map = load_kwargs.get("device_map")
        targets = set(map(str, device_map.values())) if isinstance(device_map, dict) else set()
        mixed_cpu = bool(targets & {"cpu", "disk"}) and bool(targets - {"cpu", "disk"})
        auto_cpu = device_map == "auto" and _placement_config.get("allow_cpu")
        if mixed_cpu or auto_cpu:
            raise RuntimeError("Qwen 7B automatic NF4 cannot use CPU/disk offload; choose a GPU-only map")
        logger.info("VRAM below safe bf16 headroom for Qwen2.5-Omni-7B -- using int4 quantization")
        from transformers import BitsAndBytesConfig
        load_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=dtype,
            bnb_4bit_quant_type="nf4",
        )
        if not _placement_config:
            load_kwargs["device_map"] = "auto"

    try:
        processor = AutoProcessor.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE)
        model = AutoModelForCausalLM.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE, **load_kwargs)
    except Exception as first_err:
        # Fallback: try Qwen-specific class (available in transformers >= 4.45)
        try:
            from transformers import Qwen2_5OmniForConditionalGeneration, Qwen2_5OmniProcessor
        except ImportError:
            raise RuntimeError(
                f"AutoModel failed ({first_err}) and Qwen-specific classes not available. "
                f"Upgrade transformers: pip install transformers>=4.45"
            ) from first_err
        processor = Qwen2_5OmniProcessor.from_pretrained(str(model_dir))
        model = Qwen2_5OmniForConditionalGeneration.from_pretrained(
            str(model_dir), **load_kwargs)

    # Apply LoRA adapter if one was specified at startup
    if _lora_path:
        model = _apply_lora(model, _lora_path)

    model.eval()
    return {"model": model, "processor": processor, "size": size}


@contextmanager
def _minicpm_quantizer_cpu_init():
    """Materialize only the tiny FSQ constants needed during meta construction.

    MiniCPM's legacy quantizer calls item() on levels and builds nonpersistent
    codebooks. They cannot be meta tensors. Keep the rest of the model on its
    normal low-memory initialization path; restore the process-local class
    before releasing the existing serialized model-load lock.
    """
    import torch
    from vector_quantize_pytorch import GroupedResidualFSQ

    original = GroupedResidualFSQ.__init__
    constants = []

    def concrete_init(self, *args, **kwargs):
        with torch.device("cpu"):
            original(self, *args, **kwargs)
        # Transformers 5 replaces even concrete nonpersistent buffers with
        # empty tensors during load. FSQ has no HF initializer to rebuild its
        # codebooks/scales; retain only these small constructor constants.
        for module in self.modules():
            for name in module._non_persistent_buffers_set:
                value = module.get_buffer(name)
                if value is not None:
                    constants.append((module, name, value.detach().clone()))

    GroupedResidualFSQ.__init__ = concrete_init
    try:
        yield
        # Restore values on their final admitted device without touching any
        # learned weight or changing placement. A failed load skips this step.
        with torch.no_grad():
            for module, name, value in constants:
                target = module.get_buffer(name)
                if target is None or target.is_meta or target.shape != value.shape:
                    raise RuntimeError("MiniCPM quantizer buffer was not materialized correctly")
                target.copy_(value)
    finally:
        GroupedResidualFSQ.__init__ = original
        constants.clear()


@contextmanager
def _minicpm_post_init_compat(model_dir: Path):
    """Finish legacy model metadata inside the normal low-memory constructor.

    Current Transformers needs post_init for tied-weight and placement metadata.
    The legacy MiniCPM composite and speech model omit that call. Resolve only
    already-trusted local code and restore its constructor after this one load.
    """
    from transformers import AutoConfig, PreTrainedModel

    if not _TRUST_REMOTE_CODE or not hasattr(PreTrainedModel, "get_expanded_tied_weights_keys"):
        yield
        return
    from transformers.dynamic_module_utils import get_class_from_dynamic_module

    config = AutoConfig.from_pretrained(
        str(model_dir), trust_remote_code=True, local_files_only=True)
    reference = getattr(config, "auto_map", {}).get("AutoModel")
    if not isinstance(reference, str) or "--" in reference:
        raise RuntimeError("MiniCPM requires an AutoModel class in its trusted local package")
    model_class = get_class_from_dynamic_module(
        reference, str(model_dir), local_files_only=True)
    original = model_class.__init__

    def complete_init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        # Children first, as required by Transformers' composite metadata merge.
        # Existing hooks are never rerun; loaded checkpoint values are untouched.
        for module in reversed(list(self.modules())):
            if isinstance(module, PreTrainedModel) and not hasattr(module, "all_tied_weights_keys"):
                module.post_init()

    model_class.__init__ = complete_init
    try:
        yield
    finally:
        model_class.__init__ = original


def _ensure_minicpm_generation_inputs_compat(model) -> bool:
    """Use the language model's current input contract when cache_position left it.

    Legacy MiniCPM overwrites Qwen's input preparation with a 4.x copy which
    requires cache_position. New GenerationMixin no longer provides that value.
    Use the installed language-model implementation, preserving its own cache,
    position and multimodal inputs handling rather than synthesizing positions.
    """
    import inspect

    llm = model.llm
    legacy = llm.__dict__.get("prepare_inputs_for_generation")
    native = getattr(type(llm), "prepare_inputs_for_generation", None)
    if not callable(legacy) or not callable(native):
        return False
    if "cache_position" not in inspect.signature(legacy).parameters:
        return False
    if "cache_position" in inspect.signature(native).parameters:
        return False
    llm.prepare_inputs_for_generation = native.__get__(llm, type(llm))
    return True


def _load_minicpm(device: str):
    from transformers import AutoModel, AutoTokenizer

    weights_dirname = _variant_weights_dir or "minicpm-o"
    model_dir = omni_weights_path("minicpm_o", weights_dirname)
    if not model_dir.exists():
        raise FileNotFoundError(f"MiniCPM weights not found: {model_dir}")

    dtype = _resolve_precision(_precision, device)
    logger.info("Loading MiniCPM-o from %s (dtype: %s)", weights_dirname, dtype)

    _ensure_minicpm_whisper_attention_registry()
    _ensure_minicpm_dynamic_cache_compat()
    _stage_local_transformers_code(model_dir, "minicpm_hyphen_o")

    with _minicpm_quantizer_cpu_init(), _minicpm_post_init_compat(model_dir):
        model = AutoModel.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE,
            **_hf_load_kwargs(dtype, device),
        )

    # Apply LoRA adapter if specified
    if _lora_path:
        model = _apply_lora(model, _lora_path)

    _ensure_minicpm_generation_inputs_compat(model)
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE)

    return {"model": model, "tokenizer": tokenizer}


def _load_moshi(device: str):

    weights_dirname = _variant_weights_dir or "moshi"
    model_dir = omni_weights_path("moshi", weights_dirname)
    if not model_dir.exists():
        raise FileNotFoundError(f"Moshi weights not found: {model_dir}")

    logger.info("Loading Moshi...")
    try:
        from moshi.models.loaders import get_mimi, get_moshi_lm
        from moshi.models.lm import LMGen
    except ImportError as exc:
        raise RuntimeError(
            "Moshi runtime API is unavailable. Install or repair the qualified "
            "shared Moshi dependency group."
        ) from exc
    # Resolve the complete API before allocating either model. A missing or
    # failed generator must not be reported as a successfully loaded model.
    mimi = get_mimi(str(model_dir / "tokenizer-e351c8d8-checkpoint125.safetensors"),
                    device=device)
    lm = get_moshi_lm(str(model_dir / "model.safetensors"), device=device)
    return {"mimi": mimi, "lm": lm, "lm_gen": LMGen(lm)}


def _load_anygpt(device: str):
    from transformers import AutoModelForCausalLM, AutoTokenizer

    weights_dirname = _variant_weights_dir or "anygpt"
    model_dir = omni_weights_path("anygpt", weights_dirname)
    if not model_dir.exists():
        raise FileNotFoundError(f"AnyGPT weights not found: {model_dir}")

    dtype = _resolve_precision(_precision, device)
    logger.info("Loading AnyGPT from %s (dtype: %s)", weights_dirname, dtype)

    tokenizer = AutoTokenizer.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE, use_fast=False)
    # Validate this exact tokenizer before allocating weights. The prepared
    # options belong to this load, and are copied for every request.
    text_generation_options = _prepare_anygpt_text_generation(tokenizer)
    model = AutoModelForCausalLM.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE,
        **_hf_load_kwargs(dtype, device),
    )
    model.eval()
    return {"model": model, "tokenizer": tokenizer,
            "text_generation_options": text_generation_options}


def _load_qwen3_omni(device: str):
    """Qwen3-Omni 30B (MoE) — Thinker-Talker architecture. Apache 2.0.

    transformers >=4.57 ships ``Qwen3OmniMoeForConditionalGeneration`` and
    ``Qwen3OmniMoeProcessor`` natively; we prefer those classes when present
    and fall back to ``AutoModel`` + ``trust_remote_code`` for older
    installs. Pre-quantized checkpoints (FP8 / NVFP4 from NVIDIA-style
    distributions) carry their own quant config — we don't add a runtime
    BitsAndBytes wrapper here.
    """
    weights_dirname = _variant_weights_dir or "qwen3-omni-30b-instruct"
    free_mb = _require_model_vram(60_000, "Qwen3-Omni 30B", device)

    import torch
    import transformers
    from transformers import AutoConfig, AutoModel, AutoProcessor
    _require_min_version("torch", torch.__version__, (2, 6))
    _require_min_version("transformers", transformers.__version__, (4, 57))

    model_dir = omni_weights_path("qwen3_omni", weights_dirname)
    if not model_dir.exists() or not any(
        f.suffix in (".safetensors", ".bin", ".pt", ".pth")
        for f in model_dir.rglob("*") if f.is_file()
    ):
        raise FileNotFoundError(
            f"Qwen3-Omni weights not found or incomplete: {model_dir}")

    dtype = _resolve_precision(_precision, device)
    logger.info("Loading Qwen3-Omni from %s (VRAM free: %dMB, dtype: %s)",
                weights_dirname, free_mb, dtype)

    load_kwargs = _hf_load_kwargs(dtype, device)
    model_config = AutoConfig.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE,
    )
    model_config.enable_audio_output = False
    load_kwargs["config"] = model_config
    try:
        from transformers import (
            Qwen3OmniMoeForConditionalGeneration,
            Qwen3OmniMoeProcessor,
        )
        processor = Qwen3OmniMoeProcessor.from_pretrained(str(model_dir))
        model = Qwen3OmniMoeForConditionalGeneration.from_pretrained(
            str(model_dir), **load_kwargs)
    except ImportError:
        # Older transformers — rely on the model repo's own modeling code.
        processor = AutoProcessor.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE)
        model = AutoModel.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE, **load_kwargs)

    if _lora_path:
        model = _apply_lora(model, _lora_path)
    model.eval()
    return {"model": model, "processor": processor, "size": "30b"}


def _load_nemotron_omni(device: str):
    """NVIDIA Nemotron 3 Nano Omni 30B (MoE) — text/image/audio/video.

    The BF16, FP8, and NVFP4 variants each ship complete weights for direct
    load. We use ``AutoModel`` + ``trust_remote_code`` since the architecture
    relies on NVIDIA-specific modeling files rather than a class registered
    in stock transformers. Quant variants self-describe via their own
    config; we don't wrap with BitsAndBytes here.
    """
    weights_dirname = _variant_weights_dir or "nemotron-nano-omni-30b-bf16"
    required_mb = 62_000
    if "nvfp4" in weights_dirname:
        required_mb = 21_000
    elif "fp8" in weights_dirname:
        required_mb = 33_000
    _require_model_vram(
        required_mb, f"Nemotron 3 Nano Omni ({weights_dirname})", device,
    )

    from transformers import AutoModel, AutoProcessor, AutoTokenizer

    model_dir = omni_weights_path("nemotron_nano_omni", weights_dirname)
    if not model_dir.exists() or not any(
        f.suffix in (".safetensors", ".bin", ".pt", ".pth")
        for f in model_dir.rglob("*") if f.is_file()
    ):
        raise FileNotFoundError(
            f"Nemotron Nano Omni weights not found: {model_dir}")

    dtype = _resolve_precision(_precision, device)
    logger.info("Loading Nemotron 3 Nano Omni from %s (dtype: %s)",
                weights_dirname, dtype)

    model = AutoModel.from_pretrained(
        str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE,
        **_hf_load_kwargs(dtype, device),
    )

    # Some Nemotron releases expose only a tokenizer, not a multimodal
    # processor. Try processor first, fall back to tokenizer-only.
    try:
        processor = AutoProcessor.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE)
    except Exception:
        processor = AutoTokenizer.from_pretrained(
            str(model_dir), trust_remote_code=_TRUST_REMOTE_CODE)

    model.eval()
    return {"model": model, "processor": processor, "size": "30b"}


def _load_audio_lab(device: str):
    """Audio Lab worker: returns an empty state object. Actual SA / CLAP
    loading happens via the dedicated ``/audio_lab/load_sa`` and
    ``/audio_lab/load_clap`` endpoints, not at worker boot."""
    from audio_lab_loaders import init_state
    return init_state(device)


def _load_ace_step(device: str):
    """ACE-Step worker: returns an empty state object. Actual model / LM /
    VAE / LoRA loading happens via the dedicated ``/ace_step/*`` endpoints,
    not at worker boot."""
    from ace_step_loaders import init_state
    return init_state(device)


def _load_minimax_music3(device: str):
    """MiniMax Music 3 worker boots empty and loads weights explicitly."""
    from minimax_music3_loaders import init_state
    return init_state(device)


def _load_moss_tts(device: str):
    from moss_tts_loaders import load_moss_tts
    return load_moss_tts(device, _precision)


def _load_moss_sfx(device: str):
    from moss_tts_loaders import load_moss_sfx
    return load_moss_sfx(device, _precision)


_LOADERS = {
    "qwen_omni_3b": lambda dev: _load_qwen_omni(dev, "3b"),
    "qwen_omni_7b": lambda dev: _load_qwen_omni(dev, "7b"),
    "minicpm_o": _load_minicpm,
    "moshi": _load_moshi,
    "anygpt": _load_anygpt,
    "qwen3_omni": _load_qwen3_omni,
    "nemotron_nano_omni": _load_nemotron_omni,
    "audio_lab": _load_audio_lab,
    "ace_step": _load_ace_step,
    "minimax_music3": _load_minimax_music3,
    "moss_tts": _load_moss_tts,
    "moss_sfx": _load_moss_sfx,
}


def _placement_cpu_backing(model, name, placeholder, validate_execution):
    """Inspect known Accelerate in-memory backing without loading lazy disk data."""
    def known(value, module, cls):
        return type(value).__module__ == module and type(value).__name__ == cls

    parts = name.split('.')
    for length in range(len(parts) - 1, -1, -1):
        owner = '.'.join(parts[:length])
        module = model.get_submodule(owner) if owner else model
        pending = [getattr(module, '_hf_hook', None)]
        visited = 0
        while pending:
            hook = pending.pop()
            visited += 1
            if visited > 16:
                raise RuntimeError('CPU offload hook nesting exceeds verification limit')
            if known(hook, 'accelerate.hooks', 'SequentialHook'):
                children = hook.hooks
                if not isinstance(children, (tuple, list)) or len(children) > 16:
                    raise RuntimeError('CPU offload hook chain is not verifiable')
                pending.extend(children)
                continue
            if not known(hook, 'accelerate.hooks', 'AlignDevicesHook') or hook.offload is not True:
                continue
            key = '.'.join(parts[length:])
            # Match the known Accelerate int8 materialization lookup before
            # adding dataset prefixes. Never enumerate or load lazy backing.
            scale_key = key.replace('weight', 'SCB') if str(placeholder.dtype) == 'torch.int8' and 'weight' in key else None
            backing = hook.weights_map
            for _ in range(8):
                if known(backing, 'accelerate.utils.offload', 'PrefixedDataset'):
                    key = backing.prefix + key
                    if scale_key is not None:
                        scale_key = backing.prefix + scale_key
                    if len(key) > 512 or (scale_key is not None and len(scale_key) > 512):
                        raise RuntimeError('CPU offload backing key exceeds verification limit')
                    backing = backing.dataset
                else:
                    break
            if known(backing, 'accelerate.utils.offload', 'OffloadedWeightsLoader'):
                if scale_key is not None:
                    index = getattr(backing, 'index', None)
                    state = backing.state_dict
                    if not isinstance(index, dict) or not isinstance(state, dict):
                        raise RuntimeError('CPU int8 scale backing is not a known in-memory mapping')
                    if scale_key in index and scale_key not in state:
                        raise RuntimeError('CPU int8 scale needs lazy disk backing; placement is not verified')
                backing = backing.state_dict
            if not isinstance(backing, dict):
                raise RuntimeError('CPU offload backing is not a known in-memory mapping')
            if key not in backing:
                continue
            validate_execution(getattr(hook, 'execution_device', None))
            tensor = backing[key]
            if (str(tensor.device) != 'cpu' or tensor.shape != placeholder.shape
                    or tensor.dtype != placeholder.dtype):
                raise RuntimeError('CPU offload backing differs from its placeholder')
            companions = [backing[scale_key]] if scale_key is not None and scale_key in backing else []
            return tensor, companions
    raise RuntimeError('CPU offload backing could not be verified')


def _placement_quant_tensors(tensor):
    """Include persistent bitsandbytes scales/codebooks; refuse unknown state."""
    state = getattr(tensor, 'quant_state', None)
    seen = set()
    while state is not None:
        if (type(state).__module__ != 'bitsandbytes.functional'
                or type(state).__name__ != 'QuantState' or id(state) in seen or len(seen) >= 4):
            raise RuntimeError('Quantized weight state is not verifiable')
        seen.add(id(state))
        allowed = {'absmax', 'code', 'offset', 'state2', 'shape', 'dtype', 'blocksize',
                   'quant_type', 'nested', 'packing_format_for_cpu'}
        if set(vars(state)) - allowed:
            raise RuntimeError('Unknown quantized weight state needs a compatible verifier')
        for field in ('absmax', 'code', 'offset'):
            value = getattr(state, field, None)
            if value is not None:
                yield value
        state = getattr(state, 'state2', None)
    for field in ('CB', 'SCB'):
        value = getattr(tensor, field, None)
        if value is not None:
            yield value


def _validate_loaded_placement(loaded) -> dict | None:
    """Validate registered and supported quantized weight storage, not peaks."""
    if _placement_config.get('placement_family') != 'standalone_sharding':
        return None
    import hashlib
    model = loaded.get('model') if isinstance(loaded, dict) else None
    inventory = []
    for method in ('named_parameters', 'named_buffers'):
        enumerate_tensors = getattr(model, method, None)
        if not callable(enumerate_tensors):
            raise RuntimeError('Loaded model has no bounded verifiable device map')
        # Check aliases before storage deduplication: tied weights can still
        # contradict an explicit assignment at another module path.
        for name, tensor in enumerate_tensors(remove_duplicate=False):
            if len(inventory) >= 65536:
                raise RuntimeError('Loaded model tensor count exceeds placement check limit')
            if not isinstance(name, str) or not name or len(name) > 192 or not re.fullmatch(r'[A-Za-z0-9_.]+', name):
                raise RuntimeError('Loaded tensor names are invalid')
            inventory.append((name, tensor, method == 'named_buffers'))
    if not inventory:
        raise RuntimeError('Loaded model has no measurable weight placement')
    assignments = getattr(model, 'hf_device_map', None)
    map_source = 'hf_device_map'
    if assignments is None:
        map_source = 'tensor_residency'
        devices = {str(tensor.device) for _, tensor, _ in inventory}
        # Bound enumeration separately; a uniform large model is one mapping.
        assignments = ({'': next(iter(devices))} if len(devices) == 1
                       else {name: str(tensor.device) for name, tensor, _ in inventory})
    if not isinstance(assignments, dict) or not 1 <= len(assignments) <= 4096:
        raise RuntimeError('Loaded model has no bounded verifiable device map')
    limits = dict(_placement_config.get('logical_max_memory_mb') or {})
    cpu_allowed = bool(_placement_config.get('allow_cpu')) and int(limits.get('cpu', 0)) > 0

    def target(value):
        if isinstance(value, bool):
            raise RuntimeError('Loaded model has an invalid device assignment')
        value = f'cuda:{value}' if isinstance(value, int) else str(value)
        if value == 'cpu':
            if not cpu_allowed:
                raise RuntimeError('Loaded model used CPU without admitted CPU memory')
        elif not re.fullmatch(r'cuda:[0-9]+', value) or value not in limits:
            raise RuntimeError('Loaded model used an unadmitted device or persistent disk placement')
        return value

    actual = {}
    for name, device in assignments.items():
        if not isinstance(name, str) or len(name) > 192 or (name and not re.fullmatch(r'[A-Za-z0-9_.]+', name)):
            raise RuntimeError('Loaded model device-map names are invalid')
        actual[name] = target(device)

    def assigned(name, mapping):
        # At most one lookup per path component, not a scan of 4096 entries.
        key = name
        while key not in mapping:
            if not key:
                raise RuntimeError('Loaded tensor is not covered by its device map')
            key = key.rsplit('.', 1)[0] if '.' in key else ''
        return mapping[key]

    requested = _placement_config.get('hf_device_map')
    if isinstance(requested, dict):
        requested = {name: target(device) for name, device in requested.items()}
    sizes = {}
    seen = set()

    def account(tensor, expected, execution_buffer=False):
        resident = target(tensor.device)
        if resident != expected and not (execution_buffer and resident.startswith('cuda:')):
            raise RuntimeError('Loaded tensor residency differs from its device map')
        size = int(tensor.numel()) * int(tensor.element_size())
        identity = (resident, id(tensor))
        storage_method = getattr(tensor, 'untyped_storage', None)
        if callable(storage_method):
            storage = storage_method()
            size = int(storage.nbytes())
            identity = (resident, int(storage.data_ptr()))
        if size < 0:
            raise RuntimeError('Loaded tensor size is invalid')
        if identity not in seen:
            seen.add(identity)
            sizes[resident] = sizes.get(resident, 0) + size
            if sizes[resident] > int(limits[resident]) * 1024**2:
                raise RuntimeError('Loaded model weights exceed admitted device memory')

    def execution_target(value):
        device = target(value)
        if int(limits[device]) <= 0:
            raise RuntimeError('CPU offload execution device has no admitted memory')

    for name, tensor, buffer in inventory:
        expected = assigned(name, actual)
        if isinstance(requested, dict) and assigned(name, requested) != expected:
            raise RuntimeError('Loaded model differs from the explicit module placement')
        companions = []
        if str(tensor.device) == 'meta' and expected == 'cpu' and cpu_allowed:
            tensor, companions = _placement_cpu_backing(model, name, tensor, execution_target)
        account(tensor, expected, execution_buffer=buffer and expected == 'cpu' and cpu_allowed)
        for extra in companions:
            account(extra, expected)
        for extra in _placement_quant_tensors(tensor):
            account(extra, expected)
    ordered = dict(sorted(actual.items()))
    fingerprint = hashlib.sha256(json.dumps(ordered, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'status': 'verified', 'map_source': map_source, 'map_sha256': fingerprint,
            'assignment_count': len(actual), 'module_map': [{'module': k, 'device': v} for k, v in list(ordered.items())[:128]],
            'module_map_truncated': len(actual) > 128, 'weight_bytes_by_device': sizes,
            'cpu_offload': 'cpu' in actual.values(), 'persistent_disk_offload': False}


def _clear_failed_load_frames(error: BaseException):
    """Drop finished loader-frame locals before collecting owned allocations."""
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        traceback.clear_frames(current.__traceback__)
        pending.extend(exc for exc in (current.__cause__, current.__context__)
                       if exc is not None)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)


def _load_model():
    global _model_obj, _loaded, _loaded_placement
    with _load_lock:
        if _loaded:
            return
        loader = _LOADERS.get(_model_name)
        if not loader:
            raise ValueError(f"Unknown model: {_model_name}")
        candidate = None
        try:
            candidate = loader(_device)
            placement = _validate_loaded_placement(candidate)
        except BaseException as error:
            candidate = None
            _model_obj = None
            _loaded_placement = None
            _loaded = False
            _clear_failed_load_frames(error)
            _release_loaded_model_state()
            raise
        _model_obj = candidate
        _loaded_placement = placement
        _loaded = True
        logger.info("Model %s loaded on %s", _model_name, _device)


def _unload_model():
    global _model_obj, _loaded, _loaded_placement
    with _load_lock:
        _model_obj = None
        _loaded_placement = None
        _loaded = False
        _release_loaded_model_state()
    logger.info("Model unloaded")


def _release_loaded_model_state():
    """Caller owns _load_lock; never reacquire that non-reentrant lock."""
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            for index in range(torch.cuda.device_count()):
                try:
                    with torch.cuda.device(index):
                        torch.cuda.synchronize()
                        torch.cuda.empty_cache()
                except Exception:
                    logger.warning("CUDA cleanup failed on device %s during model unload", index, exc_info=True)
    except Exception:
        logger.warning("CUDA cleanup failed during model unload", exc_info=True)
    offload_dir = _worker_offload_dir()
    offload_root = (CACHE_DIR / "offload").resolve()
    owned = os.environ.get("AR_OMNI_OFFLOAD_DIR")
    try:
        allowed = offload_dir.resolve().parent == offload_root
        if owned:
            run_root = Path(os.environ["AR_RUN_ROOT"]).resolve()
            relative = offload_dir.relative_to(run_root)
            allowed = (relative.parts[:3] == ("engines", "omni", "generic")
                       and len(relative.parts) == 5 and relative.parts[-1] == "offload")
            allowed = allowed and offload_dir.resolve() == offload_dir.absolute()
        if allowed and offload_dir.exists() and not offload_dir.is_symlink():
            shutil.rmtree(offload_dir)
    except (OSError, ValueError, KeyError):
        logger.warning("Owned offload state needs cleanup after process stop", exc_info=True)
    try:
        import ctypes
        libc = ctypes.CDLL(None)
        malloc_trim = getattr(libc, "malloc_trim", None)
        if malloc_trim:
            malloc_trim(0)
    except Exception:
        pass


def _get_loaded_model_obj():
    with _load_lock:
        if not _loaded or _model_obj is None:
            raise HTTPException(status_code=503, detail="Model not loaded")
        return _model_obj


def _decode_image(image_b64: str, convert: str | None = None):
    if len(image_b64) > INFER_MAX_IMAGE_BASE64_CHARS:
        raise HTTPException(status_code=413, detail="Image payload too large")
    try:
        img_bytes = base64.b64decode(image_b64, validate=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid base64 image") from e
    if len(img_bytes) > INFER_MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Decoded image too large")

    from PIL import Image
    img = Image.open(io.BytesIO(img_bytes))
    width, height = img.size
    if width <= 0 or height <= 0 or width * height > INFER_MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=413, detail="Image dimensions too large")
    if convert:
        img = img.convert(convert)
    return img


def _decode_audio_16k(audio_b64: str):
    if len(audio_b64) > AUDIO_LAB_MAX_BASE64_CHARS:
        raise HTTPException(status_code=413, detail="Audio payload too large")
    if audio_b64.startswith("data:") and "," in audio_b64:
        audio_b64 = audio_b64.split(",", 1)[1]
    try:
        audio_bytes = base64.b64decode(audio_b64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 audio") from exc
    try:
        import librosa
        audio, _sample_rate = librosa.load(io.BytesIO(audio_bytes), sr=16000, mono=True, duration=60.001)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Unsupported or invalid audio") from exc
    if audio.size == 0:
        raise HTTPException(status_code=400, detail="Audio is empty")
    if audio.size > 16000 * 60:
        raise HTTPException(status_code=413, detail="Audio exceeds 60 second worker limit")
    return audio


def _minicpm_chat_args(params: dict) -> tuple[list[dict], dict]:
    if params.get("video"):
        raise HTTPException(status_code=501, detail="MiniCPM video input is not wired")
    if params.get("image") and params.get("audio"):
        raise HTTPException(
            status_code=400,
            detail="MiniCPM image and audio must be sent in separate requests",
        )

    text = params.get("text", "")
    if params.get("image"):
        content = [_decode_image(params["image"], convert="RGB"), text]
    elif params.get("audio"):
        content = [text, _decode_audio_16k(params["audio"])]
    else:
        content = [text]

    temperature = float(params.get("temperature", 0.7))
    chat_args = {
        "max_new_tokens": int(params.get("max_new_tokens", 512)),
        "sampling": temperature > 0,
    }
    if temperature > 0:
        chat_args["temperature"] = temperature
        chat_args["top_p"] = float(params.get("top_p", 0.9))
    if params.get("audio"):
        chat_args["use_tts_template"] = True
        chat_args["generate_audio"] = False
    return [{"role": "user", "content": content}], chat_args


# ============================================================
# Inference
# ============================================================
def _reject_unwired_omni_media(params: dict) -> None:
    unsupported = [name for name in ("audio", "video") if params.get(name)]
    if unsupported:
        raise HTTPException(
            status_code=501,
            detail=(
                f"{_model_name} does not yet wire "
                f"{'/'.join(unsupported)} input through its Omni worker"
            ),
        )


def _omni_text_generator(model):
    # Qwen2.5's wrapper still dereferences talker before returning text in the
    # pinned Transformers version. Use its multimodal Thinker directly.
    if _model_name in {"qwen_omni_3b", "qwen_omni_7b"}:
        thinker = getattr(model, "thinker", None)
        if not callable(getattr(thinker, "generate", None)):
            raise RuntimeError("Qwen2.5 text Thinker is unavailable")
        return thinker, {}
    options = {}
    try:
        import inspect
        sig = inspect.signature(model.generate)
        if "return_audio" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            options["return_audio"] = False
    except (TypeError, ValueError):
        pass
    return model, options


def _infer_qwen_omni(params: dict) -> dict:
    _reject_unwired_omni_media(params)
    model_obj = _get_loaded_model_obj()
    model, audio_options = _omni_text_generator(model_obj["model"])
    processor = model_obj["processor"]

    text = params.get("text", "")
    max_tokens = params.get("max_new_tokens", 512)
    temperature = params.get("temperature", 0.7)

    messages = [{"role": "user", "content": [{"type": "text", "text": text}]}]

    # Add image if provided
    if params.get("image"):
        img = _decode_image(params["image"])
        messages[0]["content"].insert(0, {"type": "image", "image": img})

    inputs = processor.apply_chat_template(
        messages, add_generation_prompt=True, tokenize=True,
        return_tensors="pt", return_dict=True,
    )
    input_device = _model_input_device(model, _device)
    inputs = {k: v.to(input_device) for k, v in inputs.items()}

    gen_kwargs = {
        **audio_options,
        ("thinker_max_new_tokens" if _model_name == "qwen3_omni" else "max_new_tokens"): max_tokens,
        "temperature": temperature if temperature > 0 else None,
        "top_p": params.get("top_p", 0.9),
        "do_sample": temperature > 0,
    }
    import torch
    with torch.no_grad():
        outputs = model.generate(**inputs, **gen_kwargs)

    # Tuple shape: (text_ids,) or (text_ids, audio_waveform)
    if isinstance(outputs, tuple):
        outputs = outputs[0]

    response = processor.batch_decode(
        outputs[:, inputs["input_ids"].shape[1]:],
        skip_special_tokens=True,
    )[0]
    return {"text": response}


def _minicpm_response_text(response) -> str:
    """Project the pinned OmniOutput without exposing audio tensors as text."""
    if isinstance(response, tuple):
        response = response[0] if response else None
    if isinstance(response, Mapping):
        response = response.get("text")
    if not isinstance(response, str) or len(response) > INFER_MAX_TEXT_CHARS:
        raise RuntimeError("MiniCPM returned invalid or oversized text")
    return response


def _infer_minicpm(params: dict) -> dict:
    model_obj = _get_loaded_model_obj()
    model = model_obj["model"]
    tokenizer = model_obj["tokenizer"]

    msgs, chat_args = _minicpm_chat_args(params)
    response = model.chat(msgs=msgs, tokenizer=tokenizer, **chat_args)
    return {"text": _minicpm_response_text(response)}


def _infer_moshi(params: dict) -> dict:
    raise HTTPException(
        status_code=501,
        detail="Moshi requires streaming audio — batch inference not supported"
    )


def _prepare_anygpt_text_generation(tokenizer):
    # Base/other content keeps its raw completion input and original decoder.
    if _variant_weights_dir not in (None, "anygpt"):
        return {}
    end = tokenizer.convert_tokens_to_ids("<eos>")
    if type(end) is not int or end < 0 or end == tokenizer.unk_token_id:
        raise ValueError("AnyGPT Chat tokenizer is missing its trained end-of-turn token")
    # The checkpoint registers <eos> as an ordinary added token, so the
    # decoder otherwise prints it despite skip_special_tokens. Mark this
    # existing ID only: changing vocabulary size would mismatch the weights.
    before = len(tokenizer)
    import inspect
    parameters = inspect.signature(tokenizer.add_special_tokens).parameters
    if "replace_extra_special_tokens" in parameters:
        replace_key = "replace_extra_special_tokens"
    elif "replace_additional_special_tokens" in parameters:
        replace_key = "replace_additional_special_tokens"
    else:
        raise ValueError("AnyGPT tokenizer has no supported additive special-token API")
    tokenizer.add_special_tokens({"additional_special_tokens": ["<eos>"]},
                                 **{replace_key: False})
    if len(tokenizer) != before or tokenizer.convert_tokens_to_ids("<eos>") != end:
        raise ValueError("AnyGPT stop-token registration changed the vocabulary")
    # This endpoint is text-only. Constrain known checkpoint modality codes
    # at generation, rather than hiding unusable image/audio tokens afterward.
    boundaries = {"<soim>", "<eoim>", "<sosp>", "<eosp>",
                  "<somu>", "<eomu>", "<soau>", "<eoau>"}
    prefixes = ("<\U0001f440", "<\U0001f5e3", "<\U0001f3b6", "<\U0001f442")
    suppressed = sorted({value for name, value in tokenizer.get_added_vocab().items()
                         if (name in boundaries or name.startswith(prefixes))
                         and type(value) is int and 0 <= value < before and value != end})
    stops = [end]
    if type(tokenizer.eos_token_id) is int and tokenizer.eos_token_id not in stops:
        stops.append(tokenizer.eos_token_id)
    return {"eos_token_id": tuple(stops), "suppress_tokens": tuple(suppressed)}


def _anygpt_text_request(text: str, prepared_options):
    # Match the upstream Chat checkpoint's MMGPT Text-Instruction protocol.
    if _variant_weights_dir not in (None, "anygpt"):
        return text, {}
    prompt = (
        "You are an AI assistant named MMGPT who can understand and generate "
        "multimodal content, including text, speech, images and audio.\n"
        "[Human]: " + text.strip()
        + " Please interpret the user's text input, create a textual response.<eoh>\n[MMGPT]:"
    )
    return prompt, {name: list(value) for name, value in prepared_options.items()}


def _infer_anygpt(params: dict) -> dict:
    model_obj = _get_loaded_model_obj()
    model = model_obj["model"]
    tokenizer = model_obj["tokenizer"]

    text = params.get("text", "")
    max_tokens = params.get("max_new_tokens", 256)

    input_device = _model_input_device(model, _device)
    prompt, stop_options = _anygpt_text_request(text, model_obj["text_generation_options"])
    inputs = tokenizer(prompt, return_tensors="pt").to(input_device)

    import torch
    with torch.no_grad():
        outputs = model.generate(
            **inputs, **stop_options, max_new_tokens=max_tokens,
            do_sample=params.get("temperature", 0.7) > 0,
            temperature=params.get("temperature", 0.7) or None,
            top_p=params.get("top_p", 0.9),
        )

    response = tokenizer.decode(
        outputs[0][inputs["input_ids"].shape[1]:],
        skip_special_tokens=True,
    )
    return {"text": response}


def _infer_moss_sfx(params: dict) -> dict:
    from moss_tts_loaders import infer_moss_sfx
    return infer_moss_sfx(_get_loaded_model_obj(), params)


def _infer_moss_tts_text(params: dict) -> dict:
    raise HTTPException(
        status_code=501,
        detail="MOSS-TTS is an audio-output model; use /api/tts/moss_tts or /v1/audio/speech.",
    )


# ---------------------------------------------------------------------------
# Streaming inference (phase 8)
#
# Each handler is a *generator* that yields ``str`` deltas as they're
# produced. The handler may also raise ``GeneratorExit`` cleanly when the
# caller cancels. Cancellation is signalled via a per-job ``threading.Event``
# in ``_ABORT_FLAGS``; the streamer checks it on each yielded token. Models
# that don't expose token-level streaming (Moshi, MiniCPM-o legacy chat) fall
# back to a single-shot result wrapped in one delta.
# ---------------------------------------------------------------------------
# Insertion-ordered so we can evict only the OLDEST pending abort when the
# bound is hit, instead of dropping every legitimate pending request. Values
# are unused; only the keys (job ids) and their order matter.
_ABORT_FLAGS: dict[str, threading.Event] = {}
_PENDING_ABORTS: "collections.OrderedDict[str, None]" = collections.OrderedDict()
_ABORT_LOCK = threading.Lock()


def _register_stream_flag(job_id: str) -> threading.Event:
    """Called by /infer/stream when a streaming job starts.

    If /abort raced ahead and registered a pending abort, the new flag is
    pre-set so the streamer terminates immediately.
    """
    with _ABORT_LOCK:
        flag = _ABORT_FLAGS.get(job_id)
        if flag is None:
            flag = threading.Event()
            _ABORT_FLAGS[job_id] = flag
        if job_id in _PENDING_ABORTS:
            flag.set()
            _PENDING_ABORTS.pop(job_id, None)
        return flag


def _request_abort(job_id: str) -> bool:
    """Called by /abort. Sets an existing flag if /infer/stream is live;
    otherwise records the request so a not-yet-started stream picks it up.

    Returns True if a live stream was aborted, False if recorded as pending.
    Pending entries are bounded by ``_MAX_PENDING_ABORTS`` to prevent the
    set from growing unboundedly under hostile load.
    """
    with _ABORT_LOCK:
        flag = _ABORT_FLAGS.get(job_id)
        if flag is not None:
            flag.set()
            return True
        if len(_PENDING_ABORTS) >= _MAX_PENDING_ABORTS:
            # Evict only the single oldest entry — pending aborts are
            # best-effort, but dropping ALL of them would discard legitimate
            # requests that haven't been picked up by their streams yet.
            _PENDING_ABORTS.popitem(last=False)
        # Re-insert at the end to track insertion order for eviction.
        _PENDING_ABORTS.pop(job_id, None)
        _PENDING_ABORTS[job_id] = None
        return False


def _drop_abort_flag(job_id: str) -> None:
    """Called by /infer/stream after the stream finishes."""
    with _ABORT_LOCK:
        _ABORT_FLAGS.pop(job_id, None)
        _PENDING_ABORTS.pop(job_id, None)


_MAX_PENDING_ABORTS = 1024


def _hf_stream_generate(model, processor, inputs, gen_kwargs, abort_flag):
    """Common HF streaming generator using TextIteratorStreamer."""
    if abort_flag.is_set():
        return
    from transformers import (
        TextIteratorStreamer, StoppingCriteria, StoppingCriteriaList,
    )
    streamer = TextIteratorStreamer(
        processor.tokenizer if hasattr(processor, "tokenizer") else processor,
        skip_prompt=True,
        skip_special_tokens=True,
    )
    gen_kwargs = dict(gen_kwargs)
    gen_kwargs["streamer"] = streamer

    # Wire abort_flag into generation so the producer thread halts promptly
    # instead of running to completion (still pinning the GPU) after a cancel.
    class _AbortCriteria(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            return abort_flag.is_set()

    gen_kwargs["stopping_criteria"] = StoppingCriteriaList([_AbortCriteria()])

    import torch

    # A generation failure must reach the consumer as an error rather than
    # masquerading as a clean end-of-stream (which would persist empty text
    # as a successful "done").
    err_holder: dict[str, BaseException] = {}

    def _runner():
        try:
            with torch.no_grad():
                model.generate(**inputs, **gen_kwargs)
        except Exception as e:
            logger.error("Stream generate error: %s", e, exc_info=True)
            err_holder["error"] = e
            streamer.text_queue.put(streamer.stop_signal)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    completed = False
    try:
        for piece in streamer:
            if abort_flag.is_set():
                break
            if piece:
                yield piece
        else:
            completed = True
    finally:
        # A disconnected consumer must stop the producer before its inference
        # lock can be released. The gateway retires a producer that stays stuck.
        if not completed:
            abort_flag.set()
        try:
            thread.join()
        except RuntimeError:
            pass
    # Surface a producer-side failure to the SSE layer as an error event.
    # Skip on abort: a user-requested cancel is not an error.
    if "error" in err_holder:
        raise err_holder["error"]


def _infer_qwen_omni_stream(params: dict, abort_flag: threading.Event):
    _reject_unwired_omni_media(params)
    model_obj = _get_loaded_model_obj()
    model, audio_options = _omni_text_generator(model_obj["model"])
    processor = model_obj["processor"]

    text = params.get("text", "")
    max_tokens = params.get("max_new_tokens", 512)
    temperature = params.get("temperature", 0.7)
    top_p = params.get("top_p", 0.9)

    messages = [{"role": "user", "content": [{"type": "text", "text": text}]}]
    if params.get("image"):
        img = _decode_image(params["image"])
        messages[0]["content"].insert(0, {"type": "image", "image": img})

    inputs = processor.apply_chat_template(
        messages, add_generation_prompt=True, tokenize=True,
        return_tensors="pt", return_dict=True,
    )
    input_device = _model_input_device(model, _device)
    inputs = {k: v.to(input_device) for k, v in inputs.items()}

    gen_kwargs = {
        **audio_options,
        ("thinker_max_new_tokens" if _model_name == "qwen3_omni" else "max_new_tokens"): max_tokens,
        "do_sample": temperature > 0,
        "temperature": temperature if temperature > 0 else None,
        "top_p": top_p,
    }
    yield from _hf_stream_generate(model, processor, inputs, gen_kwargs, abort_flag)


def _infer_anygpt_stream(params: dict, abort_flag: threading.Event):
    model_obj = _get_loaded_model_obj()
    model = model_obj["model"]
    tokenizer = model_obj["tokenizer"]

    text = params.get("text", "")
    max_tokens = params.get("max_new_tokens", 256)
    temperature = params.get("temperature", 0.7)
    top_p = params.get("top_p", 0.9)

    input_device = _model_input_device(model, _device)
    prompt, stop_options = _anygpt_text_request(text, model_obj["text_generation_options"])
    inputs = tokenizer(prompt, return_tensors="pt").to(input_device)
    gen_kwargs = {
        **stop_options,
        "max_new_tokens": max_tokens,
        "do_sample": temperature > 0,
        "temperature": temperature if temperature > 0 else None,
        "top_p": top_p,
    }
    yield from _hf_stream_generate(model, tokenizer, inputs, gen_kwargs, abort_flag)


def _infer_minicpm_stream(params: dict, abort_flag: threading.Event):
    """Keep the native preprocessing, but own its otherwise detached producer.

    The caller holds _INFER_LOCK until this generator is closed. The pinned
    remote decoder returns a streamer without its thread handle, so replace
    only that instance hook for this call with AR's existing joined streamer.
    """
    if abort_flag.is_set():
        return
    if float(params.get("temperature", 0.7)) <= 0:
        raise HTTPException(
            status_code=400,
            detail="MiniCPM streaming requires temperature > 0; disable streaming for temperature 0",
        )
    model_obj = _get_loaded_model_obj()
    model, tokenizer = model_obj["model"], model_obj["tokenizer"]
    if not callable(getattr(model, "_decode_stream", None)) or not callable(
        getattr(getattr(model, "llm", None), "generate", None)
    ):
        raise HTTPException(status_code=501, detail="MiniCPM managed streaming decoder is unavailable")
    msgs, chat_args = _minicpm_chat_args(params)
    had_override = "_decode_stream" in model.__dict__
    previous = model.__dict__.get("_decode_stream")
    owned = []

    def managed_decode(inputs_embeds, tokenizer, **kwargs):
        options = {
            "pad_token_id": 0,
            "eos_token_id": [tokenizer.convert_tokens_to_ids(t) for t in model.terminators],
            **kwargs,
        }
        producer = _hf_stream_generate(
            model.llm, tokenizer, {"inputs_embeds": inputs_embeds}, options, abort_flag,
        )
        owned.append(producer)
        return producer

    model._decode_stream = managed_decode
    try:
        if abort_flag.is_set():
            return
        gen = model.chat(msgs=msgs, tokenizer=tokenizer, stream=True, **chat_args)
        try:
            for piece in gen:
                if abort_flag.is_set():
                    break
                if piece:
                    yield piece
        finally:
            if callable(getattr(gen, "close", None)):
                gen.close()
    finally:
        try:
            # Upstream's wrapper does not cascade close to its decoder.
            # Join all owned producers before the outer inference lock exits.
            for producer in owned:
                producer.close()
        finally:
            if had_override:
                model._decode_stream = previous
            else:
                delattr(model, "_decode_stream")


_INFER = {
    "qwen_omni_3b": _infer_qwen_omni,
    "qwen_omni_7b": _infer_qwen_omni,
    "minicpm_o": _infer_minicpm,
    "moshi": _infer_moshi,
    "anygpt": _infer_anygpt,
    # Qwen3-Omni and Nemotron 3 Nano Omni both expose the standard
    # processor.apply_chat_template + model.generate shape, so the existing
    # qwen-omni inference path handles them. Dedicated audio-out / video
    # encoders for Qwen3's Talker decoder can be wired separately later.
    "qwen3_omni": _infer_qwen_omni,
    "nemotron_nano_omni": _infer_qwen_omni,
    "moss_tts": _infer_moss_tts_text,
    "moss_sfx": _infer_moss_sfx,
}


_INFER_STREAM = {
    "qwen_omni_3b": _infer_qwen_omni_stream,
    "qwen_omni_7b": _infer_qwen_omni_stream,
    "minicpm_o": _infer_minicpm_stream,
    "anygpt": _infer_anygpt_stream,
    "qwen3_omni": _infer_qwen_omni_stream,
    "nemotron_nano_omni": _infer_qwen_omni_stream,
    # moshi: not supported (audio-only stream model)
}


# ============================================================
# FastAPI app
# ============================================================
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field, model_validator  # noqa: E402
from starlette.concurrency import run_in_threadpool, iterate_in_threadpool  # noqa: E402
import uvicorn  # noqa: E402

app = FastAPI(title="Omni Worker")

_WORKER_TOKEN = os.environ.get("AR_OMNI_WORKER_TOKEN", "")


@app.middleware("http")
async def _require_ar_worker_token(request: Request, call_next):
    """Refuse every request unless the owning AR supervisor supplied its token."""
    import hmac

    supplied = request.headers.get("X-AR-Worker-Token", "")
    if not _WORKER_TOKEN or not hmac.compare_digest(supplied, _WORKER_TOKEN):
        return JSONResponse(status_code=401, content={"detail": "unauthorized"})
    return await call_next(request)

# WOR-5: serialize model-using / model-mutating operations within this worker.
# The gateway normally single-flights via atomic_pick_and_mark_busy, but a
# direct caller to the worker bypasses that, so two /infer requests (or /infer
# racing /load or /unload) could otherwise run concurrent GPU work or mutate
# the model object mid-generation. This asyncio.Lock is acquired for the whole
# duration of /load, /unload, /infer, and /infer/stream (held across the entire
# streamed response). It is an asyncio.Lock (not a threading.Lock) so the
# endpoints become ``async def`` and the lock is acquired/released on the event
# loop; the actual blocking GPU work is offloaded to the threadpool while the
# lock is held so /abort (which never takes this lock) stays responsive.
_INFER_LOCK = asyncio.Lock()


class InferRequest(BaseModel):
    text: str = Field(default="", max_length=INFER_MAX_TEXT_CHARS)
    image: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    audio: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    video: str | None = Field(default=None, max_length=INFER_MAX_IMAGE_BASE64_CHARS)
    max_new_tokens: int = Field(default=512, ge=1, le=INFER_MAX_NEW_TOKENS)
    temperature: float = Field(default=0.7, ge=0.0, le=INFER_MAX_TEMPERATURE)
    top_p: float = Field(default=0.9, ge=0.0, le=INFER_MAX_TOP_P)
    model_params: dict | None = None


@app.get("/health")
def health():
    gpu_memory = _gpu_memory_snapshot()
    vram_used = sum(item["vram_used_mb"] for item in gpu_memory)
    vram_total = sum(item["vram_total_mb"] for item in gpu_memory)
    return {
        "status": "ready" if _loaded else "idle",
        "busy": _INFER_LOCK.locked(),
        "model": _model_name,
        "device": _device,
        "loaded": _loaded,
        "variant": _variant_id,
        "lora": os.path.basename(_lora_path) if _lora_path else None,
        "placement_mode": str(_placement_config.get("mode") or "single"),
        "actual_placement": _loaded_placement,
        "gpu_memory": gpu_memory,
        "vram_used_mb": vram_used,
        "vram_total_mb": vram_total,
    }


@app.post("/load")
async def load_model():
    # WOR-5: hold _INFER_LOCK so a (re)load cannot mutate the model object
    # while an /infer or /infer/stream generation is in flight. The blocking
    # load runs in the threadpool so the event loop (and /abort) stay free.
    async with _INFER_LOCK:
        try:
            await run_in_threadpool(_load_model)
            return {"status": "ok", "model": _model_name}
        except Exception as e:
            logger.error("Load failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))


@app.post("/unload")
async def unload_model():
    # WOR-5: hold _INFER_LOCK so an unload cannot free the model out from under
    # an in-flight generation. Offload the (blocking) GPU teardown to the
    # threadpool while the lock is held.
    async with _INFER_LOCK:
        await run_in_threadpool(_unload_model)
        return {"status": "ok"}


@app.post("/infer")
async def infer(req: InferRequest):
    if not _loaded:
        raise HTTPException(status_code=503, detail="Model not loaded")
    infer_fn = _INFER.get(_model_name)
    if not infer_fn:
        raise HTTPException(status_code=400, detail=f"No inference handler for {_model_name}")
    # WOR-5: serialize GPU inference against other /infer calls and against
    # /load + /unload by holding _INFER_LOCK for the whole generation. The
    # blocking inference runs in the threadpool so the event loop stays free.
    async with _INFER_LOCK:
        try:
            params = req.model_dump()
            result = await run_in_threadpool(infer_fn, params)
            return result
        except HTTPException:
            raise
        except Exception as e:
            logger.error("Inference error: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Streaming inference (phase 8)
# ---------------------------------------------------------------------------
class StreamInferRequest(InferRequest):
    job_id: str = Field(min_length=1, max_length=64)


class AbortRequest(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)


@app.post("/infer/stream")
async def infer_stream(req: StreamInferRequest):
    """SSE token stream. Events:

    * ``data: {"delta": "..."}`` for each generated piece
    * ``data: {"done": true}`` when generation finishes
    * ``data: {"error": "..."}`` on inference failure
    * ``data: {"cancelled": true}`` when an /abort flipped the flag mid-run
    """
    from fastapi.responses import StreamingResponse
    if not _loaded:
        raise HTTPException(status_code=503, detail="Model not loaded")
    stream_fn = _INFER_STREAM.get(_model_name)
    if not stream_fn:
        raise HTTPException(
            status_code=501,
            detail=f"Streaming not supported for {_model_name}",
        )

    params = req.model_dump()

    # WOR-5: hold _INFER_LOCK for the entire streamed generation so a
    # concurrent /infer, /load, or /unload cannot run GPU work or mutate the
    # model while tokens are still being produced. The lock is acquired inside
    # the async SSE body (so it is held exactly for the lifetime of the
    # response body) and released in ``finally`` — which runs on normal stream
    # end, on error, and on client disconnect (Starlette closes the async
    # generator, raising GeneratorExit through the ``async with``). /abort does
    # NOT take this lock; it only sets the abort flag, so an in-flight
    # generation can still be cancelled while the lock is held here.
    #
    # The underlying stream generator (stream_fn) is synchronous and runs the
    # blocking model.generate loop; we drive it through iterate_in_threadpool
    # so each token step executes off the event loop, keeping /abort responsive.
    async def _sse():
        import json as _json
        async with _INFER_LOCK:
            # Register the abort flag HERE, inside the body, so its lifetime is
            # tied to this generator's ``finally`` (which calls _drop_abort_flag).
            # Registering it before the response body is returned would leak the
            # flag from the unbounded _ABORT_FLAGS if the client disconnects
            # before the body's first iteration — in that case the body, and
            # thus its finally, never runs. (review fix)
            abort_flag = _register_stream_flag(req.job_id)
            # Keep a reference to the underlying sync generator so we can close
            # it explicitly on early exit (abort / client disconnect). Closing
            # runs its own ``finally`` (thread.join of the producer) so we don't
            # leak the generate() worker thread or skip its cleanup. (WOR-5)
            gen = stream_fn(params, abort_flag)
            try:
                async for piece in iterate_in_threadpool(gen):
                    if abort_flag.is_set():
                        yield f"data: {_json.dumps({'cancelled': True})}\n\n"
                        return
                    yield f"data: {_json.dumps({'delta': piece})}\n\n"
                if abort_flag.is_set():
                    yield f"data: {_json.dumps({'cancelled': True})}\n\n"
                else:
                    yield f"data: {_json.dumps({'done': True})}\n\n"
            except Exception as e:
                logger.error("Stream inference error: %s", e, exc_info=True)
                yield f"data: {_json.dumps({'error': str(e)})}\n\n"
            finally:
                # Run on the threadpool: gen.close() raises GeneratorExit into
                # the sync generator, whose finally joins the producer thread
                # until settled; the gateway retires a stuck worker. Keep this
                # off the event loop. (WOR-5)
                import anyio
                abort_flag.set()
                with anyio.CancelScope(shield=True):
                    await run_in_threadpool(gen.close)
                    _drop_abort_flag(req.job_id)

    return StreamingResponse(_sse(), media_type="text/event-stream")


@app.post("/abort")
def abort(req: AbortRequest):
    """Set the per-job abort flag. The streaming generator polls it on each token."""
    aborted_live = _request_abort(req.job_id)
    return {
        "status": "abort_requested" if aborted_live else "abort_pending",
        "job_id": req.job_id,
    }


# ---------------------------------------------------------------------------
# TTS (sprint B item 3)
#
# Models that natively produce audio fill in ``_INFER_TTS[model_name]`` with
# a function ``(params) -> {"audio_base64": "...", "format": "wav"}``. The
# worker returns 501 for any model not registered, which the gateway maps
# to a clean "not supported" error rather than a generic 500.
# ---------------------------------------------------------------------------
class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    voice: str | None = None
    response_format: str = Field(default="wav")
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    model_params: dict | None = None


def _infer_moss_tts_audio(params: dict) -> dict:
    from moss_tts_loaders import infer_moss_tts
    return infer_moss_tts(_get_loaded_model_obj(), params)


def _ensure_minicpm_tts_hidden_states_compat(model_obj: dict) -> bool:
    if model_obj.get("tts_hidden_states_compat"):
        return False
    model = model_obj["model"]
    original = model._get_last_spk_embeds
    original_decode = getattr(model, "_decode", None)

    if callable(original_decode):
        def compatible_decode(inputs_embeds, tokenizer, attention_mask, **kwargs):
            import torch

            outputs = original_decode(inputs_embeds, tokenizer, attention_mask, **kwargs)
            generation_hidden_states = getattr(outputs, "hidden_states", None) or ()
            if not any(item is not None for item in generation_hidden_states):
                with torch.inference_mode():
                    prompt_outputs = model.llm(
                        input_ids=None,
                        inputs_embeds=inputs_embeds,
                        attention_mask=attention_mask,
                        output_hidden_states=True,
                        return_dict=True,
                        use_cache=False,
                    )
                prompt_hidden_states = getattr(prompt_outputs, "hidden_states", None) or ()
                model_obj["tts_prompt_last_hidden_state"] = next(
                    (item for item in reversed(prompt_hidden_states) if item is not None),
                    None,
                )
            return outputs

        model._decode = compatible_decode

    def compatible_get_last_spk_embeds(inputs, outputs):
        hidden_states = getattr(outputs, "hidden_states", None)
        if hidden_states:
            filtered = tuple(item for item in hidden_states if item is not None)
            if filtered:
                outputs.hidden_states = filtered
                return original(inputs, outputs)

        # Transformers 4.57 can return an all-None generation hidden-state
        # history for this trusted remote-code model.  ``compatible_decode``
        # captures the prompt state while its embeddings are still available.
        last_hidden_state = model_obj.get("tts_prompt_last_hidden_state")
        if last_hidden_state is None:
            raise RuntimeError("MiniCPM prompt decode returned no hidden states for TTS")
        spk_bound = inputs["spk_bounds"][0][-1]
        return last_hidden_state[0, spk_bound[0] : spk_bound[1]]

    model._get_last_spk_embeds = compatible_get_last_spk_embeds
    model_obj["tts_hidden_states_compat"] = True
    return True


def _ensure_minicpm_tts_cache_compat(model_obj: dict) -> bool:
    """Adapt only MiniCPM's legacy TTS KV pairs at the modern decoder boundary."""
    if model_obj.get("tts_cache_compat"):
        return False
    from inspect import signature
    from transformers.cache_utils import DynamicCache

    # Older decoders already accept the checkpoint's list/tuple cache format.
    if hasattr(DynamicCache, "from_legacy_cache"):
        return False
    if not {"ddp_cache_data", "config"} <= signature(DynamicCache).parameters.keys():
        raise RuntimeError("MiniCPM TTS cache adapter does not support this Transformers cache API")
    decoder = model_obj["model"].tts.model
    original = decoder.forward

    class LegacyCacheView(list):
        # The caller owns this cache, not the decoder or a global lookup table.
        def __init__(self, cache, config):
            super().__init__((layer.keys, layer.values) for layer in cache.layers)
            self.native_cache = cache
            self.config = config

    def compatible_forward(*args, **kwargs):
        past = kwargs.get("past_key_values")
        if not isinstance(past, (list, tuple)):
            return original(*args, **kwargs)
        layer_count = decoder.config.num_hidden_layers
        if len(past) != layer_count or any(
            not isinstance(pair, (list, tuple)) or len(pair) != 2 for pair in past
        ):
            raise RuntimeError("MiniCPM TTS returned an invalid legacy KV cache")
        cache = None
        if isinstance(past, LegacyCacheView):
            candidate = past.native_cache
            if (
                candidate is not None
                and past.config is decoder.config
                and len(candidate.layers) == layer_count
                and all(k is layer.keys and v is layer.values
                        for (k, v), layer in zip(past, candidate.layers))
            ):
                cache = candidate
            # Transfer ownership before forward: a retained old view must not
            # keep the advancing cache alive, including after a native error.
            past.native_cache = None
        if cache is None:
            # Importing legacy tensors allocates in the native constructor.
            # Matching successive audio steps skip that extra full-cache copy.
            cache = DynamicCache(ddp_cache_data=past, config=decoder.config)
        result = original(*args, **{**kwargs, "past_key_values": cache})
        returned = getattr(result, "past_key_values", None)
        if returned is None and kwargs.get("use_cache") is False:
            return result
        if returned is not cache or len(cache.layers) != layer_count:
            raise RuntimeError("MiniCPM TTS decoder returned an unexpected KV cache")
        # The pinned TTS implementation indexes these tensors and fills reserved
        # text slots between audio steps. Keep that contract without copying K/V.
        result.past_key_values = LegacyCacheView(cache, decoder.config)
        return result

    decoder.forward = compatible_forward
    model_obj["tts_cache_compat"] = True
    return True


def _infer_minicpm_tts_audio(params: dict) -> dict:
    if str(params.get("response_format") or "wav").lower() != "wav":
        raise HTTPException(status_code=400, detail="MiniCPM TTS supports WAV only")
    if abs(float(params.get("speed") or 1.0) - 1.0) > 1e-6:
        raise HTTPException(status_code=400, detail="MiniCPM TTS speed control is not supported")

    model_obj = _get_loaded_model_obj()
    model = model_obj["model"]
    tokenizer = model_obj["tokenizer"]
    _ensure_minicpm_tts_hidden_states_compat(model_obj)
    _ensure_minicpm_tts_cache_compat(model_obj)
    if not model_obj.get("tts_ready"):
        model.init_tts()
        model_obj["tts_ready"] = True
    model_obj.pop("tts_prompt_last_hidden_state", None)

    voice = str(params.get("voice") or "clear natural voice").strip()
    text = str(params.get("text") or "").strip()
    instruction = (
        f"Speak in a {voice}. Read the following text exactly and do not add words."
    )
    tmp_dir = CACHE_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix="minicpm_tts_", suffix=".wav", dir=tmp_dir, delete=False,
    ) as handle:
        output_path = Path(handle.name)
    try:
        response = model.chat(
            msgs=[{"role": "user", "content": [instruction, text]}],
            tokenizer=tokenizer,
            sampling=True,
            temperature=0.3,
            max_new_tokens=min(512, max(128, len(text) * 2)),
            use_tts_template=True,
            generate_audio=True,
            output_audio_path=str(output_path),
        )
        if not output_path.is_file() or output_path.stat().st_size <= 44:
            raise RuntimeError("MiniCPM TTS did not produce a WAV file")
        return {
            "audio_base64": base64.b64encode(output_path.read_bytes()).decode("ascii"),
            "format": "wav",
            "text": _minicpm_response_text(response),
        }
    finally:
        output_path.unlink(missing_ok=True)


_INFER_TTS: dict = {
    # Wire up native handlers when the model loader supports audio output.
    "moss_tts": _infer_moss_tts_audio,
    "minicpm_o": _infer_minicpm_tts_audio,
}


@app.post("/infer/tts")
async def infer_tts(req: TTSRequest):
    if not _loaded:
        raise HTTPException(status_code=503, detail="Model not loaded")
    handler = _INFER_TTS.get(_model_name)
    if not handler:
        raise HTTPException(
            status_code=501,
            detail=f"TTS not implemented for {_model_name}",
        )
    async with _INFER_LOCK:
        try:
            return await run_in_threadpool(handler, req.model_dump())
        except HTTPException:
            raise
        except Exception as e:
            logger.error("TTS error: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Audio Lab endpoints (Stable Audio + CLAP)
#
# Active only when this worker was launched with --model audio_lab. _model_obj
# in that case is an audio_lab_loaders._AudioLabState. Each endpoint is a thin
# wrapper that asserts the worker is in audio_lab mode and delegates to the
# functions in audio_lab_loaders.
# ---------------------------------------------------------------------------
class _AudioLabLoadSARequest(BaseModel):
    sa_variant: str = Field(min_length=1, max_length=128)
    vae_variant: str | None = Field(default=None, max_length=128)


class _AudioLabLoadCLAPRequest(BaseModel):
    clap_variant: str = Field(min_length=1, max_length=128)


class _AudioLabUnloadRequest(BaseModel):
    component: str = Field(default="all", pattern="^(sa|clap|vae|all)$")


class _AudioLabGenRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    negative_prompt: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS)
    duration_s: float = Field(default=10.0, ge=1.0, le=120.0)
    steps: int = Field(default=100, ge=1, le=500)
    cfg_scale: float = Field(default=7.0, ge=0.0, le=20.0)
    sigma_min: float | None = Field(default=None, ge=0.0)
    sigma_max: float | None = Field(default=None, ge=0.0)
    sampler: str | None = Field(default=None, max_length=64)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    num_waveforms_per_prompt: int = Field(default=1, ge=1, le=16)
    control_audio_base64: str | None = Field(default=None, min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    control_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    control_type: str | None = Field(default=None, pattern="^(melody|rhythm|dynamics|audio)$")
    control_strength: float | None = Field(default=None, ge=0.0, le=2.0)


class _AudioLabA2ARequest(_AudioLabGenRequest):
    num_waveforms_per_prompt: int = Field(default=1, ge=1, le=1)
    init_audio_base64: str = Field(min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    init_noise_level: float | None = Field(default=None, ge=0.0, le=1.0)


class _AudioLabInpaintRequest(_AudioLabGenRequest):
    num_waveforms_per_prompt: int = Field(default=1, ge=1, le=1)
    init_audio_base64: str = Field(min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    mask_start_s: float = Field(ge=0.0, le=180.0)
    mask_end_s: float = Field(ge=0.0, le=180.0)


class _AudioLabUncondRequest(BaseModel):
    duration_s: float = Field(default=10.0, ge=1.0, le=120.0)
    steps: int = Field(default=100, ge=1, le=500)
    sigma_min: float | None = Field(default=None, ge=0.0)
    sigma_max: float | None = Field(default=None, ge=0.0)
    sampler: str | None = Field(default=None, max_length=64)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)


class _AudioLabVAEEncodeRequest(BaseModel):
    audio_base64: str = Field(min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    sample_rate: int | None = Field(default=None, ge=8000, le=192000)


class _AudioLabVAEDecodeRequest(BaseModel):
    latent_base64: str = Field(min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    shape: list[int] | None = None


class _AudioLabScoreRequest(BaseModel):
    text: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    audio_base64: str = Field(min_length=8, max_length=AUDIO_LAB_MAX_BASE64_CHARS)
    sample_rate: int | None = Field(default=None, ge=8000, le=192000)


def _require_audio_lab() -> object:
    """Pull the audio_lab state out of _model_obj, or 503 if we're not in
    audio_lab mode / nothing is initialized yet."""
    if _model_name != "audio_lab":
        raise HTTPException(
            status_code=400,
            detail=f"Audio Lab endpoints require --model audio_lab; this worker runs {_model_name}",
        )
    if not _loaded or _model_obj is None:
        raise HTTPException(status_code=503, detail="Audio Lab worker not initialized")
    return _model_obj


@app.post("/audio_lab/load_sa")
async def audio_lab_load_sa(req: _AudioLabLoadSARequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import load_sa
            try:
                return load_sa(state, req.sa_variant, req.vae_variant)
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except (ValueError, FileNotFoundError, NotImplementedError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_lab load_sa failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/audio_lab/load_clap")
async def audio_lab_load_clap(req: _AudioLabLoadCLAPRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import load_clap
            try:
                return load_clap(state, req.clap_variant)
            except (ValueError, FileNotFoundError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_lab load_clap failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/audio_lab/unload")
async def audio_lab_unload(req: _AudioLabUnloadRequest):
    async with _INFER_LOCK:
        def _run():
            if _model_name != "audio_lab":
                raise HTTPException(
                    status_code=400,
                    detail=f"Audio Lab endpoints require --model audio_lab; this worker runs {_model_name}",
                )
            if not _loaded or _model_obj is None:
                return {"unloaded": True, "already_unloaded": True, "component": req.component}
            from audio_lab_loaders import unload
            try:
                return unload(_model_obj, req.component)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
        return await run_in_threadpool(_run)


@app.get("/audio_lab/state")
def audio_lab_state():
    state = _require_audio_lab()
    from audio_lab_loaders import current_state
    return current_state(state)


@app.post("/audio_lab/cancel")
def audio_lab_cancel():
    """Set the worker's cancel flag. Best-effort: in-flight diffusion steps
    can't be interrupted, but the flag is checked between fan-out candidates
    (in the gateway) and between CLAP scoring windows."""
    state = _require_audio_lab()
    from audio_lab_loaders import request_cancel
    return request_cancel(state)


@app.post("/audio_lab/cancel/clear")
def audio_lab_cancel_clear():
    state = _require_audio_lab()
    from audio_lab_loaders import clear_cancel
    clear_cancel(state)
    return {"cleared": True}


@app.post("/infer/audio_gen")
async def infer_audio_gen(req: _AudioLabGenRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import infer_audio_gen as _gen
            try:
                return _gen(state, req.model_dump())
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_gen failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/audio_score")
async def infer_audio_score(req: _AudioLabScoreRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import infer_audio_score as _score
            try:
                return _score(state, req.text, req.audio_base64, req.sample_rate)
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_score failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/audio_a2a")
async def infer_audio_a2a(req: _AudioLabA2ARequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import infer_audio_a2a as _a2a
            try:
                return _a2a(state, req.model_dump())
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_a2a failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/audio_inpaint")
async def infer_audio_inpaint(req: _AudioLabInpaintRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import infer_audio_inpaint as _inpaint
            try:
                return _inpaint(state, req.model_dump())
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_inpaint failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/audio_uncond")
async def infer_audio_uncond(req: _AudioLabUncondRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import infer_audio_uncond as _uncond
            try:
                return _uncond(state, req.model_dump())
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("audio_uncond failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/vae_encode")
async def infer_vae_encode(req: _AudioLabVAEEncodeRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import vae_encode as _enc
            try:
                return _enc(state, req.audio_base64, req.sample_rate)
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("vae_encode failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/vae_decode")
async def infer_vae_decode(req: _AudioLabVAEDecodeRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import vae_decode as _dec
            try:
                return _dec(state, req.latent_base64, req.shape)
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("vae_decode failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/infer/vae_reconstruct")
async def infer_vae_reconstruct(req: _AudioLabVAEEncodeRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_audio_lab()
            from audio_lab_loaders import vae_reconstruct as _rec
            try:
                return _rec(state, req.audio_base64, req.sample_rate)
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("vae_reconstruct failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


# ---------------------------------------------------------------------------
# ACE-Step endpoints
# Active only when this worker was launched with --model ace_step. _model_obj
# in that case is an ace_step_loaders._AceStepState. Each endpoint is a thin
# wrapper that asserts the worker is in ace_step mode and delegates.
# ---------------------------------------------------------------------------
class _AceStepLoadModelRequest(BaseModel):
    model_variant: str = Field(min_length=1, max_length=128)
    vae_variant: str | None = Field(default=None, max_length=128)
    bf16: bool = True
    cpu_offload: bool = False
    int8: bool = False
    torch_compile: bool = False


class _AceStepLoadLMRequest(BaseModel):
    lm_variant: str = Field(min_length=1, max_length=128)
    lm_device: str | None = Field(default=None, max_length=64)
    backend: str | None = Field(default=None, pattern="^(pt|vllm)$")


class _AceStepUnloadRequest(BaseModel):
    component: str = Field(default="all", pattern="^(model|lm|vae|all)$")


class _AceStepLoraAttachRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    multiplier: float = Field(default=1.0, ge=-2.0, le=2.0)
    adapter_file: str | None = Field(
        default=None,
        min_length=13,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*\.safetensors$",
    )


class _AceStepLoraDetachRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)


class _AceStepGenRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="before")
    @classmethod
    def _reject_generation_precision(cls, value):
        if isinstance(value, dict) and "bf16" in value:
            raise ValueError("ACE-Step precision is selected when loading the worker, not per request")
        return value

    prompt: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    lyrics: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS * 4)
    negative_prompt: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS)
    duration_s: float = Field(default=60.0, ge=1.0, le=240.0)
    steps: int | None = Field(default=None, ge=2, le=200)
    cfg_scale: float | None = Field(default=None, ge=0.0, le=20.0)
    guidance_interval: list[float] | None = Field(default=None, min_length=2, max_length=2)
    scheduler: str = Field(default="euler", pattern="^(euler|heun|dpmpp)$")
    shift: float | None = Field(default=None, ge=1.0, le=5.0)
    bpm: int | None = Field(default=None, ge=30, le=300)
    keyscale: str | None = Field(default=None, max_length=32)
    timesignature: str | None = Field(default=None, max_length=16)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    overlapped_decode: bool = True


class _AceStepA2ARequest(_AceStepGenRequest):
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    init_noise_level: float = Field(default=0.6, ge=0.0, le=1.0)


class _AceStepSimpleRequest(_AceStepGenRequest):
    prompt: str = Field(default="", max_length=INFER_MAX_TEXT_CHARS)
    query: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    instrumental: bool = False


class _AceStepRepaintRequest(_AceStepGenRequest):
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    mask_start_s: float = Field(ge=0.0, le=240.0)
    mask_end_s: float = Field(ge=0.0, le=240.0)

    @model_validator(mode="after")
    def _check_mask_order(self):
        if self.mask_end_s <= self.mask_start_s:
            raise ValueError(
                f"mask_end_s ({self.mask_end_s}) must be greater than mask_start_s ({self.mask_start_s})"
            )
        return self


class _AceStepEditRequest(_AceStepGenRequest):
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    edit_mode: str = Field(pattern="^(only_lyrics|remix)$")
    source_prompt: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS)
    source_lyrics: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS * 4)


class _AceStepExtendRequest(_AceStepGenRequest):
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    extend_mode: str = Field(pattern="^(prepend|append)$")
    extend_duration_s: float = Field(default=30.0, ge=1.0, le=300.0)


class _AceStepCoverRequest(_AceStepGenRequest):
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)


class _AceStepVocal2BGMRequest(BaseModel):
    prompt: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS)
    init_audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    init_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    duration_s: float | None = Field(default=None, ge=1.0, le=240.0)
    steps: int | None = Field(default=None, ge=2, le=200)
    cfg_scale: float | None = Field(default=None, ge=0.0, le=20.0)
    scheduler: str = Field(default="euler", pattern="^(euler|heun|dpmpp)$")
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)


class _AceStepAnalyzeRequest(BaseModel):
    audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    sample_rate: int | None = Field(default=None, ge=8000, le=192000)


class _AceStepTrainLoraRequest(BaseModel):
    adapter_name: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
    audio_base64: str = Field(min_length=8, max_length=ACE_STEP_MAX_BASE64_CHARS)
    sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    prompt: str = Field(min_length=1, max_length=INFER_MAX_TEXT_CHARS)
    lyrics: str | None = Field(default=None, max_length=INFER_MAX_TEXT_CHARS * 4)
    rank: int = Field(default=8, ge=2, le=64)
    alpha: int = Field(default=16, ge=1, le=128)
    steps: int = Field(default=100, ge=1, le=2000)
    learning_rate: float = Field(default=1e-4, ge=1e-6, le=1e-2)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


class _AceStepLooseRequest(BaseModel):
    model_config = ConfigDict(extra="allow")


class _MiniMaxMusic3LoadRequest(BaseModel):
    model_variant: str = Field(default="official-diffusers", max_length=128)
    bf16: bool = True
    cpu_offload: bool = True


class _MiniMaxMusic3GenerateRequest(BaseModel):
    job_id: str = Field(min_length=6, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    prompt: str = Field(min_length=1, max_length=MINIMAX_MUSIC3_MAX_TEXT_CHARS)
    lyrics: str = Field(min_length=1, max_length=MINIMAX_MUSIC3_MAX_TEXT_CHARS)
    duration_s: float = Field(default=60.0, ge=1.0, le=MINIMAX_MUSIC3_MAX_DURATION_S)
    seed: int = Field(default=0, ge=0, le=2**63 - 1)


def _require_minimax_music3() -> object:
    if _model_name != "minimax_music3":
        raise HTTPException(
            status_code=400,
            detail=(
                "MiniMax Music 3 endpoints require --model minimax_music3; "
                f"this worker runs {_model_name}"
            ),
        )
    if not _loaded or _model_obj is None:
        raise HTTPException(status_code=503, detail="MiniMax Music 3 worker not initialized")
    return _model_obj


@app.post("/minimax_music3/load_model")
async def minimax_music3_load_model(req: _MiniMaxMusic3LoadRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_minimax_music3()
            from minimax_music3_loaders import load_model
            try:
                return load_model(
                    state,
                    req.model_variant,
                    bf16=req.bf16,
                    cpu_offload=req.cpu_offload,
                )
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except (ValueError, FileNotFoundError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("minimax_music3 load failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.get("/minimax_music3/state")
def minimax_music3_state():
    from minimax_music3_loaders import current_state
    return current_state(_require_minimax_music3())


@app.post("/minimax_music3/unload")
async def minimax_music3_unload():
    async with _INFER_LOCK:
        def _run():
            if _model_name != "minimax_music3":
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "MiniMax Music 3 endpoints require --model minimax_music3; "
                        f"this worker runs {_model_name}"
                    ),
                )
            if not _loaded or _model_obj is None:
                return {"unloaded": True, "already_unloaded": True}
            from minimax_music3_loaders import unload
            return unload(_model_obj)
        return await run_in_threadpool(_run)


@app.post("/infer/minimax_music3_generate")
async def infer_minimax_music3_generate(req: _MiniMaxMusic3GenerateRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_minimax_music3()
            from minimax_music3_loaders import infer_generate
            try:
                return infer_generate(state, req.model_dump())
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except (ValueError, FileExistsError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("minimax_music3 generation failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


def _require_ace_step() -> object:
    """Pull the ace_step state out of _model_obj, or 503 if we're not in
    ace_step mode / nothing is initialized yet."""
    if _model_name != "ace_step":
        raise HTTPException(
            status_code=400,
            detail=f"ACE-Step endpoints require --model ace_step; this worker runs {_model_name}",
        )
    if not _loaded or _model_obj is None:
        raise HTTPException(status_code=503, detail="ACE-Step worker not initialized")
    return _model_obj


def _ace_call(fn_name: str, req_dict: dict, log_label: str):
    """Common dispatch: pull module function, run, translate exceptions."""
    state = _require_ace_step()
    import ace_step_loaders
    fn = getattr(ace_step_loaders, fn_name)
    try:
        return fn(state, req_dict)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (ValueError, FileNotFoundError, NotImplementedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("%s failed: %s", log_label, e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


async def _ace_call_locked(fn_name: str, req_dict: dict, log_label: str):
    async with _INFER_LOCK:
        return await run_in_threadpool(_ace_call, fn_name, req_dict, log_label)


@app.post("/ace_step/load_model")
async def ace_step_load_model(req: _AceStepLoadModelRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_ace_step()
            from ace_step_loaders import load_model
            try:
                return load_model(
                    state,
                    req.model_variant,
                    vae_variant=req.vae_variant,
                    bf16=req.bf16,
                    cpu_offload=req.cpu_offload,
                    int8=req.int8,
                    torch_compile=req.torch_compile,
                )
            except (ValueError, FileNotFoundError, NotImplementedError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("ace_step load_model failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/ace_step/load_lm")
async def ace_step_load_lm(req: _AceStepLoadLMRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_ace_step()
            from ace_step_loaders import load_lm
            try:
                return load_lm(state, req.lm_variant, lm_device=req.lm_device, backend=req.backend)
            except (ValueError, FileNotFoundError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("ace_step load_lm failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/ace_step/unload")
async def ace_step_unload(req: _AceStepUnloadRequest):
    async with _INFER_LOCK:
        def _run():
            if _model_name != "ace_step":
                raise HTTPException(
                    status_code=400,
                    detail=f"ACE-Step endpoints require --model ace_step; this worker runs {_model_name}",
                )
            if not _loaded or _model_obj is None:
                return {"unloaded": True, "already_unloaded": True, "component": req.component}
            from ace_step_loaders import unload
            return unload(_model_obj, req.component)
        return await run_in_threadpool(_run)


@app.get("/ace_step/state")
def ace_step_state():
    state = _require_ace_step()
    from ace_step_loaders import current_state
    return current_state(state)


@app.post("/ace_step/cancel")
def ace_step_cancel():
    """Set cancel flag. Best-effort: in-flight diffusion steps can't be
    interrupted, but the flag is checked between fan-out candidates and
    between CLAP scoring windows by the gateway."""
    state = _require_ace_step()
    from ace_step_loaders import request_cancel
    return request_cancel(state)


@app.post("/ace_step/cancel/clear")
def ace_step_cancel_clear():
    state = _require_ace_step()
    from ace_step_loaders import clear_cancel
    clear_cancel(state)
    return {"cleared": True}


@app.post("/ace_step/lora/attach")
async def ace_step_lora_attach(req: _AceStepLoraAttachRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_ace_step()
            from ace_step_loaders import attach_lora
            try:
                return attach_lora(state, req.name, req.multiplier, req.adapter_file)
            except (ValueError, FileNotFoundError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except RuntimeError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except Exception as e:
                logger.error("ace_step lora_attach failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.post("/ace_step/lora/detach")
async def ace_step_lora_detach(req: _AceStepLoraDetachRequest):
    async with _INFER_LOCK:
        def _run():
            state = _require_ace_step()
            from ace_step_loaders import detach_lora
            try:
                return detach_lora(state, req.name)
            except (ValueError, KeyError) as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("ace_step lora_detach failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


@app.get("/ace_step/lora/list")
def ace_step_lora_list():
    state = _require_ace_step()
    from ace_step_loaders import list_loras
    return list_loras(state)


@app.post("/infer/ace_generate")
async def infer_ace_generate(req: _AceStepGenRequest):
    return await _ace_call_locked("infer_generate", req.model_dump(), "ace_generate")


@app.post("/infer/ace_simple")
async def infer_ace_simple(req: _AceStepSimpleRequest):
    # Preserve omission so the planner can fill duration and musical metadata.
    return await _ace_call_locked("infer_simple", req.model_dump(exclude_unset=True, exclude_none=True), "ace_simple")


@app.post("/infer/ace_a2a")
async def infer_ace_a2a(req: _AceStepA2ARequest):
    return await _ace_call_locked("infer_a2a", req.model_dump(), "ace_a2a")


@app.post("/infer/ace_repaint")
async def infer_ace_repaint(req: _AceStepRepaintRequest):
    return await _ace_call_locked("infer_repaint", req.model_dump(), "ace_repaint")


@app.post("/infer/ace_edit")
async def infer_ace_edit(req: _AceStepEditRequest):
    return await _ace_call_locked("infer_edit", req.model_dump(), "ace_edit")


@app.post("/infer/ace_extend")
async def infer_ace_extend(req: _AceStepExtendRequest):
    return await _ace_call_locked("infer_extend", req.model_dump(), "ace_extend")


@app.post("/infer/ace_cover")
async def infer_ace_cover(req: _AceStepCoverRequest):
    return await _ace_call_locked("infer_cover", req.model_dump(), "ace_cover")


@app.post("/infer/ace_vocal2bgm")
async def infer_ace_vocal2bgm(req: _AceStepVocal2BGMRequest):
    return await _ace_call_locked("infer_vocal2bgm", req.model_dump(), "ace_vocal2bgm")


@app.post("/infer/ace_lyric2vocal")
async def infer_ace_lyric2vocal(req: _AceStepGenRequest):
    return await _ace_call_locked("infer_lyric2vocal", req.model_dump(), "ace_lyric2vocal")


@app.post("/infer/ace_text2samples")
async def infer_ace_text2samples(req: _AceStepGenRequest):
    return await _ace_call_locked("infer_text2samples", req.model_dump(), "ace_text2samples")


@app.post("/infer/ace_train_lora")
async def infer_ace_train_lora(req: _AceStepTrainLoraRequest):
    return await _ace_call_locked("infer_train_lora", req.model_dump(exclude_none=True), "ace_train_lora")


@app.post("/infer/ace_extract")
async def infer_ace_extract(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_extract", req.model_dump(exclude_none=True), "ace_extract")


@app.post("/infer/ace_lego")
async def infer_ace_lego(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_lego", req.model_dump(exclude_none=True), "ace_lego")


@app.post("/infer/ace_complete")
async def infer_ace_complete(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_complete", req.model_dump(exclude_none=True), "ace_complete")


@app.post("/infer/ace_create_sample")
async def infer_ace_create_sample(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_create_sample", req.model_dump(exclude_none=True), "ace_create_sample")


@app.post("/infer/ace_format_sample")
async def infer_ace_format_sample(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_format_sample", req.model_dump(exclude_none=True), "ace_format_sample")


@app.post("/infer/ace_understand")
async def infer_ace_understand(req: _AceStepLooseRequest):
    return await _ace_call_locked("infer_understand_music", req.model_dump(exclude_none=True), "ace_understand")


@app.post("/infer/ace_analyze")
async def infer_ace_analyze(req: _AceStepAnalyzeRequest):
    """BPM / key / loudness analysis. Doesn't require model load — uses librosa."""
    async with _INFER_LOCK:
        def _run():
            state = _require_ace_step()
            from ace_step_loaders import analyze_audio
            try:
                return analyze_audio(state, req.audio_base64, req.sample_rate)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error("ace_analyze failed: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail=str(e))
        return await run_in_threadpool(_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, choices=tuple(sorted(_LOADERS)))
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--precision", default=None)
    parser.add_argument("--variant", default=None,
                       help="Variant ID from OMNI_MODEL_VARIANTS")
    parser.add_argument("--variant-weights-dir", default=None,
                       help="Directory name under models/omni/ for this variant")
    parser.add_argument("--lora", default=None,
                       help="Absolute path to LoRA adapter directory")
    args = parser.parse_args()

    _model_name = args.model
    _device = args.device
    _precision = args.precision
    _variant_id = args.variant
    _variant_weights_dir = args.variant_weights_dir
    _lora_path = args.lora
    _placement_config = _worker_placement_from_env()

    _inject_venv(_model_name)

    logger.info("Worker starting: model=%s port=%d device=%s precision=%s variant=%s lora=%s placement=%s pool=%s",
                _model_name, args.port, _device,
                _precision or "auto",
                _variant_id or "default",
                os.path.basename(_lora_path) if _lora_path else "none",
                _placement_config.get("mode", "single"),
                _placement_config.get("gpu_pool", [_device]))

    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        _unload_model()
