"""Effect ABC + Chain composer.

Effects support three layers of parameter resolution, in order of precedence:

  1. Per-call ``params`` passed into ``process(...)`` — wins over everything
     (used internally by Chain to forward shared params, and by tests).
  2. Per-instance overrides set via ``EffectClass(key=value, ...)`` — set at
     recipe-construction time. Recipes use this layer to tune specific
     instances (e.g. a brighter reverb for synthwave vs a darker one for
     ambient styles).
  3. Class-level ``params_schema`` defaults — the Effect's published defaults.

This three-layer system lets a Chain pass NO per-call params (so each effect
in the chain uses ITS OWN configured defaults instead of the chain-wide
shared params, which was the original — incorrect — behaviour).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping


class Effect(ABC):
    """Abstract effect base. See module docstring for the param-resolution
    contract.

    Subclasses MAY define ``__init__`` themselves; if so they should call
    ``super().__init__(**overrides)`` to record instance-level defaults
    (or use ``self._set_defaults(**overrides)`` directly).
    """
    name: str = "effect"
    params_schema: Mapping[str, Any] = {}

    def __init__(self, **overrides):
        # Snapshot class defaults + apply any constructor-supplied overrides.
        self._defaults: dict[str, Any] = dict(self.params_schema)
        self._defaults.update(overrides)

    def _resolved(self, params: Mapping[str, Any] | None) -> dict[str, Any]:
        """Per-call params win, then per-instance defaults, then class schema."""
        p = dict(self._defaults)
        if params:
            p.update(params)
        return p

    @abstractmethod
    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        """Return processed samples (same shape as ``x``)."""
        ...


class Chain(Effect):
    """Apply a sequence of effects in order. The chain itself has no
    params; each contained Effect uses its own per-instance defaults plus
    any ``params`` the caller threads through.
    """
    name = "chain"

    def __init__(self, *effects: Effect):
        super().__init__()
        self.effects = list(effects)

    def process(self, x, sr: int, params: Mapping[str, Any] | None = None):
        for fx in self.effects:
            x = fx.process(x, sr, params)
        return x
