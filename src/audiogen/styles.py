"""Public compatibility view of the recipe-backed generation catalog.

Recipe modules are authoritative. ``audiogen.recipes`` projects every loaded
recipe into this dictionary so the established frontend/API shape remains
stable while generation and metadata share one source of truth. Frontend
grouping continues to use the stable ``backend`` field.
"""
from __future__ import annotations


# ── Style catalog ───────────────────────────────────────────────────
# Each entry: id, name, backend ('numpy'|'fluidsynth'), default_key,
# default_tempo, has_drums, description, gm_programs (FluidSynth only).
STYLES: dict[str, dict] = {
    # ── NumPy backend ────────────────────────────────────────────
    "cinematic_ambient": {
        "id": "cinematic_ambient",
        "name": "Cinematic ambient",
        "backend": "numpy",
        "default_key": "C", "default_tempo": 60, "has_drums": False,
        "description": "Slow detuned saw stack with a low-pass filter sweep.",
    },
    "synthwave": {
        "id": "synthwave",
        "name": "Synthwave 80s",
        "backend": "numpy",
        "default_key": "Am", "default_tempo": 110, "has_drums": True,
        "description": "Analog bass + gated reverb drums + lead arpeggio.",
    },
    "dark_trailer": {
        "id": "dark_trailer",
        "name": "Dark trailer",
        "backend": "numpy",
        "default_key": "C", "default_tempo": 90, "has_drums": True,
        "description": "Sub drone with impact hits and a riser.",
    },
    "drone": {
        "id": "drone",
        "name": "Drone",
        "backend": "numpy",
        "default_key": "D", "default_tempo": 0, "has_drums": False,
        "description": "Pure tonal drone with slow harmonic shifts.",
    },
    "chiptune": {
        "id": "chiptune",
        "name": "Chiptune",
        "backend": "numpy",
        "default_key": "C", "default_tempo": 130, "has_drums": True,
        "description": "8-bit square waves with a simple melody.",
    },
    # ── FluidSynth backend ───────────────────────────────────────
    "solo_piano_sad": {
        "id": "solo_piano_sad",
        "name": "Solo piano — sad",
        "backend": "fluidsynth",
        "default_key": "Am", "default_tempo": 60, "has_drums": False,
        "description": "Slow piano arpeggios in a minor key.",
        "programs": {"piano": 0},
    },
    "solo_piano_upbeat": {
        "id": "solo_piano_upbeat",
        "name": "Solo piano — upbeat",
        "backend": "fluidsynth",
        "default_key": "C", "default_tempo": 100, "has_drums": False,
        "description": "Bright piano chord progression with melody.",
        "programs": {"piano": 0},
    },
    "lofi_chillhop": {
        "id": "lofi_chillhop",
        "name": "Lo-fi chillhop",
        "backend": "fluidsynth",
        "default_key": "Em", "default_tempo": 75, "has_drums": True,
        "description": "Rhodes electric piano with soft drums and jazz chords.",
        "programs": {"keys": 4, "bass": 32},
    },
    "jazz_lounge": {
        "id": "jazz_lounge",
        "name": "Jazz lounge",
        "backend": "fluidsynth",
        "default_key": "F", "default_tempo": 110, "has_drums": True,
        "description": "Walking acoustic bass + brushed drums + jazz piano.",
        "programs": {"piano": 0, "bass": 32},
    },
    "acoustic_folk": {
        "id": "acoustic_folk",
        "name": "Acoustic folk",
        "backend": "fluidsynth",
        "default_key": "G", "default_tempo": 90, "has_drums": False,
        "description": "Fingerpicked steel-string guitar.",
        "programs": {"guitar": 25},
    },
    "cinematic_orchestral": {
        "id": "cinematic_orchestral",
        "name": "Cinematic orchestral",
        "backend": "fluidsynth",
        "default_key": "Dm", "default_tempo": 80, "has_drums": True,
        "description": "String ensemble with horns and timpani.",
        "programs": {"strings": 48, "horns": 56, "timpani": 47},
    },
    "bossa_nova": {
        "id": "bossa_nova",
        "name": "Bossa nova",
        "backend": "fluidsynth",
        "default_key": "F", "default_tempo": 130, "has_drums": True,
        "description": "Nylon guitar + soft bass + brushed drums.",
        "programs": {"guitar": 24, "bass": 32},
    },
}


def list_styles(*, include_unavailable: bool = False) -> list[dict]:
    """Frontend-friendly style list.

    By default this returns only styles that can be generated now. Optional
    backends, such as FluidSynth/SoundFont on Windows, remain available to
    diagnostics with ``include_unavailable=True`` without making the main UI
    look incomplete.
    """
    try:
        from audiogen.setup.status import setup_status
        status = setup_status()
    except Exception:
        status = {}

    numpy_ready = bool(status.get("numpy_ready", status.get("numpy")))
    fluidsynth_ready = bool(status.get("fluidsynth_ready"))
    out = []
    for s in STYLES.values():
        item = {k: v for k, v in s.items() if k not in {"programs"}}
        backend = str(item.get("backend") or "")
        if backend == "numpy":
            item["available"] = numpy_ready
            if not numpy_ready:
                item["unavailable_reason"] = "NumPy/SciPy audio backend is not ready"
        elif backend == "fluidsynth":
            item["available"] = fluidsynth_ready
            if not fluidsynth_ready:
                item["unavailable_reason"] = "FluidSynth/SoundFont backend is optional and not ready"
        else:
            item["available"] = False
            item["unavailable_reason"] = f"Unknown audio backend: {backend or 'missing'}"
        if item.get("available") is not False or include_unavailable:
            out.append(item)
    return out
