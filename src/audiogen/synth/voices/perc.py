"""Percussion voices — kick, snare, hat with proper drum modeling.

The previous versions were too primitive (kick = sine, snare = noise + tone,
hat = white noise) which made every recipe's drums sound the same. This
rewrite layers physical components per drum:

  - **KickVoice**: pitch-swept sine + transient click. Click amount is
    parametric so 808-style trap kicks can have a hard slap and ambient
    kicks can stay soft.
  - **SnareVoice**: shell modes (190/330/470 Hz sines with separate decays)
    + snare-wires noise (HF bandpass with envelope) + a 2-3 ms transient.
    ``tension`` shifts the shell modes; ``wires_amount`` blends the noise.
  - **HatVoice**: bandpass-filtered noise (6-12 kHz) + 2-3 inharmonic sine
    partials (cymbal modes). ``openness`` controls decay so closed and
    open hats use the same Voice.

All three voices ignore ``freq`` (drum hits have their own internal pitch
content). All three are deterministic given the same ``rng``.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Voice


def _bandpass_constant(np, x, sr, cutoff_hz: float, q: float):
    """RBJ bandpass biquad via scipy.signal.lfilter — vectorised constant
    cutoff. Used for hat noise shaping and snare wires."""
    from scipy.signal import lfilter
    f = max(20.0, min(sr * 0.45, float(cutoff_hz)))
    w0 = 2.0 * math.pi * f / sr
    cosw = math.cos(w0)
    sinw = math.sin(w0)
    alpha = sinw / (2.0 * max(0.5, float(q)))
    a0 = 1.0 + alpha
    b0 = alpha / a0
    b2 = -alpha / a0
    a1 = -2.0 * cosw / a0
    a2 = (1.0 - alpha) / a0
    return lfilter([b0, 0.0, b2], [1.0, a1, a2], x).astype(np.float32)


class KickVoice(Voice):
    """Pitch-swept sine kick + optional click transient.

    Body: sine sweep from ``f_start`` Hz down to ``f_end`` Hz with
    exp(-t * pitch_decay) shape. Amp envelope is exp(-t * amp_decay).
    Click: short noise burst (default ~3 ms) added at the attack with its
    own fast envelope. ``click_amount`` 0 disables click entirely (same
    behaviour as the old voice); 0.4 gives a strong slap (trap 808).

    Params:
      length_seconds=0.20
      f_start=120.0, f_end=50.0, pitch_decay=25.0
      amp_decay=12.0, click_amount=0.0, click_ms=3.0
    """
    kind = "perc"
    params_schema = {
        "length_seconds": 0.20,
        "f_start": 120.0, "f_end": 50.0, "pitch_decay": 25.0,
        "amp_decay": 12.0, "click_amount": 0.0, "click_ms": 3.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        n_k = min(int(float(p["length_seconds"]) * sr), n)
        if n_k <= 0:
            return np.zeros(n, dtype=np.float32)

        t = np.arange(n_k, dtype=np.float32) / sr
        f_start = float(p["f_start"])
        f_end = float(p["f_end"])
        p_decay = float(p["pitch_decay"])
        a_decay = float(p["amp_decay"])

        pitch_env = (f_start - f_end) * np.exp(-t * p_decay) + f_end
        phase = 2.0 * np.pi * np.cumsum(pitch_env / sr)
        body = np.sin(phase) * np.exp(-t * a_decay) * 0.6

        click_amount = max(0.0, float(p["click_amount"]))
        if click_amount > 0:
            click_n = max(1, int(float(p["click_ms"]) / 1000.0 * sr))
            click_n = min(click_n, n_k)
            click_env = np.exp(-np.arange(click_n, dtype=np.float32) / sr * 800)
            click = (rng.uniform(-1, 1, click_n).astype(np.float32)
                     * click_env * click_amount * 0.5)
            body[:click_n] += click

        out = np.zeros(n, dtype=np.float32)
        out[:n_k] = body.astype(np.float32)
        return out


class SnareVoice(Voice):
    """Layered snare: shell modes + snare wires + transient.

    Shell modes are 3 sine partials at ``f_shell * (1, 1.74, 2.47)`` (the
    typical ratios of a tuned snare drum's first three head modes), each
    with its own decay rate (lowest decays slowest = body of the hit).
    Snare wires are HF bandpass noise (~3 kHz centered, gentle Q) with
    a slower amp envelope. Transient is a brief LF noise burst at attack.

    Params:
      length_seconds=0.18
      tension=1.0  (multiplies all shell-mode frequencies)
      f_shell=190.0  (fundamental of the lowest shell mode)
      shell_amount=0.45, wires_amount=0.55, transient_amount=0.30
      shell_decay=22.0, wires_decay=12.0
    """
    kind = "perc"
    params_schema = {
        "length_seconds": 0.18,
        "tension": 1.0, "f_shell": 190.0,
        "shell_amount": 0.45, "wires_amount": 0.55, "transient_amount": 0.30,
        "shell_decay": 22.0, "wires_decay": 12.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        n_s = min(int(float(p["length_seconds"]) * sr), n)
        if n_s <= 0:
            return np.zeros(n, dtype=np.float32)

        t = np.arange(n_s, dtype=np.float32) / sr
        tension = float(p["tension"])
        f_shell = float(p["f_shell"]) * tension
        shell_amount = float(p["shell_amount"])
        wires_amount = float(p["wires_amount"])
        transient_amount = float(p["transient_amount"])
        shell_decay = float(p["shell_decay"])
        wires_decay = float(p["wires_decay"])

        # Shell modes — three partials, decays speed up with frequency
        body = np.zeros(n_s, dtype=np.float32)
        for ratio, gain, decay_mult in (
            (1.00, 0.50, 1.00),
            (1.74, 0.32, 1.40),
            (2.47, 0.18, 1.85),
        ):
            f = f_shell * ratio
            sine = np.sin(2.0 * np.pi * f * t).astype(np.float32)
            env = np.exp(-t * shell_decay * decay_mult).astype(np.float32)
            body += gain * sine * env
        body *= shell_amount

        # Snare wires — HF bandpass noise with slower envelope
        noise = rng.uniform(-1, 1, n_s).astype(np.float32)
        wires = _bandpass_constant(np, noise, sr, 3500.0, 1.2)
        wires_env = np.exp(-t * wires_decay).astype(np.float32)
        wires *= wires_env * wires_amount * 1.6

        # Transient pop — short LF noise burst at attack
        if transient_amount > 0:
            tn = min(int(0.003 * sr), n_s)
            transient_env = np.exp(-np.arange(tn, dtype=np.float32) / sr * 600)
            transient = (rng.uniform(-1, 1, tn).astype(np.float32)
                         * transient_env * transient_amount * 0.6)
            body[:tn] += transient

        sig = (body + wires) * 0.55
        out = np.zeros(n, dtype=np.float32)
        out[:n_s] = sig.astype(np.float32)
        return out


class HatVoice(Voice):
    """Hi-hat: bandpass noise + inharmonic sine partials. Closed by default.

    Noise is bandpass-filtered to 8 kHz center (Q=1.5) then enveloped with
    exp(-t * decay_rate). Three inharmonic sine partials at 3.2/5.6/8.4 kHz
    add the metallic "ting" character.

    ``openness`` 0 = tight closed (~50 ms decay); 1 = wide open (~400 ms).

    Params:
      length_seconds=0.12  (max audible window — actual decay shorter)
      openness=0.0   (0..1 — controls decay rate)
      noise_amount=0.55, partials_amount=0.45
      bp_center=8000.0, bp_q=1.5
    """
    kind = "perc"
    params_schema = {
        "length_seconds": 0.12, "openness": 0.0,
        "noise_amount": 0.55, "partials_amount": 0.45,
        "bp_center": 8000.0, "bp_q": 1.5,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        openness = max(0.0, min(1.0, float(p["openness"])))
        # Closed = decay ~60/s (≈50 ms to e^-3); open = decay ~7.5/s (≈400 ms)
        decay_rate = 60.0 - openness * 52.5
        # Allow more ring-out time on open hats
        max_len = float(p["length_seconds"]) + openness * 0.3
        n_h = min(int(max_len * sr), n)
        if n_h <= 0:
            return np.zeros(n, dtype=np.float32)

        t = np.arange(n_h, dtype=np.float32) / sr
        env = np.exp(-t * decay_rate).astype(np.float32)

        # Bandpass-filtered noise core
        noise = rng.uniform(-1, 1, n_h).astype(np.float32)
        noise_bp = _bandpass_constant(
            np, noise, sr, float(p["bp_center"]), float(p["bp_q"]))
        noise_part = noise_bp * env * float(p["noise_amount"]) * 1.8

        # Inharmonic sine partials at high cymbal-mode ratios
        partials = np.zeros(n_h, dtype=np.float32)
        for f, gain in ((3200.0, 0.6), (5600.0, 0.4), (8400.0, 0.3)):
            partials += gain * np.sin(2.0 * np.pi * f * t).astype(np.float32)
        partials *= env * float(p["partials_amount"]) * 0.18

        sig = noise_part + partials
        out = np.zeros(n, dtype=np.float32)
        out[:n_h] = sig.astype(np.float32)
        return out
