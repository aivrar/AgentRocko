"""Time-domain effects — Delay, ReverbFDN (4×4 feedback delay network),
Chorus.

ReverbFDN is intentionally small/cheap (~15 ms per second of stereo audio
at 44.1 k). For a higher-quality reverb later, the recipe can run an ffmpeg
post-pass in the same way the FluidSynth path does.
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict
from typing import Any, Mapping

from .base import Effect


class Delay(Effect):
    """Stereo delay with feedback and one-pole damping in the feedback loop.

    Params:
      time_ms=375, feedback=0.4, mix=0.3, tone_hz=4000  (damping in loop)
      ping_pong=False
    """
    name = "delay"
    params_schema = {
        "time_ms": 375.0, "feedback": 0.4, "mix": 0.3,
        "tone_hz": 4000.0, "ping_pong": False,
    }

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        delay_samples = max(1, int(float(p["time_ms"]) * sr / 1000.0))
        feedback = max(0.0, min(0.97, float(p["feedback"])))
        mix = max(0.0, min(1.0, float(p["mix"])))
        tone_hz = max(20.0, float(p["tone_hz"]))
        ping = bool(p["ping_pong"])

        # Promote mono → stereo so the rest of the code is uniform
        if x.ndim == 1:
            stereo = np.stack([x, x], axis=-1)
            mono_in = True
        else:
            stereo = x
            mono_in = False

        n = stereo.shape[0]
        L = stereo[:, 0]
        R = stereo[:, 1]

        # Vectorised feedback delay via "tap-then-write" loop reformulated
        # as a per-sample recurrence we can solve in chunks. Since the
        # recurrence wL[k] = (1-α) * tap[k] + α * wL[k-1] (the damping LP
        # in the feedback path) is itself a one-pole IIR, we render the
        # delay line via an iterative "process delay_samples chunks" loop
        # — each chunk is one full delay-line round, so any single chunk
        # can be vectorised. For typical delays (375 ms at 44.1k = 16538
        # samples) that's ~3-30 chunks per second of audio rather than
        # 44100 sample-by-sample iterations.
        alpha = math.exp(-2.0 * math.pi * tone_hz / sr)
        from scipy.signal import lfilter

        # Output dry mix
        outL = (1 - mix) * L
        outR = (1 - mix) * R
        # Wet accumulators
        wetL = np.zeros(n, dtype=np.float32)
        wetR = np.zeros(n, dtype=np.float32)
        # Per-channel "delay-line carry" — value last written to delay buf
        # at the current write position, feedback-damped. We process in
        # ``delay_samples``-sized chunks; each chunk reads from the previous
        # chunk's writes. The first chunk's tap reads are 0 (empty line).
        carryL = np.zeros(delay_samples, dtype=np.float32)
        carryR = np.zeros(delay_samples, dtype=np.float32)
        # damping LP state across chunks — scipy.signal.lfilter uses a
        # transposed direct form II state; we thread the returned `zf` as
        # the next call's `zi` rather than trying to reconstruct it from
        # the output samples (which would be the wrong representation).
        zi_L = np.zeros(1, dtype=np.float64)
        zi_R = np.zeros(1, dtype=np.float64)
        chunk = delay_samples
        pos = 0
        while pos < n:
            end = min(pos + chunk, n)
            cn = end - pos
            tapL = carryL[:cn]
            tapR = carryR[:cn]
            wetL[pos:end] = mix * tapL
            wetR[pos:end] = mix * tapR
            # Damp the tap chunk via one-pole LP (lfilter, not loop). zi/zf
            # threading keeps the LP continuous across chunks — without it
            # there'd be a discontinuity (audible click) every delay_samples.
            damped_L, zi_L = lfilter([1 - alpha], [1, -alpha], tapL, zi=zi_L)
            damped_R, zi_R = lfilter([1 - alpha], [1, -alpha], tapR, zi=zi_R)
            # Compute what to write to the delay line for this chunk.
            in_L = L[pos:end]
            in_R = R[pos:end]
            if ping:
                writeL = in_R + feedback * damped_R.astype(np.float32)
                writeR = in_L + feedback * damped_L.astype(np.float32)
            else:
                writeL = in_L + feedback * damped_L.astype(np.float32)
                writeR = in_R + feedback * damped_R.astype(np.float32)
            # Carry these as the next chunk's tap values (pad to full chunk
            # with zeros so the next iteration's slice is well-defined).
            new_carryL = np.zeros(delay_samples, dtype=np.float32)
            new_carryR = np.zeros(delay_samples, dtype=np.float32)
            new_carryL[:cn] = writeL
            new_carryR[:cn] = writeR
            carryL = new_carryL
            carryR = new_carryR
            pos = end

        outL = outL + wetL
        outR = outR + wetR
        out = np.stack([outL, outR], axis=-1)
        if mono_in:
            return out.mean(axis=1).astype(np.float32)
        return out


class ReverbFDN(Effect):
    """Convolution reverb backed by a synthetic impulse response.

    Despite the compatibility name, this is not a true Hadamard FDN. The
    per-sample feedback-delay-network was replaced with FFT
    convolution against a cached IR for ~10-30× speedup on long buffers.
    The character (random late-reflections decay) is preserved; the math
    underneath is different.

    Params:
      room_size=0.7   (0..1.5; scales IR length and decay time)
      damping=0.5     (0..0.99; lowpass on the IR — higher = darker)
      mix=0.25
    """
    name = "reverb_fdn"
    params_schema = {"room_size": 0.7, "damping": 0.5, "mix": 0.25}
    # Per-instance IR cache keyed by (sr, rounded room_size, rounded damping)
    # — shared across calls so a recipe's reverb doesn't rebuild the IR
    # every event. Stereo IRs are decorrelated (different noise seeds per ch).
    # Bounded LRU keyed by the exact values _build_ir uses, so a request always
    # gets the same IR whatever the cache held before (eviction included).
    _IR_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
    _IR_CACHE_MAX = 32
    _IR_CACHE_LOCK = threading.Lock()

    def __init__(self, **overrides):
        super().__init__(**overrides)

    def _build_ir(self, sr: int, room_size: float, damping: float):
        """Synthetic stereo impulse response: exponentially-decaying noise
        with damping-shaped lowpass + slight L/R decorrelation."""
        import numpy as np
        from scipy.signal import lfilter

        ir_len = max(0.2, 1.6 * room_size)
        n = int(ir_len * sr)
        # Deterministic noise seed derived from params so the reverb
        # character is stable across renders (no jitter between events)
        seed = int(((sr & 0xFFFF) ^ int(room_size * 1000) * 31 ^
                    int(damping * 1000) * 7919) & 0x7FFFFFFF)
        rng = np.random.default_rng(seed)

        # Exponential decay envelope
        t = np.arange(n, dtype=np.float32)
        decay_tc = max(0.05, room_size * 0.35) * sr
        env = np.exp(-t / decay_tc).astype(np.float32)

        # Skip the first 5-10 ms (early reflections gap) so the wet signal
        # doesn't smear the dry attack
        gap = max(1, int(0.005 * sr))
        env[:gap] = 0.0

        irL = rng.uniform(-1, 1, n).astype(np.float32) * env
        irR = rng.uniform(-1, 1, n).astype(np.float32) * env

        # Damping: one-pole LP. Higher damping = darker tail.
        alpha = float(damping)
        if alpha > 0.001:
            irL = lfilter([1 - alpha], [1, -alpha], irL).astype(np.float32)
            irR = lfilter([1 - alpha], [1, -alpha], irR).astype(np.float32)

        # Normalize average channel energy, not per-sample RMS. Convolution
        # gain is governed by the impulse response's L2 norm; RMS
        # normalization would make gain grow with sqrt(IR length), causing
        # long rooms to clip heavily before the master limiter.
        energy_sq = (
            np.sum(irL.astype(np.float64) ** 2)
            + np.sum(irR.astype(np.float64) ** 2)
        ) / 2.0
        energy = float(np.sqrt(energy_sq) or 1.0)
        irL /= max(energy, 1e-6)
        irR /= max(energy, 1e-6)
        return irL, irR

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        from scipy.signal import fftconvolve
        p = self._resolved(params)
        size = max(0.05, min(1.5, float(p["room_size"])))
        damp = max(0.0, min(0.99, float(p["damping"])))
        mix = max(0.0, min(1.0, float(p["mix"])))
        if mix <= 0:
            return x

        key = (int(sr), size, damp)
        with ReverbFDN._IR_CACHE_LOCK:
            ir_pair = ReverbFDN._IR_CACHE.get(key)
            if ir_pair is not None:
                ReverbFDN._IR_CACHE.move_to_end(key)
        if ir_pair is None:
            ir_pair = self._build_ir(sr, size, damp)
            with ReverbFDN._IR_CACHE_LOCK:
                ReverbFDN._IR_CACHE[key] = ir_pair
                while len(ReverbFDN._IR_CACHE) > ReverbFDN._IR_CACHE_MAX:
                    ReverbFDN._IR_CACHE.popitem(last=False)
        irL, irR = ir_pair

        n = x.shape[0]
        if x.ndim == 1:
            wet = fftconvolve(x, (irL + irR) * 0.5, mode="full")[:n].astype(np.float32)
            return ((1 - mix) * x + mix * wet).astype(np.float32)
        wetL = fftconvolve(x[:, 0], irL, mode="full")[:n].astype(np.float32)
        wetR = fftconvolve(x[:, 1], irR, mode="full")[:n].astype(np.float32)
        out = np.empty_like(x)
        out[:, 0] = (1 - mix) * x[:, 0] + mix * wetL
        out[:, 1] = (1 - mix) * x[:, 1] + mix * wetR
        return out


class Chorus(Effect):
    """Three-tap modulated short delay → stereo spread.

    Params:
      rate_hz=0.6, depth_ms=4.0, base_ms=12.0, mix=0.4
    """
    name = "chorus"
    params_schema = {"rate_hz": 0.6, "depth_ms": 4.0, "base_ms": 12.0, "mix": 0.4}

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        import numpy as np
        p = self._resolved(params)
        rate = float(p["rate_hz"])
        depth_samples = max(1, int(float(p["depth_ms"]) * sr / 1000.0))
        base_samples = max(2, int(float(p["base_ms"]) * sr / 1000.0))
        mix = max(0.0, min(1.0, float(p["mix"])))

        if x.ndim == 1:
            stereo = np.stack([x, x], axis=-1)
            mono_in = True
        else:
            stereo = x
            mono_in = False
        n = stereo.shape[0]

        # Vectorised: pre-compute all three LFO trajectories, then the
        # tap-read positions are just (i - delay[i]) for each tap. The
        # input is read at fractional indices via linear interpolation.
        # No internal recurrence, so the whole thing is one big NumPy
        # gather. ~50× faster than the per-sample loop on a 5 s buffer.
        #
        # Early-sample handling: for samples where the tap would read from
        # before t=0 (i.e. the delay buffer hasn't filled yet), we mask
        # the wet signal to zero. Without this mask, np.clip would make us
        # read input[0] repeatedly, producing a "stuck first sample" DC
        # bias for the first ~base_ms — audible as a click.
        t = np.arange(n, dtype=np.float32) / sr
        d0 = base_samples + depth_samples * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t))
        d1 = base_samples + depth_samples * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t + 2.094))
        d2 = base_samples + depth_samples * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t + 4.189))
        i_arr = np.arange(n, dtype=np.float32)
        def _tap(buf, dly):
            raw_pos = i_arr - dly
            valid = raw_pos >= 0.0
            pos = np.clip(raw_pos, 0.0, n - 1.0001).astype(np.float32)
            i0 = pos.astype(np.int32)
            frac = pos - i0
            tap = buf[i0] * (1 - frac) + buf[i0 + 1] * frac
            return tap * valid.astype(np.float32)

        L = stereo[:, 0]
        R = stereo[:, 1]
        wetL = (_tap(L, d0) + _tap(L, d2)) * 0.5
        wetR = (_tap(R, d1) + _tap(R, d2)) * 0.5
        out = np.empty_like(stereo)
        out[:, 0] = (1 - mix) * L + mix * wetL
        out[:, 1] = (1 - mix) * R + mix * wetR

        if mono_in:
            return out.mean(axis=1).astype(np.float32)
        return out
