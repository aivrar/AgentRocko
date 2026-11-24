"""Breeze TTS 2: 3B English/Chinese speech with cloning, voice design and inline events.

Uses AR's adapted ``breeze-tts`` (BreezeBlue inference code under the
``breeze_tts`` namespace) and ``qwen-tts`` (the Qwen3-TTS 12 Hz audio
tokenizer bundled in the checkpoint) on the shared transformers. Runs the
eager streaming path; CUDA-graph fast paths stay off until qualified per GPU.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

WEIGHTS_DIR = "breeze-tts-2"
_MAX_REFERENCE_TEXT = 2000


def generation_options(params: dict) -> dict:
    def value(name, default):
        return default if params.get(name) is None else params[name]
    temperature = float(value("temperature", 0.9))
    sampling = temperature > 0
    return {
        "depth_decoder_do_sample": sampling,
        "depth_decoder_temperature": temperature if sampling else 1.0,
        "depth_decoder_top_p": 1.0, "depth_decoder_top_k": 50,
        "do_sample": sampling, "temperature": temperature if sampling else 1.0,
        "top_p": float(value("top_p", 1.0)), "top_k": int(value("top_k", 50)),
        "max_new_tokens": 750,
    }


@dataclass
class BreezeState:
    tokenizer: Any
    model: Any
    audio_tokenizer: Any
    runtime: Any


class BreezeAdapter:
    parts = ("model", "codec")

    def load(self, ctx) -> BreezeState:
        from breeze_tts.infer.runtime import load_runtime, update_generation_config_for_breeze
        from breeze_tts.models.fast_streaming import FastBreezeStreamingRuntime, FastStreamingConfig

        tokenizer, model, audio_tokenizer = load_runtime(
            ctx.models_dir / WEIGHTS_DIR, device=ctx.device_for("model"),
            audio_device=ctx.device_for("codec"), attn_implementation="eager")
        update_generation_config_for_breeze(model)
        runtime = FastBreezeStreamingRuntime(
            model, audio_tokenizer,
            FastStreamingConfig(max_new_tokens=1500, max_seq_len=2048, fast_all=False,
                                repetition_penalty=1.1),
            tokenizer=tokenizer)
        return BreezeState(tokenizer, model, audio_tokenizer, runtime)

    def infer(self, ctx, state: BreezeState, text: str, params: dict) -> tuple:
        from breeze_tts.infer.runtime import set_all_seeds, update_generation_config_for_breeze
        from breeze_tts.infer.templates import get_template, prepare_inputs, select_template_name

        def value(name, default):
            return default if params.get(name) is None else params[name]

        update_generation_config_for_breeze(state.model, generation_options(params))
        request: dict[str, Any] = {"id": "ar", "text": text, "speaker": "S0"}
        instruction = str(params.get("voice_description") or "").strip()
        if instruction:
            request["instruction"] = instruction
        seed = int(value("seed", 0)) or 42
        with ctx.reference_audio(params) as reference:
            if reference:
                reference_text = str(params.get("reference_text") or "").strip()
                if not reference_text:
                    raise ValueError("Breeze voice cloning needs reference_text: the exact words "
                                     "spoken in the reference audio")
                request["ref_audio_path"] = reference
                request["ref_text"] = reference_text[:_MAX_REFERENCE_TEXT]
            set_all_seeds(seed)
            inputs = prepare_inputs(
                state.tokenizer, state.audio_tokenizer, state.model, [request],
                get_template(select_template_name(request)),
                guidance_scale=float(value("cfg_scale", 1.0)),
                guidance_scale_ref=None, guidance_scale_ins=None)
            chunks = [np.asarray(chunk.audio, dtype=np.float32).reshape(-1)
                      for chunk in state.runtime.iter_audio_chunks(inputs, request_id="ar", seed=seed)]
        if not chunks:
            raise RuntimeError("Breeze produced no audio")
        return np.concatenate(chunks), int(state.runtime.sample_rate)

    def teardown(self, ctx, state: BreezeState) -> None:
        return None


ADAPTER = BreezeAdapter()
