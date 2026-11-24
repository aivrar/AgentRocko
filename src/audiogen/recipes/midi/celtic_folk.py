"""Celtic folk — mixolydian/major + flute/whistle + acoustic guitar."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


celtic_folk = Recipe(
    id="celtic_folk",
    name="Celtic folk",
    backend="fluidsynth",
    description="Tin-whistle melody over mixolydian guitar — Celtic / Irish jig.",

    form_template="aaba",
    harmony={
        "scale": "mixolydian",
        "progression_pool": [("I-IV-V", 2), ("modal_dorian_vamp", 1),
                              ("I-V-vi-IV", 1)],
        "chord_quality_bias": {"maj": 3, "sus2": 1, "7": 1},
    },
    melody_pool=[("arp_up", 2), ("pentatonic_fragment", 2),
                  ("motif_with_variation", 1)],
    motif_strategy="pentatonic_fragment",

    swing_ratio=0.66,                    # jig swing feel
    velocity_jitter=9.0,
    timing_jitter_beats=0.012,

    voices={
        "lead": 78,                      # Whistle (Tin Whistle)
        "bass": 25,                      # Steel guitar — chord rhythm bass
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(105.0, 135.0),
    key_bias=["D", "G", "A", "E", "C"],
    has_drums=False,
)


RECIPES[celtic_folk.id] = celtic_folk
USE_NEW_ENGINE.add(celtic_folk.id)
