"""Tense pulse — driving cinematic suspense in dark minor / phrygian keys.

Designed for video editor moments that need underlying anxiety: 16th-note
synth pulse + sub bass + sparse high lead notes. The phrygian scale gives
the characteristic "Spanish/horror" half-step on top of the tonic.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.perc import HatVoice, KickVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_PULSE = SubtractiveSawVoice()
_SUB   = SubtractiveSawVoice()
_LEAD  = SubtractiveSawVoice()
_KICK  = KickVoice()
_HAT   = HatVoice()


tense_pulse = Recipe(
    id="tense_pulse",
    name="Tense pulse",
    backend="numpy",
    description="Driving 16th pulse + sub bass in phrygian — cinematic suspense.",

    form_template="build_release",
    harmony={
        "scale": "phrygian",
        "progression_pool": [("andalusian", 2), ("i-VI-III-VII", 1),
                              ("modal_dorian_vamp", 1)],
        "chord_quality_bias": {"min": 3, "dim": 1, "m7": 1},
    },
    drums_pool=[("four_on_floor", 1), ("breakbeat", 1)],
    bass_pool=[("dub_root_hold", 2), ("octave_sync", 2)],
    melody_pool=[("pentatonic_fragment", 1), ("motif_with_variation", 1),
                  ("chord_sustain", 1)],
    motif_strategy="pivot",

    swing_ratio=0.5,
    velocity_jitter=4.0,
    timing_jitter_beats=0.003,

    voices={
        "bass": (_SUB, {
            "voices": 1,
            "cutoff_hz": 320.0,
            "attack": 0.002, "decay": 0.04, "sustain": 0.95, "release": 0.3,
        }),
        # The "pulse" lead — a tightly-filtered saw that pumps every 16th.
        "lead": (_PULSE, {
            "voices": 2, "detune_cents": 8.0,
            "cutoff_hz": 1200.0,
            "attack": 0.002, "decay": 0.04, "sustain": 0.5, "release": 0.05,
        }),
        "drums.kick":  (_KICK, {}),
        "drums.hat":   (_HAT,  {}),
    },
    voice_fx={
        "bass": Chain(Saturation(drive_db=8.0, mix=0.6)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.55, mix=0.40)),
        "delay":  Chain(Delay(time_ms=187, feedback=0.45, mix=0.25,
                                tone_hz=4000)),
    },
    fx_sends={
        "lead":  {"reverb": 0.50, "delay": 0.45},
        "drums": {"reverb": 0.20},
    },

    tempo_range=(110.0, 135.0),
    key_bias=["Em", "Am", "Bm", "F#m", "Cm"],
    has_drums=True,
)


RECIPES[tense_pulse.id] = tense_pulse
USE_NEW_ENGINE.add(tense_pulse.id)
