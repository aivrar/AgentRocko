"""Ambient rain — looping background texture for outdoor / contemplative scenes."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.sfx import RainSfx


ambient_rain = Recipe(
    id="ambient_rain",
    name="Ambient rain",
    backend="numpy",
    kind="sfx",
    description="Steady rain texture — loopable. Adjust intensity for drizzle vs downpour.",

    voices={
        "sfx": (RainSfx(), {
            "intensity": 0.55,
            "f_low": 1500.0,
            "f_high": 7000.0,
        }),
    },
    voice_fx={
        # gentle EQ tilt — rolls off harshness, adds body
        "sfx": Chain(EQ3Band(low_gain_db=2.0, mid_gain_db=0.0,
                              high_gain_db=-2.0, high_freq=8000.0)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.95, damping=0.60, mix=0.35)),
    },
    fx_sends={"sfx": {"reverb": 0.40}},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[ambient_rain.id] = ambient_rain
USE_NEW_ENGINE.add(ambient_rain.id)
