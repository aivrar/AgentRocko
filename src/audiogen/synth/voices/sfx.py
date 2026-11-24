"""SFX voices — non-musical textures + transients for the video editor.

Each voice renders the WHOLE event in one call (no per-event composer
loop). The engine path is ``audiogen.synth.engine.render_recipe_sfx``
which calls the single SFX voice with ``n = int(dur * sr)`` and a
configured params dict.

``freq`` is reinterpreted per-voice:
  - RiserSfx / WhooshSfx — ignored (sweep starts/ends are in params)
  - ImpactSfx — ignored (impact has its own pitch envelope)
  - SirenSfx — used as the center pitch
  - DroneSfx — used as the fundamental
  - RainSfx / WindSfx / VinylCrackleSfx — ignored (textures are pitchless)

Granular sample resynthesis is not part of this module's current voice set.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Voice


# ── shared helpers ──────────────────────────────────────────────────
def _bandpass_2pole(np, x, sr, cutoff_hz, q):
    """RBJ-cookbook 2-pole bandpass biquad. Constant cutoff goes through
    ``scipy.signal.lfilter`` (~10× faster); time-varying cutoff falls back
    to the per-sample Python loop (used by WindSfx LFO sweep, RiserSfx
    sweep, WhooshSfx sweep)."""
    q = max(0.5, float(q))

    if not hasattr(cutoff_hz, "__len__"):
        # Constant-cutoff fast path (RainSfx, AmbientRain post)
        from scipy.signal import lfilter
        f = max(20.0, min(sr * 0.45, float(cutoff_hz)))
        w0 = 2 * math.pi * f / sr
        cosw = math.cos(w0)
        sinw = math.sin(w0)
        alpha = sinw / (2 * q)
        a0 = 1 + alpha
        b0 = alpha / a0
        b2 = -alpha / a0
        a1 = -2 * cosw / a0
        a2 = (1 - alpha) / a0
        return lfilter([b0, 0.0, b2], [1.0, a1, a2], x).astype(np.float32)

    # Time-varying cutoff: block-by-block scipy.signal.lfilter with state
    # preserved across blocks. Cutoff held constant per ~23 ms block —
    # below human pitch perception, so sweeps still sound smooth. Each
    # block is a vectorised lfilter call (~10× faster than per-sample).
    from scipy.signal import lfilter
    n = len(x)
    f_arr = np.clip(np.asarray(cutoff_hz, dtype=np.float32), 20.0, sr * 0.45)
    out = np.empty(n, dtype=np.float32)
    zi = np.zeros(2, dtype=np.float32)
    block = 1024
    for start in range(0, n, block):
        end = min(start + block, n)
        f_chunk = float(np.mean(f_arr[start:end]))
        w0 = 2 * math.pi * f_chunk / sr
        cosw = math.cos(w0)
        sinw = math.sin(w0)
        alpha = sinw / (2 * q)
        a0 = 1 + alpha
        b0 = alpha / a0
        b2 = -alpha / a0
        a1 = -2 * cosw / a0
        a2 = (1 - alpha) / a0
        chunk_out, zi = lfilter([b0, 0.0, b2], [1.0, a1, a2],
                                   x[start:end], zi=zi)
        out[start:end] = chunk_out.astype(np.float32)
    return out


# ── Riser — for build-ups before drops / cuts ───────────────────────
class RiserSfx(Voice):
    """Bandpass-filtered noise sweeping from low to high, with amp ramp.

    The classic "shhhh"-rising-tension sound. Use 2-10 second durations.

    Params:
      f_start=200, f_end=7000   (Hz)
      filter_q=4.0              (resonance — higher = more pitched)
      amp_curve=2.0             (exponent on amp env: >1 = quick start, slow finish)
    """
    kind = "sfx"
    params_schema = {
        "f_start": 200.0, "f_end": 7000.0, "filter_q": 4.0,
        "amp_curve": 2.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        f_start = float(p["f_start"])
        f_end = float(p["f_end"])
        q = float(p["filter_q"])
        curve = max(0.5, float(p["amp_curve"]))

        noise = rng.uniform(-1, 1, n).astype(np.float32)
        # exponential cutoff sweep so the sweep sounds linear in pitch
        t_norm = np.arange(n, dtype=np.float32) / max(1, n - 1)
        cutoff = f_start * (f_end / f_start) ** t_norm
        filtered = _bandpass_2pole(np, noise, sr, cutoff, q)
        # amp env: rises with the cutoff
        amp = (t_norm ** curve).astype(np.float32) * 1.5
        return (filtered * amp).astype(np.float32)


# ── Impact — for cuts / hits / cinematic punches ────────────────────
class ImpactSfx(Voice):
    """Sub-bass impact: exponential pitch-drop sine + filtered noise transient.

    Use 0.5-2 second durations. Optionally call multiple per render via the
    Recipe pattern path if you want a build of impacts.

    Params:
      f_start=150, f_end=35     (pitch envelope endpoints in Hz)
      pitch_decay=6.0           (exp rate of pitch drop)
      amp_decay=4.0             (exp rate of amp decay)
      noise_amount=0.25         (transient noise blended in at the attack)
    """
    kind = "sfx"
    params_schema = {
        "f_start": 150.0, "f_end": 35.0,
        "pitch_decay": 6.0, "amp_decay": 4.0, "noise_amount": 0.25,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        f_start = float(p["f_start"])
        f_end = float(p["f_end"])
        p_decay = float(p["pitch_decay"])
        a_decay = float(p["amp_decay"])
        noise_amt = float(p["noise_amount"])

        t = np.arange(n, dtype=np.float32) / sr
        pitch_env = f_start * np.exp(-t * p_decay) + f_end
        phase = 2 * np.pi * np.cumsum(pitch_env / sr)
        boom = np.sin(phase) * np.exp(-t * a_decay) * 0.85
        noise = (rng.uniform(-1, 1, n).astype(np.float32)
                 * np.exp(-t * (a_decay * 5)) * noise_amt)
        return (boom + noise).astype(np.float32)


# ── Whoosh — for camera moves / transitions ─────────────────────────
class WhooshSfx(Voice):
    """Bandpass noise with cutoff sweep up then down + LR pan sweep.

    Use 0.5-2 second durations.

    Params:
      f_start=600, f_peak=3500, f_end=1200
      filter_q=3.0
      pan_start=-1.0, pan_end=1.0    (engine ignores; we render stereo here)
    """
    kind = "sfx"
    params_schema = {
        "f_start": 600.0, "f_peak": 3500.0, "f_end": 1200.0,
        "filter_q": 3.0,
        "pan_start": -1.0, "pan_end": 1.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        f_start = float(p["f_start"])
        f_peak = float(p["f_peak"])
        f_end = float(p["f_end"])
        q = float(p["filter_q"])
        pan_start = float(p["pan_start"])
        pan_end = float(p["pan_end"])

        t_norm = np.arange(n, dtype=np.float32) / max(1, n - 1)
        # Two-segment sweep: 0..0.5 ramps to peak, 0.5..1 ramps to end
        cutoff = np.where(
            t_norm < 0.5,
            f_start * (f_peak / max(1.0, f_start)) ** (t_norm * 2),
            f_peak * (f_end / max(1.0, f_peak)) ** ((t_norm - 0.5) * 2),
        ).astype(np.float32)
        noise = rng.uniform(-1, 1, n).astype(np.float32)
        filtered = _bandpass_2pole(np, noise, sr, cutoff, q) * 1.5
        # bell-shape amp env (rises to peak, falls)
        amp = np.sin(np.pi * t_norm).astype(np.float32)
        mono = filtered * amp

        # Linear pan sweep — render stereo directly
        pan = pan_start + (pan_end - pan_start) * t_norm
        # equal-power per-sample pan
        angle = np.clip(pan, -1, 1) * (math.pi / 4)
        gL = np.cos(math.pi / 4 + angle).astype(np.float32)
        gR = np.cos(math.pi / 4 - angle).astype(np.float32)
        return np.stack([mono * gL, mono * gR], axis=-1)


# ── Rain — ambient texture loop ─────────────────────────────────────
class RainSfx(Voice):
    """Filtered white noise modulated by slow random amp LFO. Loopable.

    Params:
      intensity=0.6           (0..1; affects amp + density)
      f_low=1500, f_high=7000 (bandpass range — outside this is filtered out)
    """
    kind = "sfx"
    params_schema = {
        "intensity": 0.6, "f_low": 1500.0, "f_high": 7000.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        intensity = max(0.0, min(1.0, float(p["intensity"])))
        f_lo = float(p["f_low"])
        f_hi = float(p["f_high"])
        f_center = (f_lo + f_hi) * 0.5
        q = max(1.0, f_center / max(1.0, f_hi - f_lo))

        noise = rng.uniform(-1, 1, n).astype(np.float32)
        filtered = _bandpass_2pole(np, noise, sr, f_center, q) * 6.0
        # Slow random amp wobble (rain intensity varies over seconds)
        n_holds = max(2, int(0.5 * n / sr))   # ~2 holds per second
        holds = (0.6 + 0.4 * rng.uniform(0, 1, n_holds).astype(np.float32))
        idx = np.linspace(0, n_holds - 1, n).astype(np.int32)
        wobble = holds[idx]
        return (filtered * wobble * intensity).astype(np.float32)


# ── Wind — atmospheric texture loop ─────────────────────────────────
class WindSfx(Voice):
    """Brown noise → bandpass with slow LFO-modulated cutoff. Loopable.

    Params:
      intensity=0.5
      wobble_rate=0.25       (Hz of cutoff LFO)
      wobble_depth=0.7       (cutoff swing as fraction of base)
      base_cutoff=600        (Hz center of bandpass)
    """
    kind = "sfx"
    params_schema = {
        "intensity": 0.5, "wobble_rate": 0.25, "wobble_depth": 0.7,
        "base_cutoff": 600.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        intensity = max(0.0, min(1.0, float(p["intensity"])))
        rate = float(p["wobble_rate"])
        depth = max(0.0, min(0.95, float(p["wobble_depth"])))
        base = float(p["base_cutoff"])

        # Brown-ish noise via cumulative-sum smoothing of white noise
        white = rng.uniform(-1, 1, n).astype(np.float32)
        brown = np.cumsum(white * 0.05).astype(np.float32)
        # remove DC
        brown = brown - np.mean(brown)
        # normalize
        peak = float(np.max(np.abs(brown)) or 1.0)
        brown = brown / peak

        # LFO-modulated cutoff
        t = np.arange(n, dtype=np.float32) / sr
        cutoff = base * (1.0 + depth * np.sin(2 * math.pi * rate * t))
        filtered = _bandpass_2pole(np, brown, sr, cutoff, 2.0) * 4.0
        return (filtered * intensity).astype(np.float32)


# ── Vinyl crackle — lo-fi atmosphere ────────────────────────────────
class VinylCrackleSfx(Voice):
    """Sparse impulse train (Poisson clicks) + low-level pink noise.

    Params:
      click_rate=30.0         (clicks per second)
      noise_level=0.18
      hp_cutoff=300           (high-pass to remove low rumble)
    """
    kind = "sfx"
    params_schema = {
        "click_rate": 30.0, "noise_level": 0.18, "hp_cutoff": 300.0,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        if rng is None:
            rng = np.random.default_rng()
        p = dict(self.params_schema)
        if params:
            p.update(params)
        rate = max(0.5, float(p["click_rate"]))
        noise_level = max(0.0, float(p["noise_level"]))
        hp_cut = max(50.0, float(p["hp_cutoff"]))

        # Sparse click impulses — Poisson sampling at the requested rate
        n_clicks = int(rate * n / sr)
        clicks = np.zeros(n, dtype=np.float32)
        if n_clicks > 0:
            positions = rng.integers(0, n, n_clicks)
            magnitudes = rng.uniform(-1, 1, n_clicks).astype(np.float32) * 0.7
            clicks[positions] = magnitudes

        # Background hiss
        hiss = rng.uniform(-1, 1, n).astype(np.float32) * noise_level

        mix = clicks + hiss
        # One-pole HP via scipy.signal.lfilter (vectorised — ~30× faster
        # than the per-sample loop). Filter form: y[n] = α (y[n-1] + x[n] - x[n-1])
        # ↔ b=[1, -1], a=[1, -α], output scaled by α.
        from scipy.signal import lfilter
        alpha = math.exp(-2.0 * math.pi * hp_cut / sr)
        out = lfilter([1.0, -1.0], [1.0, -alpha], mix).astype(np.float32) * alpha
        return out


# ── Drone (SFX flavor) — sustained tone with slow modulation ────────
class DroneSfx(Voice):
    """Sustained sub + fifth + octave sine stack with slow chorus-like
    detune. Different from SineStackVoice in that it has fixed long
    attack/release and no ADSR envelope. Loopable.

    Params:
      intensity=0.7
      partials = ((1.0, 1.0), (1.5, 0.5), (2.0, 0.4), (3.0, 0.2))
      shimmer_rate=0.07     (slow AM shimmer Hz)
      shimmer_depth=0.15
    """
    kind = "sfx"
    params_schema = {
        "intensity": 0.7,
        "partials": ((1.0, 1.0), (1.5, 0.5), (2.0, 0.4), (3.0, 0.2)),
        "shimmer_rate": 0.07, "shimmer_depth": 0.15,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        intensity = max(0.0, min(1.0, float(p["intensity"])))
        partials = list(p["partials"])
        rate = float(p["shimmer_rate"])
        depth = max(0.0, min(0.5, float(p["shimmer_depth"])))

        t = np.arange(n, dtype=np.float32) / sr
        out = np.zeros(n, dtype=np.float32)
        for ratio, gain in partials:
            out += float(gain) * np.sin(2 * np.pi * (freq * float(ratio)) * t).astype(np.float32)
        # Normalize
        peak = float(np.max(np.abs(out)) or 1.0)
        if peak > 1.0:
            out /= peak

        # Slow AM shimmer
        shimmer = (1.0 - depth) + depth * np.sin(2 * math.pi * rate * t)
        # Fade in/out (1 second each, or 1/4 of duration if shorter)
        fade = min(1.0, n / sr / 4.0)
        fn = max(1, int(fade * sr))
        if fn > 1:
            ramp = np.linspace(0, 1, fn, dtype=np.float32)
            out[:fn] *= ramp
            out[-fn:] *= ramp[::-1]
        return (out * shimmer * intensity).astype(np.float32)
