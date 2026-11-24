"""Song form — sections + arrangement templates.

The big load-bearing idea here: today every renderer in the codebase does
``for bar in range(bars): chord = prog[bar % len(prog)]``, which makes a 60 s
track sound like a 4-bar loop repeated 7 times. ``Form.build()`` replaces
that with a real intro/verse/chorus/bridge/outro arrangement where:

  - each section gets its own bar count and density
  - sections drop voices in/out (intro = pad-only; chorus = +drums+lead)
  - fills get inserted at section boundaries
  - the chorus reuses the verse motif but transposed/augmented

Recipe rendering builds a Form for each track and uses its sections to drive
instrumentation, density, dynamics, fills, harmony, and motif variation.
"""
from __future__ import annotations

from dataclasses import dataclass, field


# ── Per-section defaults keyed by section kind ──────────────────────
DENSITY_BY_KIND = {
    "intro":     0.30,
    "verse":     0.60,
    "chorus":    0.85,
    "bridge":    0.65,
    "breakdown": 0.35,
    "outro":     0.35,
}
DYNAMICS_BY_KIND = {
    "intro":     "mp",
    "verse":     "mf",
    "chorus":    "ff",
    "bridge":    "mf",
    "breakdown": "mp",
    "outro":     "mp",
}

# Velocity multiplier per dynamics tag — patterns multiply their base velocity
# by this so a chorus actually hits harder than an intro.
DYNAMICS_VELOCITY_MULT = {
    "pp": 0.45, "p":  0.60, "mp": 0.78, "mf": 0.92,
    "f":  1.05, "ff": 1.18, "fff": 1.30,
}

# Roles that section kinds typically include. The recipe overrides this with
# its own roles where needed (e.g. solo_piano styles only have keys+bass).
INSTRUMENTATION_BY_KIND = {
    # Intro/outro include 'lead' as a fallback so any recipe with at least
    # a lead voice produces a sparse but non-silent intro/outro. Recipes
    # with pad/keys voices fill in the wash; those without (e.g. synthwave
    # v1) just play the lead arp solo.
    "intro":     frozenset({"pad", "keys", "lead"}),
    "verse":     frozenset({"keys", "bass", "drums"}),
    "chorus":    frozenset({"keys", "bass", "drums", "lead"}),
    "bridge":    frozenset({"keys", "bass", "drums", "pad"}),
    "breakdown": frozenset({"drums", "bass"}),
    "outro":     frozenset({"keys", "pad", "lead"}),
}


# ── Section ─────────────────────────────────────────────────────────
@dataclass
class Section:
    """One arrangement section.

    ``density`` (0..1) modulates pattern subdivision counts (more = busier
    hat, more melody notes per bar). ``dynamics`` ('pp'..'ff') maps to a
    velocity scale factor in the engine. ``instrumentation_subset`` is the
    set of role names from the recipe that play in this section.
    """
    kind: str                               # 'intro' | 'verse' | 'chorus' |
                                            # 'bridge' | 'breakdown' | 'outro'
    bars: int
    density: float = 0.6
    dynamics: str = "mf"
    instrumentation_subset: frozenset[str] = field(default_factory=frozenset)
    progression_id: str | None = None       # None = inherit from recipe pool
    key_offset_semitones: int = 0           # for modulation (typically bridge)

    @classmethod
    def for_kind(cls, kind: str, bars: int, **overrides) -> "Section":
        """Build a Section with the conventional defaults for its kind."""
        return cls(
            kind=kind,
            bars=bars,
            density=overrides.get("density", DENSITY_BY_KIND.get(kind, 0.6)),
            dynamics=overrides.get("dynamics", DYNAMICS_BY_KIND.get(kind, "mf")),
            instrumentation_subset=overrides.get(
                "instrumentation_subset",
                INSTRUMENTATION_BY_KIND.get(kind, frozenset()),
            ),
            progression_id=overrides.get("progression_id"),
            key_offset_semitones=overrides.get("key_offset_semitones", 0),
        )


# ── Form templates — list of (kind, weight) ─────────────────────────
# Weights are relative; ``Form.build()`` allocates the target bar count
# proportionally.
FORM_TEMPLATES: dict[str, list[tuple[str, float]]] = {
    # AABA — the standard 32-bar pop form
    "aaba":           [("verse", 1), ("verse", 1), ("bridge", 1), ("verse", 1)],
    # Pop / EDM intro-verse-chorus-verse-chorus-outro
    "intro_vcvc_out": [("intro", 0.5), ("verse", 1), ("chorus", 1.5),
                       ("verse", 1), ("chorus", 1.5), ("outro", 0.5)],
    # Build / drop — useful for trailers and trap
    "build_release": [("intro", 1), ("verse", 1), ("breakdown", 0.5), ("chorus", 2)],
    # One section, repeated — the legacy behaviour, here as a fallback
    "one_shot":      [("verse", 1)],
    # Slowly evolving — for ambient and drone
    "ambient_evolve": [("intro", 1), ("verse", 1.5), ("bridge", 1), ("outro", 1)],
    # ABAB with a short bridge tag
    "abab_bridge":   [("verse", 1), ("chorus", 1), ("verse", 1),
                      ("chorus", 1), ("bridge", 0.5)],
}


@dataclass
class Form:
    sections: list[Section]
    total_bars: int

    @classmethod
    def build(cls, template: str, target_bars: int) -> "Form":
        """Pick a template and stretch its section bar counts so they sum to
        exactly ``target_bars`` while keeping the relative proportions."""
        target_bars = max(1, int(target_bars))
        recipe = FORM_TEMPLATES.get(template)
        if recipe is None:
            recipe = FORM_TEMPLATES["one_shot"]
        # Every section needs at least one bar; a very short piece keeps the
        # leading sections so the total still equals target_bars.
        recipe = recipe[:target_bars]
        total_weight = sum(w for _, w in recipe) or 1.0

        sections: list[Section] = []
        allocated = 0
        for i, (kind, w) in enumerate(recipe):
            if i == len(recipe) - 1:
                bars = max(1, target_bars - allocated)
            else:
                bars = max(1, round(target_bars * w / total_weight))
            allocated += bars
            sections.append(Section.for_kind(kind, bars))

        # Correct any rounding drift so the total exactly matches target_bars.
        # The last section absorbs as much as it can; any remaining drift
        # gets distributed across other sections (largest first / smallest
        # first depending on sign), respecting the >= 1 bar minimum.
        def _total() -> int:
            return sum(s.bars for s in sections)

        drift = target_bars - _total()
        if drift != 0:
            # First, push drift onto the last section as far as possible.
            last = sections[-1]
            new_last = max(1, last.bars + drift)
            consumed = new_last - last.bars
            last.bars = new_last
            drift -= consumed

            # If drift still nonzero, distribute it. Negative drift → shrink
            # the largest sections first; positive drift → grow them.
            while drift != 0 and len(sections) > 1:
                if drift > 0:
                    target = max(sections, key=lambda s: s.bars)
                    target.bars += 1
                    drift -= 1
                else:
                    candidates = [s for s in sections if s.bars > 1]
                    if not candidates:
                        break
                    target = max(candidates, key=lambda s: s.bars)
                    target.bars -= 1
                    drift += 1

        return cls(sections=sections, total_bars=_total())

    def section_at_bar(self, bar_index: int) -> Section:
        """Which Section contains the given absolute bar index?"""
        cursor = 0
        for s in self.sections:
            if bar_index < cursor + s.bars:
                return s
            cursor += s.bars
        return self.sections[-1]
