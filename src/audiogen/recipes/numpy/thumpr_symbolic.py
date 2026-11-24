"""Thumpr symbolic recipe pack.

These styles port the useful lightweight part of Thumpr: small symbolic
genre patterns and deterministic groove templates. They deliberately stay on
the existing NumPy synth path so no Thumpr runtime, .NET host, VST loader, or
extra music dependency is required.
"""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.dynamics import Saturation
from audiogen.synth.effects.filters import EQ3Band
from audiogen.synth.effects.time import Chorus, Delay, ReverbFDN
from audiogen.synth.voices.fm import FmTwoOpVoice
from audiogen.synth.voices.pad import WavetableVoice
from audiogen.synth.voices.perc import HatVoice, KickVoice, SnareVoice
from audiogen.synth.voices.subtractive import SubtractiveSawVoice
from audiogen.theory import PROGRESSIONS_V2
from audiogen.thumpr_symbolic import (
    genre_display_name,
    genre_prefers_minor,
    genre_swing_ratio,
    iter_genres,
    key_bias_for_genre,
    progression_for_genre,
    progression_id_for_genre,
    slugify,
    style_id_for_genre,
    tempo_range_for_genre,
)


_BRIGHT = {"house", "rock", "funk", "afrobeat"}
_HEAVY = {"techno", "metal", "trap", "dnb"}
_WARM = {"hip-hop", "lo-fi", "jazz", "reggaeton", "afrobeat", "funk"}


def _scale_for(genre: str, spec: dict) -> str:
    if genre in {"funk", "afrobeat"}:
        return "mixolydian"
    if genre == "jazz":
        return "dorian"
    if genre_prefers_minor(genre, spec):
        return "minor"
    return "major"


def _quality_bias(genre: str, spec: dict) -> dict[str, float]:
    if genre == "jazz":
        return {"m7": 3.0, "maj7": 2.0, "9": 1.0, "sus2": 1.0}
    if genre in {"lo-fi", "hip-hop"}:
        return {"min": 2.0, "m7": 2.0, "sus2": 1.0, "maj7": 1.0}
    if genre in {"house", "funk", "afrobeat"}:
        return {"maj": 2.0, "maj7": 1.0, "7": 1.0, "sus2": 1.0}
    if genre in _HEAVY:
        return {"min": 3.0, "sus2": 1.0, "m7": 1.0}
    if genre == "ambient":
        return {"min": 2.0, "m7": 2.0, "sus2": 2.0, "maj7": 1.0}
    return {"maj": 2.0, "min": 1.0, "sus2": 1.0}


def _form_for(genre: str) -> str:
    if genre == "ambient":
        return "ambient_evolve"
    if genre in {"techno", "house", "dnb", "trap", "reggaeton"}:
        return "build_release"
    return "abab_bridge"


def _pools_for(
    genre: str,
) -> tuple[
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
]:
    slug = slugify(genre)
    drums = [(f"thumpr_{slug}_drums", 4.0)]
    bass = [(f"thumpr_{slug}_bass", 4.0)]
    melody = [(f"thumpr_{slug}_melody", 3.0)]
    pad = [("chord_sustain", 1.0)]

    if genre in {"afrobeat", "funk", "reggaeton"}:
        drums.append(("thumpr_euclid_drums", 1.2))
    if genre in {"techno", "house", "dnb", "trap"}:
        drums.append(("thumpr_euclid_drums", 0.8))
        melody.append(("thumpr_arp_16", 1.0))
    if genre in {"ambient", "lo-fi", "jazz"}:
        melody.append(("chord_sustain", 0.8))
    if genre in {"rock", "metal"}:
        melody.append(("thumpr_arp_16", 0.6))
        pad = []
    return drums, bass, melody, pad


def _bass_params(genre: str) -> dict:
    params = {
        "voices": 1,
        "cutoff_hz": 420.0,
        "resonance": 0.75,
        "attack": 0.004,
        "decay": 0.08,
        "sustain": 0.82,
        "release": 0.14,
    }
    if genre in {"trap", "hip-hop", "dnb"}:
        params.update({"cutoff_hz": 240.0, "sustain": 0.96, "release": 0.35})
    elif genre in {"metal", "rock"}:
        params.update({"cutoff_hz": 850.0, "resonance": 0.55, "release": 0.06})
    elif genre in {"funk", "afrobeat", "reggaeton"}:
        params.update({"cutoff_hz": 650.0, "resonance": 0.9, "decay": 0.10, "sustain": 0.58})
    elif genre == "ambient":
        params.update({"cutoff_hz": 320.0, "attack": 0.08, "sustain": 0.90, "release": 0.75})
    return params


