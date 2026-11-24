"""Modulation primitives + LFO-driven effects.

LFO and EnvelopeFollower are utility classes (not Effects); the others
(Tremolo, Vibrato, PanLFO, StereoWidener) are Effects that modulate amplitude
or pan via an internal LFO.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Effect


class LFO:
    """Low-frequency oscillator generator. Use ``render(n, sr)`` to produce
    an ndarray of length n in [bias-depth, bias+depth].

    shape: 'sine' | 'saw' | 'square' | 'triangle' | 'random'
    """
    def __init__(self, shape: str = "sine", rate_hz: float = 1.0,
                 depth: float = 1.0, phase: float = 0.0, bias: float = 0.0):
        self.shape = shape
        self.rate = float(rate_hz)
        self.depth = float(depth)
        self.phase = float(phase)
        self.bias = float(bias)

    def render(self, n: int, sr: int, rng=None):
        import numpy as np
        t = np.arange(n, dtype=np.float32) / sr
        if self.shape == "sine":
            sig = np.sin(2 * np.pi * self.rate * t + self.phase)
        elif self.shape == "saw":
            sig = 2 * ((t * self.rate + self.phase / (2 * np.pi))
                       - np.floor(t * self.rate + self.phase / (2 * np.pi))) - 1
        elif self.shape == "square":
            sig = np.sign(np.sin(2 * np.pi * self.rate * t + self.phase))
        elif self.shape == "triangle":
            ph = (t * self.rate + self.phase / (2 * np.pi)) % 1.0
            sig = np.where(ph < 0.5, 4 * ph - 1, 3 - 4 * ph)
        elif self.shape == "random":
            # Sample-and-hold random walk at `rate` Hz
            n_holds = max(2, int(self.rate * n / sr))
            if rng is None:
                holds = np.random.uniform(-1, 1, n_holds).astype(np.float32)
            else:
                holds = rng.uniform(-1, 1, n_holds).astype(np.float32)
            idx = np.linspace(0, n_holds - 1, n).astype(np.int32)
            sig = holds[idx]
        else:
            sig = np.zeros(n, dtype=np.float32)
        return (self.bias + self.depth * sig).astype(np.float32)


class EnvelopeFollower:
    """Returns a per-sample amplitude envelope of an input signal.
    Useful for sidechain ducking ("kick triggers low-cut on bass") or
    auto-wah-style filter modulation."""
    def __init__(self, attack_ms: float = 5.0, release_ms: float = 100.0):
        self.attack_ms = attack_ms
        self.release_ms = release_ms

    def process(self, x, sr: int):
        import numpy as np
        attack_a = math.exp(-1.0 / max(0.001, self.attack_ms / 1000.0 * sr))
        release_a = math.exp(-1.0 / max(0.001, self.release_ms / 1000.0 * sr))
        if x.ndim == 2:
            mono = (np.abs(x[:, 0]) + np.abs(x[:, 1])) * 0.5
        else:
            mono = np.abs(x)
        n = len(mono)
        out = np.empty(n, dtype=np.float32)
        e = 0.0
        for i in range(n):
            v = float(mono[i])
            a = attack_a if v > e else release_a
            e = a * e + (1 - a) * v
            out[i] = e
        return out


class Tremolo(Effect):
    """Amplitude modulation via an LFO.

    Params:
      rate_hz=4.0, depth=0.4, shape='sine'
    """
    name = "tremolo"
    params_schema = {"rate_hz": 4.0, "depth": 0.4, "shape": "sine"}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        n = x.shape[0]
        lfo = LFO(shape=str(p["shape"]), rate_hz=float(p["rate_hz"]),
                   depth=float(p["depth"]) / 2,
                   bias=1.0 - float(p["depth"]) / 2).render(n, sr)
        if x.ndim == 2:
            return np.stack([x[:, 0] * lfo, x[:, 1] * lfo], axis=-1)
        return x * lfo


class Vibrato(Effect):
    """Pitch modulation via short variable-delay line driven by an LFO.

    Params:
      rate_hz=5.0, depth_ms=2.0
    """
    name = "vibrato"
    params_schema = {"rate_hz": 5.0, "depth_ms": 2.0}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        rate = float(p["rate_hz"])
        depth = max(1, int(float(p["depth_ms"]) * sr / 1000.0))
        n = x.shape[0]

        # Vectorised: read each output sample from a delayed position in
        # the input. The delay trajectory is an LFO; with linear
        # interpolation, the whole vibrato is one NumPy gather.
        #
        # Early-sample handling: vibrato is a delay-based effect, so the
        # first ~depth samples have nothing to read (negative read_pos).
        # Pass them through dry instead of letting np.clip stick them at
        # input[0] (which would produce a DC click).
        t = np.arange(n, dtype=np.float32)
        delay_arr = depth * (1 + np.sin(2 * np.pi * rate * t / sr)) * 0.5 + 1
        raw_pos = t - delay_arr
        valid = raw_pos >= 0.0
        pos = np.clip(raw_pos, 0.0, n - 1.0001).astype(np.float32)
        i0 = pos.astype(np.int32)
        frac = pos - i0
        valid_f = valid.astype(np.float32)
        invalid_f = 1.0 - valid_f

        def _vib(ch):
            tap = (ch[i0] * (1 - frac) + ch[i0 + 1] * frac).astype(np.float32)
            return tap * valid_f + ch * invalid_f

        if x.ndim == 2:
            return np.stack([_vib(x[:, 0]), _vib(x[:, 1])], axis=-1)
        return _vib(x)


class PanLFO(Effect):
    """Pan modulation via an LFO. Always operates stereo (mono input is
    promoted).

    Params:
      rate_hz=0.25, depth=0.5, shape='sine'
    """
    name = "pan_lfo"
    params_schema = {"rate_hz": 0.25, "depth": 0.5, "shape": "sine"}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        n = x.shape[0]
        lfo = LFO(shape=str(p["shape"]), rate_hz=float(p["rate_hz"]),
                   depth=float(p["depth"]), bias=0.5).render(n, sr)
        if x.ndim == 1:
            mono = x
        else:
            mono = (x[:, 0] + x[:, 1]) * 0.5
        gain_l = (1 - lfo).astype(np.float32)
        gain_r = lfo.astype(np.float32)
        return np.stack([mono * gain_l, mono * gain_r], axis=-1)


class StereoWidener(Effect):
    """Mid/side widener — boost the side signal to widen the stereo image.

    Params:
      width=1.5  (1.0 = unchanged; 2.0 = double-wide; 0.0 = mono)
    """
    name = "stereo_widener"
    params_schema = {"width": 1.5}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        width = float(p["width"])
        if x.ndim == 1:
            stereo = np.stack([x, x], axis=-1)
        else:
            stereo = x
        L, R = stereo[:, 0], stereo[:, 1]
        mid = (L + R) * 0.5
        side = (L - R) * 0.5 * width
        return np.stack([mid + side, mid - side], axis=-1)
