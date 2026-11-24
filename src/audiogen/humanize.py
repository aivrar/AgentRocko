"""Humanization — small per-event timing/velocity/swing offsets that make
machine-quantized output feel less robotic.

Operates on ``AbstractEvent`` so it works for both engines (NumPy and MIDI).

  - **swing_ratio**: 0.5 = straight 8ths; 0.55 = subtle swing; 0.66 = jazz
    triplet feel; 0.75 = heavy shuffle. Off-beat 8ths/16ths shift toward
    the back of their beat.
  - **velocity_jitter**: gaussian noise on velocity, clipped to 1..127.
    Recommended 4-8 for most music; up to 12 for jazz/folk.
  - **timing_jitter_beats**: gaussian noise on event start_beat. Note duration
    is preserved (only start moves). Recommended 0.005-0.02 beats.
"""
from __future__ import annotations

import math


# ── In-place humanization of an AbstractEvent list ──────────────────
def humanize_events(events, *, swing_ratio: float = 0.5,
                     velocity_jitter: float = 0.0,
                     timing_jitter_beats: float = 0.0,
                     beats_per_bar: int = 4,
                     rng=None) -> None:
    """Mutate the given events in place. ``rng`` may be None when no jitter
    is requested (swing alone is deterministic)."""
    if not events:
        return

    swing_ratio = float(swing_ratio)
    swing_ratio = max(0.5, min(0.85, swing_ratio))
    # Convert swing ratio to a beat-fraction shift on the 8th-note offbeat:
    #   ratio 0.50 → shift 0.0  (straight)
    #   ratio 0.66 → shift 0.166 (triplet feel)
    #   ratio 0.75 → shift 0.25  (heavy shuffle)
    swing_shift = (swing_ratio - 0.5)

    for ev in events:
        # SWING — push the offbeat 8th and the offbeat 16ths backward.
        # An "offbeat 8th" is at fractional beat 0.5; an offbeat 16th is at
        # 0.25 or 0.75. We shift the 0.5-position primarily; the 0.25/0.75
        # positions get a half-strength shift.
        if swing_shift > 0:
            beat_in = ev.start_beat - math.floor(ev.start_beat)
            # Off-8th at 0.5
            if abs(beat_in - 0.5) < 1e-3:
                ev.start_beat += swing_shift
            # Off-16ths at 0.25 / 0.75 — half strength
            elif abs(beat_in - 0.25) < 1e-3 or abs(beat_in - 0.75) < 1e-3:
                ev.start_beat += swing_shift * 0.5

        # TIMING jitter — small gaussian shift on start_beat only
        if timing_jitter_beats > 0 and rng is not None:
            ev.start_beat += float(_normal(rng, 0.0, timing_jitter_beats))
            if ev.start_beat < 0:
                ev.start_beat = 0.0

        # VELOCITY jitter — gaussian shift, clipped to MIDI range
        if velocity_jitter > 0 and rng is not None:
            ev.velocity = max(1, min(127,
                                       int(ev.velocity + _normal(rng, 0.0, velocity_jitter))))


def humanize_numpy_segments(segments, *, gain_jitter: float = 0.0,
                              attack_jitter_samples: int = 0,
                              rng=None) -> list[tuple[int, "object", float]]:
    """Equivalent for the NumPy engine when patterns have already been
    compiled into ``(start_sample, samples_array, gain)`` triples (as the
    legacy renderers do). Returns a NEW list — does not mutate input.

    ``gain_jitter`` is the standard deviation of a multiplicative gaussian
    factor centered on 1.0. ``attack_jitter_samples`` is the std-dev of
    integer offsets to start_sample (clamped to >= 0).
    """
    out = []
    for start, samples, gain in segments:
        new_gain = gain
        new_start = start
        if gain_jitter > 0 and rng is not None:
            new_gain = max(0.0, gain * (1.0 + float(_normal(rng, 0.0, gain_jitter))))
        if attack_jitter_samples > 0 and rng is not None:
            new_start = max(0, start + int(_normal(rng, 0.0, attack_jitter_samples)))
        out.append((new_start, samples, new_gain))
    return out


# ── Internal: gaussian sample with cross-rng support ────────────────
def _normal(rng, mean: float, std: float) -> float:
    """Sample from N(mean, std) using whatever rng was passed.

    numpy.random.Generator has .normal(); the stdlib random.Random has
    .gauss(). We try both so callers don't have to think about rng type.
    """
    if hasattr(rng, "normal"):
        return float(rng.normal(mean, std))
    if hasattr(rng, "gauss"):
        return float(rng.gauss(mean, std))
    # Fallback: Box-Muller from .random()
    import math as _math
    u1 = max(1e-9, float(rng.random()))
    u2 = float(rng.random())
    z = _math.sqrt(-2 * _math.log(u1)) * _math.cos(2 * _math.pi * u2)
    return mean + std * z
