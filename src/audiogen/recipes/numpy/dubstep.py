"""Dubstep — heavy half-time at 140 BPM with pumping sub bass.

This recipe deliberately uses Tremolo on the sub-bass output for a rhythmic
low-end pulse. A dedicated LFO-filter voice is not part of the current voice
contract and would require a separately approved recipe/voice enhancement.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.modulation import Tremolo
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_BASS  = SubtractiveSawVoice()
_LEAD  = SubtractiveSawVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


dubstep = Recipe(
    id="dubstep",
    name="Dubstep",
    backend="numpy",
    description="140 BPM half-time + pumping sub bass + dark minor.",

    form_template="build_release",
    harmony={
        "scale": "minor",
        "progression_pool": [("modal_dorian_vamp", 2), ("i-iv-VI-V", 1),
                              ("andalusian", 1)],
        "chord_quality_bias": {"min": 3, "m7": 1, "dim": 1},
    },
    drums_pool=[("half_time", 3), ("trap_hat_roll", 1)],
    bass_pool=[("dub_root_hold", 3), ("octave_sync", 1)],
    melody_pool=[("pentatonic_fragment", 1), ("chord_sustain", 1)],
    motif_strategy="pivot",

    swing_ratio=0.5,
    velocity_jitter=5.0,
    timing_jitter_beats=0.003,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 220.0,
            "attack": 0.003, "decay": 0.08, "sustain": 0.95, "release": 0.4,
        }),
        "lead": (_LEAD, {
            "voices": 2, "detune_cents": 12.0,
            "cutoff_hz": 1100.0,
            "attack": 0.005, "decay": 0.1, "sustain": 0.6, "release": 0.2,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        # Pumping wobble approximation — 4 Hz tremolo on the sub.
        "bass": Chain(
            Tremolo(rate_hz=3.5, depth=0.55),
            Saturation(drive_db=10.0, mix=0.7),
        ),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.95, damping=0.55, mix=0.40)),
        "delay":  Chain(Delay(time_ms=214, feedback=0.40, mix=0.25)),
    },
    fx_sends={
        "lead":  {"reverb": 0.55, "delay": 0.50},
        "drums": {"reverb": 0.20},
    },

    tempo_range=(138.0, 142.0),
    key_bias=["Em", "Am", "F#m", "Bm", "Dm"],
    has_drums=True,
)


RECIPES[dubstep.id] = dubstep
USE_NEW_ENGINE.add(dubstep.id)
