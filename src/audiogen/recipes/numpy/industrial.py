"""Industrial — heavy distortion, machine rhythms, dark phrygian/locrian.

For dystopian-cyberpunk video moments. Heavy saturation on bass + lead;
breakbeat-style drums with a tight machine feel; descending andalusian
progression for the relentless-doom mood.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Bitcrusher, Saturation
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_BASS  = SubtractiveSawVoice()
_LEAD  = SubtractiveSawVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


industrial = Recipe(
    id="industrial",
    name="Industrial",
    backend="numpy",
    description="Heavy distortion + dark phrygian + machine 4-on-floor. Cyberpunk.",

    form_template="build_release",
    harmony={
        "scale": "phrygian",
        "progression_pool": [("andalusian", 3), ("i-VI-III-VII", 1)],
        "chord_quality_bias": {"min": 3, "dim": 2, "sus4": 1},
    },
    drums_pool=[("four_on_floor", 2), ("breakbeat", 2), ("dnb_amen_lite", 1)],
    bass_pool=[("octave_sync", 3), ("dub_root_hold", 1)],
    melody_pool=[("pentatonic_fragment", 1), ("chord_sustain", 1),
                  ("motif_with_variation", 1)],
    motif_strategy="pivot",

    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.001,

    voices={
        "bass": (_BASS, {
            "voices": 2, "detune_cents": 5.0,
            "cutoff_hz": 600.0,
            "attack": 0.002, "decay": 0.05, "sustain": 0.85, "release": 0.08,
        }),
        "lead": (_LEAD, {
            "voices": 3, "detune_cents": 14.0,
            "cutoff_hz": 1500.0,
            "attack": 0.003, "decay": 0.06, "sustain": 0.6, "release": 0.1,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        # Both bass and lead get crushed + driven for that industrial grit.
        "bass": Chain(
            Saturation(drive_db=14.0, mix=0.85),
            EQ3Band(low_gain_db=2.0, mid_gain_db=-1.0, high_gain_db=0.0),
        ),
        "lead": Chain(
            Bitcrusher(bit_depth=8, sample_rate_div=1),
            Saturation(drive_db=8.0, mix=0.6),
        ),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.65, mix=0.40)),
        "delay":  Chain(Delay(time_ms=250, feedback=0.45, mix=0.30,
                                tone_hz=3000)),
    },
    fx_sends={
        "lead":  {"reverb": 0.50, "delay": 0.45},
        "drums": {"reverb": 0.25},
    },

    tempo_range=(110.0, 130.0),
    key_bias=["Em", "Am", "F#m", "Bm", "Cm"],
    has_drums=True,
)


RECIPES[industrial.id] = industrial
USE_NEW_ENGINE.add(industrial.id)
