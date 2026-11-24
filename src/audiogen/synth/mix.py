"""Bus + MasterBus — the mixing layer that sums voices, applies sends, and
runs the final limiter.

Recipes describe routing as ``master.add(samples, gain, pan, sends={...})``.
The master collects all dry sources; FX buses (reverb, delay, etc.) collect
sends. ``master.render(fx_buses)`` mixes everything and returns a stereo
float32 array ready to write to WAV.
"""
from __future__ import annotations

from typing import Mapping

from .effects.base import Effect
from .effects.dynamics import Limiter


def _to_stereo(np, samples, pan: float):
    """Pan a mono signal to stereo (equal-power), or balance a stereo
    signal toward one side. ``pan`` is -1 (hard left) to +1 (hard right).

    Mono input → equal-power pan: cos-law gain on each output channel.
    Energy preserved; pan=0 splits 50/50 (-3 dB each); pan=±1 sends all
    energy to one channel.

    Stereo input → balance: pan>0 attenuates the LEFT channel toward
    silence; pan<0 attenuates the RIGHT. This is what mixing-console
    "balance" knobs do, and it's the only safe option — true mid/side
    rotation can multiply correlated input by √2 at hard pans, exceeding
    1.0 and clipping any in-chain processor that runs before the master
    limiter. Callers wanting true stereo redistribution should use
    ``StereoWidener`` plus an explicit gain reduction.
    """
    import math
    pan = max(-1.0, min(1.0, float(pan)))
    if samples.ndim == 1:
        angle = pan * (math.pi / 4)
        gL = math.cos(math.pi / 4 + angle)
        gR = math.cos(math.pi / 4 - angle)
        return np.stack([samples * gL, samples * gR], axis=-1)
    if pan == 0.0:
        return samples
    if pan > 0:
        return np.stack([samples[:, 0] * (1.0 - pan), samples[:, 1]],
                          axis=-1).astype(np.float32)
    return np.stack([samples[:, 0], samples[:, 1] * (1.0 + pan)],
                      axis=-1).astype(np.float32)


class Bus:
    """A summing point with optional FX chain.

    ``add(samples, gain, pan, sends)`` queues a contribution. The sends
    dict maps ``bus_name → send_amount`` (0..1) and is recorded so a parent
    MasterBus can route the post-pan signal into FX buses too.
    """
    def __init__(self, name: str, fx: Effect | None = None,
                 length_samples: int | None = None, sr: int | None = None):
        self.name = name
        self.fx = fx
        self.length_samples = length_samples
        self.sr = sr
        self._dry_acc = None         # numpy array shaped (n, 2)
        self._sends_acc: dict[str, "object"] = {}    # name → ndarray (n, 2)

    def _ensure_acc(self, length: int):
        import numpy as np
        if self._dry_acc is None:
            self._dry_acc = np.zeros((length, 2), dtype=np.float32)
        return self._dry_acc

    def add(self, samples, *, gain: float = 1.0, pan: float = 0.0,
            sends: Mapping[str, float] | None = None) -> None:
        """Queue a contribution. ``samples`` is mono (n,) or stereo (n, 2)."""
        import numpy as np
        if samples is None or len(samples) == 0:
            return
        n = samples.shape[0]
        if self.length_samples is None:
            self.length_samples = n
        L = self.length_samples
        # Pad / clip to bus length
        if n < L:
            pad = L - n
            if samples.ndim == 1:
                samples = np.concatenate([samples, np.zeros(pad, dtype=np.float32)])
            else:
                samples = np.concatenate(
                    [samples, np.zeros((pad, 2), dtype=np.float32)], axis=0)
        elif n > L:
            samples = samples[:L]

        stereo = _to_stereo(np, samples, pan) * float(gain)
        acc = self._ensure_acc(L)
        acc += stereo

        # Record sends so the parent can route into FX buses
        if sends:
            for bus_name, amount in sends.items():
                if amount <= 0:
                    continue
                send_buf = self._sends_acc.get(bus_name)
                if send_buf is None:
                    send_buf = np.zeros((L, 2), dtype=np.float32)
                    self._sends_acc[bus_name] = send_buf
                send_buf += stereo * float(amount)

    def render(self, sr: int):
        """Apply the FX chain (if any) and return the bus's stereo output."""
        import numpy as np
        if self._dry_acc is None:
            length = self.length_samples or 1
            return np.zeros((length, 2), dtype=np.float32)
        if self.fx is None:
            return self._dry_acc
        return self.fx.process(self._dry_acc, sr)


class MasterBus(Bus):
    """Top-level mix bus. Sums all dry sources + all FX-bus wet returns,
    then runs a limiter at -0.3 dBFS so the WAV writer doesn't have to
    do peak normalization (it can just clip).
    """
    def __init__(self, length_samples: int | None = None, sr: int | None = None,
                 ceiling_db: float = -1.5):
        super().__init__("master", fx=None, length_samples=length_samples, sr=sr)
        self.ceiling_db = ceiling_db

    def render_with_fx_buses(self, fx_buses: Mapping[str, Bus], sr: int):
        """Mix this bus with the FX buses' wet outputs.

        For each FX bus, copies any sends accumulated on THIS master into
        that bus, then asks the bus to render its FX chain, then adds the
        wet result back into the master signal.
        """
        import numpy as np
        L = self.length_samples or 1
        master = np.zeros((L, 2), dtype=np.float32)
        if self._dry_acc is not None:
            master += self._dry_acc

        for bus_name, bus in fx_buses.items():
            send_buf = self._sends_acc.get(bus_name)
            if send_buf is not None:
                bus.add(send_buf, gain=1.0, pan=0.0)
            wet = bus.render(sr)
            # Pad / clip wet to master length
            if wet.shape[0] < L:
                pad = L - wet.shape[0]
                wet = np.concatenate([wet, np.zeros((pad, 2), dtype=np.float32)], axis=0)
            elif wet.shape[0] > L:
                wet = wet[:L]
            master += wet

        # Limiter at the master output
        limiter = Limiter()
        master = limiter.process(master, sr, {"ceiling_db": self.ceiling_db})
        return master
