"""SVFilter (state-variable, multi-mode) + EQ3Band (low / mid / high shelves).

Recipes use SVFilter when resonance or selectable filter modes are needed;
the smaller one-pole primitive remains a stable low-cost compatibility helper.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Effect


class SVFilter(Effect):
    """State-variable filter — selectable lowpass / highpass / bandpass /
    notch. Cheap (one biquad), resonance-aware. Cutoff and resonance can
    be scalar or per-sample arrays for modulation.

    Params:
      mode='lowpass'  ('lowpass' | 'highpass' | 'bandpass' | 'notch')
      cutoff_hz=2000  (scalar or array length n)
      resonance=0.7   (0.5 = flat; ~5 = self-oscillation)
    """
    name = "svfilter"
    params_schema = {"mode": "lowpass", "cutoff_hz": 2000.0, "resonance": 0.7}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        mode = str(p["mode"])
        cutoff = p["cutoff_hz"]
        q = float(p["resonance"])

        # Stereo support: process each channel independently.
        if x.ndim == 2:
            out = np.empty_like(x)
            out[:, 0] = self._process_mono(np, x[:, 0], sr, mode, cutoff, q)
            out[:, 1] = self._process_mono(np, x[:, 1], sr, mode, cutoff, q)
            return out
        return self._process_mono(np, x, sr, mode, cutoff, q)

    @staticmethod
    def _process_mono(np, x, sr, mode, cutoff, q):
        n = len(x)
        # Constant-cutoff fast path: convert to a standard RBJ biquad +
        # scipy.signal.lfilter (~10× faster than the per-sample SVF loop).
        if not hasattr(cutoff, "__len__"):
            from scipy.signal import lfilter
            import math as _math
            f = max(20.0, min(sr * 0.45, float(cutoff)))
            w0 = 2 * _math.pi * f / sr
            cosw = _math.cos(w0)
            sinw = _math.sin(w0)
            alpha = sinw / (2 * max(0.5, float(q)))
            a0 = 1 + alpha
            a1 = -2 * cosw / a0
            a2 = (1 - alpha) / a0
            if mode == "highpass":
                b0 = (1 + cosw) / 2 / a0
                b1 = -(1 + cosw) / a0
                b2 = (1 + cosw) / 2 / a0
            elif mode == "bandpass":
                b0 = alpha / a0
                b1 = 0.0
                b2 = -alpha / a0
            elif mode == "notch":
                b0 = 1.0 / a0
                b1 = -2 * cosw / a0
                b2 = 1.0 / a0
            else:  # lowpass
                b0 = (1 - cosw) / 2 / a0
                b1 = (1 - cosw) / a0
                b2 = (1 - cosw) / 2 / a0
            return lfilter([b0, b1, b2], [1.0, a1, a2], x).astype(np.float32)

        # Time-varying-cutoff fallback: per-sample SVF loop. Used by SFX
        # voices (riser sweep, whoosh sweep) — vectorising would need
        # per-sample coefficient tables; the bounded loop is clearer here.
        f = np.clip(np.asarray(cutoff, dtype=np.float32), 20.0, sr * 0.45)
        f1 = 2.0 * np.sin(np.pi * f / sr).astype(np.float32)
        damp = max(0.001, 2.0 / max(0.5, q) - 0.1)

        low = 0.0
        band = 0.0
        out = np.empty(n, dtype=np.float32)
        if mode == "highpass":
            for i in range(n):
                low = low + f1[i] * band
                high = float(x[i]) - low - damp * band
                band = f1[i] * high + band
                out[i] = high
        elif mode == "bandpass":
            for i in range(n):
                low = low + f1[i] * band
                high = float(x[i]) - low - damp * band
                band = f1[i] * high + band
                out[i] = band
        elif mode == "notch":
            for i in range(n):
                low = low + f1[i] * band
                high = float(x[i]) - low - damp * band
                band = f1[i] * high + band
                out[i] = high + low
        else:  # lowpass (default)
            for i in range(n):
                low = low + f1[i] * band
                high = float(x[i]) - low - damp * band
                band = f1[i] * high + band
                out[i] = low
        return out


class EQ3Band(Effect):
    """3-band EQ — low shelf / peaking mid / high shelf.

    Params:
      low_gain_db=0,  low_freq=200,
      mid_gain_db=0,  mid_freq=1500, mid_q=0.7,
      high_gain_db=0, high_freq=6000
    """
    name = "eq3band"
    params_schema = {
        "low_gain_db": 0.0, "low_freq": 200.0,
        "mid_gain_db": 0.0, "mid_freq": 1500.0, "mid_q": 0.7,
        "high_gain_db": 0.0, "high_freq": 6000.0,
    }

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)

        # Skip work entirely if all gains are 0
        if (p["low_gain_db"] == 0 and p["mid_gain_db"] == 0
                and p["high_gain_db"] == 0):
            return x

        if x.ndim == 2:
            out = np.empty_like(x)
            out[:, 0] = self._process_mono(np, x[:, 0], sr, p)
            out[:, 1] = self._process_mono(np, x[:, 1], sr, p)
            return out
        return self._process_mono(np, x, sr, p)

    @staticmethod
    def _process_mono(np, x, sr, p):
        # Apply each band as a biquad. For brevity we use the standard RBJ
        # biquad cookbook formulas.
        x = _biquad_low_shelf(np, x, sr, p["low_freq"], p["low_gain_db"])
        x = _biquad_peaking(np, x, sr, p["mid_freq"], p["mid_gain_db"], p["mid_q"])
        x = _biquad_high_shelf(np, x, sr, p["high_freq"], p["high_gain_db"])
        return x


# ── Biquad helpers (RBJ cookbook) ───────────────────────────────────
def _biquad_low_shelf(np, x, sr, freq, gain_db):
    if gain_db == 0:
        return x
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * math.pi * freq / sr
    cosw = math.cos(w0)
    sinw = math.sin(w0)
    S = 1.0
    alpha = sinw / 2 * math.sqrt((A + 1 / A) * (1 / S - 1) + 2)
    b0 = A * ((A + 1) - (A - 1) * cosw + 2 * math.sqrt(A) * alpha)
    b1 = 2 * A * ((A - 1) - (A + 1) * cosw)
    b2 = A * ((A + 1) - (A - 1) * cosw - 2 * math.sqrt(A) * alpha)
    a0 = (A + 1) + (A - 1) * cosw + 2 * math.sqrt(A) * alpha
    a1 = -2 * ((A - 1) + (A + 1) * cosw)
    a2 = (A + 1) + (A - 1) * cosw - 2 * math.sqrt(A) * alpha
    return _biquad_apply(np, x, b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def _biquad_high_shelf(np, x, sr, freq, gain_db):
    if gain_db == 0:
        return x
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * math.pi * freq / sr
    cosw = math.cos(w0)
    sinw = math.sin(w0)
    S = 1.0
    alpha = sinw / 2 * math.sqrt((A + 1 / A) * (1 / S - 1) + 2)
    b0 = A * ((A + 1) + (A - 1) * cosw + 2 * math.sqrt(A) * alpha)
    b1 = -2 * A * ((A - 1) + (A + 1) * cosw)
    b2 = A * ((A + 1) + (A - 1) * cosw - 2 * math.sqrt(A) * alpha)
    a0 = (A + 1) - (A - 1) * cosw + 2 * math.sqrt(A) * alpha
    a1 = 2 * ((A - 1) - (A + 1) * cosw)
    a2 = (A + 1) - (A - 1) * cosw - 2 * math.sqrt(A) * alpha
    return _biquad_apply(np, x, b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def _biquad_peaking(np, x, sr, freq, gain_db, q):
    if gain_db == 0:
        return x
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * math.pi * freq / sr
    cosw = math.cos(w0)
    sinw = math.sin(w0)
    alpha = sinw / (2 * q)
    b0 = 1 + alpha * A
    b1 = -2 * cosw
    b2 = 1 - alpha * A
    a0 = 1 + alpha / A
    a1 = -2 * cosw
    a2 = 1 - alpha / A
    return _biquad_apply(np, x, b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def _biquad_apply(np, x, b0, b1, b2, a1, a2):
    """Apply a normalized biquad through the vectorized SciPy filter."""
    from scipy.signal import lfilter
    return lfilter([b0, b1, b2], [1.0, a1, a2], x).astype(np.float32)
