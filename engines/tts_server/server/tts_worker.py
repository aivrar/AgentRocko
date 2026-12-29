"""
TTS Worker - A single-model inference server launched as a subprocess by the gateway.

Launched only by the Agent Rocko TTS engine on a private loopback port.

Each worker loads exactly ONE model and exposes:
  GET  /health  - Status, device, VRAM info
  POST /infer   - Generate audio from text (returns base64 numpy array + sample rate)
  POST /load    - (Re)load the model
  POST /unload  - Unload model from GPU, process stays alive
"""

# ruff: noqa: E402
# The private worker must inject its engine-local config path before importing
# sibling modules; later optional imports are intentionally feature-local.

import argparse
import base64
import gc
import contextlib
import functools
import hashlib
import io
import logging
import math
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from agent_rocko.runtime_limits import raise_nofile_limit
from agent_rocko.speech_effect_wait import SpeechGenerationLimitError
from agent_rocko.tts_placement import engine_parts
from agent_rocko.speech_worker_resources import (
    SpeechEffectDeferred, SpeechWorkerResources, model_memory_estimate,
)

if TYPE_CHECKING:
    import torch

# ---------------------------------------------------------------------------
# Bootstrap: inject config before anything else
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent.resolve()

# Ensure our project root is on sys.path so config, audio_profiles, etc. import
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import (
    MODELS_DIR, VOICE_DIR, OUTPUT_DIR, JOBS_DIR,
    PROJECTS_OUTPUT, MODEL_OVERRIDE_MAP, MODEL_VRAM_ESTIMATE_GB, setup_environment,
)
from model_content import (
    TtsRuntimeContentError,
    component_content_root,
    kokoro_voice_path,
    load_speecht5_speaker_bank,
    owned_model_file,
    require_observed_runtime_content,
    whisper_model_path,
)
from text_utils import validate_f5_reference_text
from reference_artifacts import (
    PreparedReferenceCache,
    ReferenceArtifactError,
    ReferenceVerificationCache,
)
from reference_audio import (
    VibeVoiceReferenceError,
    prepare_vibevoice_reference_audio,
)
from speech_adapters import (
    AdapterContext, get_adapter, get_asr_backend, placement_from_environment,
)

setup_environment()
_NOFILE_RESULT = raise_nofile_limit()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [worker] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)
logger.info("Agent Rocko worker file-descriptor limit: %s", _NOFILE_RESULT)


def _activate_ar_runtime(model: str) -> None:
    """Use AR's direct shared interpreter and its qualified inference wheels."""
    if sys.prefix != sys.base_prefix:
        raise RuntimeError("Agent Rocko TTS workers refuse venv execution")
    if MODEL_OVERRIDE_MAP.get(model) is not None:
        raise RuntimeError("per-model Python overrides are disabled by Agent Rocko")


# ---------------------------------------------------------------------------
# Worker state
# ---------------------------------------------------------------------------
_model_name: str = ""
_device: str = "cuda:0"
_precision: str | None = None  # "fp32", "fp16", "bf16", or None (auto)
_model_obj = None  # the loaded model object (varies per model)
_loaded: bool = False
_load_lock = threading.Lock()
_worker_use_lock = threading.RLock()
_resources: SpeechWorkerResources | None = None
_adapter = None  # SpeechAdapter for adapter-owned engines; None for legacy dispatch
_adapter_ctx: AdapterContext | None = None


def _serialized_worker(function):
    # Cache eviction/unload must not free a memory claim while another request
    # still uses the same model. The outer lock always precedes _load_lock.
    @functools.wraps(function)
    def call(*args, **kwargs):
        with _worker_use_lock:
            return function(*args, **kwargs)
    return call


def _allocated_model_load(function):
    @functools.wraps(function)
    def call(*args, **kwargs):
        with _worker_use_lock:
            require_observed_runtime_content(_model_name)
            scope = contextlib.nullcontext()
            if _resources is not None and not _loaded and _model_name != "whisper":
                ram, vram = model_memory_estimate(
                    _model_name, float(MODEL_VRAM_ESTIMATE_GB[_model_name]), precision=_precision)
                placement = placement_from_environment()
                if placement:
                    # Split placement: book each part on its own device; CPU
                    # parts become host RAM on top of the load staging peak.
                    by_device: dict[str, int] = {}
                    for part, spec in engine_parts(_model_name, _precision).items():
                        amount = math.ceil(spec["vram_gb"] * 1024**3)
                        target = placement.get(part, _device)
                        if target == "cpu":
                            ram += amount
                        else:
                            by_device[target] = by_device.get(target, 0) + amount
                    scope = _resources.loading("model", ram=ram, vram=sum(by_device.values()),
                                               vram_by_local_device=by_device)
                else:
                    scope = _resources.loading("model", ram=ram, vram=vram)
            with scope:
                return function(*args, **kwargs)
    return call


def _load_whisper_with_resources(size, loader):
    scope = contextlib.nullcontext()
    if _resources is not None:
        ram, vram = model_memory_estimate("whisper", 0, whisper_size=size)
        scope = _resources.loading("whisper:" + size, ram=ram, vram=vram)
    with scope:
        return loader()


def _release_model_resources(key=None):
    if _resources is None or _resources.failure:
        return
    # Dropped references move to retained ownership first. Allocator errors,
    # live references or unreleased fragments cannot silently free the claim.
    if key is None:
        _resources.released_all()
    else:
        _resources.released(key)
    gc.collect()
    try:
        import torch
        if _resources.gpu:
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
        # A current memory sample cannot prove another cached model's future
        # peak is free. Retired claims end only after exact worker/session stop.
    except (ImportError, RuntimeError, OSError, ValueError):
        logger.warning("Speech cache memory remains reserved until verified cleanup", exc_info=True)

_whisper_access_times: dict = {}  # {size: last_access_time} for LRU eviction
_vibevoice_reference_cache = ReferenceVerificationCache()
_vibevoice_prepared_reference_cache = PreparedReferenceCache()


# ============================================================
# Model loading
# ============================================================
def _resolve_precision(precision: str | None, device: str) -> "torch.dtype":
    """Resolve precision string to a torch dtype.

    Args:
        precision: "fp32", "fp16", "bf16", or None (auto).
        device: Target device string — auto uses fp16 on CUDA, fp32 on CPU.
    """
    import torch
    if precision == "fp16":
        return torch.float16
    if precision == "bf16":
        return torch.bfloat16
    if precision == "fp32":
        return torch.float32
    # Auto: fp16 on CUDA (saves VRAM), fp32 on CPU
    return torch.float16 if "cuda" in device else torch.float32


def _resolve_device(device_str: str) -> str:
    """Validate and return the device string."""
    import torch
    if device_str == "cpu":
        return "cpu"
    if not torch.cuda.is_available():
        logger.warning("CUDA not available in this venv's torch (%s), using CPU",
                       torch.__version__)
        return "cpu"
    if device_str.startswith("cuda:"):
        # Guard the parse: "cuda:" / "cuda:abc" would otherwise raise a bare
        # ValueError/IndexError and crash load_model with an opaque traceback.
        try:
            idx = int(device_str.split(":")[1])
        except (ValueError, IndexError):
            raise ValueError(f"Invalid CUDA device string {device_str!r}")
        if idx < torch.cuda.device_count():
            return device_str
        raise ValueError(
            f"Device {device_str} not found (have {torch.cuda.device_count()} GPUs)"
        )
    # Note: managed workers always receive cuda:0 (the physical GPU is selected
    # via CUDA_VISIBLE_DEVICES in worker_manager.py), so the index-bounds branch
    # above is effectively standalone-only.
    return "cuda:0"


