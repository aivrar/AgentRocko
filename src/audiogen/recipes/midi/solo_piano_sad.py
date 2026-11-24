"""Solo piano — sad. Slow, contemplative minor-key piano arpeggios."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


solo_piano_sad = Recipe(
    id="solo_piano_sad",
    name="Solo piano — sad",
    backend="fluidsynth",
    description="Slow piano arpeggios in a minor key.",

    form_template="ambient_evolve",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-VI-III-VII", 2), ("i-iv-VI-V", 1),
                              ("ii_V_i_minor", 1)],
        "chord_quality_bias": {"min": 3, "m7": 2, "sus2": 1, "m9": 1},
    },
    melody_pool=[("arp_up", 2), ("chord_sustain", 2),
                  ("motif_with_variation", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=8.0,                # human pianist feel
    timing_jitter_beats=0.012,

    voices={
        "lead": 0,                       # Acoustic Grand Piano
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(55.0, 70.0),
    key_bias=["Am", "Dm", "Em", "Cm", "F#m"],
    has_drums=False,
)


RECIPES[solo_piano_sad.id] = solo_piano_sad
USE_NEW_ENGINE.add(solo_piano_sad.id)
