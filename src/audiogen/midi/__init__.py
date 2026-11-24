"""audiogen.midi — MIDI composition + FluidSynth rendering.

  - ``engine.render_recipe_midi`` translates ``AbstractEvent``s from the
    composer layer into a MIDI byte stream (one track per role + drums on
    channel 9, GM program-change per recipe.voices entry).
  - ``render._render_midi_to_wav`` shells out to FluidSynth + ffmpeg to
    turn those bytes into a stereo WAV at the exact requested duration.
"""
from __future__ import annotations