@_allocated_model_load
def load_model() -> None:
    """Load the model onto the configured device."""
    global _model_obj, _loaded, _device, _adapter, _adapter_ctx

    # This is deliberately before torch import/device resolution. A direct or
    # compromised caller cannot turn a missing pack into a download, GPU probe,
    # or partial allocation by bypassing the gateway's identical preflight.
    require_observed_runtime_content(_model_name)

    if _loaded:
        logger.info("Model %s already loaded", _model_name)
        return

    # A failed unload retains its owner. Do not stack another model/thread on it.
    if _model_obj is not None:
        _teardown_model_obj()

    device = _resolve_device(_device)
    _device = device  # write back so health checks and inference use the actual device
    logger.info("Loading model %s on %s...", _model_name, device)
    start = time.time()

    adapter = get_adapter(_model_name)
    if adapter is not None:
        _adapter_ctx = _build_adapter_context(device)
        _adapter = adapter
        _model_obj = adapter.load(_adapter_ctx)

    elif _model_name == "xtts":
        from TTS.api import TTS
        xtts_dir = MODELS_DIR / "xtts-v2"
        _model_obj = TTS(
            model_path=str(xtts_dir / "model.pth"),
            config_path=str(xtts_dir / "config.json"),
            progress_bar=False,
            speakers_file_path=str(xtts_dir / "speakers_xtts.pth"),
        ).to(device)

    elif _model_name == "bark":
        from TTS.api import TTS
        import torch as _torch

        # Bark loads 3 checkpoints (text=5GB, coarse=3.7GB, fine=3.5GB).
        # Loading all to CPU simultaneously peaks at 20+ GB RAM, which can
        # OOM-kill the WSL2 process (default 50% system RAM ≈ 32 GB).
        # Fix: override load_bark_models to load each sub-model directly to
        # GPU and free the CPU copy before loading the next.
        target = _torch.device(device)
        dtype = _resolve_precision(_precision, device)
        def _streaming_load_bark_models(bark_self):
            from TTS.tts.layers.bark.model import GPT
            from TTS.tts.layers.bark.model_fine import FineGPT
            from TTS.tts.layers.bark.load_model import GPTConfig, FineGPTConfig

            for model_type in ("text", "coarse", "fine"):
                ckpt = bark_self.config.LOCAL_MODEL_PATHS[model_type]
                logger.info("Bark loading '%s' from %s", model_type, ckpt)

                # Memory-efficient loading: extract only the state dict and
                # model args from the checkpoint, then discard the rest
                # (optimizer state, training metadata).  Coqui's default
                # torch.load(weights_only=False) keeps everything in RAM.
                # SECURITY: weights_only=False uses pickle and executes
                # arbitrary code embedded in the checkpoint. weights_only=True is
                # NOT a drop-in here because we read checkpoint["model_args"]
                # (non-tensor metadata the restricted unpickler rejects).
                # Mitigation requires converting Bark weights to safetensors at
                # install time and/or pinning + hash-verifying the HF revision
                # (handled install-side). Do not change the load mechanism here.
                checkpoint = _torch.load(ckpt, map_location="cpu", weights_only=False)
                model_args = checkpoint["model_args"]
                if "input_vocab_size" not in model_args:
                    model_args["input_vocab_size"] = model_args.pop("vocab_size")
                    model_args["output_vocab_size"] = model_args["input_vocab_size"]

                if model_type == "fine":
                    conf = FineGPTConfig(**model_args)
                    bark_self.config.fine_config = conf
                    model = FineGPT(conf)
                else:
                    conf = GPTConfig(**model_args)
                    if model_type == "text":
                        bark_self.config.semantic_config = conf
                    else:
                        bark_self.config.coarse_config = conf
                    model = GPT(conf)

                state_dict = checkpoint["model"]
                del checkpoint  # free the bulk of the checkpoint RAM NOW
                gc.collect()

                # Strip prefix if present
                for k in list(state_dict.keys()):
                    if k.startswith("_orig_mod."):
                        state_dict[k[len("_orig_mod."):]] = state_dict.pop(k)

                model.load_state_dict(state_dict, strict=False)
                del state_dict
                gc.collect()

                model.eval()
                model = model.to(dtype=dtype, device=target)

                attr = "semantic_model" if model_type == "text" else f"{model_type}_model"
                setattr(bark_self, attr, model)
                del model
                gc.collect()
                if _torch.cuda.is_available():
                    _torch.cuda.empty_cache()
                logger.info("Bark '%s' -> %s (%s)", model_type, device, dtype)

        # Patch before constructing — TTS() calls load_bark_models internally
        from TTS.tts.models.bark import Bark
        Bark.load_bark_models = _streaming_load_bark_models

        bark_dir = MODELS_DIR / "coqui" / "tts" / (
            "tts_models--multilingual--multi-dataset--bark"
        )
        _model_obj = TTS(
            model_path=str(bark_dir),
            config_path=str(bark_dir / "config.json"),
            progress_bar=False,
        )
        # Sub-models are already on GPU via our patched loader.
        # Also move EnCodec to GPU (loaded to CPU during __init__).
        bark_model = _model_obj.synthesizer.tts_model
        if hasattr(bark_model, 'encodec') and bark_model.encodec is not None:
            bark_model.encodec = bark_model.encodec.to(target)
            logger.info("Bark EnCodec -> %s", device)
        _model_obj.synthesizer.device = str(target)

    elif _model_name == "fish":
        import torch as _torch
        from fish_speech.models.text2semantic.inference import launch_thread_safe_queue
        from fish_speech.models.dac.inference import load_model as _load_dac
        from fish_speech.inference_engine import TTSInferenceEngine

        fish_dir = MODELS_DIR / "fish-speech"
        fish_dtype = _resolve_precision(_precision, device)
        # Fish Speech prefers bfloat16 on CUDA when no explicit precision set
        if _precision is None and "cuda" in device:
            fish_dtype = _torch.bfloat16

        # DAC codec (current fish-speech API)
        codec_path = fish_dir / "codec.pth"
        if not codec_path.exists():
            # Fallback for older weight downloads
            legacy = fish_dir / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
            if legacy.exists():
                raise FileNotFoundError(
                    "Found legacy VQGAN checkpoint but not codec.pth. "
                    "Repair the AR-managed openaudio-s1-mini component."
                )
            raise FileNotFoundError(f"Codec checkpoint not found at {codec_path}")
        decoder_model = _load_dac(
            config_name="modded_dac_vq",
            checkpoint_path=str(codec_path),
            device=device,
        )
        _model_obj = TTSInferenceEngine(
            llama_queue=None,
            decoder_model=decoder_model,
            precision=fish_dtype,
            compile=False,
        )
        # Construct the codec/engine first. From this point the normal failure
        # cleanup owns every allocation; no fallible constructor follows the
        # model-thread launch. Launch itself propagates startup errors and joins.
        _model_obj.llama_queue = launch_thread_safe_queue(
            checkpoint_path=str(fish_dir),
            device=device,
            precision=fish_dtype,
            compile=False,
        )

    elif _model_name == "kokoro":
        from kokoro import KModel, KPipeline

        repo_id = "hexgrad/Kokoro-82M"
        kokoro_model = KModel(
            repo_id=repo_id,
            config=str(owned_model_file("kokoro/config.json")),
            model=str(owned_model_file("kokoro/kokoro-v1_0.pth")),
        ).to(device).eval()
        _model_obj = KPipeline(
            lang_code="a",
            repo_id=repo_id,
            model=kokoro_model,
            en_model=str(owned_model_file("kokoro-en/config.cfg").parent),
        )

    elif _model_name == "chatterbox":
        from chatterbox import ChatterboxTTS
        chatterbox_dir = MODELS_DIR / "chatterbox"
        required = (
            "ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors",
            "tokenizer.json", "conds.pt",
        )
        missing = [name for name in required if not (chatterbox_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(
                "Chatterbox English assets are missing: " + ", ".join(missing)
            )
        _model_obj = ChatterboxTTS.from_local(chatterbox_dir, device=device)

    elif _model_name == "f5":
        # Block torchcodec - it tries to load FFmpeg shared DLLs that
        # aren't available in our static ffmpeg build. Make importlib
        # unable to find it so transformers falls back to soundfile.
        import importlib.util
        _orig_find_spec = importlib.util.find_spec
        def _patched_find_spec(name, *a, **kw):
            if name == "torchcodec":
                return None
            return _orig_find_spec(name, *a, **kw)
        importlib.util.find_spec = _patched_find_spec
        try:
            from f5_tts.api import F5TTS
            checkpoint = owned_model_file("f5-tts/F5TTS_v1_Base/model_1250000.safetensors")
            vocab = owned_model_file("f5-tts/F5TTS_v1_Base/vocab.txt")
            vocoder_config = owned_model_file("f5-vocos/config.yaml")
            owned_model_file("f5-vocos/pytorch_model.bin")
            _model_obj = F5TTS(
                model="F5TTS_v1_Base",
                ckpt_file=str(checkpoint),
                vocab_file=str(vocab),
                vocoder_local_path=str(vocoder_config.parent),
                device=device,
                hf_cache_dir=str(MODELS_DIR / "hub"),
            )
        finally:
            importlib.util.find_spec = _orig_find_spec

    elif _model_name == "dia":
        from dia.model import Dia
        import torch as _torch
        dia_dir = MODELS_DIR / "dia"
        if not (dia_dir / "config.json").is_file():
            raise FileNotFoundError(
                "Dia's local checkpoint is missing; repair tts.dia."
            )
        _dia_dtype = ({"fp16": "float16", "bf16": "bfloat16", "fp32": "float32"}[_precision]
                      if _precision is not None else "bfloat16" if "cuda" in device else "float32")
        checkpoint = dia_dir / "dia-v1.pth"
        if not checkpoint.is_file():
            raise FileNotFoundError(
                "Dia's selected local checkpoint is missing. "
                "Repair the qualified tts.dia component."
            )
        _model_obj = Dia.from_local(
            str(dia_dir / "config.json"),
            str(checkpoint),
            compute_dtype=_dia_dtype,
            device=_torch.device(device),
            load_dac=False,
        )
        import dac as _dac
        dac_path = MODELS_DIR / "dia-dac" / "weights_44khz_8kbps_0.0.1.pth"
        if not dac_path.is_file():
            raise FileNotFoundError(
                "Dia's local DAC decoder is missing; repair tts.dia."
            )
        _model_obj.dac_model = _dac.DAC.load(str(dac_path)).to(device).eval()
        _model_obj.load_dac = True

    elif _model_name == "qwen":
        from transformers import (
            Qwen2_5OmniForConditionalGeneration,
            Qwen2_5OmniProcessor,
        )
        import torch
        # Prefer local snapshot — passing the HF repo ID triggers a hub re-fetch
        # at "Fetching N files" that hangs for 10+ min even when all weights
        # are local (HF Hub safety re-validation against latest revision).
        local_qwen = MODELS_DIR / "qwen-omni"
        if not (local_qwen / "config.json").is_file():
            raise FileNotFoundError(
                "Qwen Omni's local checkpoint is missing. "
                "Repair the qualified tts.qwen component."
            )
        model_id = str(local_qwen)
        # Qwen ships its two built-in speaker embeddings in a tiny PyTorch
        # archive while the actual model weights are safetensors.  Transformers
        # 5.x rejects every torch.load call on Torch < 2.6 because of
        # CVE-2025-32434, even with weights_only=True.  Do not weaken that guard
        # globally: replace only this model class' speaker loader, require the
        # exact file from our pinned HF revision, and verify its digest before
        # allowing the restricted load.
        spk_path = (local_qwen / "spk_dict.pt").resolve()
        expected_spk_sha256 = (
            "6a05609b28f5d42b7b748f0f07592545"
            "c8f1f6885b9ae8fff64baf56e86b2a18"
        )
        if not spk_path.is_file():
            raise FileNotFoundError(
                "Qwen Omni's pinned speaker map is missing. "
                "Repair the qualified tts.qwen component."
            )

        def _load_pinned_qwen_speakers(self, path):
            resolved = Path(path).resolve()
            if resolved != spk_path:
                raise ValueError(f"Refusing unpinned Qwen speaker map: {resolved}")
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
            if digest != expected_spk_sha256:
                raise ValueError(
                    "Qwen speaker-map integrity check failed; repair tts.qwen"
                )
            speaker_data = torch.load(
                resolved, map_location="cpu", weights_only=True
            )
            if not isinstance(speaker_data, dict):
                raise ValueError("Qwen speaker map is not a dictionary")
            self.speaker_map.update(speaker_data)
            logger.info(
                "Loaded pinned Qwen speakers: %s", sorted(self.speaker_map)
            )

        Qwen2_5OmniForConditionalGeneration.load_speakers = (
            _load_pinned_qwen_speakers
        )
        # Use local snapshot to avoid HF Hub re-fetch hang ("Fetching N files").
        # Honor checkpoint's native BF16 (FP16 cast overflows some weights).
        # KNOWN ISSUE under WSL2: bulk .to(device) on qwen-omni's deep
        # multimodal nn.Module tree triggers "CUDA driver error: unknown error"
        # at _load_state_dict_into_meta_model. device_map={"": device} loads
        # weights directly on GPU as they're read from disk, avoiding the
        # CPU→GPU bulk move at the end.
        free_mb = 0
        if device != "cpu" and torch.cuda.is_available():
            try:
                free_bytes, _total_bytes = torch.cuda.mem_get_info()
                free_mb = int(free_bytes // (1024 * 1024))
            except Exception:
                free_mb = 0
        dtype = torch.bfloat16 if device != "cpu" else torch.float32
        is_prequant = any(tok in str(model_id).lower() for tok in ("awq", "gptq", "int4", "int8"))
        load_kwargs = {
            "torch_dtype": dtype,
            "device_map": {"": device} if device != "cpu" else None,
            "low_cpu_mem_usage": True,
            "attn_implementation": "eager",
        }
        if not is_prequant and device != "cpu" and free_mb > 0 and free_mb < 28000:
            logger.info("Qwen Omni TTS bf16 headroom is low (%dMB free); using int4 quantization", free_mb)
            from transformers import BitsAndBytesConfig
            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=dtype,
                bnb_4bit_quant_type="nf4",
            )
            load_kwargs["device_map"] = "auto"

        qwen_model = Qwen2_5OmniForConditionalGeneration.from_pretrained(
            model_id,
            local_files_only=True,
            **load_kwargs,
        )
        processor = Qwen2_5OmniProcessor.from_pretrained(
            model_id, local_files_only=True
        )
        _model_obj = (qwen_model, processor)

    elif _model_name == "vibevoice":
        import torch
        from vibevoice.modular.modeling_vibevoice_inference import (
            VibeVoiceForConditionalGenerationInference,
        )
        from vibevoice.processor.vibevoice_processor import VibeVoiceProcessor
        weights_dir = MODELS_DIR / "vibevoice"
        if not (weights_dir / "config.json").is_file():
            raise FileNotFoundError(
                "VibeVoice's local checkpoint is missing. "
                "Repair the qualified tts.vibevoice component."
            )
        model_id = str(weights_dir)
        vv_processor = VibeVoiceProcessor.from_pretrained(
            model_id, local_files_only=True,
            language_model_pretrained_name=str(MODELS_DIR / "vibevoice-qwen-tokenizer"),
        )
        vv_model = VibeVoiceForConditionalGenerationInference.from_pretrained(
            model_id,
            dtype=(torch.bfloat16 if _precision is None and device != "cpu"
                   else _resolve_precision(_precision, device)),
            device_map=device,
            attn_implementation="sdpa",
            local_files_only=True,
        )
        vv_model.eval()
        vv_model.set_ddpm_inference_steps(num_steps=10)
        _model_obj = (vv_model, vv_processor)

    elif _model_name == "higgs":
        import json
        import torch
        from transformers import (
            AutoTokenizer, DacFeatureExtractor, HiggsAudioV2ForConditionalGeneration,
            HiggsAudioV2Processor, HiggsAudioV2TokenizerModel,
        )
        local_higgs = MODELS_DIR / "higgs-audio"
        local_codec = MODELS_DIR / "higgs-audio-tokenizer"
        processor_config = json.loads(owned_model_file("higgs-audio/processor_config.json").read_text())
        tokenizer = AutoTokenizer.from_pretrained(str(local_higgs), local_files_only=True)
        # Construct explicitly: AutoProcessor would follow the repository ID
        # embedded in processor_config instead of AR's managed codec directory.
        codec = HiggsAudioV2TokenizerModel.from_pretrained(
            str(local_codec), local_files_only=True, device_map={"": device}, dtype=torch.float32,
        )
        processor = HiggsAudioV2Processor(
            tokenizer=tokenizer,
            feature_extractor=DacFeatureExtractor.from_dict(processor_config["feature_extractor"]),
            audio_tokenizer=codec,
            chat_template=owned_model_file("higgs-audio/chat_template.jinja").read_text(),
            **{name: processor_config[name] for name in (
                "audio_bos_token", "audio_delay_token", "audio_eos_token", "audio_token",
                "audio_stream_bos_id", "audio_stream_eos_id")},
        )
        dtype = (torch.bfloat16 if _precision is None and "cuda" in device
                 else _resolve_precision(_precision, device))
        model = HiggsAudioV2ForConditionalGeneration.from_pretrained(
            str(local_higgs), local_files_only=True, device_map={"": device},
            dtype=dtype, attn_implementation="sdpa", use_text_head=False,
        ).eval()
        _model_obj = (model, processor)

    elif _model_name == "speecht5":
        from transformers import SpeechT5Processor, SpeechT5ForTextToSpeech, SpeechT5HifiGan
        local_model = MODELS_DIR / "speecht5"
        local_vocoder = MODELS_DIR / "speecht5-hifigan"
        # Validate/map speaker content before allocating any model tensors.
        xvectors = load_speecht5_speaker_bank(models_root=MODELS_DIR)
        processor = SpeechT5Processor.from_pretrained(
            str(local_model), local_files_only=True
        )
        model = SpeechT5ForTextToSpeech.from_pretrained(
            str(local_model), local_files_only=True
        ).to(device)
        vocoder = SpeechT5HifiGan.from_pretrained(
            str(local_vocoder), local_files_only=True
        ).to(device)
        _model_obj = (model, processor, vocoder, xvectors)

    elif _model_name == "parler":
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer
        parler_dir = MODELS_DIR / "parler-tts"
        desc_tokenizer_dir = MODELS_DIR / "parler-desc-tokenizer"
        dtype = _resolve_precision(_precision, device)
        load_kwargs = {}
        if "cuda" in device:
            load_kwargs.update({
                "torch_dtype": dtype,
                "low_cpu_mem_usage": True,
            })
        model = ParlerTTSForConditionalGeneration.from_pretrained(
            str(parler_dir), local_files_only=True, **load_kwargs
        ).to(device=device, dtype=dtype)
        tokenizer = AutoTokenizer.from_pretrained(
            str(parler_dir), local_files_only=True
        )
        desc_tokenizer = AutoTokenizer.from_pretrained(
            str(desc_tokenizer_dir), local_files_only=True
        )
        _model_obj = (model, tokenizer, desc_tokenizer)

    elif _model_name == "outetts":
        import torch
        import outetts
        model_dir = MODELS_DIR / "outetts-1.0-0.6b"
        dac_path = MODELS_DIR / "outetts-dac" / "weights_24khz_1.5kbps_v1.0.pth"
        if not (model_dir / "model.safetensors").is_file() or not dac_path.is_file():
            raise FileNotFoundError(
                "OuteTTS's pinned local model or DAC is missing. "
                "Repair the qualified tts.outetts component."
            )
        dtype = (_resolve_precision(_precision, device) if _precision is not None else
                 torch.bfloat16 if device != "cpu" and torch.cuda.is_bf16_supported() else
                 torch.float16 if device != "cpu" else torch.float32)
        interface = outetts.Interface(
            config=outetts.ModelConfig(
                model_path=str(model_dir),
                tokenizer_path=str(model_dir),
                interface_version=outetts.InterfaceVersion.V3,
                backend=outetts.Backend.HF,
                device=device,
                dtype=dtype,
                audio_codec_path=str(dac_path),
                max_seq_length=4096,
                additional_model_config={
                    "local_files_only": True,
                    "low_cpu_mem_usage": True,
                    "attn_implementation": "sdpa",
                },
            )
        )
        _model_obj = interface

    elif _model_name == "vits":
        from TTS.api import TTS
        vits_dir = (
            MODELS_DIR / "coqui" / "tts" / "tts_models--en--ljspeech--vits"
        )
        _model_obj = TTS(
            model_path=str(vits_dir / "model_file.pth"),
            config_path=str(vits_dir / "config.json"),
            progress_bar=False,
        ).to(device)

    elif _model_name == "edge":
        # Edge-TTS is cloud-based — no local model to load
        __import__("edge_tts")  # verify the package is installed
        _model_obj = True  # placeholder — inference calls the cloud API

    elif _model_name == "voxcpm2":
        from voxcpm import VoxCPM
        weights_dir = MODELS_DIR / "voxcpm2"
        if not (weights_dir / "config.json").is_file():
            raise FileNotFoundError(
                "VoxCPM2's local checkpoint is missing. "
                "Repair the qualified tts.voxcpm2 component."
            )
        _model_obj = VoxCPM.from_pretrained(
            str(weights_dir),
            load_denoiser=False,
            local_files_only=True,
            # torch.compile plus the package's dummy warm-up creates a large
            # one-off JIT cache and CPU spike. Eager inference is portable and
            # keeps cold loads bounded for this shared workstation.
            optimize=False,
            device=device,
        )

    elif _model_name == "csm":
        from transformers import CsmForConditionalGeneration, AutoProcessor
        weights_dir = MODELS_DIR / "csm-1b"
        if not (weights_dir / "config.json").is_file():
            raise FileNotFoundError(
                "CSM's local checkpoint is missing. "
                "Repair the qualified tts.csm component."
            )
        model_id = str(weights_dir)
        dtype = _resolve_precision(_precision, device)
        processor = AutoProcessor.from_pretrained(
            model_id, local_files_only=True
        )
        model = CsmForConditionalGeneration.from_pretrained(
            model_id, dtype=dtype, device_map=device,
            low_cpu_mem_usage=True, local_files_only=True,
        )
        _model_obj = (model.eval(), processor)

    elif _model_name == "orpheus":
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from snac import SNAC
        weights_dir = MODELS_DIR / "orpheus-3b"
        snac_dir = MODELS_DIR / "snac-24khz"
        if not (weights_dir / "config.json").is_file() or not snac_dir.is_dir():
            raise FileNotFoundError(
                "Orpheus's local checkpoint or SNAC decoder is missing. "
                "Repair the qualified tts.orpheus component."
            )
        model_id = str(weights_dir)
        snac_id = str(snac_dir)
        dtype = _resolve_precision(_precision, device)
        tokenizer = AutoTokenizer.from_pretrained(
            model_id, local_files_only=True
        )
        model = AutoModelForCausalLM.from_pretrained(
            model_id, dtype=dtype, device_map=device,
            low_cpu_mem_usage=True, local_files_only=True,
        )
        snac_model = SNAC.from_pretrained(
            snac_id, local_files_only=True
        ).to(device).eval()
        _model_obj = (model.eval(), tokenizer, snac_model)

    elif _model_name == "voxtral":
        # FlashInfer's sampler path JIT-builds CUDA extensions with nvcc.
        # This WSL runtime ships CUDA runtime libraries but not /usr/local/cuda,
        # so use vLLM's PyTorch-native sampler path for Voxtral.
        os.environ.setdefault("VLLM_USE_FLASHINFER_SAMPLER", "0")
        from mistral_common.tokens.tokenizers.mistral import MistralTokenizer
        from vllm_omni.entrypoints.omni import Omni
        import torch
        from agent_rocko.speech_worker_resources import voxtral_stage_memory_utilizations

        weights_dir = MODELS_DIR / "voxtral-4b-tts"
        model_path = str(weights_dir)
        tokenizer = MistralTokenizer.from_file(str(weights_dir / "tekken.json"))
        # Map our precision strings to vLLM dtype names; "auto" reads from safetensors.
        _vllm_dtype = {"fp32": "float32", "fp16": "float16", "bf16": "bfloat16"}.get(
            _precision, "auto"
        )
        _, admitted_vram = model_memory_estimate(
            _model_name, float(MODEL_VRAM_ESTIMATE_GB[_model_name]), precision=_precision
        )
        memory_limits = voxtral_stage_memory_utilizations(
            int(torch.cuda.get_device_properties(device).total_memory), admitted_vram
        )
        logger.info("Voxtral stage GPU memory limits: %s", memory_limits)
        omni = Omni(
            model=model_path,
            dtype=_vllm_dtype,
            enforce_eager=True,
            # This private worker executes one speech request at a time. Apply
            # to both stages instead of reserving the upstream 32-request pool.
            max_num_seqs=1,
            **memory_limits,
        )
        _model_obj = (omni, tokenizer)

    elif _model_name == "whisper":
        __import__("whisper")  # verify the package is installed
        # For whisper worker, model_obj is a dict of loaded sizes
        _model_obj = {}

    else:
        raise ValueError(f"Unknown model: {_model_name}")

    _loaded = True
    elapsed = time.time() - start
    logger.info("Model %s loaded in %.1fs", _model_name, elapsed)

    # Dia needs warmup inferences to produce coherent speech.
    # First 1-2 inferences after cold load produce garbage (hum/drone).
    if _model_name == "dia":
        _warmup_dia()


def _build_adapter_context(device: str) -> AdapterContext:
    placement = placement_from_environment()
    for part, part_device in placement.items():
        if part_device != "cpu":
            _resolve_device(part_device)  # reject devices this worker cannot see
    return AdapterContext(
        model=_model_name,
        device=device,
        precision=_precision,
        models_dir=MODELS_DIR,
        logger=logger,
        resolve_dtype=_resolve_precision,
        resolve_reference_audio=_resolve_reference_audio_path,
        trim_reference_audio=_trim_ref_audio_path,
        placement=placement,
        cpu_threads=max(1, min(64, int(os.environ.get('OMP_NUM_THREADS', '1')))),
    )


def _warmup_dia():
    """Run a warmup inference on Dia to prime CUDA kernels."""
    import numpy as np
    warmup_text = "[S1] Warmup inference, please discard this audio."
    try:
        t0 = time.time()
        data, sr = _infer_dia(warmup_text, {"max_new_tokens": 512})
        rms = float(np.sqrt(np.mean(data**2)))
        rms_db = 20 * np.log10(rms) if rms > 1e-10 else -100
        logger.info("Dia warmup: %.1fs, rms=%.1fdB", time.time() - t0, rms_db)
    except Exception as e:
        logger.warning("Dia warmup failed (expected): %s", e)


def _teardown_model_obj() -> None:
    """Release the (possibly partially-constructed) model and free VRAM.

    Caller MUST already hold _load_lock. Used both by unload_model() and by the
    load-failure paths so a partial/failed load cannot strand GPU tensors in a
    surviving worker (they would otherwise be referenced only by half-built
    locals/_model_obj and never freed, so a later /load stacks a second copy on
    top of the leaked first and accelerates OOM).
    """
    global _model_obj, _chatterbox_vc_obj, _loaded

    # Model-specific cleanup before releasing reference
    if _adapter is not None and _model_obj is not None:
        # Retain the owner if adapter teardown fails so cleanup can be retried.
        _loaded = False
        _adapter.teardown(_adapter_ctx, _model_obj)
    elif _model_name == "fish" and _model_obj is not None:
        _loaded = False
        if getattr(_model_obj, 'llama_queue', None) is not None:
            # The qualified Fish queue joins its model-owning thread. A timeout
            # must remain visible, with the owner retained for cleanup/retry;
            # gc/empty_cache cannot release tensors still owned by a live thread.
            _model_obj.llama_queue.close()
            _model_obj.llama_queue = None
    elif _model_name == "voxtral" and _model_obj is not None:
        # Retain the owner if shutdown fails so cleanup can be retried and a
        # replacement cannot silently stack another GPU allocation.
        _loaded = False
        omni, _ = _model_obj
        omni.shutdown()
    _model_obj = None
    _chatterbox_vc_obj = None
    if _model_name == "whisper":
        _whisper_access_times.clear()  # unload clears LRU timestamps (donor F041)
    _loaded = False
    _vibevoice_reference_cache.clear()
    _vibevoice_prepared_reference_cache.clear()

    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except (ImportError, RuntimeError):
        pass


@_serialized_worker
def unload_model() -> None:
    """Unload the model from GPU and free memory."""
    global _model_obj, _loaded

    with _load_lock:
        # Gate on _model_obj (not _loaded) so an explicit /unload after a
        # partial/failed load can still reclaim stranded GPU tensors.
        if not _loaded and _model_obj is None:
            _release_model_resources()
            return

        logger.info("Unloading model %s...", _model_name)
        _teardown_model_obj()
        _release_model_resources()

    logger.info("Model %s unloaded", _model_name)


# ============================================================
# Inference functions (moved from tts_api_server.py)
# ============================================================
@_serialized_worker
def infer(text: str, params: dict) -> tuple:
    """Run model-specific inference. Returns (numpy_array, sample_rate).

    For Bark, params may contain 'history_prompt' and the response will
    include updated history in a separate field.
    """
    if not _loaded or _model_obj is None:
        raise RuntimeError(f"Model {_model_name} is not loaded")

    if _resources is not None:
        _resources.before_effect()
    if _adapter is not None:
        return _adapter.infer(_adapter_ctx, _model_obj, text, params)
    handler = _infer_dispatch().get(_model_name)
    if handler is None:
        raise ValueError(f"Inference not implemented for: {_model_name}")
    return handler(text, params)


_INFER_DISPATCH: dict | None = None


def _infer_dispatch() -> dict:
    """Lazily build (once) the model-name -> infer-handler dispatch table.

    Built lazily because the _infer_<model> functions are defined later in the
    module than infer(). Behavior is identical to the previous if/elif chain:
    an unknown model maps to None and infer() raises the same ValueError.
    """
    global _INFER_DISPATCH
    if _INFER_DISPATCH is None:
        _INFER_DISPATCH = {
            "xtts": _infer_xtts,
            "fish": _infer_fish,
            "kokoro": _infer_kokoro,
            "bark": _infer_bark,
            "chatterbox": _infer_chatterbox,
            "f5": _infer_f5,
            "dia": _infer_dia,
            "qwen": _infer_qwen,
            "vibevoice": _infer_vibevoice,
            "higgs": _infer_higgs,
            "speecht5": _infer_speecht5,
            "parler": _infer_parler,
            "outetts": _infer_outetts,
            "vits": _infer_vits,
            "edge": _infer_edge,
            "voxtral": _infer_voxtral,
            "voxcpm2": _infer_voxcpm2,
            "csm": _infer_csm,
            "orpheus": _infer_orpheus,
        }
    return _INFER_DISPATCH


_REFERENCE_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}


# Shared path-containment primitive.
from pathsafe import is_within as _path_is_relative_to


def _resolve_reference_audio_path(value: str) -> str | None:
    """Resolve saved/temp reference audio while rejecting arbitrary paths."""
    if not value or "\x00" in value:
        return None

    candidates = []
    try:
        candidates.append(VOICE_DIR / value)
    except (OSError, ValueError):
        pass
    try:
        candidates.append(Path(value).expanduser())
    except (OSError, ValueError):
        pass

    allowed_roots = (VOICE_DIR.resolve(), OUTPUT_DIR.resolve(), PROJECTS_OUTPUT.resolve())
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except (OSError, ValueError):
            continue
        if not resolved.exists() or resolved.suffix.lower() not in _REFERENCE_AUDIO_EXTS:
            continue
        if any(resolved == root or _path_is_relative_to(resolved, root)
               for root in allowed_roots):
            return str(resolved)
    return None


def _infer_xtts(text: str, params: dict) -> tuple:
    import numpy as np
    voice = params.get("voice") or ""
    mode = params.get("mode") or "cloned"

    speaker_param = {}
    _tmp_ref = None  # temp file path to clean up (set when ref audio is trimmed)
    if voice:
        ref_path = _resolve_reference_audio_path(voice)
        if mode == "cloned" and ref_path:
            ref, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            speaker_param["speaker_wav"] = ref
            if was_trimmed:
                _tmp_ref = ref
        else:
            speaker_param["speaker"] = voice
    else:
        builtin_speakers = getattr(_model_obj, "speakers", None) or []
        if builtin_speakers:
            speaker_param["speaker"] = builtin_speakers[0]

    try:
        tts_kwargs = {
            "text": text,
            "language": params.get("language") or "en",
            "temperature": float(0.65 if params.get("temperature") is None else params["temperature"]),
            "repetition_penalty": float(2.0 if params.get("repetition_penalty") is None else params["repetition_penalty"]),
            "split_sentences": False,
            **speaker_param,
        }
        top_k = params.get("top_k")
        top_p = params.get("top_p")
        if top_k is not None:
            tts_kwargs["top_k"] = int(top_k)
        if top_p is not None:
            tts_kwargs["top_p"] = float(top_p)
        wav = _model_obj.tts(**tts_kwargs)
        data = np.array(wav, dtype=np.float32)
        sr = _model_obj.synthesizer.output_sample_rate
        return data, sr
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _read_and_trim_ref_audio(path: str, max_seconds: float = 30.0) -> bytes:
    """Read a reference audio file, trimming to max_seconds if too long.

    Fish Speech recommends 10-30s of reference audio.  Longer clips can
    degrade quality or cause OOM.  Returns WAV bytes.
    """
    import soundfile as sf

    from audio_io import read_audio
    data, sr = read_audio(path, max_seconds=max_seconds)
    duration = len(data) / sr
    if duration > max_seconds:
        logger.info("Trimming reference audio from %.1fs to %.1fs", duration, max_seconds)
        data = data[: int(sr * max_seconds)]
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV")
    return buf.getvalue()


def _trim_ref_audio_path(path: str, max_seconds: float = 30.0) -> tuple[str, bool]:
    """Trim reference audio file if too long. Returns (path, was_trimmed).

    If trimming is needed, the returned path is a temp file the caller must delete.
    If no trimming needed, returns the original path unchanged.
    """
    import tempfile

    # Reserve a unique name in AR's owned TMPDIR, then let the bounded audio
    # preparer create it atomically only when metadata proves trimming is needed.
    descriptor, destination = tempfile.mkstemp(
        prefix=".tts-reference-", suffix=".wav", dir=tempfile.gettempdir()
    )
    os.close(descriptor)
    os.unlink(destination)
    try:
        prepared, was_trimmed = prepare_vibevoice_reference_audio(
            Path(path), Path(destination), max_seconds=max_seconds
        )
    except BaseException:
        try:
            os.unlink(destination)
        except OSError:
            pass
        raise
    return str(prepared), was_trimmed


def _infer_fish(text: str, params: dict) -> tuple:
    import numpy as np
    from fish_speech.utils.schema import ServeTTSRequest, ServeReferenceAudio

    engine = _model_obj

    top_p = float(0.8 if params.get("top_p") is None else params["top_p"])
    temperature = float(0.8 if params.get("temperature") is None else params["temperature"])
    repetition_penalty = float(1.1 if params.get("repetition_penalty") is None else params["repetition_penalty"])
    # Fish Speech requires 0 < repetition_penalty < 2 (strict);
    # gateway default is 2.0 (for XTTS), so clamp to Fish's safe range
    if repetition_penalty >= 2.0:
        repetition_penalty = 1.1
    # chunk_length and max_new_tokens are NOT user-controllable. The text
    # splitter (chunk_text_for_model) sizes each chunk for fish (≤250 chars),
    # so chunk_length=250 here just disables fish-speech's internal re-chunking.
    chunk_length = 250
    # Fish-speech has poor EOS calibration on short text — without bounding,
    # it generates the full 1024 tokens (~80s of audio for 3s of text) because
    # each VQ token decodes to ~0.08s. Cap proportional to chunk char count
    # (~2.5 tokens/char + 60 token tail) so the model has prosody headroom
    # but can't run away.
    max_new_tokens = max(120, min(1024, int(len(text) * 2.5) + 60))
    seed = int(0 if params.get("seed") is None else params["seed"]) or None  # 0 = random

    # Handle reference audio (optional voice cloning)
    references = []
    voice = params.get("voice") or params.get("reference_audio") or ""
    if voice:
        ref_path = _resolve_reference_audio_path(voice)
        if ref_path:
            audio_bytes = _read_and_trim_ref_audio(ref_path, max_seconds=30.0)
            ref_text = params.get("reference_text") or ""
            references.append(ServeReferenceAudio(audio=audio_bytes, text=ref_text))

    req = ServeTTSRequest(
        text=text,
        chunk_length=chunk_length,
        format="wav",
        references=references,
        top_p=top_p,
        temperature=temperature,
        repetition_penalty=repetition_penalty,
        max_new_tokens=max_new_tokens,
        seed=seed,
    )

    audio_segments = []
    sample_rate = None
    for result in engine.inference(req):
        if result.code == "final" and result.audio:
            rate, audio_data = result.audio
            if rate <= 0 or (sample_rate is not None and rate != sample_rate):
                raise RuntimeError("Fish Speech returned inconsistent audio sample rates")
            sample_rate = rate
            audio_segments.append(audio_data)
        elif result.code == "error" and result.error:
            raise result.error

    if not audio_segments:
        raise RuntimeError("Fish Speech returned no audio")

    data = np.concatenate(audio_segments, axis=0).astype(np.float32)
    return data, sample_rate


def _infer_kokoro(text: str, params: dict) -> tuple:
    import numpy as np
    from kokoro import KPipeline
    global _model_obj
    voice = params.get("voice") or "af_heart"

    # Derive lang_code from voice prefix (a=US, b=UK, j=JP, z=ZH, e=ES, f=FR, h=HI, i=IT, p=PT)
    lang_code = voice[0] if voice and voice[0] in "abjzefhip" else "a"

    # A symbolic voice ID is resolved to an owned .pt path. Passing a bare
    # voice name makes KPipeline.load_single_voice consult Hugging Face.
    voice_path = str(kokoro_voice_path(voice))
    pipeline = _model_obj
    if pipeline.lang_code != lang_code:
        # Languages have different phonemizers, not different speech models.
        # Retain only the current pipeline; reuse the one model allocation.
        pipeline = KPipeline(
            lang_code=lang_code, repo_id=pipeline.repo_id, model=pipeline.model,
            en_model=(str(owned_model_file("kokoro-en/config.cfg").parent)
                      if lang_code in "ab" else None),
        )
        _model_obj = pipeline
    # Speed is applied once by the gateway's shared audio post-processing.
    gen = pipeline(text, voice=voice_path)
    audio_segments = [audio for _, _, audio in gen]

    if not audio_segments:
        raise RuntimeError("Kokoro returned no audio segments")

    raw_audio = np.concatenate(audio_segments, axis=0).astype(np.float32)
    return raw_audio, 24000


def _infer_bark(text: str, params: dict) -> tuple:
    """Bark inference with history prompt support.

    The gateway passes history_prompt through params and expects
    updated history back via the 'bark_history' field in the response.

    history_prompt from gateway is either:
      - None: first chunk without a preset
      - v2/<language>_speaker_<0..9>: bundled Bark prompt tensors
      - three base64-encoded numpy arrays: continued chunk history
    """
    import numpy as np
    import torch

    bark_model = _model_obj.synthesizer.tts_model

    # Decode history prompt from gateway
    # Gateway sends either: None, string, or {"_bark_b64": [b64_1, b64_2, b64_3]}
    raw_history = params.get("history_prompt")
    if raw_history is None:
        history = (None, None, None)
    elif isinstance(raw_history, str):
        if not re.fullmatch(r"v2/[a-z]{2}_speaker_[0-9]", raw_history):
            raise ValueError(
                "Invalid Bark preset. Use v2/<language>_speaker_<0..9> "
                "from GET /api/tts/bark/voices."
            )
        prompt_root = MODELS_DIR / "bark-voices" / "speaker_embeddings"
        stem = prompt_root / raw_history
        prompt_paths = (
            Path(f"{stem}_semantic_prompt.npy"),
            Path(f"{stem}_coarse_prompt.npy"),
            Path(f"{stem}_fine_prompt.npy"),
        )
        if any(not path.is_file() for path in prompt_paths):
            raise FileNotFoundError(
                f"Bark preset '{raw_history}' is not installed. "
                "Repair the qualified tts.bark component."
            )
        history = tuple(
            torch.from_numpy(np.load(path, allow_pickle=False)).to(bark_model.device)
            for path in prompt_paths
        )
        logger.info("Loaded Bark voice preset %s", raw_history)
    elif isinstance(raw_history, dict) and "_bark_b64" in raw_history:
        # Base64-encoded numpy arrays from gateway
        parts = []
        for b64_str in raw_history["_bark_b64"]:
            buf = io.BytesIO(base64.b64decode(b64_str))
            arr = np.load(buf, allow_pickle=False)
            parts.append(torch.from_numpy(arr).to(bark_model.device))
        history = tuple(parts)
    else:
        history = (None, None, None)

    text_temp = float(0.7 if params.get("temperature") is None else params["temperature"])
    waveform_temp = float(0.7 if params.get("waveform_temperature") is None else params["waveform_temperature"])

    audio_arr, x_semantic, coarse, fine = bark_model.generate_audio(
        text,
        history_prompt=history,
        text_temp=text_temp,
        waveform_temp=waveform_temp,
    )

    # Free input history GPU tensors now that generation is complete
    del history

    if hasattr(audio_arr, 'numpy'):
        audio_arr = audio_arr.numpy()
    data = np.array(audio_arr, dtype=np.float32)
    del audio_arr

    # Move history to CPU numpy immediately, then release GPU tensors
    bark_history = (
        x_semantic.cpu().numpy() if hasattr(x_semantic, 'cpu') else np.array(x_semantic),
        coarse.cpu().numpy() if hasattr(coarse, 'cpu') else np.array(coarse),
        fine.cpu().numpy() if hasattr(fine, 'cpu') else np.array(fine),
    )
    del x_semantic, coarse, fine

    return data, 24000, bark_history


_chatterbox_vc_obj = None


def _get_chatterbox_vc():
    global _chatterbox_vc_obj
    if _chatterbox_vc_obj is None:
        from chatterbox.vc import ChatterboxVC
        chatterbox_dir = MODELS_DIR / "chatterbox"
        required = ("s3gen.safetensors", "conds.pt")
        missing = [name for name in required if not (chatterbox_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(
                "Chatterbox VC assets are missing: " + ", ".join(missing)
            )
        _chatterbox_vc_obj = ChatterboxVC.from_local(chatterbox_dir, device=_device)
    return _chatterbox_vc_obj


def _infer_chatterbox_vc(params: dict) -> tuple:
    import numpy as np

    descriptors = params.get("reference_artifacts")
    source_path: str | None = None
    target_path: str | None = None
    if descriptors is not None:
        job_dir = params.get("_reference_job_dir")
        job_id = params.get("_reference_job_id")
        if not isinstance(job_dir, str) or not isinstance(job_id, str):
            raise ValueError("job-owned Chatterbox VC reference identity is missing")
        resolved = [
            str(path)
            for path in _vibevoice_reference_cache.resolve(
                Path(job_dir),
                descriptors,
                jobs_root=JOBS_DIR,
                expected_job_id=job_id,
            )
        ]
        if not resolved:
            raise ValueError("Chatterbox VC requires source audio")
        source_path = resolved[0]
        if len(resolved) >= 2:
            target_path = resolved[1]
    elif params.get("source_audio"):
        source_path = _resolve_reference_audio_path(str(params["source_audio"]))

    if not source_path:
        raise ValueError("Chatterbox voice_conversion requires source audio")

    if target_path is None:
        voice = params.get("voice") or params.get("reference_audio") or ""
        if voice:
            target_path = _resolve_reference_audio_path(voice)

    _tmp_target = None
    if target_path:
        trimmed, was_trimmed = _trim_ref_audio_path(target_path, max_seconds=30.0)
        target_path = trimmed
        if was_trimmed:
            _tmp_target = trimmed

    try:
        vc_model = _get_chatterbox_vc()
        wav = vc_model.generate(audio=source_path, target_voice_path=target_path)
        if hasattr(wav, "cpu"):
            wav = wav.cpu()
        if hasattr(wav, "numpy"):
            wav = wav.numpy()
        data = np.array(wav, dtype=np.float32).squeeze()
        del wav
        return data, int(getattr(vc_model, "sr", 24000))
    finally:
        if _tmp_target:
            try:
                os.unlink(_tmp_target)
            except OSError:
                pass


def _infer_chatterbox(text: str, params: dict) -> tuple:
    import numpy as np

    if params.get("mode") == "voice_conversion":
        return _infer_chatterbox_vc(params)

    exaggeration = float(0.5 if params.get("exaggeration") is None else params["exaggeration"])
    cfg_weight = float(0.5 if params.get("cfg_weight") is None else params["cfg_weight"])
    temperature = float(0.8 if params.get("temperature") is None else params["temperature"])
    repetition_penalty = float(1.2 if params.get("repetition_penalty") is None else params["repetition_penalty"])

    voice = params.get("voice") or params.get("reference_audio") or ""
    audio_prompt_path = None
    _tmp_ref = None
    if voice:
        ref_path = _resolve_reference_audio_path(voice)
        if ref_path:
            audio_prompt_path, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = audio_prompt_path

    try:
        wav = _model_obj.generate(
            text,
            audio_prompt_path=audio_prompt_path,
            exaggeration=exaggeration,
            cfg_weight=cfg_weight,
            temperature=temperature,
            repetition_penalty=repetition_penalty,
        )

        if hasattr(wav, 'cpu'):
            wav = wav.cpu()
        if hasattr(wav, 'numpy'):
            wav = wav.numpy()

        data = np.array(wav, dtype=np.float32).squeeze()
        del wav
        return data, _model_obj.sr
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_f5(text: str, params: dict) -> tuple:
    import numpy as np

    voice = params.get("voice") or params.get("reference_audio") or ""
    # F5's upstream empty-transcript fallback initializes an ASR model. AR
    # requires the caller's bounded transcript so inference remains local.
    ref_text = validate_f5_reference_text(params.get("reference_text"))

    ref_file = None
    _tmp_ref = None
    if voice:
        ref_path = _resolve_reference_audio_path(voice)
        if ref_path:
            ref_file, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=15.0)
            if was_trimmed:
                _tmp_ref = ref_file

    if not ref_file:
        raise ValueError("F5-TTS requires reference audio (set 'voice' to a wav file)")

    seed = params.get("seed")
    if seed is not None:
        seed = int(seed)
        if seed == 0:
            seed = -1  # F5-TTS uses -1 for random, our UI uses 0
    nfe_step = int(32 if params.get("nfe_step") is None else params["nfe_step"])
    cfg_strength = float(2.0 if params.get("cfg_scale") is None else params["cfg_scale"])

    logger.info("F5 infer: ref_file=%s, ref_text=%r, gen_text=%r, nfe=%d, cfg=%.1f",
                ref_file, ref_text[:50],
                text[:50], nfe_step, cfg_strength)

    try:
        wav, sr, _ = _model_obj.infer(
            ref_file=ref_file, ref_text=ref_text, gen_text=text,
            seed=seed, remove_silence=False,
            nfe_step=nfe_step, cfg_strength=cfg_strength,
        )

        data = np.array(wav, dtype=np.float32).squeeze()
        del wav
        return data, sr
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_dia(text: str, params: dict) -> tuple:
    import re
    import numpy as np

    # Auto-fix lowercase dialogue tags: [s1] -> [S1], [s2] -> [S2]
    text = re.sub(r'\[s(\d)\]', lambda m: f'[S{m.group(1)}]', text)

    if params.get("max_new_tokens") is not None:
        max_new_tokens = int(params["max_new_tokens"])
    else:
        # Dia emits roughly 86 acoustic tokens per second. A plain character
        # estimate is too small for dialogue because speaker transitions and
        # non-verbal cues consume time without adding many input characters.
        # Give each extra turn/effect bounded headroom while retaining a hard
        # ceiling against runaway generations.
        speaker_turns = len(re.findall(r"\[S\d\]", text))
        nonverbal_cues = len(re.findall(r"\([^)]{1,40}\)", text))
        dialogue_headroom = max(0, speaker_turns - 1) * 256
        effect_headroom = nonverbal_cues * 128
        max_new_tokens = max(
            384,
            min(
                2048,
                int(len(text) * 8) + 160 + dialogue_headroom + effect_headroom,
            ),
        )
    cfg_scale = float(3.0 if params.get("cfg_scale") is None else params["cfg_scale"])
    top_p = float(0.90 if params.get("top_p") is None else params["top_p"])
    top_k = int(50 if params.get("top_k") is None else params["top_k"])
    temperature = float(1.8 if params.get("temperature") is None else params["temperature"])

    voice = params.get("voice") or params.get("reference_audio") or ""
    audio_prompt = None
    _tmp_ref = None
    if voice:
        ref_path = _resolve_reference_audio_path(voice)
        if ref_path:
            audio_prompt, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = audio_prompt

    try:
        generate_kwargs = {
            "text": text,
            "max_tokens": max_new_tokens,
            "cfg_scale": cfg_scale,
            "temperature": temperature,
            "top_p": top_p,
            "cfg_filter_top_k": top_k,
        }
        if audio_prompt:
            generate_kwargs["audio_prompt_path"] = audio_prompt

        output = _model_obj.generate(**generate_kwargs, verbose=True)
        data = np.array(output, dtype=np.float32).squeeze()
        del output
        duration = len(data) / 44100 if data.ndim > 0 else 0
        rms = float(np.sqrt(np.mean(data**2))) if len(data) > 0 else 0
        rms_db = 20 * np.log10(rms) if rms > 1e-10 else -100
        logger.info("Dia generate output: shape=%s duration=%.3fs rms=%.1fdB", data.shape, duration, rms_db)
        if duration < 0.5:
            raise RuntimeError(f"Dia generated degenerate audio ({duration:.3f}s) - will retry")
        if rms_db < -40:
            raise RuntimeError(f"Dia generated near-silent audio (rms={rms_db:.1f}dB) - will retry")
        return data, 44100
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_qwen(text: str, params: dict) -> tuple:
    import numpy as np
    import torch

    model_obj, processor = _model_obj

    speaker = params.get("voice") or "Chelsie"
    temperature = float(0.9 if params.get("temperature") is None else params["temperature"])
    top_p = float(0.8 if params.get("top_p") is None else params["top_p"])
    top_k = int(40 if params.get("top_k") is None else params["top_k"])
    seed = int(0 if params.get("seed") is None else params["seed"])
    if seed:
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)

    thinker_max_new_tokens = max(32, min(128, int(len(text) * 1.0) + 24))
    # Qwen's speech codec is roughly 12.5 tokens/second. This leaves generous
    # prosody headroom without the upstream 4,096-token multi-minute ceiling.
    talker_max_new_tokens = max(64, min(768, int(len(text) * 1.8) + 40))

    conversation = [
        {
            "role": "system",
            "content": [{
                "type": "text",
                "text": (
                    "You are Qwen, a virtual human developed by the Qwen Team, "
                    "Alibaba Group, capable of perceiving auditory and visual inputs, "
                    "as well as generating text and speech."
                ),
            }],
        },
        {
            "role": "user",
            "content": [{
                "type": "text",
                "text": f"Please read the following text aloud exactly as written: {text}",
            }],
        },
    ]

    inputs = processor.apply_chat_template(
        conversation, add_generation_prompt=True, tokenize=True,
        return_dict=True, return_tensors="pt", padding=True,
    ).to(model_obj.device)

    _, audio = model_obj.generate(
        **inputs, speaker=speaker, return_audio=True,
        thinker_max_new_tokens=thinker_max_new_tokens,
        talker_max_new_tokens=talker_max_new_tokens,
        talker_do_sample=True, talker_temperature=temperature,
        talker_top_p=top_p, talker_top_k=top_k,
    )
    del inputs  # free GPU input tensors

    if audio is None:
        raise RuntimeError("Qwen returned no audio output")

    data = audio.reshape(-1).detach().cpu().numpy().astype(np.float32)
    del audio
    return data, 24000


def _infer_vibevoice(text: str, params: dict) -> tuple:
    import numpy as np
    import torch

    model_obj, processor = _model_obj

    if not text.strip().startswith("Speaker"):
        text = f"Speaker 1: {text}"

    voice = params.get("voice") or params.get("reference_audio") or ""
    descriptors = params.get("reference_artifacts")
    job_owned_references = descriptors is not None
    if descriptors is not None:
        if voice or params.get("reference_audios"):
            raise ValueError(
                "job-owned VibeVoice references cannot be combined with legacy references"
            )
        job_dir = params.get("_reference_job_dir")
        job_id = params.get("_reference_job_id")
        if not isinstance(job_dir, str) or not isinstance(job_id, str):
            raise ValueError("job-owned VibeVoice reference identity is missing")
        try:
            reference_candidates = [
                str(path)
                for path in _vibevoice_reference_cache.resolve(
                    Path(job_dir),
                    descriptors,
                    jobs_root=JOBS_DIR,
                    expected_job_id=job_id,
                )
            ]
        except ReferenceArtifactError as exc:
            raise VibeVoiceReferenceError(
                "VibeVoice reference audio failed integrity validation"
            ) from exc
    else:
        references = params.get("reference_audios") or []
        if not isinstance(references, list):
            raise ValueError("reference_audios must be a JSON list")
        reference_candidates = [
            str(value) for value in references if str(value or "").strip()
        ]
        if voice and voice not in reference_candidates:
            reference_candidates.insert(0, str(voice))
        reference_candidates = reference_candidates[:4]
    voice_samples: list[str] = []
    _tmp_refs: list[str] = []
    try:
        if job_owned_references:
            try:
                voice_samples = [
                    str(path)
                    for path in _vibevoice_prepared_reference_cache.prepare(
                        Path(str(params["_reference_job_dir"])),
                        tuple(Path(candidate) for candidate in reference_candidates),
                        jobs_root=JOBS_DIR,
                        expected_job_id=str(params["_reference_job_id"]),
                        max_seconds=15.0,
                        prepare_one=prepare_vibevoice_reference_audio,
                    )
                ]
            except (ReferenceArtifactError, VibeVoiceReferenceError) as exc:
                raise VibeVoiceReferenceError(
                    "VibeVoice reference audio could not be prepared"
                ) from exc
        else:
            for candidate in reference_candidates:
                ref_path = _resolve_reference_audio_path(candidate)
                if not ref_path:
                    raise VibeVoiceReferenceError(
                        "VibeVoice reference audio is unavailable"
                    )
                ref, was_trimmed = _trim_ref_audio_path(
                    ref_path, max_seconds=15.0
                )
                voice_samples.append(ref)
                if was_trimmed:
                    _tmp_refs.append(ref)
        if not voice_samples:
            raise VibeVoiceReferenceError(
                "VibeVoice requires at least one reference voice"
            )

        cfg_scale = float(
            1.3 if params.get("cfg_scale") is None else params["cfg_scale"]
        )
        seed = int(params.get("seed") or 0)
        if seed:
            torch.manual_seed(seed)
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(seed)
        # The upstream inference class otherwise permits the full 64K context.
        # VibeVoice emits speech latents at roughly 7.5 Hz; this bound still leaves
        # generous long-form headroom for each app-owned 800-character chunk.
        max_new_tokens = max(64, min(768, int(len(text) * 1.6) + 80))

        try:
            inputs = processor(
                text=[text],
                voice_samples=[voice_samples],
                padding=True,
                return_tensors="pt",
                return_attention_mask=True,
            )
        except BaseException as exc:
            raise VibeVoiceReferenceError(
                "VibeVoice reference audio could not be decoded"
            ) from exc
        for k, v in inputs.items():
            if torch.is_tensor(v):
                inputs[k] = v.to(model_obj.device)

        remaining = (model_obj.config.decoder_config.max_position_embeddings
                     - inputs["input_ids"].shape[-1])
        if remaining <= 0:
            raise ValueError("VibeVoice context is full; shorten the text or reference audio")
        max_new_tokens = min(max_new_tokens, remaining)
        outputs = model_obj.generate(
            **inputs, cfg_scale=cfg_scale, tokenizer=processor.tokenizer,
            generation_config={"do_sample": False},
            is_prefill=bool(voice_samples),
            max_new_tokens=max_new_tokens,
            max_length_times=2,
            show_progress_bar=False,
        )
        del inputs  # free GPU input tensors

        if not outputs.speech_outputs or outputs.speech_outputs[0] is None:
            raise RuntimeError("VibeVoice generated no audio")
        audio_tensor = outputs.speech_outputs[0]
        del outputs  # free remaining GPU generation state
        if hasattr(audio_tensor, "cpu"):
            audio_tensor = audio_tensor.cpu()
        if hasattr(audio_tensor, "float"):
            audio_tensor = audio_tensor.float()
        if hasattr(audio_tensor, "numpy"):
            audio_tensor = audio_tensor.numpy()

        data = np.array(audio_tensor, dtype=np.float32).squeeze()
        if not data.size or not np.isfinite(data).all():
            raise RuntimeError("VibeVoice generated empty or invalid audio")
        return data, int(processor.audio_processor.sampling_rate)
    finally:
        for _tmp_ref in _tmp_refs:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_higgs(text: str, params: dict) -> tuple:
    from contextlib import nullcontext
    import numpy as np
    import torch

    model, processor = _model_obj
    temperature = float(0.3 if params.get("temperature") is None else params["temperature"])
    top_p = float(0.95 if params.get("top_p") is None else params["top_p"])
    top_k = int(50 if params.get("top_k") is None else params["top_k"])
    seed = int(0 if params.get("seed") is None else params["seed"]) or None

    scene_description = str(params.get("voice_description") or "").strip()
    for control_token in ("<|scene_desc_start|>", "<|scene_desc_end|>"):
        scene_description = scene_description.replace(control_token, " ")
    scene_description = " ".join(scene_description.split())[:1000]
    if not scene_description:
        scene_description = "Audio is recorded from a quiet room."

    messages = [
        {"role": "system", "content": [{"type": "text", "text": "Generate audio following instruction."}]},
        {"role": "scene", "content": [{"type": "text", "text": scene_description}]},
    ]

    voice = params.get("voice") or params.get("reference_audio") or ""
    ref_text = params.get("reference_text") or ""
    _tmp_ref = None
    try:
        if voice:
            ref_path = _resolve_reference_audio_path(voice)
            if not ref_path:
                raise ValueError("Higgs reference audio is unavailable; select a saved reference")
            ref_path, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = ref_path
            if ref_text:
                messages.append({"role": "user", "content": [{"type": "text", "text": ref_text}]})
            messages.append({"role": "assistant", "content": [{"type": "audio", "path": ref_path}]})
        messages.append({"role": "user", "content": [{"type": "text", "text": text}]})
        sample_rate = int(processor.feature_extractor.sampling_rate)
        inputs = processor.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True, return_dict=True,
            processor_kwargs={"sampling_rate": sample_rate}, return_tensors="pt",
        ).to(model.device)
        # Higgs emits about 50 audio timesteps/second. Keep proportional
        # headroom for prosody without allowing a short API request to consume
        # the old 2,048-token (~41 second) ceiling.
        max_new_tokens = max(160, min(1024, int(len(text) * 3.0) + 80))
        available = model.config.max_position_embeddings - inputs["input_ids"].shape[-1]
        if available <= model.config.num_codebooks + 1:
            raise ValueError("Higgs context is full; shorten the text or reference audio")
        generation = {"max_new_tokens": min(max_new_tokens, available),
                      "do_sample": temperature > 0, "use_cache": True}
        if temperature > 0:
            generation.update(temperature=temperature, top_p=top_p, top_k=top_k)
        rng = (torch.random.fork_rng(devices=[model.device] if model.device.type == "cuda" else [])
               if seed is not None else nullcontext())
        with rng, torch.inference_mode():
            if seed is not None:
                torch.manual_seed(seed)
            output = model.generate(**inputs, **generation)
            data = processor.decode(output).detach().float().cpu().numpy().reshape(-1)
        if not data.size or not np.isfinite(data).all():
            raise RuntimeError("Higgs returned empty or invalid audio")
        return data, sample_rate
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_speecht5(text: str, params: dict) -> tuple:
    """SpeechT5 — Microsoft's HF-native multi-speaker TTS."""
    import numpy as np
    import torch

    model, processor, vocoder, xvectors = _model_obj

    # Speaker selection — index into CMU-Arctic xvectors (default 7306 = neutral female)
    speaker_idx = int(7306 if params.get("speaker_idx") is None else params["speaker_idx"])
    if speaker_idx < 0 or speaker_idx >= len(xvectors):
        speaker_idx = 7306  # fall back to default on out-of-range
    voice = params.get("voice") or ""
    # Map voice names to xvector indices
    _speaker_map = {
        "female_1": 7306, "male_1": 2271, "female_2": 1055, "male_2": 4446,
        "female_3": 6671, "male_3": 3043, "neutral": 7306,
    }
    if voice in _speaker_map:
        speaker_idx = _speaker_map[voice]

    speaker_embeddings = torch.tensor(
        xvectors[speaker_idx], dtype=torch.float32
    ).unsqueeze(0).to(_device)

    inputs = processor(text=text, return_tensors="pt").to(_device)
    speech = model.generate_speech(inputs["input_ids"], speaker_embeddings, vocoder=vocoder)
    del inputs, speaker_embeddings

    data = speech.cpu().numpy().astype(np.float32)
    del speech
    return data, 16000


