"""MIDI → WAV rendering via in-process pyFluidSynth (with subprocess fallback).

A small lazy pool reuses a Synth per (sample_rate, verified SoundFont) without
retaining an unbounded set of large banks. Idle and memory-pressure eviction,
lease-aware shutdown, and subprocess fallback keep the portable footprint
bounded. Trim/fade handling stays in numpy with an exact-duration allocation.

Falls back to the established FluidSynth subprocess path if pyFluidSynth is
not importable or cannot initialize, preserving MIDI rendering without
retaining another in-process SoundFont worker.
"""
from __future__ import annotations

import io
import ctypes
import os
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from audiogen.setup.paths import SAMPLE_RATE
from audiogen.setup.soundfont import resolve_soundfont
from audiogen.setup.status import _have_fluidsynth_binary, fluidsynth_cmd
from bridge_core import ffmpeg_cmd, log
from bridge_reliability import env_int


# ── pyFluidSynth pool ───────────────────────────────────────────────
# Keyed by (sample_rate, str(soundfont_path)). Each entry holds
#   (Synth, sfid, per_key_lock).
# Concurrent renders for the same key serialize via per_key_lock because a
# Synth holds mutable channel state. The portable default retains one worker;
# excess keys use subprocess fallback rather than multiplying resident memory.
@dataclass
class _SynthEntry:
    synth: object
    sfid: int
    lock: threading.Lock
    last_used: float
    leases: int = 0
    estimated_bytes: int = 140 * 1024 * 1024


_SYNTH_POOL: dict[tuple[int, str], _SynthEntry] = {}
_POOL_LOCK = threading.Lock()
# Each cached Synth holds a SoundFont in RAM (~140 MB for the default GM
# bank, more for the optional extras). Cap so users who install several
# SoundFonts don't accumulate them all in memory across long sessions.
# Insertion order is touched on every cache hit, so eviction is true LRU.
_SYNTH_POOL_CAP = env_int("VME_SYNTH_POOL_CAP", 1, 1, 4)
_SYNTH_IDLE_SECONDS = env_int("VME_SYNTH_IDLE_SECONDS", 120, 15, 3600)
_SYNTH_MIN_AVAILABLE_MB = env_int("VME_SYNTH_MIN_AVAILABLE_MB", 768, 128, 64 * 1024)
_REAPER_TIMER: threading.Timer | None = None
_POOL_SHUTTING_DOWN = False
_SYNTH_BUILDING: dict[tuple[int, str], threading.Event] = {}
_SYNTH_DEFERRED_DELETE: dict[tuple[int, str], _SynthEntry] = {}


def _synth_key(sr: int, sf_path: Path) -> tuple[int, str]:
    try:
        value = str(sf_path.resolve())
    except OSError:
        value = str(sf_path)
    return int(sr), value.casefold() if os.name == "nt" else value


def _available_memory_bytes() -> int | None:
    try:
        if os.name == "nt":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys)
            return None
        pages = int(os.sysconf("SC_AVPHYS_PAGES"))
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        return pages * page_size
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _schedule_reaper_locked() -> None:
    global _REAPER_TIMER
    if _POOL_SHUTTING_DOWN or not _SYNTH_POOL or _REAPER_TIMER is not None:
        return
    delay = max(5.0, min(30.0, _SYNTH_IDLE_SECONDS / 2.0))
    timer = threading.Timer(delay, _reaper_tick)
    timer.daemon = True
    timer.name = "vme-synth-idle-reaper"
    _REAPER_TIMER = timer
    timer.start()


def _delete_entries(entries: list[_SynthEntry], *, lock_timeout: float | None = None) -> None:
    for entry in entries:
        acquired = entry.lock.acquire() if lock_timeout is None else entry.lock.acquire(timeout=lock_timeout)
        if not acquired:
            log.warning("synth teardown could not acquire a live worker within %.1fs", lock_timeout)
            continue
        try:
            try:
                entry.synth.delete()
            except Exception:
                pass
        finally:
            entry.lock.release()


def _reap_synth_pool(*, force_memory_pressure: bool = False) -> int:
    now = time.monotonic()
    available = _available_memory_bytes()
    pressure = force_memory_pressure or (
        available is not None and available < _SYNTH_MIN_AVAILABLE_MB * 1024 * 1024
    )
    evicted: list[_SynthEntry] = []
    with _POOL_LOCK:
        for key, entry in list(_SYNTH_POOL.items()):
            if entry.leases:
                continue
            if pressure or now - entry.last_used >= _SYNTH_IDLE_SECONDS:
                evicted.append(_SYNTH_POOL.pop(key))
        _schedule_reaper_locked()
    _delete_entries(evicted)
    return len(evicted)


