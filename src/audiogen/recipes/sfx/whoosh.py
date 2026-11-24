"""Whoosh SFX — bandpass noise with cutoff sweep + LR pan motion."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.sfx import WhooshSfx


whoosh = Recipe(
    id="whoosh",
    name="Whoosh",
    backend="numpy",
    kind="sfx",
    description="Camera-move whoosh — bandpass sweep with stereo pan motion.",

    voices={
        "sfx": (WhooshSfx(), {
            "f_start": 600.0,
            "f_peak": 4500.0,
            "f_end": 1200.0,
            "filter_q": 3.5,
            "pan_start": -1.0,
            "pan_end": 1.0,
        }),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.7, damping=0.45, mix=0.30)),
    },
    fx_sends={"sfx": {"reverb": 0.30}},

    tempo_range=(60.0, 60.0),
    key_bias=["C"],
    has_drums=False,
)


RECIPES[whoosh.id] = whoosh
USE_NEW_ENGINE.add(whoosh.id)
