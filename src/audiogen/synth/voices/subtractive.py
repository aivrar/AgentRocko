"""Subtractive synthesis voices — N detuned oscillators → resonant filter
with cutoff envelope → ADSR.

The workhorses for analog-flavored bass, lead, and pad sounds. Two flavors:
saw (PolyBLEP-corrected) and square (PolyBLEP with optional PWM). Both share
the same envelope structure; differences are in the oscillator only.

PolyBLEP (Polynomial Band-Limited Step) inserts a small polynomial
correction term at every saw drop / square edge, which cancels the
high-frequency aliasing the naive shapes would produce. The correction is
cheap (a couple of multiplies per sample where the discontinuity sits) and
audibly transformative — without it, leads above ~150 Hz sound harshly
digital.

Filter: state-variable lowpass with resonance and an opt-in cutoff envelope
(``filter_env_amount`` controls how many Hz the envelope adds to the static
cutoff at peak). When ``filter_env_amount=0`` the filter behaves like the
old static one-pole — recipes that don't opt in keep their character.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Voice


def _adsr(np, n: int, sr: int, a: float, d: float, s: float, r: float):
    """ADSR envelope of length ``n``. Sustain absorbs whatever's left
    after attack/decay/release, clamped to >= 1 sample so very short notes
    still produce a defined envelope."""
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


def _detune_offsets_cents(voices: int, spread_cents: float, np):
    """Symmetric detune offsets across N voices."""
    if voices <= 1:
        return np.array([0.0], dtype=np.float32)
    return np.linspace(-spread_cents, spread_cents, voices, dtype=np.float32)


def _polyblep_saw(np, t, freq, sr):
    """PolyBLEP-corrected sawtooth in [-1, +1].

    ``t`` is a sample-index array (0..n-1) cast to float; we use it to
    derive the running phase in [0, 1). The correction term is a quadratic
    polynomial applied on the two samples bracketing each phase wrap,
    which removes the worst aliasing harmonics.
    """
    dt = float(freq) / sr
    if dt <= 0:
        return np.zeros_like(t, dtype=np.float32)
    phase = (t * dt) % 1.0
    # Naive saw in [-1, +1]
    saw = (2.0 * phase - 1.0).astype(np.float32)
    # PolyBLEP correction at the discontinuity (phase wraps from ~1 → 0)
    # Apply +blep on samples just before the wrap, -blep on samples just after.
    near_end = phase > (1.0 - dt)
    if np.any(near_end):
        x = (phase[near_end] - 1.0) / dt   # in (-1, 0)
        saw[near_end] -= (x * x + 2.0 * x + 1.0).astype(np.float32)
    near_start = phase < dt
    if np.any(near_start):
        x = phase[near_start] / dt          # in (0, +1)
        saw[near_start] -= (-x * x + 2.0 * x - 1.0).astype(np.float32)
    return saw


def _polyblep_square(np, t, freq, sr, duty=None):
    """PolyBLEP-corrected square / pulse in [-1, +1].

    If ``duty`` is None, fixed 50% duty (square). If it's a per-sample
    array in (0, 1), variable-width pulse (PWM). Two BLEPs: one at phase 0
    (rising edge to +1), one at phase=duty (falling edge to -1).
    """
    dt = float(freq) / sr
    if dt <= 0:
        return np.zeros_like(t, dtype=np.float32)
    phase = (t * dt) % 1.0
    if duty is None:
        d = np.full_like(phase, 0.5, dtype=np.float32)
    else:
        d = np.clip(np.asarray(duty, dtype=np.float32), 0.05, 0.95)
    sig = np.where(phase < d, 1.0, -1.0).astype(np.float32)
    # Falling edge at phase=d
    near_d_after = (phase >= d) & (phase < d + dt)
    if np.any(near_d_after):
        x = (phase[near_d_after] - d[near_d_after]) / dt
        sig[near_d_after] -= (-x * x + 2.0 * x - 1.0).astype(np.float32)
    near_d_before = (phase < d) & (phase > d - dt)
    if np.any(near_d_before):
        x = (phase[near_d_before] - d[near_d_before]) / dt
        sig[near_d_before] += (x * x + 2.0 * x + 1.0).astype(np.float32)
    # Rising edge at phase=0 (i.e. phase wraps from ~1 → 0)
    near_zero_after = phase < dt
    if np.any(near_zero_after):
        x = phase[near_zero_after] / dt
        sig[near_zero_after] += (-x * x + 2.0 * x - 1.0).astype(np.float32)
    near_zero_before = phase > (1.0 - dt)
    if np.any(near_zero_before):
        x = (phase[near_zero_before] - 1.0) / dt
        sig[near_zero_before] -= (x * x + 2.0 * x + 1.0).astype(np.float32)
    return sig


def _resonant_lowpass(np, x, sr, cutoff_hz, q):
    """RBJ-cookbook 2-pole resonant lowpass via scipy.signal.lfilter.
    ``cutoff_hz`` may be a scalar or per-sample array; we use a constant
    cutoff per ~512-sample block (≈11 ms at 44.1k) for time-varying input,
    which is below pitch perception so envelope sweeps still sound smooth."""
    from scipy.signal import lfilter
    q = max(0.5, float(q))

    if not hasattr(cutoff_hz, "__len__"):
        f = max(20.0, min(sr * 0.45, float(cutoff_hz)))
        w0 = 2.0 * math.pi * f / sr
        cosw = math.cos(w0)
        sinw = math.sin(w0)
        alpha = sinw / (2.0 * q)
        a0 = 1.0 + alpha
        b0 = (1.0 - cosw) / 2.0 / a0
        b1 = (1.0 - cosw) / a0
        b2 = (1.0 - cosw) / 2.0 / a0
        a1 = -2.0 * cosw / a0
        a2 = (1.0 - alpha) / a0
        return lfilter([b0, b1, b2], [1.0, a1, a2], x).astype(np.float32)

    # Time-varying — block-by-block lfilter with state preserved.
    n = len(x)
    f_arr = np.clip(np.asarray(cutoff_hz, dtype=np.float32),
                       20.0, sr * 0.45)
    out = np.empty(n, dtype=np.float32)
    zi = np.zeros(2, dtype=np.float64)
    block = 512
    for start in range(0, n, block):
        end = min(start + block, n)
        f = float(np.mean(f_arr[start:end]))
        w0 = 2.0 * math.pi * f / sr
        cosw = math.cos(w0)
        sinw = math.sin(w0)
        alpha = sinw / (2.0 * q)
        a0 = 1.0 + alpha
        b0 = (1.0 - cosw) / 2.0 / a0
        b1 = (1.0 - cosw) / a0
        b2 = (1.0 - cosw) / 2.0 / a0
        a1 = -2.0 * cosw / a0
        a2 = (1.0 - alpha) / a0
        chunk_out, zi = lfilter([b0, b1, b2], [1.0, a1, a2],
                                   x[start:end], zi=zi)
        out[start:end] = chunk_out.astype(np.float32)
    return out


def _filter_envelope(np, n: int, sr: int, base_hz: float, env_amount_hz: float,
                       fa: float, fd: float, fs: float, fr: float):
    """Per-sample filter cutoff trajectory: base + env_amount * adsr(t).
    When ``env_amount_hz=0`` returns the scalar ``base_hz`` so the lfilter
    fast path engages."""
    if abs(env_amount_hz) < 1.0:
        return base_hz
    env = _adsr(np, n, sr, fa, fd, fs, fr)
    return base_hz + env_amount_hz * env


class SubtractiveSawVoice(Voice):
    """N detuned PolyBLEP saws → resonant lowpass with optional cutoff
    envelope → amp ADSR.

    Params:
      voices=3, detune_cents=10,
      cutoff_hz=2000, resonance=0.7,
      attack=0.01, decay=0.1, sustain=0.7, release=0.2,
      filter_attack=0.01, filter_decay=0.2, filter_sustain=0.5,
      filter_release=0.3, filter_env_amount=0.0
        (Hz of cutoff opening at envelope peak — 0 = static filter,
         positive opens up, negative closes down)
    """
    kind = "tonal"
    params_schema = {
        "voices": 3, "detune_cents": 10.0,
        "cutoff_hz": 2000.0, "resonance": 0.7,
        "attack": 0.01, "decay": 0.1, "sustain": 0.7, "release": 0.2,
        "filter_attack": 0.01, "filter_decay": 0.2, "filter_sustain": 0.5,
        "filter_release": 0.3, "filter_env_amount": 0.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        n_voices = max(1, int(p["voices"]))
        spread = float(p["detune_cents"])

        t = np.arange(n, dtype=np.float32)
        out = np.zeros(n, dtype=np.float32)
        for c in _detune_offsets_cents(n_voices, spread, np):
            f = freq * (2 ** (c / 1200.0))
            out += _polyblep_saw(np, t, f, sr) / n_voices

        cutoff = _filter_envelope(
            np, n, sr, float(p["cutoff_hz"]), float(p["filter_env_amount"]),
            float(p["filter_attack"]), float(p["filter_decay"]),
            float(p["filter_sustain"]), float(p["filter_release"]),
        )
        filtered = _resonant_lowpass(np, out, sr, cutoff, float(p["resonance"]))
        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return filtered * env


class SubtractiveSquareVoice(Voice):
    """PolyBLEP square / PWM pulse → resonant lowpass → amp ADSR.

    Params:
      pwm_rate_hz=4.0, pwm_depth=0.0
        (depth 0 = fixed 50% duty; 0.4 = wide PWM swing)
      cutoff_hz=2200, resonance=0.7,
      attack=0.01, decay=0.1, sustain=0.7, release=0.2,
      filter_attack=0.01, filter_decay=0.2, filter_sustain=0.5,
      filter_release=0.3, filter_env_amount=0.0
    """
    kind = "tonal"
    params_schema = {
        "pwm_rate_hz": 4.0, "pwm_depth": 0.0,
        "cutoff_hz": 2200.0, "resonance": 0.7,
        "attack": 0.01, "decay": 0.1, "sustain": 0.7, "release": 0.2,
        "filter_attack": 0.01, "filter_decay": 0.2, "filter_sustain": 0.5,
        "filter_release": 0.3, "filter_env_amount": 0.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        pwm_rate = float(p["pwm_rate_hz"])
        pwm_depth = float(p["pwm_depth"])

        t = np.arange(n, dtype=np.float32)
        if pwm_depth > 0:
            duty = 0.5 + pwm_depth * np.sin(2 * np.pi * pwm_rate * t / sr)
            sig = _polyblep_square(np, t, freq, sr, duty=duty)
        else:
            sig = _polyblep_square(np, t, freq, sr, duty=None)

        cutoff = _filter_envelope(
            np, n, sr, float(p["cutoff_hz"]), float(p["filter_env_amount"]),
            float(p["filter_attack"]), float(p["filter_decay"]),
            float(p["filter_sustain"]), float(p["filter_release"]),
        )
        filtered = _resonant_lowpass(np, sig, sr, cutoff, float(p["resonance"]))
        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return filtered * env
