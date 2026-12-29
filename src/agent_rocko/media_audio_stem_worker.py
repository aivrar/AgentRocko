"""Offline subprocess worker for optional `python-audio-separator` stem separation.

Reads one JSON request line from stdin, runs `audio_separator.separator.Separator`
strictly against pre-verified local weights (never downloading over the network),
and writes one JSON result line to stdout.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any


def _match_stem_name(filename: str, requested_stems: list[str]) -> str | None:
    lowered = filename.lower()
    # Check negative/instrumental tokens before positive stem tokens so
    # filenames like `song_no_vocals.wav` match `instrumental`, never `vocals`.
    if "instrumental" in requested_stems and (
        "no_vocals" in lowered
        or "(no vocals)" in lowered
        or "(instrumental)" in lowered
        or "_instrumental." in lowered
        or "-instrumental." in lowered
    ):
        return "instrumental"
    for stem in requested_stems:
        token = f"({stem.lower()})"
        if token in lowered or f"_{stem.lower()}." in lowered or f"-{stem.lower()}." in lowered:
            return stem
    return None


def run_job(spec: dict[str, Any]) -> dict[str, Any]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["AUDIO_SEPARATOR_OFFLINE"] = "1"

    source_path = Path(str(spec["source_path"])).resolve()
    output_dir = Path(str(spec["output_dir"])).resolve()
    model_dir = Path(str(spec["model_dir"])).resolve()
    model_filename = str(spec["model_filename"])
    requested_stems = [str(s).lower() for s in spec["stems"]]
    output_format = str(spec.get("output_format") or "wav").upper()
    device = str(spec.get("device") or "auto").lower()

    if not source_path.is_file():
        return {"ok": False, "error": "Source audio file not found"}
    if not (model_dir / model_filename).is_file():
        return {"ok": False, "error": f"Local model file missing: {model_filename}"}

    # Set CUDA_VISIBLE_DEVICES BEFORE importing audio_separator / torch / onnxruntime
    # so device visibility is respected on GPU initialization.
    use_autocast = device != "cpu"
    if device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
    elif device.startswith("cuda:"):
        os.environ["CUDA_VISIBLE_DEVICES"] = device.split(":", 1)[1]

    try:
        from audio_separator.separator import Separator
    except ImportError as exc:
        return {"ok": False, "error": f"audio_separator package is not installed: {exc}"}

    output_dir.mkdir(parents=True, exist_ok=True)

    separator = Separator(
        model_file_dir=str(model_dir),
        output_dir=str(output_dir),
        output_format=output_format,
        use_autocast=use_autocast,
    )
    separator.load_model(model_filename=model_filename)
    produced = separator.separate(str(source_path))

    stems: dict[str, str] = {}
    for item in produced or ():
        candidate = Path(item)
        if not candidate.is_absolute():
            candidate = output_dir / candidate
        if not candidate.is_file():
            continue
        matched = _match_stem_name(candidate.name, requested_stems)
        if matched and matched not in stems:
            stems[matched] = str(candidate.resolve())

    missing = [s for s in requested_stems if s not in stems]
    if missing:
        return {"ok": False, "error": f"Separator finished without requested stems: {missing}"}
    return {"ok": True, "stems": stems}


def main() -> int:
    raw = sys.stdin.readline()
    if not raw.strip():
        print(json.dumps({"ok": False, "error": "Empty worker request"}))
        return 1
    try:
        spec = json.loads(raw)
        result = run_job(spec)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
