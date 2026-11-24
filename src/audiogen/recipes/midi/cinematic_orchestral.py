"""Cinematic orchestral — string ensemble + occasional horn lift + timpani."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


cinematic_orchestral = Recipe(
    id="cinematic_orchestral",
    name="Cinematic orchestral",
    backend="fluidsynth",
    description="String ensemble with horns and timpani impacts.",

    form_template="build_release",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-VI-III-VII", 3), ("andalusian", 1),
                              ("i-iv-VI-V", 1)],
        "chord_quality_bias": {"min": 3, "maj": 2, "sus4": 1, "m7": 1},
        "modulation_chance": 0.10,
    },
    drums_pool=[("half_time", 2), ("four_on_floor", 1)],
    bass_pool=[("root_only", 2), ("octave_sync", 1)],
    melody_pool=[("chord_sustain", 3), ("motif_with_variation", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=10.0,                # orchestral dynamics
    timing_jitter_beats=0.015,

    voices={
        "lead": 48,                      # String Ensemble 1
        "bass": 43,                      # Contrabass
    },
    drum_kit_name="orchestra",

    always_active_roles=frozenset({"lead"}),

    tempo_range=(70.0, 95.0),
    key_bias=["Dm", "Em", "Am", "Bm", "Gm", "F#m"],
    has_drums=True,
)


RECIPES[cinematic_orchestral.id] = cinematic_orchestral
USE_NEW_ENGINE.add(cinematic_orchestral.id)
