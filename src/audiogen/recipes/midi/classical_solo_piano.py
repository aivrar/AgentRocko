"""Classical solo piano — Pachelbel-/Bach-style arpeggios + voice leading."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


classical_solo_piano = Recipe(
    id="classical_solo_piano",
    name="Classical solo piano",
    backend="fluidsynth",
    description="Bach/Pachelbel-style arpeggios with classical voice-leading.",

    form_template="aaba",
    harmony={
        "scale": "major",
        "progression_pool": [("pachelbel", 3), ("circle_of_fifths_short", 2),
                              ("I-V-vi-IV", 1), ("I-IV-V", 1)],
        "chord_quality_bias": {"maj": 3, "min": 2, "maj7": 1, "dim": 1},
        "modulation_chance": 0.25,
    },
    melody_pool=[("arp_up", 3), ("chord_tone_walk", 2),
                  ("motif_with_variation", 1)],
    motif_strategy="arpeggio_up",

    swing_ratio=0.5,
    velocity_jitter=12.0,                # very expressive
    timing_jitter_beats=0.018,           # rubato feel

    voices={
        "lead": 0,                       # Acoustic Grand Piano
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(75.0, 105.0),
    key_bias=["C", "G", "D", "F", "Bb", "A"],
    has_drums=False,
)


RECIPES[classical_solo_piano.id] = classical_solo_piano
USE_NEW_ENGINE.add(classical_solo_piano.id)
