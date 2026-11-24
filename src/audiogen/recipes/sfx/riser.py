"""Riser SFX — bandpass noise sweep with rising amp envelope."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.sfx import RiserSfx


riser = Recipe(
    id="riser",
    name="Riser",
    backend="numpy",
    kind="sfx",
    description="Build-up tension sweep — bandpass noise rising from 200 Hz to 7 kHz.",

    voices={
        "sfx": (RiserSfx(), {
            "f_start": 200.0,
            "f_end": 7000.0,
            "filter_q": 4.5,
            "amp_curve": 2.0,
        }),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.85, damping=0.50, mix=0.30)),
    },
    fx_sends={"sfx": {"reverb": 0.40}},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[riser.id] = riser
USE_NEW_ENGINE.add(riser.id)
