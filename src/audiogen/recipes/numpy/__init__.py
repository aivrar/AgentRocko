"""NumPy-backed genre recipes.

Each module builds a Recipe and registers it into ``RECIPES`` +
``USE_NEW_ENGINE`` at import time. New genres are added by creating a new
file and importing it here.
"""
from __future__ import annotations

# Foundational recipe
from . import synthwave            # noqa: F401

# Recipe-engine equivalents of the original NumPy styles
from . import chiptune             # noqa: F401
from . import drone                # noqa: F401
from . import cinematic_ambient    # noqa: F401
from . import dark_trailer         # noqa: F401

# Additional genres using the same engine contract
from . import trap                 # noqa: F401
from . import lo_fi_house          # noqa: F401
from . import ambient_evolving     # noqa: F401
from . import dreamy_pad           # noqa: F401
from . import tense_pulse          # noqa: F401

# Electronic / dance spread — added when the user asked for techno + every genre
from . import techno               # noqa: F401
from . import deep_house           # noqa: F401
from . import dnb                  # noqa: F401
from . import dubstep              # noqa: F401
from . import acid                 # noqa: F401
from . import industrial           # noqa: F401
from . import thumpr_symbolic      # noqa: F401
