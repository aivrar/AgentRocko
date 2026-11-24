"""Recipe — the declarative description of one genre/style.

A Recipe is pure data: form template, harmony pool, pattern pools per role,
voice instances + params per role, FX bus chains, FX sends per role,
humanization knobs, tempo range, key bias. The engine
``audiogen.synth.engine.render_recipe_numpy`` reads this dict and produces
audio.

Adding a new genre = adding a new ``Recipe`` instance and registering it
in ``RECIPES`` + flipping the style on in ``USE_NEW_ENGINE``. No new
synthesis code unless the genre needs a Voice/Effect that doesn't exist yet.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Recipe:
    """A declarative genre recipe.

    Required fields: ``id``, ``name``. Everything else has sensible defaults
    so a minimal recipe is small.

    ``voices`` keys correspond to AbstractEvent ``role`` strings. The engine
    looks up ``recipe.voices[event.role]`` first, then falls back to the role
    family (``'drums.kick'`` → ``'drums'``). Events with no matching voice
    are silently dropped.

    ``fx_buses`` is a dict of ``{bus_name: Effect | Chain}``. ``fx_sends`` is
    ``{role_family: {bus_name: amount}}`` — which roles send how much into
    each bus.
    """
    id: str
    name: str
    backend: str = "numpy"            # 'numpy' | 'fluidsynth' | 'sfx'
    kind: str = "music"               # 'music' | 'sfx'
    description: str = ""

    # ── Composer config ────────────────────────────────────────────
    form_template: str = "intro_vcvc_out"
    harmony: dict = field(default_factory=dict)
    """``{scale, progression_pool: [(prog_id, weight), ...],
       chord_quality_bias: {quality: weight}, modulation_chance: float}``"""

    drums_pool:  list[tuple[str, float]] = field(default_factory=list)
    bass_pool:   list[tuple[str, float]] = field(default_factory=list)
    melody_pool: list[tuple[str, float]] = field(default_factory=list)
    pad_pool:    list[tuple[str, float]] = field(default_factory=list)
    """Pad-role pattern pool. The melody pattern functions are reused but
    their emitted events get re-tagged ``role='pad'`` so the engine routes
    them to the recipe's pad voice. Empty = no pad layer."""
    fills_pool:  list[tuple[str, float]] = field(default_factory=lambda: [
        ("fill_buildup", 1.0), ("fill_snareroll", 1.0),
    ])
    """Drum-fill pool used on the last bar of any section that's followed
    by a different-kind section (verse→chorus, etc.). Default fills work
    for most recipes; override (e.g. empty list) to disable fills."""
    motif_strategy: str | None = None

    # ── Humanization ───────────────────────────────────────────────
    swing_ratio: float = 0.5            # 0.5=straight, 0.66=triplet, 0.75=heavy
    velocity_jitter: float = 4.0        # std-dev in MIDI velocity points
    timing_jitter_beats: float = 0.005  # std-dev in beats

    # ── Engine: voices + FX routing ────────────────────────────────
    voices: dict[str, tuple[Any, dict]] = field(default_factory=dict)
    """role → (Voice instance, params dict). The engine calls
       ``voice.render(freq, n, sr, params, rng)`` for each event."""

    voice_fx: dict[str, Any] = field(default_factory=dict)
    """role → Effect | Chain — applied as an INSERT to the voice's output
       (between voice render and Bus.add). For dry colouration like
       bitcrush on a chiptune lead, saturation on a sub bass, etc.
       Use ``fx_sends`` for parallel/wet sends."""

    fx_buses: dict[str, Any] = field(default_factory=dict)
    """bus_name → Effect | Chain instance. The bus is fed by per-role sends."""

    fx_sends: dict[str, dict[str, float]] = field(default_factory=dict)
    """role_family → {bus_name: send_amount in 0..1}"""

    role_gains_db: dict[str, float] = field(default_factory=dict)
    """Optional recipe-specific pre-master role trims in dB.

       Keys can be exact roles (``"drums.kick"``), role families
       (``"bass"``, ``"lead"``, ``"pad"``, ``"drums"``), or ``"drums.*"``.
       Generator finish controls are applied after these trims.
    """

    # ── Section-handling overrides ────────────────────────────────
    always_active_roles: frozenset[str] = field(default_factory=frozenset)
    """Roles in this set are played in EVERY section regardless of the
       section's instrumentation_subset. Used for drone-/ambient-style
       recipes whose only voice (e.g. a sustained pad) should play through
       intro/verse/chorus/outro identically."""

    # ── MIDI-backend extras ───────────────────────────────────────
    drum_kit_name: str | None = None
    """For ``backend='fluidsynth'`` recipes: select a GM drum kit. One of
       'standard', 'room', 'power', 'electronic', 'tr808', 'jazz', 'brush',
       'orchestra'. ``None`` uses the default (standard kit)."""

    preferred_soundfont: str | None = None
    """For ``backend='fluidsynth'`` recipes: the EXTRA_SOUNDFONTS key (or
       literal filename) of a SoundFont that better matches this genre.
       e.g. ``'general_user_gs'`` for higher-fidelity acoustic instruments
       on jazz/folk recipes, or ``'sonatina_orchestral'`` for cinematic
       string ensembles. Falls back to the default SF (with a log warning)
       if the requested SF isn't installed."""

    # ── Defaults / metadata ────────────────────────────────────────
    tempo_range: tuple[float, float] = (90.0, 120.0)
    key_bias: list[str] = field(default_factory=lambda: ["C"])
    has_drums: bool = True


# ── Registry — populated by recipe modules at import time ───────────
RECIPES: dict[str, Recipe] = {}

# Style IDs registered for recipe-engine dispatch. The set is retained as a
# compatibility facade for callers that still inspect the former migration
# switch; every current recipe registers itself here.
USE_NEW_ENGINE: set[str] = set()


def to_legacy_style(recipe: Recipe) -> dict:
    """Project a Recipe to the legacy ``STYLES[id]`` dict shape so the
    frontend dropdown keeps working without changes.

    ``default_tempo`` becomes the midpoint of ``tempo_range``;
    ``default_key`` becomes the first entry in ``key_bias``.
    """
    tempo_lo, tempo_hi = recipe.tempo_range
    out = {
        "id": recipe.id,
        "name": recipe.name,
        "backend": recipe.backend,
        "default_key": recipe.key_bias[0] if recipe.key_bias else "C",
        "default_tempo": int(round((tempo_lo + tempo_hi) / 2.0)),
        "has_drums": recipe.has_drums,
        "description": recipe.description,
    }
    if recipe.kind != "music":
        out["kind"] = recipe.kind
    return out
