"""Pad / texture / atmospheric voices.

  - **NoisePadVoice**: bandpass-filtered noise with formant-like resonances.
    Wash pads, breathy textures.
  - **SineStackVoice**: additive synthesis — sum of N sines at chosen ratios.
    Smooth pads, choir-ish, chord-stack drones (used by the legacy drone style).
  - **WavetableVoice**: single-cycle table lookup with optional table-position
    morph. Ships with a small built-in bank (sine, saw, square, triangle,
    hollow, vocal-Ah, vocal-Oo, glass).
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Voice


# ── Built-in wavetables (single cycle, 256 samples each) ────────────
def _wt_sine(n=256):
    import numpy as np
    return np.sin(2 * np.pi * np.arange(n) / n).astype(np.float32)


def _wt_saw(n=256):
    import numpy as np
    return (2 * np.arange(n) / n - 1).astype(np.float32)


def _wt_square(n=256):
    import numpy as np
    return np.where(np.arange(n) < n / 2, 1.0, -1.0).astype(np.float32)


def _wt_triangle(n=256):
    import numpy as np
    half = n // 2
    rise = np.linspace(-1, 1, half, dtype=np.float32)
    fall = np.linspace(1, -1, n - half, dtype=np.float32)
    return np.concatenate([rise, fall]).astype(np.float32)


def _wt_hollow(n=256):
    """Sine + 3rd + 5th odd harmonics — woody / hollow."""
    import numpy as np
    t = np.arange(n) / n
    return (np.sin(2 * np.pi * t)
            + 0.4 * np.sin(2 * np.pi * 3 * t)
            + 0.2 * np.sin(2 * np.pi * 5 * t)).astype(np.float32) * 0.6


def _wt_vocal_ah(n=256):
    """Sum of partials weighted to mimic an "Ah" vowel."""
    import numpy as np
    t = np.arange(n) / n
    # Formants for Ah: ~700 Hz F1, ~1100 Hz F2 — but we're a single cycle so
    # just emphasize the corresponding harmonic indices.
    weights = [1.0, 0.9, 0.7, 0.5, 0.4, 0.3, 0.2, 0.15]
    sig = sum(w * np.sin(2 * np.pi * (i + 1) * t) for i, w in enumerate(weights))
    return (sig / max(float(np.max(np.abs(sig))), 1e-9)).astype(np.float32)


def _wt_vocal_oo(n=256):
    """Sum weighted toward low harmonics — "Oo" vowel."""
    import numpy as np
    t = np.arange(n) / n
    weights = [1.0, 1.0, 0.8, 0.4, 0.2, 0.1, 0.05]
    sig = sum(w * np.sin(2 * np.pi * (i + 1) * t) for i, w in enumerate(weights))
    return (sig / max(float(np.max(np.abs(sig))), 1e-9)).astype(np.float32)


def _wt_glass(n=256):
    """Inharmonic partials for a glass-like timbre."""
    import numpy as np
    t = np.arange(n) / n
    sig = (np.sin(2 * np.pi * t) + 0.3 * np.sin(2 * np.pi * 2.4 * t)
           + 0.15 * np.sin(2 * np.pi * 3.7 * t))
    return (sig / max(float(np.max(np.abs(sig))), 1e-9)).astype(np.float32)


# Lazy-built table cache (numpy is imported on first use)
_TABLE_BUILDERS = {
    "sine": _wt_sine, "saw": _wt_saw, "square": _wt_square,
    "triangle": _wt_triangle, "hollow": _wt_hollow,
    "vocal_ah": _wt_vocal_ah, "vocal_oo": _wt_vocal_oo, "glass": _wt_glass,
}
_TABLE_CACHE: dict[str, "object"] = {}


def _table(name: str):
    if name not in _TABLE_CACHE:
        builder = _TABLE_BUILDERS.get(name) or _TABLE_BUILDERS["sine"]
        _TABLE_CACHE[name] = builder()
    return _TABLE_CACHE[name]


def _adsr(np, n, sr, a, d, s, r):
    a_n = max(1, int(a * sr))
    d_n = max(1, int(d * sr))
    r_n = max(1, int(r * sr))
    s_n = max(1, n - a_n - d_n - r_n)
    env = np.empty(a_n + d_n + s_n + r_n, dtype=np.float32)
    env[:a_n] = np.linspace(0, 1, a_n, dtype=np.float32)
    env[a_n:a_n + d_n] = np.linspace(1, s, d_n, dtype=np.float32)
    env[a_n + d_n:a_n + d_n + s_n] = s
    env[a_n + d_n + s_n:] = np.linspace(s, 0, r_n, dtype=np.float32)
    return env[:n]


class NoisePadVoice(Voice):
    """Pink-ish noise → narrow bandpass at ``freq`` → ADSR.

    Useful for breath / wash / wind-textured pads. ``q`` controls bandwidth
    (higher = more pitched, lower = more washy).

    Params:
      q=8.0,
      attack=0.5, decay=1.0, sustain=0.7, release=1.0
    """
    kind = "tonal"
    params_schema = {
        "q": 8.0,
        "attack": 0.5, "decay": 1.0, "sustain": 0.7, "release": 1.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        q = max(1.0, float(p["q"]))

        # White noise → 1-pole pink-ish smoothing → bandpass via biquad-style
        # 2-pole resonator centered on `freq`.
        if rng is None:
            noise = (np.random.rand(n) * 2 - 1).astype(np.float32)
        else:
            noise = rng.uniform(-1, 1, n).astype(np.float32)

        # 2-pole resonant bandpass via scipy.signal.lfilter (vectorised —
        # ~50× faster than the per-sample biquad loop).
        from scipy.signal import lfilter
        w0 = 2 * math.pi * freq / sr
        cosw = math.cos(w0)
        sinw = math.sin(w0)
        alpha = sinw / (2 * q)
        a0 = 1 + alpha
        b0 = alpha / a0
        b2 = -alpha / a0
        a1 = -2 * cosw / a0
        a2 = (1 - alpha) / a0
        out = lfilter([b0, 0.0, b2], [1.0, a1, a2], noise).astype(np.float32)

        # Scale up — bandpass output is quiet
        out *= 8.0
        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return out * env


class SineStackVoice(Voice):
    """Additive — sum of N sines at given (ratio, gain, phase) triples.

    Default mimics the legacy drone-style chord stack (root + 5th + octave
    + 12th). Override ``partials`` for any harmonic spectrum.

    Params:
      partials = [(ratio, gain, phase_radians), ...]  default: 4-partial drone
      attack=0.5, decay=0.5, sustain=0.9, release=1.0
    """
    kind = "tonal"
    params_schema = {
        "partials": (
            (1.0,  1.0, 0.0),
            (1.5,  0.6, 0.0),
            (2.0,  0.5, 0.0),
            (3.0,  0.3, 0.0),
        ),
        "attack": 0.5, "decay": 0.5, "sustain": 0.9, "release": 1.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        t = np.arange(n, dtype=np.float32) / sr
        out = np.zeros(n, dtype=np.float32)
        for ratio, gain, phase in p["partials"]:
            out += float(gain) * np.sin(
                2 * np.pi * (freq * float(ratio)) * t + float(phase)
            ).astype(np.float32)
        # Normalize so partial-sum doesn't explode
        peak = float(np.max(np.abs(out)) or 1.0)
        if peak > 1.0:
            out /= peak
        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return out * env


class WavetableVoice(Voice):
    """Pick one of the built-in wavetables and play it as the oscillator.

    ``table`` is one of: sine, saw, square, triangle, hollow, vocal_ah,
    vocal_oo, glass. Single-cycle table sampled with linear interpolation.

    Params:
      table='vocal_ah',
      attack=0.02, decay=0.2, sustain=0.7, release=0.3
    """
    kind = "tonal"
    params_schema = {
        "table": "vocal_ah",
        "attack": 0.02, "decay": 0.2, "sustain": 0.7, "release": 0.3,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        wt = _table(str(p["table"]))
        L = wt.shape[0]
        # Phase advance per sample = freq * L / sr (in table-index units)
        phase_step = float(freq) * L / sr
        idx = (np.arange(n, dtype=np.float32) * phase_step) % L
        i0 = idx.astype(np.int32)
        i1 = (i0 + 1) % L
        frac = idx - i0
        out = (wt[i0] * (1 - frac) + wt[i1] * frac).astype(np.float32)
        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return out * env
