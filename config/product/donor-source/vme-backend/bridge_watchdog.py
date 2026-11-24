"""Supervise bridge.py for the Video Maker Editor launcher.

The launcher starts this file with app/log paths in the environment. The
watchdog owns the bridge.py lifecycle, writes pid files the launcher can stop,
restarts the bridge after crashes, and tears everything down on shutdown.

Environment set by the launcher:
  BRIDGE_PORT        HTTP port bridge.py should bind
  TQ_APP_DIR         path to this app directory
  TQ_BRIDGE_LOG_DIR  log/pid directory
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime


APP_DIR = os.environ.get("TQ_APP_DIR") or os.path.dirname(os.path.abspath(__file__))
_default_data_dir = os.path.join(
    os.path.dirname(APP_DIR), f"{os.path.basename(APP_DIR)}-data"
)
DATA_DIR = os.environ.get("VME_DATA_DIR") or _default_data_dir
LOG_DIR = (
    os.environ.get("TQ_BRIDGE_LOG_DIR")
    or os.environ.get("VME_LOG_DIR")
    or os.path.join(DATA_DIR, "logs", "watchdog")
)
BRIDGE_PY = os.path.join(APP_DIR, "bridge.py")

WATCHDOG_PID_FILE = os.path.join(LOG_DIR, "watchdog.pid")
BRIDGE_PID_FILE = os.path.join(LOG_DIR, "bridge.pid")
WATCHDOG_LOG = os.path.join(LOG_DIR, "watchdog.log")
BRIDGE_STDIO = os.path.join(LOG_DIR, "bridge-stdio.log")
REQUIRED_APP_FILES = (
    "bridge.py",
    "bridge_anim.py",
    "bridge_watchdog.py",
    "web/index.html",
    "web/style.css",
    "web/src/app.js",
    "docs/project.schema.json",
)

FAST_FAIL_SECS = 8.0
MAX_FAST_FAILS = 5
BACKOFF_START = 1.0
BACKOFF_MAX = 30.0


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


WATCHDOG_LOG_MAX_BYTES = _env_int("VME_WATCHDOG_LOG_MAX_MB", 2, 1, 128) * 1024 * 1024
STDIO_LOG_MAX_BYTES = _env_int("VME_STDIO_LOG_MAX_MB", 8, 1, 512) * 1024 * 1024
LOG_BACKUPS = _env_int("VME_RUNTIME_LOG_BACKUPS", 5, 1, 32)

_child: subprocess.Popen | None = None
_shutting_down = False
_log_lock = threading.RLock()
_stdio_threads: dict[int, threading.Thread] = {}


def _rotate(path: str, max_bytes: int, backups: int, incoming: int = 0) -> None:
    try:
        current = os.path.getsize(path)
    except OSError:
        current = 0
    if current <= 0 or current + max(0, incoming) <= max_bytes:
        return
    try:
        oldest = f"{path}.{backups}"
        if os.path.exists(oldest):
            os.remove(oldest)
        for index in range(backups - 1, 0, -1):
            source = f"{path}.{index}"
            if os.path.exists(source):
                os.replace(source, f"{path}.{index + 1}")
        if os.path.exists(path):
            os.replace(path, f"{path}.1")
    except OSError:
        # Logging must never terminate the supervisor. A later append/restart
        # gets another chance to rotate.
        pass


def _append_rotating(path: str, payload: bytes, max_bytes: int) -> None:
    if len(payload) > max_bytes:
        payload = payload[-max_bytes:]
    with _log_lock:
        _rotate(path, max_bytes, LOG_BACKUPS, len(payload))
        with open(path, "ab", buffering=0) as handle:
            handle.write(payload)


def _drain_bridge_stdio(proc: subprocess.Popen) -> None:
    stream = proc.stdout
    if stream is None:
        return
    try:
        while True:
            reader = getattr(stream, "read1", stream.read)
            chunk = reader(64 * 1024)
            if not chunk:
                break
            try:
                _append_rotating(BRIDGE_STDIO, chunk, STDIO_LOG_MAX_BYTES)
            except OSError:
                pass
    finally:
        try:
            stream.close()
        except Exception:
            pass
        _stdio_threads.pop(proc.pid, None)


def _join_stdio(proc: subprocess.Popen | None, timeout: float = 5.0) -> None:
    if proc is None:
        return
    thread = _stdio_threads.get(proc.pid)
    if thread is not None:
        thread.join(timeout=max(0.0, timeout))


def _ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def log(message: str) -> None:
    line = f"[{_ts()}] {message}\n"
    try:
        sys.stdout.write(line)
        sys.stdout.flush()
    except Exception:
        pass
    try:
        _append_rotating(
            WATCHDOG_LOG,
            line.encode("utf-8", errors="replace"),
            WATCHDOG_LOG_MAX_BYTES,
        )
    except Exception:
        pass


def write_pid(path: str, pid: int) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(pid))
    except Exception as exc:
        log(f"warn: could not write {path}: {exc}")


def remove_pid(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except Exception as exc:
        log(f"warn: could not remove {path}: {exc}")


def _app_path(rel: str) -> str:
    return os.path.join(APP_DIR, *rel.split("/"))


def validate_app_dir() -> bool:
    missing = [rel for rel in REQUIRED_APP_FILES if not os.path.isfile(_app_path(rel))]
    if not missing:
        return True
    for rel in missing:
        log(f"fatal: required app file missing: {_app_path(rel)}")
    return False


def terminate_child(timeout: float = 15.0) -> None:
    global _child
    proc = _child
    if proc is None or proc.poll() is not None:
        return

    log(f"sending SIGTERM to bridge pid {proc.pid}")
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except Exception as exc:
        log(f"warn: process-group SIGTERM failed: {exc}")
        try:
            proc.terminate()
        except Exception:
            pass

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log(f"bridge exited rc={proc.returncode}")
            _join_stdio(proc)
            return
        time.sleep(0.2)

    log("bridge did not exit on SIGTERM; sending SIGKILL")
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    _join_stdio(proc)


def on_signal(signum, _frame) -> None:
    global _shutting_down
    if _shutting_down:
        return
    _shutting_down = True
    log(f"received signal {signum}; shutting down")
    terminate_child()
    remove_pid(BRIDGE_PID_FILE)
    remove_pid(WATCHDOG_PID_FILE)
    raise SystemExit(0)


def spawn_bridge() -> subprocess.Popen:
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONFAULTHANDLER", "1")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")

    devnull = open(os.devnull, "rb")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-u", BRIDGE_PY],
            cwd=APP_DIR,
            env=env,
            stdin=devnull,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        thread = threading.Thread(
            target=_drain_bridge_stdio,
            args=(proc,),
            name=f"bridge-stdio-{proc.pid}",
            daemon=True,
        )
        _stdio_threads[proc.pid] = thread
        thread.start()
        return proc
    finally:
        try:
            devnull.close()
        except Exception:
            pass


def main() -> int:
    global _child

    os.makedirs(LOG_DIR, exist_ok=True)
    if not validate_app_dir():
        return 1

    write_pid(WATCHDOG_PID_FILE, os.getpid())
    log(f"watchdog up pid={os.getpid()} app_dir={APP_DIR}")
    log(f"bridge={BRIDGE_PY} port={os.environ.get('BRIDGE_PORT', '<unset>')}")

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, on_signal)

    fast_fails = 0
    backoff = BACKOFF_START

    try:
        while not _shutting_down:
            started = time.monotonic()
            try:
                _child = spawn_bridge()
            except Exception as exc:
                log(f"failed to spawn bridge.py: {exc}")
                time.sleep(min(backoff, BACKOFF_MAX))
                backoff = min(backoff * 2, BACKOFF_MAX)
                continue

            write_pid(BRIDGE_PID_FILE, _child.pid)
            log(f"bridge started pid={_child.pid}")

            try:
                rc = _child.wait()
            except KeyboardInterrupt:
                on_signal(signal.SIGINT, None)
                return 0
            _join_stdio(_child)

            if _shutting_down:
                return 0

            ran_for = time.monotonic() - started
            log(f"bridge exited rc={rc} after {ran_for:.1f}s")
            remove_pid(BRIDGE_PID_FILE)

            if rc == 0:
                log("bridge exited cleanly; watchdog stopping")
                return 0

            if ran_for < FAST_FAIL_SECS:
                fast_fails += 1
            else:
                fast_fails = 0
                backoff = BACKOFF_START

            if fast_fails >= MAX_FAST_FAILS:
                log(
                    f"giving up after {fast_fails} fast failures; "
                    f"check {BRIDGE_STDIO}"
                )
                return 1

            sleep_for = min(backoff, BACKOFF_MAX)
            log(f"restarting in {sleep_for:.1f}s")
            time.sleep(sleep_for)
            backoff = min(backoff * 2, BACKOFF_MAX)
    finally:
        terminate_child(timeout=5.0)
        remove_pid(BRIDGE_PID_FILE)
        remove_pid(WATCHDOG_PID_FILE)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
