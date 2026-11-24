"""Acid — squelchy 16th-note bass line over a hypnotic single-chord vamp.

The 303 sound: a resonant filter that sweeps each note's cutoff with the
amp envelope. The bass voice opts into ``filter_env_amount`` (Hz the
envelope adds to base cutoff at peak) and a high ``resonance`` so each
16th-note hit produces the characteristic "wow" + "twang". Combined with
the bitcrush + saturation, this is the canonical 303 acid timbre.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Bitcrusher, Saturation
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


_BASS  = SubtractiveSawVoice()
_LEAD  = SubtractiveSawVoice()
_KICK  = KickVoice()
_SNARE = SnareVoice()
_HAT   = HatVoice()


acid = Recipe(
    id="acid",
    name="Acid",
    backend="numpy",
    description="Hypnotic 16th sub-bass + single-chord vamp. Acid house feel.",

    form_template="intro_vcvc_out",
    harmony={
        "scale": "pentatonic_minor",
        "progression_pool": [("modal_dorian_vamp", 4), ("i-VI-III-VII", 1)],
        "chord_quality_bias": {"min": 4, "sus2": 1},
    },
    drums_pool=[("four_on_floor", 3), ("breakbeat", 1)],
    bass_pool=[("sixteenth_sub", 4), ("octave_sync", 1)],
    melody_pool=[("pentatonic_fragment", 2), ("chord_pulse", 1),
                  ("chord_sustain", 1)],

    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.002,

    voices={
        "bass": (_BASS, {
            "voices": 1,
            "cutoff_hz": 400.0,            # base cutoff — quiet between notes
            "resonance": 3.5,               # the 303 "wow" peak
            "filter_env_amount": 3500.0,    # cutoff ramps +3.5 kHz at envelope peak
            "filter_attack": 0.003, "filter_decay": 0.10,
            "filter_sustain": 0.15, "filter_release": 0.05,
            "attack": 0.002, "decay": 0.06, "sustain": 0.6, "release": 0.04,
        }),
        "lead": (_LEAD, {
            "voices": 2, "detune_cents": 6.0,
            "cutoff_hz": 1600.0,
            "resonance": 1.4,
            "filter_env_amount": 1500.0,
            "filter_attack": 0.005, "filter_decay": 0.12,
            "filter_sustain": 0.3, "filter_release": 0.1,
            "attack": 0.005, "decay": 0.06, "sustain": 0.5, "release": 0.08,
        }),
        "drums.kick":  (_KICK,  {}),
        "drums.snare": (_SNARE, {}),
        "drums.hat":   (_HAT,   {}),
    },
    voice_fx={
        # Acid bass character: bitcrush + saturation = grit
        "bass": Chain(
            Bitcrusher(bit_depth=12, sample_rate_div=2),
            Saturation(drive_db=6.0, mix=0.55),
        ),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.7, damping=0.45, mix=0.30)),
        "delay":  Chain(Delay(time_ms=192, feedback=0.45, mix=0.30,
                                tone_hz=4000)),
    },
    fx_sends={
        "lead":  {"reverb": 0.50, "delay": 0.50},
        "bass":  {"delay": 0.20},
        "drums": {"reverb": 0.12},
    },

    tempo_range=(125.0, 132.0),
    key_bias=["Am", "Em", "Dm", "F#m"],
    has_drums=True,
)


RECIPES[acid.id] = acid
USE_NEW_ENGINE.add(acid.id)
