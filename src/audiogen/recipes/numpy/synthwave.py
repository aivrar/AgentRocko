"""Synthwave recipe using the shared composer and synthesis engine.

Compared to the legacy ``_render_synthwave``:
  - Adds real song form (intro/verse/chorus/verse/chorus/outro instead of
    the same 4-bar loop repeated). Sections drop voices in/out and scale
    drum density by the section's density curve.
  - Adds reverb + delay buses with per-role sends — the legacy renderer
    had no reverb at all.
  - Voice-leading on the chord progression so consecutive bars share notes
    instead of jumping octaves.
  - Per-event humanization (small velocity + timing jitter) so the loop
    doesn't sound like an exact grid.
  - Same chord progression family (``i-VI-III-VII`` for minor) and key
    bias (Am) as legacy; same SubtractiveSawVoice for bass + lead.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.time import Delay, ReverbFDN
from audiogen.synth.voices.pad import WavetableVoice
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice


# Voice singletons — recipes can share since voices are stateless across
# calls (params are per-call).
_BASS_VOICE  = SubtractiveSawVoice()
_LEAD_VOICE  = SubtractiveSawVoice()
_PAD_VOICE   = WavetableVoice()
_KICK_VOICE  = KickVoice()
_SNARE_VOICE = SnareVoice()
_HAT_VOICE   = HatVoice()


synthwave = Recipe(
    id="synthwave",
    name="Synthwave 80s",
    backend="numpy",
    description="Analog bass + gated reverb drums + lead arpeggio.",

    # ── Composer config ───────────────────────────────────────────
    form_template="intro_vcvc_out",
    harmony={
        "scale": "minor",
        # Primary minor synthwave changes; andalusian as an occasional
        # alternative for variety across renders.
        "progression_pool": [("i-VI-III-VII", 3), ("andalusian", 1)],
        # Slight bias toward sus2 / m7 colours — gives the chord stack
        # the "wider" feel synthwave is known for without breaking minor.
        "chord_quality_bias": {"min": 3, "sus2": 1, "m7": 1, "m6": 1},
    },
    drums_pool=[("four_on_floor", 3), ("half_time", 1)],
    bass_pool=[("octave_sync", 3), ("root_fifth", 1)],
    melody_pool=[("arp_up", 2), ("motif_with_variation", 1)],
    pad_pool=[("chord_sustain", 1)],
    motif_strategy="arpeggio_up",

    # ── Humanization — synthwave is mostly tight (machine grid) ───
    swing_ratio=0.5,
    velocity_jitter=3.0,
    timing_jitter_beats=0.003,

    # ── Voices ────────────────────────────────────────────────────
    voices={
        "bass": (_BASS_VOICE, {
            "voices": 1,
            "cutoff_hz": 600.0,        # matches legacy
            "attack": 0.01, "decay": 0.05, "sustain": 0.7, "release": 0.05,
        }),
        "lead": (_LEAD_VOICE, {
            "voices": 3,
            "detune_cents": 12.0,
            "cutoff_hz": 1800.0,       # matches legacy
            "resonance": 1.2,           # subtle synthy emphasis
            "filter_env_amount": 1500.0,
            "filter_attack": 0.005, "filter_decay": 0.18,
            "filter_sustain": 0.4, "filter_release": 0.2,
            "attack": 0.005, "decay": 0.05, "sustain": 0.5, "release": 0.1,
        }),
        "pad": (_PAD_VOICE, {
            "table": "vocal_oo",       # warm choir-ish wash
            "attack": 0.6, "decay": 0.4, "sustain": 0.85, "release": 1.2,
        }),
        "drums.kick":  (_KICK_VOICE,  {}),
        "drums.snare": (_SNARE_VOICE, {}),
        "drums.hat":   (_HAT_VOICE,   {}),
    },

    # ── FX routing ────────────────────────────────────────────────
    # Gated 80s reverb feel: short room + low damping (bright tail) + modest
    # mix. Delay is 1/4-note at ~110 BPM (135 ms) with a tight feedback so
    # the lead arpeggio "doubles" without smearing.
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=0.45, damping=0.15, mix=0.30)),
        "delay":  Chain(Delay(time_ms=135, feedback=0.30, mix=0.25, tone_hz=8000)),
    },
    fx_sends={
        "lead":  {"reverb": 0.35, "delay": 0.40},
        "pad":   {"reverb": 0.55},   # pad wash for the harmonic glue
        "drums": {"reverb": 0.08},   # gated-ish — light wash on the kit
        "bass":  {},                  # bass dry
    },

    # ── Defaults ──────────────────────────────────────────────────
    tempo_range=(95.0, 120.0),
    key_bias=["Am", "Em", "Dm"],
    has_drums=True,
)


# Register
RECIPES[synthwave.id] = synthwave
USE_NEW_ENGINE.add(synthwave.id)
