"""Lo-fi chillhop — Rhodes electric piano + soft drums + jazz chords."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


lofi_chillhop = Recipe(
    id="lofi_chillhop",
    name="Lo-fi chillhop",
    backend="fluidsynth",
    description="Rhodes electric piano with soft drums and jazz chords.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-iv-VI-V", 2), ("ii_V_i_minor", 2),
                              ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"m7": 4, "m9": 2, "maj7": 2, "min": 1},
    },
    drums_pool=[("half_time", 2), ("four_on_floor", 1), ("swung_eighths", 1)],
    bass_pool=[("root_only", 2), ("walking", 1), ("octave_sync", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_tone_walk", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.55,                    # subtle hand-played feel
    velocity_jitter=6.0,
    timing_jitter_beats=0.010,

    voices={
        "lead": 4,                       # Electric Piano 1 (Rhodes)
        "bass": 32,                      # Acoustic Bass
    },
    drum_kit_name="brush",

    tempo_range=(70.0, 85.0),
    key_bias=["Em", "Am", "Dm", "Cm", "F#m"],
    has_drums=True,
)


RECIPES[lofi_chillhop.id] = lofi_chillhop
USE_NEW_ENGINE.add(lofi_chillhop.id)
