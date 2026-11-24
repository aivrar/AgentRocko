"""Harmony engine — given (key, mode, form, recipe), emit per-bar Chords.

``build_harmony()`` walks the Form section by section, picks a progression
per section from the recipe's ``progression_pool``, voices each chord with
``voice_lead()`` so consecutive chords share notes (avoiding the jarring
whole-octave jumps the legacy renderers had), and returns a
``HarmonyContext`` the patterns and motif generator read from.

Voice leading searches inversions across three neighboring octaves and chooses
the candidate with the lowest bounded movement cost from the prior voicing.
"""
from __future__ import annotations

from dataclasses import dataclass

from .theory import (
    SCALES,
    CHORD_QUALITIES,
    PROGRESSIONS_V2,
    Chord,
    scale_degree_to_semitone,
)


@dataclass
class HarmonyContext:
    """Pre-computed musical context for one render. Built once per generate
    call and passed read-only to every pattern."""
    key_pc: int                    # 0..11
    mode: str                      # 'major' | 'minor' | 'dorian' | ...
    scale: list[int]               # SCALES[mode]
    bpm: float
    beats_per_bar: int             # currently always 4
    ticks_per_beat: int            # MIDI; the NumPy engine ignores
    chords: list[Chord]            # one entry per bar of the whole track
    seed: int                      # the rng seed for reproducibility


# ── Voicing ─────────────────────────────────────────────────────────
def _voicing_distance(prev: tuple[int, ...], cand: tuple[int, ...]) -> float:
    """Sum-of-minimum-movement between two chord voicings.

    For each note in ``prev``, find the closest note in ``cand`` and take
    the absolute semitone distance; sum these distances. This is a
    surrogate for proper voice-leading cost (where each voice is tracked
    independently) and is cheap enough to evaluate over many candidates.
    """
    if not prev or not cand:
        return 0.0
    total = 0.0
    for n in prev:
        total += min(abs(n - c) for c in cand)
    return total


def voice_lead(prev_voicing: tuple[int, ...], new_root_pc: int,
               quality: str, target_octave: int = 4) -> tuple[int, ...]:
    """Pick the chord voicing (across inversions × octaves) that minimises
    voice-movement from ``prev_voicing``.

    Search space: every inversion of (root + quality) at three octaves.
    The kth inversion of an n-note chord is built by raising the lowest k
    chord-tones by an octave (the textbook definition: 1st inv has the 3rd
    in the bass, 2nd inv has the 5th in the bass, etc.). Candidates are
    further filtered to keep the bass note within a sensible range
    (target_octave-1 .. target_octave+1) so we don't end up with sub-bass
    voicings of extension chords.
    """
    intervals = CHORD_QUALITIES.get(quality, CHORD_QUALITIES["maj"])
    n_tones = len(intervals)
    bass_lo = (target_octave - 1) * 12 + new_root_pc - 6
    bass_hi = (target_octave + 1) * 12 + new_root_pc + 6
    candidates: list[tuple[int, ...]] = []
    for octave_offset in (-1, 0, 1):
        root_midi = (target_octave + octave_offset) * 12 + new_root_pc
        # Root position
        root_voicing = [root_midi + i for i in intervals]
        for inversion in range(n_tones):
            # Build the kth inversion: raise the lowest k tones by one octave
            voicing = list(root_voicing)
            for k in range(inversion):
                voicing[k] += 12
            voicing.sort()
            bass = voicing[0]
            if bass_lo <= bass <= bass_hi:
                candidates.append(tuple(voicing))

    if not candidates:
        # Defensive fallback — empty range should never happen given the
        # ±1 octave search, but if it does, return root position at target.
        root_midi = target_octave * 12 + new_root_pc
        return tuple(root_midi + i for i in intervals)

    if not prev_voicing:
        # First chord: pick the candidate whose bass is closest to target
        target_bass = target_octave * 12 + new_root_pc
        return min(candidates, key=lambda v: abs(v[0] - target_bass))
    return min(candidates, key=lambda v: _voicing_distance(prev_voicing, v))


