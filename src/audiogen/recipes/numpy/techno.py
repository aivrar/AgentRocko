"""Techno — Detroit/Berlin style. Dark minor, mechanical 4-on-floor, deep
sub bass, 16th-note hi-hats, sparse stab leads.

The classic 128 BPM driving feel. Recipes for harder/more underground
techno can subclass / vary parameters — for now this is the canonical
"techno" sound that fits a club montage.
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


techno = Recipe(
    id="techno",
    name="Techno",
    backend="numpy",
    description="Driving 4-on-floor + dark sub bass. Detroit/Berlin techno.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("modal_dorian_vamp", 3), ("i-VI-III-VII", 1),
                              ("andalusian", 1)],
        "chord_quality_bias": {"min": 4, "m7": 1, "sus2": 1},
    },
    drums_pool=[("four_on_floor", 4), ("breakbeat", 1)],
    bass_pool=[("octave_sync", 3), ("dub_root_hold", 1)],
    melody_pool=[("chord_pulse", 2), ("chord_sustain", 1),
                  ("pentatonic_fragment", 1)],
    motif_strategy="pivot",

    swing_ratio=0.5,            # tight, machine-grid
    velocity_jitter=2.0,
    timing_jitter_beats=0.0,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 380.0,
            "attack": 0.002, "decay": 0.04, "sustain": 0.95, "release": 0.05,
        }),
        "lead": (_LEAD, {
            "voices": 2, "detune_cents": 8.0,
            "cutoff_hz": 1300.0,
            "attack": 0.005, "decay": 0.06, "sustain": 0.55, "release": 0.08,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        "bass": Chain(Saturation(drive_db=4.0, mix=0.5)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.85, damping=0.40, mix=0.30)),
        "delay":  Chain(Delay(time_ms=187, feedback=0.32, mix=0.20,
                                tone_hz=5000)),
    },
    fx_sends={
        "lead":  {"reverb": 0.45, "delay": 0.40},
        "drums": {"reverb": 0.12},
    },

    tempo_range=(124.0, 132.0),
    key_bias=["Am", "Dm", "Em", "Gm", "Bm"],
    has_drums=True,
)


RECIPES[techno.id] = techno
USE_NEW_ENGINE.add(techno.id)
