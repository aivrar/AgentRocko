"""Cinematic ambient — slow detuned saw stack with reverb wash + slow LFO.

Heavier on harmonic colour than ``drone`` and slightly faster moving (uses
the standard "ambient_evolve" form so there's a sense of journey across
intro → verse → bridge → outro). Detuned saws + chorus + big reverb.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.modulation import PanLFO
from audiogen.synth.effects.time import Chorus, ReverbFDN
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_PAD = SubtractiveSawVoice()


cinematic_ambient = Recipe(
    id="cinematic_ambient",
    name="Cinematic ambient",
    backend="numpy",
    description="Slow detuned saw stack with chorus, reverb, and pan motion.",

    form_template="ambient_evolve",
    harmony={
        "scale": "major",
        "progression_pool": [("I-V-vi-IV", 1), ("I-vi-IV-V", 1),
                              ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"maj7": 3, "add9": 2, "sus2": 1, "maj": 1},
        "modulation_chance": 0.15,
    },
    melody_pool=[("chord_sustain", 1)],

    swing_ratio=0.5,
    velocity_jitter=2.0,
    timing_jitter_beats=0.0,

    voices={
        "lead": (_PAD, {
            "voices": 5,
            "detune_cents": 18.0,
            "cutoff_hz": 1100.0,
            "attack": 1.2, "decay": 0.6, "sustain": 0.85, "release": 1.5,
        }),
    },
    fx_buses={
        "reverb":  Chain(ReverbFDN(room_size=1.0, damping=0.40, mix=0.55)),
        "chorus":  Chain(Chorus(rate_hz=0.4, depth_ms=6.0, mix=0.45)),
        "panning": Chain(PanLFO(rate_hz=0.06, depth=0.55)),
    },
    fx_sends={
        "lead": {"reverb": 0.75, "chorus": 0.55, "panning": 0.30},
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(55.0, 75.0),
    key_bias=["C", "F", "G", "Bb"],
    has_drums=False,
)


RECIPES[cinematic_ambient.id] = cinematic_ambient
USE_NEW_ENGINE.add(cinematic_ambient.id)
