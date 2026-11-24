"""SFX-style recipes — kind='sfx'.

Routed through ``render_recipe_sfx`` (a thin path that bypasses composer /
patterns) since they don't need musical structure. Each is a single voice +
optional FX chain.
"""
from __future__ import annotations

from . import riser           # noqa: F401
from . import impact          # noqa: F401
from . import whoosh          # noqa: F401
from . import ambient_rain    # noqa: F401
from . import ambient_wind    # noqa: F401
from . import vinyl_crackle   # noqa: F401
from . import drone_sub       # noqa: F401
