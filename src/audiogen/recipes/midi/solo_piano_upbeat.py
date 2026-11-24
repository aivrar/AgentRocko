"""Solo piano — upbeat. Bright major-key piano with chord-stab + melody."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


solo_piano_upbeat = Recipe(
    id="solo_piano_upbeat",
    name="Solo piano — upbeat",
    backend="fluidsynth",
    description="Bright piano chord progression with melody.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "major",
        "progression_pool": [("I-V-vi-IV", 2), ("I-vi-IV-V", 2),
                              ("doo_wop", 1), ("pachelbel", 1)],
        "chord_quality_bias": {"maj": 2, "maj7": 2, "add9": 2, "6": 1},
    },
    melody_pool=[("chord_pulse", 2), ("arp_up", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.5,
    velocity_jitter=6.0,
    timing_jitter_beats=0.008,

    voices={
        "lead": 0,                       # Acoustic Grand Piano
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(95.0, 115.0),
    key_bias=["C", "G", "F", "D", "A", "Bb"],
    has_drums=False,
)


RECIPES[solo_piano_upbeat.id] = solo_piano_upbeat
USE_NEW_ENGINE.add(solo_piano_upbeat.id)
