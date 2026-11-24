"""AR-owned VME composer core, transferred from the tested VME donor.

This package intentionally exports the deterministic composer and render
engines only. Donor setup, bridge, storage, UI, and Windows lifecycle code are
not part of Agent Rocko's runtime boundary.
"""

from __future__ import annotations

from .finish import normalize_finish
from .midi.engine import render_recipe_midi
from .recipes import RECIPES, Recipe
from .styles import STYLES
from .synth.engine import render_recipe_numpy, render_recipe_sfx
from .synth.wav_io import _write_wav as write_wav
from .theory import parse_key


VME_AUDIO_DONOR_COMMIT = "189789d69f07392d7876077d41658c2a35747a5d"
VME_AUDIO_TRANSFER_TREE_SHA256 = (
    "10e889e5875c005f525a30a093a58b04c0f00754e90ffa2f21dc06f3cf8e9079"
)


__all__ = [
    "RECIPES",
    "STYLES",
    "Recipe",
    "VME_AUDIO_DONOR_COMMIT",
    "VME_AUDIO_TRANSFER_TREE_SHA256",
    "normalize_finish",
    "parse_key",
    "render_recipe_midi",
    "render_recipe_numpy",
    "render_recipe_sfx",
    "write_wav",
]
