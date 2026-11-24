"""Music-theory primitives: note names, scales, progressions, chord
qualities, key parsing, bar-fitting helpers, ``Chord`` dataclass.

The current catalog contains 12 scales, 14 progressions, the
``CHORD_QUALITIES`` table, and the immutable ``Chord`` records emitted by the
harmony engine.

``PROGRESSIONS_V2`` (``list[(scale_degree, quality)]``) is the progression
schema the composer engine uses; the old semitone-offset ``PROGRESSIONS`` dict
and the ``_legacy.py`` / ``midi/compose.py`` renderers it served have been
removed (audit B91 — dead code with comments pointing at deleted files).
"""
from __future__ import annotations

from dataclasses import dataclass


# ── Pitch class names ───────────────────────────────────────────────
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_TO_PC = {n: i for i, n in enumerate(NOTE_NAMES)}
NOTE_TO_PC["Db"] = 1
NOTE_TO_PC["Eb"] = 3
NOTE_TO_PC["Gb"] = 6
NOTE_TO_PC["Ab"] = 8
NOTE_TO_PC["Bb"] = 10


# ── Scales ──────────────────────────────────────────────────────────
# Each value is a list of semitone offsets from the scale root.
# Diatonic scales have 7 notes; pentatonic 5; blues 6.
SCALES: dict[str, list[int]] = {
    # Foundational diatonic modes
    "major":            [0, 2, 4, 5, 7, 9, 11],
    "minor":            [0, 2, 3, 5, 7, 8, 10],
    "dorian":           [0, 2, 3, 5, 7, 9, 10],
    # Extended modal, minor, pentatonic, and blues modes
    "mixolydian":       [0, 2, 4, 5, 7, 9, 10],
    "lydian":           [0, 2, 4, 6, 7, 9, 11],
    "phrygian":         [0, 1, 3, 5, 7, 8, 10],
    "locrian":          [0, 1, 3, 5, 6, 8, 10],
    "harmonic_minor":   [0, 2, 3, 5, 7, 8, 11],
    "melodic_minor":    [0, 2, 3, 5, 7, 9, 11],
    "pentatonic_major": [0, 2, 4, 7, 9],
    "pentatonic_minor": [0, 3, 5, 7, 10],
    "blues":            [0, 3, 5, 6, 7, 10],
}


# ── Chord qualities ─────────────────────────────────────────────────
# Each value is a tuple of semitone offsets from the chord root.
# Used by ``Chord`` voicings and the composer's chord_quality_bias.
CHORD_QUALITIES: dict[str, tuple[int, ...]] = {
    # Triads
    "maj":    (0, 4, 7),
    "min":    (0, 3, 7),
    "dim":    (0, 3, 6),
    "aug":    (0, 4, 8),
    "sus2":   (0, 2, 7),
    "sus4":   (0, 5, 7),
    # Sevenths
    "7":      (0, 4, 7, 10),       # dominant 7
    "maj7":   (0, 4, 7, 11),
    "m7":     (0, 3, 7, 10),
    "m7b5":   (0, 3, 6, 10),       # half-diminished
    "dim7":   (0, 3, 6, 9),
    # Extensions / colour
    "9":      (0, 4, 7, 10, 14),
    "m9":     (0, 3, 7, 10, 14),
    "11":     (0, 4, 7, 10, 14, 17),
    "13":     (0, 4, 7, 10, 14, 21),
    "add9":   (0, 4, 7, 14),
    "6":      (0, 4, 7, 9),
    "m6":     (0, 3, 7, 9),
}


# ── Progressions — (scale-degree, chord-quality) schema ─────────────
# Each value is a list of (scale_degree, quality_key) tuples. Scale degrees
# are 1-indexed (1 = root, 5 = dominant). Quality keys index CHORD_QUALITIES.
# This is the only progression table the composer uses; the legacy
# semitone-offset PROGRESSIONS dict was removed (audit B91).
PROGRESSIONS_V2: dict[str, list[tuple[int, str]]] = {
    # All 6 originals, rewritten in the new schema
    "I-V-vi-IV":       [(1,"maj"), (5,"maj"), (6,"min"), (4,"maj")],
    "I-vi-IV-V":       [(1,"maj"), (6,"min"), (4,"maj"), (5,"maj")],
    "ii-V-I":          [(2,"min"), (5,"maj"), (1,"maj"), (1,"maj")],
    "i-VI-III-VII":    [(1,"min"), (6,"maj"), (3,"maj"), (7,"maj")],
    "i-iv-VI-V":       [(1,"min"), (4,"min"), (6,"maj"), (5,"maj")],
    "I-IV-V":          [(1,"maj"), (4,"maj"), (5,"maj"), (1,"maj")],
    # 8 new
    "12_bar_blues":    ([(1,"7")] * 4 + [(4,"7")] * 2 + [(1,"7")] * 2 +
                         [(5,"7"), (4,"7"), (1,"7"), (5,"7")]),
    "andalusian":      [(1,"min"), (7,"maj"), (6,"maj"), (5,"maj")],
    "doo_wop":         [(1,"maj"), (6,"min"), (4,"maj"), (5,"maj")],
    "ii_V_i_minor":    [(2,"m7b5"), (5,"7"), (1,"m7"), (1,"m7")],
    "pachelbel":       [(1,"maj"), (5,"maj"), (6,"min"), (3,"min"),
                         (4,"maj"), (1,"maj"), (4,"maj"), (5,"maj")],
    "modal_dorian_vamp": [(1,"min"), (4,"maj")],
    "son_clave":       [(1,"maj"), (4,"maj"), (5,"maj"), (1,"maj")],
    "circle_of_fifths_short": [
        (1,"maj"), (4,"maj"), (7,"dim"), (3,"min"),
        (6,"min"), (2,"min"), (5,"maj"), (1,"maj"),
    ],
}


