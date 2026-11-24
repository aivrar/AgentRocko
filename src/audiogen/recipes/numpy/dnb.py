"""Drum & bass — fast breakbeat (170-180 BPM), heavy sub bass, sparse leads.

Uses the existing ``dnb_amen_lite`` drum pattern and ``dub_root_hold`` bass
for that long-sustained sub character. Lead is sparse — DnB is bass-driven.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_BASS  = SubtractiveSawVoice()
_LEAD  = SubtractiveSawVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


dnb = Recipe(
    id="dnb",
    name="Drum & bass",
    backend="numpy",
    description="Fast breakbeat + heavy sub bass at 174 BPM. Liquid DnB.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("modal_dorian_vamp", 2), ("i-VI-III-VII", 1),
                              ("ii_V_i_minor", 1)],
        "chord_quality_bias": {"min": 3, "m7": 2, "sus2": 1},
    },
    drums_pool=[("dnb_amen_lite", 3), ("breakbeat", 1)],
    bass_pool=[("dub_root_hold", 3), ("octave_sync", 1)],
    melody_pool=[("pentatonic_fragment", 2), ("chord_sustain", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="long_short",

    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.002,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 280.0,        # deep sub
            "attack": 0.003, "decay": 0.08, "sustain": 0.9, "release": 0.4,
        }),
        "lead": (_LEAD, {
            "voices": 2, "detune_cents": 7.0,
            "cutoff_hz": 1500.0,
            "attack": 0.005, "decay": 0.15, "sustain": 0.5, "release": 0.3,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        "bass": Chain(Saturation(drive_db=8.0, mix=0.6)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.95, damping=0.50, mix=0.50)),
        "delay":  Chain(Delay(time_ms=172, feedback=0.40, mix=0.30,
                                tone_hz=5000)),    # synced to ~170 BPM
    },
    fx_sends={
        "lead":  {"reverb": 0.65, "delay": 0.50},
        "drums": {"reverb": 0.18},
    },

    tempo_range=(170.0, 178.0),
    key_bias=["Am", "Em", "Dm", "F#m", "Cm"],
    has_drums=True,
)


RECIPES[dnb.id] = dnb
USE_NEW_ENGINE.add(dnb.id)