def _infer_parler(text: str, params: dict) -> tuple:
    """Parler-TTS — describe the voice in natural language."""
    import numpy as np

    model, tokenizer, desc_tokenizer = _model_obj

    # Voice description — the unique Parler feature
    description = params.get("voice_description") or params.get("voice") or (
        "A female speaker delivers a clear and expressive speech with moderate speed. "
        "The recording is of very high quality with the speaker's voice sounding clear and close up."
    )
    temperature = float(1.0 if params.get("temperature") is None else params["temperature"])

    desc_inputs = desc_tokenizer(description, return_tensors="pt").to(_device)
    prompt_inputs = tokenizer(text, return_tensors="pt").to(_device)

    # Bound audio-code generation so a short API request cannot monopolize the
    # distro for several minutes when EOS sampling is unlucky. Parler produces
    # roughly 75 audio frames/sec; this allows up to ~3-16 seconds depending on
    # text length while preserving normal early-EOS behavior.  The gateway
    # chunks longer narration, so a single unlucky sample cannot monopolize a
    # GPU (and make the whole WSL app unresponsive) for several minutes.
    max_new_tokens = max(256, min(1200, len(text) * 12))

    generation = model.generate(
        input_ids=desc_inputs.input_ids,
        attention_mask=desc_inputs.attention_mask,
        prompt_input_ids=prompt_inputs.input_ids,
        prompt_attention_mask=prompt_inputs.attention_mask,
        temperature=temperature,
        max_new_tokens=max_new_tokens,
    )
    del desc_inputs, prompt_inputs  # free GPU input tensors
    data = generation.cpu().numpy().squeeze().astype(np.float32)
    del generation
    sr = model.config.sampling_rate  # typically 24000
    return data, sr


