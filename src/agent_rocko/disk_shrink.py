"""Giving disk space back to Windows ("shrinking" a disk file), on the person's request (owner decision 2026-11-24).

Deleting files frees space inside a disk file; the file on the Windows drive keeps its size until the guardian shrinks
it, after Agent Rocko closes. AR never shrinks anything itself. As for the guardian's options (guardian_options), it
leaves one small file, `shrink.request`, in the folder it shares with the guardian, and reads what the guardian wrote,
`shrink.status`. The Storage panel and Rocko's storage tools (storage_application_services) both use this module.

Request lines (the whole file, one line): `automatic on`, `automatic off`, `once <disks>`, `once <disks> restart`,
`once none`; <disks> is a comma list of app, runtimes, models without spaces or repeats.

What can come back, per disk: the disk file's size (from the guardian) minus what the disk's file system uses now
(measured here) minus what never comes back (the guardian's baseline). How long it takes: the file's size over the
guardian's measured speed for that disk, plus time for a safety copy when needed. A figure the guardian has not
reported yet (the older guardian writes no file_bytes, baseline or bytes_per_second) is unknown. Nothing here raises
into its caller except a refused request (ValueError).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Mapping
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import guardian_options

REQUEST = "shrink.request"
STATUS = "shrink.status"
DISKS = ("app", "runtimes", "models")
NAMES = {"app": "Main disk", "runtimes": "Runtime disk", "models": "Model disk"}
GB = 10 ** 9
TICK_MIN_BYTES = 1 << 30  # The guardian's minimum for accepting a shrink.
OFFER_MIN_BYTES = 5 * TICK_MIN_BYTES  # After a delete, offer a shrink once this much can come back.
LEGACY_COPY_BYTES_PER_SECOND = 18_000_000
MAX_STATUS_BYTES = 65536
RUNTIME_MOUNTS = Path("/mnt/wsl")  # runtime_storage.mount_root: /mnt/wsl/agent-rocko-runtimes-<volume id>
_DISK = "(?:app|runtimes|models)"
_LINE = re.compile(rf"\A(?:automatic (?:on|off)|once none|once {_DISK}(?:,{_DISK}){{0,2}}(?: restart)?)\n\Z")

FACTS = ("A shrink reads the whole disk file. The time depends on the size of the disk file and how much space "
         "comes back. It can take from minutes to hours. It runs after Agent Rocko closes. Agent Rocko cannot be "
         "started until it ends, and it cannot be stopped halfway. Do not unplug the drive or shut down Windows "
         "meanwhile. The main disk gets a safety copy before its first shrink.")
# What Rocko reads with shrink_status: the storage tool's description has no room for it (its 4096-character bound).
FOR_THE_ASSISTANT = (
    "Offer a shrink when a delete result carries give_back (at least 5 GB can come back on that disk) or when the "
    "person asks about getting disk space back on Windows; never ask for one unasked. First tell the person how much "
    "can come back, the rough time estimate (say it can take longer and mention any included one-time safety copy), "
    "and the facts. Then ask on application.storage.manage.effects (the person approves "
    "the card): {\"action\":\"shrink\",\"disks\":[\"models\"],\"restart\":false} shrinks those disks (app = main disk, "
    "runtimes, models; only disks with choosable true) the next time Agent Rocko closes, restart true starts Agent "
    "Rocko again afterwards; {\"action\":\"shrink\",\"cancel\":true} withdraws a pending request; "
    "{\"action\":\"shrink\",\"automatic\":\"on\"} or \"off\" lets the guardian shrink by itself at close when it is "
    "worth the wait (off unless the person asks). This tool does not close Agent Rocko: the person does (Shut down), "
    "or it happens at the next close. A null figure is not known yet: say so, never guess one.")


def gb_words(value: int) -> str:
    unit = GB if value >= 10 * GB else GB // 10
    rounded, remainder = divmod(value, unit)
    if remainder >= unit // 2:
        rounded += 1
    return f"{rounded} GB" if unit == GB else f"{rounded / 10:.1f} GB"


def minutes_words(minutes: int, needs_safety_copy: bool = False) -> str:
    duration = "about 1 minute" if minutes == 1 else f"about {minutes} minutes"
    copy = ", including a one-time safety copy of the main disk," if needs_safety_copy else ""
    return f"{duration}{copy} and it can take longer"


# --- requests --------------------------------------------------------------------------------------------------------

def valid_line(line: Any) -> bool:
    if not isinstance(line, str) or not _LINE.match(line):
        return False
    words = line.split()
    if words[0] == "once" and words[1] != "none":
        chosen = words[1].split(",")
        return len(chosen) == len(set(chosen))
    return True


def request_line(*, disks: Any = None, restart: Any = False, cancel: Any = False, automatic: Any = None) -> str:
    """The one request line for a choice: disks (with restart), cancel, or automatic "on"/"off"; exactly one."""
    chosen = [disks is not None, cancel is not False, automatic is not None]
    if sum(chosen) != 1:
        raise ValueError("Give exactly one of: disks (a list of app, runtimes, models), cancel true, or automatic on/off")
    if type(restart) is not bool or (restart and disks is None):
        raise ValueError("restart is true or false, and goes only with disks")
    if cancel is not False:
        if cancel is not True:
            raise ValueError("cancel must be true")
        line = "once none\n"
    elif automatic is not None:
        if automatic not in ("on", "off"):
            raise ValueError("automatic must be on or off")
        line = f"automatic {automatic}\n"
    else:
        if (not isinstance(disks, (list, tuple)) or not disks or len(disks) != len(set(map(str, disks)))
                or any(disk not in DISKS for disk in disks)):
            raise ValueError("disks must list app, runtimes or models, each at most once")
        line = "once " + ",".join(disk for disk in DISKS if disk in disks) + (" restart" if restart else "") + "\n"
    if not valid_line(line):
        raise ValueError("That shrink request is not one the Windows guardian takes")
    return line


def _parse(line: str | None) -> dict[str, Any] | None:
    if not valid_line(line):
        return None
    words = line.split()
    if words[0] == "automatic":
        return {"kind": "automatic", "automatic": words[1]}
    if words[1] == "none":
        return {"kind": "once", "disks": [], "restart": False}
    return {"kind": "once", "disks": words[1].split(","), "restart": len(words) == 3}


def _waiting(folder: Path) -> str | None:
    """The waiting request line, or None if absent or invalid. A read error is left to the caller."""
    path = folder / REQUEST
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > 64:
        return None
    try:
        return path.read_text(encoding="ascii")
    except ValueError:
        return None


def write_request(line: str, environ: Mapping[str, str] | None = None) -> None:
    """Leaves the request for the guardian. One file holds one request: a waiting one of the other kind (automatic
    versus once) is never overwritten, so neither wish is lost."""
    if not valid_line(line):
        raise ValueError("That shrink request is not one the Windows guardian takes")
    folder = guardian_options._folder(os.environ if environ is None else environ)
    if folder is None:
        raise ValueError("The Windows guardian's folder is not available in this session")
    kind = line.split()[0]

    def check_waiting() -> None:
        try:
            waiting = _parse(_waiting(folder))
            if waiting is None or waiting["kind"] == kind:
                return
            time.sleep(1)
            waiting = _parse(_waiting(folder))
        except OSError as error:
            raise ValueError("A shrink request may still be waiting for the Windows guardian. "
                             "The request file could not be read.") from error
        if waiting is not None and waiting["kind"] != kind:
            raise ValueError("Another shrink request is still waiting for the Windows guardian; ask again after it has "
                             "taken it (it does at its next check or when Agent Rocko closes)")

    try:
        guardian_options.leave(folder, REQUEST, line, check=check_waiting)
    except OSError as error:
        raise ValueError(
            "Could not save the shrink request for the Windows guardian. "
            "Check free disk space and permissions in the Agent Rocko folder."
        ) from error


# --- what the guardian reported and what is measured here -----------------------------------------------------------

def _count(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value < (1 << 63) else None


def _text(value: Any, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _ns(value: Any) -> str | None:
    """Nanoseconds since 1970 as digits (the page reads them as text: a number that large loses digits in JS)."""
    count = _count(value)
    if count is not None:
        return str(count)
    if (isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 19
            and (value == "0" or not value.startswith("0")) and int(value) < (1 << 63)):
        return value
    return None


def _disk_list(value: Any) -> list[str] | None:
    if not isinstance(value, list) or any(d not in DISKS for d in value) or len(value) != len(set(value)):
        return None
    return [disk for disk in DISKS if disk in value]


def _parse_status_int(raw: str) -> int | None:
    """A JSON integer; None for one too long to be a figure, without converting it (int()'s digit limit raises)."""
    return int(raw) if len(raw.lstrip("-")) <= 32 else None


def _read_status(folder: Path) -> dict | None:
    try:
        path = folder / STATUS
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_STATUS_BYTES:
            value = json.loads(path.read_text(encoding="utf-8"), parse_int=_parse_status_int)
            return value if isinstance(value, dict) else None
    except (OSError, ValueError, RecursionError):
        pass
    return None


def mount_points(state_root: Any) -> dict[str, Path | None]:
    """Where each disk's file system is mounted inside the distro: the main disk is /; the model disk is mounted on
    <state root>/models (settings_store_home._models_disk); the runtime disk at /mnt/wsl/agent-rocko-runtimes-<volume
    id> from <state root>/runtime-storage.json (runtime_storage.mount_root). None: not mounted, so unknown here."""
    points: dict[str, Path | None] = {"app": Path("/"), "runtimes": None, "models": None}
    if state_root is None:
        return points
    root = Path(state_root)
    try:
        if os.path.ismount(root / "models"):
            points["models"] = root / "models"
        config = root / "runtime-storage.json"
        if config.is_file() and config.stat().st_size <= 16384:
            volume = json.loads(config.read_text(encoding="utf-8")).get("volume_id")
            if isinstance(volume, str) and re.fullmatch("[0-9a-f]{32}", volume):
                mount = RUNTIME_MOUNTS / f"agent-rocko-runtimes-{volume}"
                if os.path.ismount(mount):
                    points["runtimes"] = mount
    except (OSError, ValueError, AttributeError):
        pass
    return points


def measure_used(state_root: Any, disks: tuple[str, ...] = DISKS) -> dict[str, int | None]:
    """Bytes in use on each disk's file system now (one stat each), None where it is not mounted or unreadable."""
    points = mount_points(state_root)
    used: dict[str, int | None] = {}
    for disk in disks:
        try:
            used[disk] = None if points.get(disk) is None else shutil.disk_usage(points[disk]).used
        except OSError:
            used[disk] = None
    return used


def _row(disk: str, raw: Mapping[str, Any], used: int | None, speed: int | None,
         copy_speed: int | None, pending: list[str]) -> dict:
    file_bytes, baseline = _count(raw.get("file_bytes")), _count(raw.get("baseline"))
    back = None if None in (file_bytes, baseline, used) else max(file_bytes - used - baseline, 0)
    speed = _count(raw.get("bytes_per_second")) or speed
    shrunk_once = raw.get("shrunk_once") if type(raw.get("shrunk_once")) is bool else None
    needs_copy = raw.get("needs_safety_copy")
    if type(needs_copy) is not bool:
        needs_copy = disk == "app" and shrunk_once is False
    minutes = None
    if file_bytes is not None and speed and (not needs_copy or copy_speed):
        seconds = Fraction(file_bytes, speed)
        if needs_copy:
            seconds += Fraction(file_bytes, copy_speed)
        minutes = max(math.ceil(seconds / 60), 1)
    last = _text(raw.get("text"), 300)
    if back is None:
        words = "How much can come back is not known yet."
    elif back < TICK_MIN_BYTES:
        words = "Nothing to give back."
    else:
        words = f"About {gb_words(back)} can come back."
    if file_bytes is not None:
        words = f"Disk file {gb_words(file_bytes)}. {words}"
    words += (f" Expected time is {minutes_words(minutes, needs_copy)}." if minutes is not None
              else " How long it takes is not known yet.")
    if disk in pending:
        words += " A shrink is requested for the next close."
    if last:
        words += f" Last time: {last}"
    return {"disk": disk, "name": NAMES[disk], "file_bytes": file_bytes, "used_bytes": used, "baseline": baseline,
            "can_come_back_bytes": back, "minutes": minutes, "choosable": back is not None and back >= TICK_MIN_BYTES,
            "pending": disk in pending, "outcome": _text(raw.get("outcome"), 80), "reason": _text(raw.get("reason"), 80),
            "last_text": last, "size_before": _count(raw.get("size_before")), "size_after": _count(raw.get("size_after")),
            "seconds": _count(raw.get("seconds")),
            "at_ns": _ns(raw.get("at_ns")),
            "shrunk_once": shrunk_once, "needs_safety_copy": needs_copy, "words": words}


def status(environ: Mapping[str, str] | None = None, state_root: Any = None, *,
           measure: Callable[[Any, tuple[str, ...]], Mapping[str, int | None]] | None = None,
           disks: tuple[str, ...] = DISKS) -> dict[str, Any]:
    """Per disk: the file's size, what can come back, the expected minutes and the last result, with plain words; the
    automatic switch, a pending request and the facts. `disks` limits the measuring (a delete's note needs one)."""
    folder = guardian_options._folder(os.environ if environ is None else environ)
    if folder is None:
        return {"schema_version": 1, "available": False, "facts": FACTS,
                "reason": "The Windows guardian's folder is not available in this session, so nothing can be given "
                          "back from here."}
    raw = _read_status(folder) or {}
    # The guardian that takes shrink requests reports pending_once (null when none); the older one does not.
    takes_requests = "pending_once" in raw
    speed = _count(raw.get("bytes_per_second")) or None
    copy_speed = _count(raw.get("copy_bytes_per_second", LEGACY_COPY_BYTES_PER_SECOND)) or None
    reported = {}
    for item in raw.get("disks") if isinstance(raw.get("disks"), list) else ():
        if isinstance(item, dict) and item.get("disk") in DISKS and item["disk"] in disks:
            reported.setdefault(item["disk"], item)
    pending_raw = raw.get("pending_once")
    pending = None
    if isinstance(pending_raw, dict) and _disk_list(pending_raw.get("disks")) and type(pending_raw.get("restart")) is bool:
        pending = {"disks": _disk_list(pending_raw["disks"]), "restart": pending_raw["restart"], "taken": True}
    try:
        waiting = _parse(_waiting(folder))
    except OSError:
        waiting = None
    if waiting is not None and waiting["kind"] == "once":  # The newest wish, not taken yet.
        pending = {"disks": waiting["disks"], "restart": waiting["restart"], "taken": False} if waiting["disks"] else None
    try:
        used = dict((measure or measure_used)(state_root, tuple(reported)))
    except Exception:  # noqa: BLE001 - an unreadable figure is unknown, never a failure
        used = {}
    rows = [_row(disk, reported[disk], used.get(disk), speed, copy_speed, pending["disks"] if pending else [])
            for disk in DISKS if disk in reported]
    automatic = raw.get("automatic") if raw.get("automatic") in ("on", "off") else None
    progress = raw.get("in_progress")
    copy = raw.get("safety_copy")
    return {"schema_version": 1, "available": True, "reported": bool(raw), "takes_requests": takes_requests,
            "automatic": automatic,
            "automatic_requested": waiting["automatic"] if waiting and waiting["kind"] == "automatic" else None,
            "bytes_per_second": speed, "pending_once": pending, "disks": rows,
            "in_progress": progress if isinstance(progress, (bool, str)) and len(str(progress)) <= 80 else None,
            "safety_copy": copy if isinstance(copy, (bool, str)) and len(str(copy)) <= 300 else None,
            "written_at_ns": _ns(raw.get("written_at_ns")), "facts": FACTS, "for_the_assistant": FOR_THE_ASSISTANT,
            **({} if takes_requests else {"note": "The Windows guardian in use has not reported shrink figures yet, so "
                                                  "what can come back and how long it takes are not known yet, and a "
                                                  "request cannot be sent until it does (it updates with Agent "
                                                  "Rocko's next guardian update)."})}


def request(*, disks: Any = None, restart: Any = False, cancel: Any = False, automatic: Any = None,
            environ: Mapping[str, str] | None = None, state_root: Any = None) -> dict[str, Any]:
    """Checks the choice, leaves the request and returns status(). A shrink of a disk with nothing to give back, or a
    request to a guardian that does not take them, is refused with plain words."""
    line = request_line(disks=disks, restart=restart, cancel=cancel, automatic=automatic)
    current = status(environ, state_root)
    if not current["available"]:
        raise ValueError(current["reason"])
    if not current["takes_requests"]:
        raise ValueError(current["note"])
    if disks is not None:
        rows = {row["disk"]: row for row in current["disks"]}
        for disk in disks:
            row = rows.get(disk)
            if row is None:
                raise ValueError(f"The Windows guardian reports no {NAMES[disk].lower()} here")
            if not row["choosable"]:
                raise ValueError(f"The {NAMES[disk].lower()} has nothing to give back now (less than 1 GB, or not "
                                 "known yet)")
    write_request(line, environ)
    return status(environ, state_root)


def delete_note(disk: str, environ: Mapping[str, str] | None = None, state_root: Any = None, *,
                measure: Callable[[Any, tuple[str, ...]], Mapping[str, int | None]] | None = None) -> dict | None:
    """After a delete on `disk`: the offer when at least OFFER_MIN_BYTES can come back and no shrink of it is pending,
    else None. One status read and one stat; never raises."""
    try:
        current = status(environ, state_root, measure=measure, disks=(disk,))
        row = next((row for row in current.get("disks", ()) if row["disk"] == disk), None)
        if (not current.get("takes_requests") or row is None or row["pending"]
                or (row["can_come_back_bytes"] or 0) < OFFER_MIN_BYTES):
            return None
        back, minutes = row["can_come_back_bytes"], row["minutes"]
        time = (f"Expected time is {minutes_words(minutes, row['needs_safety_copy'])}." if minutes is not None
                else "How long it takes is not known yet.")
        words = (f"About {gb_words(back)} can now be given back to Windows from the {NAMES[disk].lower()}. {time} "
                 "Agent Rocko is closed meanwhile.")
        return {"disk": disk, "can_come_back_bytes": back, "minutes": minutes, "words": words,
                "where": "Settings > System > Storage, Give disk space back to Windows",
                "for_the_assistant": "Offer it to the person; do not start it unasked. It is "
                                     "application.storage.manage.effects with {\"action\":\"shrink\",\"disks\":[\""
                                     f"{disk}\"],\"restart\":false}} after they agree."}
    except Exception:  # noqa: BLE001 - a note never changes the delete's answer
        return None


__all__ = ["DISKS", "FACTS", "NAMES", "OFFER_MIN_BYTES", "REQUEST", "STATUS", "TICK_MIN_BYTES", "delete_note",
           "gb_words", "measure_used", "minutes_words", "mount_points", "request", "request_line", "status",
           "valid_line", "write_request"]
