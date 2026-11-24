"""Lightweight Thumpr symbolic music data.

This module intentionally ports only the small symbolic layer from Thumpr:
genre metadata, the bundled JSON step model, and tiny deterministic DNA
helpers. It does not import or depend on Thumpr's .NET runtime.
"""
from __future__ import annotations

import json
import re
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any


DATA_PATH = Path(__file__).resolve().parent / "data" / "thumpr-local-symbolic-model.json"
STYLE_PREFIX = "thumpr_"
MODEL_MAX_VERSION = 2

# The Thumpr source model carries both "afro" and "afrobeat" entries with the
# same musical shape. Keep the clearer catalog entry and skip the duplicate.
SKIP_GENRES = {"afro"}


GENRE_META: dict[str, dict[str, Any]] = {
    "hip-hop":   {"name": "Hip-Hop", "bpm": 92,  "swing": 0.16, "minor": True},
    "house":     {"name": "House", "bpm": 124, "swing": 0.02, "minor": False},
    "techno":    {"name": "Techno", "bpm": 132, "swing": 0.00, "minor": True},
    "rock":      {"name": "Rock", "bpm": 120, "swing": 0.00, "minor": False},
    "metal":     {"name": "Metal", "bpm": 150, "swing": 0.00, "minor": True},
    "lo-fi":     {"name": "Lo-Fi", "bpm": 82,  "swing": 0.22, "minor": True},
    "trap":      {"name": "Trap", "bpm": 140, "swing": 0.06, "minor": True},
    "dnb":       {"name": "Drum & Bass", "bpm": 174, "swing": 0.00, "minor": True},
    "funk":      {"name": "Funk", "bpm": 104, "swing": 0.12, "minor": False},
    "reggaeton": {"name": "Reggaeton", "bpm": 95, "swing": 0.00, "minor": True},
    "afrobeat":  {"name": "Afrobeat", "bpm": 108, "swing": 0.10, "minor": False},
    "jazz":      {"name": "Jazz", "bpm": 130, "swing": 0.50, "minor": True},
    "ambient":   {"name": "Ambient", "bpm": 70, "swing": 0.00, "minor": True},
}


GENRE_TAGS: dict[str, frozenset[str]] = {
    "hip-hop": frozenset({"electronic", "minor", "moderate", "warm", "hiphop", "rhythmic", "swung"}),
    "house": frozenset({"electronic", "major", "driving", "bright", "house", "rhythmic"}),
    "techno": frozenset({"electronic", "minor", "intense", "driving", "dark", "techno", "rhythmic"}),
    "rock": frozenset({"acoustic", "major", "driving", "bright", "rock", "rhythmic"}),
    "metal": frozenset({"acoustic", "minor", "intense", "dark", "metal", "rhythmic"}),
    "lo-fi": frozenset({"electronic", "minor", "calm", "warm", "lo-fi", "chill", "swung"}),
    "trap": frozenset({"electronic", "minor", "moderate", "dark", "trap", "hiphop", "rhythmic"}),
    "dnb": frozenset({"electronic", "minor", "intense", "driving", "dnb", "rhythmic"}),
    "funk": frozenset({"acoustic", "major", "driving", "warm", "funk", "rhythmic", "swung"}),
    "reggaeton": frozenset({"world", "minor", "moderate", "warm", "reggaeton", "rhythmic"}),
    "afrobeat": frozenset({"world", "major", "moderate", "warm", "afrobeat", "rhythmic"}),
    "jazz": frozenset({"jazz", "minor", "moderate", "warm", "modal", "swung"}),
    "ambient": frozenset({"ambient", "minor", "calm", "atmospheric", "warm"}),
}


_MAJOR_QUALITIES = ("maj", "min", "min", "maj", "maj", "min", "dim")
_MINOR_QUALITIES = ("min", "dim", "maj", "min", "min", "maj", "maj")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower())
    return slug.strip("_") or "style"


def style_id_for_genre(genre: str) -> str:
    return f"{STYLE_PREFIX}{slugify(genre)}"


def genre_for_style_id(style_id: str) -> str | None:
    style_id = str(style_id or "").strip().lower()
    if not style_id.startswith(STYLE_PREFIX):
        return None
    for genre, _model in iter_genres():
        if style_id_for_genre(genre) == style_id:
            return genre
    return None


def is_thumpr_style(style_id: str) -> bool:
    return genre_for_style_id(style_id) is not None


