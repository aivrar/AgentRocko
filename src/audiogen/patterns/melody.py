"""Melody / lead patterns — emit AbstractEvents on ``role='lead'``.

Patterns either generate notes directly from chord-tones (simple cases) or
take a precomputed Motif and translate its scale-degree integers into MIDI
notes within the current chord's voicing.
"""
from __future__ import annotations

from ..events import AbstractEvent
from ..form import DYNAMICS_VELOCITY_MULT
from . import register


def _vel(section, base: int) -> int:
    mult = DYNAMICS_VELOCITY_MULT.get(getattr(section, "dynamics", "mf"), 1.0)
    return max(1, min(127, int(base * mult)))


def _scale_to_midi(degree: int, ctx, key_pc: int) -> int:
    """Map a 1-indexed scale degree to a MIDI note in the lead octave (5)."""
    from ..theory import scale_degree_to_semitone
    semi = scale_degree_to_semitone(degree, ctx.scale)
    return 60 + key_pc + semi   # C5 area


def _motif_degree_to_midi(degree: int, chord, ctx, lead_octave: int = 5) -> int:
    """Map a motif scale-degree to a concrete MIDI pitch *relative to the
    current chord*.

    For each motif degree:
      1. Compute the offset above the chord root via ``chord_relative_semitone``
         — chord-tone degrees (1,3,5,7) track the actual chord quality, passing
         degrees (2,4,6) stay diatonic in the key.
      2. If the resulting PC is in ``chord.voicing``, snap to the matching
         voiced chord tone (closest to the lead octave).
      3. Otherwise, use the computed tone directly (a passing/colour tone).

    This fixes the bug where the key's interval pattern was built on the chord
    root, putting the same motif out of key (and off the chord) on every chord
    that wasn't the tonic.
    """
    from ..theory import chord_relative_semitone
    n_scale = max(1, len(ctx.scale))
    octave_shift = (degree - 1) // n_scale
    base_degree = ((degree - 1) % n_scale) + 1   # 1..n_scale

    off = chord_relative_semitone(
        base_degree, chord.root_pc, chord.quality, ctx.key_pc, ctx.scale)
    target_pc = (chord.root_pc + off) % 12

    # Prefer a chord-tone match over a scale-tone (the chord-tone is a
    # voiced note we know is "in" the harmony at this bar). Fall back to
    # the scale-tone if no chord-tone has the right pitch class.
    candidates = [n for n in chord.voicing if (n % 12) == target_pc]
    if candidates:
        # Pick the chord-tone closest to the lead octave so transposition
        # via octave_shift stays sensible.
        target_midi = 12 * lead_octave + target_pc
        note = min(candidates, key=lambda n: abs(n - target_midi))
        while note < target_midi - 6:
            note += 12
        while note > target_midi + 6:
            note -= 12
        return int(note + 12 * octave_shift)

    return int(12 * lead_octave + chord.root_pc + off + 12 * octave_shift)


# ── Arpeggio up — synthwave / chiptune lead ─────────────────────────
@register("melody", "arp_up")
def arp_up(ctx, chord, section, bar_index, *,
            swing_ratio, density, humanize, rng):
    """Ascending arpeggio across chord tones, 8 notes per bar."""
    bar_start = bar_index * 4.0
    tones = list(chord.voicing)   # MIDI pitches
    if not tones:
        return []
    out = []
    for step in range(8):
        # Octave-shift higher half by +12 for two-octave arpeggio
        idx = step % len(tones)
        note = tones[idx] + (12 if step >= 4 else 0)
        out.append(AbstractEvent(
            role="lead", pitch=int(note),
            start_beat=bar_start + step * 0.5, duration_beats=0.45,
            velocity=_vel(section, 70),
            pan=0.3 if step % 2 else -0.3,
        ))
    return out


# ── Arpeggio down — gentler, descending ─────────────────────────────
@register("melody", "arp_down")
def arp_down(ctx, chord, section, bar_index, *,
              swing_ratio, density, humanize, rng):
    bar_start = bar_index * 4.0
    tones = list(reversed(chord.voicing))
    if not tones:
        return []
    out = []
    for step in range(8):
        idx = step % len(tones)
        note = tones[idx] + (12 if step >= 4 else 0)
        out.append(AbstractEvent(
            role="lead", pitch=int(note),
            start_beat=bar_start + step * 0.5, duration_beats=0.45,
            velocity=_vel(section, 65),
        ))
    return out


# ── Chord-tone walk — jazz / lounge ─────────────────────────────────
@register("melody", "chord_tone_walk")
def chord_tone_walk(ctx, chord, section, bar_index, *,
                     swing_ratio, density, humanize, rng):
    """Walk through chord tones with one passing tone — bebop-ish."""
    bar_start = bar_index * 4.0
    tones = list(chord.voicing)
    if not tones:
        return []
    base = [0, 1, 2, 1, 0, 1, 2, 3 % len(tones)]
    out = []
    for step, t_idx in enumerate(base):
        note = tones[t_idx % len(tones)]
        # 25% chance of a passing tone (semitone above)
        if float(rng.random()) < 0.25:
            note += 1
        out.append(AbstractEvent(
            role="lead", pitch=int(note),
            start_beat=bar_start + step * 0.5, duration_beats=0.45,
            velocity=_vel(section, 65),
        ))
    return out


