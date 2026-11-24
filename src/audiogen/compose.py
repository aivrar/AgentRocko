"""Composer — backend-agnostic event generation.

Both engines (NumPy synthesis, MIDI/FluidSynth) call ``compose_events()``
to walk the recipe's form/harmony/patterns/motif/humanize layers and produce
a backend-agnostic ``list[AbstractEvent]`` plus the ``HarmonyContext`` and
``Form`` they were generated against.

The engines then translate the events into their respective primitives
(NumPy renders Voices into buffers; MIDI emits note_on/note_off pairs to
mido tracks).
"""
from __future__ import annotations

from .events import AbstractEvent
from .form import Form
from .harmony import build_harmony, HarmonyContext
from .humanize import humanize_events
from .motif import seed_motif
from .patterns import PATTERNS
from .theory import fit_bars


def _pick_weighted(rng, options: list, weights: list[float]):
    """Cumulative-sum weighted pick. Works with both numpy.random.Generator
    and Python random."""
    if not options:
        return None
    s = sum(weights) or 1.0
    norm = [w / s for w in weights]
    r = float(rng.random())
    cum = 0.0
    for opt, w in zip(options, norm):
        cum += w
        if r < cum:
            return opt
    return options[-1]


def _role_active(role: str, section, recipe) -> bool:
    """Whether to fire patterns for this role in this section."""
    if role in recipe.always_active_roles:
        return True
    return role in section.instrumentation_subset


def _section_pattern(section_picks: dict, role: str, section, pool,
                       rng) -> str | None:
    """Sticky weighted-pick: choose a pattern once per (section, role) and
    cache. Subsequent bars in the same section reuse the same pick so the
    section feels like one phrase instead of a random per-bar collage."""
    if not pool:
        return None
    key = (id(section), role)
    cached = section_picks.get(key)
    if cached is not None:
        return cached
    pname = _pick_weighted(
        rng,
        [p for p, _ in pool],
        [w for _, w in pool],
    )
    section_picks[key] = pname
    return pname


def _emit_one_bar(recipe, ctx: HarmonyContext, form: Form,
                   bar_idx: int, rng, section_picks: dict) -> list[AbstractEvent]:
    """Pick + run patterns for the section that contains this bar.

    ``section_picks`` is mutated to cache pattern selection per
    (section, role) so the same pattern plays across the whole section.
    """
    section = form.section_at_bar(bar_idx)
    chord = ctx.chords[bar_idx]
    out: list[AbstractEvent] = []

    # Track which section we're in so motif_with_variation reads THIS section's
    # motif variant. Use identity (`is`), not value-equality `.index()` — two
    # same-kind sections (e.g. the two choruses of intro_vcvc_out) with equal
    # bar counts compare EQUAL, so `.index()` returned the first one's variant
    # and the second chorus silently replayed it. (Audit M22)
    ctx.current_section_idx = next(
        (i for i, s in enumerate(form.sections) if s is section), 0)

    if recipe.drums_pool and _role_active("drums", section, recipe):
        pname = _section_pattern(section_picks, "drums", section,
                                  recipe.drums_pool, rng)
        # Section-boundary fill: if the next bar is in a different section
        # of a different kind, swap drums for a fill on this last bar.
        if _is_last_bar_of_section(form, section, bar_idx) and recipe.fills_pool:
            next_section = _next_section(form, section)
            if next_section is not None and next_section.kind != section.kind:
                fill_name = _pick_weighted(
                    rng,
                    [p for p, _ in recipe.fills_pool],
                    [w for _, w in recipe.fills_pool],
                )
                if fill_name and fill_name in PATTERNS["drums"]:
                    pname = fill_name
        fn = PATTERNS["drums"].get(pname) if pname else None
        if fn is not None:
            out.extend(fn(ctx, chord, section, bar_idx,
                           swing_ratio=recipe.swing_ratio,
                           density=section.density,
                           humanize={}, rng=rng))

    if recipe.bass_pool and _role_active("bass", section, recipe):
        pname = _section_pattern(section_picks, "bass", section,
                                  recipe.bass_pool, rng)
        fn = PATTERNS["bass"].get(pname) if pname else None
        if fn is not None:
            out.extend(fn(ctx, chord, section, bar_idx,
                           swing_ratio=recipe.swing_ratio,
                           density=section.density,
                           humanize={}, rng=rng))

    if recipe.melody_pool and _role_active("lead", section, recipe):
        pname = _section_pattern(section_picks, "lead", section,
                                  recipe.melody_pool, rng)
        fn = PATTERNS["melody"].get(pname) if pname else None
        if fn is not None:
            out.extend(fn(ctx, chord, section, bar_idx,
                           swing_ratio=recipe.swing_ratio,
                           density=section.density,
                           humanize={}, rng=rng))

    if recipe.pad_pool and _role_active("pad", section, recipe):
        pname = _section_pattern(section_picks, "pad", section,
                                  recipe.pad_pool, rng)
        fn = PATTERNS["melody"].get(pname) if pname else None
        if fn is not None:
            for ev in fn(ctx, chord, section, bar_idx,
                          swing_ratio=recipe.swing_ratio,
                          density=section.density,
                          humanize={}, rng=rng):
                # Re-tag the lead-emitting pattern's events as 'pad' so the
                # engine routes them to the recipe's pad voice.
                ev.role = "pad"
                out.append(ev)

    return out


