"""Samba — Brazilian carnival rhythm + nylon guitar + bass."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


samba = Recipe(
    id="samba",
    name="Samba",
    backend="fluidsynth",
    description="Brazilian samba — nylon guitar + agogo + walking bass.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "major",
        "progression_pool": [("son_clave", 2), ("I-vi-IV-V", 1),
                              ("ii-V-I", 1), ("circle_of_fifths_short", 1)],
        "chord_quality_bias": {"maj7": 3, "m7": 2, "7": 2, "9": 1},
    },
    # Reuse bossa_clave drum pattern — closely related rhythm
    drums_pool=[("bossa_clave", 1)],
    bass_pool=[("root_fifth", 2), ("walking", 1)],
    melody_pool=[("chord_pulse", 2), ("motif_with_variation", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.5,
    velocity_jitter=7.0,
    timing_jitter_beats=0.010,

    voices={
        "lead": 24,                      # Nylon Guitar
        "bass": 32,                      # Acoustic Bass
    },
    drum_kit_name="standard",

    tempo_range=(95.0, 115.0),
    key_bias=["F", "Bb", "Eb", "Ab", "C"],
    has_drums=True,
)


RECIPES[samba.id] = samba
USE_NEW_ENGINE.add(samba.id)