def _reaper_tick() -> None:
    global _REAPER_TIMER
    with _POOL_LOCK:
        _REAPER_TIMER = None
    _reap_synth_pool()


def synth_pool_metrics() -> dict:
    with _POOL_LOCK:
        now = time.monotonic()
        return {
            "workers": len(_SYNTH_POOL),
            "building": len(_SYNTH_BUILDING),
            "deferred_delete": len(_SYNTH_DEFERRED_DELETE),
            "leased": sum(entry.leases for entry in _SYNTH_POOL.values()),
            "deferred_leases": sum(entry.leases for entry in _SYNTH_DEFERRED_DELETE.values()),
            "estimated_bytes": sum(
                entry.estimated_bytes
                for entry in [*_SYNTH_POOL.values(), *_SYNTH_DEFERRED_DELETE.values()]
            ),
            "cap": _SYNTH_POOL_CAP,
            "idle_expiry_seconds": _SYNTH_IDLE_SECONDS,
            "min_available_memory_mb": _SYNTH_MIN_AVAILABLE_MB,
            "oldest_idle_seconds": max(
                [max(0.0, now - entry.last_used) for entry in _SYNTH_POOL.values() if not entry.leases]
                or [0.0]
            ),
            "reaper_scheduled": _REAPER_TIMER is not None,
            "shutting_down": _POOL_SHUTTING_DOWN,
        }


def teardown_synth_pool() -> int:
    """Free every cached pyFluidSynth.Synth (each one holds a SoundFont in
    RAM, ~140 MB+). Called from bridge shutdown / atexit so we don't leak
    these on process exit.

    Returns the number of synths torn down so callers can log it.
    """
    global _REAPER_TIMER, _POOL_SHUTTING_DOWN
    with _POOL_LOCK:
        _POOL_SHUTTING_DOWN = True
        timer = _REAPER_TIMER
        _REAPER_TIMER = None
        idle_entries: list[_SynthEntry] = []
        for key, entry in _SYNTH_POOL.items():
            if entry.leases:
                _SYNTH_DEFERRED_DELETE[key] = entry
            else:
                idle_entries.append(entry)
        building = list(_SYNTH_BUILDING.values())
        n = len(_SYNTH_POOL)
        _SYNTH_POOL.clear()
    if timer is not None:
        timer.cancel()
    for event in building:
        event.set()
    _delete_entries(idle_entries)
    return n


# How many samples of "drain" to pull + discard between renders so the
# previous render's reverb tail doesn't bleed into the next render.
_DRAIN_SECONDS = 0.5


def _get_synth(sr: int, sf_path: Path):
    """Lease a lazy pooled synth without loading a SoundFont under the mutex."""
    try:
        import fluidsynth
    except Exception as exc:
        log.info("pyFluidSynth unavailable; using subprocess fallback: %s", exc)
        return None, None, None

    key = _synth_key(sr, sf_path)
    build_event: threading.Event | None = None
    while True:
        evicted: list[_SynthEntry] = []
        wait_event: threading.Event | None = None
        with _POOL_LOCK:
            if _POOL_SHUTTING_DOWN:
                return None, None, None
            now = time.monotonic()
            cached = _SYNTH_POOL.get(key)
            if cached is not None:
                _SYNTH_POOL[key] = _SYNTH_POOL.pop(key)
                cached.leases += 1
                cached.last_used = now
                _schedule_reaper_locked()
                result = (cached.synth, cached.sfid, cached.lock)
            else:
                result = None
                available = _available_memory_bytes()
                pressure = (
                    available is not None
                    and available < _SYNTH_MIN_AVAILABLE_MB * 1024 * 1024
                )
                for old_key, old_entry in list(_SYNTH_POOL.items()):
                    if not old_entry.leases and (
                        pressure or now - old_entry.last_used >= _SYNTH_IDLE_SECONDS
                    ):
                        evicted.append(_SYNTH_POOL.pop(old_key))
                if pressure:
                    result = (None, None, None)
                elif key in _SYNTH_BUILDING:
                    wait_event = _SYNTH_BUILDING[key]
                else:
                    while len(_SYNTH_POOL) + len(_SYNTH_BUILDING) >= _SYNTH_POOL_CAP:
                        idle_key = next(
                            (candidate for candidate, entry in _SYNTH_POOL.items() if not entry.leases),
                            None,
                        )
                        if idle_key is None:
                            result = (None, None, None)
                            break
                        evicted.append(_SYNTH_POOL.pop(idle_key))
                    if result is None:
                        build_event = threading.Event()
                        _SYNTH_BUILDING[key] = build_event
        _delete_entries(evicted)
        if result is not None:
            return result
        if wait_event is not None:
            if not wait_event.wait(timeout=30.0):
                log.warning("timed out waiting for pooled synth initialization; using subprocess fallback")
                return None, None, None
            continue
        break

    synth = None
    entry: _SynthEntry | None = None
    try:
        synth = fluidsynth.Synth(samplerate=float(sr), gain=0.6)
        sfid = int(synth.sfload(str(sf_path)))
        if sfid < 0:
            raise RuntimeError("FluidSynth rejected the SoundFont")
        for ch in range(16):
            bank = 128 if ch == 9 else 0
            try:
                synth.program_select(ch, sfid, bank, 0)
            except Exception:
                pass
        entry = _SynthEntry(
            synth=synth,
            sfid=sfid,
            lock=threading.Lock(),
            last_used=time.monotonic(),
            leases=1,
        )
    except Exception as exc:
        log.info("pyFluidSynth failed to initialize; using subprocess fallback: %s", exc)
        if synth is not None:
            try:
                synth.delete()
            except Exception:
                pass

    doomed: _SynthEntry | None = None
    with _POOL_LOCK:
        event = _SYNTH_BUILDING.pop(key, build_event)
        if entry is not None and not _POOL_SHUTTING_DOWN:
            _SYNTH_POOL[key] = entry
            _schedule_reaper_locked()
        else:
            doomed = entry
            entry = None
        if event is not None:
            event.set()
    if doomed is not None:
        _delete_entries([doomed])
    if entry is None:
        return None, None, None
    return entry.synth, entry.sfid, entry.lock