@lru_cache(maxsize=1)
def load_model() -> dict[str, Any]:
    try:
        model = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        raise RuntimeError(f"could not load Thumpr symbolic model: {e}") from e
    if not isinstance(model, dict):
        raise RuntimeError("Thumpr symbolic model must be a JSON object")
    version = int(model.get("version") or 0)
    if version > MODEL_MAX_VERSION:
        raise RuntimeError(
            f"Thumpr symbolic model version {version} is newer than supported {MODEL_MAX_VERSION}"
        )
    genres = model.get("genres")
    if not isinstance(genres, dict) or not genres:
        raise RuntimeError("Thumpr symbolic model has no genres")
    return model


def iter_genres() -> list[tuple[str, dict[str, Any]]]:
    genres = load_model().get("genres", {})
    out: list[tuple[str, dict[str, Any]]] = []
    for genre, spec in genres.items():
        if str(genre).lower() in SKIP_GENRES or not isinstance(spec, dict):
            continue
        out.append((str(genre), spec))
    out.sort(key=lambda item: style_id_for_genre(item[0]))
    return out


def get_genre_model(genre: str) -> dict[str, Any]:
    genres = load_model().get("genres", {})
    spec = genres.get(genre)
    if not isinstance(spec, dict):
        raise KeyError(f"unknown Thumpr genre: {genre}")
    return spec


def genre_display_name(genre: str) -> str:
    return str(GENRE_META.get(genre, {}).get("name") or genre.replace("-", " ").title())


def genre_default_bpm(genre: str) -> int:
    return int(GENRE_META.get(genre, {}).get("bpm") or 96)


def genre_swing_ratio(genre: str) -> float:
    # Thumpr's source swing is 0=straight, 0.5=jazz-ish. This app's humanizer
    # uses 0.5=straight, 0.66=triplet. Keep the port musical but restrained.
    raw = float(GENRE_META.get(genre, {}).get("swing") or 0.0)
    return max(0.5, min(0.72, 0.5 + raw * 0.32))


def genre_prefers_minor(genre: str, spec: dict[str, Any] | None = None) -> bool:
    if spec is not None and "preferMinor" in spec:
        return bool(spec.get("preferMinor"))
    return bool(GENRE_META.get(genre, {}).get("minor", True))


def progression_id_for_genre(genre: str) -> str:
    return f"{style_id_for_genre(genre)}_prog"


def progression_for_genre(genre: str, spec: dict[str, Any]) -> list[tuple[int, str]]:
    degrees = spec.get("chords")
    if not isinstance(degrees, list) or not degrees:
        degrees = [0, 5, 3, 4]
    qualities = _MINOR_QUALITIES if genre_prefers_minor(genre, spec) else _MAJOR_QUALITIES
    out: list[tuple[int, str]] = []
    for raw_degree in degrees[:16]:
        try:
            degree0 = int(raw_degree)
        except (TypeError, ValueError):
            degree0 = 0
        wrapped = degree0 % 7
        out.append((wrapped + 1, qualities[wrapped]))
    return out or [(1, "min" if genre_prefers_minor(genre, spec) else "maj")]


def key_bias_for_genre(genre: str, spec: dict[str, Any]) -> list[str]:
    if genre_prefers_minor(genre, spec):
        return ["Am", "Em", "Dm", "Bm", "F#m"]
    return ["C", "G", "F", "D", "A"]


def tempo_range_for_genre(genre: str) -> tuple[float, float]:
    bpm = genre_default_bpm(genre)
    spread = max(6, int(round(bpm * 0.08)))
    return (float(max(40, bpm - spread)), float(min(220, bpm + spread)))


def thumpr_style_tags() -> dict[str, frozenset[str]]:
    out: dict[str, frozenset[str]] = {}
    for genre, _spec in iter_genres():
        tags = set(GENRE_TAGS.get(genre, frozenset()))
        tags.update({"thumpr", slugify(genre)})
        out[style_id_for_genre(genre)] = frozenset(tags)
    return out


def encode_dna(style_id: str, *, seed: int, tempo: float | None = None,
               key: str | None = None) -> str:
    """Return a compact deterministic Thumpr-style identity string."""
    genre = genre_for_style_id(style_id) or style_id
    code = re.sub(r"[^A-Z]", "", genre_display_name(genre).upper())[:3].ljust(3, "X")
    seed_i = int(seed) & 0xFFFFFFFF
    bpm = int(round(float(tempo or genre_default_bpm(genre))))
    key_s = (key or ("Am" if genre_prefers_minor(genre) else "C")).strip() or "C"
    payload = f"{style_id}:{seed_i}:{bpm}:{key_s}".encode("utf-8", errors="replace")
    mutation = zlib.crc32(payload) & 0xFFFF
    return f"thumpr:{code}-{seed_i % 1000:03d}-{mutation:04x}:{bpm}:{key_s}"
