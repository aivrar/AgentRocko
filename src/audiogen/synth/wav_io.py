"""Pure-stdlib 16-bit PCM WAV writer.

The writer normalizes to ±0.999 peak before quantizing to int16 so loud
renders do not clip. Mono inputs are duplicated to stereo automatically.
"""
from __future__ import annotations

import wave
from pathlib import Path

from audiogen.setup.paths import SAMPLE_RATE


# ── WAV writer (pure stdlib, no scipy) ──────────────────────────────
def _write_wav(out_path: Path, samples_stereo_f32, sample_rate: int = SAMPLE_RATE) -> None:
    """Write a stereo float32 numpy array as 16-bit PCM WAV."""
    import numpy as np
    # Normalize to ±1 then convert to int16
    arr = np.asarray(samples_stereo_f32, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=-1)
    # One Inf would scale the whole file to silence and NaN has no int16 value.
    if not np.all(np.isfinite(arr)):
        raise ValueError("Audio samples contain non-finite values")
    peak = float(np.max(np.abs(arr))) or 1.0
    if peak > 0.999:
        arr = arr / peak * 0.96
    pcm = (arr * 32767.0).clip(-32767, 32767).astype("<i2")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