def _release_synth(sr: int, sf_path: Path) -> None:
    key = _synth_key(sr, sf_path)
    doomed: _SynthEntry | None = None
    with _POOL_LOCK:
        entry = _SYNTH_POOL.get(key) or _SYNTH_DEFERRED_DELETE.get(key)
        if entry is not None:
            entry.leases = max(0, entry.leases - 1)
            entry.last_used = time.monotonic()
            if not entry.leases and _SYNTH_DEFERRED_DELETE.get(key) is entry:
                doomed = _SYNTH_DEFERRED_DELETE.pop(key)
            else:
                _schedule_reaper_locked()
    if doomed is not None:
        _delete_entries([doomed])


def _reset_synth_state(synth, sfid, sr: int):
    """Reset the synth between renders so leftover notes / CC values /
    reverb-tail don't bleed from one track into the next.

    ``system_reset()`` clears channel state but doesn't necessarily flush
    the internal reverb + chorus buffers. We follow it with a short drain
    pass — pull and discard ~0.5 s of audio so any decaying tail dies.
    Cheap (the synth is silent, this is mostly memory IO).
    """
    try:
        synth.system_reset()
    except Exception:
        pass
    for ch in range(16):
        try:
            synth.all_notes_off(ch)
        except Exception:
            pass
        bank = 128 if ch == 9 else 0
        try:
            synth.program_select(ch, sfid, bank, 0)
        except Exception:
            pass
    # Drain residual reverb / chorus tail
    try:
        synth.get_samples(int(_DRAIN_SECONDS * sr))
    except Exception:
        pass


def _render_via_pyfluidsynth(midi_bytes: bytes, dur: float, out_path: Path,
                              sf_path: Path) -> bool:
    """In-process rendering. Returns True on success, False if pyFluidSynth
    isn't available (caller falls back to subprocess)."""
    sr = SAMPLE_RATE
    entry = _get_synth(sr, sf_path)
    synth, sfid, key_lock = entry
    if synth is None:
        return False

    # Serialise renders that share this synth instance.
    try:
        with key_lock:
            return _render_locked(synth, sfid, sr, midi_bytes, dur, out_path)
    finally:
        _release_synth(sr, sf_path)


