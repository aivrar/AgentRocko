"""Physical-modeling voices — Karplus-Strong (plucked string) + Modal Bell.

Both are computationally cheap and produce convincing acoustic sounds the
subtractive engine can't easily mimic.
"""
from __future__ import annotations

from typing import Any, Mapping

from .base import Voice


class KarplusStrongVoice(Voice):
    """Karplus-Strong plucked string.

    A short noise burst feeds a delay line of length ``sr / freq`` samples.
    Each pass through the delay is low-pass-filtered (one-tap average) and
    attenuated by ``damping``. Higher damping → faster decay (more pluck-like).

    Params:
      damping=0.996, brightness=1.0  (initial noise spectrum tilt; 0=warm),
      pluck_position=0.5  (0..1, where on the string we pluck — affects spectrum)
    """
    kind = "tonal"
    params_schema = {"damping": 0.996, "brightness": 1.0, "pluck_position": 0.5}

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        damping = float(p["damping"])
        brightness = float(p["brightness"])

        delay_len = max(2, int(sr / max(freq, 1.0)))
        # Initial buffer = filtered white noise (brightness shapes the
        # spectrum: 1.0 = white, 0.0 = pink-ish, >1 = pre-emphasized highs)
        if rng is None:
            buf = (np.random.rand(delay_len) * 2 - 1).astype(np.float32)
        else:
            buf = rng.uniform(-1, 1, delay_len).astype(np.float32)
        if brightness != 1.0:
            # crude tilt — high-pass for >1, low-pass for <1
            for i in range(1, delay_len):
                buf[i] = brightness * buf[i] + (1 - brightness) * buf[i - 1]

        # Pluck-position: comb filter on the initial buffer (notches at
        # multiples of 1/pos relative to fundamental)
        pluck = max(0.05, min(0.95, float(p["pluck_position"])))
        offset = max(1, int(delay_len * pluck))
        buf[offset:] -= buf[:delay_len - offset] * 0.5

        out = np.empty(n, dtype=np.float32)
        # The classic Karplus-Strong loop: average two adjacent samples,
        # attenuate by damping, write back to the delay buffer.
        i_buf = 0
        prev = 0.0
        for i in range(n):
            cur = buf[i_buf]
            avg = 0.5 * (cur + prev) * damping
            out[i] = avg
            buf[i_buf] = avg
            prev = cur
            i_buf = (i_buf + 1) % delay_len

        # Normalize to ~peak 1.0 (initial noise burst can be loud)
        peak = float(np.max(np.abs(out)) or 1.0)
        if peak > 0:
            out /= peak
        return out


class ModalBellVoice(Voice):
    """Bell / glass / metal modes — sum of N decaying sines at inharmonic
    frequency ratios. The default partials follow a tuned-bell spectrum.

    Params:
      partials = [(ratio, gain, decay_seconds), ...]
        Default mimics a small struck bell.
    """
    kind = "tonal"
    params_schema = {
        "partials": (
            (1.0,  1.0,  2.5),    # fundamental
            (2.0,  0.5,  1.8),    # octave
            (2.4,  0.4,  1.3),    # inharmonic minor third
            (3.0,  0.3,  1.0),    # twelfth
            (4.2,  0.25, 0.7),    # bright inharmonic
            (5.4,  0.15, 0.5),
        ),
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)

        t = np.arange(n, dtype=np.float32) / sr
        out = np.zeros(n, dtype=np.float32)
        for ratio, gain, decay in p["partials"]:
            partial_freq = freq * float(ratio)
            decay_curve = np.exp(-t / max(0.05, float(decay))).astype(np.float32)
            out += float(gain) * np.sin(2 * np.pi * partial_freq * t).astype(np.float32) * decay_curve

        # Normalize
        peak = float(np.max(np.abs(out)) or 1.0)
        if peak > 0:
            out /= peak
        return out
