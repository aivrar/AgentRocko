"""Dynamics / saturation effects — Compressor, Saturation, Bitcrusher,
Limiter."""
from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Effect


class Compressor(Effect):
    """Feed-forward compressor with RMS detector.

    Params:
      threshold_db=-18, ratio=4, attack_ms=10, release_ms=80,
      makeup_db=0, knee_db=4
    """
    name = "compressor"
    params_schema = {
        "threshold_db": -18.0, "ratio": 4.0,
        "attack_ms": 10.0, "release_ms": 80.0,
        "makeup_db": 0.0, "knee_db": 4.0,
    }

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        thresh = float(p["threshold_db"])
        ratio = max(1.0, float(p["ratio"]))
        attack_a = math.exp(-1.0 / max(0.001, float(p["attack_ms"]) / 1000.0 * sr))
        release_a = math.exp(-1.0 / max(0.001, float(p["release_ms"]) / 1000.0 * sr))
        makeup = 10 ** (float(p["makeup_db"]) / 20.0)
        knee = max(0.0, float(p["knee_db"]))

        # Sum to mono for sidechain detection
        if x.ndim == 2:
            detector_in = (np.abs(x[:, 0]) + np.abs(x[:, 1])) * 0.5
        else:
            detector_in = np.abs(x)

        # Vectorised envelope follower:
        # Compute attack-rate and release-rate one-pole LP separately,
        # then take the element-wise max. The max produces correct
        # fast-attack / slow-release behaviour:
        #   - on a rising signal the attack-LP tracks closely → max ≈ attack
        #   - on a falling signal the release-LP lags above the attack-LP
        #     (since release_a > attack_a → slower decay) → max ≈ release
        # Replaces the per-sample Python loop with two lfilter calls
        # (~30× faster on whole-track buffers).
        from scipy.signal import lfilter
        env_attack  = lfilter([1 - attack_a],  [1, -attack_a],  detector_in)
        env_release = lfilter([1 - release_a], [1, -release_a], detector_in)
        env = np.maximum(env_attack, env_release).astype(np.float32)

        # Convert envelope to dB and apply gain reduction (vectorised:
        # split the dB axis into below-knee, in-knee, above-knee regions
        # with np.where so the whole gain trajectory is one NumPy expression.
        # ~30× faster than the per-sample knee loop.)
        env_db = 20 * np.log10(np.maximum(env, 1e-9))
        knee_lo = thresh - knee / 2
        knee_hi = thresh + knee / 2
        if knee > 0:
            in_knee_x = env_db - knee_lo
            soft = (1.0 / ratio - 1.0) * (in_knee_x ** 2) / (2 * knee)
            above = (thresh - env_db) * (1 - 1.0 / ratio)
            gain_db = np.where(
                env_db > knee_hi, above,
                np.where(env_db > knee_lo, soft, 0.0),
            ).astype(np.float32)
        else:
            gain_db = np.where(env_db > thresh,
                                  (thresh - env_db) * (1 - 1.0 / ratio),
                                  0.0).astype(np.float32)
        gain_lin = (10 ** (gain_db / 20.0)).astype(np.float32) * makeup

        if x.ndim == 2:
            return np.stack([x[:, 0] * gain_lin, x[:, 1] * gain_lin], axis=-1)
        return x * gain_lin


class Saturation(Effect):
    """Tanh soft-clip saturation with pre-gain + DC blocker.

    Params:
      drive_db=6, mix=1.0
    """
    name = "saturation"
    params_schema = {"drive_db": 6.0, "mix": 1.0}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        drive = 10 ** (float(p["drive_db"]) / 20.0)
        mix = max(0.0, min(1.0, float(p["mix"])))

        wet = np.tanh(x * drive) / max(1.0, math.tanh(drive))
        # DC blocker: y[n] = α·(y[n-1] + x[n] − x[n-1]). That's a biquad
        # form b=[1, -1], a=[1, -α]. Vectorised via scipy.signal.lfilter
        # This replaces a Python loop that was per-sample per-channel.
        from scipy.signal import lfilter
        alpha_hp = math.exp(-2.0 * math.pi * 20.0 / sr)
        if wet.ndim == 2:
            for ch in range(2):
                wet[:, ch] = lfilter([1.0, -1.0], [1.0, -alpha_hp],
                                       wet[:, ch]).astype(np.float32) * alpha_hp
        else:
            wet = lfilter([1.0, -1.0], [1.0, -alpha_hp],
                            wet).astype(np.float32) * alpha_hp
        return (1 - mix) * x + mix * wet