def _lead_voice_and_params(genre: str):
    if genre in _WARM:
        return FmTwoOpVoice(), {
            "ratio": 1.0 if genre != "jazz" else 1.5,
            "index": 1.7 if genre != "reggaeton" else 2.2,
            "attack": 0.006,
            "decay": 0.20,
            "sustain": 0.45,
            "release": 0.28,
            "mod_attack": 0.001,
            "mod_decay": 0.18,
            "mod_sustain": 0.12,
            "mod_release": 0.22,
        }
    return SubtractiveSawVoice(), {
        "voices": 2 if genre not in {"metal", "techno"} else 3,
        "detune_cents": 7.0 if genre != "ambient" else 4.0,
        "cutoff_hz": 1700.0 if genre in _BRIGHT else 1250.0,
        "resonance": 0.8,
        "filter_env_amount": 650.0 if genre in _HEAVY else 300.0,
        "attack": 0.004 if genre != "ambient" else 0.08,
        "decay": 0.10,
        "sustain": 0.52,
        "release": 0.18 if genre != "ambient" else 0.60,
    }


def _pad_params(genre: str) -> dict:
    table = "vocal_oo"
    if genre in {"house", "funk", "afrobeat"}:
        table = "hollow"
    elif genre in {"ambient", "lo-fi", "jazz"}:
        table = "vocal_ah"
    return {
        "table": table,
        "attack": 0.55 if genre != "ambient" else 1.20,
        "decay": 0.35,
        "sustain": 0.82,
        "release": 1.10 if genre != "ambient" else 2.00,
    }


def _drum_params(genre: str) -> dict:
    heavy = genre in _HEAVY
    soft = genre in {"ambient", "lo-fi", "jazz"}
    return {
        "drums.kick": {
            "click_amount": 0.22 if heavy else (0.05 if soft else 0.12),
            "length_seconds": 0.36 if genre in {"trap", "hip-hop", "dnb"} else 0.23,
            "f_start": 105.0 if not heavy else 130.0,
            "f_end": 42.0 if heavy else 50.0,
            "amp_decay": 7.0 if genre in {"trap", "hip-hop"} else 11.0,
        },
        "drums.snare": {
            "tension": 1.18 if heavy else (0.92 if soft else 1.0),
            "wires_amount": 0.72 if not soft else 0.42,
            "shell_amount": 0.48,
        },
        "drums.clap": {
            "length_seconds": 0.16,
            "tension": 1.05,
            "wires_amount": 0.85,
            "shell_amount": 0.18,
            "transient_amount": 0.45,
        },
        "drums.tom": {
            "length_seconds": 0.24,
            "tension": 0.82,
            "wires_amount": 0.12,
            "shell_amount": 0.82,
            "f_shell": 145.0,
        },
        "drums.hat": {
            "openness": 0.12 if not soft else 0.20,
            "length_seconds": 0.10 if not soft else 0.16,
            "bp_center": 7800.0 if genre != "lo-fi" else 6200.0,
        },
        "drums.ride": {
            "openness": 0.68,
            "length_seconds": 0.36,
            "noise_amount": 0.45,
            "partials_amount": 0.62,
            "bp_center": 9000.0,
        },
        "drums.crash": {
            "openness": 1.0,
            "length_seconds": 0.72,
            "noise_amount": 0.70,
            "partials_amount": 0.55,
            "bp_center": 7600.0,
        },
    }


def _voice_fx(genre: str) -> dict:
    out = {}
    if genre in _HEAVY:
        out["bass"] = Chain(Saturation(drive_db=7.0, mix=0.55))
    elif genre in {"hip-hop", "lo-fi", "reggaeton"}:
        out["bass"] = Chain(Saturation(drive_db=4.0, mix=0.35))
    if genre == "metal":
        out["lead"] = Chain(Saturation(drive_db=5.0, mix=0.35))
    return out


def _fx_buses(genre: str) -> dict:
    if genre == "ambient":
        return {
            "reverb": Chain(ReverbFDN(room_size=1.25, damping=0.62, mix=0.55)),
            "chorus": Chain(Chorus(rate_hz=0.18, depth_ms=5.0, mix=0.28)),
        }
    if genre in {"lo-fi", "hip-hop", "jazz"}:
        return {
            "warmth": Chain(
                EQ3Band(low_gain_db=1.5, high_gain_db=-3.0, high_freq=5200.0),
                Chorus(rate_hz=0.32, depth_ms=2.5, mix=0.22),
            ),
            "reverb": Chain(ReverbFDN(room_size=0.70, damping=0.58, mix=0.36)),
            "delay": Chain(Delay(time_ms=330, feedback=0.26, mix=0.18, tone_hz=4200.0)),
        }
    return {
        "reverb": Chain(ReverbFDN(room_size=0.72, damping=0.46, mix=0.32)),
        "delay": Chain(Delay(time_ms=240, feedback=0.28, mix=0.18, tone_hz=5200.0)),
    }