def _infer_outetts(text: str, params: dict) -> tuple:
    """OuteTTS 1.0 — local multilingual TTS and transcript-guided cloning."""
    import numpy as np
    import soundfile as sf
    import torch

    interface = _model_obj
    temperature = float(0.4 if params.get("temperature") is None else params["temperature"])
    repetition_penalty = float(1.1 if params.get("repetition_penalty") is None else params["repetition_penalty"])
    top_k = int(40 if params.get("top_k") is None else params["top_k"])
    top_p = float(0.9 if params.get("top_p") is None else params["top_p"])
    seed = int(0 if params.get("seed") is None else params["seed"])
    if seed:
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)

    # Upstream cloning loads a second, unpinned Whisper-turbo model inside this
    # worker.  Use the caller's exact transcript to build the same V3 speaker
    # structure locally and deterministically instead.
    voice = params.get("voice") or params.get("reference_audio") or ""
    default_voice = "EN-FEMALE-1-NEUTRAL"
    if voice and str(voice).upper() != default_voice:
        ref_path = _resolve_reference_audio_path(voice)
        if not ref_path:
            raise FileNotFoundError(f"OuteTTS reference audio not found: {voice}")
        reference_text = str(params.get("reference_text") or "").strip()
        if not reference_text:
            raise ValueError("OuteTTS cloning requires reference_text for the reference audio")
        info = sf.info(ref_path)
        duration = float(info.frames) / float(info.samplerate)
        if duration <= 0 or duration > 15.0:
            raise ValueError("OuteTTS reference audio must be between 0 and 15 seconds")
        words = re.findall(r"\S+", reference_text)
        if not words:
            raise ValueError("OuteTTS reference_text must contain spoken words")
        weights = [max(1, len(re.sub(r"\W+", "", word))) for word in words]
        total_weight = float(sum(weights))
        cursor = 0.0
        word_timings = []
        for index, (word, weight) in enumerate(zip(words, weights)):
            end = duration if index == len(words) - 1 else (
                cursor + duration * (float(weight) / total_weight)
            )
            word_timings.append({"word": word, "start": cursor, "end": end})
            cursor = end
        with open(ref_path, "rb") as ref_file:
            audio_bytes = ref_file.read()
        speaker = interface.audio_processor.create_speaker_from_dict({
            "audio": {"bytes": audio_bytes},
            "text": reference_text,
            "words": word_timings,
        })
    else:
        speaker = interface.load_default_speaker(default_voice)

    import outetts
    # Bound new audio tokens separately from the roughly 1,840-token bundled
    # speaker prompt.  Upstream's total max_length default is 8192.
    max_new_tokens = max(512, min(1024, int(len(text) * 12) + 384))
    output = interface.generate(
        config=outetts.GenerationConfig(
            text=text,
            speaker=speaker,
            max_length=4096,
            additional_gen_config={"max_new_tokens": max_new_tokens},
            sampler_config=outetts.SamplerConfig(
                temperature=temperature,
                repetition_penalty=repetition_penalty,
                top_k=top_k,
                top_p=top_p,
            ),
        )
    )

    audio = output.audio
    if audio is None:
        raise RuntimeError("OuteTTS returned no audio")
    if hasattr(audio, "cpu"):
        audio = audio.cpu()
    data = audio.numpy().squeeze().astype(np.float32)
    return data, int(output.sr)


