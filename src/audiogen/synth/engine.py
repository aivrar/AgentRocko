"""NumPy engine — turn a Recipe + composer output into a stereo float32 array.

This is the bridge between the composer layer (Form/Harmony/Patterns/Motif/
Humanize, all engine-agnostic) and the synthesis layer (Voices/Effects/Bus).

One call, one render. The flow:

    1. fit_bars(dur, recipe.tempo) → exact bar count + adjusted BPM
    2. Form.build(recipe.form_template, bars) → sectioned arrangement
    3. seed_motif(recipe.motif_strategy) if asked → a melody phrase
    4. build_harmony(form, recipe.harmony, ...) → per-bar Chord sequence
    5. For each bar, for each role (drums/bass/melody) active in that
       section, sample a pattern from recipe.<role>_pool, call it, collect
       AbstractEvents
    6. humanize_events(all events) → swing + jitter applied in place
    7. For each event, look up recipe.voices[event.role], render the voice,
       sum into a per-role accumulator buffer at the right sample offset
    8. MasterBus.add(role_buffer, sends=recipe.fx_sends[role]) for each
       role; render through the FX buses; final limiter at -0.3 dBFS

The output is byte-deterministic for a given seed (within numpy version
constraints).
"""
from __future__ import annotations

import logging
import math

from ..compose import compose_events
from ..setup.paths import SAMPLE_RATE
from ..finish import normalize_finish, role_eq, role_gain
from .effects.filters import EQ3Band
from .mix import Bus, MasterBus

# Reuse the bridge's configured "vme" logger without importing bridge_core
# (keeps this module standalone-importable). Previously voice failures were
# swallowed with a bare continue/pass and ZERO trace, so a regression that
# silenced notes/tracks was invisible. (Audit M21)
log = logging.getLogger("vme")


def _finite_clip(out):
    """Final render clamp to [-1, 1] that also removes non-finite samples.

    ``np.clip`` keeps NaN, and the WAV writer refuses non-finite input, so NaN
    becomes silence and +/-Inf the matching rail before clamping.
    """
    import numpy as np
    out = np.asarray(out)
    bad = int(np.count_nonzero(~np.isfinite(out)))
    if bad:
        log.warning("audiogen render produced %d non-finite samples; replaced before clamp", bad)
        out = np.nan_to_num(out, nan=0.0, posinf=1.0, neginf=-1.0)
    return np.clip(out, -1.0, 1.0).astype(np.float32)


def _midi_to_hz(note: float) -> float:
    return 440.0 * 2 ** ((float(note) - 69) / 12.0)


def _to_stereo(np, samples, pan: float):
    """Mono → stereo with equal-power pan. Stereo input → balance
    (attenuate opposite channel). See ``mix._to_stereo`` for the same
    contract; duplicated here so the per-event hot path doesn't import
    from a sibling package."""
    pan = max(-1.0, min(1.0, float(pan)))
    if samples.ndim == 1:
        angle = pan * (math.pi / 4)
        gL = math.cos(math.pi / 4 + angle)
        gR = math.cos(math.pi / 4 - angle)
        return np.stack([samples * gL, samples * gR], axis=-1)
    if pan == 0.0:
        return samples
    if pan > 0:
        return np.stack([samples[:, 0] * (1.0 - pan), samples[:, 1]],
                          axis=-1).astype(np.float32)
    return np.stack([samples[:, 0], samples[:, 1] * (1.0 + pan)],
                      axis=-1).astype(np.float32)


def _role_family(role: str) -> str:
    """``'drums.kick'`` → ``'drums'``; bare roles return as-is."""
    return role.split(".", 1)[0]


