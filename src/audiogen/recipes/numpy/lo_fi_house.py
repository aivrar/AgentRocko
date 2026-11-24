"""Lo-fi house — relaxed four-on-floor, jazzy chords, FM Rhodes-like keys.

Slower than club house (~100-115 BPM), soft hats, m7/maj7 colour, light
swing for that hand-played feel. The lead uses the FM 2-op voice which
gives a warmer EP/Rhodes character than the bright subtractive saw.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.effects.time import Chorus, Delay, ReverbFDN
from audiogen.synth.voices.fm import FmTwoOpVoice
from audiogen.synth.voices.pad import WavetableVoice
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_KEYS  = FmTwoOpVoice()
_BASS  = SubtractiveSawVoice()
_PAD   = WavetableVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


lo_fi_house = Recipe(
    id="lo_fi_house",
    name="Lo-fi house",
    backend="numpy",
    description="Soft 4-on-floor with jazzy m7 chords and FM-Rhodes lead.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-iv-VI-V", 2), ("ii_V_i_minor", 1),
                              ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"m7": 3, "m9": 2, "min": 1, "maj7": 1},
    },
    drums_pool=[("four_on_floor", 2), ("swung_eighths", 1)],
    bass_pool=[("octave_sync", 2), ("root_only", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_tone_walk", 1),
                  ("motif_with_variation", 1)],
    pad_pool=[("chord_sustain", 1)],
    motif_strategy="chord_tone_walk",

    swing_ratio=0.55,                # slight swing
    velocity_jitter=5.0,
    timing_jitter_beats=0.008,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 450.0,
            "attack": 0.01, "decay": 0.08, "sustain": 0.65, "release": 0.1,
        }),
        "lead": (_KEYS, {
            "ratio": 1.0, "index": 1.8,
            "attack": 0.008, "decay": 0.4, "sustain": 0.4, "release": 0.5,
            "mod_attack": 0.001, "mod_decay": 0.25,
            "mod_sustain": 0.10, "mod_release": 0.3,
        }),
        "pad": (_PAD, {
            "table": "vocal_oo",
            "attack": 0.7, "decay": 0.5, "sustain": 0.85, "release": 1.2,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    fx_buses={
        # Lo-fi: tape-warm EQ (shelf cut highs, a little low boost) + chorus
        # for "VHS wobble" + medium reverb.
        "warmth":  Chain(EQ3Band(low_gain_db=2.0, mid_gain_db=0.0,
                                   high_gain_db=-3.0, high_freq=5000.0),
                          Chorus(rate_hz=0.4, depth_ms=3.0, mix=0.3)),
        "reverb":  Chain(ReverbFDN(room_size=0.6, damping=0.55, mix=0.40)),
        "delay":   Chain(Delay(time_ms=375, feedback=0.30, mix=0.20)),
    },
    fx_sends={
        "lead":  {"warmth": 0.85, "reverb": 0.45, "delay": 0.30},
        "pad":   {"warmth": 0.50, "reverb": 0.55},
        "bass":  {"warmth": 0.40},
        "drums": {"warmth": 0.50, "reverb": 0.20},
    },

    tempo_range=(98.0, 115.0),
    key_bias=["Am", "Dm", "Em", "Cm", "Gm"],
    has_drums=True,
)


RECIPES[lo_fi_house.id] = lo_fi_house
USE_NEW_ENGINE.add(lo_fi_house.id)
