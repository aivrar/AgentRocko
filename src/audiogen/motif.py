"""Motif generation + variation — the melody composer.

A Motif is a compact 1-2 bar phrase expressed in *scale-degree integers*
(not MIDI pitches). Patterns are responsible for landing each scale-degree
on a specific MIDI note from the current chord's voicing.

The point of variation operations (``vary``) and ``call_response`` is to
make a 60-second track feel like one evolving idea rather than the same
4-bar loop repeated. The chorus reuses the verse motif transposed up a
fifth; the bridge plays the retrograde; the outro plays the augmented form
at half speed. Listener perceives "same idea, evolved" instead of
"4-bar copy-paste".
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Motif:
    """A short melodic phrase.

    ``pitches`` are 1-indexed scale degrees (1=root, 5=fifth, 8=octave).
    A pitch of ``None`` is a rest. Negative degrees and degrees > scale
    length wrap by octaves.
    ``rhythm`` is per-note duration in beats; len(rhythm) must equal
    len(pitches).
    """
    pitches: list   # list[int | None]
    rhythm: list[float]
    seed_strategy: str = "chord_tone_walk"

    def __post_init__(self):
        if len(self.pitches) != len(self.rhythm):
            raise ValueError(
                f"Motif pitches ({len(self.pitches)}) and rhythm "
                f"({len(self.rhythm)}) length mismatch"
            )

    @property
    def total_beats(self) -> float:
        return sum(self.rhythm)

    def copy(self) -> "Motif":
        return Motif(
            pitches=list(self.pitches),
            rhythm=list(self.rhythm),
            seed_strategy=self.seed_strategy,
        )


# ── Seed-motif strategies ───────────────────────────────────────────
def _strategy_chord_tone_walk(rng) -> Motif:
    """8 eighth-notes walking through chord tones with one passing tone."""
    base = [1, 3, 5, 3, 1, 3, 5, 8]
    # 25% chance to substitute one note with a passing tone
    if float(rng.random()) < 0.25:
        idx = int(rng.random() * len(base))
        base[idx] = base[idx] + int(rng.random() * 3) - 1
    return Motif(pitches=base, rhythm=[0.5] * 8, seed_strategy="chord_tone_walk")


def _strategy_pentatonic_fragment(rng) -> Motif:
    """4 quarter notes from the pentatonic — open and ambiguous."""
    # Pentatonic-major scale degrees: 1, 2, 3, 5, 6
    pent = [1, 2, 3, 5, 6, 8]
    pitches = [int(pent[int(float(rng.random()) * len(pent))]) for _ in range(4)]
    return Motif(pitches=pitches, rhythm=[1.0] * 4, seed_strategy="pentatonic_fragment")


def _strategy_arpeggio_up(rng) -> Motif:
    """Ascending arpeggio across two octaves."""
    return Motif(pitches=[1, 3, 5, 8, 10, 8, 5, 3], rhythm=[0.5] * 8,
                  seed_strategy="arpeggio_up")


def _strategy_pivot(rng) -> Motif:
    """Anchor on the 5th, dance around it."""
    return Motif(pitches=[5, 6, 5, 4, 5, 6, 5, 3], rhythm=[0.5] * 8,
                  seed_strategy="pivot")


def _strategy_long_short(rng) -> Motif:
    """Half-note + four sixteenth-notes — speech-like."""
    return Motif(pitches=[1, 3, 5, 6, 5], rhythm=[2.0, 0.5, 0.5, 0.5, 0.5],
                  seed_strategy="long_short")


def _strategy_call_with_rest(rng) -> Motif:
    """4-note call, rest, then a 2-note tag — gives the phrase room to breathe."""
    return Motif(
        pitches=[3, 5, 8, 5, None, 3, 1],
        rhythm=[0.5, 0.5, 0.5, 0.5, 1.0, 0.5, 0.5],
        seed_strategy="call_with_rest",
    )


def _strategy_question_answer(rng) -> Motif:
    """A 4-beat 'question' rising to the 5, brief rest, then a 4-beat
    'answer' that resolves down to the root. The cadence is implicit
    because the answer ends on degree 1."""
    return Motif(
        pitches=[1, 3, 5, 6, None, 5, 3, 2, 1],
        rhythm=[0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0],
        seed_strategy="question_answer",
    )


_STRATEGIES = {
    "chord_tone_walk":    _strategy_chord_tone_walk,
    "pentatonic_fragment": _strategy_pentatonic_fragment,
    "arpeggio_up":        _strategy_arpeggio_up,
    "pivot":              _strategy_pivot,
    "long_short":         _strategy_long_short,
    "call_with_rest":     _strategy_call_with_rest,
    "question_answer":    _strategy_question_answer,
}


def seed_motif(strategy: str, rng) -> Motif:
    """Generate a fresh 2-bar motif using one of the named strategies.
    Falls back to ``chord_tone_walk`` if the strategy name is unknown."""
    fn = _STRATEGIES.get(strategy, _strategy_chord_tone_walk)
    return fn(rng)


# ── Variation operations (all rest-safe — None pitches pass through) ────
def _op_transpose_in_scale(m: Motif, rng) -> Motif:
    """Shift every (non-rest) pitch up by 1-4 scale degrees."""
    shift = 1 + int(float(rng.random()) * 4)
    return Motif(pitches=[(None if p is None else p + shift) for p in m.pitches],
                  rhythm=list(m.rhythm),
                  seed_strategy=m.seed_strategy)


def _op_retrograde(m: Motif, rng) -> Motif:
    """Reverse the motif (last note first)."""
    return Motif(pitches=list(reversed(m.pitches)),
                  rhythm=list(reversed(m.rhythm)),
                  seed_strategy=m.seed_strategy)


def _op_augment(m: Motif, rng) -> Motif:
    """Stretch all rhythms by 2× (half-time)."""
    return Motif(pitches=list(m.pitches),
                  rhythm=[r * 2 for r in m.rhythm],
                  seed_strategy=m.seed_strategy)


def _op_diminish(m: Motif, rng) -> Motif:
    """Compress all rhythms by 2× (double-time)."""
    return Motif(pitches=list(m.pitches),
                  rhythm=[r * 0.5 for r in m.rhythm],
                  seed_strategy=m.seed_strategy)


def _op_invert(m: Motif, rng) -> Motif:
    """Reflect the contour around the first non-rest pitch."""
    anchor = next((p for p in m.pitches if p is not None), None)
    if anchor is None:
        return m.copy()
    return Motif(
        pitches=[(None if p is None else anchor - (p - anchor)) for p in m.pitches],
        rhythm=list(m.rhythm),
        seed_strategy=m.seed_strategy,
    )


def _op_ornament(m: Motif, rng) -> Motif:
    """Add a chromatic neighbor tone before each long enough non-rest note
    (doubles its note count)."""
    new_pitches: list = []
    new_rhythm: list[float] = []
    for p, r in zip(m.pitches, m.rhythm):
        if p is not None and r >= 0.4 and float(rng.random()) < 0.5:
            # Pick a +1 or -1 neighbor (never 0, which would just repeat p)
            offset = 1 if float(rng.random()) < 0.5 else -1
            new_pitches.append(p + offset)
            new_rhythm.append(r * 0.25)
            new_pitches.append(p)
            new_rhythm.append(r * 0.75)
        else:
            new_pitches.append(p)
            new_rhythm.append(r)
    return Motif(pitches=new_pitches, rhythm=new_rhythm,
                  seed_strategy=m.seed_strategy)


def _op_sequence(m: Motif, rng) -> Motif:
    """Repeat the motif a step higher (a sequence in classical theory)."""
    second_half = [(None if p is None else p + 2) for p in m.pitches]
    return Motif(pitches=list(m.pitches) + second_half,
                  rhythm=list(m.rhythm) + list(m.rhythm),
                  seed_strategy=m.seed_strategy)


def _op_subset(m: Motif, rng) -> Motif:
    """First half only — used for sparse intros/outros."""
    half = max(1, len(m.pitches) // 2)
    return Motif(pitches=list(m.pitches[:half]),
                  rhythm=list(m.rhythm[:half]),
                  seed_strategy=m.seed_strategy)


_OPS = {
    "transpose_in_scale": _op_transpose_in_scale,
    "retrograde":         _op_retrograde,
    "augment":            _op_augment,
    "diminish":           _op_diminish,
    "invert":             _op_invert,
    "ornament":           _op_ornament,
    "sequence":           _op_sequence,
    "subset":             _op_subset,
}


def vary(motif: Motif, op: str, rng) -> Motif:
    """Apply one named variation. Unknown ops return a copy."""
    fn = _OPS.get(op)
    return fn(motif, rng) if fn else motif.copy()


# ── Call & response ─────────────────────────────────────────────────
def call_response(call: Motif, rng) -> Motif:
    """Generate an answering motif by inverting the call's contour and
    landing on a strong cadence tone (1, 3, or 5)."""
    answer = _op_invert(call, rng)
    # Force the last pitch onto a chord tone for cadential resolution
    cadence = (1, 3, 5)[int(float(rng.random()) * 3)]
    if answer.pitches:
        answer.pitches[-1] = cadence
    return answer


# ── Per-section variation map ───────────────────────────────────────
# When the form has multiple sections, each section gets a variant of the
# seed motif so the same idea evolves across the song instead of
# repeating identically. The mapping below picks one of a few stylistically
# appropriate variations per section kind; the actual choice is randomized
# (via ``rng``) so two renders of the same recipe still differ.
_SECTION_VARIATIONS: dict[str, list[str]] = {
    "intro":     ["subset", "augment"],
    "verse":     [],                         # original motif, unmodified
    "chorus":    ["transpose_in_scale", "sequence", "ornament"],
    "bridge":    ["retrograde", "invert"],
    "breakdown": ["subset", "diminish"],
    "outro":     ["augment"],
}


def vary_for_section(seed: Motif, section_kind: str, rng) -> Motif:
    """Return a variant of ``seed`` appropriate for the given section kind.

    Verse keeps the original (so the verse-as-default is the listener's
    reference). Chorus/bridge/intro/outro pick from a small per-kind pool
    of variation operators, sometimes chained for stronger contrast on
    bridge sections.
    """
    ops = _SECTION_VARIATIONS.get(section_kind) or []
    if not ops:
        return seed.copy()
    # Pick one op for chorus/intro/outro; chain two for bridge for max contrast
    op_name = ops[int(float(rng.random()) * len(ops))]
    out = vary(seed, op_name, rng)
    if section_kind == "bridge" and len(ops) > 1 and float(rng.random()) < 0.5:
        op2 = ops[int(float(rng.random()) * len(ops))]
        out = vary(out, op2, rng)
    return out