def _infer_vits(text: str, params: dict) -> tuple:
    """VITS inference via Coqui TTS — fast, lightweight, single-speaker."""
    import numpy as np
    wav = _model_obj.tts(text=text, split_sentences=False)
    data = np.array(wav, dtype=np.float32)
    sr = _model_obj.synthesizer.output_sample_rate
    return data, sr


def _infer_edge(text: str, params: dict) -> tuple:
    """Edge-TTS inference — cloud-based Microsoft neural voices."""
    import numpy as np
    import asyncio
    import tempfile
    import os
    import socket

    # Edge is the one intentional remote TTS backend. Re-read installed state
    # for every external attempt so disabling/removing tts.edge immediately
    # closes both its probe and synthesis traffic in an already-running worker.
    require_observed_runtime_content("edge")

    # Fast connectivity check — fail immediately instead of hanging for minutes
    try:
        sock = socket.create_connection(("speech.platform.bing.com", 443), timeout=3)
        sock.close()
    except (OSError, socket.timeout):
        raise RuntimeError("Edge-TTS requires internet — cannot reach Microsoft speech service")

    voice = params.get("voice") or "en-US-JennyNeural"
    # Speed is handled by the gateway's post-processing (pyrubberband),
    # so we don't pass rate to the cloud API — avoids double-application.
    pitch_pct = int(0 if params.get("pitch") is None else params["pitch"])
    pitch_str = f"{pitch_pct:+d}Hz"
    volume_pct = int(0 if params.get("volume") is None else params["volume"])
    volume_str = f"{volume_pct:+d}%"

    # Pin to TMPDIR (config.app_environment) so Edge-TTS scratch files don't
    # leak into /tmp inside the WSL distro.
    tmp_fh = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False, dir=tempfile.gettempdir())
    tmp = tmp_fh.name
    tmp_fh.close()
    try:
        async def _gen():
            import edge_tts
            comm = edge_tts.Communicate(
                text, voice, pitch=pitch_str, volume=volume_str,
            )
            await comm.save(tmp)

        # Run async edge_tts in a fresh event loop (we're in a sync thread)
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_gen())
        finally:
            loop.close()

        # Edge-TTS outputs MP3; decode via pydub (already installed)
        from pydub import AudioSegment
        audio = AudioSegment.from_mp3(tmp)
        samples = np.array(audio.get_array_of_samples(), dtype=np.float32)
        samples /= 2 ** (audio.sample_width * 8 - 1)  # normalize based on actual bit depth
        if audio.channels > 1:
            samples = samples.reshape((-1, audio.channels)).mean(axis=1)
        return samples, audio.frame_rate
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _infer_csm(text: str, params: dict) -> tuple:
    """Sesame CSM-1B — bounded speech with optional audio context."""
    import numpy as np
    import torch

    model, processor = _model_obj

    speaker_idx = int(0 if params.get("speaker_idx") is None else params["speaker_idx"])
    voice = params.get("voice") or ""
    # These are conversation role IDs, not guaranteed fixed voice identities.
    _speaker_map = {"speaker_0": 0, "speaker_1": 1, "speaker_2": 2, "speaker_3": 3}
    if voice in _speaker_map:
        speaker_idx = _speaker_map[voice]

    ref_path = _resolve_reference_audio_path(voice) if voice else None
    ref_text = str(params.get("reference_text") or "").strip()
    _tmp_ref = None
    try:
        if ref_path:
            if not ref_text:
                raise ValueError(
                    "CSM reference conditioning requires the exact reference_text transcript"
                )
            ref_path, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = ref_path
            import librosa
            ref_audio, _ = librosa.load(ref_path, sr=24000, mono=True)
            conversation = [
                {
                    "role": str(speaker_idx),
                    "content": [
                        {"type": "text", "text": ref_text},
                        {"type": "audio", "audio": ref_audio},
                    ],
                },
                {
                    "role": str(speaker_idx),
                    "content": [{"type": "text", "text": text}],
                },
            ]
            inputs = processor.apply_chat_template(
                conversation, tokenize=True, return_dict=True
            ).to(_device)
            if inputs.get("input_values") is not None:
                codec_dtype = next(model.codec_model.parameters()).dtype
                inputs["input_values"] = inputs["input_values"].to(
                    device=_device, dtype=codec_dtype
                )
        else:
            prompt = f"[{speaker_idx}]{text}"
            inputs = processor(prompt, add_special_tokens=True).to(_device)

        temperature = float(0.9 if params.get("temperature") is None else params["temperature"])
        top_p = float(0.95 if params.get("top_p") is None else params["top_p"])
        top_k = int(50 if params.get("top_k") is None else params["top_k"])
        seed = int(42 if params.get("seed") is None else params["seed"])
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
        # Keep malformed EOS behavior from running for thousands of frames.
        max_new_tokens = max(125, min(500, int(len(text) * 2.0) + 70))
        audio = model.generate(
            **inputs,
            output_audio=True,
            max_new_tokens=max_new_tokens,
            do_sample=True,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            depth_decoder_do_sample=True,
            depth_decoder_temperature=temperature,
            depth_decoder_top_k=top_k,
        )
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass
    if isinstance(audio, (list, tuple)):
        audio = audio[0]
    if hasattr(audio, "cpu"):
        audio = audio.cpu()
    if hasattr(audio, "numpy"):
        audio = audio.numpy()
    data = np.array(audio, dtype=np.float32).squeeze()
    sr = int(getattr(getattr(processor, "feature_extractor", None), "sampling_rate", 24000))
    return data, sr


