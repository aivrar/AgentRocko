"""audiogen.patterns — drum/bass/melody pattern library.

A Pattern is a callable that, given context (HarmonyContext, current Chord,
current Section, bar index, swing/density/humanize knobs, and an rng),
emits ``list[AbstractEvent]`` for one bar.

Patterns are registered into ``PATTERNS[role][name]`` via the ``@register``
decorator so recipes can pick them by name. The role is one of:
``"drums"`` / ``"bass"`` / ``"melody"``.

Patterns never touch NumPy or Mido; they emit ``AbstractEvent`` records
exclusively. The NumPy and MIDI engines translate those records.
"""
from __future__ import annotations

from typing import Callable, Protocol


class Pattern(Protocol):
    """Callable contract every pattern satisfies."""
    def __call__(self, ctx, chord, section, bar_index: int,
                 *, swing_ratio: float, density: float,
                 humanize: dict, rng) -> list:
        ...


# Registry: PATTERNS[role][pattern_name] = callable
PATTERNS: dict[str, dict[str, Pattern]] = {
    "drums":  {},
    "bass":   {},
    "melody": {},
}


def register(role: str, name: str):
    """Decorator: register a pattern function under ``PATTERNS[role][name]``.

    Usage::
        @register("drums", "four_on_floor")
        def four_on_floor(ctx, chord, section, bar_index, *, swing_ratio,
                          density, humanize, rng) -> list[AbstractEvent]:
            ...
    """
    def _wrap(fn: Callable) -> Callable:
        PATTERNS.setdefault(role, {})[name] = fn
        return fn
    return _wrap


# Side-effectful: importing the package triggers registration of each
# pattern. The submodules add to PATTERNS via @register at import time.
from . import drums  # noqa: F401,E402
from . import bass   # noqa: F401,E402
from . import melody # noqa: F401,E402
from . import thumpr # noqa: F401,E402
