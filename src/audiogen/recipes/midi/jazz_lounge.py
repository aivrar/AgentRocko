"""Jazz lounge — walking acoustic bass + brushed drums + jazz piano."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


jazz_lounge = Recipe(
    id="jazz_lounge",
    name="Jazz lounge",
    backend="fluidsynth",
    description="Walking acoustic bass + brushed drums + jazz piano.",

    form_template="aaba",                # the standard jazz form
    harmony={
        "scale": "major",
        "progression_pool": [("ii-V-I", 3), ("ii_V_i_minor", 1),
                              ("pachelbel", 1), ("circle_of_fifths_short", 1)],
        "chord_quality_bias": {"maj7": 3, "m7": 3, "7": 2, "13": 1, "m7b5": 1},
        "modulation_chance": 0.20,
    },
    drums_pool=[("jazz_brushes", 1)],
    bass_pool=[("walking", 1)],
    melody_pool=[("chord_tone_walk", 2), ("chord_pulse", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.66,                    # classic jazz triplet feel
    velocity_jitter=8.0,
    timing_jitter_beats=0.012,

    voices={
        "lead": 0,                       # Piano
        "bass": 32,                      # Acoustic Bass
    },
    drum_kit_name="brush",

    tempo_range=(110.0, 140.0),
    key_bias=["F", "Bb", "Eb", "C", "G", "D"],
    has_drums=True,
)


RECIPES[jazz_lounge.id] = jazz_lounge
USE_NEW_ENGINE.add(jazz_lounge.id)
