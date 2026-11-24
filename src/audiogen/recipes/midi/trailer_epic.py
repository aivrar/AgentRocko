"""Trailer epic — full-orchestra brass + strings + timpani for trailers."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


trailer_epic = Recipe(
    id="trailer_epic",
    name="Trailer epic",
    backend="fluidsynth",
    description="Full-orchestra cinematic — strings + brass + timpani impacts.",

    form_template="build_release",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-VI-III-VII", 3), ("andalusian", 2),
                              ("i-iv-VI-V", 1)],
        "chord_quality_bias": {"min": 2, "maj": 2, "sus4": 2, "m7": 1},
        "modulation_chance": 0.20,
    },
    drums_pool=[("half_time", 3), ("four_on_floor", 1)],
    bass_pool=[("octave_sync", 2), ("root_only", 1)],
    melody_pool=[("chord_sustain", 3), ("motif_with_variation", 1),
                  ("chord_pulse", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=12.0,
    timing_jitter_beats=0.018,

    voices={
        "lead": 61,                      # Brass Section
        "bass": 43,                      # Contrabass
    },
    drum_kit_name="orchestra",

    always_active_roles=frozenset({"lead"}),

    tempo_range=(80.0, 110.0),
    key_bias=["Em", "Am", "Dm", "F#m", "Cm", "Bm"],
    has_drums=True,
)


RECIPES[trailer_epic.id] = trailer_epic
USE_NEW_ENGINE.add(trailer_epic.id)
