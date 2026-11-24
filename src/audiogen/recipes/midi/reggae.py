"""Reggae — minor-key offbeat skanks + bass on the 1 + drums."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE


reggae = Recipe(
    id="reggae",
    name="Reggae",
    backend="fluidsynth",
    description="Minor-key offbeat skanks + reggae bass + relaxed drums.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("modal_dorian_vamp", 3), ("i-iv-VI-V", 1),
                              ("I-V-vi-IV", 1)],
        "chord_quality_bias": {"min": 2, "m7": 2, "maj": 2, "sus2": 1},
    },
    drums_pool=[("half_time", 2), ("swung_eighths", 1)],
    bass_pool=[("root_only", 2), ("dub_root_hold", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_sustain", 1)],

    swing_ratio=0.5,
    velocity_jitter=6.0,
    timing_jitter_beats=0.008,

    voices={
        "lead": 27,                      # Electric Guitar (clean) — for skanks
        "bass": 33,                      # Electric Bass (finger)
    },
    drum_kit_name="standard",

    tempo_range=(70.0, 95.0),
    key_bias=["Am", "Dm", "Em", "Gm", "Bm"],
    has_drums=True,
)


RECIPES[reggae.id] = reggae
USE_NEW_ENGINE.add(reggae.id)