# ── Chord dataclass ─────────────────────────────────────────────────
@dataclass(frozen=True)
class Chord:
    """One chord at one bar position, after voice-leading.

    Immutable so it's safe to share across tracks. ``voicing`` is the resolved
    list of MIDI pitches the harmony engine chose; ``bass_note`` is a separate
    MIDI note for the bass track (typically root in a low octave).
    """
    root_pc: int                    # 0..11
    quality: str                    # key in CHORD_QUALITIES
    bar_index: int
    beats: float                    # how many beats this chord lasts
    voicing: tuple[int, ...]        # MIDI notes (e.g. (60,64,67,71) for Cmaj7)
    bass_note: int                  # MIDI note for the bass track
    scale_degree: int               # 1..7 (or wrapped) — for melody anchoring

    def chord_tones(self) -> tuple[int, ...]:
        """The MIDI pitches in this chord — alias for ``voicing``."""
        return self.voicing


# ── Helpers ─────────────────────────────────────────────────────────
def parse_key(key: str | None, default: str = "C") -> tuple[int, str]:
    """Parse 'C', 'Am', 'F#m', etc. → (root_pitch_class, mode)."""
    s = (key or default or "C").strip()
    mode = "major"
    if s.endswith("m") and not s.endswith("dim") and len(s) > 1:
        mode = "minor"
        s = s[:-1]
    pc = NOTE_TO_PC.get(s, 0)
    return pc, mode


def fit_bars(target_seconds: float, bpm: float, beats_per_bar: int = 4
             ) -> tuple[int, float]:
    """Snap to a clean bar count, return (bars, adjusted_bpm) so bars round
    out to exactly target_seconds.  Used to make generated music end on a
    musical boundary instead of mid-phrase."""
    target = max(0.5, float(target_seconds))
    bpm = max(20.0, float(bpm))
    raw_bars = target * bpm / (60.0 * beats_per_bar)
    bars = max(1, int(round(raw_bars)))
    if bars < 1:
        bars = 1
    adjusted_bpm = bars * beats_per_bar * 60.0 / target
    return bars, adjusted_bpm


def scale_degree_to_semitone(degree: int, scale: list[int]) -> int:
    """Map a 1-indexed scale degree to semitones above the key root.

    Wraps with octaves when ``degree`` overruns the scale length, so degree=8
    on a 7-note scale returns the root one octave up (= scale[0] + 12).
    Degrees ≤ 0 wrap downward.
    """
    if not scale:
        return 0
    n = len(scale)
    # Normalize 1-indexed → 0-indexed, allowing negative wraps
    idx0 = (degree - 1) % n
    octaves = (degree - 1) // n
    return scale[idx0] + 12 * octaves


# Which 1-indexed walk degrees are chord tones, and which CHORD_QUALITIES
# offset they map to (root, third, fifth, seventh).
_CHORD_TONE_SLOT = {1: 0, 3: 1, 5: 2, 7: 3}
_FALLBACK_MAJOR = [0, 2, 4, 5, 7, 9, 11]


def chord_relative_semitone(base_degree: int, chord_root_pc: int, quality: str,
                            key_pc: int, scale: list[int]) -> int:
    """Semitone offset *above the chord root* for the ``base_degree``-th step
    of a chord-scale walk (1-indexed, one octave; callers add octave shifts).

    The melody/bass patterns express phrases as scale-degree integers where the
    odd degrees (1,3,5,7) are meant to be *chord tones* and the in-between
    degrees (2,4,6) are passing tones. The fix this implements:

      • chord-tone degrees come from ``CHORD_QUALITIES[quality]`` so they match
        the *actual* chord under the bar (so a major V in a minor key plays its
        real major third / leading tone, etc.);
      • passing degrees come from the *key* scale, positioned diatonically above
        the chord root, so they stay in key.

    The previous code added a key-scale interval directly onto the chord root,
    which only produced in-key/correct notes on the tonic chord and went out of
    key (and mismatched the chord quality) on every other chord.
    """
    quality_offsets = CHORD_QUALITIES.get(quality, CHORD_QUALITIES["maj"])
    slot = _CHORD_TONE_SLOT.get(base_degree)
    if slot is not None and slot < len(quality_offsets):
        return quality_offsets[slot]
    # Passing / colour tone: the diatonic note of the KEY sitting base_degree-1
    # scale steps above the chord root.
    n = len(scale)
    if n:
        i0 = next((i for i, s in enumerate(scale)
                   if (key_pc + s) % 12 == chord_root_pc % 12), None)
        if i0 is not None:
            target = i0 + (base_degree - 1)
            return (scale[target % n] + 12 * (target // n)) - scale[i0]
    # Chromatic chord root (not in key scale) or no scale: fall back to plain
    # major-scale steps measured from the chord root.
    idx = (base_degree - 1) % 7
    return _FALLBACK_MAJOR[idx] + 12 * ((base_degree - 1) // 7)
