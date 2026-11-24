"""Underdog Bark 3.0 Clean: disfluency-removing English ASR (Parakeet-TDT 0.6B).

The weights ship entropy-coded (``model.bark``, format bark-levels-v2/v3).
They are decoded in memory at load into the shared transformers
``ParakeetForTDT``; the Parakeet processor files come from the same managed
pack, so nothing is fetched at runtime. Decoding follows ConwayResearch's
``bark_loader.py`` (CC-BY-4.0) exactly: the decoded weights are the evaluated
weights.

This is an ASR backend hosted by the Whisper worker: it is selected wherever a
Whisper size is accepted (verification, subtitles, transcription).
"""

from __future__ import annotations

import json
import lzma
from pathlib import Path
from typing import Any

import numpy as np

_COLUMN_CLASSES = 16
_SAMPLE_RATE = 16000
_FORMATS = ("bark-levels-v2", "bark-levels-v3")


def _unz(blob: bytes, flag: Any) -> bytes:
    return lzma.decompress(blob) if flag else blob


def _decode_codes(classes, counts, words, rows, cols):
    import constriction

    decoder = constriction.stream.stack.AnsCoder(words)
    codes = np.empty((rows, cols), np.uint8)
    for column_class in range(len(counts)):
        index = np.nonzero(classes == column_class)[0]
        model = constriction.stream.model.Categorical(
            counts[column_class] / counts[column_class].sum(), perfect=False)
        codes[:, index] = decoder.decode(model, rows * len(index)).reshape(len(index), rows).T
    return codes


def _levels_to_weights(levels, codes):
    k = levels.shape[1]
    levels = levels.astype(np.float32)
    magnitude = np.where(codes == 0, 0, np.where(codes <= k, codes, codes - k)).astype(np.int64)
    padded = np.concatenate([np.zeros((levels.shape[0], 1), np.float32), levels], 1)
    value = np.take_along_axis(padded, magnitude, 1)
    return np.where(codes > k, -value, value)


def decode_bark(path: Path) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Decode a .bark file into ``(numpy state dict, ParakeetTDTConfig dict)``."""
    import constriction

    raw = path.read_bytes()
    header_size = int.from_bytes(raw[:8], "little")
    if not 0 < header_size < min(len(raw), 64 * 1024 * 1024):
        raise ValueError("Underdog weights have an invalid header")
    head = json.loads(raw[8:8 + header_size])
    if head.get("format") not in _FORMATS:
        raise ValueError(f"unsupported Underdog weight format {head.get('format')!r}")
    position = 8 + header_size
    state: dict[str, np.ndarray] = {}
    for entry in head["index"]:
        shape = entry["shape"]
        kind = entry["k"]
        if kind == "levels2":
            k, rows, cols = entry["K"], shape[0], int(np.prod(shape[1:]))
            levels = np.frombuffer(_unz(raw[position:position + entry["lev"]], entry.get("zl")),
                                   np.float16).reshape(rows, k)
            position += entry["lev"]
            meta = raw[position:position + entry["meta"]]
            position += entry["meta"]
            packed = (cols * 4 + 7) // 8
            bits = np.unpackbits(np.frombuffer(meta[:packed], np.uint8))[:cols * 4].reshape(cols, 4)
            classes = np.packbits(np.concatenate([np.zeros((cols, 4), np.uint8), bits], 1), axis=1)[:, 0]
            counts = np.frombuffer(meta[packed:], np.uint32).reshape(
                _COLUMN_CLASSES, 2 * k + 1).astype(np.float64)
            words = np.frombuffer(raw[position:position + entry["b"]], np.uint32).copy()
            position += entry["b"]
            codes = _decode_codes(classes, counts, words, rows, cols)
            state[entry["n"]] = _levels_to_weights(levels, codes).reshape(shape)
        elif kind.startswith("ansint"):
            bits = int(kind[6:])
            scale = np.frombuffer(_unz(raw[position:position + entry["s"]], entry.get("zs")),
                                  np.float16).astype(np.float32)
            position += entry["s"]
            counts = np.frombuffer(raw[position:position + entry["meta"]], np.uint32).astype(np.float64)
            position += entry["meta"]
            words = np.frombuffer(raw[position:position + entry["b"]], np.uint32).copy()
            position += entry["b"]
            model = constriction.stream.model.Categorical(counts / counts.sum(), perfect=False)
            symbols = constriction.stream.stack.AnsCoder(words).decode(model, int(np.prod(shape)))
            quantized = (symbols - (2 ** (bits - 1) - 1)).astype(np.float32)
            state[entry["n"]] = (quantized.reshape(len(scale), -1) * scale[:, None]).reshape(shape)
        elif kind == "raw":
            dtype = {"torch.int64": np.int64, "torch.int32": np.int32}.get(entry["dtype"], np.float16)
            state[entry["n"]] = np.frombuffer(
                _unz(raw[position:position + entry["b"]], entry.get("zr")), dtype).copy().reshape(shape)
            position += entry["b"]
        else:
            raise ValueError(f"unknown Underdog tensor encoding {kind!r}")
    return state, json.loads(head["config"])


def _group_words(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join TDT sub-word tokens into words; a leading space starts a new word."""
    words: list[dict[str, Any]] = []
    for token in tokens:
        piece = str(token.get("token", ""))
        if not piece:
            continue
        starts_word = piece[0].isspace() or not words
        text = piece.strip()
        if not text:
            continue
        if starts_word:
            words.append({"word": text, "start": float(token["start"]), "end": float(token["end"])})
        else:
            words[-1]["word"] += text
            words[-1]["end"] = max(words[-1]["end"], float(token["end"]))
    return words


