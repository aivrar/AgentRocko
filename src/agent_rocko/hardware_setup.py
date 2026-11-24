"""Explicit, bounded NVIDIA capacity observation without a CUDA context."""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import io
import os
import re
import subprocess
import tempfile
import threading
import time

from .application_services import ApplicationServiceError


MAX_OUTPUT_BYTES = 64 * 1024
MAX_DEVICES = 64
PROBE_SECONDS = 5.0
_PROBE_LOCK = threading.Lock()
_QUERY = ("nvidia-smi", "--query-gpu=uuid,name,memory.total,memory.free", "--format=csv,noheader,nounits")


def _check_active(context):
    if context.cancelled():
        raise ApplicationServiceError("resources.cancelled", "Hardware observation was cancelled", status=409)
    if context.deadline_expired():
        raise ApplicationServiceError("resources.deadline", "Hardware observation exceeded its deadline", status=504)


def _unavailable(reason):
    return {"state": "unavailable", "source": "nvidia-smi", "scope": "visible_nvidia_devices",
            "observed_at_ns": None, "devices": [], "reason": reason}


def _devices(raw):
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8")), skipinitialspace=True, strict=True))
    rows = [row for row in rows if row]
    if len(rows) > MAX_DEVICES:
        raise ValueError("too many devices")
    devices, seen = [], set()
    for row in rows:
        if len(row) != 4:
            raise ValueError("invalid capacity row")
        identity, name, total, free = (value.strip() for value in row)
        if (re.fullmatch(r"GPU-[a-fA-F0-9-]{8,80}", identity) is None or identity in seen
                or not name or len(name.encode("utf-8")) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in name)):
            raise ValueError("invalid GPU identity")
        total_mb, free_mb = Decimal(total), Decimal(free)
        if (not total_mb.is_finite() or not free_mb.is_finite()
                or not 0 <= free_mb <= total_mb or not 0 < total_mb <= (2**53 - 1) / 1048576):
            raise ValueError("invalid GPU capacity")
        devices.append({"id": identity, "name": name,
                        "vram_total_bytes": int(total_mb * 1048576),
                        "vram_free_bytes": int(free_mb * 1048576)})
        seen.add(identity)
    return devices


def observe_setup_gpus(context):
    """One fixed read-only query, no shell, model load, PID inventory or cache."""
    _check_active(context)
    if not _PROBE_LOCK.acquire(blocking=False):
        return _unavailable("query_busy")
    process = None
    cleanup_confirmed = True
    try:
        deadline = time.monotonic() + PROBE_SECONDS
        application_deadline = getattr(context, "deadline_monotonic_ns", None)
        if application_deadline is not None:
            deadline = min(deadline, application_deadline / 1_000_000_000)
        # Fixed native output goes to a private temporary file so capture never
        # grows Python memory. Check its size while the short probe is running.
        with tempfile.TemporaryFile() as output:
            try:
                _check_active(context)
                process = subprocess.Popen(_QUERY, stdin=subprocess.DEVNULL, stdout=output,
                    stderr=subprocess.DEVNULL, close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                while True:
                    _check_active(context)
                    if os.fstat(output.fileno()).st_size > MAX_OUTPUT_BYTES:
                        return _unavailable("query_output_too_large")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return _unavailable("query_timeout")
                    try:
                        code = process.wait(timeout=min(0.05, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                _check_active(context)
                if code != 0:
                    return _unavailable("query_failed")
                output.seek(0)
                raw = output.read(MAX_OUTPUT_BYTES + 1)
                if len(raw) > MAX_OUTPUT_BYTES:
                    return _unavailable("query_output_too_large")
                try:
                    devices = _devices(raw)
                except (ValueError, UnicodeError, InvalidOperation, csv.Error):
                    return _unavailable("query_invalid_output")
                return {"state": "available", "source": "nvidia-smi", "scope": "visible_nvidia_devices",
                        "observed_at_ns": max(time.time_ns(), 1), "devices": devices, "reason": None}
            finally:
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                        process.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        cleanup_confirmed = process.poll() is not None
                        if not cleanup_confirmed:
                            raise ApplicationServiceError("resources.cleanup_unconfirmed",
                                "Hardware query cleanup could not be confirmed; restart before retrying", status=503) from None
    except FileNotFoundError:
        return _unavailable("nvidia_smi_not_found")
    except OSError:
        return _unavailable("query_unavailable")
    finally:
        # If the OS cannot reap a killed probe, keep further probes refused.
        # Never launch more subprocesses on top of unconfirmed ownership.
        if cleanup_confirmed:
            _PROBE_LOCK.release()
