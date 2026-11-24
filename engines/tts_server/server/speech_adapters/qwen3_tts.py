"""Qwen3-TTS 12 Hz (Alibaba Qwen, Apache-2.0): cloning, preset voices and voice design.

One adapter serves every Qwen3-TTS checkpoint. The registry entry's
``qwen3_mode`` selects the generation path:

* ``base``   -- clone from reference audio plus its exact transcript
                (or the speaker embedding alone when no transcript is given);
* ``custom`` -- built-in speakers, optionally steered by an instruction;
* ``design`` -- a new voice described in natural language.

Uses AR's adapted ``qwen-tts`` on the shared transformers.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from agent_rocko.tts_engine_registry import TTS_ENGINES

# ISO 639-1 -> the language names Qwen3-TTS expects.
_LANGUAGES = {
    "zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean", "de": "German",
    "fr": "French", "ru": "Russian", "pt": "Portuguese", "es": "Spanish", "it": "Italian",
}


def _language(params: dict) -> str:
    value = str(params.get("language") or "auto").strip()
    code = value.lower().split("-")[0]
    if code == "auto":
        return "Auto"
    if code in _LANGUAGES:
        return _LANGUAGES[code]
    return value[:1].upper() + value[1:].lower()


class Qwen3TTSAdapter:
    parts = ("model",)

    def load(self, ctx) -> Any:
        import torch
        from qwen_tts import Qwen3TTSModel

        entry = TTS_ENGINES[ctx.model]
        # Trained in bf16 (fp16 overflows); CPUs without bf16 kernels use fp32.
        dtype = torch.bfloat16 if ctx.device.startswith("cuda") else torch.float32
        return Qwen3TTSModel.from_pretrained(
            str(ctx.models_dir / entry["setup"]["weights_dir"]),
            device_map=ctx.device, dtype=dtype, attn_implementation="sdpa")

    def infer(self, ctx, model, text: str, params: dict) -> tuple:
        mode = TTS_ENGINES[ctx.model]["qwen3_mode"]

        def value(name, default):
            return default if params.get(name) is None else params[name]

        sampling = {
            "temperature": float(value("temperature", 0.9)),
            "top_p": float(value("top_p", 1.0)),
            "top_k": int(value("top_k", 50)),
            "repetition_penalty": float(value("repetition_penalty", 1.05)),
            # 12.5 codec frames per second; ~4 frames per character covers slow CJK
            # speech while stopping a run that never emits EOS (default is 8192).
            "max_new_tokens": min(2048, 64 + 4 * len(text)),
        }
        if sampling["temperature"] == 0:
            # AR advertises zero as greedy decoding. Qwen otherwise defaults
            # both the talker and residual predictor to sampling, for which
            # Transformers requires a positive temperature. Neutral unused
            # temperatures also keep its generation-config validation valid.
            sampling.update(do_sample=False, subtalker_dosample=False,
                            temperature=1.0, subtalker_temperature=1.0)
        seed = int(value("seed", 0))
        if seed:
            import torch
            torch.manual_seed(seed)
        language = _language(params)
        instruction = str(params.get("voice_description") or "").strip()
        if mode == "base":
            with ctx.reference_audio(params) as reference:
                if not reference:
                    raise ValueError("Qwen3-TTS Base clones a voice: choose a reference voice")
                reference_text = str(params.get("reference_text") or "").strip()
                wavs, rate = model.generate_voice_clone(
                    text=text, language=language, ref_audio=reference,
                    ref_text=reference_text or None, x_vector_only_mode=not reference_text,
                    **sampling)
        elif mode == "custom":
            speaker = str(params.get("voice") or TTS_ENGINES[ctx.model]["voice_extras"]["default_voice"])
            wavs, rate = model.generate_custom_voice(
                text=text, speaker=speaker, language=language, instruct=instruction or None, **sampling)
        elif mode == "design":
            if not instruction:
                raise ValueError("Qwen3-TTS VoiceDesign needs a voice description")
            wavs, rate = model.generate_voice_design(
                text=text, instruct=instruction, language=language, **sampling)
        else:
            raise ValueError(f"unknown Qwen3-TTS mode {mode!r}")
        return np.asarray(wavs[0], dtype=np.float32).reshape(-1), int(rate)

    def teardown(self, ctx, model) -> None:
        return None


ADAPTER = Qwen3TTSAdapter()
