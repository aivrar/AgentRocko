"""AbstractEvent — the engine-agnostic intermediate representation.

The composer layer (form / harmony / patterns / motif / humanize) produces a
list of these. The two engines (NumPy synthesis, MIDI/FluidSynth) translate
them into their respective primitives:

  - NumPy engine: dispatches by ``role`` to a Voice + Bus position; ``velocity``
    becomes amplitude, ``pan`` becomes stereo position, ``start_beat`` becomes
    a sample offset (start_beat * sec_per_beat * SAMPLE_RATE).
  - MIDI engine: each event becomes a note_on / note_off pair on a track
    selected by ``role``; ``velocity`` is MIDI velocity 1..127; ``pan``
    becomes a CC10 message; ``bend`` becomes a pitch bend; ``expression``
    becomes a CC11 ramp.

Patterns and the motif generator emit ``AbstractEvent``s exclusively — they
never touch raw mido or numpy. This is the load-bearing decision that lets a
new genre be a small recipe instead of two parallel hand-coded renderers.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AbstractEvent:
    """One playable event, engine-agnostic.

    role
        Logical voice the event plays through. Examples:
        ``'drums.kick'`` / ``'drums.snare'`` / ``'drums.hat'`` / ``'drums.tom'``
        / ``'drums.ride'`` / ``'bass'`` / ``'lead'`` / ``'pad'`` / ``'keys'``
        / ``'horns'`` / ``'strings'`` / ``'guitar'``. Recipes map roles to
        Voice instances (NumPy) or GM programs (MIDI).
    pitch
        MIDI pitch (0-127). ``None`` for drum-role events (the ``drum_kind``
        field carries the kit slot instead).
    drum_kind
        For drum-role events: ``'kick'`` / ``'snare'`` / ``'hat'`` / ``'tom'``
        / ``'ride'`` / ``'crash'`` / ``'shaker'`` / ``'clap'``. ``None`` for
        tonal events. The MIDI engine maps these to GM drum-kit MIDI notes.
    start_beat
        Absolute beat position from the start of the track. Floats so
        sub-beat timing (16ths, triplets, swing offsets) work without
        introducing a separate ticks notion at this layer.
    duration_beats
        How long the event sustains. Engine handles note-off (MIDI) or
        envelope tail (NumPy).
    velocity
        1..127 (mapped to amplitude on the NumPy side via velocity / 127).
    pan
        -1.0 = hard left, 0.0 = center, +1.0 = hard right.
    bend
        Pitch bend in semitones (typically 0). MIDI engine emits a pitch
        bend event; NumPy engine adjusts the oscillator frequency.
    expression
        0.0..1.0 multiplier on per-event volume. Used for swells / fades
        within a single sustained note (MIDI: CC11 ramp; NumPy: amp envelope).
    """
    role: str
    start_beat: float
    duration_beats: float
    velocity: int = 80
    pan: float = 0.0
    pitch: int | None = None
    drum_kind: str | None = None
    bend: float = 0.0
    expression: float = 1.0
    glide_to_next: bool = False
    """If True, the synth engine applies a short pitch-bend ramp at the
    end of this note, sliding toward the next event-on-this-role's pitch.
    Used by trap 808 bass for the characteristic sub-slide. The MIDI
    engine emits a pitch-bend message; the NumPy engine modulates the
    oscillator frequency over the last ~50 ms of the note."""

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration_beats

    @property
    def is_drum(self) -> bool:
        return self.role.startswith("drums.") or self.drum_kind is not None
