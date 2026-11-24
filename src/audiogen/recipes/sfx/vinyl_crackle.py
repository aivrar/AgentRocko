"""Vinyl crackle — lo-fi atmosphere for nostalgic / vintage scenes."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.voices.sfx import VinylCrackleSfx


vinyl_crackle = Recipe(
    id="vinyl_crackle",
    name="Vinyl crackle",
    backend="numpy",
    kind="sfx",
    description="Vinyl-record surface noise — sparse clicks + low-level hiss.",

    voices={
        "sfx": (VinylCrackleSfx(), {
            "click_rate": 25.0,
            "noise_level": 0.18,
            "hp_cutoff": 280.0,
        }),
    },
    voice_fx={
        # add some low warmth + roll off harsh upper highs
        "sfx": Chain(EQ3Band(low_gain_db=1.0, mid_gain_db=0.0,
                              high_gain_db=-2.0, high_freq=6000.0)),
    },
    fx_buses={},
    fx_sends={},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[vinyl_crackle.id] = vinyl_crackle
USE_NEW_ENGINE.add(vinyl_crackle.id)
