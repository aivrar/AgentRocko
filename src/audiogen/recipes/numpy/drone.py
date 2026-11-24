"""Drone — pure tonal pad, no rhythm. The "always-on" pattern.

Uses ``always_active_roles={'lead'}`` so the chord_sustain pattern fires
in EVERY section regardless of section kind. The chord wanders slowly
through the progression pool — different seeds traverse different paths.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.modulation import Tremolo
from audiogen.synth.effects.time import Chorus, ReverbFDN
from audiogen.synth.voices.pad import SineStackVoice


_PAD = SineStackVoice()


drone = Recipe(
    id="drone",
    name="Drone",
    backend="numpy",
    description="Pure tonal drone with slow harmonic shifts.",

    form_template="ambient_evolve",
    harmony={
        "scale": "major",
        # A single static "progression" — same tonality for the whole track.
        # The pool has variants so different seeds open in different keys
        # (effectively).
        "progression_pool": [("I-IV-V", 2), ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"maj": 2, "sus2": 2, "add9": 1, "maj7": 1},
    },
    melody_pool=[("chord_sustain", 1)],
    motif_strategy=None,

    swing_ratio=0.5,
    velocity_jitter=0.0,
    timing_jitter_beats=0.0,

    voices={
        "lead": (_PAD, {
            "partials": (
                (1.0,  1.0,  0.0),
                (1.5,  0.55, 0.0),
                (2.0,  0.5,  0.0),
                (3.0,  0.30, 0.0),
                (4.0,  0.20, 0.0),
                (5.0,  0.10, 0.0),
            ),
            "attack": 1.5, "decay": 0.5, "sustain": 0.95, "release": 2.0,
        }),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.45, mix=0.55)),
        "wash":   Chain(Chorus(rate_hz=0.15, depth_ms=8.0, mix=0.5),
                         Tremolo(rate_hz=0.25, depth=0.25)),
    },
    fx_sends={
        "lead": {"reverb": 0.85, "wash": 0.65},
    },

    always_active_roles=frozenset({"lead"}),

    tempo_range=(60.0, 80.0),
    key_bias=["D", "G", "C", "A", "E"],
    has_drums=False,
)


RECIPES[drone.id] = drone
USE_NEW_ENGINE.add(drone.id)
