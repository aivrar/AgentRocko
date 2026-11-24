"""Drum patterns. Each function emits one bar of AbstractEvents on
``role='drums.<kind>'`` (kick / snare / hat / tom / ride / shaker).

Velocity is the base ``80 * section.velocity_multiplier`` band; the engine
applies the section's dynamics scaling. Humanize args are honored when
provided.
"""
from __future__ import annotations

from ..events import AbstractEvent
from . import register


def _vel(section, base: int) -> int:
    """Base velocity * section dynamics multiplier (clamped to MIDI range)."""
    from ..form import DYNAMICS_VELOCITY_MULT
    mult = DYNAMICS_VELOCITY_MULT.get(getattr(section, "dynamics", "mf"), 1.0)
    return max(1, min(127, int(base * mult)))


# ── 4-on-floor — disco / house / pop core ──────────────────────────
@register("drums", "four_on_floor")
def four_on_floor(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # Kick on every beat
    for beat in range(4):
        out.append(AbstractEvent(
            role="drums.kick", drum_kind="kick",
            start_beat=bar_start + beat, duration_beats=0.25,
            velocity=_vel(section, 110),
        ))
    # Snare on 2 and 4
    for beat in (1, 3):
        out.append(AbstractEvent(
            role="drums.snare", drum_kind="snare",
            start_beat=bar_start + beat, duration_beats=0.25,
            velocity=_vel(section, 95),
        ))
    # Hats: 8th-notes baseline, 16ths if density > 0.7
    subdivisions = 16 if density > 0.7 else 8
    for i in range(subdivisions):
        sub_beats = 4.0 / subdivisions
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + i * sub_beats, duration_beats=0.05,
            velocity=_vel(section, 50 if i % 2 else 65),
        ))
    return out


# ── Swung 8ths (jazz / blues feel) ──────────────────────────────────
@register("drums", "swung_eighths")
def swung_eighths(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # Kick on 1 and 3
    for beat in (0, 2):
        out.append(AbstractEvent(
            role="drums.kick", drum_kind="kick",
            start_beat=bar_start + beat, duration_beats=0.25,
            velocity=_vel(section, 100),
        ))
    # Snare on 2 and 4 (lighter than four_on_floor)
    for beat in (1, 3):
        out.append(AbstractEvent(
            role="drums.snare", drum_kind="snare",
            start_beat=bar_start + beat, duration_beats=0.25,
            velocity=_vel(section, 85),
        ))
    # Ride pattern (8ths) — engine should swing these per swing_ratio
    for half in range(8):
        out.append(AbstractEvent(
            role="drums.ride", drum_kind="ride",
            start_beat=bar_start + half * 0.5, duration_beats=0.1,
            velocity=_vel(section, 50 if half % 2 else 65),
        ))
    return out


# ── Half-time (lo-fi / ballad) ──────────────────────────────────────
@register("drums", "half_time")
def half_time(ctx, chord, section, bar_index, *,
               swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # Kick on 1
    out.append(AbstractEvent(
        role="drums.kick", drum_kind="kick",
        start_beat=bar_start, duration_beats=0.5,
        velocity=_vel(section, 105),
    ))
    # Snare on 3 (the half-time backbeat)
    out.append(AbstractEvent(
        role="drums.snare", drum_kind="snare",
        start_beat=bar_start + 2.0, duration_beats=0.5,
        velocity=_vel(section, 90),
    ))
    # Hat 8ths — lighter than four_on_floor
    for half in range(8):
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + half * 0.5, duration_beats=0.1,
            velocity=_vel(section, 40 if half % 2 else 55),
        ))
    return out


# ── Breakbeat (DnB / jungle) ────────────────────────────────────────
@register("drums", "breakbeat")
def breakbeat(ctx, chord, section, bar_index, *,
               swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    # Kick on 1 + ghost kick on 2.75; snare on 2 + 4 + ghost on 3.5
    out = [
        AbstractEvent(role="drums.kick", drum_kind="kick",
                       start_beat=bar_start + 0.0, duration_beats=0.25,
                       velocity=_vel(section, 110)),
        AbstractEvent(role="drums.kick", drum_kind="kick",
                       start_beat=bar_start + 2.75, duration_beats=0.25,
                       velocity=_vel(section, 80)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 1.0, duration_beats=0.25,
                       velocity=_vel(section, 100)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 3.0, duration_beats=0.25,
                       velocity=_vel(section, 100)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 3.5, duration_beats=0.15,
                       velocity=_vel(section, 60)),
    ]
    # 16th-note hats
    for i in range(16):
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + i * 0.25, duration_beats=0.05,
            velocity=_vel(section, 60 if i % 4 == 0 else 40),
        ))
    return out


