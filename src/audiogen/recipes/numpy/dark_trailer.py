"""Dark trailer — sub drone + impact hits at intervals + filter-sweep riser.

Bridges the music engine and SFX flavor: uses the music engine's composer
to schedule impacts on the kick role, with a long sustained sub bass that
plays the chord root through every section. The form is build_release so
impacts intensify in the chorus / drop section.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.time import ReverbFDN
from audiogen.synth.voices.pad import SineStackVoice
from audiogen.synth.voices.perc import KickVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_SUB_DRONE = SineStackVoice()
_IMPACT    = KickVoice()
_RISER     = SubtractiveSawVoice()


dark_trailer = Recipe(
    id="dark_trailer",
    name="Dark trailer",
    backend="numpy",
    description="Sub drone + impact hits + riser noise — cinematic trailer setup.",

    form_template="build_release",
    harmony={
        "scale": "minor",
        "progression_pool": [("modal_dorian_vamp", 3), ("andalusian", 1)],
        "chord_quality_bias": {"min": 3, "sus2": 1},
    },
    drums_pool=[("half_time", 2), ("four_on_floor", 1)],
    bass_pool=[("dub_root_hold", 1)],
    melody_pool=[("chord_sustain", 1)],

    swing_ratio=0.5,
    velocity_jitter=4.0,
    timing_jitter_beats=0.005,

    voices={
        # Long sustained low chord stack — the drone foundation
        "lead": (_SUB_DRONE, {
            "partials": (
                (1.0, 1.0, 0.0),
                (1.5, 0.4, 0.0),
                (2.0, 0.5, 0.0),
                (3.0, 0.25, 0.0),
            ),
            "attack": 1.5, "decay": 1.0, "sustain": 0.95, "release": 1.5,
        }),
        # Sub bass — same long sustain, low octave
        "bass": (_SUB_DRONE, {
            "partials": ((1.0, 1.0, 0.0), (2.0, 0.4, 0.0)),
            "attack": 0.8, "decay": 0.8, "sustain": 0.9, "release": 1.2,
        }),
        # Impact hits via the kick voice — already exponential-pitch + decay
        "drums.kick": (_IMPACT, {"length_seconds": 0.7}),
    },
    voice_fx={
        # Add weight to the sub
        "bass": Chain(Saturation(drive_db=6.0, mix=0.5)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.55, mix=0.50)),
    },
    fx_sends={
        "lead":  {"reverb": 0.65},
        "bass":  {"reverb": 0.30},
        "drums": {"reverb": 0.45},
    },

    always_active_roles=frozenset({"lead", "bass"}),

    tempo_range=(75.0, 95.0),
    key_bias=["Cm", "Dm", "Em", "F#m", "Gm"],
    has_drums=True,
)


RECIPES[dark_trailer.id] = dark_trailer
USE_NEW_ENGINE.add(dark_trailer.id)
