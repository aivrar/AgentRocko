"""Acoustic folk — fingerpicked steel-string guitar."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


acoustic_folk = Recipe(
    id="acoustic_folk",
    name="Acoustic folk",
    backend="fluidsynth",
    description="Fingerpicked steel-string guitar.",

    form_template="aaba",
    harmony={
        "scale": "major",
        "progression_pool": [("I-V-vi-IV", 2), ("I-IV-V", 2),
                              ("I-vi-IV-V", 1), ("doo_wop", 1)],
        "chord_quality_bias": {"maj": 3, "sus2": 2, "add9": 1, "6": 1},
    },
    melody_pool=[("arp_up", 2), ("chord_pulse", 1), ("chord_tone_walk", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.5,
    velocity_jitter=7.0,
    timing_jitter_beats=0.010,

    voices={
        "lead": 25,                      # Acoustic Guitar (steel)
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(80.0, 100.0),
    key_bias=["G", "C", "D", "A", "E"],
    has_drums=False,
)


RECIPES[acoustic_folk.id] = acoustic_folk
USE_NEW_ENGINE.add(acoustic_folk.id)
