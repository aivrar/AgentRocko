"""Flamenco — phrygian-mode nylon guitar with andalusian cadence."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


flamenco = Recipe(
    id="flamenco",
    name="Flamenco",
    backend="fluidsynth",
    description="Spanish flamenco — phrygian + nylon guitar + clapping.",

    form_template="aaba",
    harmony={
        "scale": "phrygian",
        "progression_pool": [("andalusian", 4), ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"min": 2, "maj": 2, "dim": 1, "sus4": 1},
    },
    drums_pool=[("bossa_clave", 1)],     # clave-ish hand percussion stand-in
    bass_pool=[("root_fifth", 1)],
    melody_pool=[("arp_up", 2), ("pentatonic_fragment", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="arpeggio_up",

    swing_ratio=0.5,
    velocity_jitter=10.0,                # very expressive guitar
    timing_jitter_beats=0.015,

    voices={
        "lead": 24,                      # Nylon Guitar
        "bass": 24,                      # Same — guitar bass strings
    },
    drum_kit_name="standard",

    tempo_range=(110.0, 140.0),
    key_bias=["Em", "Am", "Dm", "F#m", "Bm"],
    has_drums=True,
)


RECIPES[flamenco.id] = flamenco
USE_NEW_ENGINE.add(flamenco.id)
