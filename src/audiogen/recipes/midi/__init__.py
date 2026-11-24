"""MIDI/FluidSynth-backed genre recipes.

Each module builds a Recipe with ``backend='fluidsynth'`` and registers it.
The MIDI engine renders these via ``audiogen.midi.engine.render_recipe_midi``
which emits MIDI bytes that the FluidSynth subprocess (with the default
GM SoundFont) turns into audio.

The catalog includes the original MIDI styles plus acoustic, world, cinematic,
blues, gospel, classical, samba, reggae, flamenco, and Celtic recipes.
"""
from __future__ import annotations

# Recipe-engine equivalents of the original MIDI styles
from . import solo_piano_sad         # noqa: F401
from . import solo_piano_upbeat      # noqa: F401
from . import lofi_chillhop          # noqa: F401
from . import jazz_lounge            # noqa: F401
from . import acoustic_folk          # noqa: F401
from . import cinematic_orchestral   # noqa: F401
from . import bossa_nova             # noqa: F401

# Additional acoustic, world, and cinematic recipes
from . import blues_walking          # noqa: F401
from . import gospel_uplifting       # noqa: F401
from . import classical_solo_piano   # noqa: F401
from . import samba                  # noqa: F401
from . import reggae                 # noqa: F401
from . import flamenco               # noqa: F401
from . import celtic_folk            # noqa: F401
from . import trailer_epic           # noqa: F401