def _apply_glide_tail(np, mono_samples, sr: int, current_pitch: int,
                       next_pitch: int, glide_ms: float = 50.0):
    """Apply a pitch-bend tail to ``mono_samples`` so the last ``glide_ms``
    bend toward ``next_pitch``. Cheap implementation: resample the tail
    by reading at a slowing rate so the perceived pitch drops.

    Only handles **downward** glides — upward would require extrapolating
    new oscillator cycles past the source end, which would need access to
    the underlying voice. Trap-style 808 sub-slides are typically downward
    (the bass line generally descends or stays flat between roots), so the
    common case is covered. Upward "glides" return the original samples
    unchanged.
    """
    if mono_samples.ndim != 1:
        return mono_samples
    n_total = len(mono_samples)
    n_tail = min(int(glide_ms / 1000.0 * sr), max(1, n_total // 4))
    if n_tail < 8:
        return mono_samples
    semitones = next_pitch - current_pitch
    # Only downward glides are reliably reproducible by tail-resampling.
    # Skip ≤ 0.5-semitone changes (negligible) and skip upward glides.
    if semitones >= -0.5:
        return mono_samples
    target_ratio = 2.0 ** (semitones / 12.0)   # < 1.0 (downward)
    # Position derivative ramps linearly 1.0 → target_ratio over n_tail samples.
    t = np.arange(n_tail, dtype=np.float64) / max(1, n_tail - 1)
    rate = 1.0 + (target_ratio - 1.0) * t
    # Cumulative read positions, starting from the first tail sample. With
    # rate < 1, read_pos lags behind a 1:1 read, so we never exceed n_total.
    read_pos = (n_total - n_tail) + np.cumsum(rate) - rate[0]
    read_pos = np.clip(read_pos, 0.0, n_total - 1.0001)
    i0 = read_pos.astype(np.int32)
    frac = (read_pos - i0).astype(np.float32)
    tail_resampled = (mono_samples[i0] * (1.0 - frac)
                      + mono_samples[i0 + 1] * frac).astype(np.float32)
    out = mono_samples.copy()
    out[-n_tail:] = tail_resampled
    return out


def render_recipe_numpy(recipe, dur: float, key_pc: int, mode: str,
                         tempo: float, seed: int, finish=None):
    """Render a Recipe into a stereo float32 numpy array of length
    ``int(dur * SAMPLE_RATE)``."""
    import numpy as np
    sr = SAMPLE_RATE

    finish_cfg = normalize_finish(finish)
    form, ctx, all_events, bpm, rng = compose_events(
        recipe, dur, key_pc, mode, tempo, seed)
    sec_per_beat = 60.0 / bpm
    total_samples = int(dur * sr)

    # Pre-compute next-pitch lookup for events flagged glide_to_next.
    # Sort indices per role so we can find each event's successor.
    next_pitch_by_id: dict[int, int] = {}
    by_role: dict[str, list] = {}
    for ev in all_events:
        if ev.pitch is not None:
            by_role.setdefault(ev.role, []).append(ev)
    for role_evs in by_role.values():
        role_evs.sort(key=lambda e: e.start_beat)
        for i, ev in enumerate(role_evs):
            if ev.glide_to_next and i + 1 < len(role_evs):
                nxt = role_evs[i + 1]
                if nxt.pitch is not None:
                    next_pitch_by_id[id(ev)] = nxt.pitch

    # ── Pre-resolve voice + voice_fx + family per role ────────────
    # Two dict lookups per event ×  hundreds of events adds up. Resolve
    # once per distinct role and cache. Same for voice_fx.
    roles_seen = {ev.role for ev in all_events}
    resolved: dict[str, tuple] = {}   # role → (voice, params, family, vfx)
    for role in roles_seen:
        family = _role_family(role)
        voice_spec = recipe.voices.get(role) or recipe.voices.get(family)
        if voice_spec is None:
            continue
        vfx = recipe.voice_fx.get(role) or recipe.voice_fx.get(family)
        resolved[role] = (voice_spec[0], voice_spec[1], family, vfx)

    # ── Render events → per-role buffers ──────────────────────────
    role_buffers: dict[str, "np.ndarray"] = {}
    dropped_render: dict[str, int] = {}   # role → swallowed voice.render failures
    dropped_fx = 0                        # swallowed voice_fx.process failures
    first_err: str | None = None
    for ev in all_events:
        spec = resolved.get(ev.role)
        if spec is None:
            continue
        voice, params, family, voice_fx = spec

        # Sample window
        start_sample = int(ev.start_beat * sec_per_beat * sr)
        if start_sample >= total_samples:
            continue
        n = max(1, int(ev.duration_beats * sec_per_beat * sr))
        n = min(n, total_samples - start_sample)
        if n < 1:
            continue

        # Frequency: from MIDI pitch for tonal events; voices that ignore
        # freq (kick/snare/hat) treat any value the same.
        freq = _midi_to_hz(ev.pitch) if ev.pitch is not None else 440.0

        try:
            samples = voice.render(freq, n, sr, params, rng)
        except Exception as e:
            dropped_render[ev.role] = dropped_render.get(ev.role, 0) + 1
            if first_err is None:
                first_err = f"{ev.role}: {e!r}"
            continue
        if samples is None or len(samples) == 0:
            continue

        # Optional pitch glide tail toward the next event's pitch
        if ev.pitch is not None and id(ev) in next_pitch_by_id:
            samples = _apply_glide_tail(np, samples, sr, ev.pitch,
                                          next_pitch_by_id[id(ev)])

        # Per-voice insert FX (bitcrush on chiptune, saturation on sub, etc.)
        if voice_fx is not None:
            try:
                samples = voice_fx.process(samples, sr, None)
            except Exception as e:
                dropped_fx += 1
                if first_err is None:
                    first_err = f"{ev.role} fx: {e!r}"

        # Velocity / expression scaling. Voices return float32 by contract,
        # so the multiply produces a fresh float32 buffer (no astype needed).
        amp = (ev.velocity / 127.0) * ev.expression
        if samples.ndim == 1:
            samples = samples * amp
            stereo = _to_stereo(np, samples, ev.pan)
        else:
            stereo = samples * amp

        # Truncate / pad to expected n samples
        if stereo.shape[0] > n:
            stereo = stereo[:n]
        elif stereo.shape[0] < n:
            padded = np.zeros((n, 2), dtype=np.float32)
            padded[:stereo.shape[0]] = stereo
            stereo = padded

        buf = role_buffers.get(family)
        if buf is None:
            buf = np.zeros((total_samples, 2), dtype=np.float32)
            role_buffers[family] = buf
        buf[start_sample:start_sample + n] += stereo

    # Surface swallowed per-event failures (throttled to one summary line per
    # render) so a regression that silently drops notes is diagnosable. (M21)
    if dropped_render or dropped_fx:
        log.warning("audiogen: dropped %d voice event(s) %s + %d voice-fx "
                    "failure(s); first=%s",
                    sum(dropped_render.values()), dict(dropped_render),
                    dropped_fx, first_err)

    # ── Mix via MasterBus + FX buses ──────────────────────────────
    master = MasterBus(length_samples=total_samples, sr=sr)
    fx_buses = {
        name: Bus(name, fx=fx_chain, length_samples=total_samples, sr=sr)
        for name, fx_chain in recipe.fx_buses.items()
    }
    # Pop each role buffer as it is summed into the master so the full set
    # isn't held resident through the FX-bus mix — at the 600 s ceiling each
    # stereo buffer is ~212 MB and a dense recipe has several. (Audit M20)
    eq = EQ3Band()
    for role in list(role_buffers.keys()):
        buf = role_buffers.pop(role)
        eq_params = role_eq(recipe, role, finish_cfg)
        if eq_params:
            buf = eq.process(buf, sr, eq_params)
        sends = recipe.fx_sends.get(role, {})
        # Filter sends to only buses we actually have
        sends = {k: v for k, v in sends.items() if k in fx_buses and v > 0}
        master.add(buf, gain=role_gain(recipe, role, finish_cfg),
                   pan=0.0, sends=sends or None)
        del buf

    out = master.render_with_fx_buses(fx_buses, sr)
    # MasterBus runs its own limiter at -0.3 dBFS already; just sanity
    # clamp for the WAV writer (cheap belt-and-braces).
    return _finite_clip(out)


def render_recipe_sfx(recipe, dur: float, key_pc: int, mode: str,
                       tempo: float, seed: int, finish=None):
    """Render an SFX recipe — bypasses composer / patterns entirely.

    SFX recipes have ``kind='sfx'`` and a single ``recipe.voices['sfx']``
    that knows how to render the whole duration in one call (riser,
    impact, whoosh, rain loop, wind loop, etc.). Voice ignores ``freq``
    (SFX are pitchless) except for DroneSfx which uses it as the
    fundamental.
    """
    import numpy as np
    sr = SAMPLE_RATE
    total_samples = int(max(1, dur * sr))
    rng = np.random.default_rng(seed)
    finish_cfg = normalize_finish(finish)

    # Voice lookup — try 'sfx' role, fall back to first voice in dict
    voice_spec = recipe.voices.get("sfx")
    if voice_spec is None and recipe.voices:
        voice_spec = next(iter(recipe.voices.values()))
    if voice_spec is None:
        return np.zeros((total_samples, 2), dtype=np.float32)
    voice, params = voice_spec

    # freq used by tonal SFX (drone) — derived from key_pc relative to A3
    freq = _midi_to_hz(57 + key_pc)   # A3 = MIDI 57

    try:
        samples = voice.render(freq, total_samples, sr, params, rng)
    except Exception as e:
        log.warning("audiogen sfx: voice render failed → silent track: %r", e)
        return np.zeros((total_samples, 2), dtype=np.float32)
    if samples is None or len(samples) == 0:
        log.warning("audiogen sfx: voice produced no samples → silent track")
        return np.zeros((total_samples, 2), dtype=np.float32)

    # Per-voice insert FX (e.g. saturation on impact, EQ on rain)
    voice_fx = recipe.voice_fx.get("sfx")
    if voice_fx is not None:
        try:
            samples = voice_fx.process(samples, sr, None)
        except Exception:
            pass

    # Stereo conversion
    samples = samples.astype(np.float32)
    if samples.ndim == 1:
        stereo = _to_stereo(np, samples, 0.0)
    else:
        stereo = samples

    # Pad / clip to exact length
    if stereo.shape[0] > total_samples:
        stereo = stereo[:total_samples]
    elif stereo.shape[0] < total_samples:
        pad = total_samples - stereo.shape[0]
        stereo = np.concatenate(
            [stereo, np.zeros((pad, 2), dtype=np.float32)], axis=0)

    # Mix through MasterBus + recipe's FX buses
    master = MasterBus(length_samples=total_samples, sr=sr)
    fx_buses = {
        name: Bus(name, fx=fx_chain, length_samples=total_samples, sr=sr)
        for name, fx_chain in recipe.fx_buses.items()
    }
    sends = recipe.fx_sends.get("sfx", {})
    sends = {k: v for k, v in sends.items() if k in fx_buses and v > 0}
    master.add(stereo, gain=role_gain(recipe, "sfx", finish_cfg),
               pan=0.0, sends=sends or None)

    out = master.render_with_fx_buses(fx_buses, sr)
    return _finite_clip(out)