class UnderdogRecognizer:
    def __init__(self, model, processor):
        self.model, self.processor = model, processor

    def transcribe(self, audio_path: str, *, word_timestamps: bool = False,
                   language: str | None = None, task: str = "transcribe",
                   initial_prompt: str | None = None) -> dict[str, Any]:
        import soundfile
        import torch

        if task != "transcribe":
            raise ValueError("Underdog only transcribes; use Whisper to translate")
        if language and language.split("-")[0].lower() != "en":
            raise ValueError("Underdog recognizes English only; use Whisper for other languages")
        wave, rate = soundfile.read(audio_path, dtype="float32", always_2d=True)
        wave = wave.mean(axis=1)
        if rate != _SAMPLE_RATE:
            import soxr
            wave = soxr.resample(wave, rate, _SAMPLE_RATE)
        parameter = next(self.model.parameters())
        inputs = self.processor([wave.astype(np.float32)], sampling_rate=_SAMPLE_RATE,
                                return_tensors="pt", padding=True)
        inputs = {key: (value.to(parameter.device, parameter.dtype) if value.dtype.is_floating_point
                        else value.to(parameter.device)) for key, value in inputs.items()}
        with torch.inference_mode():
            output = self.model.generate(**inputs, return_dict_in_generate=True)
        sequence = output.sequences[0].cpu()
        result: dict[str, Any] = {"language": "en"}
        durations = getattr(output, "durations", None)
        if word_timestamps and durations is not None:
            text, timestamps = self.processor.decode(
                sequence.unsqueeze(0) if sequence.dim() == 1 else sequence,
                durations=durations.cpu(), skip_special_tokens=True)
            if isinstance(text, list):
                text = text[0]
            result["words"] = _group_words(timestamps[0])
        else:
            text = self.processor.batch_decode(output.sequences, skip_special_tokens=True)[0]
            if word_timestamps:
                result["words"] = []
        result["text"] = str(text).strip()
        return result


class UnderdogBackend:
    weights_file = "underdog/model.bark"
    processor_dir = "underdog-processor"

    def load(self, content_root: Path, device: str, logger) -> UnderdogRecognizer:
        import torch
        from transformers import AutoProcessor, GenerationConfig, ParakeetForTDT, ParakeetTDTConfig

        from transformers.initialization import no_init_weights

        state, config = decode_bark(Path(content_root) / self.weights_file)
        with no_init_weights():  # every weight is overwritten by the decoded state
            model = ParakeetForTDT(ParakeetTDTConfig.from_dict(config))
        missing, unexpected = model.load_state_dict(
            {name: torch.from_numpy(value).float() for name, value in state.items()}, strict=False)
        if unexpected or not all("num_batches_tracked" in name for name in missing):
            raise RuntimeError(f"Underdog weights do not match ParakeetForTDT: {missing[:3]} {unexpected[:3]}")
        del state
        processor_root = Path(content_root) / self.processor_dir
        model.generation_config = GenerationConfig.from_pretrained(processor_root, local_files_only=True)
        processor = AutoProcessor.from_pretrained(processor_root, local_files_only=True)
        model = model.eval().to(device=device, dtype=torch.float32)
        logger.info("Underdog ASR loaded on %s", device)
        return UnderdogRecognizer(model, processor)


ASR = UnderdogBackend()
