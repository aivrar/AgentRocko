"""Fixed-size, in-memory browser phase evidence; no per-phase I/O or secrets."""
from contextlib import contextmanager
import threading
import time


class BrowserStartupTrace:
    STAGES = frozenset({
        "availability", "admission", "driver_init", "factory_availability",
        "proxy", "api_start", "launch", "context", "page", "ready_wait",
        "stop_join", "driver_close", "resource_release",
    })

    def __init__(self, *, clock=time.monotonic_ns):
        self._clock = clock
        self._started = clock()
        self._lock = threading.Lock()
        self._stages = {}

    @contextmanager
    def measure(self, stage):
        if stage not in self.STAGES:
            raise ValueError("unknown browser startup stage")
        started = self._clock()
        with self._lock:
            entry = self._stages.setdefault(stage, {
                "calls": 0, "active": 0, "failed": 0, "completed_ns": 0,
                "last_started_ns": started,
            })
            entry["calls"] += 1
            entry["active"] += 1
            entry["last_started_ns"] = started
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            elapsed = max(0, self._clock() - started)
            with self._lock:
                entry["active"] -= 1
                entry["failed"] += int(failed)
                entry["completed_ns"] += elapsed

    def snapshot(self):
        now = self._clock()
        with self._lock:
            return {
                "schema_version": 1,
                "elapsed_ms": round(max(0, now - self._started) / 1_000_000, 3),
                "stages_overlap": True,
                "stages": {name: {
                    "calls": row["calls"], "active": row["active"],
                    "failed": row["failed"],
                    "completed_ms": round(row["completed_ns"] / 1_000_000, 3),
                    "last_started_after_ms": round(max(0, row["last_started_ns"] - self._started) / 1_000_000, 3),
                } for name, row in sorted(self._stages.items())},
            }
