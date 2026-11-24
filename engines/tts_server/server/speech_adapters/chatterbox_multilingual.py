"""Chatterbox Multilingual: 23-language voice cloning (Resemble AI, MIT).

Uses the shared ``chatterbox-tts`` library's ``ChatterboxMultilingualTTS``.
The Chinese Cangjie map is normally fetched from the Hub at tokenizer start;
here it is read from the managed pack so synthesis stays offline.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

WEIGHTS_DIR = "chatterbox-multilingual"


def _language(params: dict, supported: dict) -> str:
    language = str(params.get("language") or "en").lower().split("-")[0]
    if language not in supported:
        raise ValueError(f"Chatterbox Multilingual does not support {language!r}; "
                         f"choose one of {', '.join(sorted(supported))}")
    return language


def _load_cangjie(tokenizer, path: Path) -> None:
    converter = getattr(tokenizer, "cangjie_converter", None)
    if converter is None or converter.word2cj or not path.is_file():
        return
    for entry in json.loads(path.read_text(encoding="utf-8")):
        word, code = entry.split("\t")[:2]
        converter.word2cj[word] = code
        converter.cj2word.setdefault(code, []).append(word)


class ChatterboxMultilingualAdapter:
    parts = ("model",)

    def load(self, ctx):
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        root = ctx.models_dir / WEIGHTS_DIR
        model = ChatterboxMultilingualTTS.from_local(root, device=ctx.device)
        _load_cangjie(model.tokenizer, root / "Cangjie5_TC.json")
        return model

    def infer(self, ctx, model, text: str, params: dict) -> tuple:
        from chatterbox.mtl_tts import SUPPORTED_LANGUAGES

        def value(name, default):
            return float(default if params.get(name) is None else params[name])

        with ctx.reference_audio(params) as prompt:
            wav = model.generate(
                text,
                language_id=_language(params, SUPPORTED_LANGUAGES),
                audio_prompt_path=prompt,
                exaggeration=value("exaggeration", 0.5),
                cfg_weight=value("cfg_weight", 0.5),
                temperature=value("temperature", 0.8),
                repetition_penalty=value("repetition_penalty", 2.0),
            )
        data = np.asarray(wav.detach().cpu().numpy() if hasattr(wav, "detach") else wav,
                          dtype=np.float32).squeeze()
        return data, model.sr

    def teardown(self, ctx, model) -> None:
        return None


ADAPTER = ChatterboxMultilingualAdapter()
