"""Blues walking — 12-bar blues with walking bass + piano comping + drums."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


blues_walking = Recipe(
    id="blues_walking",
    name="Blues walking",
    backend="fluidsynth",
    description="Classic 12-bar blues with walking bass and piano comping.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "blues",
        "progression_pool": [("12_bar_blues", 4), ("I-IV-V", 1)],
        "chord_quality_bias": {"7": 4, "9": 2, "13": 1, "maj": 1},
    },
    drums_pool=[("swung_eighths", 2), ("jazz_brushes", 1)],
    bass_pool=[("walking", 1)],
    melody_pool=[("chord_tone_walk", 2), ("pentatonic_fragment", 2),
                  ("motif_with_variation", 1)],
    motif_strategy="pentatonic_fragment",

    swing_ratio=0.66,                    # blues shuffle
    velocity_jitter=8.0,
    timing_jitter_beats=0.012,

    voices={
        "lead": 0,                       # Piano
        "bass": 32,                      # Acoustic Bass
    },
    drum_kit_name="brush",

    tempo_range=(75.0, 110.0),
    key_bias=["Bb", "F", "C", "G", "E", "A"],
    has_drums=True,
)


RECIPES[blues_walking.id] = blues_walking
USE_NEW_ENGINE.add(blues_walking.id)
