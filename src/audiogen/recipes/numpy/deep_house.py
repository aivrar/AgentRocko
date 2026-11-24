"""Deep house — chill 4-on-floor with jazzy m7/m9 chords + warm pads.

Slower than techno (118-124 BPM), brighter melodically, lots of 7th/9th
chord colour. The "sundown / cocktail-bar" subgenre.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.effects.time import Chorus, Delay, ReverbFDN
from audiogen.synth.voices.fm import FmTwoOpVoice
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_KEYS  = FmTwoOpVoice()
_BASS  = SubtractiveSawVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


deep_house = Recipe(
    id="deep_house",
    name="Deep house",
    backend="numpy",
    description="Smooth 4-on-floor with jazzy m7/m9 chords and warm Rhodes.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("ii_V_i_minor", 2), ("i-iv-VI-V", 1),
                              ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"m7": 4, "m9": 2, "maj7": 1, "min": 1},
    },
    drums_pool=[("four_on_floor", 3), ("swung_eighths", 1)],
    bass_pool=[("octave_sync", 2), ("root_only", 1), ("walking", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_sustain", 1),
                  ("chord_tone_walk", 1)],

    swing_ratio=0.52,                # very subtle swing
    velocity_jitter=4.0,
    timing_jitter_beats=0.005,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 480.0,
            "attack": 0.005, "decay": 0.08, "sustain": 0.7, "release": 0.1,
        }),
        "lead": (_KEYS, {
            "ratio": 1.0, "index": 1.5,
            "attack": 0.005, "decay": 0.4, "sustain": 0.45, "release": 0.6,
            "mod_attack": 0.001, "mod_decay": 0.3,
            "mod_sustain": 0.15, "mod_release": 0.4,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    fx_buses={
        "warmth": Chain(EQ3Band(low_gain_db=1.5, mid_gain_db=0.0,
                                  high_gain_db=-1.5, high_freq=6000.0),
                         Chorus(rate_hz=0.5, depth_ms=4.0, mix=0.35)),
        "reverb": Chain(ReverbFDN(room_size=0.85, damping=0.45, mix=0.45)),
        "delay":  Chain(Delay(time_ms=400, feedback=0.30, mix=0.22)),
    },
    fx_sends={
        "lead":  {"warmth": 0.85, "reverb": 0.55, "delay": 0.30},
        "bass":  {"warmth": 0.40},
        "drums": {"warmth": 0.50, "reverb": 0.18},
    },

    tempo_range=(118.0, 125.0),
    key_bias=["Am", "Dm", "Cm", "Em", "Fm"],
    has_drums=True,
)


RECIPES[deep_house.id] = deep_house
USE_NEW_ENGINE.add(deep_house.id)
