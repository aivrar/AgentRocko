"""Impact SFX — sub-bass cinematic punch with pitch envelope."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.sfx import ImpactSfx


impact = Recipe(
    id="impact",
    name="Impact",
    backend="numpy",
    kind="sfx",
    description="Cinematic sub-bass impact for cuts and hits.",

    voices={
        "sfx": (ImpactSfx(), {
            "f_start": 180.0,
            "f_end": 35.0,
            "pitch_decay": 6.0,
            "amp_decay": 3.5,
            "noise_amount": 0.30,
        }),
    },
    voice_fx={
        "sfx": Chain(Saturation(drive_db=6.0, mix=0.6)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.55, mix=0.45)),
    },
    fx_sends={"sfx": {"reverb": 0.55}},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[impact.id] = impact
USE_NEW_ENGINE.add(impact.id)