# ── Progression sampling ────────────────────────────────────────────
def _normalize_weights(weights: list[float]) -> list[float]:
    s = sum(weights)
    if s <= 0:
        return [1.0 / len(weights)] * len(weights)
    return [w / s for w in weights]


def _pick_weighted(rng, options: list, weights: list[float]):
    """Pick one element from ``options`` weighted by ``weights``. Uses a
    cumulative-sum draw so it works with both numpy.random.Generator and
    Python's random module."""
    norm = _normalize_weights(weights)
    if hasattr(rng, "random"):
        # numpy Generator and python random both have .random() returning
        # uniform in [0, 1). numpy returns ndarray with no args though, so
        # cast to float.
        r = float(rng.random())
    else:
        # fall back to choice
        return options[0]
    cum = 0.0
    for opt, w in zip(options, norm):
        cum += w
        if r < cum:
            return opt
    return options[-1]


# Per-chord-function whitelists for chord_quality_bias swaps. A "tonic"
# chord (scale degree 1, 6 in major; 1, 3 in minor) can take colour
# qualities like maj7/m7/add9 but should never become a dim or aug. A
# "dominant" (degree 5, 7) can take 7/9/13/sus4 but should never become a
# minor. This restricts the bias to functionally appropriate substitutions
# so the recipe can request "more colour" without breaking key.
_FUNCTION_ALLOWED: dict[str, set[str]] = {
    "tonic":       {"maj", "min", "maj7", "m7", "6", "m6", "add9", "sus2", "m9"},
    "subdominant": {"maj", "min", "maj7", "m7", "9", "add9", "sus2", "sus4"},
    "dominant":    {"maj", "7", "9", "13", "sus4"},
    "other":       {"maj", "min", "maj7", "m7", "sus2", "sus4", "dim",
                    "m7b5", "m9", "9", "7"},
}


def _chord_function(degree: int, mode: str) -> str:
    """Map a scale degree to a functional category. Major: tonic={1,6};
    subdominant={2,4}; dominant={5,7}. Minor: tonic={1,3}; subdominant={4,6};
    dominant={5,7}. Anything outside these returns 'other' (whole-tone
    bias whitelist)."""
    if mode == "minor":
        if degree in (1, 3):
            return "tonic"
        if degree in (4, 6):
            return "subdominant"
        if degree in (5, 7):
            return "dominant"
    else:
        if degree in (1, 6):
            return "tonic"
        if degree in (2, 4):
            return "subdominant"
        if degree in (5, 7):
            return "dominant"
    return "other"


