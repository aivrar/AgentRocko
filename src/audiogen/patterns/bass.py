"""Bass patterns — emit AbstractEvents on ``role='bass'``.

Each function gets the current Chord and emits one bar of bass notes. Pitches
come from the chord's ``bass_note`` (already in low-bass MIDI range from the
harmony engine) plus relative offsets per pattern.
"""
from __future__ import annotations

from ..events import AbstractEvent
from ..form import DYNAMICS_VELOCITY_MULT
from ..theory import chord_relative_semitone
from . import register


def _vel(section, base: int) -> int:
    mult = DYNAMICS_VELOCITY_MULT.get(getattr(section, "dynamics", "mf"), 1.0)
    return max(1, min(127, int(base * mult)))


def _next_root(ctx, bar_index: int, root: int) -> int:
    if bar_index + 1 < len(ctx.chords):
        return ctx.chords[bar_index + 1].bass_note
    return root


def _approach_to(root: int, next_root: int) -> int:
    if next_root == root:
        return root - 1
    return next_root - 1 if next_root > root else next_root + 1


def _weighted_choice(rng, items):
    total = sum(max(0.0, float(item[-1])) for item in items)
    if total <= 0:
        return items[0]
    r = float(rng.random()) * total
    acc = 0.0
    for item in items:
        acc += max(0.0, float(item[-1]))
        if r <= acc:
            return item
    return items[-1]


# ── Root only — solo piano, ambient, lo-fi ──────────────────────────
@register("bass", "root_only")
def root_only(ctx, chord, section, bar_index, *,
               swing_ratio, density, humanize, rng):
    return [AbstractEvent(
        role="bass", pitch=chord.bass_note,
        start_beat=bar_index * 4.0, duration_beats=4.0,
        velocity=_vel(section, 75),
    )]


# ── Walking bass — jazz, swing ──────────────────────────────────────
@register("bass", "walking")
def walking(ctx, chord, section, bar_index, *,
             swing_ratio, density, humanize, rng):
    """Quarter-note walking bass with shape variety.

    Picks one of several classic walking shapes per bar and uses the
    current scale (not just chord tones) for non-chord-tone middle notes.
    The fourth note of the bar is always an approach to the next chord's
    root — chromatic when the next root is a step away, scale-tone
    otherwise. Avoids the monotony of the previous "root→5→octave→approach"
    every bar.

    Shapes (degrees from chord root, where Db = chromatic flat-third):
      A. [1, 2, 3, 5]            — diatonic ascent
      B. [1, 3, 5, 6]            — chord ascent
      C. [8, 7, 5, 3]            — chord descent
      D. [1, 3, 5, approach]     — classic approach
      E. [1, b3, 3, 5]           — bluesy chromatic
      F. [5, 6, 5, 3]            — pivot around the 5th
    """
    bar_start = bar_index * 4.0
    root = chord.bass_note
    next_root = root
    if bar_index + 1 < len(ctx.chords):
        next_root = ctx.chords[bar_index + 1].bass_note
    # Approach tone: chromatic neighbor of next_root
    delta = next_root - root
    if abs(delta) <= 2:
        approach = next_root - 1 if delta >= 0 else next_root + 1
    else:
        approach = next_root - 1 if delta > 0 else next_root + 1

    # Resolve degree → MIDI above the chord root (root = chord.bass_note).
    # Chord-tone degrees (1,3,5,7) track the actual chord quality; passing
    # degrees (2,4,6) stay diatonic in the key; degrees > 7 wrap up an octave.
    # (Previously added a key-scale interval onto the chord root, which went
    # out of key / off the chord on every non-tonic bar.)
    def deg_midi(d):
        octs, base = divmod(d - 1, 7)
        off = chord_relative_semitone(
            base + 1, chord.root_pc, chord.quality, ctx.key_pc, ctx.scale)
        return root + off + 12 * octs

    # Shape weights — emphasize diatonic ascents and approach shapes
    shapes = [
        ("ascent",      [deg_midi(1), deg_midi(2), deg_midi(3), deg_midi(5)],          3),
        ("chord_up",    [deg_midi(1), deg_midi(3), deg_midi(5), deg_midi(6)],          2),
        ("chord_down",  [deg_midi(8), deg_midi(7), deg_midi(5), deg_midi(3)],          2),
        ("approach",    [deg_midi(1), deg_midi(3), deg_midi(5), approach],              3),
        ("blues",       [root,        root + 3,    root + 4,    root + 7],              1),
        ("pivot_five",  [deg_midi(5), deg_midi(6), deg_midi(5), deg_midi(3)],          1),
    ]
    weights = [w for _, _, w in shapes]
    total = sum(weights)
    r = float(rng.random()) * total
    cum = 0.0
    chosen = shapes[0]
    for s in shapes:
        cum += s[2]
        if r < cum:
            chosen = s
            break
    notes = chosen[1]
    return [AbstractEvent(
        role="bass", pitch=int(notes[i]),
        start_beat=bar_start + i, duration_beats=1.0,
        velocity=_vel(section, 75),
    ) for i in range(4)]


