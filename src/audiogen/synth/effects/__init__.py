"""audiogen.synth.effects — composable audio effects.

Each Effect implements ``process(samples, sr, params) -> samples``. Effects
work on either mono ``(n,)`` or stereo ``(n, 2)`` numpy arrays and return
the same shape. ``Chain`` applies multiple effects in series.
"""
from __future__ import annotations
