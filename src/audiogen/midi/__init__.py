"""audiogen.midi — MIDI composition + FluidSynth rendering.

  - ``engine.render_recipe_midi`` translates ``AbstractEvent``s from the
    composer layer into a MIDI byte stream (one track per role + drums on
    channel 9, GM program-change per recipe.voices entry).
  - Rendering those bytes to audio is done by AR's native FluidSynth
    renderer (``agent_rocko.vme_fluidsynth``), not by this package.
"""
from __future__ import annotations
