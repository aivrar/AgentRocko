"""Chatterbox Turbo: fast English voice cloning with paralinguistic tags (Resemble AI, MIT).

Uses the shared ``chatterbox-tts`` library's ``ChatterboxTurboTTS`` (GPT-2
backbone plus a one-step mean-flow decoder). Turbo ignores CFG and
exaggeration, so they are not offered.
"""

from __future__ import annotations

import numpy as np

WEIGHTS_DIR = "chatterbox-turbo"


class ChatterboxTurboAdapter:
    parts = ("model",)

    def load(self, ctx):
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        return ChatterboxTurboTTS.from_local(ctx.models_dir / WEIGHTS_DIR, device=ctx.device)

    def infer(self, ctx, model, text: str, params: dict) -> tuple:
        def value(name, default):
            return float(default if params.get(name) is None else params[name])

        with ctx.reference_audio(params) as prompt:
            wav = model.generate(
                text,
                audio_prompt_path=prompt,
                temperature=value("temperature", 0.8),
                top_p=value("top_p", 0.95),
                top_k=int(value("top_k", 1000)),
                repetition_penalty=value("repetition_penalty", 1.2),
            )
        data = np.asarray(wav.detach().cpu().numpy() if hasattr(wav, "detach") else wav,
                          dtype=np.float32).squeeze()
        return data, model.sr

    def teardown(self, ctx, model) -> None:
        return None


ADAPTER = ChatterboxTurboAdapter()