def _fx_sends(genre: str) -> dict[str, dict[str, float]]:
    if genre == "ambient":
        return {
            "lead": {"reverb": 0.70, "chorus": 0.45},
            "pad": {"reverb": 0.85, "chorus": 0.35},
            "bass": {"reverb": 0.10},
            "drums": {"reverb": 0.18},
        }
    if genre in {"lo-fi", "hip-hop", "jazz"}:
        return {
            "lead": {"warmth": 0.75, "reverb": 0.42, "delay": 0.25},
            "pad": {"warmth": 0.50, "reverb": 0.55},
            "bass": {"warmth": 0.30},
            "drums": {"warmth": 0.40, "reverb": 0.16},
        }
    return {
        "lead": {"reverb": 0.40, "delay": 0.28},
        "pad": {"reverb": 0.50},
        "drums": {"reverb": 0.12},
    }


def _make_recipe(genre: str, spec: dict) -> Recipe:
    style_id = style_id_for_genre(genre)
    prog_id = progression_id_for_genre(genre)
    PROGRESSIONS_V2[prog_id] = progression_for_genre(genre, spec)

    bass_voice = SubtractiveSawVoice()
    lead_voice, lead_params = _lead_voice_and_params(genre)
    pad_voice = WavetableVoice()
    kick = KickVoice()
    snare = SnareVoice()
    hat = HatVoice()
    drum_params = _drum_params(genre)
    drums_pool, bass_pool, melody_pool, pad_pool = _pools_for(genre)

    voices = {
        "bass": (bass_voice, _bass_params(genre)),
        "lead": (lead_voice, lead_params),
        "pad": (pad_voice, _pad_params(genre)),
        "drums.kick": (kick, drum_params["drums.kick"]),
        "drums.snare": (snare, drum_params["drums.snare"]),
        "drums.clap": (snare, drum_params["drums.clap"]),
        "drums.tom": (snare, drum_params["drums.tom"]),
        "drums.hat": (hat, drum_params["drums.hat"]),
        "drums.ride": (hat, drum_params["drums.ride"]),
        "drums.crash": (hat, drum_params["drums.crash"]),
    }

    always = frozenset({"drums", "bass"}) if genre != "ambient" else frozenset({"lead", "pad"})
    return Recipe(
        id=style_id,
        name=f"Thumpr {genre_display_name(genre)}",
        backend="numpy",
        description=f"Lightweight Thumpr symbolic {genre_display_name(genre)} groove.",
        form_template=_form_for(genre),
        harmony={
            "scale": _scale_for(genre, spec),
            "progression_pool": [(prog_id, 4.0)],
            "chord_quality_bias": _quality_bias(genre, spec),
            "quality_bias_rate": 0.10 if genre not in {"jazz", "ambient"} else 0.18,
            "modal_borrow_chance": 0.10 if genre in _BRIGHT else 0.04,
        },
        drums_pool=drums_pool,
        bass_pool=bass_pool,
        melody_pool=melody_pool,
        pad_pool=pad_pool,
        fills_pool=[] if genre in {"ambient", "lo-fi", "jazz"} else [("fill_buildup", 1.0), ("fill_snareroll", 0.7)],
        motif_strategy=None,
        swing_ratio=genre_swing_ratio(genre),
        velocity_jitter=3.0 if genre in _HEAVY else 5.0,
        timing_jitter_beats=0.001 if genre in {"techno", "dnb", "metal"} else 0.006,
        voices=voices,
        voice_fx=_voice_fx(genre),
        fx_buses=_fx_buses(genre),
        fx_sends=_fx_sends(genre),
        always_active_roles=always,
        tempo_range=tempo_range_for_genre(genre),
        key_bias=key_bias_for_genre(genre, spec),
        has_drums=bool(spec.get("drums")),
    )


for _genre, _spec in iter_genres():
    _recipe = _make_recipe(_genre, _spec)
    RECIPES[_recipe.id] = _recipe
    USE_NEW_ENGINE.add(_recipe.id)
