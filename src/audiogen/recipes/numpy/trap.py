"""Trap — half-time grooves, 808-style sub bass, hat-rolls, dark minor keys.

The 808 is just SubtractiveSawVoice with very low cutoff + long sustain →
that classic round low end. Saturation sits on the bass to give it the
woofer-driving aggression real 808s have.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.pad import WavetableVoice
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_BASS_808 = SubtractiveSawVoice()
_LEAD     = SubtractiveSawVoice()
_PAD      = WavetableVoice()
_KICK     = KickVoice()
_SNARE    = SnareVoice()
_HAT      = HatVoice()


trap = Recipe(
    id="trap",
    name="Trap",
    backend="numpy",
    description="Half-time drums + 808 sub bass + dark minor melody. Trap.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        "progression_pool": [("i-VI-III-VII", 3), ("andalusian", 2),
                              ("i-iv-VI-V", 1)],
        "chord_quality_bias": {"min": 3, "m7": 2, "sus2": 1, "dim": 1},
    },
    drums_pool=[("trap_hat_roll", 3), ("half_time", 1)],
    bass_pool=[("dub_root_hold", 3), ("octave_sync", 1)],
    melody_pool=[("pentatonic_fragment", 2), ("motif_with_variation", 1),
                  ("arp_down", 1)],
    pad_pool=[("chord_sustain", 1)],
    motif_strategy="pentatonic_fragment",

    swing_ratio=0.5,
    velocity_jitter=4.0,
    timing_jitter_beats=0.004,

    voices={
        "bass": (_BASS_808, {
            "voices": 1,
            "cutoff_hz": 250.0,        # very low — pure sub
            "resonance": 0.7,
            "attack": 0.002, "decay": 0.05, "sustain": 0.95, "release": 0.4,
        }),
        "lead": (_LEAD, {
            "voices": 2,
            "detune_cents": 6.0,
            "cutoff_hz": 1400.0,
            "resonance": 1.0,
            "filter_env_amount": 1200.0,
            "filter_attack": 0.005, "filter_decay": 0.15,
            "filter_sustain": 0.4, "filter_release": 0.2,
            "attack": 0.005, "decay": 0.08, "sustain": 0.55, "release": 0.15,
        }),
        "pad": (_PAD, {
            "table": "vocal_oo",
            "attack": 0.5, "decay": 0.3, "sustain": 0.85, "release": 1.0,
        }),
        # 808 kick gets a noticeable click — defining trap timbre
        "drums.kick":  (_KICK,  {"click_amount": 0.4, "length_seconds": 0.4,
                                  "f_start": 90.0, "f_end": 38.0,
                                  "amp_decay": 5.0}),
        "drums.snare": (_SNARE, {"tension": 1.15, "wires_amount": 0.7}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        # The 808 saturation — gives the sub that aggressive woofer push
        "bass": Chain(Saturation(drive_db=10.0, mix=0.7)),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.8, damping=0.55, mix=0.40)),
        "delay":  Chain(Delay(time_ms=300, feedback=0.30, mix=0.20)),
    },
    fx_sends={
        "lead":  {"reverb": 0.55, "delay": 0.45},
        "pad":   {"reverb": 0.55},
        "drums": {"reverb": 0.18},
    },

    tempo_range=(130.0, 150.0),     # half-time feel = sounds like 65-75 BPM
    key_bias=["Am", "Em", "Bm", "F#m", "Dm"],
    has_drums=True,
)


RECIPES[trap.id] = trap
USE_NEW_ENGINE.add(trap.id)
