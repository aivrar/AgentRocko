"""Dreamy pad — melodic, hopeful, "movie-trailer flashback" feel.

Major 7 / add9 chord colours, vocal-Ah wavetable for the "choir wash",
slow attack lead with heavy chorus + delay. Designed for video-maker
montages where you want emotional lift without rhythmic commitment.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.modulation import StereoWidener
from audiogen.synth.effects.time import Chorus, Delay, ReverbFDN
from audiogen.synth.voices.pad import SineStackVoice, WavetableVoice


_CHOIR = WavetableVoice()
_PAD   = SineStackVoice()


dreamy_pad = Recipe(
    id="dreamy_pad",
    name="Dreamy pad",
    backend="numpy",
    description="Hopeful, swelling pad with choir-ish wash and long delay.",

    form_template="ambient_evolve",
    harmony={
        "scale": "major",
        "progression_pool": [("I-V-vi-IV", 2), ("doo_wop", 1),
                              ("pachelbel", 1)],
        "chord_quality_bias": {"maj7": 3, "add9": 2, "maj": 1, "6": 1},
    },
    melody_pool=[("chord_sustain", 2), ("arp_up", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.005,

    voices={
        "lead": (_CHOIR, {
            "table": "vocal_ah",     # bright "Ah" formant
            "attack": 0.8, "decay": 0.6, "sustain": 0.9, "release": 1.5,
        }),
        # No 'pad' role yet — could add as a fallback voice for any role
    },
    fx_buses={
        "reverb":   Chain(ReverbFDN(room_size=0.9, damping=0.30, mix=0.55)),
        "chorus":   Chain(Chorus(rate_hz=0.6, depth_ms=5.0, mix=0.45)),
        "delay":    Chain(Delay(time_ms=500, feedback=0.45, mix=0.30)),
        "widener":  Chain(StereoWidener(width=1.6)),
    },
    fx_sends={
        "lead": {"reverb": 0.75, "chorus": 0.65, "delay": 0.50, "widener": 0.40},
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(70.0, 90.0),
    key_bias=["F", "C", "G", "D", "A"],
    has_drums=False,
)


RECIPES[dreamy_pad.id] = dreamy_pad
USE_NEW_ENGINE.add(dreamy_pad.id)