# ── Pentatonic fragment — modal / melodic ───────────────────────────
@register("melody", "pentatonic_fragment")
def pentatonic_fragment(ctx, chord, section, bar_index, *,
                         swing_ratio, density, humanize, rng):
    """Sparse 4-note phrase from the pentatonic scale."""
    bar_start = bar_index * 4.0
    # Use pentatonic_minor degrees mapped from current scale's minor-pentatonic
    pent_degrees = [1, 3, 5, 6, 8]   # 1-3-5-6-8 of any 7-note scale
    out = []
    for step in range(4):
        deg = pent_degrees[int(float(rng.random()) * len(pent_degrees))]
        note = _scale_to_midi(deg, ctx, ctx.key_pc)
        out.append(AbstractEvent(
            role="lead", pitch=int(note),
            start_beat=bar_start + step * 1.0, duration_beats=0.85,
            velocity=_vel(section, 70),
        ))
    return out


# ── Chord sustain — full-bar voicing for pads / drones / cinematic ─
@register("melody", "chord_sustain")
def chord_sustain(ctx, chord, section, bar_index, *,
                   swing_ratio, density, humanize, rng):
    """Sustain every note of the chord's voicing for the full bar.

    Used by drone / ambient / cinematic recipes that want a slow-evolving
    pad rather than a percussive lead. Velocity is deliberately quiet so
    the pad sits behind any other voices that might be present.
    """
    bar_start = bar_index * 4.0
    return [AbstractEvent(
        role="lead", pitch=int(note),
        start_beat=bar_start, duration_beats=4.0,
        velocity=_vel(section, 55),
    ) for note in chord.voicing]


# ── Chord pulse — quarter-note chord stab on each beat ──────────────
@register("melody", "chord_pulse")
def chord_pulse(ctx, chord, section, bar_index, *,
                 swing_ratio, density, humanize, rng):
    """Beat-aligned chord stabs — used for keys/comping in pop and trap."""
    bar_start = bar_index * 4.0
    out = []
    for beat in range(4):
        for note in chord.voicing:
            out.append(AbstractEvent(
                role="lead", pitch=int(note),
                start_beat=bar_start + beat, duration_beats=0.85,
                velocity=_vel(section, 60),
            ))
    return out


# ── Motif-with-variation — uses a precomputed Motif from motif.py ──
def _section_first_bar(ctx, section) -> int:
    """Return the absolute bar index where ``section`` starts."""
    cursor = 0
    # Form sections live on ctx via current_section_idx + the harmony chord list.
    # When ctx exposes the form sections list directly, use it; otherwise
    # walk via ctx.section_motifs keys (always present when motif-with-variation
    # is in use).
    sections = getattr(ctx, "_form_sections", None)
    if sections is None:
        return 0
    for s in sections:
        if s is section:
            return cursor
        cursor += s.bars
    return 0


@register("melody", "motif_with_variation")
def motif_with_variation(ctx, chord, section, bar_index, *,
                          swing_ratio, density, humanize, rng):
    """Translate the section's motif into MIDI notes, chord-aware, cycled.

    Behaviour:
      - Looks up ``ctx.section_motifs[ctx.current_section_idx]`` (set by
        the composer) so each section plays its own variation. Falls back
        to ``ctx.motif`` then to ``arp_up`` if neither is set.
      - Maps each motif scale-degree against the *current chord at that
        bar* via ``_motif_degree_to_midi`` so the same motif sounds in-key
        under every chord in the progression.
      - Cycles the motif through the section: a 2-beat motif in an 8-bar
        verse plays 16 times, a 6-beat motif plays cycles that span bar
        boundaries naturally.
      - Skips ``None`` pitches (rests).
      - Each bar emits only events that *start* in that bar.
    """
    motif = None
    section_motifs = getattr(ctx, "section_motifs", None)
    if section_motifs:
        idx = getattr(ctx, "current_section_idx", 0)
        motif = section_motifs.get(idx)
    if motif is None:
        motif = getattr(ctx, "motif", None)
    if motif is None:
        return arp_up(ctx, chord, section, bar_index,
                       swing_ratio=swing_ratio, density=density,
                       humanize=humanize, rng=rng)

    motif_len_beats = sum(motif.rhythm)
    if motif_len_beats <= 0:
        return []

    section_start_bar = _section_first_bar(ctx, section)
    bar_in_section = bar_index - section_start_bar
    bar_lo = bar_in_section * 4.0
    bar_hi = bar_lo + 4.0
    section_total_beats = section.bars * 4.0
    n_cycles = max(1, int(section_total_beats / motif_len_beats) + 1)

    out: list[AbstractEvent] = []
    for cycle in range(n_cycles):
        cycle_start = cycle * motif_len_beats
        if cycle_start >= section_total_beats:
            break
        cursor_in_cycle = 0.0
        for pitch_deg, dur in zip(motif.pitches, motif.rhythm):
            ev_section_beat = cycle_start + cursor_in_cycle
            cursor_in_cycle += dur
            if ev_section_beat >= section_total_beats:
                break
            if ev_section_beat < bar_lo or ev_section_beat >= bar_hi:
                continue
            if pitch_deg is None:
                continue
            ev_chord = ctx.chords[bar_index] if bar_index < len(ctx.chords) else chord
            note = _motif_degree_to_midi(pitch_deg, ev_chord, ctx)
            abs_beat = section_start_bar * 4.0 + ev_section_beat
            out.append(AbstractEvent(
                role="lead", pitch=int(note),
                start_beat=abs_beat, duration_beats=dur * 0.95,
                velocity=_vel(section, 72),
            ))
    return out
