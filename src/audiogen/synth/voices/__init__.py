"""audiogen.synth.voices — synthesis voice library.

A Voice is a callable that, given (freq, n_samples, sr, params, rng), returns
a mono float32 numpy array of length ``n_samples``. Recipes pick a Voice per
role (lead, bass, pad, keys, ...) and the engine drives each AbstractEvent
through its assigned voice.

The current library includes subtractive, FM, physical, pad/sine-stack/
wavetable, percussion, and whole-event SFX voices for riser, impact, whoosh,
rain, wind, vinyl crackle, and drone textures. Granular sample resynthesis is
not implemented and is an explicitly separate roadmap item.
"""
from __future__ import annotations
