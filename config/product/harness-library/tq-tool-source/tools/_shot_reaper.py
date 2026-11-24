"""Shared screenshot-dir reaper (Phase 9.2).

Before Phase 9.2 the two screenshot producers each had their own cleanup
path: ``tools/image_tools`` ran a daemon thread that slept 60s and wiped
one temp dir, while ``tools/browser_tools`` piggybacked a lazy sweep on
its session-expiry pass. This module consolidates both into a single
daemon that sweeps every registered directory on a single cadence.

Modules register their temp dir at import time via ``register_sweep_dir``.
The daemon starts on the first registration so a process that never
touches screenshots pays no thread cost. Registered directories are
``rmtree``'d at process exit.

Env:
    TQ_SCREENSHOT_REAPER_INTERVAL   — seconds between sweeps (default 60).
    TQ_IMAGE_REAPER_INTERVAL        — deprecated alias for
                                      TQ_SCREENSHOT_REAPER_INTERVAL;
                                      honored if the canonical var is unset.
"""
from __future__ import annotations

import atexit
import logging
import os
import shutil
import threading
import time
from pathlib import Path

log = logging.getLogger("bridge.tools._shot_reaper")


def _resolve_interval() -> float:
    for var in ("TQ_SCREENSHOT_REAPER_INTERVAL", "TQ_IMAGE_REAPER_INTERVAL"):
        raw = os.environ.get(var)
        if raw is not None:
            try:
                return float(raw)
            except ValueError:
                continue
    return 60.0


INTERVAL_S: float = _resolve_interval()

_REGISTERED: "list[tuple[Path, float]]" = []
_REGISTERED_LOCK = threading.Lock()
_DAEMON_STARTED = False
_DAEMON_LOCK = threading.Lock()
_DAEMON_THREAD: threading.Thread | None = None
_STOP_EVENT = threading.Event()


def register_sweep_dir(path: Path, max_age_s: float) -> None:
    """Register ``path`` for periodic sweeps at the shared interval.

    ``path`` must already exist (callers typically create it via
    ``tempfile.mkdtemp``). The daemon starts on first registration. The
    directory is ``rmtree``'d at process exit by this module's atexit
    hook; callers should NOT register their own rmtree on the same path.
    """
    with _REGISTERED_LOCK:
        _REGISTERED.append((path, max_age_s))
    _start_daemon_once()
    atexit.register(_cleanup_dir, path)


def sweep_dir(path: Path, max_age_s: float) -> None:
    """Delete entries in ``path`` older than ``max_age_s`` seconds.

    Public so tests and BC shims in tool modules can trigger a sweep
    directly without waiting for the daemon tick.
    """
    now = time.time()
    try:
        entries = list(path.iterdir())
    except OSError:
        return
    for p in entries:
        try:
            if now - p.stat().st_mtime > max_age_s:
                p.unlink(missing_ok=True)
        except OSError:
            continue


def _cleanup_dir(path: Path) -> None:
    try:
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _start_daemon_once() -> None:
    global _DAEMON_STARTED, _DAEMON_THREAD
    if _DAEMON_THREAD is not None and _DAEMON_THREAD.is_alive():
        return
    with _DAEMON_LOCK:
        if _DAEMON_THREAD is not None and _DAEMON_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        t = threading.Thread(
            target=_sweep_loop, daemon=True, name="shot-reaper"
        )
        t.start()
        _DAEMON_THREAD = t
        _DAEMON_STARTED = True


def _sweep_loop() -> None:
    while not _STOP_EVENT.wait(INTERVAL_S):
        with _REGISTERED_LOCK:
            targets = list(_REGISTERED)
        for path, max_age in targets:
            sweep_dir(path, max_age)


def shutdown_sweep_daemon(timeout: float = 1.0) -> bool:
    """Stop the shared reaper thread for bounded test/process teardown."""
    global _DAEMON_STARTED, _DAEMON_THREAD
    with _DAEMON_LOCK:
        thread = _DAEMON_THREAD
        if thread is None:
            _DAEMON_STARTED = False
            return True
        _STOP_EVENT.set()
    thread.join(timeout=timeout)
    stopped = not thread.is_alive()
    if stopped:
        with _DAEMON_LOCK:
            if _DAEMON_THREAD is thread:
                _DAEMON_THREAD = None
                _DAEMON_STARTED = False
    return stopped


atexit.register(shutdown_sweep_daemon)
