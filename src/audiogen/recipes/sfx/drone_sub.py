"""Drone sub — low sustained tone for cinematic tension. SFX-flavored
companion to the music-engine ``drone`` recipe (which uses the composer
path with chord_sustain). This one bypasses harmony entirely for a
fixed-pitch loop."""
from __future__ import annotations

from audiogen.recipes.base import Recipe, RECIPES, USE_NEW_ENGINE
from audiogen.synth.effects.base import Chain
from audiogen.synth.effects.modulation import Tremolo
from audiogen.synth.effects.time import Chorus, ReverbFDN
from audiogen.synth.voices.sfx import DroneSfx


drone_sub = Recipe(
    id="drone_sub",
    name="Drone sub",
    backend="numpy",
    kind="sfx",
    description="Low fixed-pitch sub drone with shimmer + reverb wash. Tense / dread.",

    voices={
        "sfx": (DroneSfx(), {
            "intensity": 0.65,
            "partials": ((1.0, 1.0), (1.5, 0.5), (2.0, 0.4), (3.0, 0.2)),
            "shimmer_rate": 0.07,
            "shimmer_depth": 0.18,
        }),
    },
    fx_buses={
        "reverb": Chain(ReverbFDN(room_size=1.0, damping=0.50, mix=0.55)),
        "wash":   Chain(Chorus(rate_hz=0.18, depth_ms=8.0, mix=0.45),
                          Tremolo(rate_hz=0.22, depth=0.20)),
    },
    fx_sends={"sfx": {"reverb": 0.65, "wash": 0.45}},

    tempo_range=(60.0, 60.0),
    # key_bias becomes the drone's fundamental — DroneSfx maps it via
    # _midi_to_hz(57 + key_pc) inside render_recipe_sfx (so D = ~73 Hz,
    # F = ~87 Hz, etc.).
    key_bias=["D", "C", "F", "G", "A"],
    has_drums=False,
)


RECIPES[drone_sub.id] = drone_sub
USE_NEW_ENGINE.add(drone_sub.id)
