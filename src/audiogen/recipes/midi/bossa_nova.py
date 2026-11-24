"""Bossa nova — nylon guitar + soft bass + brushed drums (3-2 clave)."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


bossa_nova = Recipe(
    id="bossa_nova",
    name="Bossa nova",
    backend="fluidsynth",
    description="Nylon guitar + soft bass + brushed drums in 3-2 clave.",

    form_template="aaba",
    harmony={
        "scale": "major",
        "progression_pool": [("I-vi-IV-V", 2), ("son_clave", 1),
                              ("ii-V-I", 2), ("circle_of_fifths_short", 1)],
        "chord_quality_bias": {"maj7": 3, "m7": 3, "7": 2, "9": 1},
    },
    drums_pool=[("bossa_clave", 1)],
    bass_pool=[("root_fifth", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_tone_walk", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.5,                     # straight 8ths (not swung)
    velocity_jitter=5.0,
    timing_jitter_beats=0.006,

    voices={
        "lead": 24,                      # Acoustic Guitar (nylon)
        "bass": 32,                      # Acoustic Bass
    },
    drum_kit_name="brush",

    tempo_range=(120.0, 140.0),
    key_bias=["F", "Bb", "Eb", "C", "G"],
    has_drums=True,
)


RECIPES[bossa_nova.id] = bossa_nova
USE_NEW_ENGINE.add(bossa_nova.id)
