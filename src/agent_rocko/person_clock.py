"""Source335a X3: times AR writes for the person are on the person's clock. The page sends its browser's zone name when
it loads; a zone AR knows (zoneinfo) is kept in memory and in AR's state, so a restart has it before a page loads, and
a change is logged once. With none known yet: the system zone, as before. The distro's own zone is not reliable
(WSL maps a Windows zone to one an hour off)."""
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_lock = threading.Lock()
_zone = None  # (name, ZoneInfo) once known
_path = None
_unsaved = False  # Fix Z3: the zone in memory failed to save; tried again when the page reports it again.


def use_path(path):
    """Handed over once at start; a saved zone is used at once."""
    global _path, _zone
    _path = Path(path)
    try:
        name = json.loads(_path.read_text(encoding="utf-8"))["time_zone"]
        _zone = (name, _known(name))
    except (OSError, ValueError, KeyError, TypeError):
        _zone = None


def _known(name):
    if not isinstance(name, str) or not 0 < len(name) <= 64 or not name.isascii():
        raise ValueError("not a zone name")
    return ZoneInfo(name)  # Refuses an unknown name, an absolute path or "..".


def note_page_zone(name):
    """The zone the page reported. Refused (the old one kept) when AR doesn't know it; never raises."""
    global _zone, _unsaved
    try:
        zone = _known(name)
    except Exception as error:
        if name:
            _record("refused", {"reason": type(error).__name__})
        return
    with _lock:  # Two pages at once: one change, one write at a time.
        old, _zone = (_zone or (None,))[0], (name, zone)
        if old != name:
            _unsaved = not _save(name)
            _record("changed", {"time_zone": name, "before": old, "saved": not _unsaved})
        elif _unsaved and _save(name):  # Fix Z3: saved at last, so a restart has it; a retry that fails is quiet.
            _unsaved = False
            _record("saved", {"time_zone": name})


def _save(name):
    try:
        spare = _path.with_suffix(".tmp")
        spare.write_text(json.dumps({"time_zone": name}), encoding="utf-8")
        os.replace(spare, _path)
        return True
    except Exception:  # No state path, or the disk refused: kept in memory only.
        return False


def _record(outcome, details):
    try:
        from .model_call_watch import record_step
        record_step("person_clock.zone", "The person's time zone, from the page", None, details, outcome)
    except Exception:
        pass


def local_time(moment, now=None):
    """"14:05" for a time today, "Thu 09:00" for a later day, on the person's clock (else the system's)."""
    zone = None if _zone is None else _zone[1]
    when, today = (datetime.fromtimestamp(value, zone) for value in (moment, time.time() if now is None else now))
    return when.strftime("%H:%M" if when.date() == today.date() else "%a %H:%M")
