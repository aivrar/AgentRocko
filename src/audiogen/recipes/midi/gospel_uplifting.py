"""Gospel uplifting — major-key piano + organ + bass + drums."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


gospel_uplifting = Recipe(
    id="gospel_uplifting",
    name="Gospel uplifting",
    backend="fluidsynth",
    description="Joyful major-key piano + Hammond organ + bass + drums.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "major",
        "progression_pool": [("I-vi-IV-V", 2), ("I-V-vi-IV", 2),
                              ("doo_wop", 1), ("I-IV-V", 1)],
        "chord_quality_bias": {"maj": 2, "maj7": 2, "7": 2, "add9": 1, "6": 1},
    },
    drums_pool=[("swung_eighths", 2), ("four_on_floor", 1)],
    bass_pool=[("root_fifth", 2), ("walking", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_tone_walk", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.58,
    velocity_jitter=8.0,
    timing_jitter_beats=0.010,

    voices={
        "lead": 17,                      # Percussive Organ (Hammond-like)
        "bass": 33,                      # Electric Bass (finger)
    },
    drum_kit_name="standard",

    tempo_range=(80.0, 110.0),
    key_bias=["F", "Bb", "Eb", "C", "G"],
    has_drums=True,
)


RECIPES[gospel_uplifting.id] = gospel_uplifting
USE_NEW_ENGINE.add(gospel_uplifting.id)
