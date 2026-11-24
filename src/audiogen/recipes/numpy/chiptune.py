"""Chiptune — 8-bit square waves with bitcrusher colour."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Bitcrusher
from audiogen.synth.effects.time import Delay
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSquareVoice


_BASS  = SubtractiveSquareVoice()
_LEAD  = SubtractiveSquareVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


chiptune = Recipe(
    id="chiptune",
    name="Chiptune",
    backend="numpy",
    description="8-bit square waves with bitcrush colour and a snappy melody.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "major",
        "progression_pool": [("I-V-vi-IV", 2), ("I-vi-IV-V", 1), ("I-IV-V", 1)],
        "chord_quality_bias": {"maj": 3, "sus2": 1, "add9": 1},
    },
    drums_pool=[("four_on_floor", 2), ("breakbeat", 1)],
    bass_pool=[("octave_sync", 2), ("root_fifth", 1)],
    melody_pool=[("arp_up", 2), ("pentatonic_fragment", 1), ("motif_with_variation", 1)],
    motif_strategy="arpeggio_up",

    swing_ratio=0.5,
    velocity_jitter=2.0,
    timing_jitter_beats=0.0,    # tight, machine-feel

    voices={
        "bass": (_BASS, {
            "cutoff_hz": 1500.0,
            "attack": 0.002, "decay": 0.02, "sustain": 0.6, "release": 0.05,
        }),
        "lead": (_LEAD, {
            "cutoff_hz": 4500.0,
            "pwm_rate_hz": 0.8, "pwm_depth": 0.2,   # subtle PWM = warmth
            "attack": 0.002, "decay": 0.02, "sustain": 0.7, "release": 0.03,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        # Light bit-crush on the lead AND bass for that NES-like grain
        "bass": Chain(Bitcrusher(bit_depth=10, sample_rate_div=2)),
        "lead": Chain(Bitcrusher(bit_depth=10, sample_rate_div=1)),
    },
    fx_buses={
        "delay": Chain(Delay(time_ms=120, feedback=0.20, mix=0.18, tone_hz=6000)),
    },
    fx_sends={
        "lead": {"delay": 0.30},
    },

    tempo_range=(125.0, 145.0),
    key_bias=["C", "G", "F", "D"],
    has_drums=True,
)


RECIPES[chiptune.id] = chiptune
USE_NEW_ENGINE.add(chiptune.id)
