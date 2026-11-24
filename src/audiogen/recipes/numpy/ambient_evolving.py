"""Ambient evolving — slow-moving pads with occasional motif emergence.

Sits between ``drone`` (pure pad) and ``cinematic_ambient`` (single saw
stack). Has a wavetable pad for harmonic interest plus an occasional
melody motif that develops across the form's sections.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.modulation import PanLFO, Tremolo
from audiogen.synth.effects.time import Chorus, Delay, ReverbFDN
from audiogen.synth.voices.pad import WavetableVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_PAD  = WavetableVoice()
_LEAD = SubtractiveSawVoice()


ambient_evolving = Recipe(
    id="ambient_evolving",
    name="Ambient evolving",
    backend="numpy",
    description="Wavetable pad with reverb wash and emergent melody motif.",

    form_template="ambient_evolve",
    harmony={
        "scale": "lydian",          # bright, floating quality
        "progression_pool": [("I-IV-V", 1), ("modal_dorian_vamp", 1),
                              ("pachelbel", 1)],
        "chord_quality_bias": {"maj7": 3, "add9": 2, "sus2": 2, "maj": 1},
    },
    melody_pool=[("chord_sustain", 3), ("motif_with_variation", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.005,

    voices={
        "lead": (_PAD, {
            "table": "vocal_oo",     # warm "Oo" formant — choir-ish
            "attack": 1.0, "decay": 0.8, "sustain": 0.85, "release": 2.0,
        }),
    },
    fx_buses={
        "reverb":  Chain(ReverbFDN(room_size=1.0, damping=0.40, mix=0.6)),
        "chorus":  Chain(Chorus(rate_hz=0.25, depth_ms=8.0, mix=0.50)),
        "delay":   Chain(Delay(time_ms=750, feedback=0.45, mix=0.25)),
        "panning": Chain(PanLFO(rate_hz=0.05, depth=0.45),
                          Tremolo(rate_hz=0.18, depth=0.20)),
    },
    fx_sends={
        "lead": {"reverb": 0.85, "chorus": 0.55, "delay": 0.45, "panning": 0.30},
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(55.0, 75.0),
    key_bias=["F", "C", "G", "D"],
    has_drums=False,
)


RECIPES[ambient_evolving.id] = ambient_evolving
USE_NEW_ENGINE.add(ambient_evolving.id)