# ── Bossa-clave (3-2 son clave) ────────────────────────────────────
@register("drums", "bossa_clave")
def bossa_clave(ctx, chord, section, bar_index, *,
                 swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    # 3-2 son clave hits at: 0, 0.75, 1.5, 2.5, 3.0 (in beats)
    clave_positions = [0.0, 0.75, 1.5, 2.5, 3.0]
    out = [AbstractEvent(role="drums.shaker", drum_kind="shaker",
                          start_beat=bar_start + p, duration_beats=0.15,
                          velocity=_vel(section, 75))
           for p in clave_positions]
    # Soft kick on 1
    out.append(AbstractEvent(
        role="drums.kick", drum_kind="kick",
        start_beat=bar_start, duration_beats=0.3,
        velocity=_vel(section, 80)))
    # 8th-note shakers (continuous texture)
    for half in range(8):
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + half * 0.5, duration_beats=0.08,
            velocity=_vel(section, 38 if half % 2 == 0 else 30),
        ))
    return out


# ── Trap hat-roll ───────────────────────────────────────────────────
@register("drums", "trap_hat_roll")
def trap_hat_roll(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # 808-style kick on 1 + occasional pickup
    out.append(AbstractEvent(role="drums.kick", drum_kind="kick",
                              start_beat=bar_start, duration_beats=1.0,
                              velocity=_vel(section, 115)))
    if float(rng.random()) < 0.5:
        out.append(AbstractEvent(role="drums.kick", drum_kind="kick",
                                  start_beat=bar_start + 2.5, duration_beats=0.5,
                                  velocity=_vel(section, 95)))
    # Snare on 3 (half-time)
    out.append(AbstractEvent(role="drums.snare", drum_kind="snare",
                              start_beat=bar_start + 2.0, duration_beats=0.5,
                              velocity=_vel(section, 100)))
    # Hat: 1/16ths default, with a 1/32 roll crescendoing on a random beat.
    # The roll velocity ramps 50→90 across its 4 sub-positions so it builds
    # tension into the next downbeat instead of sitting flat.
    roll_beat = int(float(rng.random()) * 4)
    for i in range(16):
        beat = bar_start + i * 0.25
        in_roll = (i // 4) == roll_beat
        if in_roll:
            # 1/32 doubles, velocity ramps across the roll
            sub_in_beat = i % 4   # 0..3 within the roll's beat
            for sub in range(2):
                # roll position 0..7 within the 4-step roll (since 4 steps × 2 subs)
                roll_pos = sub_in_beat * 2 + sub
                vel = int(50 + (90 - 50) * roll_pos / 7)
                out.append(AbstractEvent(
                    role="drums.hat", drum_kind="hat",
                    start_beat=beat + sub * 0.125, duration_beats=0.04,
                    velocity=_vel(section, vel),
                ))
        else:
            out.append(AbstractEvent(
                role="drums.hat", drum_kind="hat",
                start_beat=beat, duration_beats=0.05,
                velocity=_vel(section, 50 if i % 2 else 60),
            ))
    return out


# ── Section-end fills ──────────────────────────────────────────────
@register("drums", "fill_buildup")
def fill_buildup(ctx, chord, section, bar_index, *,
                  swing_ratio, density, humanize, rng):
    """One-bar buildup fill: keeps the kick on 1 and 3, adds an accelerating
    snare crescendo across the second half of the bar (8th, 8th, 16ths)
    and a crash on the (next) downbeat. Used on the last bar of a section
    before a kind-change (verse→chorus, etc.)."""
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # Kick on 1 — anchor the fill
    out.append(AbstractEvent(
        role="drums.kick", drum_kind="kick",
        start_beat=bar_start, duration_beats=0.25,
        velocity=_vel(section, 105),
    ))
    # Snare crescendo on beats 2 → 4 (8th, 8th, then four 16ths)
    snare_hits = [
        (2.0,  0.25, 65),
        (2.5,  0.25, 75),
        (3.0,  0.15, 85),
        (3.25, 0.15, 90),
        (3.5,  0.15, 100),
        (3.75, 0.15, 110),
    ]
    for off, dur, vel in snare_hits:
        out.append(AbstractEvent(
            role="drums.snare", drum_kind="snare",
            start_beat=bar_start + off, duration_beats=dur,
            velocity=_vel(section, vel),
        ))
    # Continuous 16th hat texture under the fill
    for i in range(16):
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + i * 0.25, duration_beats=0.05,
            velocity=_vel(section, 50 if i % 2 else 65),
        ))
    return out


