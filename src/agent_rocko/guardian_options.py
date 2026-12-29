"""The person's switch for the Windows guardian's two options (GC, baby step 7): approve once and start with Windows.

Both are off unless the person turns them on, in the local Connections screen; a model's request can't (the effect
action requires the first-party UI). AR never changes them itself. It leaves one small file, `options.request`, in the
folder the guardian already gives it (AGENT_ROCKO_SOURCE_UPDATE_ROOT), as it does for a restart. The guardian takes it,
asks the person (approve once: the Windows prompt; start with Windows: a Yes/No box), and writes `options.status`.
What AR shows is that file: the guardian's confirmed state, never AR's wish. Nothing here raises into its caller
except a refused request (ValueError).
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

OPTIONS = ("approve-once", "start-with-windows")
REQUEST = "options.request"
STATUS = "options.status"
_CONFIRMED = frozenset({"off", "ready", "missing", "changed", "turned-off-in-windows"})
_OUTCOMES = frozenset({"on", "off", "cancelled", "declined", "failed"})
_REQUEST_LOCKS: dict[str, Lock] = {}


def _folder(environ: Mapping[str, str]) -> Path | None:
    root = environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT", "")
    return Path(root) if root and Path(root).is_dir() else None


def _option(raw: Any) -> dict[str, Any]:
    chosen = raw.get("chosen") if isinstance(raw, dict) else None
    confirmed = raw.get("confirmed") if isinstance(raw, dict) else None
    if chosen not in ("on", "off") or confirmed not in _CONFIRMED:
        chosen, confirmed = "off", "off"
    return {"chosen": chosen, "confirmed": confirmed, "on": chosen == "on" and confirmed == "ready"}


def status(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What the guardian last confirmed. No status file yet means both off (the guardian writes one only once an
    option was asked for or is on)."""
    folder = _folder(os.environ if environ is None else environ)
    if folder is None:
        return {"schema_version": 1, "available": False,
                "reason": "The Windows guardian's folder is not available in this session."}
    value: Any = None
    try:
        path = folder / STATUS
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 4096:
            value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = None
    value = value if isinstance(value, dict) and value.get("schema_version") == 1 else {}
    pending = None
    try:
        request = folder / REQUEST
        if request.is_file() and not request.is_symlink() and request.stat().st_size <= 128:
            pending = request.read_text(encoding="ascii").strip() or None
    except (OSError, ValueError):
        pending = None
    last = value.get("last") if isinstance(value.get("last"), dict) else None
    if last is not None and (last.get("option") not in OPTIONS or last.get("outcome") not in _OUTCOMES):
        last = None
    # When the guardian wrote what is shown (ns since 1970, digits only): the screen tells a new answer from an old
    # one by it and shows the state's age.
    written = value.get("written_at_ns")
    written = written if isinstance(written, str) and written.isascii() and written.isdigit() and len(written) <= 24 \
        else None
    return {"schema_version": 1, "available": True, "pending": pending,
            "approve_once": _option(value.get("approve_once")),
            "start_with_windows": _option(value.get("start_with_windows")),
            "last": {"option": last["option"], "outcome": last["outcome"]} if last else None,
            "written_at_ns": written}


def request(option: str, value: str, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Leaves the person's wish for the guardian, replacing an untaken earlier one. Returns status()."""
    if option not in OPTIONS or value not in ("on", "off"):
        raise ValueError("Choose approve-once or start-with-windows, and on or off")
    environ = os.environ if environ is None else environ
    folder = _folder(environ)
    if folder is None:
        raise ValueError("The Windows guardian's folder is not available in this session")
    leave(folder, REQUEST, f"{option} {value}\n")
    return status(environ)


def leave(folder: Path, name: str, line: str, *, check: Callable[[], None] | None = None) -> None:
    """Check and publish one whole request under the lock for its file name."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with _REQUEST_LOCKS.setdefault(name, Lock()):
        if check is not None:
            check()
        while True:
            temporary = folder / f".{name}.{uuid4().hex}.tmp"
            try:
                fd = os.open(temporary, flags, 0o666)
            except FileExistsError:
                continue
            break
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(line.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, folder / name)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
