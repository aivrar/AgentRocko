"""FM synthesis voices.

Two-operator FM with a separate envelope on the modulator gives bell, EP,
brass, plucked-string colors. The DX7-lite four-operator voice uses a small
bank of fixed algorithms (4 algorithms covering bell / EP / brass / pad).
"""
from __future__ import annotations

from typing import Any, Mapping

from .base import Voice


def _adsr(np, n: int, sr: int, a: float, d: float, s: float, r: float):
    a_n = max(1, int(a * sr))
    d_n = max(1, int(d * sr))
    r_n = max(1, int(r * sr))
    s_n = max(1, n - a_n - d_n - r_n)
    env = np.empty(a_n + d_n + s_n + r_n, dtype=np.float32)
    env[:a_n] = np.linspace(0, 1, a_n, dtype=np.float32)
    env[a_n:a_n + d_n] = np.linspace(1, s, d_n, dtype=np.float32)
    env[a_n + d_n:a_n + d_n + s_n] = s
    env[a_n + d_n + s_n:] = np.linspace(s, 0, r_n, dtype=np.float32)
    return env[:n]


class FmTwoOpVoice(Voice):
    """Carrier + modulator. ``ratio`` is modulator-to-carrier frequency
    ratio (integer ratios → harmonic; non-integer → bell-like / inharmonic).
    ``index`` is the FM modulation depth (typical range 0.5..8).

    Params:
      ratio=2.0, index=2.5,
      attack=0.005, decay=0.15, sustain=0.5, release=0.2,
      mod_attack=0.001, mod_decay=0.10, mod_sustain=0.20, mod_release=0.15
    """
    kind = "tonal"
    params_schema = {
        "ratio": 2.0, "index": 2.5,
        "attack": 0.005, "decay": 0.15, "sustain": 0.5, "release": 0.2,
        "mod_attack": 0.001, "mod_decay": 0.10,
        "mod_sustain": 0.20, "mod_release": 0.15,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        ratio = float(p["ratio"])
        index = float(p["index"])

        t = np.arange(n, dtype=np.float32) / sr
        mod_env = _adsr(np, n, sr, p["mod_attack"], p["mod_decay"],
                         p["mod_sustain"], p["mod_release"])
        modulator = np.sin(2 * np.pi * (freq * ratio) * t).astype(np.float32) \
                    * mod_env * index
        carrier = np.sin(2 * np.pi * freq * t + modulator).astype(np.float32)
        amp = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return carrier * amp


class FmDx7LiteVoice(Voice):
    """4-operator FM with one of 4 fixed algorithms.

    Algorithms (carrier-receiving-modulators chain notation):
      0: 1<-2<-3<-4    (single carrier, 3 modulators in series — metallic bells)
      1: 1<-2  3<-4    (two parallel carrier-mod stacks — EP / Rhodes)
      2: 1<-(2+3+4)    (one carrier modulated by sum of three — brass)
      3: 1<-2  +3+4    (carrier 1 modulated by 2; ops 3 & 4 added unmodulated — pad)

    Params:
      algorithm=0, ratios=[1,1.41,1.0,2.0], levels=[1.0,0.6,0.4,0.3],
      env=(0.005, 0.15, 0.5, 0.2)  applied to all ops with diminishing release
    """
    kind = "tonal"
    params_schema = {
        "algorithm": 0,
        "ratios": (1.0, 1.41, 1.0, 2.0),
        "levels": (1.0, 0.6, 0.4, 0.3),
        "attack": 0.005, "decay": 0.15, "sustain": 0.5, "release": 0.2,
    }

    def render(self, freq: float, n: int, sr: int,
               params: Mapping[str, Any] | None = None, rng=None):
        import numpy as np
        p = dict(self.params_schema)
        if params:
            p.update(params)
        algo = int(p["algorithm"]) & 3
        ratios = list(p["ratios"])
        levels = list(p["levels"])

        t = np.arange(n, dtype=np.float32) / sr
        # Operator 4 — the deepest modulator
        op4 = np.sin(2 * np.pi * (freq * ratios[3]) * t) * levels[3]
        op3 = np.sin(2 * np.pi * (freq * ratios[2]) * t) * levels[2]
        op2 = np.sin(2 * np.pi * (freq * ratios[1]) * t) * levels[1]

        if algo == 0:
            # Series chain: 1<-2<-3<-4
            mod3 = op4
            mod2 = np.sin(2 * np.pi * (freq * ratios[2]) * t + mod3) * levels[2]
            mod1 = np.sin(2 * np.pi * (freq * ratios[1]) * t + mod2) * levels[1]
            sig  = np.sin(2 * np.pi * (freq * ratios[0]) * t + mod1)
        elif algo == 1:
            # Two parallel pairs: (1<-2) + (3<-4)
            mod1 = op2
            sig1 = np.sin(2 * np.pi * (freq * ratios[0]) * t + mod1) * levels[0]
            mod3 = op4
            sig3 = np.sin(2 * np.pi * (freq * ratios[2]) * t + mod3) * levels[2]
            sig  = (sig1 + sig3) * 0.5
        elif algo == 2:
            # Op 1 modulated by sum of 2,3,4
            modsum = op2 + op3 + op4
            sig = np.sin(2 * np.pi * (freq * ratios[0]) * t + modsum)
        else:
            # 1<-2 then unmodulated 3 + 4 added in
            mod1 = op2
            sig1 = np.sin(2 * np.pi * (freq * ratios[0]) * t + mod1) * levels[0]
            sig  = (sig1 + op3 + op4) * 0.4

        env = _adsr(np, n, sr, p["attack"], p["decay"], p["sustain"], p["release"])
        return (sig.astype(np.float32) * env).astype(np.float32)
