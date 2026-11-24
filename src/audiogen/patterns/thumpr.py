"""Thumpr symbolic pattern adapters.

The source material is a tiny JSON model of step events. These adapters keep it
inside the existing AbstractEvent composer contract, so the normal NumPy and
MIDI engines can render it without a special Thumpr runtime.
"""
from __future__ import annotations

from typing import Any

from ..events import AbstractEvent
from ..form import DYNAMICS_VELOCITY_MULT
from ..theory import scale_degree_to_semitone
from ..thumpr_symbolic import iter_genres, slugify
from . import register


def _clamp_float(value, lo: float, hi: float, default: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        out = default
    return max(lo, min(hi, out))


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    try:
        out = int(round(float(value)))
    except (TypeError, ValueError):
        out = default
    return max(lo, min(hi, out))


def _rng_float(rng) -> float:
    if hasattr(rng, "random"):
        return float(rng.random())
    return 0.5


def _rng_int(rng, lo: int, hi: int) -> int:
    if hi <= lo:
        return lo
    if hasattr(rng, "integers"):
        return int(rng.integers(lo, hi))
    return lo + int(_rng_float(rng) * (hi - lo))


def _chance(rng, p: float) -> bool:
    return _rng_float(rng) < max(0.0, min(1.0, float(p)))


def _section_energy(section) -> float:
    return _clamp_float(getattr(section, "density", 0.6), 0.0, 1.0, 0.6)


def _velocity(section, base: int, energy: float, rng, spread: int = 8) -> int:
    dyn = DYNAMICS_VELOCITY_MULT.get(getattr(section, "dynamics", "mf"), 1.0)
    jitter = _rng_int(rng, -spread, spread + 1) if spread > 0 else 0
    val = int(round((base + (energy - 0.5) * 26 + jitter) * dyn))
    return max(1, min(127, val))


def _step_to_beat(step: Any) -> float:
    return _clamp_float(step, 0.0, 64.0, 0.0) * 0.25


def _drum_kind(pitch: int) -> str:
    if pitch in (35, 36):
        return "kick"
    if pitch in (37, 39):
        return "clap"
    if pitch in (38, 40):
        return "snare"
    if pitch in (42, 44):
        return "hat"
    if pitch == 46:
        return "open_hat"
    if pitch in (41, 43, 45, 47, 48, 50):
        return "tom"
    if pitch == 49:
        return "crash"
    if pitch in (51, 53, 59):
        return "ride"
    return "hat"


def _drum_role(kind: str) -> str:
    if kind in ("open_hat", "hat"):
        return "drums.hat"
    if kind in ("crash", "ride"):
        return f"drums.{kind}"
    if kind in ("kick", "snare", "clap", "tom"):
        return f"drums.{kind}"
    return "drums.hat"


def _drum_duration(kind: str) -> float:
    return {
        "kick": 0.32,
        "snare": 0.22,
        "clap": 0.18,
        "hat": 0.07,
        "open_hat": 0.35,
        "tom": 0.24,
        "crash": 0.70,
        "ride": 0.32,
    }.get(kind, 0.12)


def _emit_drum_lanes(lanes: list[dict], section, bar_index: int, rng,
                     *, ignore_energy: bool = False) -> list[AbstractEvent]:
    bar_start = bar_index * 4.0
    energy = _section_energy(section)
    hits: dict[tuple[str, float], AbstractEvent] = {}
    for lane in lanes:
        if not isinstance(lane, dict):
            continue
        min_energy = _clamp_float(lane.get("minEnergy", 0.0), 0.0, 1.0, 0.0)
        if not ignore_energy and energy + 0.001 < min_energy:
            continue
        pitch = _clamp_int(lane.get("pitch", 42), 0, 127, 42)
        kind = _drum_kind(pitch)
        role = _drum_role(kind)
        base_vel = _clamp_int(lane.get("velocity", 80), 1, 127, 80)
        steps = lane.get("steps") if isinstance(lane.get("steps"), list) else []
        for raw_step in steps:
            if (not ignore_energy and min_energy > 0
                    and energy < 0.45 and _chance(rng, 0.08)):
                continue
            start = round(bar_start + _step_to_beat(raw_step), 6)
            ev = AbstractEvent(
                role=role,
                drum_kind=kind,
                start_beat=start,
                duration_beats=_drum_duration(kind),
                velocity=_velocity(section, base_vel, energy, rng),
            )
            key = (role, start)
            existing = hits.get(key)
            if existing is None or ev.velocity > existing.velocity:
                hits[key] = ev
    return sorted(hits.values(), key=lambda ev: (ev.start_beat, ev.role))


def _degree_pitch(ctx, degree0: int, octave: int, *, lo: int, hi: int) -> int:
    scale = getattr(ctx, "scale", None) or [0, 2, 3, 5, 7, 8, 10]
    key_pc = int(getattr(ctx, "key_pc", 0)) % 12
    semi = scale_degree_to_semitone(int(degree0) + 1, scale)
    pitch = int(octave) * 12 + key_pc + semi
    while pitch < lo:
        pitch += 12
    while pitch > hi:
        pitch -= 12
    return max(lo, min(hi, pitch))


def _emit_note_events(events: list[dict], ctx, section, bar_index: int, rng,
                      *, role: str, lo: int, hi: int,
                      ignore_energy: bool = False) -> list[AbstractEvent]:
    bar_start = bar_index * 4.0
    energy = _section_energy(section)
    out: list[AbstractEvent] = []
    for item in events:
        if not isinstance(item, dict):
            continue
        min_energy = _clamp_float(item.get("minEnergy", 0.0), 0.0, 1.0, 0.0)
        if not ignore_energy and energy + 0.001 < min_energy:
            continue
        degree = _clamp_int(item.get("degree", 0), -28, 28, 0)
        octave = _clamp_int(item.get("octave", 4), 0, 9, 4)
        step = _clamp_float(item.get("step", 0.0), 0.0, 64.0, 0.0)
        duration_steps = _clamp_float(item.get("durationSteps", 1.0), 0.05, 32.0, 1.0)
        base_vel = _clamp_int(item.get("velocity", 76), 1, 127, 76)
        out.append(AbstractEvent(
            role=role,
            pitch=_degree_pitch(ctx, degree, octave, lo=lo, hi=hi),
            start_beat=bar_start + step * 0.25,
            duration_beats=max(0.05, duration_steps * 0.25),
            velocity=_velocity(section, base_vel, energy, rng),
        ))
    return sorted(out, key=lambda ev: (ev.start_beat, ev.pitch or 0))


def _make_drums_pattern(genre: str, model: dict):
    lanes = [lane for lane in (model.get("drums") or []) if isinstance(lane, dict)]

    @register("drums", f"thumpr_{slugify(genre)}_drums")
    def _pattern(ctx, chord, section, bar_index, *, swing_ratio, density, humanize, rng):
        out = _emit_drum_lanes(lanes, section, bar_index, rng, ignore_energy=False)
        if out:
            return out
        return _emit_drum_lanes(lanes[:1], section, bar_index, rng, ignore_energy=True)

    return _pattern


def _make_bass_pattern(genre: str, model: dict):
    events = [item for item in (model.get("bass") or []) if isinstance(item, dict)]

    @register("bass", f"thumpr_{slugify(genre)}_bass")
    def _pattern(ctx, chord, section, bar_index, *, swing_ratio, density, humanize, rng):
        out = _emit_note_events(
            events, ctx, section, bar_index, rng,
            role="bass", lo=24, hi=60, ignore_energy=False)
        if out:
            return out
        return _emit_note_events(
            events[:1], ctx, section, bar_index, rng,
            role="bass", lo=24, hi=60, ignore_energy=True)

    return _pattern


def _make_melody_pattern(genre: str, model: dict):
    events = [item for item in (model.get("melody") or []) if isinstance(item, dict)]

    @register("melody", f"thumpr_{slugify(genre)}_melody")
    def _pattern(ctx, chord, section, bar_index, *, swing_ratio, density, humanize, rng):
        out = _emit_note_events(
            events, ctx, section, bar_index, rng,
            role="lead", lo=48, hi=88, ignore_energy=False)
        if out:
            return out
        return _emit_note_events(
            events[:1], ctx, section, bar_index, rng,
            role="lead", lo=48, hi=88, ignore_energy=True)

    return _pattern


def _emit_euclid(dst: list[AbstractEvent], pulses: int, steps: int,
                 bar_start: float, kind: str, velocity: int, rotate: int) -> None:
    if pulses <= 0 or steps <= 0:
        return
    pulses = min(pulses, steps)
    bucket = 0
    role = _drum_role(kind)
    dur = _drum_duration(kind)
    for i in range(steps):
        bucket += pulses
        if bucket >= steps:
            bucket -= steps
            step = (i + rotate) % steps
            dst.append(AbstractEvent(
                role=role,
                drum_kind=kind,
                start_beat=bar_start + step * (4.0 / steps),
                duration_beats=dur,
                velocity=velocity,
            ))


@register("drums", "thumpr_euclid_drums")
def thumpr_euclid_drums(ctx, chord, section, bar_index, *,
                        swing_ratio, density, humanize, rng):
    energy = _section_energy(section)
    bar_start = bar_index * 4.0
    steps = 16
    out: list[AbstractEvent] = []
    _emit_euclid(out, 3 + int(round(energy * 2)), steps, bar_start,
                 "kick", _velocity(section, 105, energy, rng, 4), rotate=0)
    _emit_euclid(out, 2, steps, bar_start,
                 "snare", _velocity(section, 96, energy, rng, 4), rotate=steps // 4)
    _emit_euclid(out, 8 + int(round(energy * 4)), steps, bar_start,
                 "hat", _velocity(section, 68, energy, rng, 5), rotate=0)
    return sorted(out, key=lambda ev: (ev.start_beat, ev.role))


@register("melody", "thumpr_arp_16")
def thumpr_arp_16(ctx, chord, section, bar_index, *,
                  swing_ratio, density, humanize, rng):
    tones = sorted(int(n) for n in getattr(chord, "voicing", ()) or ())
    if not tones:
        return []
    energy = _section_energy(section)
    steps = 8 if energy < 0.55 else (12 if energy < 0.80 else 16)
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    for i in range(steps):
        pitch = tones[i % len(tones)] + (12 if i >= len(tones) else 0)
        out.append(AbstractEvent(
            role="lead",
            pitch=max(0, min(127, pitch)),
            start_beat=bar_start + i * 0.25,
            duration_beats=0.20,
            velocity=_velocity(section, 66 + (8 if i % 4 == 0 else 0), energy, rng, 4),
            pan=-0.2 if i % 2 == 0 else 0.2,
        ))
    return out


for _genre, _model in iter_genres():
    _make_drums_pattern(_genre, _model)
    _make_bass_pattern(_genre, _model)
    _make_melody_pattern(_genre, _model)

