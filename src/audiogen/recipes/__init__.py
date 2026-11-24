"""audiogen.recipes — declarative genre recipes.

Importing this package loads every per-genre recipe, which in turn
registers itself into ``audiogen.recipes.base.RECIPES`` and
``USE_NEW_ENGINE``. The dispatcher reads those at generate-time. After
all recipes are loaded, any recipe whose ID is not yet in the legacy
``audiogen.styles.STYLES`` dict is auto-injected via ``to_legacy_style()``.
The frontend dropdown receives ready styles from ``GET /api/audio/styles``;
diagnostics can request the full catalog with ``include_unavailable=1``.
"""
from __future__ import annotations

from .base import Recipe, RECIPES, USE_NEW_ENGINE, to_legacy_style  # noqa: F401

# Trigger registration — each subpackage is responsible for loading every
# recipe it contains.
from . import numpy as _numpy   # noqa: F401  (subpackage import for side effects)
from . import midi as _midi     # noqa: F401
from . import sfx as _sfx       # noqa: F401

# Recipes are the single source of truth for style metadata (audit M24).
# Project EVERY recipe into STYLES, OVERWRITING any hand-written legacy entry,
# so editing a recipe's tempo_range / key_bias actually changes the dropdown
# AND the render default (public._generate_impl reads spec["default_tempo"]/
# ["default_key"]) instead of being silently shadowed by a stale duplicate.
# Legacy-only STYLES entries (no matching recipe) are left untouched.
from audiogen.styles import STYLES   # noqa: E402
for _rid, _r in RECIPES.items():
    STYLES[_rid] = to_legacy_style(_r)