# ── Root–fifth alternating — bossa, country, polka ──────────────────
@register("bass", "root_fifth")
def root_fifth(ctx, chord, section, bar_index, *,
                swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    root = chord.bass_note
    fifth = root + 7
    next_root = _next_root(ctx, bar_index, root)
    approach = _approach_to(root, next_root)
    third = root + chord_relative_semitone(
        3, chord.root_pc, chord.quality, ctx.key_pc, ctx.scale)
    _, pattern, _weight = _weighted_choice(rng, [
        ("boom", [
            (0.0, root, 1.00, 82), (1.0, fifth, 1.00, 70),
            (2.0, root, 1.00, 82), (3.0, fifth, 1.00, 70),
        ], 4),
        ("pickup", [
            (0.0, root, 0.90, 84), (1.0, fifth, 0.85, 68),
            (2.0, root, 0.90, 82), (3.5, approach, 0.45, 74),
        ], 2),
        ("walk", [
            (0.0, root, 0.95, 80), (1.0, third, 0.90, 70),
            (2.0, fifth, 0.90, 76), (3.0, approach, 0.90, 72),
        ], 2),
    ])
    return [AbstractEvent(
        role="bass", pitch=int(pitch),
        start_beat=bar_start + beat, duration_beats=dur,
        velocity=_vel(section, vel),
    ) for beat, pitch, dur, vel in pattern]


# ── Octave-sync — synthwave, modern pop ─────────────────────────────
@register("bass", "octave_sync")
def octave_sync(ctx, chord, section, bar_index, *,
                 swing_ratio, density, humanize, rng):
    """Octave-doubled root on every beat — tight, modern feel."""
    bar_start = bar_index * 4.0
    root = chord.bass_note
    octave = root + 12
    next_root = _next_root(ctx, bar_index, root)
    approach = _approach_to(root, next_root)
    _, pattern, _weight = _weighted_choice(rng, [
        ("steady", [
            (0.0, root, 0.95, 86), (1.0, root, 0.88, 78),
            (2.0, root, 0.95, 86), (3.0, root, 0.88, 78),
        ], 4),
        ("octave_lift", [
            (0.0, root, 0.75, 88), (0.75, octave, 0.18, 70),
            (1.5, root, 0.45, 78), (2.0, root, 0.85, 86),
            (3.5, octave, 0.20, 72),
        ], 3),
        ("sync_push", [
            (0.0, root, 0.70, 88), (1.5, root, 0.45, 78),
            (2.0, octave, 0.45, 80), (2.5, root, 0.40, 76),
            (3.75, approach, 0.20, 70),
        ], 2),
    ])
    return [AbstractEvent(
        role="bass", pitch=int(pitch),
        start_beat=bar_start + beat, duration_beats=dur,
        velocity=_vel(section, vel),
    ) for beat, pitch, dur, vel in pattern]


# ── Dub root-and-hold — trap 808, dub, reggae ───────────────────────
@register("bass", "dub_root_hold")
def dub_root_hold(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    """Sustain the root for the whole bar — gives space for the kick to
    breathe. The note glides into the next chord's root if the next root
    is within an octave (the trap 808 sub-slide). Optional pickup note
    otherwise."""
    bar_start = bar_index * 4.0
    root = chord.bass_note
    next_root = root
    has_next = bar_index + 1 < len(ctx.chords)
    if has_next:
        next_root = ctx.chords[bar_index + 1].bass_note
    # Glide if next_root is within an octave (otherwise pickup approach)
    glide = has_next and abs(next_root - root) <= 12 and float(rng.random()) < 0.6
    out = [AbstractEvent(
        role="bass", pitch=root,
        start_beat=bar_start,
        duration_beats=4.0 if glide else 3.5,
        velocity=_vel(section, 95),
        glide_to_next=glide,
    )]
    if not glide and has_next and float(rng.random()) < 0.30:
        approach = next_root - 1 if next_root > root else next_root + 1
        out.append(AbstractEvent(
            role="bass", pitch=approach,
            start_beat=bar_start + 3.75, duration_beats=0.25,
            velocity=_vel(section, 80),
        ))
    return out


# ── 16th sub — acid, techno, fast electronic ────────────────────────
@register("bass", "sixteenth_sub")
def sixteenth_sub(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    """Tight 16th-note sub-bass with syncopated rests + occasional octave
    jumps. The hypnotic acid-house / Detroit-techno feel."""
    bar_start = bar_index * 4.0
    root = chord.bass_note
    out: list[AbstractEvent] = []
    # Rotate the rest grid and accent octave jumps per bar. The selected
    # section pattern stays coherent, but seeds now change low-end rhythm.
    rot = int(rng.integers(0, 4)) if hasattr(rng, "integers") else int(float(rng.random()) * 4)
    rests = {(i + rot) % 16 for i in {3, 11, 14}}
    if float(rng.random()) < 0.35:
        rests.add(int(rng.integers(1, 15)) if hasattr(rng, "integers") else 7)
    jump_base = {5, 9}
    if float(rng.random()) < 0.45:
        jump_base.add(int(rng.integers(1, 15)) if hasattr(rng, "integers") else 12)
    octave_jumps = {(i + rot) % 16 for i in jump_base}
    for i in range(16):
        if i in rests:
            continue
        note = root + (12 if i in octave_jumps else 0)
        accent = (i % 4 == 0)
        vel = 90 if accent else 65
        if i in octave_jumps:
            vel += 8
        out.append(AbstractEvent(
            role="bass", pitch=int(note),
            start_beat=bar_start + i * 0.25, duration_beats=0.18,
            velocity=_vel(section, vel),
        ))
    return out


# ── Slap-pop — funk ────────────────────────────────────────────────
@register("bass", "slap_pop")
def slap_pop(ctx, chord, section, bar_index, *,
              swing_ratio, density, humanize, rng):
    """Funky 16th-note pattern with octave pops on the off-beats."""
    bar_start = bar_index * 4.0
    root = chord.bass_note
    octave = root + 12
    pattern = [
        (0.0,   root,    100),
        (0.5,   root,    65),
        (0.75,  octave,  85),    # pop
        (1.0,   root,    90),
        (1.5,   root,    65),
        (2.0,   root,    100),
        (2.5,   octave,  85),    # pop
        (3.0,   root,    85),
        (3.25,  root,    60),
        (3.75,  octave,  80),    # pop
    ]
    if float(rng.random()) < 0.45:
        pattern.append((1.75, root + 7, 62))
    if float(rng.random()) < 0.35:
        pattern.append((3.5, _approach_to(root, _next_root(ctx, bar_index, root)), 68))
    pattern.sort(key=lambda x: x[0])
    return [AbstractEvent(
        role="bass", pitch=int(p),
        start_beat=bar_start + b, duration_beats=0.2,
        velocity=_vel(section, v),
    ) for (b, p, v) in pattern]
