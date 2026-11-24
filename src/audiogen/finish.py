"""Generator-level mix finishing helpers.

The timeline layer can normalize and limit a finished clip, but it cannot
rebalance drums/bass/lead/pad once the generator has baked them into one WAV.
This module keeps those pre-bake controls in one place so UI, API, NumPy, and
MIDI render paths share the same defaults and clamps.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping


DEFAULT_FINISH_PROFILE = "balanced"

FINISH_PROFILES: dict[str, dict[str, float]] = {
    "balanced": {
        "bass_presence": 0.62,
        "lead_focus": 0.44,
        "drum_punch": 0.56,
        "pad_space": 0.52,
        "master_gain_db": -1.0,
    },
    "bass_forward": {
        "bass_presence": 0.82,
        "lead_focus": 0.36,
        "drum_punch": 0.62,
        "pad_space": 0.56,
        "master_gain_db": -1.4,
    },
    "melody_forward": {
        "bass_presence": 0.50,
        "lead_focus": 0.72,
        "drum_punch": 0.50,
        "pad_space": 0.46,
        "master_gain_db": -1.3,
    },
    "soft_bed": {
        "bass_presence": 0.46,
        "lead_focus": 0.36,
        "drum_punch": 0.32,
        "pad_space": 0.68,
        "master_gain_db": -2.0,
    },
    "punchy": {
        "bass_presence": 0.66,
        "lead_focus": 0.46,
        "drum_punch": 0.84,
        "pad_space": 0.48,
        "master_gain_db": -1.6,
    },
}

_DIAL_KEYS = ("bass_presence", "lead_focus", "drum_punch", "pad_space")
_ALIASES = {
    "bass": "bass_presence",
    "bass_level": "bass_presence",
    "lead": "lead_focus",
    "lead_level": "lead_focus",
    "melody": "lead_focus",
    "melody_level": "lead_focus",
    "punch": "drum_punch",
    "drums": "drum_punch",
    "drum_level": "drum_punch",
    "space": "pad_space",
    "pad": "pad_space",
    "pad_level": "pad_space",
    "master": "master_gain_db",
    "master_gain": "master_gain_db",
}


def _clamp_float(value: Any, lo: float, hi: float, default: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return max(lo, min(hi, out))


def _canonical_input(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        return {"profile": raw}
    if isinstance(raw, Mapping):
        out = dict(raw)
        for alias, canonical in _ALIASES.items():
            if alias in out and canonical not in out:
                out[canonical] = out[alias]
        return out
    return {}


def normalize_finish(raw: Any = None) -> dict[str, Any]:
    """Return a validated finish dict.

    ``raw`` can be omitted, a profile string, or a dict. Unknown profiles fall
    back to ``balanced`` and all numeric controls are clamped to their safe
    ranges. The return value is JSON-serializable and stable for metadata.
    """
    src = _canonical_input(raw)
    profile = str(src.get("profile") or DEFAULT_FINISH_PROFILE).strip().lower()
    profile = profile.replace("-", "_").replace(" ", "_")
    if profile not in FINISH_PROFILES:
        profile = DEFAULT_FINISH_PROFILE

    base = dict(FINISH_PROFILES[profile])
    out: dict[str, Any] = {"profile": profile}
    for key in _DIAL_KEYS:
        out[key] = _clamp_float(src.get(key, base[key]), 0.0, 1.0, base[key])
    out["master_gain_db"] = _clamp_float(
        src.get("master_gain_db", base["master_gain_db"]),
        -6.0, 3.0, base["master_gain_db"],
    )
    return out


def default_finish() -> dict[str, Any]:
    return normalize_finish(None)


def _normalized_for_hash(finish: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profile": str(finish.get("profile") or DEFAULT_FINISH_PROFILE),
        "bass_presence": round(float(finish.get("bass_presence", 0.0)), 3),
        "lead_focus": round(float(finish.get("lead_focus", 0.0)), 3),
        "drum_punch": round(float(finish.get("drum_punch", 0.0)), 3),
        "pad_space": round(float(finish.get("pad_space", 0.0)), 3),
        "master_gain_db": round(float(finish.get("master_gain_db", 0.0)), 2),
    }


def finish_fingerprint(finish: Any) -> str:
    """Short deterministic suffix for auto filenames.

    Returns ``""`` for the exact default balanced finish to preserve existing
    simple filenames unless a caller asks for a distinct finish.
    """
    normalized = _normalized_for_hash(normalize_finish(finish))
    if normalized == _normalized_for_hash(default_finish()):
        return ""
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:8]


def db_to_gain(db: float) -> float:
    return 10.0 ** (float(db) / 20.0)


def role_family(role: str) -> str:
    role = str(role or "")
    if role.startswith("drums."):
        return "drums"
    return role.split(".", 1)[0]


def _recipe_gain_db(recipe: Any, role: str) -> float:
    gains = getattr(recipe, "role_gains_db", None)
    if not isinstance(gains, Mapping):
        return 0.0
    candidates = (role, role_family(role), "drums.*" if role.startswith("drums.") else "")
    for key in candidates:
        if key and key in gains:
            return _clamp_float(gains.get(key), -24.0, 12.0, 0.0)
    return 0.0


def role_gain_db(recipe: Any, role: str, finish: Mapping[str, Any]) -> float:
    """Pre-master gain in dB for one rendered role buffer."""
    family = role_family(role)
    bass = float(finish.get("bass_presence", 0.62))
    lead = float(finish.get("lead_focus", 0.44))
    punch = float(finish.get("drum_punch", 0.56))
    space = float(finish.get("pad_space", 0.52))
    db = float(finish.get("master_gain_db", -1.0)) + _recipe_gain_db(recipe, role)

    if family == "bass":
        db += 0.5 + (bass - 0.5) * 7.0
    elif family == "lead":
        db += -0.8 + (lead - 0.5) * 6.0
    elif family == "pad":
        db += -0.4 + (space - 0.5) * 3.0
        db -= max(0.0, lead - 0.5) * 1.5
        db -= max(0.0, bass - 0.70) * 1.0
    elif family == "drums":
        db += (punch - 0.5) * 5.0
        if role == "drums.kick":
            db += (punch - 0.5) * 2.0 + (bass - 0.5) * 1.2
        elif role in {"drums.snare", "drums.clap", "drums.rim"}:
            db += (punch - 0.5) * 1.2
        elif "hat" in role or role in {"drums.shaker", "drums.ride"}:
            db += (punch - 0.5) * 0.5
    elif family == "sfx":
        db += 0.0
    return max(-24.0, min(12.0, db))


def role_gain(recipe: Any, role: str, finish: Mapping[str, Any]) -> float:
    return db_to_gain(role_gain_db(recipe, role, finish))


def midi_velocity_scale(recipe: Any, role: str, finish: Mapping[str, Any]) -> float:
    """Velocity scale for MIDI backends.

    MIDI velocity is not linear amplitude, so use a conservative square-root
    mapping of the audio gain and clamp hard to avoid dead or over-hot notes.
    """
    return max(0.35, min(1.65, math.sqrt(role_gain(recipe, role, finish))))


def role_eq(recipe: Any, role: str, finish: Mapping[str, Any]) -> dict[str, float] | None:
    """Optional light EQ that reinforces the selected role balance.

    This intentionally stays subtle; the soundtrack layer can still do final
    timeline loudness/limiting.
    """
    family = role_family(role)
    bass = float(finish.get("bass_presence", 0.62))
    lead = float(finish.get("lead_focus", 0.44))
    punch = float(finish.get("drum_punch", 0.56))
    if family == "bass":
        low = max(-1.5, min(3.0, (bass - 0.5) * 3.5))
        mid = -max(0.0, bass - 0.65) * 1.2
        if abs(low) > 0.05 or abs(mid) > 0.05:
            return {"low_gain_db": low, "low_freq": 145.0,
                    "mid_gain_db": mid, "mid_freq": 450.0, "mid_q": 0.9,
                    "high_gain_db": 0.0}
    if family == "lead":
        high = max(-1.5, min(2.5, (lead - 0.5) * 2.0))
        mid = max(-1.5, min(1.8, (lead - 0.5) * 1.4))
        if abs(high) > 0.05 or abs(mid) > 0.05:
            return {"low_gain_db": 0.0,
                    "mid_gain_db": mid, "mid_freq": 1700.0, "mid_q": 0.8,
                    "high_gain_db": high, "high_freq": 5200.0}
    if role == "drums.kick":
        low = max(-1.0, min(2.0, (punch - 0.5) * 2.0))
        if abs(low) > 0.05:
            return {"low_gain_db": low, "low_freq": 95.0,
                    "mid_gain_db": 0.0, "high_gain_db": 0.0}
    if family == "drums":
        low = max(-1.0, min(2.0, (punch - 0.5) * 1.8))
        mid = max(-1.0, min(1.4, (punch - 0.5) * 0.9))
        if abs(low) > 0.05 or abs(mid) > 0.05:
            return {"low_gain_db": low, "low_freq": 110.0,
                    "mid_gain_db": mid, "mid_freq": 2200.0, "mid_q": 0.8,
                    "high_gain_db": 0.0}
    return None