# ── Build the per-bar chord sequence for a Form ─────────────────────
def build_harmony(form, recipe_harmony: dict, key_pc: int, mode: str,
                   bpm: float, seed: int, rng) -> HarmonyContext:
    """Walk ``form`` section by section, emit one Chord per bar.

    ``recipe_harmony`` shape::

        {
          "scale":            "major"  | "minor" | ...,
          "progression_pool": [(progression_id, weight), ...],
          "chord_quality_bias": {"maj": 2, "maj7": 1, ...},  # optional
          "modulation_chance": 0.0,                          # optional
          "modal_borrow_chance": 0.0,                        # optional
        }

    Per-section behaviour: sample one progression from the pool (so a verse
    may use ``i-VI-III-VII`` while the bridge uses ``andalusian``); for each
    bar, emit a Chord with quality occasionally upgraded per
    ``chord_quality_bias`` (constrained by chord function — a tonic won't
    become a dim, a dominant won't become a minor); voice-lead from the
    previous bar; on chorus entries, optionally borrow the iv (or IV) chord
    from the parallel mode for added emotional contrast.
    """
    scale_name = recipe_harmony.get("scale", mode)
    scale = SCALES.get(scale_name, SCALES.get(mode, SCALES["major"]))
    progression_pool = recipe_harmony.get("progression_pool") or [("I-V-vi-IV", 1.0)]
    quality_bias = recipe_harmony.get("chord_quality_bias", {})
    modal_borrow_chance = float(recipe_harmony.get("modal_borrow_chance", 0.20))
    bias_apply_rate = float(recipe_harmony.get("quality_bias_rate", 0.12))
    bias_apply_rate = max(0.0, min(0.5, bias_apply_rate))

    chords: list[Chord] = []
    prev_voicing: tuple[int, ...] = ()
    bar_cursor = 0

    for section in form.sections:
        # Pick a progression for this section. Honour an explicit override.
        prog_id = section.progression_id or _pick_weighted(
            rng,
            [p for p, _ in progression_pool],
            [w for _, w in progression_pool],
        )
        prog = PROGRESSIONS_V2.get(prog_id, PROGRESSIONS_V2["I-V-vi-IV"])

        for bar_in_section in range(section.bars):
            degree, base_quality = prog[bar_in_section % len(prog)]
            quality = base_quality
            # Constrained quality bias: only swap to qualities that are
            # functionally appropriate for this chord's scale degree.
            if quality_bias and float(rng.random()) < bias_apply_rate:
                fn = _chord_function(degree, mode)
                allowed = _FUNCTION_ALLOWED.get(fn, _FUNCTION_ALLOWED["other"])
                filtered = [(q, w) for q, w in quality_bias.items() if q in allowed]
                if filtered:
                    quality = _pick_weighted(
                        rng,
                        [q for q, _ in filtered],
                        [float(w) for _, w in filtered],
                    )

            semi_offset = scale_degree_to_semitone(degree, scale)
            root_pc = (key_pc + semi_offset + section.key_offset_semitones) % 12
            voicing = voice_lead(prev_voicing, root_pc, quality, target_octave=4)
            bass_midi = 12 * 2 + root_pc        # MIDI ~ C2..B2 → low bass

            new_chord = Chord(
                root_pc=root_pc,
                quality=quality,
                bar_index=bar_cursor + bar_in_section,
                beats=4.0,
                voicing=voicing,
                bass_note=bass_midi,
                scale_degree=degree,
            )

            # Modal borrowing: on the FIRST bar of a chorus (or bridge),
            # if it lands on the IV/iv chord, optionally swap it for the
            # parallel-mode equivalent (the "minor four" in a major key,
            # or "Major IV" in a minor key — a common chorus lift).
            if (bar_in_section == 0 and section.kind in ("chorus", "bridge")
                    and degree == 4 and modal_borrow_chance > 0
                    and float(rng.random()) < modal_borrow_chance):
                parallel = "minor" if mode == "major" else "major"
                new_chord = borrow_chord(new_chord, parallel)
                voicing = new_chord.voicing

            chords.append(new_chord)
            prev_voicing = voicing

        bar_cursor += section.bars

    return HarmonyContext(
        key_pc=key_pc,
        mode=mode,
        scale=scale,
        bpm=bpm,
        beats_per_bar=4,
        ticks_per_beat=480,
        chords=chords,
        seed=seed,
    )


# ── Modal borrowing — used by recipes for bridge / chorus lifts ─────
def borrow_chord(chord: Chord, parallel_mode: str) -> Chord:
    """Map ``chord`` to its parallel-mode equivalent.

    Example: in a major-key piece, calling ``borrow_chord(iv_chord, 'minor')``
    yields the iv chord borrowed from the parallel minor — a darker colour
    often used in choruses (the "minor four" trick). v1 only supports the
    major↔minor swap; v2 will handle dorian/mixolydian borrowing.
    """
    if parallel_mode == "minor" and chord.quality == "maj":
        new_quality = "min"
    elif parallel_mode == "major" and chord.quality == "min":
        new_quality = "maj"
    else:
        return chord    # nothing meaningful to borrow
    new_intervals = CHORD_QUALITIES[new_quality]
    root_midi = min(chord.voicing)   # keep the same low-note
    new_voicing = tuple(root_midi + i for i in new_intervals)
    return Chord(
        root_pc=chord.root_pc,
        quality=new_quality,
        bar_index=chord.bar_index,
        beats=chord.beats,
        voicing=new_voicing,
        bass_note=chord.bass_note,
        scale_degree=chord.scale_degree,
    )
