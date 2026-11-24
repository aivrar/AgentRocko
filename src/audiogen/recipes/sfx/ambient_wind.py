"""Ambient wind — looping atmospheric texture for outdoor / desolate scenes."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.sfx import WindSfx


ambient_wind = Recipe(
    id="ambient_wind",
    name="Ambient wind",
    backend="numpy",
    kind="sfx",
    description="Wind texture — bandpass-filtered brown noise with slow gusting.",

    voices={
        "sfx": (WindSfx(), {
            "intensity": 0.55,
            "wobble_rate": 0.22,
            "wobble_depth": 0.65,
            "base_cutoff": 700.0,
        }),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.65, mix=0.40)),
    },
    fx_sends={"sfx": {"reverb": 0.50}},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[ambient_wind.id] = ambient_wind
USE_NEW_ENGINE.add(ambient_wind.id)