def _render_locked(synth, sfid, sr: int, midi_bytes: bytes, dur: float,
                    out_path: Path) -> bool:
    """Inner render — assumes per-key lock is held."""
    import mido
    _reset_synth_state(synth, sfid, sr)

    midi = mido.MidiFile(file=io.BytesIO(midi_bytes))

    total_samples = int(max(1, dur * sr))
    audio = np.zeros((total_samples, 2), dtype=np.float32)
    cursor = 0

    def _harvest(n_samples: int):
        """Pull n_samples from the synth into the output buffer at cursor."""
        nonlocal cursor
        if n_samples <= 0 or cursor >= total_samples:
            return
        n = min(n_samples, total_samples - cursor)
        if n <= 0:
            return
        # get_samples returns interleaved int16 (length 2*n_samples for stereo)
        raw = synth.get_samples(n)
        block = np.frombuffer(np.asarray(raw, dtype=np.int16),
                                dtype=np.int16).reshape(-1, 2).astype(np.float32)
        block /= 32768.0
        audio[cursor:cursor + n] = block[:n]
        cursor += n

    # Walk MIDI messages — mido.MidiFile iter yields with .time in SECONDS
    for msg in midi:
        if msg.time > 0:
            _harvest(int(round(msg.time * sr)))
            if cursor >= total_samples:
                break

        if msg.is_meta:
            continue

        try:
            if msg.type == "note_on" and msg.velocity > 0:
                synth.noteon(msg.channel, msg.note, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                synth.noteoff(msg.channel, msg.note)
            elif msg.type == "program_change":
                bank = 128 if msg.channel == 9 else 0
                synth.program_select(msg.channel, sfid, bank, msg.program)
            elif msg.type == "control_change":
                synth.cc(msg.channel, msg.control, msg.value)
            elif msg.type == "pitchwheel":
                synth.pitch_bend(msg.channel, msg.pitch)
        except Exception:
            # mido sometimes yields messages outside synth's expected range
            # (e.g. SysEx); skip silently rather than abort the whole render.
            continue

    # Render the remaining tail so any sustained / reverb-tail notes finish
    if cursor < total_samples:
        _harvest(total_samples - cursor)

    # Cleanup so the next render on this synth starts silent
    for ch in range(16):
        try:
            synth.all_notes_off(ch)
        except Exception:
            pass

    # Soft fade-out so truncation doesn't click
    fade_d = min(0.06, max(0.01, dur * 0.05))
    fn = int(fade_d * sr)
    if fn > 1 and total_samples > fn:
        ramp = np.linspace(1.0, 0.0, fn, dtype=np.float32)
        audio[-fn:, 0] *= ramp
        audio[-fn:, 1] *= ramp

    # Write 16-bit PCM stereo WAV (no ffmpeg subprocess needed)
    pcm = (audio * 32767.0).clip(-32767, 32767).astype("<i2")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return True


def _render_via_subprocess(midi_bytes: bytes, dur: float, out_path: Path,
                            sf_path: Path) -> None:
    """Established subprocess fallback used when pyFluidSynth is unavailable."""
    import subprocess
    if not _have_fluidsynth_binary():
        raise RuntimeError("fluidsynth binary not found")
    tmp_mid = out_path.with_suffix(".mid")
    tmp_raw = out_path.with_suffix(".raw.wav")
    tmp_mid.write_bytes(midi_bytes)
    cmd = [
        fluidsynth_cmd(), "-ni", "-F", str(tmp_raw),
        "-r", str(SAMPLE_RATE),
        "-g", "0.6",
        str(sf_path),
        str(tmp_mid),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"fluidsynth rc={proc.returncode}: " +
                               (proc.stderr or proc.stdout)[-1000:])
        fade_d = min(0.06, max(0.01, dur * 0.05))
        fade_st = max(0.0, dur - fade_d)
        cmd2 = [
            ffmpeg_cmd(), "-y", "-loglevel", "error",
            "-i", str(tmp_raw),
            "-af", f"atrim=0:{dur:.4f},asetpts=PTS-STARTPTS,afade=t=out:st={fade_st:.4f}:d={fade_d:.4f}",
            "-ac", "2", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
            "-f", "wav",
            str(out_path),
        ]
        proc2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=60)
        if proc2.returncode != 0:
            raise RuntimeError(f"ffmpeg post-trim rc={proc2.returncode}: " +
                               (proc2.stderr or proc2.stdout)[-1000:])
    finally:
        for p in (tmp_mid, tmp_raw):
            try:
                if p.exists():
                    p.unlink()
            except OSError as e:
                # Log instead of swallowing — a temp file we can't delete
                # is a real disk-occupancy bug worth surfacing in the log.
                from bridge_core import log
                log.debug("midi render: temp unlink failed for %s: %s", p, e)


def _render_midi_to_wav(midi_bytes: bytes, dur: float, out_path: Path,
                         soundfont: str | None = None) -> None:
    """Render MIDI bytes to ``out_path`` as 16-bit PCM stereo WAV at the
    exact requested duration.

    Tries the pooled in-process pyFluidSynth path first (no subprocess
    startup, no ffmpeg post-pass). Falls back to the legacy
    subprocess + ffmpeg path if pyFluidSynth isn't importable.
    """
    sf_path = resolve_soundfont(soundfont)
    if not sf_path.exists():
        raise RuntimeError(f"SoundFont not installed at {sf_path}")

    if _render_via_pyfluidsynth(midi_bytes, dur, out_path, sf_path):
        return
    _render_via_subprocess(midi_bytes, dur, out_path, sf_path)