def _infer_orpheus(text: str, params: dict) -> tuple:
    """Orpheus 3B — llama-based TTS, audio tokens decoded via SNAC.

    Voice tags and emotion tags (`<laugh>`, `<sigh>`, etc.) are inline
    in the text. The model emits audio tokens which we strip, redistribute
    across SNAC's 3 codebooks, and decode to 24kHz waveform.
    """
    import numpy as np
    import torch

    model, tokenizer, snac_model = _model_obj

    voice = params.get("voice") or "tara"
    supported_voices = {"tara", "leah", "jess", "leo", "dan", "mia", "zac", "zoe"}
    if voice not in supported_voices:
        raise ValueError(f"Unknown Orpheus voice '{voice}'")
    temperature = float(
        params.get("temperature") if params.get("temperature") is not None else 0.6
    )
    top_p = float(params.get("top_p") if params.get("top_p") is not None else 0.95)
    repetition_penalty = float(
        params.get("repetition_penalty")
        if params.get("repetition_penalty") is not None else 1.1
    )
    seed = int(params.get("seed") if params.get("seed") is not None else 42)
    if seed == 0:
        seed = int.from_bytes(os.urandom(8), "big") % (2**63 - 1)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    # Seven generated tokens represent one 12 Hz SNAC frame (~84 tokens/sec).
    # Derive a conservative per-chunk ceiling instead of allowing the old
    # unconditional 2,000-token / ~24-second runaway on a short sentence.
    max_new_tokens = max(280, min(1260, len(text.strip()) * 9 + 196))

    # Official finetune prompt contract:
    # [SOH] voice: text [text-EOT] [EOH] [SOA] [audio-start]
    prompt = f"{voice}: {text.strip()}"
    base_ids = tokenizer(prompt, return_tensors="pt").input_ids
    start_token = torch.tensor([[128259]], dtype=torch.int64)
    end_tokens = torch.tensor([[128009, 128260, 128261, 128257]], dtype=torch.int64)
    input_ids = torch.cat([start_token, base_ids, end_tokens], dim=1).to(_device)
    attention_mask = torch.ones_like(input_ids)

    generation_kwargs = {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "max_new_tokens": max_new_tokens,
        "do_sample": temperature > 0,
        "repetition_penalty": repetition_penalty,
        "eos_token_id": 128258,
        "pad_token_id": 128263,
    }
    if temperature > 0:
        generation_kwargs.update(
            temperature=temperature,
            top_p=max(1e-6, top_p),
        )
    with torch.inference_mode():
        output = model.generate(
            **generation_kwargs,
        )
    del input_ids, attention_mask

    # Strip everything before the last audio-start marker (128257),
    # remove EOT markers (128258), trim to multiple of 7 codes, shift base.
    indices = (output == 128257).nonzero(as_tuple=True)
    if len(indices[1]) > 0:
        cropped = output[:, indices[1][-1].item() + 1:]
    else:
        raise RuntimeError("Orpheus output is missing the audio-start marker")
    row = cropped[0]
    # Ignore the terminating special token and reject text/control noise by
    # retaining only the documented flattened SNAC token range.
    row = row[(row >= 128266) & (row <= 156937)]
    new_len = (row.size(0) // 7) * 7
    if new_len == 0:
        raise RuntimeError("Orpheus generated no audio tokens")
    code_list = (row[:new_len] - 128266).tolist()

    # Redistribute the flat code stream into SNAC's 3 hierarchical codebooks.
    layer_1, layer_2, layer_3 = [], [], []
    for i in range(len(code_list) // 7):
        layer_1.append(code_list[7 * i])
        layer_2.append(code_list[7 * i + 1] - 4096)
        layer_3.append(code_list[7 * i + 2] - 2 * 4096)
        layer_3.append(code_list[7 * i + 3] - 3 * 4096)
        layer_2.append(code_list[7 * i + 4] - 4 * 4096)
        layer_3.append(code_list[7 * i + 5] - 5 * 4096)
        layer_3.append(code_list[7 * i + 6] - 6 * 4096)
    codes = [
        torch.tensor(layer_1, device=_device, dtype=torch.long).unsqueeze(0),
        torch.tensor(layer_2, device=_device, dtype=torch.long).unsqueeze(0),
        torch.tensor(layer_3, device=_device, dtype=torch.long).unsqueeze(0),
    ]
    if any(torch.any(code < 0) or torch.any(code >= 4096) for code in codes):
        raise RuntimeError("Orpheus generated an invalid SNAC code")

    with torch.inference_mode():
        audio_hat = snac_model.decode(codes)
    data = audio_hat.squeeze().detach().cpu().numpy().astype(np.float32)
    return data, 24000


def _infer_voxcpm2(text: str, params: dict) -> tuple:
    """VoxCPM2 — diffusion-AR TTS with reference cloning + voice design.

    Voice design: prepend a parenthesized description to text (e.g. "(young
    woman, gentle)Hello"). Voice cloning: set 'voice' to a saved reference
    WAV; pass 'reference_text' for ultimate cloning fidelity.
    """
    import numpy as np

    cfg_value = float(2.0 if params.get("cfg_scale") is None else params["cfg_scale"])
    inference_timesteps = int(10 if params.get("nfe_step") is None else params["nfe_step"])

    voice = params.get("voice") or params.get("reference_audio") or ""
    ref_text = params.get("reference_text") or ""
    ref_path = _resolve_reference_audio_path(voice) if voice else None
    _tmp_ref = None

    gen_kwargs = {
        "text": text,
        "cfg_value": cfg_value,
        "inference_timesteps": inference_timesteps,
        # The upstream default may silently run three complete regenerations
        # when its heuristic dislikes a sample. API callers already have an
        # explicit, observable retry policy; keep each worker call single-pass.
        "retry_badcase": False,
    }

    try:
        if ref_path:
            ref_path, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = ref_path
            gen_kwargs["reference_wav_path"] = ref_path
            # Ultimate cloning mode kicks in when prompt_wav_path + prompt_text
            # are also provided. We mirror reference_wav_path into prompt_wav_path
            # only when the user supplies a transcript.
            if ref_text:
                gen_kwargs["prompt_wav_path"] = ref_path
                gen_kwargs["prompt_text"] = ref_text

        wav = _model_obj.generate(**gen_kwargs)
        if hasattr(wav, "cpu"):
            wav = wav.cpu()
        if hasattr(wav, "numpy"):
            wav = wav.numpy()
        data = np.array(wav, dtype=np.float32).squeeze()
        sr = getattr(_model_obj.tts_model, "sample_rate", 48000)
        return data, sr
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


def _infer_voxtral(text: str, params: dict) -> tuple:
    """Voxtral 4B TTS via vllm-omni offline Python API.

    Voice resolves the same way as other models: if it points to a saved
    reference clip, clone from that audio; otherwise treat the value as a
    Mistral preset voice name (e.g. "casual_male"). cfg_alpha controls
    flow-matching guidance strength.
    """
    import numpy as np
    import torch
    from mistral_common.protocol.instruct.chunk import TextChunk
    from mistral_common.protocol.speech.request import SpeechRequest
    from vllm import SamplingParams

    omni, tokenizer = _model_obj
    instruct_tokenizer = tokenizer.instruct_tokenizer

    voice = params.get("voice") or params.get("reference_audio") or "casual_male"
    cfg_alpha = float(1.2 if params.get("cfg_alpha") is None else params["cfg_alpha"])
    seed = int(42 if params.get("seed") is None else params["seed"])
    max_tokens = max(128, min(800, int(len(text) * 12) + 192))

    text_chunk = TextChunk(text=text)
    inputs: dict = {}
    ref_path = _resolve_reference_audio_path(voice) if voice else None
    _tmp_ref = None

    try:
        if ref_path:
            ref_path, was_trimmed = _trim_ref_audio_path(ref_path, max_seconds=30.0)
            if was_trimmed:
                _tmp_ref = ref_path
            with open(ref_path, "rb") as f:
                ref_audio_bytes = f.read()
            tokenized = instruct_tokenizer.encode_speech_request(
                SpeechRequest(input=text_chunk.text, ref_audio=ref_audio_bytes)
            )
            if not tokenized.audios:
                raise RuntimeError("Voxtral tokenizer returned no audio for ref clip")
            audio = tokenized.audios[0]
            inputs["multi_modal_data"] = {
                "audio": [(audio.audio_array, audio.sampling_rate)]
            }
        else:
            tokenized = instruct_tokenizer.encode_speech_request(
                SpeechRequest(input=text_chunk.text, voice=voice)
            )
            inputs["additional_information"] = {"voice": [voice]}
        inputs["prompt_token_ids"] = tokenized.tokens

        sampling_params = SamplingParams(
            max_tokens=max_tokens,
            seed=seed,
            extra_args={"cfg_alpha": cfg_alpha},
        )
        # vllm-omni expects a 2-element list (one per pipeline stage)
        sampling_params_list = [sampling_params, sampling_params]

        outputs = omni.generate(inputs, sampling_params_list)
        if not outputs:
            raise RuntimeError("Voxtral returned no outputs")
        multimodal_output = getattr(outputs[0], "multimodal_output", None) or {}
        audio_chunks = multimodal_output.get("audio")

        def _to_audio_tensor(value):
            if value is None:
                return None
            if torch.is_tensor(value):
                return value.detach().reshape(-1)
            if isinstance(value, np.ndarray):
                if value.size == 0:
                    return None
                return torch.from_numpy(value).reshape(-1)
            if isinstance(value, dict):
                for key in ("audio", "audio_array", "array", "waveform", "data"):
                    if key in value:
                        return _to_audio_tensor(value[key])
                return None
            if isinstance(value, (list, tuple)):
                chunks = []
                for chunk in value:
                    chunk_tensor = _to_audio_tensor(chunk)
                    if chunk_tensor is not None and chunk_tensor.numel() > 0:
                        chunks.append(chunk_tensor)
                if not chunks:
                    return None
                return torch.cat(chunks)
            try:
                array = np.asarray(value, dtype=np.float32)
            except (TypeError, ValueError):
                return None
            if array.size == 0:
                return None
            return torch.from_numpy(array).reshape(-1)

        audio_tensor = _to_audio_tensor(audio_chunks)
        if audio_tensor is None or audio_tensor.numel() == 0:
            raise RuntimeError("Voxtral returned no audio output")
        data = audio_tensor.float().detach().cpu().numpy().astype(np.float32, copy=False)
        if not np.isfinite(data).all():
            raise RuntimeError("Voxtral returned invalid audio samples")
        return data, 24000
    finally:
        if _tmp_ref:
            try:
                os.unlink(_tmp_ref)
            except OSError:
                pass


# ============================================================
# Whisper inference (for whisper worker mode)
# ============================================================
@_serialized_worker
def _get_whisper_model(size):
    # Re-read authorization for every request so an already-loaded cache cannot
    # outlive component removal, disablement, or catalog drift.
    require_observed_runtime_content("whisper")
    import whisper
    backend = get_asr_backend(size)
    if backend is None and size not in whisper.available_models():
        raise ValueError(f"Unknown Whisper size: {size}")
    if backend is not None:
        # A registry recognizer hosted here: its own pack must be installed.
        require_observed_runtime_content(size)
    elif size != 'base':
        from agent_rocko.asr_choices import recognizer_component_model
        require_observed_runtime_content(recognizer_component_model(size))
    if not _loaded:
        load_model()
    with _load_lock:
        if size not in _model_obj:
            # Transactional eviction: load the new model FIRST, then mutate the
            # caches only after a successful load. If load_model raises
            # (missing local content/OOM), the previously-cached LRU model is preserved
            # instead of being needlessly discarded.
            logger.info("Loading whisper model size '%s'...", size)
            # Passing a size lets OpenAI Whisper download a missing or
            # digest-mismatched checkpoint. Passing the already-authorized
            # regular file is strictly local and leaves acquisition to AR.
            if backend is not None:
                backend_root = component_content_root(size)
                new_model = _load_whisper_with_resources(
                    size, lambda: backend.load(backend_root, _device, logger))
            else:
                from agent_rocko.speech_precision import load_local_whisper
                local_path = str(whisper_model_path(size))
                new_model = _load_whisper_with_resources(
                    size, lambda: load_local_whisper(local_path, _device))
            logger.info("Whisper '%s' loaded", size)
            if len(_model_obj) >= 2:
                lru_size = min(_model_obj, key=lambda key: _whisper_access_times.get(key, 0))
                logger.info("Evicting whisper model '%s' (LRU) to load '%s'", lru_size, size)
                del _model_obj[lru_size]
                _whisper_access_times.pop(lru_size, None)
                _release_model_resources("whisper:" + lru_size)
                gc.collect()
                try:
                    import torch as _t
                    if _t.cuda.is_available():
                        _t.cuda.empty_cache()
                except (ImportError, RuntimeError):
                    pass
            _model_obj[size] = new_model
        _whisper_access_times[size] = time.time()
        return _model_obj[size]



@_serialized_worker
def transcribe(audio_path: str, size: str = "base",
               word_timestamps: bool = False,
               language: str | None = None,
               task: str = "transcribe",
               initial_prompt: str | None = None) -> dict:
    """Transcribe audio using whisper. Only available in whisper worker mode.

    Args:
        audio_path: path to audio file
        size: whisper model size (tiny/base/small/medium/large)
        word_timestamps: when True, response contains a flat ``words`` list
            ([{word, start, end}, ...]) for SRT/alignment use.
        language: optional ISO 639-1 code (e.g. "en", "ja") to force a language.
            None lets Whisper auto-detect.
        task: "transcribe" (default) keeps audio in its source language;
            "translate" translates to English.
        initial_prompt: optional bounded source-script hint. This improves
            proper nouns and near-homophones while Whisper still owns timing.
    """
    if _model_name != "whisper":
        raise RuntimeError("This worker is not a whisper worker")

    from agent_rocko.speech_verification import validate_recognizer_language
    validate_recognizer_language(size, language, task=task)
    model = _get_whisper_model(size)

    transcribe_kwargs: dict = {"word_timestamps": word_timestamps, "task": task}
    if language:
        transcribe_kwargs["language"] = language
    if initial_prompt:
        # Whisper has a small text-context window; reject accidental project-
        # sized payloads at the worker boundary instead of wasting tokenizer
        # and decoder memory. The gateway already applies this same bound.
        transcribe_kwargs["initial_prompt"] = initial_prompt[:2000]
    if _resources is not None:
        _resources.before_effect()
    if get_asr_backend(size) is not None:
        # Backends return AR's shape directly ({text, language[, words]}).
        return model.transcribe(audio_path, word_timestamps=word_timestamps, language=language,
                                task=task, initial_prompt=transcribe_kwargs.get("initial_prompt"))
    result = model.transcribe(audio_path, **transcribe_kwargs)
    out = {"text": result.get("text", ""), "language": result.get("language", "")}
    if word_timestamps:
        words: list[dict] = []
        for seg in result.get("segments", []):
            for w in seg.get("words", []) or []:
                words.append({
                    "word": (w.get("word") or "").strip(),
                    "start": w.get("start"),
                    "end": w.get("end"),
                })
        out["words"] = words
    return out


# ============================================================
# FastAPI app
# ============================================================
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import Optional
import hmac

worker_app = FastAPI(title="TTS Worker", version="1.0.0")

_WORKER_TOKEN_ENV = "AR_TTS_WORKER_TOKEN"


def _configured_worker_token() -> str:
    return (
        os.environ.get(_WORKER_TOKEN_ENV, "").strip()
        or os.environ.get("AR_WORKER_TOKEN", "").strip()
    )


@worker_app.middleware("http")
async def _require_tts_worker_token(request: Request, call_next):
    """Enforce loopback bearer/API token auth when configured via env token."""
    expected = _configured_worker_token()
    if expected:
        client = request.client
        if client is not None and client.host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            return JSONResponse(status_code=403, content={"detail": "forbidden"})
        candidates: list[str] = []
        for header_name in ("X-AR-Worker-Token", "X-TTS-API-Token"):
            val = request.headers.get(header_name, "").strip()
            if val:
                candidates.append(val)
        auth = request.headers.get("Authorization", "").strip()
        if auth.lower().startswith("bearer "):
            bearer = auth[7:].strip()
            if bearer:
                candidates.append(bearer)
        if not any(hmac.compare_digest(candidate, expected) for candidate in candidates):
            return JSONResponse(status_code=401, content={"detail": "unauthorized"})
    return await call_next(request)


class InferRequest(BaseModel):
    text: str
    params: dict = {}

    @field_validator("text")
    @classmethod
    def text_not_empty_or_too_long(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Text must not be empty")
        if len(v) > 50000:
            raise ValueError(f"Text too long ({len(v)} chars, max 50000)")
        return v


class TranscribeRequest(BaseModel):
    audio_path: str
    size: str = "base"
    word_timestamps: bool = False
    language: Optional[str] = None
    task: str = "transcribe"  # "transcribe" or "translate"
    initial_prompt: Optional[str] = None


@worker_app.get("/health")
async def health():
    vram_used = 0
    vram_total = 0
    try:
        import torch
        if torch.cuda.is_available():
            # Get VRAM for the device this worker uses
            dev_idx = 0
            if _device.startswith("cuda:"):
                try:
                    dev_idx = int(_device.split(":")[1])
                except (ValueError, IndexError):
                    dev_idx = 0
            # NOTE: memory_reserved is THIS process's PyTorch reserved cache only
            # (excludes other processes / non-PyTorch allocations). For true
            # device-wide free VRAM the manager uses nvidia-smi (detect_devices).
            vram_used = torch.cuda.memory_reserved(dev_idx) // (1024 * 1024)
            vram_total = torch.cuda.get_device_properties(dev_idx).total_memory // (1024 * 1024)
    except (ImportError, RuntimeError, AttributeError):
        pass

    return {
        "status": "dead" if _resources is not None and _resources.failure else ("ready" if _loaded else "idle"),
        "resource_cleanup_required": bool(_resources is not None and _resources.failure),
        "model": _model_name,
        "device": _device,
        "pid": os.getpid(),
        "loaded_sizes": sorted(_model_obj) if _model_name == "whisper" and isinstance(_model_obj, dict) else [],
        "vram_used_mb": vram_used,
        "vram_total_mb": vram_total,
    }


@worker_app.post("/load")
@_serialized_worker
def api_load():
    with _load_lock:
        try:
            load_model()
            return {"status": "loaded", "model": _model_name}
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            logger.error("Model load failed:\n%s", tb)
            # Release any GPU tensors a partial load already allocated so a
            # surviving worker doesn't strand VRAM before re-raising.
            _teardown_model_obj()
            raise HTTPException(status_code=500, detail=f"{e}\n{tb[-1000:]}")


@worker_app.post("/unload")
@_serialized_worker
def api_unload():
    unload_model()
    return {"status": "unloaded", "model": _model_name}


@worker_app.post("/infer")
@_serialized_worker
def api_infer(req: InferRequest):
    """Synchronous endpoint — FastAPI runs it in a thread pool,
    keeping the event loop free for /health checks during long inferences."""
    import numpy as np

    try:
        require_observed_runtime_content(_model_name)
    except TtsRuntimeContentError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    text_preview = req.text[:80] + "..." if len(req.text) > 80 else req.text
    logger.info("Received /infer request: text=%r", text_preview)

    with _load_lock:
        if not _loaded:
            # Auto-load on first inference
            try:
                load_model()
            except SpeechEffectDeferred as exc:
                raise HTTPException(status_code=503, detail=exc.as_detail()) from exc
            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                logger.error("Model load failed (auto-load on /infer):\n%s", tb)
                # Release any GPU tensors a partial load already allocated.
                _teardown_model_obj()
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to load model: {e}\n{tb[-1000:]}",
                )

    try:
        logger.info("Starting inference for model=%s ...", _model_name)
        infer_start = time.time()
        result = infer(req.text, req.params)

        # Bark returns (audio, sr, history); others return (audio, sr)
        if _model_name == "bark" and len(result) == 3:
            audio_data, sample_rate, bark_history = result
        else:
            audio_data, sample_rate = result
            bark_history = None

        logger.info("Inference complete in %.1fs (sr=%d, samples=%d)",
                    time.time() - infer_start, sample_rate, len(audio_data))

        # Encode numpy array as base64
        buf = io.BytesIO()
        np.save(buf, audio_data)
        audio_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

        response = {
            "audio_b64": audio_b64,
            "sample_rate": sample_rate,
            "dtype": str(audio_data.dtype),
        }

        # For bark, include updated history prompt
        if bark_history is not None:
            history_parts = []
            for arr in bark_history:
                hbuf = io.BytesIO()
                np.save(hbuf, np.array(arr) if not isinstance(arr, np.ndarray) else arr)
                history_parts.append(base64.b64encode(hbuf.getvalue()).decode("utf-8"))
            response["bark_history"] = history_parts
            del bark_history  # release GPU tensor references before responding

        # Free intermediate data so the finally block's empty_cache can
        # reclaim them. Drop only on the success path (they exist here).
        del audio_data, buf

        return JSONResponse(response)

    except SpeechEffectDeferred as exc:
        raise HTTPException(status_code=503, detail=exc.as_detail()) from exc
    except SpeechGenerationLimitError as exc:
        raise HTTPException(status_code=422, detail={
            'code': 'speech_generation_limit',
            'message': 'Speech reached its generation limit; shorten the speech chunk.',
        }) from exc
    except VibeVoiceReferenceError as exc:
        logger.warning(
            "Reference preparation rejected model=%s error=%s",
            _model_name,
            type(exc).__name__,
        )
        if _model_name != "vibevoice":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "reference_audio_invalid",
                    "message": "Reference audio is invalid",
                },
            ) from exc
        raise HTTPException(
            status_code=422,
            detail={
                "code": "vibevoice_reference_invalid",
                "message": "VibeVoice reference audio is invalid",
            },
        ) from exc
    except Exception as e:
        logger.error("Inference error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

    finally:
        # Release cached CUDA memory on BOTH the success and failure paths so a
        # failed generate() (OOM, bad params) does not leave fragmented/reserved
        # VRAM behind for the gateway's retries against this long-lived worker.
        # Guarded so it never masks the original exception.
        try:
            gc.collect()
            import torch as _t
            if _t.cuda.is_available():
                _t.cuda.empty_cache()
        except (ImportError, RuntimeError):
            pass


@worker_app.post("/whisper/{size}/load")
@_serialized_worker
def api_whisper_load(size: str):
    if _model_name != "whisper":
        raise HTTPException(status_code=400, detail="Not a Whisper worker")
    _get_whisper_model(size)
    return {"status": "loaded", "size": size}


@worker_app.post("/whisper/{size}/unload")
@_serialized_worker
def api_whisper_unload(size: str):
    if _model_name != "whisper":
        raise HTTPException(status_code=400, detail="Not a Whisper worker")
    with _load_lock:
        if isinstance(_model_obj, dict):
            _model_obj.pop(size, None)
        _whisper_access_times.pop(size, None)
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    _release_model_resources("whisper:" + size)
    return {"status": "unloaded", "size": size}


@worker_app.post("/transcribe")
@_serialized_worker
def api_transcribe(req: TranscribeRequest):
    """Whisper transcription endpoint (only for whisper workers)."""
    if _model_name != "whisper":
        raise HTTPException(status_code=400, detail="Not a whisper worker")

    from agent_rocko.speech_verification import validate_recognizer_language, RecognizerChoiceError
    try:
        validate_recognizer_language(req.size, req.language, task=req.task)
    except RecognizerChoiceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        require_observed_runtime_content("whisper")
    except TtsRuntimeContentError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Validate audio path is within allowed directories (output, voices, projects)
    audio_path = Path(req.audio_path).resolve()
    _allowed = (OUTPUT_DIR.resolve(), VOICE_DIR.resolve(), PROJECTS_OUTPUT.resolve())
    if not any(audio_path.is_relative_to(base) for base in _allowed):
        raise HTTPException(status_code=400, detail="Audio path must be in output, voices, or projects directory")
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    if not _loaded:
        try:
            load_model()
        except SpeechEffectDeferred as exc:
            raise HTTPException(status_code=503, detail=exc.as_detail()) from exc
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to load whisper: {e}")

    try:
        result = transcribe(
            str(audio_path), req.size, req.word_timestamps,
            req.language, req.task, req.initial_prompt,
        )
        return result
    except SpeechEffectDeferred as exc:
        raise HTTPException(status_code=503, detail=exc.as_detail()) from exc
    except Exception as e:
        logger.error("Transcribe error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# Main entry point
# ============================================================
def main():
    global _model_name, _device, _precision, _resources

    parser = argparse.ArgumentParser(description="TTS Worker Server")
    parser.add_argument("--model", required=True, help="Model to load (kokoro, xtts, etc.)")
    parser.add_argument("--port", type=int, required=True, help="Port to listen on")
    parser.add_argument("--device", default="cuda:0", help="CUDA device (cuda:0, cuda:1, cpu)")
    parser.add_argument("--precision", default=None, choices=["fp32", "fp16", "bf16"],
                        help="Weight precision (default: auto per model)")
    parser.add_argument("--preload", action="store_true", help="Load model immediately on startup")
    args = parser.parse_args()

    _model_name = args.model
    _device = args.device
    _precision = args.precision

    # Authorization precedes source activation, Torch/device probing, optional
    # imports, and uvicorn startup. A direct CLI launch cannot bypass the same
    # component/content boundary enforced by the gateway.
    require_observed_runtime_content(_model_name)

    _resources = SpeechWorkerResources.from_environment(_model_name)

    # Inject only the AR-managed optional source tree into direct Python.
    _activate_ar_runtime(_model_name)

    logger.info("Starting worker: model=%s port=%d device=%s", _model_name, args.port, _device)

    # Log the actual physical GPU so the user can verify the right card was selected.
    # After CUDA_VISIBLE_DEVICES filtering, cuda:0 could be any physical GPU.
    if _device.startswith("cuda"):
        try:
            import torch
            if torch.cuda.is_available():
                gpu_name = torch.cuda.get_device_name(0)
                vram_mb = torch.cuda.get_device_properties(0).total_memory // (1024 * 1024)
                vis = os.environ.get("CUDA_VISIBLE_DEVICES", "all")
                logger.info("Physical GPU: %s (%d MB) [CUDA_VISIBLE_DEVICES=%s]",
                            gpu_name, vram_mb, vis)
        except Exception as e:
            logger.warning("Could not identify physical GPU: %s", e)

    if args.preload:
        load_model()

    import uvicorn
    try:
        uvicorn.run(worker_app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        if _resources is not None:
            _resources.stop_heartbeat()


if __name__ == "__main__":
    main()
