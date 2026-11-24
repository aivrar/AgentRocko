"""Voice ABC — the contract every synthesis voice satisfies."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping


class Voice(ABC):
    """Abstract synthesis voice.

    ``kind`` is one of ``"tonal"`` (responds to pitch via ``freq``),
    ``"perc"`` (drum-style; ``freq`` typically ignored), or ``"sfx"``
    (texture / ambient; ``freq`` may be reinterpreted as e.g. center
    frequency of a sweep).

    ``params_schema`` is a dict of {name: default} documenting which keys
    ``params`` may carry. Voices ignore unknown keys; missing keys fall back
    to defaults. This intentionally stays informal (no validation) — recipes
    are trusted internal callers.
    """
    kind: str = "tonal"
    params_schema: Mapping[str, Any] = {}

    @abstractmethod
    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        """Render ``n`` samples at sample rate ``sr``. Returns a 1-D float32
        numpy array shaped ``(n,)``. Output should be roughly in [-1, +1] but
        the Bus / MasterBus limiter will clamp anyway.

        ``rng`` is a ``numpy.random.Generator``; voices that need noise
        sources should consume it (so the same seed → byte-identical output).
        ``rng`` may be ``None`` for deterministic voices.
        """
        ...