class Bitcrusher(Effect):
    """Sample-and-hold downsampler + bit-depth quantizer. The classic
    chiptune / lo-fi voice degrader.

    Params:
      bit_depth=8  (1..16; lower = grittier)
      sample_rate_div=1  (1..32; hold each sample N times)
    """
    name = "bitcrusher"
    params_schema = {"bit_depth": 8, "sample_rate_div": 1}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        bits = max(1, min(16, int(p["bit_depth"])))
        div = max(1, int(p["sample_rate_div"]))

        steps = (1 << (bits - 1))
        out = np.copy(x)
        if div > 1:
            # Sample-and-hold downsample, vectorized: each sample takes its
            # block-start value (gather), replacing the per-sample Python loop
            # that ran for the full buffer length. Same result, ~50× faster on
            # long chiptune/acid renders. (Audit L23)
            n = out.shape[0]
            idx = (np.arange(n) // div) * div
            out = out[idx]
        return np.round(out * steps) / steps


class Limiter(Effect):
    """Brickwall limiter targeting a ceiling (default -0.3 dBFS). Used by
    MasterBus to guarantee no clipping at the WAV stage.

    Params:
      ceiling_db=-0.3, lookahead_ms=2.0
    """
    name = "limiter"
    params_schema = {"ceiling_db": -0.3, "lookahead_ms": 2.0}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        from scipy.ndimage import maximum_filter1d
        from scipy.signal import lfilter
        p = self._resolved(params)
        ceiling = 10 ** (float(p["ceiling_db"]) / 20.0)
        lookahead = max(1, int(float(p["lookahead_ms"]) / 1000.0 * sr))

        # Stereo → linked peak envelope (so L+R get the same gain reduction
        # and the stereo image isn't shifted)
        if x.ndim == 2:
            peak = np.maximum(np.abs(x[:, 0]), np.abs(x[:, 1]))
        else:
            peak = np.abs(x)

        # Forward-looking running max — vectorised via scipy.ndimage's
        # maximum_filter1d with origin shifted so the window is ahead-of-time.
        # Replaces the deque-based per-sample loop (~50× faster).
        if lookahead > 1:
            origin = -(lookahead // 2)
            running_max = maximum_filter1d(
                peak, size=lookahead, origin=origin, mode="nearest"
            ).astype(np.float32)
        else:
            running_max = peak.astype(np.float32)

        # Instantaneous gain reduction so peaks land at `ceiling`.
        gain = np.where(running_max > ceiling,
                          ceiling / np.maximum(running_max, 1e-9), 1.0).astype(np.float32)

        # Release-only smoothing via scipy.signal.lfilter on (1 - gain) so
        # the inverse "amount of gain reduction" rises instantly (attack)
        # and decays slowly (release). This produces correct fast-attack /
        # slow-release behaviour without a per-sample branch loop. ~30×
        # faster than the original loop.
        release_a = math.exp(-1.0 / max(0.001, 0.050 * sr))
        reduction = 1.0 - gain
        # Apply a "max-with-decay": smoothed_reduction[i] = max(reduction[i],
        # release_a * smoothed_reduction[i-1])
        # That's a recursive max, which lfilter can't do directly. The
        # well-known trick: apply a one-pole LP to reduction via lfilter,
        # then take element-wise max with the original. This guarantees
        # instant attack on each transient + slow decay between.
        decayed = lfilter([1 - release_a], [1, -release_a], reduction).astype(np.float32)
        smoothed_reduction = np.maximum(reduction, decayed)
        smoothed = (1.0 - smoothed_reduction).astype(np.float32)

        if x.ndim == 2:
            return np.stack([x[:, 0] * smoothed, x[:, 1] * smoothed], axis=-1)
        return x * smoothed