def _is_last_bar_of_section(form: Form, section, bar_idx: int) -> bool:
    """True if bar_idx is the last bar of its section."""
    cursor = 0
    for s in form.sections:
        if s is section:
            return bar_idx == cursor + s.bars - 1
        cursor += s.bars
    return False


def _next_section(form: Form, section):
    """Return the section after ``section`` in the form, or None.

    Identity, not ``.index()``: equal same-kind sections compare equal.
    """
    for i, candidate in enumerate(form.sections):
        if candidate is section:
            return form.sections[i + 1] if i + 1 < len(form.sections) else None
    return None


def compose_events(recipe, dur: float, key_pc: int, mode: str,
                    tempo: float, seed: int):
    """Return ``(form, ctx, all_events, bpm)``. The bpm is what the engines
    use for tempo math (ticks-per-beat for MIDI, samples-per-beat for NumPy);
    ``fit_bars()`` adjusts it slightly so the bar count snaps to a clean
    integer that fills ``dur`` exactly.
    """
    import numpy as np

    if not tempo or tempo <= 0:
        tempo = sum(recipe.tempo_range) / 2.0
    bars, bpm = fit_bars(dur, tempo, beats_per_bar=4)

    form = Form.build(recipe.form_template, target_bars=bars)
    rng = np.random.default_rng(seed)
    ctx = build_harmony(form, recipe.harmony, key_pc, mode, bpm, seed, rng)

    # Stash the form's sections list on ctx so chord-aware patterns can
    # locate which section they're in without re-walking the form.
    ctx._form_sections = form.sections   # type: ignore[attr-defined]

    if recipe.motif_strategy:
        seed_m = seed_motif(recipe.motif_strategy, rng)
        ctx.motif = seed_m   # type: ignore[attr-defined]
        # Per-section motif variants — verse=original, chorus=transposed,
        # bridge=retrograde, outro=augmented, etc. The motif evolves
        # alongside the form rather than repeating identically.
        from .motif import vary_for_section
        ctx.section_motifs = {
            i: vary_for_section(seed_m, s.kind, rng)
            for i, s in enumerate(form.sections)
        }   # type: ignore[attr-defined]
    ctx.current_section_idx = 0   # type: ignore[attr-defined]

    section_picks: dict = {}
    all_events: list[AbstractEvent] = []
    for bar_idx in range(form.total_bars):
        all_events.extend(
            _emit_one_bar(recipe, ctx, form, bar_idx, rng, section_picks))

    humanize_events(
        all_events,
        swing_ratio=recipe.swing_ratio,
        velocity_jitter=recipe.velocity_jitter,
        timing_jitter_beats=recipe.timing_jitter_beats,
        rng=rng,
    )

    return form, ctx, all_events, bpm, rng