@register("drums", "fill_snareroll")
def fill_snareroll(ctx, chord, section, bar_index, *,
                    swing_ratio, density, humanize, rng):
    """Classic 1-bar 16th-note snare roll. Keeps kick on 1; replaces the
    rest of the bar with continuously-crescendoing snare 16ths. Punchier
    than fill_buildup; better for chorus/drop transitions."""
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    out.append(AbstractEvent(
        role="drums.kick", drum_kind="kick",
        start_beat=bar_start, duration_beats=0.25,
        velocity=_vel(section, 105),
    ))
    # 14 snare 16ths from beat 0.5 to beat 4.0, crescendoing
    for i in range(14):
        beat_off = 0.5 + i * 0.25
        # Velocity ramp 60 → 115
        vel = int(60 + (115 - 60) * i / 13)
        out.append(AbstractEvent(
            role="drums.snare", drum_kind="snare",
            start_beat=bar_start + beat_off, duration_beats=0.20,
            velocity=_vel(section, vel),
        ))
    return out


# ── Jazz brushes ────────────────────────────────────────────────────
@register("drums", "jazz_brushes")
def jazz_brushes(ctx, chord, section, bar_index, *,
                  swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    out: list[AbstractEvent] = []
    # Ride on every 8th (swung)
    for half in range(8):
        accent = half == 0
        out.append(AbstractEvent(
            role="drums.ride", drum_kind="ride",
            start_beat=bar_start + half * 0.5, duration_beats=0.1,
            velocity=_vel(section, 55 if not accent else 70),
        ))
    # Ghost snare on 2 and 4
    for beat in (1, 3):
        out.append(AbstractEvent(
            role="drums.snare", drum_kind="snare",
            start_beat=bar_start + beat, duration_beats=0.2,
            velocity=_vel(section, 50),
        ))
    # Soft kick on 1 only
    out.append(AbstractEvent(
        role="drums.kick", drum_kind="kick",
        start_beat=bar_start, duration_beats=0.3,
        velocity=_vel(section, 70),
    ))
    return out


# ── DnB amen-lite ───────────────────────────────────────────────────
@register("drums", "dnb_amen_lite")
def dnb_amen_lite(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    # Classic amen-style: kicks on 1 + 2.5; snare on 2 + 3.75; hats 16ths
    out = [
        AbstractEvent(role="drums.kick", drum_kind="kick",
                       start_beat=bar_start + 0.0, duration_beats=0.25,
                       velocity=_vel(section, 115)),
        AbstractEvent(role="drums.kick", drum_kind="kick",
                       start_beat=bar_start + 2.5, duration_beats=0.25,
                       velocity=_vel(section, 100)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 1.0, duration_beats=0.25,
                       velocity=_vel(section, 110)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 3.75, duration_beats=0.25,
                       velocity=_vel(section, 105)),
        AbstractEvent(role="drums.snare", drum_kind="snare",
                       start_beat=bar_start + 1.5, duration_beats=0.15,
                       velocity=_vel(section, 60)),
    ]
    for i in range(16):
        out.append(AbstractEvent(
            role="drums.hat", drum_kind="hat",
            start_beat=bar_start + i * 0.25, duration_beats=0.04,
            velocity=_vel(section, 70 if i % 4 == 0 else 45),
        ))
    return out
